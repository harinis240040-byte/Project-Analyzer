"""
Unit tests for ZIP safety: path traversal rejection, size limits, and
basic extraction correctness.
"""
import os
import zipfile

import pytest

from app.config import Settings
from app.utils.safe_zip import UnsafeZipError, safe_extract_zip


@pytest.fixture
def settings():
    return Settings(
        gemini_api_key="test-key",
        max_zip_size_mb=10,
        max_extracted_size_mb=50,
        max_files_in_zip=100,
        max_file_read_kb=64,
    )


def _make_zip(tmp_path, entries: dict[str, bytes], filename="test.zip"):
    zip_path = tmp_path / filename
    with zipfile.ZipFile(zip_path, "w") as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return str(zip_path)


def test_rejects_path_traversal(tmp_path, settings):
    zip_path = _make_zip(tmp_path, {"../../etc/passwd": b"malicious"})
    dest = str(tmp_path / "extracted")
    with pytest.raises(UnsafeZipError, match="Unsafe path"):
        safe_extract_zip(zip_path, dest, settings)


def test_rejects_absolute_path(tmp_path, settings):
    zip_path = _make_zip(tmp_path, {"/etc/passwd": b"malicious"})
    dest = str(tmp_path / "extracted")
    with pytest.raises(UnsafeZipError):
        safe_extract_zip(zip_path, dest, settings)


def test_rejects_empty_zip(tmp_path, settings):
    zip_path = tmp_path / "empty.zip"
    zip_path.write_bytes(b"")
    with pytest.raises(UnsafeZipError, match="empty"):
        safe_extract_zip(str(zip_path), str(tmp_path / "extracted"), settings)


def test_rejects_too_many_files(tmp_path, settings):
    entries = {f"file_{i}.py": b"print('hi')" for i in range(150)}
    zip_path = _make_zip(tmp_path, entries)
    with pytest.raises(UnsafeZipError, match="too many entries"):
        safe_extract_zip(zip_path, str(tmp_path / "extracted"), settings)


def test_valid_zip_extracts_successfully(tmp_path, settings):
    entries = {
        "main.py": b"print('hello world')",
        "requirements.txt": b"fastapi==0.115.0\nuvicorn==0.30.6\n",
        "README.md": b"# My Project\nThis is a test project.",
    }
    zip_path = _make_zip(tmp_path, entries)
    result = safe_extract_zip(zip_path, str(tmp_path / "extracted"), settings)

    assert result.total_files == 3
    assert "main.py" in result.file_tree
    assert "requirements.txt" in result.file_tree
    assert any(f.rel_path == "main.py" for f in result.files)


def test_rejects_oversized_zip(tmp_path, settings):
    zip_path = _make_zip(tmp_path, {"big.txt": b"x" * 1000})
    # Force a tiny limit to trigger the size check
    tiny_settings = Settings(
        gemini_api_key="test-key",
        max_zip_size_mb=0,  # effectively 0 MB allowed
        max_extracted_size_mb=50,
        max_files_in_zip=100,
    )
    with pytest.raises(UnsafeZipError, match="too large"):
        safe_extract_zip(zip_path, str(tmp_path / "extracted"), tiny_settings)


def test_nested_directories_extract_correctly(tmp_path, settings):
    entries = {
        "src/app/main.py": b"# entrypoint",
        "src/app/models/user.py": b"class User: pass",
    }
    zip_path = _make_zip(tmp_path, entries)
    result = safe_extract_zip(zip_path, str(tmp_path / "extracted"), settings)
    assert "src/app/main.py" in result.file_tree
    assert "src/app/models/user.py" in result.file_tree
