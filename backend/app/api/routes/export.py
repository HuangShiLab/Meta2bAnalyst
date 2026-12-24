"""
Meta2bAnalyst - Export API Routes
"""
import fnmatch
import logging
import os
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session as DBSession

from app.api.routes.analysis import get_dataframe
from app.config import settings
from app.database import get_db
from app.models import AnalysisJob, DataFile, Session as SessionModel
from app.schemas import ErrorResponse, ExportRequest, ExportResponse
from app.services.export_service import DATA_FORMATS, export_data, export_result, export_plot, write_table

logger = logging.getLogger(__name__)
router = APIRouter()

# File names create_export writes, by export type (results carry the job id)
_EXPORT_PREFIX = {"data": "data_export", "metadata": "metadata", "plot": "plot_export", "report": "report"}


@router.post(
    "/sessions/{session_id}/export",
    response_model=ExportResponse,
    status_code=status.HTTP_201_CREATED,
    responses={404: {"model": ErrorResponse}, 400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
async def create_export(
    session_id: str,
    request: ExportRequest,
    db: DBSession = Depends(get_db),
):
    """Export data or results in the requested format."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session {session_id} not found",
        )
    
    try:
        # Determine export directory
        export_dir = Path(settings.UPLOAD_DIR) / session_id / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)

        # A wrong format is the caller's mistake, not a server failure
        if request.export_type in ("data", "metadata") and request.format not in DATA_FORMATS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported format '{request.format}' for a {request.export_type} export; "
                       f"supported: {', '.join(DATA_FORMATS)}",
            )
        if request.export_type == "report" and request.format != "pdf":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported format '{request.format}' for a report export; supported: pdf",
            )
        
        export_path = None
        
        if request.export_type == "data":
            if request.file_id:
                # Export one stored file of this session
                data_file = (
                    db.query(DataFile)
                    .filter(DataFile.id == request.file_id)
                    .filter(DataFile.session_id == session_id)
                    .first()
                )
                if not data_file:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Data file {request.file_id} not found in session {session_id}",
                    )
                export_path = export_dir / f"data_export.{request.format}"
                export_data(data_file.file_path, str(export_path), request.format, request.parameters)
            else:
                # The table the analysis pages use: the newest filtered or
                # normalized microbiome-family table, else the table as
                # uploaded (microbiome, metabolome or functional). This branch
                # used to look up three stored file names only, so a session
                # uploaded through the Upload page (file type "microbiome")
                # answered 404 "No data file found to export".
                table = get_dataframe(session_id, db)
                export_path = export_dir / f"data_export.{request.format}"
                write_table(table, str(export_path), request.format)
        
        elif request.export_type == "result":
            # Export analysis result
            if not request.job_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="job_id is required for result export",
                )
            
            job = (
                db.query(AnalysisJob)
                .filter(AnalysisJob.id == request.job_id)
                .filter(AnalysisJob.session_id == session_id)
                .first()
            )
            if not job:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Analysis job {request.job_id} not found in session {session_id}",
                )
            
            export_path = export_dir / f"result_{request.job_id}.{request.format}"
            export_result(job.result_data, str(export_path), request.format, request.parameters)
        
        elif request.export_type == "plot":
            # Export plot
            export_path = export_dir / f"plot_export.{request.format}"
            export_plot(session_id, str(export_path), request.format, request.parameters)
        
        elif request.export_type == "report":
            # Export full report (PDF)
            export_path = export_dir / f"report.{request.format}"
            # Gather all analysis results for this session
            jobs = (
                db.query(AnalysisJob)
                .filter(AnalysisJob.session_id == session_id)
                .filter(AnalysisJob.status == "completed")
                .order_by(AnalysisJob.created_at)
                .all()
            )
            analysis_results = []
            for job in jobs:
                if job.result_data:
                    analysis_results.append({
                        "test_method": job.job_type,
                        "parameters": job.parameters,
                        **job.result_data,
                    })
            from app.services.export_service import generate_comprehensive_report
            generate_comprehensive_report(
                session_id=session_id,
                export_path=str(export_path),
                analysis_results=analysis_results,
            )
        
        elif request.export_type == "metadata":
            # Export metadata
            data_file = (
                db.query(DataFile)
                .filter(DataFile.session_id == session_id)
                .filter(DataFile.file_type == "metadata")
                .first()
            )
            if not data_file:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No metadata file found",
                )
            export_path = export_dir / f"metadata.{request.format}"
            export_data(data_file.file_path, str(export_path), request.format, request.parameters)
        
        if not export_path or not export_path.exists():
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Export failed: output file not created",
            )
        
        file_size = export_path.stat().st_size
        # A result export names its job, so that two result exports of one
        # session can be told apart when downloaded
        export_id = (
            f"{session_id}_result_{request.job_id}_{request.format}"
            if request.export_type == "result"
            else f"{session_id}_{request.export_type}_{request.format}"
        )
        
        return ExportResponse(
            export_id=export_id,
            session_id=session_id,
            export_type=request.export_type,
            format=request.format,
            file_path=str(export_path),
            file_size=file_size,
            download_url=(
                f"/api/v1/sessions/{session_id}/export/download"
                f"?export_id={export_id}&file={quote(export_path.name)}"
            ),
            status="success",
            message="Export completed successfully",
        )
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Export failed for session {session_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Export failed: {str(e)}",
        )


@router.post(
    "/sessions/{session_id}/export/report",
    status_code=status.HTTP_200_OK,
    responses={404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
async def download_report(
    session_id: str,
    db: DBSession = Depends(get_db),
):
    """Generate and download a comprehensive PDF report."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session {session_id} not found",
        )
    
    try:
        export_dir = Path(settings.UPLOAD_DIR) / session_id / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        export_path = export_dir / f"report_{session_id}.pdf"
        
        jobs = (
            db.query(AnalysisJob)
            .filter(AnalysisJob.session_id == session_id)
            .filter(AnalysisJob.status == "completed")
            .order_by(AnalysisJob.created_at)
            .all()
        )
        analysis_results = []
        for job in jobs:
            if job.result_data:
                analysis_results.append({
                    "test_method": job.job_type,
                    "parameters": job.parameters,
                    **job.result_data,
                })
        
        # Gather preprocessing info from data files
        data_files = db.query(DataFile).filter(DataFile.session_id == session_id).all()
        preprocessing_info = {}
        for df in data_files:
            ft = df.file_type
            if ft == 'filtered_feature_table':
                preprocessing_info['filtering'] = 'Applied (filtered_feature_table)'
            elif ft == 'normalized_tss':
                preprocessing_info['normalization'] = 'TSS (Total Sum Scaling)'
            elif ft == 'normalized_rarefaction':
                preprocessing_info['normalization'] = 'Rarefaction'
            elif ft == 'normalized_clr':
                preprocessing_info['normalization'] = 'CLR (Centered Log-Ratio)'
            elif ft == 'normalized_css':
                preprocessing_info['normalization'] = 'CSS (Cumulative Sum Scaling)'
        
        from app.services.export_service import generate_comprehensive_report
        try:
            generate_comprehensive_report(
                session_id=session_id,
                export_path=str(export_path),
                analysis_results=analysis_results,
                preprocessing_info=preprocessing_info,
            )
        except Exception as e:
            import traceback
            logger.error(f"Report generation traceback:\n{traceback.format_exc()}")
            raise
        
        return FileResponse(
            path=str(export_path),
            filename=f"Meta2bAnalyst_Report_{session_id}.pdf",
            media_type="application/pdf",
        )
    
    except Exception as e:
        logger.error(f"Report generation failed for session {session_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Report generation failed: {str(e)}",
        )


def _match_export(export_dir: Path, session_id: str, export_id: str) -> Optional[Path]:
    """The file an ``export_id`` names: ``{session_id}_{type}_{format}``, with
    the job id in front of the format for results. None when the id is not
    this session's or names no file."""
    prefix = f"{session_id}_"
    if not export_id.startswith(prefix):
        return None
    tokens = export_id[len(prefix):].split("_")
    if len(tokens) < 2:
        return None
    export_type, export_format = tokens[0], tokens[-1]
    if export_type == "result":
        # "<job>_<format>" names one export; a result id without the job
        # (older responses) takes the newest result of that format
        pattern = f"result_{tokens[1]}.{export_format}" if len(tokens) == 3 else f"result_*.{export_format}"
    elif export_type in _EXPORT_PREFIX:
        # the report route's own PDF is "report_<session>.pdf"
        pattern = f"{_EXPORT_PREFIX[export_type]}*.{export_format}"
    else:
        return None
    if not export_dir.is_dir():
        return None
    matches = [p for p in export_dir.iterdir() if p.is_file() and fnmatch.fnmatchcase(p.name, pattern)]
    return max(matches, key=lambda p: p.stat().st_mtime) if matches else None


@router.get("/sessions/{session_id}/export/download")
async def download_export(
    session_id: str,
    export_id: Optional[str] = None,
    file: Optional[str] = None,
    db: DBSession = Depends(get_db),
):
    """Download an exported file.

    ``file`` is the file name the export response's ``download_url`` carries
    and picks that export. A caller that only passes ``export_id`` gets the
    file that id names (the newest one, for a result id without a job). The
    handler used to ignore both and answer with the newest file in the
    folder, so downloading a result after generating the PDF report returned
    the report.
    """
    export_dir = Path(settings.UPLOAD_DIR) / session_id / "exports"

    target = None
    if file:
        # The name only: a path never leaves the session's export folder
        candidate = export_dir / Path(file).name
        if candidate.is_file():
            target = candidate
    elif export_id:
        target = _match_export(export_dir, session_id, export_id)

    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Export file not found",
        )

    return FileResponse(
        path=str(target),
        filename=target.name,
        media_type="application/octet-stream",
    )
