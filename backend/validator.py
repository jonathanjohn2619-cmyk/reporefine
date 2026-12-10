"""Validation, test runner, and code patching for RepoRefine."""

import ast
from dataclasses import dataclass
import logging
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Optional, Union

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 120


@dataclass
class TestResult:
    """Represents test run outcome."""
    passed: bool
    has_tests: bool
    tests_total: int
    tests_passing: int
    output: str
    error_message: Optional[str] = None
    timed_out: bool = False


def create_workdir(repo_path: Union[str, Path]) -> Path:
    """
    Create an isolated temporary working directory copy of the target repository.
    NEVER modifies the user's original directory.
    """
    src = Path(repo_path).resolve()
    if not src.exists() or not src.is_dir():
        raise FileNotFoundError(f"Source repository directory does not exist: {src}")

    temp_dir = Path(tempfile.mkdtemp(prefix="reporefine_work_"))
    ignored = shutil.ignore_patterns(
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".git",
        "node_modules",
        "build",
        "dist",
        ".pytest_cache",
        "*.pyc",
    )

    # Copy files into temp directory
    shutil.copytree(src, temp_dir, dirs_exist_ok=True, ignore=ignored)
    logger.info("Created temporary workspace at %s from %s", temp_dir, src)
    return temp_dir


def cleanup_workdir(workdir: Path) -> None:
    """Safely remove a temporary working directory."""
    if workdir.exists() and "reporefine_work_" in workdir.name:
        try:
            shutil.rmtree(workdir, ignore_errors=True)
            logger.info("Cleaned up workspace at %s", workdir)
        except Exception as e:
            logger.warning("Failed to remove temp workdir %s: %s", workdir, e)


def has_test_suite(workdir: Path) -> bool:
    """Check if repository contains pytest test files or test directories."""
    for p in workdir.rglob("*.py"):
        parts = set(p.parts)
        if ".venv" in parts or "__pycache__" in parts:
            continue
        if "tests" in parts or "test" in parts:
            return True
        name = p.name.lower()
        if name.startswith("test_") or name.endswith("_test.py"):
            return True
    return False


def _parse_test_counts(output: str) -> tuple[int, int]:
    """Parse pytest summary counts (passed, failed, total)."""
    passed = 0
    failed = 0

    pass_match = re.search(r"(\d+)\s+passed", output)
    if pass_match:
        passed = int(pass_match.group(1))

    fail_match = re.search(r"(\d+)\s+failed", output)
    if fail_match:
        failed = int(fail_match.group(1))

    error_match = re.search(r"(\d+)\s+error", output)
    if error_match:
        failed += int(error_match.group(1))

    total = passed + failed
    return total, passed


def run_tests(workdir: Path, timeout: int = DEFAULT_TIMEOUT) -> TestResult:
    """
    Run repository tests or perform syntax/structure validation if no tests exist.
    """
    if not has_test_suite(workdir):
        # Validate repository via AST syntax checking of all python files
        syntax_errors = []
        py_files = list(workdir.rglob("*.py"))
        for py_file in py_files:
            parts = set(py_file.parts)
            if ".venv" in parts or "__pycache__" in parts:
                continue
            try:
                ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            except Exception as e:
                syntax_errors.append(f"{py_file.relative_to(workdir)}: {e}")

        if syntax_errors:
            error_output = "\n".join(syntax_errors)
            return TestResult(
                passed=False,
                has_tests=False,
                tests_total=0,
                tests_passing=0,
                output=error_output,
                error_message="Syntax errors encountered during validation.",
            )

        return TestResult(
            passed=True,
            has_tests=False,
            tests_total=0,
            tests_passing=0,
            output="No test suite found. Validated via AST syntax analysis (low confidence: no tests).",
        )

    # Run pytest using sys.executable
    cmd = [sys.executable, "-m", "pytest", "-x", "-q"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        combined_output = f"{proc.stdout}\n{proc.stderr}".strip()
        passed = proc.returncode == 0
        total, passing = _parse_test_counts(combined_output)
        if total == 0 and passed:
            passing = 1
            total = 1

        return TestResult(
            passed=passed,
            has_tests=True,
            tests_total=total,
            tests_passing=passing,
            output=combined_output,
            error_message=None if passed else "Tests failed.",
        )

    except subprocess.TimeoutExpired as e:
        logger.error("Test execution timed out after %ds", timeout)
        out = (e.stdout or "") + (e.stderr or "")
        return TestResult(
            passed=False,
            has_tests=True,
            tests_total=0,
            tests_passing=0,
            output=f"Test run timed out after {timeout} seconds.\n{out}",
            error_message=f"TimeoutExpired: Tests exceeded {timeout}s limit.",
            timed_out=True,
        )
    except Exception as e:
        logger.error("Error executing test runner: %s", e)
        return TestResult(
            passed=False,
            has_tests=True,
            tests_total=0,
            tests_passing=0,
            output=str(e),
            error_message=f"Test runner execution crash: {e}",
        )


def validate_baseline(workdir: Path, timeout: int = DEFAULT_TIMEOUT) -> TestResult:
    """
    Establish a test baseline before any refactoring begins.
    If baseline tests fail, refactoring must be aborted.
    """
    logger.info("Establishing baseline test validation in %s", workdir)
    return run_tests(workdir, timeout=timeout)


def apply_change(
    workdir: Path,
    file_rel_path: str,
    start_line: int,
    end_line: int,
    new_source: str,
) -> None:
    """
    Replace lines start_line to end_line (1-indexed, inclusive) with new_source in workdir.
    Creates a .bak file for exact reversal.
    """
    target = (workdir / file_rel_path).resolve()
    if not target.exists():
        raise FileNotFoundError(f"Target file for refactoring not found: {target}")

    content = target.read_text(encoding="utf-8")
    lines = content.splitlines(keepends=True)

    # Create backup for exact revert
    bak_file = target.with_suffix(target.suffix + ".bak")
    if not bak_file.exists():
        bak_file.write_text(content, encoding="utf-8")

    # Determine original indentation of the target function start
    orig_start_line = lines[start_line - 1] if 0 <= start_line - 1 < len(lines) else ""
    leading_spaces = len(orig_start_line) - len(orig_start_line.lstrip(" "))

    # Re-indent replacement code if replacement is left-aligned but original was indented
    new_lines = new_source.splitlines(keepends=True)
    if new_lines and leading_spaces > 0:
        first_new_line = new_lines[0]
        first_new_indent = len(first_new_line) - len(first_new_line.lstrip(" "))
        if first_new_indent == 0:
            indent_str = " " * leading_spaces
            new_lines = [indent_str + nl if nl.strip() else nl for nl in new_lines]

    # Ensure last line has newline
    if new_lines and not new_lines[-1].endswith("\n"):
        new_lines[-1] = new_lines[-1] + "\n"

    # Splice replacement
    updated_lines = lines[: start_line - 1] + new_lines + lines[end_line:]
    target.write_text("".join(updated_lines), encoding="utf-8")
    logger.info("Applied refactoring change to %s (lines %d-%d)", file_rel_path, start_line, end_line)


def revert_change(workdir: Path, file_rel_path: str) -> bool:
    """
    Revert file in workdir back to its .bak copy.
    """
    target = (workdir / file_rel_path).resolve()
    bak_file = target.with_suffix(target.suffix + ".bak")

    if bak_file.exists():
        target.write_text(bak_file.read_text(encoding="utf-8"), encoding="utf-8")
        bak_file.unlink()
        logger.info("Successfully reverted change for %s", file_rel_path)
        return True

    logger.warning("No backup file found to revert for %s", file_rel_path)
    return False


def commit_change(workdir: Path, file_rel_path: str) -> None:
    """Remove backup file to commit the change."""
    target = (workdir / file_rel_path).resolve()
    bak_file = target.with_suffix(target.suffix + ".bak")
    if bak_file.exists():
        bak_file.unlink()
