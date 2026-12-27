"""
Meta2bAnalyst - File Storage Utility
Handles file operations, storage paths, and cleanup.
"""
import logging
import shutil
from pathlib import Path
from typing import List

from app.config import settings

logger = logging.getLogger(__name__)


def get_session_upload_dir(session_id: str) -> Path:
    """Get the upload directory for a session."""
    session_dir = Path(settings.UPLOAD_DIR) / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    return session_dir


def list_session_files(session_id: str) -> List[Path]:
    """List all files in a session directory."""
    session_dir = get_session_upload_dir(session_id)
    if not session_dir.exists():
        return []
    return [f for f in session_dir.rglob("*") if f.is_file()]


def delete_session_files(session_id: str) -> bool:
    """Delete all files associated with a session."""
    session_dir = Path(settings.UPLOAD_DIR) / session_id
    if session_dir.exists():
        try:
            shutil.rmtree(session_dir)
            logger.info(f"Deleted session directory: {session_dir}")
            return True
        except Exception as e:
            logger.error(f"Failed to delete session directory {session_dir}: {e}")
            return False
    return True


def sanitize_filename(filename: str) -> str:
    """Sanitize a filename for safe storage."""
    # Remove or replace unsafe characters
    unsafe_chars = '<>:"/\\|?*'
    for char in unsafe_chars:
        filename = filename.replace(char, '_')
    return filename.strip()


