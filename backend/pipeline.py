"""Autonomous code refactoring pipeline orchestrator for RepoRefine."""

import logging
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict, List, Optional, Union

from dotenv import load_dotenv

try:
    from .database import get_session, SessionLocal
    from .models import Run, RunStatus, Severity, Smell, SmellStatus
    from .crud import (
        add_attempt,
        create_run,
        finish_run,
        get_run,
        get_run_summary,
        get_smells_for_run,
        update_after_metrics,
        update_run_status,
        update_smell_status,
    )
    from .analyzer import analyze_file_smells, analyze_project, detect_duplicates, find_python_files
    from .llm_client import LLMClient, get_llm_client
    from .refactor_agent import extract_context_from_source, generate_refactor
    from .validator import (
        apply_change,
        cleanup_workdir,
        commit_change,
        create_workdir,
        revert_change,
        run_tests,
        validate_baseline,
    )
except ImportError:
    from backend.database import get_session, SessionLocal
    from backend.models import Run, RunStatus, Severity, Smell, SmellStatus
    from backend.crud import (
        add_attempt,
        create_run,
        finish_run,
        get_run,
        get_run_summary,
        get_smells_for_run,
        update_after_metrics,
        update_run_status,
        update_smell_status,
    )
    from backend.analyzer import analyze_file_smells, analyze_project, detect_duplicates, find_python_files
    from backend.llm_client import LLMClient, get_llm_client
    from backend.refactor_agent import extract_context_from_source, generate_refactor
    from backend.validator import (
        apply_change,
        cleanup_workdir,
        commit_change,
        create_workdir,
        revert_change,
        run_tests,
        validate_baseline,
    )

load_dotenv()

# Setup dual logging (file and console)
log_file = Path("reporefine.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(str(log_file), encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("RepoRefine.Pipeline")

SEVERITY_ORDER: Dict[Severity, int] = {
    Severity.HIGH: 0,
    Severity.MEDIUM: 1,
    Severity.LOW: 2,
}


def _compute_after_metrics(workdir: Path) -> Dict[str, Any]:
    """Compute complexity, duplicate lines, and long functions on the modified workdir."""
    py_files = find_python_files(workdir)
    all_functions: List[Dict[str, Any]] = []
    total_complexity = 0
    total_functions = 0
    long_functions = 0

    for f in py_files:
        _, stats = analyze_file_smells(f, workdir)
        for fn in stats.get("functions", []):
            all_functions.append(fn)
            total_complexity += fn["complexity"]
            total_functions += 1
            if fn["line_count"] > 40:
                long_functions += 1

    _, duplicate_lines = detect_duplicates(all_functions)
    avg_complexity = round(total_complexity / total_functions, 2) if total_functions > 0 else 0.0

    return {
        "avg_complexity": avg_complexity,
        "duplicate_lines": duplicate_lines,
        "long_functions": long_functions,
    }


def run_pipeline(
    project_id: int,
    repo_path: Optional[Union[str, Path]] = None,
    llm_client: Optional[LLMClient] = None,
    session_factory: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Execute the autonomous refactoring pipeline:
      1. Copy repo to temporary workdir.
      2. Analyze AST smells and compute baseline metrics (ANALYSING).
      3. Validate baseline tests (VALIDATING).
      4. For each smell (ordered by severity), generate refactoring, apply, test, and retry on failure (REFACTORING).
      5. Re-analyze modified code for after metrics.
      6. Save refactored code to data/outputs/<project_id>/ (COMPLETED).
    """
    client = llm_client or get_llm_client()
    max_retries = int(os.getenv("MAX_RETRIES", "3"))

    with get_session(session_factory) as session:
        run = get_run(session, project_id)
        if run is None:
            raise ValueError(f"Project/Run ID {project_id} not found.")
        target_path = Path(repo_path or run.repo_path).resolve()

    workdir = create_workdir(target_path)
    logger.info("Starting refactoring pipeline for Project #%d on %s", project_id, target_path)

    try:
        # -------------------------------------------------------------
        # STAGE 1: ANALYSING
        # -------------------------------------------------------------
        with get_session(session_factory) as session:
            update_run_status(session, project_id, RunStatus.ANALYSING, notes="Analyzing codebase for smells...")

        logger.info("[Stage 1/5] Analyzing repository with AST analyzer...")
        with get_session(session_factory) as session:
            analysis_result = analyze_project(project_id, workdir, session=session)
        logger.info(
            "Analysis complete. Scanned %d files, detected %d smells.",
            analysis_result["files_scanned"],
            analysis_result["smells_detected"],
        )

        # -------------------------------------------------------------
        # STAGE 2: VALIDATING BASELINE
        # -------------------------------------------------------------
        with get_session(session_factory) as session:
            update_run_status(session, project_id, RunStatus.VALIDATING, notes="Validating baseline tests...")

        logger.info("[Stage 2/5] Validating test baseline...")
        baseline_res = validate_baseline(workdir)

        if not baseline_res.passed:
            msg = (
                "Baseline tests failed before any refactoring. "
                "Autonomous refactoring requires a passing baseline suite.\n"
                f"Output: {baseline_res.output[:300]}"
            )
            logger.error(msg)
            with get_session(session_factory) as session:
                finish_run(session, project_id, RunStatus.FAILED, notes=msg, baseline_tests_passed=False)
                return get_run_summary(session, project_id)

        with get_session(session_factory) as session:
            run = get_run(session, project_id)
            if run:
                run.baseline_tests_passed = True
                session.commit()

        # -------------------------------------------------------------
        # STAGE 3: REFACTORING
        # -------------------------------------------------------------
        with get_session(session_factory) as session:
            update_run_status(session, project_id, RunStatus.REFACTORING, notes="Refactoring detected smells...")

        logger.info("[Stage 3/5] Refactoring detected smells...")
        with get_session(session_factory) as session:
            smells = get_smells_for_run(session, project_id)
            # Order smells by severity: HIGH first, then MEDIUM, then LOW
            sorted_smells = sorted(smells, key=lambda s: SEVERITY_ORDER.get(s.severity, 99))

        for idx, smell in enumerate(sorted_smells, 1):
            file_path = workdir / smell.file_path
            logger.info(
                "Processing smell [%d/%d]: %s in %s (Lines %d-%d)",
                idx,
                len(sorted_smells),
                smell.smell_type.value,
                smell.file_path,
                smell.line_start,
                smell.line_end,
            )

            if not file_path.exists():
                logger.warning("Target file %s does not exist in workdir, skipping.", file_path)
                with get_session(session_factory) as session:
                    update_smell_status(session, smell.id, SmellStatus.SKIPPED)
                continue

            file_content = file_path.read_text(encoding="utf-8")
            file_lines = file_content.splitlines(keepends=True)

            # Extract target function lines
            func_lines = file_lines[smell.line_start - 1 : smell.line_end]
            original_code = "".join(func_lines)
            context = extract_context_from_source(file_content, smell.line_start, smell.line_end)

            previous_code: Optional[str] = None
            test_failure: Optional[str] = None
            refactor_accepted = False

            for attempt in range(1, max_retries + 1):
                logger.info("Attempt #%d/%d for smell #%d", attempt, max_retries, smell.id)
                refactor_res = generate_refactor(
                    llm_client=client,
                    smell_type=smell.smell_type,
                    smell_description=smell.description,
                    function_source=original_code,
                    context=context,
                    attempt_number=attempt,
                    previous_code=previous_code,
                    test_failure=test_failure,
                )

                if not refactor_res.is_valid_ast or not refactor_res.new_code:
                    logger.warning("Attempt #%d returned invalid AST: %s", attempt, refactor_res.error)
                    with get_session(session_factory) as session:
                        add_attempt(
                            session=session,
                            smell_id=smell.id,
                            attempt_number=attempt,
                            original_code=original_code,
                            new_code=refactor_res.new_code,
                            tests_passed=False,
                            test_output=refactor_res.error or "Invalid AST generated.",
                            accepted=False,
                        )
                    test_failure = f"SyntaxError / Invalid AST: {refactor_res.error}"
                    continue

                # Apply code change to workdir
                try:
                    apply_change(
                        workdir=workdir,
                        file_rel_path=smell.file_path,
                        start_line=smell.line_start,
                        end_line=smell.line_end,
                        new_source=refactor_res.new_code,
                    )
                except Exception as e:
                    logger.error("Failed to apply change: %s", e)
                    with get_session(session_factory) as session:
                        add_attempt(
                            session=session,
                            smell_id=smell.id,
                            attempt_number=attempt,
                            original_code=original_code,
                            new_code=refactor_res.new_code,
                            tests_passed=False,
                            test_output=f"Patch error: {e}",
                            accepted=False,
                        )
                    continue

                # Run tests to validate change
                test_run = run_tests(workdir)

                if test_run.passed:
                    logger.info("Tests PASSED for smell #%d on attempt #%d!", smell.id, attempt)
                    commit_change(workdir, smell.file_path)
                    with get_session(session_factory) as session:
                        add_attempt(
                            session=session,
                            smell_id=smell.id,
                            attempt_number=attempt,
                            original_code=original_code,
                            new_code=refactor_res.new_code,
                            tests_passed=True,
                            test_output=test_run.output,
                            accepted=True,
                        )
                        update_smell_status(session, smell.id, SmellStatus.REFACTORED)
                    refactor_accepted = True
                    break
                else:
                    logger.warning("Tests FAILED for smell #%d on attempt #%d. Reverting.", smell.id, attempt)
                    revert_change(workdir, smell.file_path)
                    with get_session(session_factory) as session:
                        add_attempt(
                            session=session,
                            smell_id=smell.id,
                            attempt_number=attempt,
                            original_code=original_code,
                            new_code=refactor_res.new_code,
                            tests_passed=False,
                            test_output=test_run.output,
                            accepted=False,
                        )
                    previous_code = refactor_res.new_code
                    test_failure = test_run.output

            if not refactor_accepted:
                logger.warning("Smell #%d rejected after %d failed attempt(s).", smell.id, max_retries)
                with get_session(session_factory) as session:
                    update_smell_status(session, smell.id, SmellStatus.REJECTED)

        # -------------------------------------------------------------
        # STAGE 4: AFTER METRICS
        # -------------------------------------------------------------
        logger.info("[Stage 4/5] Computing after-refactoring metrics...")
        after_metrics = _compute_after_metrics(workdir)
        final_test = run_tests(workdir)

        with get_session(session_factory) as session:
            update_after_metrics(
                session=session,
                run_id=project_id,
                avg_complexity_after=after_metrics["avg_complexity"],
                duplicate_lines_after=after_metrics["duplicate_lines"],
                long_functions_after=after_metrics["long_functions"],
                tests_total=final_test.tests_total,
                tests_passing=final_test.tests_passing,
            )

        # -------------------------------------------------------------
        # STAGE 5: SAVE FINAL OUTPUT COPY
        # -------------------------------------------------------------
        logger.info("[Stage 5/5] Exporting refactored project files...")
        output_dir = Path("data/outputs") / str(project_id)
        if output_dir.exists():
            shutil.rmtree(output_dir, ignore_errors=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        shutil.copytree(
            workdir,
            output_dir,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("*.bak", "__pycache__", ".pytest_cache"),
        )
        logger.info("Refactored code saved to %s", output_dir)

        # Complete Run
        with get_session(session_factory) as session:
            finish_run(
                session=session,
                run_id=project_id,
                status=RunStatus.COMPLETED,
                notes=f"Refactoring complete. Output saved to {output_dir}",
            )
            return get_run_summary(session, project_id)

    except Exception as e:
        logger.exception("Unexpected pipeline failure for Project #%d: %s", project_id, e)
        with get_session(session_factory) as session:
            try:
                finish_run(session, project_id, RunStatus.FAILED, notes=f"Pipeline exception: {e}")
            except Exception:
                pass
            return get_run_summary(session, project_id)

    finally:
        cleanup_workdir(workdir)


def main() -> None:
    """CLI entrypoint: python -m backend.pipeline <folder_path>"""
    if len(sys.argv) < 2:
        print("Usage: python -m backend.pipeline <folder_path>")
        sys.exit(1)

    target_folder = Path(sys.argv[1]).resolve()
    if not target_folder.exists():
        print(f"Error: Target directory does not exist: {target_folder}")
        sys.exit(1)

    print("=" * 60)
    print("RepoRefine - Autonomous Code Refactoring Pipeline CLI")
    print(f"Target: {target_folder}")
    print("=" * 60)

    # Initialize DB
    from backend.database import init_db
    init_db()

    with get_session() as session:
        run = create_run(
            session=session,
            repo_path=str(target_folder),
            branch_name="cli-run",
            notes="Executed via CLI",
        )
        project_id = run.id

    print(f"-> Created Project ID: {project_id}")
    summary = run_pipeline(project_id=project_id, repo_path=target_folder)

    print("\n" + "=" * 60)
    print("PIPELINE EXECUTION SUMMARY")
    print("=" * 60)
    r = summary["run"]
    status_val = r.status.value if hasattr(r.status, "value") else str(r.status)
    print(f"Project ID: {r.id} | Final Status: {status_val.upper()}")
    print(f"Smells by Type: {summary['smells_by_type']}")
    print(f"Smells by Status: {summary['smells_by_status']}")
    print(f"Accepted Attempts: {summary['accepted_attempts']} | Rejected: {summary['rejected_attempts']}")

    m = summary.get("metrics")
    if m:
        print("\nMETRICS:")
        print(f"  Complexity:        {m.avg_complexity_before:.1f} -> {m.avg_complexity_after:.1f}")
        print(f"  Duplicate lines:   {m.duplicate_lines_before} -> {m.duplicate_lines_after}")
        print(f"  Long functions:    {m.long_functions_before} -> {m.long_functions_after}")
        print(f"  Tests passing:     {m.tests_passing}/{m.tests_total}")

    output_dir = Path("data/outputs") / str(project_id)
    if output_dir.exists():
        print(f"\nRefactored output files available at: {output_dir}")
    print("=" * 60)


if __name__ == "__main__":
    main()
