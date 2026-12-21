"""
Meta2bAnalyst - Strain-Level Analysis API Routes
Provides direct endpoints for strain composition, alpha, beta, differential, dominance, and replacement analysis.
Supports both synchronous and asynchronous (Celery) execution for large datasets.
"""
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
import plotly.graph_objects as go
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session as DBSession

from app.celery_app import celery_app
from app.database import get_db
from app.models import AnalysisJob, DataFile, Session as SessionModel
from app.schemas import ErrorResponse, StrainAnalysisRequest, StrainAnalysisResponse
from app.services.strain_analyzer import (
    StrainAnalyzer,
    run_strain_profile,
    run_strain_comparison,
    run_ani_matrix,
    run_strain_pcoa,
)
from app.tasks.analysis_tasks import strain_composition_task, strain_differential_task
from app.utils.session_manager import SessionManager
from app.utils.tabular import read_delimited, read_indexed_table

logger = logging.getLogger(__name__)
router = APIRouter()

session_manager = SessionManager()

# Thresholds for async vs sync execution
ASYNC_FEATURE_THRESHOLD = 1000
ASYNC_SAMPLE_THRESHOLD = 100


def _get_celery_task_status(job_id: str) -> Optional[Dict[str, Any]]:
    """Query Celery task status by job ID."""
    try:
        result = celery_app.AsyncResult(job_id)
        if result.state == 'PENDING':
            return {'status': 'pending', 'progress': 0}
        elif result.state == 'STARTED':
            meta = result.info or {}
            return {'status': 'running', 'progress': meta.get('progress', 0), 'message': meta.get('message', '')}
        elif result.state == 'SUCCESS':
            return {'status': 'success', 'result': result.result}
        elif result.state in ('FAILURE', 'REVOKED'):
            return {'status': 'failed', 'error': str(result.info) if result.info else 'Task failed'}
        else:
            return {'status': result.state.lower(), 'progress': 0}
    except Exception as e:
        logger.warning(f"Failed to get Celery task status: {e}")
        return None


# ─────────────────────────────── Data retrieval helpers


def get_strain_dataframe(session_id: str, db: DBSession) -> pd.DataFrame:
    """Get strain-level data for a session."""
    data_file = (
        db.query(DataFile)
        .filter(DataFile.session_id == session_id)
        .filter(DataFile.file_type.in_(['strain', 'tag2bmap']))
        .first()
    )
    if not data_file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail='No strain data found for this session',
        )

    try:
        df = read_delimited(data_file.file_path)
        # Standardize column names
        df.columns = [c.lower().strip() for c in df.columns]
        # Ensure numeric abundance
        if 'abundance' in df.columns:
            df['abundance'] = pd.to_numeric(df['abundance'], errors='coerce')
        return df
    except Exception as e:
        logger.error(f'Failed to parse strain data: {e}')
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f'Failed to parse strain data: {str(e)}',
        )


def get_metadata_df(session_id: str, db: DBSession) -> Optional[pd.DataFrame]:
    """Get metadata DataFrame for a session if available."""
    data_file = (
        db.query(DataFile)
        .filter(DataFile.session_id == session_id)
        .filter(DataFile.file_type == 'metadata')
        .first()
    )
    if not data_file:
        return None
    try:
        return read_indexed_table(data_file.file_path)
    except Exception:
        return None


def _save_strain_result(session_id: str, job: AnalysisJob, result_data: Dict[str, Any]) -> None:
    """Save strain analysis result to disk and update job record."""
    session_dir = Path('./uploads') / session_id / 'results'
    session_dir.mkdir(parents=True, exist_ok=True)
    result_path = session_dir / f'strain_analysis_{job.id}.json'
    import json
    with open(result_path, 'w') as f:
        json.dump(result_data, f, indent=2, default=str)
    job.result_path = str(result_path)
    job.result_data = result_data


def _group_column(request, metadata_df: pd.DataFrame, what: str) -> str:
    """The metadata column that names the groups for a strain analysis.

    These routes read ``parameters.group_var``; the rest of the API says
    ``group_column``, and a body copied from another analysis page used to be
    answered with the bare "Valid group_var parameter required in metadata".
    Accept both spellings and say what is missing."""
    params = request.parameters or {}
    group = (params.get('group_var') or params.get('group_column')
             or getattr(request, 'group_column', None))
    if not group or group not in metadata_df.columns:
        raise HTTPException(status_code=400, detail=(
            f"{what} needs the metadata column that names the groups: pass parameters.group_var "
            f"(group_column is accepted too); {group!r} is not a metadata column. Available "
            f"columns: {', '.join(map(str, metadata_df.columns))}"))
    return group


def _should_use_async(df: pd.DataFrame) -> bool:
    """Determine if analysis should run asynchronously based on data size."""
    n_rows = len(df)
    n_strains = df['strain'].nunique() if 'strain' in df.columns else n_rows
    return n_rows > ASYNC_FEATURE_THRESHOLD or n_strains > ASYNC_SAMPLE_THRESHOLD


def _submit_async_task(task_func, _session_id: str, job: AnalysisJob, db: DBSession, **kwargs) -> StrainAnalysisResponse:
    """Submit a Celery async task and return a pending response.

    ``kwargs`` holds the Celery task's own arguments, which include a
    ``session_id``; naming this one ``_session_id`` avoids the
    "got multiple values for argument 'session_id'" TypeError that made the
    async path 500 for large strain datasets. The celery_task_id must be
    committed BEFORE returning, or the status endpoint (which looks it up via
    job.parameters) can never see the task and the job stays pending forever.
    """
    try:
        celery_job = task_func.delay(**kwargs)
        job.parameters = {**(job.parameters or {}), 'celery_task_id': celery_job.id}
        db.commit()
        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=_session_id,
            species=kwargs.get('species', ''),
            analysis_type=job.job_type,
            status='pending',
            message='Async task submitted',
        )
    except Exception as e:
        db.rollback()
        logger.error(f'Failed to submit async task: {e}')
        raise HTTPException(status_code=500, detail=f'Failed to submit async task: {str(e)}')


# ─────────────────────────────── Strain Job Status & Result

@router.get(
    '/sessions/{session_id}/strain-jobs/{job_id}/status',
    responses={404: {'model': ErrorResponse}},
)
async def get_strain_job_status(
    session_id: str,
    job_id: int,
    db: DBSession = Depends(get_db),
):
    """Get status of a strain analysis job."""
    job = db.query(AnalysisJob).filter(AnalysisJob.id == job_id).filter(AnalysisJob.session_id == session_id).first()
    if not job:
        raise HTTPException(status_code=404, detail=f'Job {job_id} not found')

    celery_task_id = job.parameters.get('celery_task_id') if job.parameters else None
    if celery_task_id:
        celery_status = _get_celery_task_status(celery_task_id)
        if celery_status:
            if celery_status['status'] == 'success' and job.status != 'completed':
                job.status = 'completed'
                job.result_data = celery_status.get('result')
                if isinstance(job.result_data, dict) and 'result_data' in job.result_data:
                    job.result_data = job.result_data['result_data']
                db.commit()
            elif celery_status['status'] == 'failed' and job.status != 'failed':
                job.status = 'failed'
                job.error_message = celery_status.get('error', 'Task failed')
                db.commit()
            elif celery_status['status'] == 'running' and job.status not in ('running', 'completed', 'failed'):
                job.status = 'running'
                db.commit()
            return {
                'job_id': job.id,
                'status': celery_status['status'],
                'progress': celery_status.get('progress', 0),
                # a failed task carries its reason under 'error'; the empty
                # message here showed every large analysis (they all take the
                # worker path) as a bare "Analysis job failed"
                'message': (celery_status.get('message') or celery_status.get('error')
                            or (job.error_message if celery_status['status'] == 'failed' else '') or ''),
                'celery_task_id': celery_task_id,
            }

    return {
        'job_id': job.id,
        'status': job.status,
        'progress': 100 if job.status == 'completed' else 0,
        'message': job.error_message if job.status == 'failed' else '',
    }


@router.get(
    '/sessions/{session_id}/strain-jobs/{job_id}/result',
    response_model=StrainAnalysisResponse,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}},
)
async def get_strain_job_result(
    session_id: str,
    job_id: int,
    db: DBSession = Depends(get_db),
):
    """Get result of a completed strain analysis job."""
    job = db.query(AnalysisJob).filter(AnalysisJob.id == job_id).filter(AnalysisJob.session_id == session_id).first()
    if not job:
        raise HTTPException(status_code=404, detail=f'Job {job_id} not found')

    if job.status == 'pending':
        raise HTTPException(status_code=400, detail='Job is still pending')
    if job.status == 'running':
        raise HTTPException(status_code=400, detail='Job is still running')
    if job.status == 'failed':
        raise HTTPException(status_code=500, detail=f'Job failed: {job.error_message or "Unknown error"}')

    return StrainAnalysisResponse(
        job_id=job.id,
        session_id=session_id,
        species='',
        analysis_type=job.job_type,
        status=job.status,
        result_data=job.result_data,
        message='Analysis completed',
    )


# ─────────────────────────────── Strain Composition


@router.post(
    '/sessions/{session_id}/analyze/strain/composition',
    response_model=StrainAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}, 500: {'model': ErrorResponse}},
)
async def analyze_strain_composition(
    session_id: str,
    request: StrainAnalysisRequest,
    db: DBSession = Depends(get_db),
):
    """Generate strain composition stacked bar chart. Uses async for large datasets."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f'Session {session_id} not found')

    df = get_strain_dataframe(session_id, db)

    try:
        job = AnalysisJob(
            session_id=session_id,
            job_type='strain_composition',
            parameters={
                'species': request.species,
                'min_ani': request.min_ani,
                'min_coverage': request.min_coverage,
            },
            status='pending',
            started_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        if _should_use_async(df):
            logger.info(f"Large strain dataset detected ({len(df)} rows), using async task")
            job.status = 'pending'
            db.commit()
            return _submit_async_task(
                strain_composition_task,
                session_id, job, db,
                session_id=session_id,
                species=request.species,
            )

        job.status = 'running'
        db.commit()

        analyzer = StrainAnalyzer()
        plot_data = analyzer.plotly_strain_composition(df, request.species)
        result_data = {'plot_data': plot_data}

        _save_strain_result(session_id, job, result_data)
        job.status = 'completed'
        job.completed_at = datetime.utcnow()
        db.commit()

        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=session_id,
            species=request.species,
            analysis_type='strain_composition',
            status=job.status,
            result_data=result_data,
            strain_count=None,
            message='Strain composition plot generated',
        )
    except Exception as e:
        db.rollback()
        logger.error(f'Strain composition analysis failed: {e}')
        raise HTTPException(status_code=500, detail=f'Analysis failed: {str(e)}')


# ─────────────────────────────── Strain Alpha Diversity


@router.post(
    '/sessions/{session_id}/analyze/strain/alpha',
    response_model=StrainAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}, 500: {'model': ErrorResponse}},
)
async def analyze_strain_alpha(
    session_id: str,
    request: StrainAnalysisRequest,
    db: DBSession = Depends(get_db),
):
    """Calculate strain-level alpha diversity for a target species."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f'Session {session_id} not found')

    df = get_strain_dataframe(session_id, db)

    try:
        job = AnalysisJob(
            session_id=session_id,
            job_type='strain_alpha',
            parameters={
                'species': request.species,
                'metric': request.parameters.get('metric', 'shannon') if request.parameters else 'shannon',
                'min_ani': request.min_ani,
                'min_coverage': request.min_coverage,
            },
            status='running',
            started_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        analyzer = StrainAnalyzer()
        metric = job.parameters.get('metric', 'shannon')
        alpha_df = analyzer.strain_alpha_diversity(df, metric=metric, species=request.species)

        records = alpha_df.to_dict(orient='records')
        value_col = next((c for c in ('alpha_diversity', metric, 'diversity', 'value')
                          if c in alpha_df.columns), None)
        stats = {'metric': metric, 'n_samples': int(len(records))}
        fig = None
        if value_col and len(records):
            vals = alpha_df[value_col].astype(float)
            stats.update(mean=float(vals.mean()), median=float(vals.median()),
                         min=float(vals.min()), max=float(vals.max()))
            show = alpha_df.nlargest(20, value_col)
            fig = go.Figure(go.Bar(
                x=show[value_col].astype(float),
                y=[str(s) for s in show.get('sample_id', show.index)],
                orientation='h',
            ))
            fig.update_layout(
                title=f'Strain-level {metric} diversity (top {len(show)} samples)',
                xaxis_title=metric.capitalize(),
                margin={'l': 120, 'r': 30, 't': 50, 'b': 50},
                plot_bgcolor='white', paper_bgcolor='white',
            )

        # `data`/`plot_data`/`statistics` are the keys the result panel renders;
        # the bare `alpha_diversity` list used to leave the panel empty.
        result_data = {
            'alpha_diversity': records,
            'data': records,
            'statistics': stats,
        }
        if fig is not None:
            result_data['plot_data'] = fig.to_dict()

        _save_strain_result(session_id, job, result_data)
        job.status = 'completed'
        job.completed_at = datetime.utcnow()
        db.commit()

        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=session_id,
            species=request.species,
            analysis_type='strain_alpha',
            status=job.status,
            result_data=result_data,
            strain_count=int(alpha_df['sample_id'].nunique()) if 'sample_id' in alpha_df.columns else None,
            message='Strain alpha diversity calculated',
        )
    except Exception as e:
        db.rollback()
        logger.error(f'Strain alpha diversity analysis failed: {e}')
        raise HTTPException(status_code=500, detail=f'Analysis failed: {str(e)}')


# ─────────────────────────────── Strain Beta Diversity


@router.post(
    '/sessions/{session_id}/analyze/strain/beta',
    response_model=StrainAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}, 500: {'model': ErrorResponse}},
)
async def analyze_strain_beta(
    session_id: str,
    request: StrainAnalysisRequest,
    db: DBSession = Depends(get_db),
):
    """Calculate strain-level beta diversity distance matrix for a target species."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f'Session {session_id} not found')

    df = get_strain_dataframe(session_id, db)

    try:
        job = AnalysisJob(
            session_id=session_id,
            job_type='strain_beta',
            parameters={
                'species': request.species,
                'distance': request.parameters.get('distance', 'braycurtis') if request.parameters else 'braycurtis',
                'min_ani': request.min_ani,
                'min_coverage': request.min_coverage,
            },
            status='running',
            started_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        analyzer = StrainAnalyzer()
        distance = job.parameters.get('distance', 'braycurtis')
        dist_matrix = analyzer.strain_beta_diversity(df, distance=distance, species=request.species)

        result_data = {
            'distance_matrix': dist_matrix.to_dict() if not dist_matrix.empty else {},
            'distance_metric': distance,
        }
        if not dist_matrix.empty:
            # A raw distance matrix renders as nothing in the result panel --
            # pair it with a PCoA scatter, a long-form table and summary stats.
            from app.services.analysis_engine import AnalysisEngine
            engine = AnalysisEngine()
            try:
                pcoa_result = engine.pcoa(dist_matrix)
                samples_df = pcoa_result['samples']
                if {'PC1', 'PC2'} <= set(samples_df.columns):
                    fig = go.Figure(go.Scatter(
                        x=samples_df['PC1'], y=samples_df['PC2'],
                        mode='markers+text', text=[str(i) for i in samples_df.index],
                        textposition='top center',
                        marker={'size': 10, 'color': 'rgb(15,118,110)', 'opacity': 0.8},
                    ))
                    ve = pcoa_result.get('variance_explained', [])
                    fig.update_layout(
                        title='Strain beta diversity (PCoA of {0} distances)'.format(distance),
                        xaxis_title='PC1 ({0:.1f}%)'.format(ve[0] * 100) if ve else 'PC1',
                        yaxis_title='PC2 ({0:.1f}%)'.format(ve[1] * 100) if len(ve) > 1 else 'PC2',
                        margin={'l': 60, 'r': 30, 't': 50, 'b': 50},
                        plot_bgcolor='white', paper_bgcolor='white',
                    )
                    result_data['plot_data'] = fig.to_dict()
            except Exception as plot_error:
                logger.warning(f'Strain beta PCoA plot failed: {plot_error}')
            import numpy as np
            tri = dist_matrix.values[np.triu_indices_from(dist_matrix.values, k=1)]
            result_data['data'] = [
                {'sample_1': str(dist_matrix.index[i]), 'sample_2': str(dist_matrix.columns[j]),
                 'distance': float(dist_matrix.values[i, j])}
                for i, j in zip(*np.triu_indices_from(dist_matrix.values, k=1))
            ]
            result_data['statistics'] = {
                'distance_metric': distance, 'n_samples': int(len(dist_matrix)),
                'mean_distance': float(tri.mean()), 'median_distance': float(np.median(tri)),
            }

        _save_strain_result(session_id, job, result_data)
        job.status = 'completed'
        job.completed_at = datetime.utcnow()
        db.commit()

        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=session_id,
            species=request.species,
            analysis_type='strain_beta',
            status=job.status,
            result_data=result_data,
            strain_count=len(dist_matrix.columns) if not dist_matrix.empty else None,
            message='Strain beta diversity calculated',
        )
    except Exception as e:
        db.rollback()
        logger.error(f'Strain beta diversity analysis failed: {e}')
        raise HTTPException(status_code=500, detail=f'Analysis failed: {str(e)}')


# ─────────────────────────────── Strain Differential


@router.post(
    '/sessions/{session_id}/analyze/strain/differential',
    response_model=StrainAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}, 500: {'model': ErrorResponse}},
)
async def analyze_strain_differential(
    session_id: str,
    request: StrainAnalysisRequest,
    db: DBSession = Depends(get_db),
):
    """Run strain-level differential abundance analysis. Uses async for large datasets."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f'Session {session_id} not found')

    df = get_strain_dataframe(session_id, db)
    metadata_df = get_metadata_df(session_id, db)

    if metadata_df is None:
        raise HTTPException(status_code=400, detail='Metadata is required for differential analysis')

    group_var = _group_column(request, metadata_df, 'Strain differential analysis')

    try:
        job = AnalysisJob(
            session_id=session_id,
            job_type='strain_differential',
            parameters={
                'species': request.species,
                'group_var': group_var,
                'within_species': request.parameters.get('within_species', True) if request.parameters else True,
                'min_ani': request.min_ani,
                'min_coverage': request.min_coverage,
            },
            status='pending',
            started_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        if _should_use_async(df):
            logger.info(f"Large strain dataset detected ({len(df)} rows), using async task")
            job.status = 'pending'
            db.commit()
            return _submit_async_task(
                strain_differential_task,
                session_id, job, db,
                session_id=session_id,
                group_var=group_var,
                species=request.species,
            )

        job.status = 'running'
        db.commit()

        analyzer = StrainAnalyzer()
        diff_df = analyzer.strain_differential(
            df, metadata_df, group_var=group_var, species=request.species,
            within_species=job.parameters.get('within_species', True),
        )

        result_data = {
            'differential_results': diff_df.to_dict(orient='records') if not diff_df.empty else [],
            'total_strains_tested': len(diff_df),
            'significant_strains': int((diff_df['pvalue'] < 0.05).sum()) if not diff_df.empty else 0,
        }

        _save_strain_result(session_id, job, result_data)
        job.status = 'completed'
        job.completed_at = datetime.utcnow()
        db.commit()

        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=session_id,
            species=request.species,
            analysis_type='strain_differential',
            status=job.status,
            result_data=result_data,
            strain_count=len(diff_df) if not diff_df.empty else None,
            message='Strain differential analysis completed',
        )
    except Exception as e:
        db.rollback()
        logger.error(f'Strain differential analysis failed: {e}')
        raise HTTPException(status_code=500, detail=f'Analysis failed: {str(e)}')


# ─────────────────────────────── Strain Dominance Index


@router.post(
    '/sessions/{session_id}/analyze/strain/dominance',
    response_model=StrainAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}, 500: {'model': ErrorResponse}},
)
async def analyze_strain_dominance(
    session_id: str,
    request: StrainAnalysisRequest,
    db: DBSession = Depends(get_db),
):
    """Calculate strain dominance index per species."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f'Session {session_id} not found')

    df = get_strain_dataframe(session_id, db)

    try:
        job = AnalysisJob(
            session_id=session_id,
            job_type='strain_dominance',
            parameters={
                'species': request.species,
                'min_ani': request.min_ani,
                'min_coverage': request.min_coverage,
            },
            status='running',
            started_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        analyzer = StrainAnalyzer()
        dominance_df = analyzer.strain_dominance_index(df)

        # Filter by species if requested
        if request.species and 'species' in dominance_df.columns:
            dominance_df = dominance_df[dominance_df['species'] == request.species].copy()

        records = dominance_df.to_dict(orient='records') if not dominance_df.empty else []
        result_data = {
            'dominance_index': records,
            # The result panel only renders data/plot_data/statistics; without
            # them the run reported success but displayed nothing.
            'data': records,
        }
        if records:
            vals = dominance_df['dominance_index'].astype(float)
            result_data['statistics'] = {
                'n_records': int(len(records)),
                'n_species': int(dominance_df['species'].nunique()) if 'species' in dominance_df else 0,
                'mean_dominance': float(vals.mean()),
                'median_dominance': float(vals.median()),
                'high_dominance_gt_0.9': int((vals > 0.9).sum()),
            }
            # Per-species mean dominance, most dominant first
            per_species = dominance_df.groupby('species')['dominance_index'].mean().sort_values()
            show = per_species.tail(20)
            fig = go.Figure(go.Bar(
                x=show.values, y=[str(s) for s in show.index], orientation='h',
                marker={'color': 'rgb(217,119,6)'},
            ))
            fig.update_layout(
                title='Mean strain dominance index by species (top 20)',
                xaxis_title='Mean dominance (max strain / total)',
                xaxis={'range': [0, 1]},
                margin={'l': 160, 'r': 30, 't': 50, 'b': 50},
                plot_bgcolor='white', paper_bgcolor='white',
            )
            result_data['plot_data'] = fig.to_dict()

        _save_strain_result(session_id, job, result_data)
        job.status = 'completed'
        job.completed_at = datetime.utcnow()
        db.commit()

        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=session_id,
            species=request.species,
            analysis_type='strain_dominance',
            status=job.status,
            result_data=result_data,
            strain_count=None,
            message='Strain dominance index calculated',
        )
    except Exception as e:
        db.rollback()
        logger.error(f'Strain dominance analysis failed: {e}')
        raise HTTPException(status_code=500, detail=f'Analysis failed: {str(e)}')


# ─────────────────────────────── Strain Replacement Score


@router.post(
    '/sessions/{session_id}/analyze/strain/replacement',
    response_model=StrainAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}, 500: {'model': ErrorResponse}},
)
async def analyze_strain_replacement(
    session_id: str,
    request: StrainAnalysisRequest,
    db: DBSession = Depends(get_db),
):
    """Calculate strain replacement score between two metadata groups."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f'Session {session_id} not found')

    df = get_strain_dataframe(session_id, db)
    metadata_df = get_metadata_df(session_id, db)

    if metadata_df is None:
        raise HTTPException(status_code=400, detail='Metadata is required for replacement analysis')

    group_var = _group_column(request, metadata_df, 'Strain replacement analysis')
    group1 = request.parameters.get('group1') if request.parameters else None
    group2 = request.parameters.get('group2') if request.parameters else None

    if group1 is None or group2 is None:
        raise HTTPException(status_code=400, detail='group1 and group2 parameters are required')

    try:
        job = AnalysisJob(
            session_id=session_id,
            job_type='strain_replacement',
            parameters={
                'species': request.species,
                'group_var': group_var,
                'group1': group1,
                'group2': group2,
                'min_ani': request.min_ani,
                'min_coverage': request.min_coverage,
            },
            status='running',
            started_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        analyzer = StrainAnalyzer()
        replacement_score = analyzer.strain_replacement_score(
            df, metadata_df, group_var=group_var, group1=group1, group2=group2,
        )

        # Also get strain composition for each group
        g1_samples = metadata_df[metadata_df[group_var] == group1].index.intersection(df['sample_id'].unique())
        g2_samples = metadata_df[metadata_df[group_var] == group2].index.intersection(df['sample_id'].unique())
        g1_strains = set(df[df['sample_id'].isin(g1_samples)]['strain'].unique())
        g2_strains = set(df[df['sample_id'].isin(g2_samples)]['strain'].unique())

        result_data = {
            'replacement_score': float(replacement_score),
            'group1': str(group1),
            'group2': str(group2),
            'group1_strains': list(g1_strains),
            'group2_strains': list(g2_strains),
            'shared_strains': list(g1_strains & g2_strains),
            'unique_to_group1': list(g1_strains - g2_strains),
            'unique_to_group2': list(g2_strains - g1_strains),
        }

        _save_strain_result(session_id, job, result_data)
        job.status = 'completed'
        job.completed_at = datetime.utcnow()
        db.commit()

        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=session_id,
            species=request.species,
            analysis_type='strain_replacement',
            status=job.status,
            result_data=result_data,
            strain_count=None,
            message='Strain replacement score calculated',
        )
    except Exception as e:
        db.rollback()
        logger.error(f'Strain replacement analysis failed: {e}')
        raise HTTPException(status_code=500, detail=f'Analysis failed: {str(e)}')


# ─────────────────────────────── Legacy strain analysis endpoints


@router.post(
    '/sessions/{session_id}/strain-analysis',
    response_model=StrainAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}, 500: {'model': ErrorResponse}},
)
async def create_strain_analysis(
    session_id: str,
    request: StrainAnalysisRequest,
    db: DBSession = Depends(get_db),
):
    """Submit a strain-level analysis job (legacy queue-based)."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f'Session {session_id} not found')

    try:
        job = AnalysisJob(
            session_id=session_id,
            job_type=f'strain_{request.analysis_type}',
            parameters={
                'species': request.species,
                'analysis_type': request.analysis_type,
                **(request.parameters or {}),
                'min_ani': request.min_ani,
                'min_coverage': request.min_coverage,
            },
            status='pending',
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=session_id,
            species=request.species,
            analysis_type=request.analysis_type,
            status=job.status,
            message='Strain analysis job created',
        )
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f'Failed to create strain analysis job: {str(e)}')


@router.post(
    '/sessions/{session_id}/strain-analysis/{job_id}/run',
    response_model=StrainAnalysisResponse,
    responses={404: {'model': ErrorResponse}, 400: {'model': ErrorResponse}, 500: {'model': ErrorResponse}},
)
async def run_strain_analysis(
    session_id: str,
    job_id: int,
    db: DBSession = Depends(get_db),
):
    """Run a pending strain analysis job (legacy execution path)."""
    job = db.query(AnalysisJob).filter(AnalysisJob.id == job_id).filter(AnalysisJob.session_id == session_id).first()
    if not job:
        raise HTTPException(status_code=404, detail=f'Strain analysis job {job_id} not found')

    if job.status not in ('pending', 'failed'):
        raise HTTPException(status_code=400, detail=f'Job is already {job.status}')

    try:
        df = get_strain_dataframe(session_id, db)
        params = job.parameters or {}
        species = params.get('species', '')
        analysis_type = params.get('analysis_type', 'strain_profile')

        job.status = 'running'
        db.commit()

        result_data = None
        strain_count = None

        if analysis_type == 'strain_profile':
            result_data, strain_count = run_strain_profile(df, species, params)
        elif analysis_type == 'strain_comparison':
            result_data = run_strain_comparison(df, species, params)
        elif analysis_type == 'ani_matrix':
            result_data = run_ani_matrix(df, species, params)
        elif analysis_type == 'strain_pcoa':
            result_data = run_strain_pcoa(df, species, params)
        else:
            raise ValueError(f'Unknown strain analysis type: {analysis_type}')

        _save_strain_result(session_id, job, result_data)
        job.status = 'completed'
        job.completed_at = datetime.utcnow()
        db.commit()

        return StrainAnalysisResponse(
            job_id=job.id,
            session_id=session_id,
            species=species,
            analysis_type=analysis_type,
            status=job.status,
            result_data=result_data,
            strain_count=strain_count,
            message='Strain analysis completed',
        )
    except Exception as e:
        job.status = 'failed'
        job.error_message = str(e)
        db.commit()
        logger.error(f'Strain analysis job {job_id} failed: {e}')
        raise HTTPException(status_code=500, detail=f'Strain analysis failed: {str(e)}')
