"""Pydantic request schemas for RepoRefine REST API endpoints."""

from pathlib import PurePosixPath
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _validate_non_empty_code(value: str) -> str:
    if not value or not value.strip():
        raise ValueError("Source code must not be empty or whitespace only.")
    return value


class AnalyzeRequest(BaseModel):
    """Request payload for single-file AST code analysis."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "source_code": (
                    "import os\nimport json\n\n"
                    "def calculate(a, b, items=[]):\n"
                    "    unused = 42\n"
                    "    if a > 0:\n"
                    "        if b > 0:\n"
                    "            return True\n"
                    "        else:\n"
                    "            return False\n"
                    "    return False\n"
                ),
                "file_name": "calculator.py",
                "language": "python",
            }
        }
    )

    source_code: str = Field(..., description="Source code to analyze.")
    file_name: str = Field(default="snippet.py", min_length=1, max_length=255, description="Source file name.")
    language: str = Field(default="python", min_length=1, max_length=50, description="Programming language.")

    @field_validator("source_code")
    @classmethod
    def check_source_not_empty(cls, v: str) -> str:
        return _validate_non_empty_code(v)

    @field_validator("file_name")
    @classmethod
    def check_file_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("file_name must not be empty.")
        return cleaned


class RefactorRequest(BaseModel):
    """Request payload for AST-aware automated code refactoring."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "source_code": (
                    "import os\nimport sys\n\n"
                    "def check_positive(x, items=[]):\n"
                    "    temp = 100\n"
                    "    if x > 0:\n"
                    "        return True\n"
                    "    else:\n"
                    "        return False\n"
                    "    print(sys.version)\n"
                ),
                "file_name": "validator_utils.py",
                "language": "python",
                "operations": [
                    "remove_unused_imports",
                    "remove_unused_variables",
                    "remove_unreachable_code",
                    "fix_mutable_default_arguments",
                    "simplify_boolean_expressions",
                ],
                "validate_result": True,
            }
        }
    )

    source_code: str = Field(..., description="Source code to refactor.")
    file_name: str = Field(default="snippet.py", min_length=1, max_length=255, description="Source file name.")
    language: str = Field(default="python", min_length=1, max_length=50, description="Programming language.")
    operations: Optional[List[str]] = Field(
        default=None,
        description=(
            "Optional list of refactoring operation IDs to apply. "
            "If omitted, all safe applicable AST transformations are attempted."
        ),
    )
    validate_result: bool = Field(
        default=True,
        description="Whether to run AST syntax and structural validation on the refactored output.",
    )

    @field_validator("source_code")
    @classmethod
    def check_source_not_empty(cls, v: str) -> str:
        return _validate_non_empty_code(v)

    @field_validator("file_name")
    @classmethod
    def check_file_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("file_name must not be empty.")
        return cleaned


class ValidateRequest(BaseModel):
    """Request payload for validating refactored (or standalone) source code."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "original_code": "def is_even(n):\n    if n % 2 == 0:\n        return True\n    else:\n        return False\n",
                "refactored_code": "def is_even(n):\n    return n % 2 == 0\n",
                "file_name": "numbers.py",
                "language": "python",
            }
        }
    )

    refactored_code: str = Field(..., description="Source code to validate.")
    original_code: Optional[str] = Field(
        default=None,
        description="Optional original source code for structural and signature preservation checks.",
    )
    file_name: str = Field(default="snippet.py", min_length=1, max_length=255, description="Source file name.")
    language: str = Field(default="python", min_length=1, max_length=50, description="Programming language.")

    @field_validator("refactored_code")
    @classmethod
    def check_code_not_empty(cls, v: str) -> str:
        return _validate_non_empty_code(v)


class RepositoryFileInput(BaseModel):
    """Single source file submitted as part of a repository payload."""

    path: str = Field(..., min_length=1, max_length=500, description="Relative POSIX file path inside repository.")
    content: str = Field(..., description="UTF-8 text content of the file.")
    language: Optional[str] = Field(
        default=None,
        max_length=50,
        description="Optional explicit language override; inferred from file extension when omitted.",
    )

    @field_validator("path")
    @classmethod
    def validate_safe_relative_path(cls, v: str) -> str:
        normalized = v.strip().replace("\\", "/")
        if not normalized:
            raise ValueError("File path must not be empty.")
        if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
            raise ValueError(f"Absolute file paths are not permitted: '{v}'")
        pure = PurePosixPath(normalized)
        if ".." in pure.parts:
            raise ValueError(f"Path traversal ('..') is not permitted in file path: '{v}'")
        return str(pure)


class RepositoryAnalyzeRequest(BaseModel):
    """Request payload for multi-file repository analysis."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "repository_name": "sample-service",
                "files": [
                    {
                        "path": "src/orders.py",
                        "content": (
                            "import unused_mod\n\n"
                            "def process_retail(price, qty):\n"
                            "    subtotal = price * qty\n"
                            "    tax = subtotal * 0.08\n"
                            "    total = subtotal + tax\n"
                            "    return round(total, 2)\n"
                        ),
                    },
                    {
                        "path": "src/billing.py",
                        "content": (
                            "def process_wholesale(cost, count):\n"
                            "    subtotal = cost * count\n"
                            "    tax = subtotal * 0.08\n"
                            "    total = subtotal + tax\n"
                            "    return round(total, 2)\n"
                        ),
                    },
                    {
                        "path": "README.md",
                        "content": "# Sample Service\n",
                    },
                ],
            }
        }
    )

    repository_name: str = Field(default="submitted-repository", min_length=1, max_length=255)
    files: List[RepositoryFileInput] = Field(..., min_length=1, description="List of repository files to analyze.")


class RepositoryRefactorRequest(BaseModel):
    """Request payload for multi-file repository refactoring."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "repository_name": "sample-service",
                "operations": [
                    "remove_unused_imports",
                    "remove_unused_variables",
                    "fix_mutable_default_arguments",
                    "simplify_boolean_expressions",
                    "flatten_nested_conditionals",
                ],
                "validate_results": True,
                "files": [
                    {
                        "path": "src/utils.py",
                        "content": (
                            "import os\n\n"
                            "def is_valid(val, items=[]):\n"
                            "    unused_flag = True\n"
                            "    if val > 0:\n"
                            "        return True\n"
                            "    else:\n"
                            "        return False\n"
                        ),
                    },
                    {
                        "path": "docs/notes.txt",
                        "content": "Plain text file.",
                    },
                ],
            }
        }
    )

    repository_name: str = Field(default="submitted-repository", min_length=1, max_length=255)
    files: List[RepositoryFileInput] = Field(..., min_length=1, description="List of repository files to refactor.")
    operations: Optional[List[str]] = Field(
        default=None,
        description="Optional refactoring operation IDs. Defaults to all safe applicable operations.",
    )
    validate_results: bool = Field(
        default=True,
        description="Validate refactored output for each modified file.",
    )
