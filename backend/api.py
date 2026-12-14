"""FastAPI REST API for RepoRefine Code Refactoring Agent."""

import io
import os
from pathlib import Path, PurePosixPath
import shutil
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit
import zipfile

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from dotenv import load_dotenv

load_dotenv()

try:
    from .core.config import APP_DESCRIPTION, APP_TITLE, APP_VERSION, SUPPORTED_LANGUAGES
    from .core.exceptions import RepoRefineError
    from .database import get_session, init_db
    from .models import Run, RunStatus, SmellStatus, User
    from .crud import create_run, get_run, get_run_summary, list_runs
    from .pipeline import run_pipeline
    from .routes import (
        analysis_router,
        auth_router,
        github_router,
        password_auth_router,
        project_upload_router,
        refactoring_router,
        repository_router,
        validation_router,
    )
    from .services.auth_service import (
        SESSION_COOKIE_NAME,
        get_optional_user,
        validate_csrf,
    )
except ImportError:
    from backend.core.config import APP_DESCRIPTION, APP_TITLE, APP_VERSION, SUPPORTED_LANGUAGES
    from backend.core.exceptions import RepoRefineError
    from backend.database import get_session, init_db
    from backend.models import Run, RunStatus, SmellStatus, User
    from backend.crud import create_run, get_run, get_run_summary, list_runs
    from backend.pipeline import run_pipeline
    from backend.routes import (
        analysis_router,
        auth_router,
        github_router,
        password_auth_router,
        project_upload_router,
        refactoring_router,
        repository_router,
        validation_router,
    )
    from backend.services.auth_service import (
        SESSION_COOKIE_NAME,
        get_optional_user,
        validate_csrf,
    )

# Ensure database tables exist
init_db()

app = FastAPI(
    title=APP_TITLE,
    description=APP_DESCRIPTION,
    version=APP_VERSION,
)

frontend_origins = {
    origin.strip().rstrip("/")
    for origin in os.getenv("FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if origin.strip()
}
frontend_url = os.getenv("FRONTEND_URL", "").strip()
if frontend_url:
    parsed_frontend = urlsplit(frontend_url)
    if parsed_frontend.scheme and parsed_frontend.netloc:
        frontend_origins.add(f"{parsed_frontend.scheme}://{parsed_frontend.netloc}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(frontend_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(password_auth_router)
app.include_router(project_upload_router)


@app.middleware("http")
async def require_csrf_for_cookie_sessions(request: Request, call_next):
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.cookies.get(SESSION_COOKIE_NAME)
        and not request.headers.get("authorization", "").lower().startswith("bearer ")
        and request.url.path != "/api/auth/logout"
        and not validate_csrf(request)
    ):
        return JSONResponse(status_code=403, content={"detail": "CSRF validation failed."})
    return await call_next(request)


@app.exception_handler(RepoRefineError)
def handle_reporefine_error(_request: Request, exc: RepoRefineError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.message,
            "error_code": exc.error_code,
            "details": exc.details,
        },
    )


app.include_router(analysis_router)
app.include_router(refactoring_router)
app.include_router(validation_router)
app.include_router(repository_router)
app.include_router(auth_router)
app.include_router(github_router)


class ProjectCreate(BaseModel):
    repo_path: str = Field(..., description="Absolute or relative path to the Python repository")
    branch_name: Optional[str] = Field("main", description="Git branch name or label")
    notes: Optional[str] = Field(None, description="Optional notes or description for this run")


class ProjectResponse(BaseModel):
    id: int
    user_id: Optional[int] = None
    repo_path: str
    branch_name: str
    status: str
    started_at: Optional[str]
    finished_at: Optional[str]
    baseline_tests_passed: Optional[bool]
    notes: Optional[str]
    smells_found: int = 0
    refactors_accepted: int = 0
    tests_passed: int = 0


class StatusResponse(BaseModel):
    id: int
    status: str
    stage: str
    smells_total: int
    smells_processed: int
    progress_percent: float


def _require_auth_if_enabled(current_user: Optional[User]) -> None:
    if os.getenv("REQUIRE_AUTH", "true").lower() in ("true", "1", "yes") and current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _assert_run_access(run: Run, current_user: Optional[User]) -> None:
    _require_auth_if_enabled(current_user)
    if current_user is not None:
        if run.user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this project.",
            )
    elif run.user_id is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to access user-owned projects.",
            headers={"WWW-Authenticate": "Bearer"},
        )


@app.get("/", tags=["System"])
def root():
    return {
        "service": "RepoRefine Autonomous Code Refactoring API",
        "docs": "/docs",
        "version": APP_VERSION,
    }


@app.get("/health", tags=["System"])
def health_check():
    """Verify service and SQLite database health."""
    db_status = "connected"
    try:
        with get_session() as session:
            session.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = f"error: {exc}"
    return {
        "status": "healthy" if db_status == "connected" else "degraded",
        "service": APP_TITLE,
        "version": APP_VERSION,
        "database": db_status,
        "supported_languages": list(SUPPORTED_LANGUAGES.keys()),
    }


@app.get("/api", tags=["System"])
def api_info():
    """Return API overview and available endpoints."""
    return {
        "service": APP_TITLE,
        "version": APP_VERSION,
        "docs": "/docs",
        "supported_languages": list(SUPPORTED_LANGUAGES.keys()),
        "endpoints": {
            "health": "GET /health",
            "analyze": "POST /api/analyze",
            "refactor": "POST /api/refactor",
            "validate": "POST /api/validate",
            "languages": "GET /api/languages",
            "repository_analyze": "POST /api/repository/analyze",
            "repository_refactor": "POST /api/repository/refactor",
            "github_login": "GET /api/auth/github/login",
            "github_callback": "GET /api/auth/github/callback",
            "auth_me": "GET /api/auth/me",
            "github_repos": "GET /api/github/repos",
            "github_repo_scan": "POST /api/github/repos/{owner}/{repo}/scan",
            "github_public_repo_inspect": "POST /api/github/public-repos/inspect",
            "github_repo_refactor": "POST /api/github/repos/{owner}/{repo}/refactor",
            "public_repo_scan": "POST /api/github/public-repos/{owner}/{repo}/scan",
            "project_upload": "POST /api/projects/upload",
            "project_source_files": "GET /api/projects/{id}/source-files",
            "projects": "GET /api/projects",
        },
    }


@app.post("/api/projects", status_code=status.HTTP_201_CREATED, response_model=ProjectResponse, tags=["Projects"])
def create_project(
    req: ProjectCreate,
    background_tasks: BackgroundTasks,
    current_user: Optional[User] = Depends(get_optional_user),
):
    """
    Register a new project refactoring job and start pipeline in background.
    Associates the project with the authenticated user when signed in.
    """
    _require_auth_if_enabled(current_user)
    target = Path(req.repo_path).resolve()
    if not target.exists():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Repository path does not exist: {req.repo_path}",
        )

    with get_session() as session:
        run = create_run(
            session=session,
            repo_path=str(target),
            branch_name=req.branch_name or "main",
            notes=req.notes,
            user_id=current_user.id if current_user else None,
        )
        project_dict = run.to_dict()

    # Launch pipeline asynchronously in background task
    background_tasks.add_task(run_pipeline, project_dict["id"], project_dict["repo_path"])

    return project_dict


@app.get("/api/projects", response_model=List[ProjectResponse], tags=["Projects"])
def get_projects(current_user: Optional[User] = Depends(get_optional_user)):
    """
    List project refactoring runs scoped to the authenticated user.
    Unauthenticated callers only see unowned local runs (never other users' private runs).
    """
    _require_auth_if_enabled(current_user)
    with get_session() as session:
        if current_user is not None:
            runs = list_runs(session, user_id=current_user.id)
        else:
            runs = list_runs(session, only_unowned=True)
        return [
            {
                **run.to_dict(),
                "smells_found": len(run.smells),
                "refactors_accepted": sum(
                    1 for smell in run.smells for attempt in smell.attempts if attempt.accepted
                ),
                "tests_passed": run.metrics.tests_passing if run.metrics else 0,
            }
            for run in runs
        ]


@app.get("/api/projects/{id}", tags=["Projects"])
def get_project_details(id: int, current_user: Optional[User] = Depends(get_optional_user)):
    """Get complete project report: smells, attempts, and before/after metrics."""
    with get_session() as session:
        try:
            summary = get_run_summary(session, id)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Project with ID {id} not found.",
            )

        run = summary["run"]
        _assert_run_access(run, current_user)
        metrics = summary["metrics"]

        return {
            "project": run.to_dict(),
            "source_files": [
                {
                    key: value
                    for key, value in source_file.to_dict().items()
                    if key not in {"source_code", "refactored_code"}
                }
                for source_file in run.source_files
            ],
            "total_smells": len(run.smells),
            "accepted_refactors": summary["accepted_attempts"],
            "rejected_refactors": summary["rejected_attempts"],
            "tests_passed": metrics.tests_passing if metrics else 0,
            "tests_failed": max(0, metrics.tests_total - metrics.tests_passing) if metrics else 0,
            "smells_by_type": summary["smells_by_type"],
            "smells_by_status": summary["smells_by_status"],
            "accepted_attempts": summary["accepted_attempts"],
            "rejected_attempts": summary["rejected_attempts"],
            "attempts": summary["attempts"],
            "metrics": metrics.to_dict() if metrics else None,
            "smells": [
                {**smell.to_dict(), "attempts": [attempt.to_dict() for attempt in smell.attempts]}
                for smell in run.smells
            ],
        }


@app.get("/api/projects/{id}/source-files", tags=["Projects"])
def get_project_source_files(id: int, current_user: Optional[User] = Depends(get_optional_user)):
    """Return original and refactored source only to the project owner."""
    with get_session() as session:
        run = get_run(session, id)
        if run is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Project with ID {id} not found.",
            )
        _assert_run_access(run, current_user)
        return {"source_files": [source_file.to_dict() for source_file in run.source_files]}


@app.get("/api/projects/{id}/status", response_model=StatusResponse, tags=["Projects"])
def get_project_status(id: int, current_user: Optional[User] = Depends(get_optional_user)):
    """Get real-time stage and progress for polling."""
    with get_session() as session:
        run = get_run(session, id)
        if not run:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Project with ID {id} not found.",
            )
        _assert_run_access(run, current_user)

        smells = run.smells
        total_smells = len(smells)
        processed_smells = sum(
            1 for s in smells if s.status in (SmellStatus.REFACTORED, SmellStatus.REJECTED, SmellStatus.SKIPPED)
        )

        status_str = run.status.value if hasattr(run.status, "value") else str(run.status)

        # Calculate progress percent based on stage
        if status_str == RunStatus.COMPLETED.value:
            progress = 100.0
        elif status_str == RunStatus.FAILED.value:
            progress = 100.0
        elif status_str == RunStatus.ANALYSING.value:
            progress = 15.0
        elif status_str == RunStatus.VALIDATING.value:
            progress = 30.0
        elif status_str == RunStatus.REFACTORING.value:
            if total_smells > 0:
                progress = 30.0 + (processed_smells / total_smells) * 60.0
            else:
                progress = 50.0
        else:
            progress = 5.0

        return {
            "id": run.id,
            "status": status_str,
            "stage": status_str,
            "smells_total": total_smells,
            "smells_processed": processed_smells,
            "progress_percent": round(progress, 1),
        }


@app.get("/api/projects/{id}/download", tags=["Projects"])
def download_project_refactored_zip(id: int, current_user: Optional[User] = Depends(get_optional_user)):
    """Download refactored code output as a zip archive."""
    _require_auth_if_enabled(current_user)
    with get_session() as session:
        run = get_run(session, id)
        if run is None:
            authentication_required = os.getenv("REQUIRE_AUTH", "true").lower() in (
                "true",
                "1",
                "yes",
            )
            if current_user is not None or authentication_required:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Project with ID {id} not found.",
                )
            imported_files = []
        else:
            _assert_run_access(run, current_user)
            imported_files = [
                (source_file.file_path, source_file.refactored_code)
                for source_file in run.source_files
                if source_file.refactored_code is not None
            ]

    output_dir = Path("data/outputs") / str(id)
    if not imported_files and not output_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Refactored output for project {id} is not yet available or project has not completed.",
        )

    # Create zip file in-memory
    mem_file = io.BytesIO()
    with zipfile.ZipFile(mem_file, "w", zipfile.ZIP_DEFLATED) as zf:
        if imported_files:
            for file_path, content in imported_files:
                relative_path = PurePosixPath(file_path)
                if (
                    relative_path.is_absolute()
                    or ".." in relative_path.parts
                    or "\\" in file_path
                    or ":" in file_path
                ):
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="Stored project contains an unsafe source path.",
                    )
                zf.writestr(relative_path.as_posix(), content or "")
        else:
            for file_path in output_dir.rglob("*"):
                if file_path.is_file():
                    arcname = file_path.relative_to(output_dir)
                    zf.write(file_path, arcname)

    mem_file.seek(0)
    filename = f"reporefine_project_{id}.zip"

    return StreamingResponse(
        mem_file,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
