"""Core utilities, configuration, and exceptions for RepoRefine."""

from .config import (
    APP_DESCRIPTION,
    APP_TITLE,
    APP_VERSION,
    AVAILABLE_REFACTORING_OPERATIONS,
    MAX_CODE_LENGTH_CHARS,
    MAX_CODE_LINES,
    MAX_REPO_FILES,
    MAX_REPO_TOTAL_CHARS,
    SUPPORTED_LANGUAGES,
    VALID_OPERATION_IDS,
    normalize_language,
)
from .exceptions import (
    InputTooLargeError,
    InvalidOperationError,
    InvalidSourceCodeError,
    RepoRefineError,
    UnsupportedLanguageError,
)

__all__ = [
    "APP_DESCRIPTION",
    "APP_TITLE",
    "APP_VERSION",
    "AVAILABLE_REFACTORING_OPERATIONS",
    "MAX_CODE_LENGTH_CHARS",
    "MAX_CODE_LINES",
    "MAX_REPO_FILES",
    "MAX_REPO_TOTAL_CHARS",
    "SUPPORTED_LANGUAGES",
    "VALID_OPERATION_IDS",
    "normalize_language",
    "InputTooLargeError",
    "InvalidOperationError",
    "InvalidSourceCodeError",
    "RepoRefineError",
    "UnsupportedLanguageError",
]
