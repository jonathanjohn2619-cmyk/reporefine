"""
Unit tests for Module 1: Analyzer (backend/analyzer.py)
"""

import sqlite3
import pytest
from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.database import Base
from backend.models import Project, SourceFile, AnalysisResult
from backend import crud
from backend.analyzer import (
    collect_python_files,
    analyze_file_ast,
    analyze_project,
    CONFIG,
)


@pytest.fixture
def temp_db(tmp_path):
    db_file = tmp_path / "analyzer_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        if isinstance(dbapi_connection, sqlite3.Connection):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture
def sample_code_dir(tmp_path):
    repo = tmp_path / "mock_repo"
    repo.mkdir()

    # Ignorable directories
    (repo / ".venv").mkdir()
    (repo / ".venv" / "ignored.py").write_text("x = 1")
    (repo / "__pycache__").mkdir()
    (repo / "__pycache__" / "cached.py").write_text("x = 1")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text("def test_ok(): assert True")

    # Regular file with test naming to be ignored
    (repo / "test_dummy.py").write_text("def test_dummy(): pass")

    # Real source files
    src = repo / "src"
    src.mkdir()

    # 1. Normal file
    (src / "normal.py").write_text(
        "def add(a, b):\n    return a + b\n"
    )

    # 2. Long function (> 40 lines)
    long_body = "\n".join([f"    x_{i} = {i}" for i in range(45)])
    (src / "long_func.py").write_text(
        f"def long_computation():\n{long_body}\n    return x_44\n"
    )

    # 3. High complexity (> 10)
    complex_body = """def complex_decision(x):
    total = 0
    if x > 1: total += 1
    if x > 2: total += 2
    if x > 3: total += 3
    if x > 4: total += 4
    if x > 5: total += 5
    if x > 6: total += 6
    if x > 7: total += 7
    if x > 8: total += 8
    if x > 9: total += 9
    if x > 10: total += 10
    if x > 11: total += 11
    return total
"""
    (src / "high_cc.py").write_text(complex_body)

    # 4. Too many parameters (> 5)
    (src / "many_params.py").write_text(
        "def configure(a, b, c, d, e, f, g):\n    return a + b + c + d + e + f + g\n"
    )

    # 5. Deep nesting (> 3)
    nesting_body = """def deeply_nested(flag, items):
    if flag:
        for item in items:
            while item > 0:
                try:
                    with open('test.txt') as f:
                        return f.read()
                except Exception:
                    break
    return None
"""
    (src / "deep_nest.py").write_text(nesting_body)

    # 6. Duplicates
    dup1 = """def duplicate_task_one(data):
    \"\"\"Docstring one.\"\"\"
    result = []
    for item in data:
        if item % 2 == 0:
            result.append(item * 2)
    return result
"""
    dup2 = """def duplicate_task_two(values):
    \"\"\"Different docstring.\"\"\"
    out = []
    for val in values:
        if val % 2 == 0:
            out.append(val * 2)
    return out
"""
    (src / "dup1.py").write_text(dup1)
    (src / "dup2.py").write_text(dup2)

    # 7. Syntax error file
    (src / "broken.py").write_text("def broken_syntax(:\n   pass\n")

    return repo


def test_collect_python_files(sample_code_dir):
    files = collect_python_files(sample_code_dir)
    file_names = {f.name for f in files}

    # Should collect source files
    assert "normal.py" in file_names
    assert "long_func.py" in file_names
    assert "high_cc.py" in file_names
    assert "many_params.py" in file_names
    assert "deep_nest.py" in file_names
    assert "dup1.py" in file_names
    assert "dup2.py" in file_names
    assert "broken.py" in file_names

    # Should NOT collect ignored files
    assert "ignored.py" not in file_names
    assert "cached.py" not in file_names
    assert "test_app.py" not in file_names
    assert "test_dummy.py" not in file_names


def test_detect_long_function(sample_code_dir):
    code = (sample_code_dir / "src" / "long_func.py").read_text()
    smells, _ = analyze_file_ast(Path("long_func.py"), code)
    smell_types = [s["smell_type"] for s in smells]
    assert "long_function" in smell_types


def test_detect_high_complexity(sample_code_dir):
    code = (sample_code_dir / "src" / "high_cc.py").read_text()
    smells, _ = analyze_file_ast(Path("high_cc.py"), code)
    smell_types = [s["smell_type"] for s in smells]
    assert "high_complexity" in smell_types


def test_detect_too_many_parameters(sample_code_dir):
    code = (sample_code_dir / "src" / "many_params.py").read_text()
    smells, _ = analyze_file_ast(Path("many_params.py"), code)
    smell_types = [s["smell_type"] for s in smells]
    assert "too_many_parameters" in smell_types


def test_detect_deep_nesting(sample_code_dir):
    code = (sample_code_dir / "src" / "deep_nest.py").read_text()
    smells, _ = analyze_file_ast(Path("deep_nest.py"), code)
    smell_types = [s["smell_type"] for s in smells]
    assert "deep_nesting" in smell_types


def test_detect_syntax_error(sample_code_dir):
    code = (sample_code_dir / "src" / "broken.py").read_text()
    smells, _ = analyze_file_ast(Path("broken.py"), code)
    smell_types = [s["smell_type"] for s in smells]
    assert "syntax_error" in smell_types


def test_analyze_project_e2e(sample_code_dir, temp_db):
    proj = crud.create_project(temp_db, "Analyzer Test Project")
    summary = analyze_project(proj.project_id, sample_code_dir, db=temp_db)

    assert summary["project_id"] == proj.project_id
    assert summary["total_files"] == 8
    assert summary["total_smells"] >= 6

    # Verify duplicate code was found between dup1.py and dup2.py
    assert "duplicate_code" in summary["smells_by_type"]
    assert summary["smells_by_type"]["duplicate_code"] >= 2

    # Verify baseline metrics
    metrics = summary["baseline_metrics"]
    assert "average_complexity" in metrics
    assert "duplicate_line_count" in metrics
    assert metrics["duplicate_line_count"] > 0
    assert metrics["long_function_count"] >= 1

    # Verify project in DB was updated with status and metrics
    db_proj = crud.get_project_by_id(temp_db, proj.project_id)
    assert db_proj.status == "analysed"
    assert db_proj.baseline_metrics is not None
