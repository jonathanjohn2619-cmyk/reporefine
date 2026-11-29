"""
Unit tests for Module 4: Validator (backend/validator.py)
"""

import time
from pathlib import Path
import pytest

from backend.validator import (
    create_working_copy,
    cleanup_working_copy,
    detect_test_command,
    run_tests,
    apply_change,
    revert_change,
)


@pytest.fixture
def repo_with_passing_tests(tmp_path):
    repo = tmp_path / "valid_repo"
    repo.mkdir()

    src = repo / "src"
    src.mkdir()
    (src / "math_ops.py").write_text("def add(a, b):\n    return a + b\n")

    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_math.py").write_text(
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).parent.parent / 'src'))\nfrom math_ops import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )

    return repo


@pytest.fixture
def repo_with_failing_tests(tmp_path):
    repo = tmp_path / "failing_repo"
    repo.mkdir()

    src = repo / "src"
    src.mkdir()
    (src / "math_ops.py").write_text("def add(a, b):\n    return a - b\n")  # Bug: minus instead of plus

    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_math.py").write_text(
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).parent.parent / 'src'))\nfrom math_ops import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )

    return repo


@pytest.fixture
def repo_without_tests(tmp_path):
    repo = tmp_path / "no_tests_repo"
    repo.mkdir()
    (repo / "script.py").write_text("def greet(name):\n    return f'Hello {name}'\n")
    return repo


def test_create_and_cleanup_working_copy(repo_with_passing_tests):
    workdir = create_working_copy(repo_with_passing_tests)
    assert workdir.exists()
    assert (workdir / "src" / "math_ops.py").exists()

    # Modify file in workdir and verify original is untouched
    (workdir / "src" / "math_ops.py").write_text("modified")
    orig_code = (repo_with_passing_tests / "src" / "math_ops.py").read_text()
    assert "def add(a, b):" in orig_code

    cleanup_working_copy(workdir)
    assert not workdir.exists()


def test_detect_test_command(repo_with_passing_tests, repo_without_tests):
    cmd = detect_test_command(repo_with_passing_tests)
    assert cmd is not None
    assert "pytest" in cmd

    no_cmd = detect_test_command(repo_without_tests)
    assert no_cmd is None


def test_run_tests_passing(repo_with_passing_tests):
    workdir = create_working_copy(repo_with_passing_tests)
    try:
        result = run_tests(workdir)
        assert result["has_tests"] is True
        assert result["passed"] is True
        assert result["passed_tests"] >= 1
        assert result["failed_tests"] == 0
        assert result["low_confidence"] is False
    finally:
        cleanup_working_copy(workdir)


def test_run_tests_failing(repo_with_failing_tests):
    workdir = create_working_copy(repo_with_failing_tests)
    try:
        result = run_tests(workdir)
        assert result["has_tests"] is True
        assert result["passed"] is False
        assert result["failed_tests"] >= 1
        assert result["error_message"] is not None
    finally:
        cleanup_working_copy(workdir)


def test_run_tests_no_tests_fallback(repo_without_tests):
    workdir = create_working_copy(repo_without_tests)
    try:
        result = run_tests(workdir)
        assert result["has_tests"] is False
        assert result["passed"] is True
        assert result["low_confidence"] is True
    finally:
        cleanup_working_copy(workdir)


def test_apply_and_revert_change(tmp_path):
    repo = tmp_path / "code_repo"
    repo.mkdir()
    initial_code = """class Calculator:
    def add(self, a, b):
        return a + b

    def subtract(self, a, b):
        return a - b
"""
    file_path = repo / "calc.py"
    file_path.write_text(initial_code)

    workdir = create_working_copy(repo)
    try:
        new_method = """    def add(self, a, b):
        # Optimized
        return a + b"""

        # Replace lines 2-3 (add method)
        apply_change(workdir, "calc.py", start_line=2, end_line=3, new_source=new_method)
        updated_content = (workdir / "calc.py").read_text()

        assert "# Optimized" in updated_content
        assert "def subtract(self, a, b):" in updated_content

        # Revert change
        reverted = revert_change(workdir, "calc.py")
        assert reverted is True
        reverted_content = (workdir / "calc.py").read_text()
        assert reverted_content.strip() == initial_code.strip()
    finally:
        cleanup_working_copy(workdir)


def test_run_tests_timeout(tmp_path):
    repo = tmp_path / "timeout_repo"
    repo.mkdir()
    (repo / "test_hanging.py").write_text(
        "import time\ndef test_slow():\n    time.sleep(3)\n"
    )

    workdir = create_working_copy(repo)
    try:
        # Run with 1 second timeout
        result = run_tests(workdir, timeout=1)
        assert result["passed"] is False
        assert "timed out" in result["error_message"]
    finally:
        cleanup_working_copy(workdir)
