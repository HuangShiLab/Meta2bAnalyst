"""Tests for file_storage.py utility module."""
from app.utils.file_storage import (
    delete_session_files,
    get_session_upload_dir,
    list_session_files,
    sanitize_filename,
)


class TestFileStorage:
    """Test suite for file storage utilities."""

    def test_get_session_upload_dir(self):
        session_dir = get_session_upload_dir("test-session")
        assert session_dir.exists()
        assert session_dir.name == "test-session"

    def test_list_session_files(self):
        session_dir = get_session_upload_dir("test-session")
        (session_dir / "sub").mkdir(exist_ok=True)
        (session_dir / "a.txt").write_bytes(b"a")
        (session_dir / "sub" / "b.txt").write_bytes(b"b")
        assert len(list_session_files("test-session")) >= 2

    def test_list_session_files_nonexistent(self):
        files = list_session_files("nonexistent-session-12345")
        assert files == []

    def test_delete_session_files(self):
        session_dir = get_session_upload_dir("test-del")
        session_dir.mkdir(parents=True, exist_ok=True)
        (session_dir / "file.txt").write_bytes(b"data")
        assert delete_session_files("test-del") is True
        # Directory may or may not exist after deletion
        assert not (session_dir / "file.txt").exists()

    def test_delete_session_files_nonexistent(self):
        assert delete_session_files("nonexistent-session-12345") is True

    def test_sanitize_filename(self):
        assert sanitize_filename("<bad>:name*.txt") == "_bad__name_.txt"
