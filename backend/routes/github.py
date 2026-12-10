"""Authenticated GitHub repository listing and codebase scanning routes."""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.crud import create_run, finish_run, save_metrics
from backend.database import get_session
from backend.models import RunStatus, User
from backend.schemas.responses import RepositoryAnalyzeResponse, RepositoryRefactorResponse
from backend.services.auth_service import get_current_user
from backend.services.github_service import fetch_repository_source_files, list_user_repositories
from backend.services.repository_service import analyze_repository_files, refactor_repository_files

router = APIRouter(prefix="/api/github", tags=["GitHub Repositories"])


class GitHubScanRequest(BaseModel):
    branch: Optional[str] = Field(default=None, description="Branch to scan (defaults to repository default branch)")
    save_run: bool = Field(default=True, description="Persist scan summary under the authenticated user's history")


class GitHubRefactorRequest(BaseModel):
    branch: Optional[str] = Field(default=None, description="Branch to refactor (defaults to repository default branch)")
    operations: Optional[List[str]] = Field(default=None, description="Refactoring operation IDs to apply")
    validate_results: bool = Field(default=True, description="Validate refactored files")


@router.get(
    "/repos",
    summary="List authenticated user's GitHub repositories",
    description="Fetches repositories belonging to or accessible by the currently authenticated GitHub user.",
)
def get_my_github_repos(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    visibility: str = Query(default="all", pattern="^(all|public|private)$"),
    search: Optional[str] = Query(default=None, max_length=100),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    repos = list_user_repositories(
        access_token=current_user.access_token,
        page=page,
        per_page=per_page,
        visibility=visibility,
        search=search,
    )
    return {
        "username": current_user.username,
        "count": len(repos),
        "page": page,
        "repositories": repos,
    }


@router.post(
    "/repos/{owner}/{repo}/scan",
    summary="Scan a GitHub repository codebase",
    description=(
        "Fetches supported source files from the authenticated user's GitHub repository, "
        "runs AST code analysis, and optionally saves the scan under the user's project history."
    ),
)
def scan_github_repository(
    owner: str,
    repo: str,
    req: Optional[GitHubScanRequest] = None,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    body = req or GitHubScanRequest()
    fetched = fetch_repository_source_files(
        access_token=current_user.access_token,
        owner=owner,
        repo=repo,
        branch=body.branch,
    )
    analysis: RepositoryAnalyzeResponse = analyze_repository_files(
        repository_name=fetched["full_name"],
        files=fetched["files"],
    )

    project_id: Optional[int] = None
    if body.save_run:
        with get_session() as session:
            run = create_run(
                session=session,
                repo_path=f"github://{fetched['full_name']}",
                branch_name=fetched["branch"],
                notes=analysis.summary,
                user_id=current_user.id,
            )
            save_metrics(
                session=session,
                run_id=run.id,
                avg_complexity_before=analysis.repository_metrics.avg_complexity,
                duplicate_lines_before=analysis.repository_metrics.duplicate_lines,
            )
            finish_run(session=session, run_id=run.id, status=RunStatus.COMPLETED)
            project_id = run.id

    return {
        "project_id": project_id,
        "owner": current_user.username,
        "repository": fetched["full_name"],
        "branch": fetched["branch"],
        "total_python_files_found": fetched["total_python_files_found"],
        "analysis": analysis.model_dump(),
    }


@router.post(
    "/repos/{owner}/{repo}/refactor",
    response_model=RepositoryRefactorResponse,
    summary="Refactor supported files in a user's GitHub repository (preview)",
    description=(
        "Fetches supported source files from the authenticated user's GitHub repository and returns "
        "safe AST-refactored code and diffs without modifying the remote GitHub repository."
    ),
)
def refactor_github_repository(
    owner: str,
    repo: str,
    req: Optional[GitHubRefactorRequest] = None,
    current_user: User = Depends(get_current_user),
) -> RepositoryRefactorResponse:
    body = req or GitHubRefactorRequest()
    fetched = fetch_repository_source_files(
        access_token=current_user.access_token,
        owner=owner,
        repo=repo,
        branch=body.branch,
    )
    return refactor_repository_files(
        repository_name=fetched["full_name"],
        files=fetched["files"],
        operations=body.operations,
        validate_results=body.validate_results,
    )
