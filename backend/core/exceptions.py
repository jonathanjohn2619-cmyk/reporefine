"""Custom domain exceptions for RepoRefine API services."""

from typing import Any, Dict, List, Optional


class RepoRefineError(Exception):
    """Base exception for RepoRefine API errors."""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        error_code: str = "bad_request",
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details or {}


class UnsupportedLanguageError(RepoRefineError):
    """Raised when an unsupported programming language is requested."""

    def __init__(self, language: str, supported_languages: List[str]) -> None:
        super().__init__(
            message=(
                f"Unsupported programming language: '{language}'. "
                f"Currently supported languages: {', '.join(supported_languages)}."
            ),
            status_code=400,
            error_code="unsupported_language",
            details={"language": language, "supported_languages": supported_languages},
        )


class InputTooLargeError(RepoRefineError):
    """Raised when input source code or repository exceeds configured size limits."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(
            message=message,
            status_code=413,
            error_code="payload_too_large",
            details=details,
        )


class InvalidSourceCodeError(RepoRefineError):
    """Raised when source code cannot be parsed for refactoring."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(
            message=message,
            status_code=400,
            error_code="invalid_syntax",
            details=details,
        )


class InvalidOperationError(RepoRefineError):
    """Raised when unknown refactoring operations are requested."""

    def __init__(self, invalid_ops: List[str], available_ops: List[str]) -> None:
        super().__init__(
            message=(
                f"Unknown refactoring operation(s): {', '.join(invalid_ops)}. "
                f"Available operations: {', '.join(available_ops)}."
            ),
            status_code=400,
            error_code="invalid_operation",
            details={"invalid_operations": invalid_ops, "available_operations": available_ops},
        )
