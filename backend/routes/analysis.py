"""Code analysis and supported languages API routes."""

from fastapi import APIRouter

from backend.core.config import AVAILABLE_REFACTORING_OPERATIONS, SUPPORTED_LANGUAGES
from backend.schemas.requests import AnalyzeRequest
from backend.schemas.responses import (
    AnalyzeResponse,
    ErrorResponse,
    LanguageCapability,
    LanguageOperationInfo,
    LanguagesResponse,
)
from backend.services.ast_analyzer import analyze_python_source

router = APIRouter(prefix="/api", tags=["Analysis & Languages"])


@router.post(
    "/analyze",
    response_model=AnalyzeResponse,
    summary="Analyze source code using AST",
    description=(
        "Parses submitted source code using the language's AST parser, detects structural issues, "
        "unused imports/variables, unreachable code, mutable defaults, complexity & nesting metrics, "
        "and generates actionable improvement suggestions. Handles syntax errors gracefully."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Unsupported programming language"},
        413: {"model": ErrorResponse, "description": "Source code exceeds configured size limits"},
        422: {"description": "Invalid or empty request payload"},
    },
)
def analyze_code(req: AnalyzeRequest) -> AnalyzeResponse:
    return analyze_python_source(
        source_code=req.source_code,
        file_name=req.file_name,
        language=req.language,
    )


@router.get(
    "/languages",
    response_model=LanguagesResponse,
    summary="List supported programming languages and capabilities",
    description="Returns programming languages with implemented and tested AST parsing, analysis, refactoring, and validation support.",
)
def get_supported_languages() -> LanguagesResponse:
    py_meta = SUPPORTED_LANGUAGES["python"]
    languages = [
        LanguageCapability(
            name=str(py_meta["name"]),
            display_name=str(py_meta["display_name"]),
            aliases=list(py_meta["aliases"]),  # type: ignore[arg-type]
            file_extensions=list(py_meta["extensions"]),  # type: ignore[arg-type]
            parser_engine=str(py_meta["parser_engine"]),
            analysis_features=[
                "syntax_error_diagnostics",
                "unused_imports_detection",
                "unused_local_variables_detection",
                "unreachable_dead_code_detection",
                "mutable_default_arguments_detection",
                "bare_except_detection",
                "cyclomatic_complexity_radon",
                "maintainability_index_radon",
                "nesting_depth_analysis",
                "long_function_and_parameter_count_checks",
                "redundant_boolean_and_nested_if_detection",
                "structural_ast_duplicate_detection",
                "function_and_class_structure_extraction",
            ],
            refactoring_operations=[
                LanguageOperationInfo(**op) for op in AVAILABLE_REFACTORING_OPERATIONS
            ],
            validation_capabilities=[
                "ast_syntax_verification",
                "non_executing_symtable_unresolved_symbol_check",
                "public_symbol_and_signature_preservation_check",
                "before_after_complexity_and_loc_comparison",
            ],
        )
    ]
    return LanguagesResponse(supported_count=len(languages), languages=languages)
