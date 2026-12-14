"""Persist static repository-analysis findings against an owner-scoped run."""

from typing import List, Optional

from sqlalchemy.orm import Session

from backend.models import (
    Metrics,
    Run,
    RunStatus,
    Severity,
    Smell,
    SmellType,
    SourceFile,
    utc_now,
)
from backend.schemas.requests import RepositoryFileInput
from backend.schemas.responses import RepositoryAnalyzeResponse
from backend.schemas.responses import RepositoryRefactorResponse


def _smell_type(rule_id: str) -> SmellType:
    rule = rule_id.casefold()
    if "duplicate" in rule:
        return SmellType.DUPLICATE_CODE
    if "long_function" in rule or "long-function" in rule:
        return SmellType.LONG_FUNCTION
    if "complexity" in rule:
        return SmellType.HIGH_COMPLEXITY
    if "parameter" in rule:
        return SmellType.TOO_MANY_PARAMETERS
    if "nesting" in rule:
        return SmellType.DEEP_NESTING
    return SmellType.CONFUSING_STRUCTURE


def _severity(value: str) -> Severity:
    return Severity(value.casefold())


def persist_repository_analysis(
    session: Session,
    user_id: int,
    repo_path: str,
    branch_name: str,
    analysis: RepositoryAnalyzeResponse,
    source_files: Optional[List[RepositoryFileInput]] = None,
    refactoring: Optional[RepositoryRefactorResponse] = None,
    after_analysis: Optional[RepositoryAnalyzeResponse] = None,
) -> Run:
    source_by_path = {item.path: item for item in source_files or []}
    refactor_by_path = {
        item.path: item for item in refactoring.files
    } if refactoring is not None else {}
    run = Run(
        user_id=user_id,
        repo_path=repo_path,
        branch_name=branch_name,
        status=RunStatus.COMPLETED,
        finished_at=utc_now(),
        notes=(
            f"{analysis.summary} Static AST validation was used; uploaded source was not executed."
            if source_files is not None
            else analysis.summary
        ),
    )
    session.add(run)
    session.flush()

    for result in analysis.files:
        metrics = result.metrics
        source = source_by_path.get(result.path)
        refactored = refactor_by_path.get(result.path)
        validation = refactored.validation if refactored is not None else None
        session.add(
            SourceFile(
                run_id=run.id,
                file_path=result.path,
                language=result.language,
                source_code=source.content if source is not None else None,
                refactored_code=(
                    refactored.refactored_code if refactored is not None else None
                ),
                validation_passed=validation.is_valid if validation is not None else None,
                lines_of_code=metrics.lines_of_code if metrics else 0,
                ast_parsed=result.syntax_valid,
                error_message=result.error,
            )
        )
        for issue in result.issues:
            start = max(1, issue.line_start)
            session.add(
                Smell(
                    run_id=run.id,
                    file_path=result.path,
                    function_name=issue.symbol,
                    line_start=start,
                    line_end=max(start, issue.line_end),
                    smell_type=_smell_type(issue.rule_id),
                    severity=_severity(issue.severity),
                    description=issue.message,
                )
            )

    for issue in analysis.cross_file_issues:
        for location in issue.locations:
            path = str(location["file"])
            start = max(1, int(location["line_start"]))
            session.add(
                Smell(
                    run_id=run.id,
                    file_path=path,
                    function_name=str(location.get("function") or ""),
                    line_start=start,
                    line_end=max(start, int(location["line_end"])),
                    smell_type=SmellType.DUPLICATE_CODE,
                    severity=_severity(issue.severity),
                    description=issue.message,
                )
            )

    metrics = analysis.repository_metrics
    after_metrics = (
        after_analysis.repository_metrics
        if after_analysis is not None
        else metrics
    )
    long_function_count = sum(
        1
        for result in analysis.files
        for issue in result.issues
        if "long_function" in issue.rule_id.casefold()
    )
    session.add(
        Metrics(
            run_id=run.id,
            avg_complexity_before=metrics.avg_complexity,
            avg_complexity_after=after_metrics.avg_complexity,
            duplicate_lines_before=metrics.duplicate_lines,
            duplicate_lines_after=after_metrics.duplicate_lines,
            long_functions_before=long_function_count,
            long_functions_after=sum(
                1
                for result in after_analysis.files
                for issue in result.issues
                if "long_function" in issue.rule_id.casefold()
            )
            if after_analysis is not None
            else long_function_count,
        )
    )
    return run
