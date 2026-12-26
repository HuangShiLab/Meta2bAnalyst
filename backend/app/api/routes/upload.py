"""
Meta2bAnalyst - File Upload API Routes
Supports chunked upload for large files and progress tracking.
"""
import logging
import os
import shutil
from pathlib import Path
from typing import List, Optional

import aiofiles
import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy import func
from sqlalchemy.orm import Session as DBSession

from app.config import settings
from app.database import get_db
from app.models import DataFile, Session as SessionModel
from app.schemas import ErrorResponse, UploadListResponse, UploadResponse
from app.services.data_parser import detect_file_format, parse_data_file
from app.services.orientation import OrientationError, resolve_feature_table
from app.utils.file_storage import sanitize_filename

logger = logging.getLogger(__name__)
router = APIRouter()

# Chunk upload state storage (in-memory; for production use Redis or DB)
_chunk_uploads: dict[str, dict] = {}

FEATURE_TABLE_TYPES = (
    "feature_table", "biom", "shared", "microbiome", "metabolome", "metaphlan", "humann3",
    # Function-gene tables are features x samples too; without orientation
    # detection they can be stored transposed.
    "function",
)


def get_file_extension(filename: str) -> str:
    """Extract file extension from filename."""
    return Path(filename).suffix.lower()


def validate_file_extension(filename: str) -> bool:
    """Check if file extension is allowed."""
    ext = get_file_extension(filename)
    return ext in settings.ALLOWED_EXTENSIONS


def _user_used_bytes(user_id: int, db: DBSession) -> int:
    """Total bytes stored by every session this user owns."""
    total = (
        db.query(func.coalesce(func.sum(DataFile.file_size), 0))
        .join(SessionModel, DataFile.session_id == SessionModel.id)
        .filter(SessionModel.user_id == user_id)
        .scalar()
    )
    return int(total or 0)


def _enforce_quota(request: Request, session: SessionModel, incoming_bytes: int, db: DBSession) -> None:
    """Reject the upload when it would push the owner past their quota.

    Only applies to owned sessions: shared/demo sessions (user_id NULL) are
    seeded by the deployment and do not consume student quotas, and admins
    are exempt. With AUTH_REQUIRED off there is no request user and no quota.
    """
    user = getattr(request.state, "user", None)
    if not user or user.role == "admin" or session.user_id != user.id:
        return
    quota_mb = user.quota_mb or settings.USER_QUOTA_MB
    used = _user_used_bytes(user.id, db)
    if used + incoming_bytes > quota_mb * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(
                f"Storage quota exceeded: {used / 1024 / 1024:.1f} MB of "
                f"{quota_mb} MB already used; this file needs "
                f"{incoming_bytes / 1024 / 1024:.1f} MB. Delete old sessions "
                f"or ask the administrator for a larger quota."
            ),
        )


def _load_session_metadata(session_id: str, db: DBSession) -> Optional[pd.DataFrame]:
    """Load this session's metadata table, if one has already been uploaded."""
    record = (
        db.query(DataFile)
        .filter(DataFile.session_id == session_id)
        .filter(DataFile.file_type == "metadata")
        .order_by(DataFile.id.desc())
        .first()
    )
    if not record:
        return None
    try:
        df, _ = parse_data_file(Path(record.file_path), "metadata")
        return df
    except Exception as e:  # metadata is advisory here; never block an upload on it
        logger.warning(f"Could not parse metadata for session {session_id}: {e}")
        return None


def _describe_upload(
    df: pd.DataFrame,
    file_type: str,
    session_id: str,
    db: DBSession,
) -> dict:
    """Derive sample/feature counts and names for a parsed upload.

    Feature tables are first put into canonical features x samples orientation
    (against the session metadata when available). Without this the recorded
    sample_names can be taxon names -- e.g. a 261-sample x 44-genus table was
    stored as "44 samples" named Genus_0..Genus_43.
    """
    orientation = None
    if file_type in FEATURE_TABLE_TYPES:
        try:
            df, report = resolve_feature_table(
                df, _load_session_metadata(session_id, db), name=file_type
            )
            orientation = report.to_dict()
        except OrientationError as e:
            # Record the file anyway; analyses will re-check and fail loudly.
            logger.warning(f"Orientation unresolved for {file_type} upload: {e}")
            orientation = {"confidence": "unresolved", "warnings": [str(e)]}

    if file_type == "metadata":
        sample_names, feature_names = list(df.index), list(df.columns)
    elif file_type == "taxonomy":
        # an annotation table has features but no samples
        sample_names, feature_names = [], list(df.index)
    elif file_type in ("strain", "tag2bmap") and "sample_id" in df.columns:
        # long format: one row per sample x species x strain
        sample_names = sorted(df["sample_id"].astype(str).unique().tolist())
        feature_names = [
            f"{s} | {t}" for (s, t) in sorted(set(zip(df.get("species", ""), df.get("strain", ""))))
        ] if "species" in df.columns and "strain" in df.columns else []
    else:
        sample_names, feature_names = list(df.columns), list(df.index)

    return {
        "row_count": len(df),
        "column_count": len(df.columns),
        "sample_count": len(sample_names),
        "feature_count": len(feature_names),
        "sample_names": [str(s) for s in sample_names],
        "feature_names": [str(f) for f in feature_names],
        "extra_metadata": {"orientation": orientation} if orientation else None,
    }


def _describe_or_refuse(
    file_path: Path,
    file_type: str,
    original_name: str,
    session_id: str,
    db: DBSession,
    use_chunks: bool = False,
) -> dict:
    """Describe a saved upload, or refuse it.

    A file that could not be parsed -- or parsed to no rows -- used to be
    recorded anyway and answered "File uploaded successfully"; the user met
    the failure later, as a table of 0 rows or a page finding no feature
    table. It is refused here instead, and the saved copy is removed so that
    nothing half-usable stays in the session.
    """
    try:
        df, _ = parse_data_file(file_path, file_type, use_chunks=use_chunks)
        if df is None or len(df) == 0:
            raise ValueError("the file parsed to a table with 0 rows")
    except Exception as parse_error:
        logger.warning(f"File parsing failed for {original_name}: {parse_error}")
        file_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Could not read '{original_name}' as a {file_type} table: {parse_error}. "
                "The file was not added to the session. Check that it is a table in the "
                "format of the selected pipeline and that the data type is the right one."
            ),
        )
    try:
        return _describe_upload(df, file_type, session_id, db)
    except Exception as describe_error:
        # the table itself is usable; only its description failed
        logger.warning(f"Could not describe {original_name}: {describe_error}")
        return {}


async def save_upload_file(
    upload_file: UploadFile,
    session_id: str,
    file_type: str,
) -> Path:
    """Save uploaded file to disk."""
    session_dir = Path(settings.UPLOAD_DIR) / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    
    # Sanitize filename
    original_name = Path(upload_file.filename).name
    safe_name = f"{file_type}_{original_name}"
    file_path = session_dir / safe_name
    
    # Save file
    with open(file_path, "wb") as f:
        content = await upload_file.read()
        f.write(content)
    
    return file_path


# ─────────────────────────────── Chunked Upload

@router.post(
    "/sessions/{session_id}/upload-chunk",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def upload_chunk(
    session_id: str,
    chunk: UploadFile = File(...),
    upload_id: str = Form(..., description="Unique upload identifier (UUID)"),
    chunk_index: int = Form(..., ge=0, description="Chunk index starting from 0"),
    total_chunks: int = Form(..., ge=1, description="Total number of chunks"),
    file_type: str = Form(..., description="File type: feature_table, biom, shared, microbiome, metabolome, metaphlan, humann3, function (functional gene table), taxonomy, metadata, strain"),
    original_filename: str = Form(..., description="Original filename"),
    db: DBSession = Depends(get_db),
):
    """Upload a single chunk of a large file.
    
    Client must call /upload-chunk-complete after all chunks are uploaded.
    """
    # Validate session
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session {session_id} not found",
        )
    
    if not validate_file_extension(original_filename):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File type not allowed. Allowed: {', '.join(settings.ALLOWED_EXTENSIONS)}",
        )
    
    # Initialize chunk upload state
    upload_key = f"{session_id}:{upload_id}"
    if upload_key not in _chunk_uploads:
        _chunk_uploads[upload_key] = {
            "upload_id": upload_id,
            "session_id": session_id,
            "file_type": file_type,
            "original_filename": original_filename,
            "total_chunks": total_chunks,
            "received_chunks": set(),
            "chunk_dir": Path(settings.UPLOAD_DIR) / session_id / "chunks" / upload_id,
        }
        _chunk_uploads[upload_key]["chunk_dir"].mkdir(parents=True, exist_ok=True)
    
    upload_state = _chunk_uploads[upload_key]
    
    # Save chunk to disk
    chunk_path = upload_state["chunk_dir"] / f"chunk_{chunk_index:05d}"
    try:
        async with aiofiles.open(chunk_path, "wb") as f:
            content = await chunk.read()
            await f.write(content)
        upload_state["received_chunks"].add(chunk_index)
    except Exception as e:
        logger.error(f"Failed to save chunk {chunk_index} for upload {upload_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save chunk: {str(e)}",
        )
    
    received = len(upload_state["received_chunks"])
    progress = int((received / total_chunks) * 100)
    
    logger.info(f"Chunk upload {upload_id}: chunk {chunk_index + 1}/{total_chunks} ({progress}%)")
    
    return {
        "upload_id": upload_id,
        "chunk_index": chunk_index,
        "received_chunks": received,
        "total_chunks": total_chunks,
        "progress": progress,
        "status": "chunk_received" if received < total_chunks else "complete",
    }


@router.post(
    "/sessions/{session_id}/upload-chunk-complete",
    response_model=UploadResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def complete_chunk_upload(
    session_id: str,
    http_request: Request,
    upload_id: str = Form(..., description="Upload ID from chunked upload"),
    db: DBSession = Depends(get_db),
):
    """Complete a chunked upload by assembling all chunks into a single file."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session {session_id} not found",
        )
    
    upload_key = f"{session_id}:{upload_id}"
    if upload_key not in _chunk_uploads:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Upload {upload_id} not found. Start chunked upload first.",
        )
    
    upload_state = _chunk_uploads[upload_key]
    total_chunks = upload_state["total_chunks"]
    received = upload_state["received_chunks"]
    
    if len(received) < total_chunks:
        missing = [i for i in range(total_chunks) if i not in received]
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Incomplete upload. Missing chunks: {missing}",
        )
    
    # Assemble chunks. Both components are attacker-controlled form fields, so
    # strip any directory part before joining -- otherwise an original_filename
    # of "../../etc/x" escapes the session directory.
    session_dir = Path(settings.UPLOAD_DIR) / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    safe_type = sanitize_filename(Path(str(upload_state["file_type"])).name)
    safe_original = sanitize_filename(Path(str(upload_state["original_filename"])).name)
    file_path = session_dir / f"{safe_type}_{safe_original}"
    
    try:
        with open(file_path, "wb") as out_f:
            for i in range(total_chunks):
                chunk_path = upload_state["chunk_dir"] / f"chunk_{i:05d}"
                with open(chunk_path, "rb") as chunk_f:
                    shutil.copyfileobj(chunk_f, out_f)
        
        # Clean up chunks
        shutil.rmtree(upload_state["chunk_dir"], ignore_errors=True)
        del _chunk_uploads[upload_key]
        
        logger.info(f"Assembled chunked upload {upload_id} into {file_path}")
    except Exception as e:
        logger.error(f"Failed to assemble chunks for upload {upload_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to assemble file: {str(e)}",
        )
    
    # Parse and record
    file_size = os.path.getsize(file_path)
    try:
        _enforce_quota(http_request, session, file_size, db)
    except HTTPException:
        # Over quota: the assembled file must not linger on disk unrecorded.
        file_path.unlink(missing_ok=True)
        raise
    described = _describe_or_refuse(
        file_path, upload_state["file_type"], upload_state["original_filename"], session_id, db,
        use_chunks=True,
    )

    data_file = DataFile(
        session_id=session_id,
        file_type=upload_state["file_type"],
        file_path=str(file_path),
        original_name=upload_state["original_filename"],
        file_size=file_size,
        row_count=described.get("row_count"),
        column_count=described.get("column_count"),
        sample_count=described.get("sample_count"),
        feature_count=described.get("feature_count"),
        sample_names=described.get("sample_names"),
        feature_names=described.get("feature_names"),
        extra_metadata=described.get("extra_metadata"),
    )
    db.add(data_file)
    db.commit()
    db.refresh(data_file)
    
    session.status = "uploading"
    db.commit()
    
    return UploadResponse(
        file_id=data_file.id,
        session_id=session_id,
        file_type=upload_state["file_type"],
        original_name=upload_state["original_filename"],
        file_size=file_size,
        row_count=described.get("row_count"),
        column_count=described.get("column_count"),
        sample_count=described.get("sample_count"),
        feature_count=described.get("feature_count"),
        sample_names=described.get("sample_names"),
        status="success",
        message="Chunked upload completed successfully",
    )


@router.get(
    "/uploads/{upload_id}/progress",
    responses={404: {"model": ErrorResponse}},
)
async def get_upload_progress(upload_id: str, session_id: str):
    """Get upload progress for a chunked upload."""
    upload_key = f"{session_id}:{upload_id}"
    if upload_key not in _chunk_uploads:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Upload {upload_id} not found",
        )
    
    upload_state = _chunk_uploads[upload_key]
    received = len(upload_state["received_chunks"])
    total = upload_state["total_chunks"]
    
    return {
        "upload_id": upload_id,
        "received_chunks": received,
        "total_chunks": total,
        "progress": int((received / total) * 100),
        "missing_chunks": [i for i in range(total) if i not in upload_state["received_chunks"]],
    }


@router.post(
    "/sessions/{session_id}/upload",
    response_model=UploadResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def upload_file(
    session_id: str,
    http_request: Request,
    file_type: str = Form(..., description="File type: feature_table, biom, shared, microbiome, metabolome, metaphlan, humann3, function (functional gene table), taxonomy, metadata, strain"),
    file: UploadFile = File(...),
    db: DBSession = Depends(get_db),
):
    """Upload a data file to a session."""
    # Validate session exists
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session {session_id} not found",
        )
    
    # Validate file
    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No file provided",
        )
    
    if not validate_file_extension(file.filename):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File type not allowed. Allowed: {', '.join(settings.ALLOWED_EXTENSIONS)}",
        )
    
    # Check file size
    file_content = await file.read()
    file_size = len(file_content)
    if file_size > settings.MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File size exceeds maximum of {settings.MAX_FILE_SIZE / 1024 / 1024}MB",
        )

    _enforce_quota(http_request, session, file_size, db)
    
    # Reset file position for saving
    await file.seek(0)
    
    try:
        # Save file to disk
        file_path = await save_upload_file(file, session_id, file_type)
        
        # Parse file to derive sample/feature structure (or refuse the file)
        described = _describe_or_refuse(file_path, file_type, file.filename, session_id, db)

        # Create database record
        data_file = DataFile(
            session_id=session_id,
            file_type=file_type,
            file_path=str(file_path),
            original_name=file.filename,
            file_size=file_size,
            row_count=described.get("row_count"),
            column_count=described.get("column_count"),
            sample_count=described.get("sample_count"),
            feature_count=described.get("feature_count"),
            sample_names=described.get("sample_names"),
            feature_names=described.get("feature_names"),
            extra_metadata=described.get("extra_metadata"),
        )
        db.add(data_file)
        db.commit()
        db.refresh(data_file)
        
        # Update session status
        session.status = "uploading"
        db.commit()
        
        logger.info(f"Uploaded file {file.filename} to session {session_id} as {file_type}")
        
        return UploadResponse(
            file_id=data_file.id,
            session_id=session_id,
            file_type=file_type,
            original_name=file.filename,
            file_size=file_size,
            row_count=described.get("row_count"),
            column_count=described.get("column_count"),
            sample_count=described.get("sample_count"),
            feature_count=described.get("feature_count"),
            sample_names=described.get("sample_names"),
            status="success",
            message="File uploaded successfully",
        )
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to upload file for session {session_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to upload file: {str(e)}",
        )


@router.get(
    "/sessions/{session_id}/files",
    response_model=UploadListResponse,
    responses={404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
async def list_files(
    session_id: str,
    db: DBSession = Depends(get_db),
):
    """List all uploaded files for a session."""
    session = db.query(SessionModel).filter(SessionModel.id == session_id).first()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session {session_id} not found",
        )
    
    files = db.query(DataFile).filter(DataFile.session_id == session_id).all()
    return UploadListResponse(
        files=[
            UploadResponse(
                file_id=f.id,
                session_id=f.session_id,
                file_type=f.file_type,
                original_name=f.original_name or "unknown",
                file_size=f.file_size or 0,
                row_count=f.row_count,
                column_count=f.column_count,
                sample_count=f.sample_count,
                feature_count=f.feature_count,
                sample_names=f.sample_names,
                status="success",
                message="File available",
            )
            for f in files
        ]
    )
