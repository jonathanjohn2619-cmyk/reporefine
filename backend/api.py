"""FastAPI REST API for RepoRefine Code Refactoring Agent."""

import io
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional
import zipfile

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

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
        refactoring_router,
        repository_router,
        validation_router,
    )
    from .services.auth_service import get_optional_user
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
        refactoring_router,
        repository_router,
        validation_router,
    )
    from backend.services.auth_service import get_optional_user

# Ensure database tables exist
init_db()

app = FastAPI(
    title=APP_TITLE,
    description=APP_DESCRIPTION,
    version=APP_VERSION,
)

# Enable CORS for frontend UI demo
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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


class StatusResponse(BaseModel):
    id: int
    status: str
    stage: str
    smells_total: int
    smells_processed: int
    progress_percent: float


def _require_auth_if_enabled(current_user: Optional[User]) -> None:
    if os.getenv("REQUIRE_AUTH", "false").lower() in ("true", "1", "yes") and current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in with GitHub.",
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
            "github_repo_refactor": "POST /api/github/repos/{owner}/{repo}/refactor",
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
        return [r.to_dict() for r in runs]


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
            "smells_by_type": summary["smells_by_type"],
            "smells_by_status": summary["smells_by_status"],
            "accepted_attempts": summary["accepted_attempts"],
            "rejected_attempts": summary["rejected_attempts"],
            "attempts": summary["attempts"],
            "metrics": metrics.to_dict() if metrics else None,
            "smells": [s.to_dict() for s in run.smells],
        }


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
    with get_session() as session:
        run = get_run(session, id)
        if run is not None:
            _assert_run_access(run, current_user)

    output_dir = Path("data/outputs") / str(id)
    if not output_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Refactored output for project {id} is not yet available or project has not completed.",
        )

    # Create zip file in-memory
    mem_file = io.BytesIO()
    with zipfile.ZipFile(mem_file, "w", zipfile.ZIP_DEFLATED) as zf:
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
