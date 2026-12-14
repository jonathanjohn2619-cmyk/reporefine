"""Tests for Module 1: Code Smell Analyzer."""

import ast
import os
from pathlib import Path
import pytest
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import create_db_engine, drop_db, init_db
from backend.models import Run, RunStatus, SmellType, Severity, SmellStatus
from backend.crud import create_run
from backend.analyzer import (
    CONFIG,
    analyze_project,
    detect_duplicates,
    find_python_files,
    normalize_function_ast,
)


@pytest.fixture(scope="function")
def in_memory_engine():
    engine = create_db_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    init_db(engine)
    yield engine
    drop_db(engine)
    engine.dispose()


@pytest.fixture(scope="function")
def session(in_memory_engine):
    session_factory = sessionmaker(bind=in_memory_engine, autocommit=False, autoflush=False)
    sess: Session = session_factory()
    try:
        yield sess
    finally:
        sess.close()


@pytest.fixture
def sample_code_dir(tmp_path: Path):
    """Create a temporary directory with various code smells and excluded folders."""
    # 1. Ignored directory
    venv_dir = tmp_path / ".venv" / "lib"
    venv_dir.mkdir(parents=True)
    (venv_dir / "ignored.py").write_text("def hidden(): pass\n")

    # 2. Ignored test directory
    test_dir = tmp_path / "tests"
    test_dir.mkdir(parents=True)
    (test_dir / "test_something.py").write_text("def test_foo(): assert True\n")

    # 3. Clean module
    src_dir = tmp_path / "src"
    src_dir.mkdir(parents=True)
    (src_dir / "clean.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n")

    # 4. Long function (> 40 lines)
    long_lines = ["def massive_function():\n"]
    for i in range(45):
        long_lines.append(f"    x_{i} = {i}\n")
    long_lines.append("    return x_0\n")
    (src_dir / "long_module.py").write_text("".join(long_lines))

    # 5. High complexity (> 10) & Deep nesting (> 3)
    complex_code = """
def complex_nested(x, y, z):
    if x > 0:
        for i in range(10):
            while y > 0:
                try:
                    if z == 1:
                        return 1
                    elif z == 2:
                        return 2
                    elif z == 3:
                        return 3
                    elif z == 4:
                        return 4
                    elif z == 5:
                        return 5
                    elif z == 6:
                        return 6
                    elif z == 7:
                        return 7
                    else:
                        return 0
                except Exception:
                    y -= 1
    return -1
"""
    (src_dir / "complex.py").write_text(complex_code)

    # 6. Too many parameters (> 5)
    params_code = """
def func_with_lots_of_args(a, b, c, d, e, f, g):
    return a + b + c + d + e + f + g
"""
    (src_dir / "params.py").write_text(params_code)

    # 7. Duplicate functions
    dups_code = """
def calculate_tax_ny(amount):
    sub = amount * 0.08
    rate = sub + 1.5
    total = amount + rate
    return total

def calculate_tax_ca(price):
    sub = price * 0.08
    rate = sub + 1.5
    total = price + rate
    return total
"""
    (src_dir / "duplicates.py").write_text(dups_code)

    # 8. Syntax error file
    (src_dir / "broken.py").write_text("def broken_syntax(:\n")

    return tmp_path


def test_find_python_files(sample_code_dir: Path):
    files = find_python_files(sample_code_dir)
    file_names = [f.name for f in files]

    assert "clean.py" in file_names
    assert "long_module.py" in file_names
    assert "complex.py" in file_names
    assert "params.py" in file_names
    assert "duplicates.py" in file_names
    assert "broken.py" in file_names

    # Check exclusions
    assert "ignored.py" not in file_names
    assert "test_something.py" not in file_names


def test_analyze_project(session: Session, sample_code_dir: Path):
    run = create_run(session, repo_path=str(sample_code_dir), branch_name="test")

    summary = analyze_project(
        project_id=run.id,
        folder_path=sample_code_dir,
        session=session,
    )

    assert summary["project_id"] == run.id
    assert summary["files_scanned"] == 6
    assert summary["smells_detected"] > 0

    smell_types = [s["smell_type"] for s in summary["smells"]]
    assert SmellType.LONG_FUNCTION.value in smell_types
    assert SmellType.HIGH_COMPLEXITY.value in smell_types
    assert SmellType.DEEP_NESTING.value in smell_types
    assert SmellType.TOO_MANY_PARAMETERS.value in smell_types
    assert SmellType.DUPLICATE_CODE.value in smell_types

    # Verify baseline metrics
    metrics = summary["baseline_metrics"]
    assert metrics["long_functions"] >= 1
    assert metrics["duplicate_lines"] >= 4
    assert metrics["avg_complexity"] > 0

    # Verify database records
    session.refresh(run)
    assert len(run.source_files) == 6
    assert len(run.smells) == summary["smells_detected"]
    assert run.metrics is not None
    assert run.metrics.avg_complexity_before > 0

    # Confirm broken.py was logged with ast_parsed=False
    broken_file = next(f for f in run.source_files if "broken.py" in f.file_path)
    assert broken_file.ast_parsed is False
    assert broken_file.error_message is not None
    assert "SyntaxError" in broken_file.error_message


def test_normalize_function_ast_does_not_mutate_nested_function_locations():
    source = (
        "def outer():\n"
        "    if True:\n"
        "        def nested():\n"
        "            return 1\n"
        "        return nested()\n"
    )
    tree = ast.parse(source)
    original_dump = ast.dump(tree, include_attributes=True)

    normalize_function_ast(tree.body[0])

    assert ast.dump(tree, include_attributes=True) == original_dump
