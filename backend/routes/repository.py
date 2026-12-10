"""Multi-file repository analysis and refactoring API routes."""

from fastapi import APIRouter

from backend.schemas.requests import RepositoryAnalyzeRequest, RepositoryRefactorRequest
from backend.schemas.responses import (
    ErrorResponse,
    RepositoryAnalyzeResponse,
    RepositoryRefactorResponse,
)
from backend.services.repository_service import (
    analyze_repository_files,
    refactor_repository_files,
)

router = APIRouter(prefix="/api/repository", tags=["Repository"])


@router.post(
    "/analyze",
    response_model=RepositoryAnalyzeResponse,
    summary="Analyze multiple source files as a repository",
    description=(
        "Analyzes multiple submitted repository files, detects per-file issues and cross-file duplicates, "
        "aggregates repository-wide metrics, and handles unsupported or syntactically invalid files gracefully."
    ),
    responses={
        413: {"model": ErrorResponse, "description": "Repository exceeds file count or total size limits"},
        422: {"description": "Invalid request payload or unsafe file path"},
    },
)
def analyze_repository(req: RepositoryAnalyzeRequest) -> RepositoryAnalyzeResponse:
    return analyze_repository_files(
        repository_name=req.repository_name,
        files=req.files,
    )


@router.post(
    "/refactor",
    response_model=RepositoryRefactorResponse,
    summary="Refactor supported files across a submitted repository",
    description=(
        "Applies safe AST-aware refactoring transformations to supported files in a submitted repository "
        "in memory without modifying files on disk, returning per-file diffs and a repository change report."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Unknown refactoring operation specified"},
        413: {"model": ErrorResponse, "description": "Repository exceeds file count or total size limits"},
        422: {"description": "Invalid request payload or unsafe file path"},
    },
)
def refactor_repository(req: RepositoryRefactorRequest) -> RepositoryRefactorResponse:
    return refactor_repository_files(
        repository_name=req.repository_name,
        files=req.files,
        operations=req.operations,
        validate_results=req.validate_results,
    )
