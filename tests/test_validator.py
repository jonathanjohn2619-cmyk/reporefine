"""Tests for Module 4: Validator and Test Runner."""

from pathlib import Path
import pytest

from backend.validator import (
    apply_change,
    cleanup_workdir,
    create_workdir,
    has_test_suite,
    revert_change,
    run_tests,
    validate_baseline,
)


@pytest.fixture
def repo_with_passing_tests(tmp_path: Path):
    repo = tmp_path / "app_passing"
    repo.mkdir()
    src = repo / "src"
    src.mkdir()
    (src / "math_ops.py").write_text("def add(a, b):\n    return a + b\n")

    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_math.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent.parent))\n"
        "from src.math_ops import add\n"
        "def test_add(): assert add(2, 3) == 5\n"
    )
    return repo


@pytest.fixture
def repo_with_failing_tests(tmp_path: Path):
    repo = tmp_path / "app_failing"
    repo.mkdir()
    (repo / "test_broken.py").write_text("def test_fail(): assert 1 == 2\n")
    return repo


@pytest.fixture
def repo_no_tests(tmp_path: Path):
    repo = tmp_path / "app_no_tests"
    repo.mkdir()
    (repo / "main.py").write_text("print('hello world')\n")
    return repo


def test_create_workdir_and_cleanup(repo_with_passing_tests: Path):
    workdir = create_workdir(repo_with_passing_tests)
    assert workdir.exists()
    assert workdir != repo_with_passing_tests
    assert (workdir / "src" / "math_ops.py").exists()

    # Modify file in workdir and verify original is unchanged
    (workdir / "src" / "math_ops.py").write_text("modified")
    assert "def add" in (repo_with_passing_tests / "src" / "math_ops.py").read_text()

    cleanup_workdir(workdir)
    assert not workdir.exists()


def test_run_tests_passing(repo_with_passing_tests: Path):
    workdir = create_workdir(repo_with_passing_tests)
    try:
        result = run_tests(workdir)
        assert result.passed is True
        assert result.has_tests is True
        assert result.tests_passing >= 1
    finally:
        cleanup_workdir(workdir)


def test_validate_baseline_failing(repo_with_failing_tests: Path):
    workdir = create_workdir(repo_with_failing_tests)
    try:
        baseline = validate_baseline(workdir)
        assert baseline.passed is False
        assert baseline.has_tests is True
        assert "assert 1 == 2" in baseline.output or "failed" in baseline.output
    finally:
        cleanup_workdir(workdir)


def test_run_tests_no_tests_syntax_check(repo_no_tests: Path):
    workdir = create_workdir(repo_no_tests)
    try:
        result = run_tests(workdir)
        assert result.passed is True
        assert result.has_tests is False
        assert "low confidence: no tests" in result.output
    finally:
        cleanup_workdir(workdir)


def test_apply_and_revert_change(repo_with_passing_tests: Path):
    workdir = create_workdir(repo_with_passing_tests)
    try:
        file_rel = "src/math_ops.py"
        original_text = (workdir / file_rel).read_text()

        # Apply refactoring replacement
        new_func = "def add(a, b):\n    # refactored\n    return a + b\n"
        apply_change(workdir, file_rel, start_line=1, end_line=2, new_source=new_func)

        modified_text = (workdir / file_rel).read_text()
        assert "# refactored" in modified_text
        assert (workdir / "src" / "math_ops.py.bak").exists()

        # Revert change
        reverted = revert_change(workdir, file_rel)
        assert reverted is True
        assert (workdir / file_rel).read_text() == original_text
        assert not (workdir / "src" / "math_ops.py.bak").exists()
    finally:
        cleanup_workdir(workdir)


def test_run_tests_timeout_handling(repo_with_passing_tests: Path):
    workdir = create_workdir(repo_with_passing_tests)
    try:
        # Intentionally inject an infinite loop in the test file
        test_file = workdir / "tests" / "test_math.py"
        test_file.write_text("import time\ndef test_slow(): time.sleep(10)\n")

        # Run with short timeout
        result = run_tests(workdir, timeout=1)
        assert result.passed is False
        assert result.timed_out is True
        assert "timed out" in result.output.lower()
    finally:
        cleanup_workdir(workdir)
