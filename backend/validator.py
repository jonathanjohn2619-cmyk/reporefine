"""
RepoRefine - Validator Module (Module 4)
Manages temporary working directory copies, discovers and executes test suites,
validates syntax/import baselines, applies function replacements by line range,
and performs byte-exact reverts on test failures.
"""

import ast
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Patterns to ignore when copying repository to temporary working directory
COPY_IGNORE_PATTERNS = shutil.ignore_patterns(
    ".venv", "venv", "env", "__pycache__", ".git",
    "node_modules", "build", "dist", ".pytest_cache", "*.pyc"
)


# ---------------------------------------------------------------------------
# 1. Working Copy Management
# ---------------------------------------------------------------------------
def create_working_copy(
    source_repo: str | Path,
    target_base: Optional[str | Path] = None
) -> Path:
    """
    Creates an isolated temporary copy of the repository for testing and refactoring.
    NEVER modifies the original source folder.
    """
    source_path = Path(source_repo).resolve()
    if not source_path.exists():
        raise FileNotFoundError(f"Source repository does not exist: {source_repo}")

    if target_base:
        target_base_path = Path(target_base).resolve()
        target_base_path.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix="reporefine_run_", dir=str(target_base_path)))
    else:
        workdir = Path(tempfile.mkdtemp(prefix="reporefine_run_"))

    # Copy files ignoring virtual environments and caches
    for item in source_path.iterdir():
        dest = workdir / item.name
        if item.is_dir():
            if item.name in (".venv", "venv", "env", "__pycache__", ".git", "node_modules", ".pytest_cache", "build", "dist"):
                continue
            shutil.copytree(item, dest, ignore=COPY_IGNORE_PATTERNS)
        else:
            shutil.copy2(item, dest)

    return workdir


def cleanup_working_copy(workdir: Path) -> None:
    """Safely removes the temporary working directory."""
    try:
        if workdir.exists():
            shutil.rmtree(workdir, ignore_errors=True)
    except Exception as e:
        logger.warning(f"Failed to clean up working directory {workdir}: {e}")


# ---------------------------------------------------------------------------
# 2. Test Command Discovery
# ---------------------------------------------------------------------------
def detect_test_command(workdir: Path) -> Optional[List[str]]:
    """
    Detects whether the repository has a test suite.
    Returns the pytest execution command if tests exist, else None.
    """
    has_tests = False

    # Check for test directories or files
    for path in workdir.rglob("*.py"):
        # Skip hidden/virtualenv files
        if any(part in (".venv", "venv", "__pycache__", ".git") for part in path.parts):
            continue

        name = path.name.lower()
        if name.startswith("test_") or name.endswith("_test.py"):
            has_tests = True
            break
        for part in path.parts:
            if part.lower() in ("test", "tests"):
                has_tests = True
                break
        if has_tests:
            break

    if has_tests:
        return [sys.executable, "-m", "pytest", "-x", "-q"]
    return None


# ---------------------------------------------------------------------------
# 3. Test Runner & Syntax/Import Validator
# ---------------------------------------------------------------------------
def parse_pytest_output(output: str) -> Tuple[int, int, int]:
    """
    Extracts (total, passed, failed) counts from pytest terminal output.
    """
    passed = 0
    failed = 0

    # Match patterns like: "5 passed, 1 failed" or "3 passed" or "2 failed"
    pass_match = re.search(r"(\d+)\s+passed", output)
    fail_match = re.search(r"(\d+)\s+failed", output)
    err_match = re.search(r"(\d+)\s+error", output)

    if pass_match:
        passed = int(pass_match.group(1))
    if fail_match:
        failed += int(fail_match.group(1))
    if err_match:
        failed += int(err_match.group(1))

    total = passed + failed
    return total, passed, failed


def validate_syntax_and_imports(workdir: Path) -> Tuple[bool, str]:
    """
    Fallback validation for repos without test suites: checks syntax of all Python files.
    """
    py_files = [
        f for f in workdir.rglob("*.py")
        if not any(p in (".venv", "venv", "__pycache__", ".git") for p in f.parts)
    ]

    for py_file in py_files:
        try:
            code = py_file.read_text(encoding="utf-8", errors="replace")
            ast.parse(code, filename=str(py_file))
        except SyntaxError as err:
            return False, f"SyntaxError in {py_file.name}: {err.msg} at line {err.lineno}"
        except Exception as e:
            return False, f"File error in {py_file.name}: {e}"

    return True, "All files passed AST syntax validation."


def run_tests(workdir: Path, timeout: int = 120) -> Dict[str, Any]:
    """
    Executes repository tests in the working directory copy.
    Captures stdout/stderr, execution time, and returns structured results.
    Falls back to syntax checking if no test suite is present.
    """
    cmd = detect_test_command(workdir)
    start_time = time.perf_counter()

    # Case A: Repo has no tests
    if not cmd:
        valid_syntax, msg = validate_syntax_and_imports(workdir)
        exec_time = round(time.perf_counter() - start_time, 3)
        return {
            "has_tests": False,
            "passed": valid_syntax,
            "total_tests": 0,
            "passed_tests": 0,
            "failed_tests": 0 if valid_syntax else 1,
            "execution_time": exec_time,
            "output": msg,
            "error_message": None if valid_syntax else msg,
            "low_confidence": True,
        }

    # Case B: Repo has pytest tests
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        exec_time = round(time.perf_counter() - start_time, 3)
        combined_output = (proc.stdout or "") + "\n" + (proc.stderr or "")

        total, passed, failed = parse_pytest_output(combined_output)
        test_passed = (proc.returncode == 0)

        # If pytest succeeded but couldn't parse counts, default to passed
        if test_passed and total == 0:
            passed = 1
            total = 1

        return {
            "has_tests": True,
            "passed": test_passed,
            "total_tests": total,
            "passed_tests": passed,
            "failed_tests": failed,
            "execution_time": exec_time,
            "output": combined_output.strip(),
            "error_message": None if test_passed else combined_output.strip(),
            "low_confidence": False,
        }

    except subprocess.TimeoutExpired as e:
        exec_time = round(time.perf_counter() - start_time, 3)
        timeout_msg = f"Test suite timed out after {timeout} seconds."
        return {
            "has_tests": True,
            "passed": False,
            "total_tests": 0,
            "passed_tests": 0,
            "failed_tests": 1,
            "execution_time": exec_time,
            "output": timeout_msg,
            "error_message": timeout_msg,
            "low_confidence": False,
        }
    except Exception as e:
        exec_time = round(time.perf_counter() - start_time, 3)
        err_msg = f"Unexpected test execution error: {e}"
        return {
            "has_tests": True,
            "passed": False,
            "total_tests": 0,
            "passed_tests": 0,
            "failed_tests": 1,
            "execution_time": exec_time,
            "output": err_msg,
            "error_message": err_msg,
            "low_confidence": False,
        }


# ---------------------------------------------------------------------------
# 4. Code Modification & Exact Revert
# ---------------------------------------------------------------------------
def apply_change(
    workdir: Path,
    file_rel_path: str,
    start_line: int,
    end_line: int,
    new_source: str
) -> Path:
    """
    Replaces a function in the working copy by line range (1-indexed).
    Preserves surrounding file indentation and saves a byte-exact backup
    file (.orig) so changes can be cleanly reverted.
    """
    target_file = (workdir / file_rel_path).resolve()
    if not target_file.exists():
        raise FileNotFoundError(f"Target file does not exist in working copy: {target_file}")

    backup_file = target_file.with_suffix(target_file.suffix + ".orig")
    # Save original backup if not already present
    if not backup_file.exists():
        shutil.copy2(target_file, backup_file)

    content = target_file.read_text(encoding="utf-8", errors="replace")
    lines = content.splitlines(keepends=True)

    start_idx = max(0, start_line - 1)
    end_idx = min(len(lines), end_line)

    # Detect baseline indentation of the original function definition line
    original_first_line = lines[start_idx] if start_idx < len(lines) else ""
    indent_match = re.match(r"^(\s*)", original_first_line)
    base_indent = indent_match.group(1) if indent_match else ""

    # Check indentation of new_source and adjust if needed
    new_lines = new_source.splitlines(keepends=True)
    if new_lines:
        first_new_line = new_lines[0]
        new_indent_match = re.match(r"^(\s*)", first_new_line)
        new_indent = new_indent_match.group(1) if new_indent_match else ""

        # If original was indented (e.g. inside a class) and new code is at column 0, re-indent
        if base_indent and not new_indent:
            reindented = []
            for nl in new_lines:
                if nl.strip():
                    reindented.append(base_indent + nl)
                else:
                    reindented.append(nl)
            new_lines = reindented

    # Ensure last line ends with newline
    if new_lines and not new_lines[-1].endswith(("\n", "\r\n")):
        new_lines[-1] += "\n"

    # Assemble updated file lines
    updated_lines = lines[:start_idx] + new_lines + lines[end_idx:]
    target_file.write_text("".join(updated_lines), encoding="utf-8")

    return backup_file


def revert_change(
    workdir: Path,
    file_rel_path: str
) -> bool:
    """
    Restores the target file in the working directory from its .orig backup.
    Returns True if successfully reverted.
    """
    target_file = (workdir / file_rel_path).resolve()
    backup_file = target_file.with_suffix(target_file.suffix + ".orig")

    if backup_file.exists():
        shutil.copy2(backup_file, target_file)
        try:
            backup_file.unlink()
        except Exception as e:
            logger.debug(f"Failed to delete backup file {backup_file}: {e}")
        return True
    return False
