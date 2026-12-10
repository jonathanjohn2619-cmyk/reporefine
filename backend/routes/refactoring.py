"""AST-based code refactoring API route."""

from fastapi import APIRouter

from backend.schemas.requests import RefactorRequest
from backend.schemas.responses import ErrorResponse, RefactorResponse
from backend.services.refactor_engine import refactor_python_source

router = APIRouter(prefix="/api", tags=["Refactoring"])


@router.post(
    "/refactor",
    response_model=RefactorResponse,
    summary="Refactor source code using AST transformations",
    description=(
        "Analyzes submitted source code and applies safe, behavior-preserving AST transformations. "
        "Returns original and refactored source code, unified diff, detailed modification explanations, "
        "skipped unsafe candidates, and optional post-refactoring validation."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Invalid syntax, unsupported language, or unknown operation"},
        413: {"model": ErrorResponse, "description": "Source code exceeds configured size limits"},
        422: {"description": "Invalid or empty request payload"},
    },
)
def refactor_code(req: RefactorRequest) -> RefactorResponse:
    return refactor_python_source(
        source_code=req.source_code,
        file_name=req.file_name,
        language=req.language,
        operations=req.operations,
        validate_result=req.validate_result,
    )
