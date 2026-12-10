"""Pydantic response schemas for RepoRefine REST API endpoints."""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    """Standard error payload returned on validation or processing failures."""

    detail: str
    error_code: Optional[str] = None
    details: Optional[Dict[str, Any]] = None


class FileInfo(BaseModel):
    """Metadata for an analyzed source file."""

    file_name: str
    language: str
    lines_of_code: int
    sloc: int
    blank_lines: int
    comment_lines: int
    size_bytes: int


class CodeIssue(BaseModel):
    """Single detected structural issue, syntax error, or code quality problem."""

    rule_id: str
    category: str
    severity: str
    message: str
    line_start: int
    line_end: int
    column: Optional[int] = None
    symbol: Optional[str] = None
    suggestion: Optional[str] = None


class CodeMetrics(BaseModel):
    """Computed static code metrics."""

    lines_of_code: int = 0
    sloc: int = 0
    blank_lines: int = 0
    comment_lines: int = 0
    function_count: int = 0
    class_count: int = 0
    import_count: int = 0
    avg_complexity: float = 0.0
    max_complexity: int = 0
    maintainability_index: Optional[float] = None
    max_nesting_depth: int = 0
    duplicate_lines: int = 0


class FunctionInfo(BaseModel):
    """Structural summary of a parsed function or method."""

    name: str
    qualified_name: str
    is_async: bool
    line_start: int
    line_end: int
    line_count: int
    parameter_count: int
    parameters: List[str]
    complexity: int
    nesting_depth: int
    has_docstring: bool


class ClassInfo(BaseModel):
    """Structural summary of a parsed class."""

    name: str
    line_start: int
    line_end: int
    bases: List[str]
    methods: List[str]
    has_docstring: bool


class CodeStructure(BaseModel):
    """Parsed high-level structure of a source file."""

    imports: List[str] = Field(default_factory=list)
    classes: List[ClassInfo] = Field(default_factory=list)
    functions: List[FunctionInfo] = Field(default_factory=list)


class ImprovementSuggestion(BaseModel):
    """Actionable refactoring or code quality improvement suggestion."""

    operation: Optional[str] = None
    title: str
    description: str
    priority: str
    line_start: int
    line_end: int


class AnalyzeResponse(BaseModel):
    """Response payload for POST /api/analyze."""

    status: str
    syntax_valid: bool
    file_info: FileInfo
    issues: List[CodeIssue]
    metrics: CodeMetrics
    structure: CodeStructure
    suggestions: List[ImprovementSuggestion]
    summary: str


class ModificationDetail(BaseModel):
    """Description and rationale for an applied AST transformation."""

    operation: str
    description: str
    reason: str
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    symbol: Optional[str] = None


class SkippedOperation(BaseModel):
    """Explanation for a requested or candidate refactoring that was safely skipped."""

    operation: str
    reason: str
    line_start: Optional[int] = None
    symbol: Optional[str] = None


class ValidationIssue(BaseModel):
    """Syntax, symbol, or structural validation error or warning."""

    type: str
    severity: str
    message: str
    line: Optional[int] = None
    column: Optional[int] = None


class RefactoringVerification(BaseModel):
    """Comparison details verifying structural preservation across refactoring."""

    ast_parsed_original: bool
    ast_parsed_refactored: bool
    public_symbols_preserved: bool
    missing_public_symbols: List[str] = Field(default_factory=list)
    added_symbols: List[str] = Field(default_factory=list)
    signature_changes: List[str] = Field(default_factory=list)
    complexity_before: Optional[float] = None
    complexity_after: Optional[float] = None
    loc_before: Optional[int] = None
    loc_after: Optional[int] = None
    code_changed: bool


class ValidateResponse(BaseModel):
    """Response payload for POST /api/validate."""

    status: str
    is_valid: bool
    syntax_valid: bool
    file_name: str
    language: str
    errors: List[ValidationIssue]
    warnings: List[ValidationIssue]
    verification: Optional[RefactoringVerification] = None
    summary: str


class RefactorResponse(BaseModel):
    """Response payload for POST /api/refactor."""

    status: str
    changed: bool
    file_name: str
    language: str
    original_code: str
    refactored_code: str
    modifications: List[ModificationDetail]
    skipped_operations: List[SkippedOperation]
    diff: str
    metrics_before: CodeMetrics
    metrics_after: CodeMetrics
    validation: Optional[ValidateResponse] = None
    summary: str


class LanguageOperationInfo(BaseModel):
    """Metadata describing a supported refactoring operation."""

    id: str
    name: str
    description: str


class LanguageCapability(BaseModel):
    """Capability descriptor for a supported programming language."""

    name: str
    display_name: str
    aliases: List[str]
    file_extensions: List[str]
    parser_engine: str
    analysis_features: List[str]
    refactoring_operations: List[LanguageOperationInfo]
    validation_capabilities: List[str]


class LanguagesResponse(BaseModel):
    """Response payload for GET /api/languages."""

    supported_count: int
    languages: List[LanguageCapability]


class CrossFileIssue(BaseModel):
    """Issue spanning multiple files in a repository (e.g., cross-file duplicates)."""

    rule_id: str
    category: str
    severity: str
    message: str
    locations: List[Dict[str, Any]]
    suggestion: str


class RepositoryFileAnalysisResult(BaseModel):
    """Per-file analysis summary inside a repository analysis report."""

    path: str
    language: str
    status: str
    syntax_valid: bool
    metrics: Optional[CodeMetrics] = None
    issues: List[CodeIssue] = Field(default_factory=list)
    suggestions: List[ImprovementSuggestion] = Field(default_factory=list)
    error: Optional[str] = None


class RepositoryMetrics(BaseModel):
    """Aggregated repository-level metrics."""

    total_lines_of_code: int = 0
    total_sloc: int = 0
    total_functions: int = 0
    total_classes: int = 0
    avg_complexity: float = 0.0
    max_complexity: int = 0
    total_issues: int = 0
    issues_by_severity: Dict[str, int] = Field(default_factory=dict)
    cross_file_duplicates: int = 0
    duplicate_lines: int = 0


class RepositoryAnalyzeResponse(BaseModel):
    """Response payload for POST /api/repository/analyze."""

    status: str
    repository_name: str
    total_files: int
    analyzed_files: int
    unsupported_files: int
    syntax_error_files: int
    languages_detected: Dict[str, int]
    repository_metrics: RepositoryMetrics
    cross_file_issues: List[CrossFileIssue]
    files: List[RepositoryFileAnalysisResult]
    summary: str


class RepositoryFileRefactorResult(BaseModel):
    """Per-file refactoring outcome in a repository refactoring response."""

    path: str
    language: str
    status: str
    changed: bool
    original_code: str
    refactored_code: str
    modifications: List[ModificationDetail] = Field(default_factory=list)
    skipped_operations: List[SkippedOperation] = Field(default_factory=list)
    diff: str = ""
    validation: Optional[ValidateResponse] = None
    reason: Optional[str] = None


class SkippedRepositoryFile(BaseModel):
    """File that could not be refactored during repository refactoring."""

    path: str
    language: str
    reason: str


class RepositoryRefactorResponse(BaseModel):
    """Response payload for POST /api/repository/refactor."""

    status: str
    repository_name: str
    total_files: int
    refactored_files_count: int
    unchanged_files_count: int
    skipped_files_count: int
    total_modifications: int
    files: List[RepositoryFileRefactorResult]
    skipped_files: List[SkippedRepositoryFile]
    summary: str
