"""Static code validation API route (zero untrusted code execution)."""

from fastapi import APIRouter

from backend.schemas.requests import ValidateRequest
from backend.schemas.responses import ErrorResponse, ValidateResponse
from backend.services.code_validator import validate_python_code

router = APIRouter(prefix="/api", tags=["Validation"])


@router.post(
    "/validate",
    response_model=ValidateResponse,
    summary="Validate syntax and structural integrity of code",
    description=(
        "Validates source code syntax via AST parsing and compile-time symbol table inspection "
        "without executing untrusted code. When original_code is supplied, verifies preservation "
        "of public symbols and function/method signatures."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Unsupported programming language"},
        413: {"model": ErrorResponse, "description": "Source code exceeds configured size limits"},
        422: {"description": "Invalid or empty request payload"},
    },
)
def validate_code(req: ValidateRequest) -> ValidateResponse:
    return validate_python_code(
        refactored_code=req.refactored_code,
        original_code=req.original_code,
        file_name=req.file_name,
        language=req.language,
    )
