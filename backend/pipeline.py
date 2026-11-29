"""
RepoRefine - Pipeline Module (Module 5)
Orchestrates the entire autonomous refactoring lifecycle:
1. Analyse code smells and compute baseline metrics.
2. Validate the test baseline before attempting any refactoring.
3. For each smell, generate refactoring with the LLM, apply to working copy, run tests,
   keep if tests pass, revert and retry if tests fail (up to MAX_RETRIES).
4. Re-analyze the working copy to calculate AFTER metrics.
5. Export final verified refactored code to data/outputs/<project_id>/.
6. Comprehensive exception handling ensuring projects never hang in 'running' state.
"""

import json
import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session
from dotenv import load_dotenv

load_dotenv()

# Safe imports
try:
    from backend.database import SessionLocal
    from backend.models import Project, SourceFile, AnalysisResult, RefactoringResult, TestResult
    from backend import crud
    from backend.analyzer import analyze_project, analyze_file_ast, collect_python_files
    from backend.llm_client import LLMClient, get_llm_client
    from backend.refactor_agent import (
        RefactorAgent,
        extract_file_imports,
        extract_function_source,
    )
    from backend.validator import (
        create_working_copy,
        cleanup_working_copy,
        run_tests,
        apply_change,
        revert_change,
    )
except ImportError:
    from database import SessionLocal
    from models import Project, SourceFile, AnalysisResult, RefactoringResult, TestResult
    import crud
    from analyzer import analyze_project, analyze_file_ast, collect_python_files
    from llm_client import LLMClient, get_llm_client
    from refactor_agent import (
        RefactorAgent,
        extract_file_imports,
        extract_function_source,
    )
    from validator import (
        create_working_copy,
        cleanup_working_copy,
        run_tests,
        apply_change,
        revert_change,
    )

# ---------------------------------------------------------------------------
# Setup Logging to File & Console
# ---------------------------------------------------------------------------
LOG_DIR = Path("data/logs")
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "pipeline.log"

logger = logging.getLogger("reporefine.pipeline")
logger.setLevel(logging.INFO)

# Formatter
log_formatter = logging.Formatter(
    "[%(asctime)s] [%(levelname)s] [Project %(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# File handler
file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
file_handler.setFormatter(log_formatter)
if not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
    logger.addHandler(file_handler)

# Stream/Console handler
stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setFormatter(log_formatter)
if not any(isinstance(h, logging.StreamHandler) for h in logger.handlers):
    logger.addHandler(stream_handler)


# ---------------------------------------------------------------------------
# Pipeline Status Progression
# ---------------------------------------------------------------------------
STATUS_STAGES = ("analysing", "validating", "refactoring", "completed", "failed")
SEVERITY_ORDER = {"high": 1, "medium": 2, "low": 3}


def compute_after_metrics(workdir: Path) -> Dict[str, Any]:
    """
    Re-scans the working directory after refactorings have been applied to determine
    the improved AFTER metrics (complexity, function count, smells).
    """
    py_files = collect_python_files(workdir)
    complexities = []
    total_smells = 0
    long_funcs = 0

    for f in py_files:
        try:
            code = f.read_text(encoding="utf-8", errors="replace")
            smells, metrics = analyze_file_ast(f, code)
            complexities.extend(metrics.get("complexities", []))
            total_smells += len(smells)
            long_funcs += sum(1 for s in smells if s["smell_type"] == "long_function")
        except Exception as e:
            logger.debug(f"Error computing after metrics for {f}: {e}")

    avg_complexity = (
        round(sum(complexities) / len(complexities), 2)
        if complexities else 1.0
    )

    return {
        "average_complexity": avg_complexity,
        "long_function_count": long_funcs,
        "remaining_smells": total_smells,
    }


# ---------------------------------------------------------------------------
# Main Pipeline Orchestrator
# ---------------------------------------------------------------------------
def run_pipeline(
    project_id: int,
    folder_path: Optional[str | Path] = None,
    db: Optional[Session] = None,
    llm_client: Optional[LLMClient] = None,
) -> Dict[str, Any]:
    """
    Executes the end-to-end autonomous refactoring pipeline:
    1. Analyse project -> baseline metrics and code smell analysis saved in DB.
    2. Establish test baseline on temporary working copy.
    3. Generate, apply, test, and keep/revert refactorings per smell.
    4. Compute after metrics.
    5. Save refactored repository to data/outputs/<project_id>/.
    6. Update final status to completed (or failed).
    """
    should_close_db = False
    if db is None:
        db = SessionLocal()
        should_close_db = True

    workdir: Optional[Path] = None
    output_dir = Path("data/outputs") / str(project_id)

    max_retries = int(os.getenv("MAX_RETRIES", "3"))
    agent = RefactorAgent(client=llm_client or get_llm_client())

    logger.info(f"Starting RepoRefine Pipeline for Project ID: {project_id}")

    try:
        # Retrieve project record
        project = crud.get_project_by_id(db, project_id)
        if not project:
            raise ValueError(f"Project {project_id} not found in database.")

        repo_dir = Path(folder_path or project.repo_path or "").resolve()
        if not repo_dir.exists():
            raise FileNotFoundError(f"Target repository path does not exist: {repo_dir}")

        # Ensure repo_path is saved on the project
        crud.update_project(db, project_id, repo_path=str(repo_dir))

        # ===================================================================
        # STAGE 1: Analysing
        # ===================================================================
        logger.info(f"[Stage 1/5] Analysing repository: {repo_dir}")
        crud.update_project(
            db, project_id, status="analysing", error_message=""
        )

        analysis_summary = analyze_project(project_id, repo_dir, db=db)
        baseline_metrics = analysis_summary["baseline_metrics"]
        logger.info(
            f"Analysis complete. Total smells: {analysis_summary['total_smells']}, "
            f"Avg CC: {baseline_metrics['average_complexity']}"
        )

        # ===================================================================
        # STAGE 2: Validating Baseline
        # ===================================================================
        logger.info("[Stage 2/5] Creating working copy and validating baseline tests...")
        crud.update_project(db, project_id, status="validating")

        workdir = create_working_copy(repo_dir)
        baseline_test = run_tests(workdir)

        if not baseline_test["passed"]:
            fail_msg = (
                f"Baseline tests failed prior to refactoring: {baseline_test.get('error_message')}. "
                "Aborting pipeline to preserve repository integrity."
            )
            logger.error(fail_msg)
            crud.update_project(
                db=db,
                project_id=project_id,
                status="failed",
                error_message=fail_msg,
            )
            return {
                "success": False,
                "project_id": project_id,
                "status": "failed",
                "error": fail_msg,
                "baseline_test": baseline_test,
            }

        logger.info(
            f"Baseline validated successfully. "
            f"(Tests: {baseline_test['total_tests']}, Low Confidence: {baseline_test['low_confidence']})"
        )

        # ===================================================================
        # STAGE 3: Refactoring Each Smell
        # ===================================================================
        logger.info("[Stage 3/5] Starting autonomous refactoring loop...")
        crud.update_project(db, project_id, status="refactoring")

        # Fetch all files and analysis smells for this project
        project_history = crud.get_complete_project_history(db, project_id)
        if not project_history:
            raise RuntimeError(f"Could not load project history for project {project_id}")

        all_smells: List[Tuple[SourceFile, AnalysisResult]] = []
        for sf in project_history.source_files:
            for ar in sf.analysis_results:
                # Skip raw syntax errors from being refactored
                if ar.smell_type == "syntax_error":
                    continue
                all_smells.append((sf, ar))

        # Sort smells by severity: high -> medium -> low
        all_smells.sort(key=lambda item: SEVERITY_ORDER.get(item[1].severity.lower(), 4))
        total_smells_count = len(all_smells)
        logger.info(f"Discovered {total_smells_count} candidate code smells to refactor.")

        smells_refactored = 0
        smells_rejected = 0

        for idx, (source_file, smell) in enumerate(all_smells, start=1):
            file_rel_path = source_file.file_path
            target_file_path = workdir / file_rel_path
            if not target_file_path.exists():
                logger.warning(f"File {file_rel_path} not found in working copy, skipping smell.")
                continue

            current_content = target_file_path.read_text(encoding="utf-8", errors="replace")
            imports_context = extract_file_imports(current_content)
            original_function_src = extract_function_source(
                current_content,
                start_line=smell.line_number or 1,
                end_line=smell.end_line_number or smell.line_number or 1,
            )

            logger.info(
                f"[{idx}/{total_smells_count}] Refactoring {smell.smell_type} in {file_rel_path} "
                f"({smell.function_name} at lines {smell.line_number}-{smell.end_line_number})"
            )

            # Retry loop
            prev_attempt_code: Optional[str] = None
            prev_test_error: Optional[str] = None
            smell_resolved = False

            for attempt in range(1, max_retries + 1):
                logger.info(f"  Attempt {attempt}/{max_retries}...")
                refactor_res = agent.refactor(
                    smell_type=smell.smell_type,
                    smell_description=smell.description,
                    function_source=original_function_src,
                    file_context=imports_context,
                    function_name=smell.function_name,
                    attempt_number=attempt,
                    previous_attempt=prev_attempt_code,
                    error_feedback=prev_test_error,
                )

                if not refactor_res["success"] or not refactor_res["new_source"]:
                    # LLM returned broken or unparsable code
                    logger.warning(f"  Attempt {attempt} failed: {refactor_res.get('error')}")
                    rf_record = crud.save_refactoring_result(
                        db=db,
                        analysis_id=smell.analysis_id,
                        original_code=original_function_src,
                        improved_code=refactor_res.get("raw_response", ""),
                        explanation=f"Generation failed: {refactor_res.get('error')}",
                        ai_model=agent.client.__class__.__name__,
                        status="failed",
                        attempt_number=attempt,
                    )
                    crud.save_test_result(
                        db=db,
                        refactor_id=rf_record.refactor_id,
                        total_tests=0,
                        passed_tests=0,
                        failed_tests=1,
                        execution_time=0.0,
                        status="error",
                        error_message=refactor_res.get("error", "Code generation error"),
                    )
                    prev_attempt_code = None
                    prev_test_error = refactor_res.get("error")
                    continue

                new_source = refactor_res["new_source"]

                # Apply change to working directory
                apply_change(
                    workdir=workdir,
                    file_rel_path=file_rel_path,
                    start_line=smell.line_number or 1,
                    end_line=smell.end_line_number or smell.line_number or 1,
                    new_source=new_source,
                )

                # Execute regression test suite
                test_run = run_tests(workdir)

                # Persist refactoring attempt and test results in database
                rf_record = crud.save_refactoring_result(
                    db=db,
                    analysis_id=smell.analysis_id,
                    original_code=original_function_src,
                    improved_code=new_source,
                    explanation=f"Autonomous refactoring of {smell.smell_type}",
                    ai_model=agent.client.__class__.__name__,
                    status="passed" if test_run["passed"] else "failed",
                    attempt_number=attempt,
                )

                crud.save_test_result(
                    db=db,
                    refactor_id=rf_record.refactor_id,
                    total_tests=test_run["total_tests"],
                    passed_tests=test_run["passed_tests"],
                    failed_tests=test_run["failed_tests"],
                    execution_time=test_run["execution_time"],
                    status="passed" if test_run["passed"] else "failed",
                    error_message=test_run["error_message"],
                )

                if test_run["passed"]:
                    logger.info(f"  [✓] Attempt {attempt} PASSED regression tests! Keeping refactoring.")
                    smell_resolved = True
                    smells_refactored += 1
                    # Clean up .orig backup so change is permanent in working copy
                    backup_file = (workdir / file_rel_path).with_suffix(
                        (workdir / file_rel_path).suffix + ".orig"
                    )
                    if backup_file.exists():
                        backup_file.unlink()
                    break
                else:
                    logger.warning(
                        f"  [✗] Attempt {attempt} FAILED tests. Reverting and diagnosing error..."
                    )
                    revert_change(workdir, file_rel_path)
                    prev_attempt_code = new_source
                    prev_test_error = test_run.get("error_message") or test_run.get("output", "")

            if not smell_resolved:
                logger.info(f"  [!] Smell {smell.smell_type} rejected after {max_retries} attempts.")
                smells_rejected += 1

        # ===================================================================
        # STAGE 4: Re-calculate AFTER Metrics
        # ===================================================================
        logger.info("[Stage 4/5] Re-analysing working copy for AFTER metrics...")
        after_metrics = compute_after_metrics(workdir)
        logger.info(f"After metrics computed: {after_metrics}")

        # ===================================================================
        # STAGE 5: Export Refactored Repo
        # ===================================================================
        logger.info(f"[Stage 5/5] Exporting refactored files to {output_dir}...")
        if output_dir.exists():
            shutil.rmtree(output_dir, ignore_errors=True)
        output_dir.parent.mkdir(parents=True, exist_ok=True)

        shutil.copytree(
            workdir,
            output_dir,
            ignore=shutil.ignore_patterns("*.orig", ".pytest_cache", "__pycache__"),
            dirs_exist_ok=True,
        )

        # Clean any remaining .orig files in output_dir
        for orig in output_dir.rglob("*.orig"):
            try:
                orig.unlink()
            except Exception:
                pass

        # Update Project record with completed status and metrics
        crud.update_project(
            db=db,
            project_id=project_id,
            status="completed",
            after_metrics=json.dumps(after_metrics),
            error_message="",
        )

        logger.info(
            f"[✓] Pipeline complete! Refactored: {smells_refactored}, "
            f"Rejected: {smells_rejected}. Output saved in {output_dir}"
        )

        return {
            "success": True,
            "project_id": project_id,
            "status": "completed",
            "output_dir": str(output_dir),
            "smells_total": total_smells_count,
            "smells_refactored": smells_refactored,
            "smells_rejected": smells_rejected,
            "baseline_metrics": baseline_metrics,
            "after_metrics": after_metrics,
        }

    except Exception as err:
        logger.exception(f"Pipeline crashed for project {project_id}: {err}")
        try:
            crud.update_project(
                db=db,
                project_id=project_id,
                status="failed",
                error_message=f"Pipeline error: {str(err)}",
            )
        except Exception as db_err:
            logger.error(f"Failed to record failed status in DB: {db_err}")

        return {
            "success": False,
            "project_id": project_id,
            "status": "failed",
            "error": str(err),
        }

    finally:
        if workdir and workdir.exists():
            cleanup_working_copy(workdir)
        if should_close_db:
            db.close()


# ---------------------------------------------------------------------------
# CLI Execution: python -m backend.pipeline <folder_path>
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python -m backend.pipeline <folder_path>")
        sys.exit(1)

    target_folder = Path(sys.argv[1]).resolve()
    if not target_folder.exists():
        print(f"Error: Folder does not exist: {target_folder}", file=sys.stderr)
        sys.exit(1)

    # Ensure DB tables are initialized
    try:
        from backend.database import init_db
    except ImportError:
        from database import init_db

    init_db()

    cli_db = SessionLocal()
    try:
        proj_name = target_folder.name or "CLI_Project"
        cli_project = crud.create_project(
            db=cli_db,
            project_name=proj_name,
            repo_path=str(target_folder),
            description="Created via RepoRefine CLI",
        )
        print("=" * 65)
        print("  RepoRefine - Autonomous Refactoring Agent (CLI)")
        print(f"  Project: {cli_project.project_name} (ID: {cli_project.project_id})")
        print(f"  Target:  {target_folder}")
        print("=" * 65)

        result = run_pipeline(
            project_id=cli_project.project_id,
            folder_path=target_folder,
            db=cli_db,
        )

        print("\n" + "=" * 65)
        print("  PIPELINE EXECUTION SUMMARY")
        print("=" * 65)
        print(f"  Status:             {result.get('status', 'unknown').upper()}")
        print(f"  Total Smells:       {result.get('smells_total', 0)}")
        print(f"  Refactored:         {result.get('smells_refactored', 0)}")
        print(f"  Rejected:           {result.get('smells_rejected', 0)}")

        b_metric = result.get("baseline_metrics", {})
        a_metric = result.get("after_metrics", {})
        print("\n  Baseline Metrics:")
        print(f"    - Avg Complexity: {b_metric.get('average_complexity', 'N/A')}")
        print(f"    - Long Functions: {b_metric.get('long_function_count', 'N/A')}")
        print(f"    - Duplicate Lines:{b_metric.get('duplicate_line_count', 'N/A')}")

        if a_metric:
            print("\n  After Metrics:")
            print(f"    - Avg Complexity: {a_metric.get('average_complexity', 'N/A')}")
            print(f"    - Long Functions: {a_metric.get('long_function_count', 'N/A')}")
            print(f"    - Rem. Smells:    {a_metric.get('remaining_smells', 'N/A')}")

        if result.get("output_dir"):
            print(f"\n  Refactored Output:  {result['output_dir']}")
        if result.get("error"):
            print(f"\n  Error Details:      {result['error']}")
        print("=" * 65)
    finally:
        cli_db.close()
