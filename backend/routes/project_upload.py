"""Safe static analysis of uploaded Python files without executing submitted code."""

import io
from pathlib import PurePosixPath
import stat
from typing import Dict, List
from uuid import uuid4
import zipfile

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from backend.core.config import MAX_REPO_FILES, MAX_REPO_TOTAL_CHARS
from backend.models import User
from backend.services.auth_service import get_current_user
from backend.services.import_pipeline import (
    inspect_repository_files,
    run_import_pipeline,
)
from backend.schemas.requests import RepositoryFileInput

router = APIRouter(prefix="/api/projects", tags=["Projects"])
MAX_UPLOAD_BYTES = MAX_REPO_TOTAL_CHARS
IGNORED_ARCHIVE_PARTS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    ".pytest_cache",
    ".mypy_cache",
}


def _safe_path(value: str) -> str:
    if not value or "\\" in value or ":" in value:
        raise HTTPException(status_code=400, detail="Uploaded file contains an unsafe path.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise HTTPException(status_code=400, detail="Uploaded file contains an unsafe path.")
    return str(path)


def _read_python_file(path: str, raw: bytes) -> RepositoryFileInput:
    if not path.lower().endswith((".py", ".pyw")):
        raise HTTPException(status_code=400, detail="Only Python source files are supported.")
    if not raw.strip():
        raise HTTPException(status_code=400, detail=f"Python source file '{path}' is empty.")
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"{path} must be UTF-8 encoded.") from exc
    if "\x00" in content:
        raise HTTPException(status_code=400, detail=f"{path} contains binary data, not Python source.")
    return RepositoryFileInput(path=path, content=content, language="python")


async def _collect_files(uploads: List[UploadFile]) -> List[RepositoryFileInput]:
    if not uploads or len(uploads) > MAX_REPO_FILES:
        raise HTTPException(status_code=413, detail=f"Upload must contain 1-{MAX_REPO_FILES} files.")
    files: List[RepositoryFileInput] = []
    seen_paths = set()
    total_bytes = 0

    for upload in uploads:
        raw = await upload.read(MAX_UPLOAD_BYTES + 1)
        total_bytes += len(raw)
        if total_bytes > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Uploaded content exceeds the repository size limit.")
        name = upload.filename or ""
        if name.lower().endswith(".zip"):
            try:
                archive = zipfile.ZipFile(io.BytesIO(raw))
            except zipfile.BadZipFile as exc:
                raise HTTPException(status_code=400, detail="The uploaded ZIP archive is invalid.") from exc
            with archive:
                entries = [item for item in archive.infolist() if not item.is_dir()]
                if len(entries) > MAX_REPO_FILES:
                    raise HTTPException(status_code=413, detail="ZIP archive contains too many files.")
                for entry in entries:
                    path = _safe_path(entry.filename)
                    if any(part.casefold() in IGNORED_ARCHIVE_PARTS for part in PurePosixPath(path).parts):
                        continue
                    mode = entry.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        raise HTTPException(status_code=400, detail="Symbolic links are not allowed in ZIP uploads.")
                    if not path.lower().endswith((".py", ".pyw")):
                        continue
                    if entry.file_size > MAX_UPLOAD_BYTES or total_bytes + entry.file_size > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail="Uncompressed ZIP content exceeds the repository size limit.")
                    try:
                        content = archive.read(entry)
                    except (RuntimeError, NotImplementedError, zipfile.BadZipFile) as exc:
                        raise HTTPException(status_code=400, detail="Unable to read a file in the ZIP archive.") from exc
                    total_bytes += len(content)
                    if path in seen_paths:
                        raise HTTPException(status_code=400, detail="Upload contains duplicate file paths.")
                    seen_paths.add(path)
                    files.append(_read_python_file(path, content))
                    if len(files) > MAX_REPO_FILES:
                        raise HTTPException(status_code=413, detail="Upload contains too many Python files.")
        else:
            path = _safe_path(name)
            if path in seen_paths:
                raise HTTPException(status_code=400, detail="Upload contains duplicate file paths.")
            seen_paths.add(path)
            files.append(_read_python_file(path, raw))
            if len(files) > MAX_REPO_FILES:
                raise HTTPException(status_code=413, detail="Upload contains too many Python files.")

    if not files:
        raise HTTPException(status_code=400, detail="No Python source files were found in the upload.")
    return files


@router.post("/inspect-upload")
async def inspect_upload(
    uploads: List[UploadFile] = File(..., alias="files"),
    current_user: User = Depends(get_current_user),
) -> Dict[str, object]:
    """Validate an upload and report the supported files before analysis starts."""
    files = await _collect_files(uploads)
    return inspect_repository_files("uploaded source", files)


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_project(
    uploads: List[UploadFile] = File(..., alias="files"),
    current_user: User = Depends(get_current_user),
) -> Dict[str, object]:
    """Run the shared static import pipeline and persist results for the current owner."""
    files = await _collect_files(uploads)
    return run_import_pipeline(
        user_id=current_user.id,
        repository_name="uploaded source",
        repo_path=f"upload://{current_user.id}/{uuid4().hex}",
        branch_name="uploaded",
        files=files,
    )
