"""Core configuration and limits for the RepoRefine API and refactoring engine."""

from pathlib import Path
from typing import Dict, List, Set

APP_TITLE = "RepoRefine API"
APP_DESCRIPTION = (
    "Autonomous Code Refactoring Agent REST API providing AST-based code analysis, "
    "safe AST refactoring transformations, validation, and multi-file repository processing."
)
APP_VERSION = "1.0.0"

# Input & safety limits
MAX_CODE_LENGTH_CHARS: int = 500_000
MAX_CODE_LINES: int = 20_000
MAX_REPO_FILES: int = 100
MAX_REPO_TOTAL_CHARS: int = 5_000_000

# Supported programming languages and aliases
SUPPORTED_LANGUAGES: Dict[str, Dict[str, object]] = {
    "python": {
        "name": "python",
        "display_name": "Python",
        "aliases": ["py", "python3", "python"],
        "extensions": [".py"],
        "parser_engine": "Python stdlib ast + tokenize + symtable + radon",
    }
}

EXTENSION_TO_LANGUAGE: Dict[str, str] = {
    ".py": "python",
    ".pyw": "python",
}

AVAILABLE_REFACTORING_OPERATIONS: List[Dict[str, str]] = [
    {
        "id": "remove_unused_imports",
        "name": "Remove Unused Imports",
        "description": "Removes unused import statements and unused aliases while preserving __future__, wildcard, and dynamically referenced imports.",
    },
    {
        "id": "remove_unused_variables",
        "name": "Remove Unused Local Variables",
        "description": "Removes unused local variable assignments whose right-hand side is pure and side-effect free.",
    },
    {
        "id": "remove_unreachable_code",
        "name": "Remove Unreachable Code",
        "description": "Removes dead statements occurring after unconditional return, raise, break, or continue statements.",
    },
    {
        "id": "fix_mutable_default_arguments",
        "name": "Fix Mutable Default Arguments",
        "description": "Replaces mutable default arguments ([], {}, set()) with None and initializes fresh copies inside the function body.",
    },
    {
        "id": "simplify_boolean_expressions",
        "name": "Simplify Boolean Expressions",
        "description": "Simplifies redundant boolean returns (if cond: return True else: return False), double negations, and negated comparisons.",
    },
    {
        "id": "flatten_nested_conditionals",
        "name": "Flatten Nested Conditionals",
        "description": "Merges single nested if blocks, removes redundant else blocks after return/raise, and introduces guard clauses.",
    },
    {
        "id": "remove_redundant_pass",
        "name": "Remove Redundant Pass Statements",
        "description": "Removes unnecessary pass statements in blocks that already contain executable statements.",
    },
    {
        "id": "extract_duplicate_functions",
        "name": "Extract Duplicate Functions",
        "description": "Detects structurally identical functions via normalized AST comparison and delegates them to a shared helper function.",
    },
]

VALID_OPERATION_IDS: Set[str] = {op["id"] for op in AVAILABLE_REFACTORING_OPERATIONS}


def normalize_language(language: str | None, file_name: str | None = None) -> str:
    """Normalize a language string or infer it from a file name."""
    if language:
        cleaned = language.strip().lower()
        for lang_id, meta in SUPPORTED_LANGUAGES.items():
            if cleaned in meta["aliases"]:  # type: ignore[operator]
                return lang_id
        return cleaned

    if file_name:
        suffix = Path(file_name).suffix.lower()
        if suffix in EXTENSION_TO_LANGUAGE:
            return EXTENSION_TO_LANGUAGE[suffix]
        if suffix:
            return suffix.lstrip(".")

    return "unknown"
