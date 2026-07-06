"""
Safe ZIP extraction.

Guards against:
  - path traversal ("../../etc/passwd", absolute paths, drive letters)
  - zip bombs (huge uncompressed size relative to compressed size)
  - too many files
  - symlink escapes
  - overall extracted-size / file-count ceilings (configurable)

Never trusts the ZIP's internal paths or size metadata without re-checking.
"""
from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass, field

from app.config import Settings


class UnsafeZipError(ValueError):
    """Raised when a ZIP fails any safety check. Caller maps this to HTTP 400."""


@dataclass
class ExtractedFile:
    rel_path: str
    size_bytes: int
    content: str  # truncated text content (best-effort decode)
    is_truncated: bool


@dataclass
class ExtractionResult:
    root_dir: str
    files: list[ExtractedFile] = field(default_factory=list)
    file_tree: list[str] = field(default_factory=list)
    total_files: int = 0
    total_bytes: int = 0


_TEXT_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rb", ".php", ".c", ".cpp",
    ".h", ".hpp", ".cs", ".rs", ".kt", ".swift", ".sql", ".sh", ".yml", ".yaml",
    ".json", ".md", ".txt", ".toml", ".ini", ".cfg", ".env.example", ".html", ".css",
    ".scss", ".vue", ".svelte", ".gradle", ".xml",
}

_DEP_FILES = {
    "requirements.txt": "pip",
    "pyproject.toml": "poetry/pip",
    "package.json": "npm",
    "pom.xml": "maven",
    "build.gradle": "gradle",
    "Gemfile": "bundler",
    "go.mod": "go modules",
    "Cargo.toml": "cargo",
}


def _is_safe_member_name(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\"):
        return False
    if ":" in name:  # Windows drive letter, e.g. C:\
        return False
    normalized = os.path.normpath(name)
    if normalized.startswith("..") or normalized.startswith(os.sep):
        return False
    parts = normalized.split(os.sep)
    if ".." in parts:
        return False
    return True


def safe_extract_zip(zip_path: str, dest_dir: str, settings: Settings) -> ExtractionResult:
    """
    Extract `zip_path` into `dest_dir` after validating every member.
    Raises UnsafeZipError on any violation. Caller is responsible for
    cleaning up dest_dir afterwards (it's meant to be a throwaway temp dir).
    """
    max_zip_bytes = settings.max_zip_size_mb * 1024 * 1024
    max_extracted_bytes = settings.max_extracted_size_mb * 1024 * 1024
    max_files = settings.max_files_in_zip

    if not os.path.exists(zip_path):
        raise UnsafeZipError("ZIP file not found on disk")

    zip_size = os.path.getsize(zip_path)
    if zip_size == 0:
        raise UnsafeZipError("Uploaded ZIP is empty")
    if zip_size > max_zip_bytes:
        raise UnsafeZipError(
            f"ZIP file too large ({zip_size / 1024 / 1024:.1f} MB > {settings.max_zip_size_mb} MB limit)"
        )

    if not zipfile.is_zipfile(zip_path):
        raise UnsafeZipError("File is not a valid ZIP archive")

    os.makedirs(dest_dir, exist_ok=True)
    result = ExtractionResult(root_dir=dest_dir)

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()

        if len(infos) == 0:
            raise UnsafeZipError("ZIP archive contains no files")
        if len(infos) > max_files:
            raise UnsafeZipError(f"ZIP contains too many entries ({len(infos)} > {max_files} limit)")

        running_uncompressed = 0
        for info in infos:
            # Reject path traversal / absolute paths / drive letters up front.
            if not _is_safe_member_name(info.filename):
                raise UnsafeZipError(f"Unsafe path in ZIP entry rejected: {info.filename!r}")

            # Reject symlinks (unix mode bits, top 4 bits == 0xA for symlink in external_attr)
            mode = (info.external_attr >> 16) & 0xFFFF
            is_symlink = (mode & 0o170000) == 0o120000
            if is_symlink:
                raise UnsafeZipError(f"Symlink entries are not allowed: {info.filename!r}")

            running_uncompressed += info.file_size
            if running_uncompressed > max_extracted_bytes:
                raise UnsafeZipError(
                    f"Extracted size exceeds limit ({settings.max_extracted_size_mb} MB) — "
                    f"possible zip bomb"
                )

            # Guard against absurd compression ratios (classic zip-bomb signature)
            if info.compress_size > 0:
                ratio = info.file_size / max(info.compress_size, 1)
                if ratio > 1000 and info.file_size > 10 * 1024 * 1024:
                    raise UnsafeZipError(f"Suspicious compression ratio in entry: {info.filename!r}")

        # Second pass: actually extract, re-validating the resolved path stays inside dest_dir.
        dest_real = os.path.realpath(dest_dir)
        for info in infos:
            if info.is_dir():
                continue
            target_path = os.path.realpath(os.path.join(dest_dir, info.filename))
            if not target_path.startswith(dest_real + os.sep) and target_path != dest_real:
                raise UnsafeZipError(f"Path traversal detected on extraction: {info.filename!r}")

            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            with zf.open(info) as src, open(target_path, "wb") as dst:
                dst.write(src.read())

            rel_path = os.path.relpath(target_path, dest_real).replace(os.sep, "/")
            result.file_tree.append(rel_path)
            result.total_files += 1
            result.total_bytes += info.file_size

    # Best-effort read of text-like files, truncated per-file for prompt budget.
    max_read_bytes = settings.max_file_read_kb * 1024
    for rel_path in result.file_tree:
        _, ext = os.path.splitext(rel_path)
        basename = os.path.basename(rel_path)
        if ext.lower() not in _TEXT_EXTENSIONS and basename not in _DEP_FILES:
            continue
        abs_path = os.path.join(dest_dir, rel_path)
        try:
            with open(abs_path, "rb") as f:
                raw = f.read(max_read_bytes + 1)
            truncated = len(raw) > max_read_bytes
            raw = raw[:max_read_bytes]
            text = raw.decode("utf-8", errors="replace")
            result.files.append(
                ExtractedFile(rel_path=rel_path, size_bytes=os.path.getsize(abs_path),
                               content=text, is_truncated=truncated)
            )
        except OSError:
            continue

    return result


def detect_dependencies(extraction: ExtractionResult):
    """Scan extracted files for known dependency manifests and parse package names lightly."""
    from app.models.schemas import DependencyInfo
    deps: list[DependencyInfo] = []

    for f in extraction.files:
        basename = os.path.basename(f.rel_path)
        if basename not in _DEP_FILES:
            continue
        manager = _DEP_FILES[basename]
        packages: list[str] = []
        try:
            if basename == "requirements.txt":
                for line in f.content.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        pkg = line.split("==")[0].split(">=")[0].split("<=")[0].split("~=")[0].strip()
                        if pkg:
                            packages.append(pkg)
            elif basename == "package.json":
                import json as _json
                data = _json.loads(f.content)
                packages.extend((data.get("dependencies") or {}).keys())
                packages.extend((data.get("devDependencies") or {}).keys())
            else:
                packages.append("(see file for details)")
        except Exception:
            packages.append("(unparsed — see raw file)")

        deps.append(DependencyInfo(source_file=f.rel_path, manager=manager, packages=packages))

    return deps


def language_histogram(extraction: ExtractionResult) -> dict[str, int]:
    hist: dict[str, int] = {}
    for rel_path in extraction.file_tree:
        _, ext = os.path.splitext(rel_path)
        if not ext:
            continue
        hist[ext] = hist.get(ext, 0) + 1
    return dict(sorted(hist.items(), key=lambda kv: -kv[1]))