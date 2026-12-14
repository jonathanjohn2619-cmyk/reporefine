"""Shared static analysis, refactoring, validation, and persistence for imported source."""

from typing import Dict, List

from backend.core.exceptions import RepoRefineError
from backend.database import get_session
from backend.schemas.requests import RepositoryFileInput
from backend.services.project_history import persist_repository_analysis
from backend.services.repository_service import (
    analyze_repository_files,
    refactor_repository_files,
)


def inspect_repository_files(repository_name: str, files: List[RepositoryFileInput]) -> Dict[str, object]:
    if not files:
        raise RepoRefineError(
            "No supported Python source files were found.",
            status_code=400,
            error_code="no_supported_files",
        )
    analysis = analyze_repository_files(repository_name=repository_name, files=files)
    return {
        "files_detected": len(files),
        "languages_detected": analysis.languages_detected,
        "files": [
            {"path": item.path, "language": item.language}
            for item in files
        ],
        "summary": analysis.summary,
    }


def run_import_pipeline(
    user_id: int,
    repository_name: str,
    repo_path: str,
    branch_name: str,
    files: List[RepositoryFileInput],
    save_run: bool = True,
) -> Dict[str, object]:
    """Run analysis, AST refactoring, static validation, and owner-scoped persistence."""
    if not files:
        raise RepoRefineError(
            "No supported Python source files were found.",
            status_code=400,
            error_code="no_supported_files",
        )

    analysis = analyze_repository_files(repository_name=repository_name, files=files)
    refactoring = refactor_repository_files(
        repository_name=repository_name,
        files=files,
        validate_results=True,
    )
    refactored_inputs = [
        RepositoryFileInput(
            path=item.path,
            content=item.refactored_code,
            language=item.language,
        )
        for item in refactoring.files
    ]
    after_analysis = analyze_repository_files(
        repository_name=repository_name,
        files=refactored_inputs,
    )

    project_id = None
    if save_run:
        with get_session() as session:
            run = persist_repository_analysis(
                session=session,
                user_id=user_id,
                repo_path=repo_path,
                branch_name=branch_name,
                analysis=analysis,
                source_files=files,
                refactoring=refactoring,
                after_analysis=after_analysis,
            )
            project_id = run.id

    return {
        "id": project_id,
        "project_id": project_id,
        "user_id": user_id,
        "repository": repository_name,
        "branch": branch_name,
        "status": "completed",
        "files_detected": len(files),
        "files_analyzed": analysis.analyzed_files,
        "languages_detected": analysis.languages_detected,
        "summary": analysis.summary,
        "analysis": analysis.model_dump(),
        "refactoring": {
            "status": refactoring.status,
            "files_refactored": refactoring.refactored_files_count,
            "files_unchanged": refactoring.unchanged_files_count,
            "files_skipped": refactoring.skipped_files_count,
            "validation_mode": "static_ast",
            "source_executed": False,
        },
    }
