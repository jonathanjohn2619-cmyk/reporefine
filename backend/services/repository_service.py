"""Multi-file repository analysis and refactoring service."""

import ast
from typing import Any, Dict, List, Optional

from backend.analyzer import detect_duplicates, normalize_function_ast
from backend.core.config import MAX_REPO_FILES, MAX_REPO_TOTAL_CHARS, SUPPORTED_LANGUAGES, normalize_language
from backend.core.exceptions import InputTooLargeError, InvalidOperationError
from backend.schemas.requests import RepositoryFileInput
from backend.schemas.responses import (
    CrossFileIssue,
    RepositoryAnalyzeResponse,
    RepositoryFileAnalysisResult,
    RepositoryFileRefactorResult,
    RepositoryMetrics,
    RepositoryRefactorResponse,
    SkippedRepositoryFile,
)
from backend.services.ast_analyzer import analyze_python_source
from backend.services.refactor_engine import DEFAULT_OPERATION_ORDER, VALID_OPERATION_IDS, refactor_python_source


def _validate_repository_limits(files: List[RepositoryFileInput]) -> None:
    if len(files) > MAX_REPO_FILES:
        raise InputTooLargeError(
            f"Repository contains {len(files)} files, exceeding the limit of {MAX_REPO_FILES} files.",
            details={"file_count": len(files), "max_files": MAX_REPO_FILES},
        )
    total_chars = sum(len(f.content) for f in files)
    if total_chars > MAX_REPO_TOTAL_CHARS:
        raise InputTooLargeError(
            f"Total repository size ({total_chars} chars) exceeds limit of {MAX_REPO_TOTAL_CHARS} chars.",
            details={"total_chars": total_chars, "max_chars": MAX_REPO_TOTAL_CHARS},
        )


def analyze_repository_files(
    repository_name: str,
    files: List[RepositoryFileInput],
) -> RepositoryAnalyzeResponse:
    """Analyze multiple repository files as a cohesive project."""
    _validate_repository_limits(files)

    file_results: List[RepositoryFileAnalysisResult] = []
    languages_detected: Dict[str, int] = {}
    all_func_records: List[Dict[str, Any]] = []

    analyzed_count = 0
    unsupported_count = 0
    syntax_error_count = 0

    total_loc = 0
    total_sloc = 0
    total_functions = 0
    total_classes = 0
    complexity_sum = 0.0
    max_complexity = 0
    total_issues = 0
    issues_by_severity: Dict[str, int] = {"high": 0, "medium": 0, "low": 0}

    for item in files:
        lang = normalize_language(item.language, item.path)
        languages_detected[lang] = languages_detected.get(lang, 0) + 1

        if lang not in SUPPORTED_LANGUAGES:
            unsupported_count += 1
            file_results.append(
                RepositoryFileAnalysisResult(
                    path=item.path,
                    language=lang,
                    status="unsupported",
                    syntax_valid=False,
                    error=f"Language '{lang}' is not supported by the AST analyzer.",
                )
            )
            continue

        if not item.content.strip():
            analyzed_count += 1
            file_results.append(
                RepositoryFileAnalysisResult(
                    path=item.path,
                    language=lang,
                    status="analyzed",
                    syntax_valid=True,
                )
            )
            continue

        analysis = analyze_python_source(item.content, file_name=item.path, language=lang)
        if not analysis.syntax_valid:
            syntax_error_count += 1
            total_issues += len(analysis.issues)
            for iss in analysis.issues:
                issues_by_severity[iss.severity] = issues_by_severity.get(iss.severity, 0) + 1
            file_results.append(
                RepositoryFileAnalysisResult(
                    path=item.path,
                    language=lang,
                    status="syntax_error",
                    syntax_valid=False,
                    metrics=analysis.metrics,
                    issues=analysis.issues,
                    suggestions=analysis.suggestions,
                    error=analysis.issues[0].message if analysis.issues else "Syntax error",
                )
            )
            continue

        analyzed_count += 1
        m = analysis.metrics
        total_loc += m.lines_of_code
        total_sloc += m.sloc
        total_functions += m.function_count
        total_classes += m.class_count
        if m.function_count > 0:
            complexity_sum += m.avg_complexity * m.function_count
        if m.max_complexity > max_complexity:
            max_complexity = m.max_complexity

        total_issues += len(analysis.issues)
        for iss in analysis.issues:
            issues_by_severity[iss.severity] = issues_by_severity.get(iss.severity, 0) + 1

        # Collect function AST dumps for cross-file duplicate detection
        try:
            tree = ast.parse(item.content, filename=item.path)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    end_l = getattr(node, "end_lineno", node.lineno)
                    all_func_records.append({
                        "name": node.name,
                        "file": item.path,
                        "line_start": node.lineno,
                        "line_end": end_l,
                        "line_count": end_l - node.lineno + 1,
                        "complexity": 1,
                        "norm_dump": normalize_function_ast(node),
                    })
        except SyntaxError:
            pass

        file_results.append(
            RepositoryFileAnalysisResult(
                path=item.path,
                language=lang,
                status="analyzed",
                syntax_valid=True,
                metrics=m,
                issues=analysis.issues,
                suggestions=analysis.suggestions,
            )
        )

    # Cross-file duplicate detection
    dup_smells, dup_lines = detect_duplicates(all_func_records)
    cross_file_issues: List[CrossFileIssue] = []
    # Group duplicate smells by description to avoid listing each member separately
    seen_cross: set[str] = set()
    by_desc: Dict[str, List[Any]] = {}
    for d in dup_smells:
        by_desc.setdefault(d.description, []).append(d)

    # Actually detect cross-file groups by checking distinct files per normalized AST
    norm_groups: Dict[str, List[Dict[str, Any]]] = {}
    for fn in all_func_records:
        if fn["norm_dump"] and fn["line_count"] >= 4:
            norm_groups.setdefault(fn["norm_dump"], []).append(fn)

    for dump_key, group in norm_groups.items():
        distinct_files = {g["file"] for g in group}
        if len(group) >= 2 and len(distinct_files) >= 2 and dump_key not in seen_cross:
            seen_cross.add(dump_key)
            cross_file_issues.append(
                CrossFileIssue(
                    rule_id="CROSS_FILE_DUPLICATE",
                    category="duplication",
                    severity="medium",
                    message=(
                        f"Structurally identical function found across {len(distinct_files)} files: "
                        + ", ".join(f"{g['file']}:{g['name']}" for g in group)
                    ),
                    locations=[
                        {
                            "file": g["file"],
                            "function": g["name"],
                            "line_start": g["line_start"],
                            "line_end": g["line_end"],
                        }
                        for g in group
                    ],
                    suggestion="Extract shared logic into a common utility module imported by all callers.",
                )
            )

    avg_cc = round(complexity_sum / total_functions, 2) if total_functions > 0 else 0.0
    repo_metrics = RepositoryMetrics(
        total_lines_of_code=total_loc,
        total_sloc=total_sloc,
        total_functions=total_functions,
        total_classes=total_classes,
        avg_complexity=avg_cc,
        max_complexity=max_complexity,
        total_issues=total_issues + len(cross_file_issues),
        issues_by_severity=issues_by_severity,
        cross_file_duplicates=len(cross_file_issues),
        duplicate_lines=dup_lines,
    )

    overall_status = "completed" if syntax_error_count == 0 else "completed_with_errors"
    summary = (
        f"Analyzed repository '{repository_name}': {len(files)} total file(s), "
        f"{analyzed_count} analyzed, {unsupported_count} unsupported, {syntax_error_count} with syntax errors. "
        f"Detected {repo_metrics.total_issues} issue(s) across {total_functions} function(s)."
    )

    return RepositoryAnalyzeResponse(
        status=overall_status,
        repository_name=repository_name,
        total_files=len(files),
        analyzed_files=analyzed_count,
        unsupported_files=unsupported_count,
        syntax_error_files=syntax_error_count,
        languages_detected=languages_detected,
        repository_metrics=repo_metrics,
        cross_file_issues=cross_file_issues,
        files=file_results,
        summary=summary,
    )


def refactor_repository_files(
    repository_name: str,
    files: List[RepositoryFileInput],
    operations: Optional[List[str]] = None,
    validate_results: bool = True,
) -> RepositoryRefactorResponse:
    """Refactor supported files across a submitted repository without modifying disk files."""
    _validate_repository_limits(files)

    if operations is not None:
        if len(operations) == 0:
            raise InvalidOperationError([], list(VALID_OPERATION_IDS))
        invalid = [op for op in operations if op not in VALID_OPERATION_IDS]
        if invalid:
            raise InvalidOperationError(invalid, list(VALID_OPERATION_IDS))
        selected_ops = list(dict.fromkeys(operations))
    else:
        selected_ops = list(DEFAULT_OPERATION_ORDER)

    results: List[RepositoryFileRefactorResult] = []
    skipped_files: List[SkippedRepositoryFile] = []

    refactored_count = 0
    unchanged_count = 0
    total_modifications = 0

    for item in files:
        lang = normalize_language(item.language, item.path)
        if lang not in SUPPORTED_LANGUAGES:
            reason = f"Unsupported language '{lang}'; file preserved unchanged."
            skipped_files.append(SkippedRepositoryFile(path=item.path, language=lang, reason=reason))
            results.append(
                RepositoryFileRefactorResult(
                    path=item.path,
                    language=lang,
                    status="unsupported",
                    changed=False,
                    original_code=item.content,
                    refactored_code=item.content,
                    reason=reason,
                )
            )
            continue

        if not item.content.strip():
            unchanged_count += 1
            results.append(
                RepositoryFileRefactorResult(
                    path=item.path,
                    language=lang,
                    status="unchanged",
                    changed=False,
                    original_code=item.content,
                    refactored_code=item.content,
                    reason="File is empty or whitespace only.",
                )
            )
            continue

        try:
            ref = refactor_python_source(
                source_code=item.content,
                file_name=item.path,
                language=lang,
                operations=selected_ops,
                validate_result=validate_results,
            )
        except Exception as exc:
            reason = str(exc)
            skipped_files.append(SkippedRepositoryFile(path=item.path, language=lang, reason=reason))
            results.append(
                RepositoryFileRefactorResult(
                    path=item.path,
                    language=lang,
                    status="syntax_error",
                    changed=False,
                    original_code=item.content,
                    refactored_code=item.content,
                    reason=reason,
                )
            )
            continue

        if ref.changed:
            refactored_count += 1
            total_modifications += len(ref.modifications)
            file_status = "refactored"
        else:
            unchanged_count += 1
            file_status = "unchanged"

        results.append(
            RepositoryFileRefactorResult(
                path=item.path,
                language=lang,
                status=file_status,
                changed=ref.changed,
                original_code=ref.original_code,
                refactored_code=ref.refactored_code,
                modifications=ref.modifications,
                skipped_operations=ref.skipped_operations,
                diff=ref.diff,
                validation=ref.validation,
                reason=None if ref.changed else ref.summary,
            )
        )

    if refactored_count > 0 and skipped_files:
        overall_status = "partial"
    elif refactored_count > 0:
        overall_status = "refactored"
    else:
        overall_status = "no_changes"

    summary = (
        f"Processed repository '{repository_name}': {refactored_count} file(s) refactored "
        f"({total_modifications} modification(s)), {unchanged_count} unchanged, "
        f"{len(skipped_files)} skipped/unsupported."
    )

    return RepositoryRefactorResponse(
        status=overall_status,
        repository_name=repository_name,
        total_files=len(files),
        refactored_files_count=refactored_count,
        unchanged_files_count=unchanged_count,
        skipped_files_count=len(skipped_files),
        total_modifications=total_modifications,
        files=results,
        skipped_files=skipped_files,
        summary=summary,
    )
