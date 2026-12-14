"""Authenticated GitHub repository listing and codebase scanning routes."""

from typing import Any, Dict, List, Optional

import re
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.crud import get_github_access_token
from backend.database import get_session
from backend.models import User
from backend.schemas.responses import RepositoryRefactorResponse
from backend.services.auth_service import get_current_user
from backend.services.github_service import (
    fetch_repository_source_files,
    inspect_github_repository_url,
    list_user_repositories,
)
from backend.services.import_pipeline import run_import_pipeline

router = APIRouter(prefix="/api/github", tags=["GitHub Repositories"])
_REPOSITORY_PART = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


def _user_github_token(user: User) -> Optional[str]:
    with get_session() as session:
        return get_github_access_token(session, user.id)


class GitHubScanRequest(BaseModel):
    branch: Optional[str] = Field(default=None, description="Branch to scan (defaults to repository default branch)")
    save_run: bool = Field(default=True, description="Persist scan summary under the authenticated user's history")


class GitHubRefactorRequest(BaseModel):
    branch: Optional[str] = Field(default=None, description="Branch to refactor (defaults to repository default branch)")
    operations: Optional[List[str]] = Field(default=None, description="Refactoring operation IDs to apply")
    validate_results: bool = Field(default=True, description="Validate refactored files")


class GitHubInspectRequest(BaseModel):
    repository_url: str = Field(..., min_length=1, max_length=2048)


@router.post(
    "/public-repos/inspect",
    summary="Validate and inspect a public GitHub repository",
)
def inspect_public_repository(
    req: GitHubInspectRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return inspect_github_repository_url(req.repository_url)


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
        access_token=_user_github_token(current_user),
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


def _scan_and_save(owner: str, repo: str, req: GitHubScanRequest, user: User, access_token: Optional[str]):
    if (
        not _REPOSITORY_PART.fullmatch(owner)
        or not _REPOSITORY_PART.fullmatch(repo)
        or owner in {".", ".."}
        or repo in {".", ".."}
    ):
        raise HTTPException(status_code=422, detail="Invalid GitHub repository name.")
    fetched = fetch_repository_source_files(
        access_token=access_token,
        owner=owner,
        repo=repo,
        branch=req.branch,
    )
    result = run_import_pipeline(
        user_id=user.id,
        repository_name=fetched["full_name"],
        repo_path=f"github://{fetched['full_name']}",
        branch_name=fetched["branch"],
        files=fetched["files"],
        save_run=req.save_run,
    )
    result.update({
        "owner": user.username,
        "repository": fetched["full_name"],
        "branch": fetched["branch"],
        "total_python_files_found": fetched["total_python_files_found"],
        "files_truncated": fetched.get("files_truncated", False),
    })
    return result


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
    return _scan_and_save(owner, repo, body, current_user, _user_github_token(current_user))


@router.post(
    "/public-repos/{owner}/{repo}/scan",
    summary="Analyze a public GitHub repository for an authenticated account",
)
def scan_public_github_repository(
    owner: str,
    repo: str,
    req: Optional[GitHubScanRequest] = None,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Fetch only public GitHub data and associate the saved analysis with the caller."""
    return _scan_and_save(owner, repo, req or GitHubScanRequest(), current_user, None)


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
        access_token=_user_github_token(current_user),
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
