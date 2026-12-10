"""
RepoRefine - Database Unit & Integration Tests
Tests all 5 tables, CRUD operations, foreign key constraints, cascade deletion,
and complete project history using an isolated temporary SQLite database.
"""

import os
import sqlite3
import pytest
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

# Safe imports for models, database Base, and CRUD operations
try:
    from backend.database import Base
    from backend.models import (
        Project,
        SourceFile,
        AnalysisResult,
        RefactoringResult,
        TestResult,
    )
    from backend import crud
except ImportError:
    from database import Base
    from models import (
        Project,
        SourceFile,
        AnalysisResult,
        RefactoringResult,
        TestResult,
    )
    import crud


# ---------------------------------------------------------------------------
# Test Fixtures: Isolated Temporary SQLite Database
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def test_engine(tmp_path_factory):
    """
    Creates an isolated temporary SQLite database engine.
    Ensures that real production database (reporefine.db) is untouched.
    """
    temp_dir = tmp_path_factory.mktemp("reporefine_test_data")
    test_db_path = temp_dir / "test_reporefine.db"
    test_db_url = f"sqlite:///{test_db_path.as_posix()}"

    engine = create_engine(
        test_db_url,
        connect_args={"check_same_thread": False},
        echo=False,
    )

    # Enforce foreign key constraints in SQLite
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        if isinstance(dbapi_connection, sqlite3.Connection):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    yield engine
    engine.dispose()


@pytest.fixture(scope="function")
def db_session(test_engine) -> Generator[Session, None, None]:
    """
    Provides a clean, transaction-safe database session for each test.
    Creates tables before the test and drops all tables after completion.
    """
    # Create all tables on the temporary database
    Base.metadata.create_all(bind=test_engine)

    TestingSessionLocal = sessionmaker(
        bind=test_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    session = TestingSessionLocal()

    try:
        yield session
    finally:
        session.close()
        # Drop all tables to guarantee complete isolation between test cases
        Base.metadata.drop_all(bind=test_engine)


# ---------------------------------------------------------------------------
# 1. Test Project Creation
# ---------------------------------------------------------------------------
def test_01_create_project(db_session: Session):
    """
    Test Step 1: Create a new project and verify fields and UTC timestamps.
    """
    project = crud.create_project(
        db=db_session,
        project_name="RepoRefine Core",
        description="Autonomous Code Refactoring Agent Backend",
    )

    assert project.project_id is not None
    assert project.project_id >= 1
    assert project.project_name == "RepoRefine Core"
    assert project.description == "Autonomous Code Refactoring Agent Backend"
    assert isinstance(project.created_at, datetime)
    assert isinstance(project.updated_at, datetime)

    # Verify retrieval
    retrieved = crud.get_project_by_id(db_session, project.project_id)
    assert retrieved is not None
    assert retrieved.project_name == "RepoRefine Core"


# ---------------------------------------------------------------------------
# 2. Test Inserting Two Source Files into Project
# ---------------------------------------------------------------------------
def test_02_insert_source_files(db_session: Session):
    """
    Test Step 2: Insert two source files into a project and verify foreign key linkage.
    """
    project = crud.create_project(
        db=db_session,
        project_name="File Link Project",
        description="Project to test file ingestion",
    )

    file_1 = crud.add_source_file(
        db=db_session,
        project_id=project.project_id,
        file_name="calculator.py",
        file_path="src/math/calculator.py",
        original_code="def add(a, b):\n    return a + b\n",
        language="python",
    )

    file_2 = crud.add_source_file(
        db=db_session,
        project_id=project.project_id,
        file_name="utils.py",
        file_path="src/utils.py",
        original_code="def format_str(s):\n    return s.strip()\n",
        language="python",
    )

    assert file_1.file_id is not None
    assert file_2.file_id is not None
    assert file_1.project_id == project.project_id
    assert file_2.project_id == project.project_id
    assert file_1.file_name == "calculator.py"
    assert file_2.file_name == "utils.py"

    # Retrieve all files for this project
    files = crud.get_files_by_project_id(db_session, project.project_id)
    assert len(files) == 2
    file_names = {f.file_name for f in files}
    assert "calculator.py" in file_names
    assert "utils.py" in file_names


# ---------------------------------------------------------------------------
# 3. Test Inserting Multiple Code Smell Analysis Results
# ---------------------------------------------------------------------------
def test_03_insert_analysis_results(db_session: Session):
    """
    Test Step 3: Insert multiple code smell findings for a source file.
    """
    project = crud.create_project(db_session, "Analysis Project")
    file = crud.add_source_file(
        db_session,
        project_id=project.project_id,
        file_name="complex.py",
        file_path="src/complex.py",
        original_code="def complex_calc():\n    pass\n",
        language="python",
    )

    # Single insertion
    smell_1 = crud.save_analysis_result(
        db=db_session,
        file_id=file.file_id,
        smell_type="Long Method",
        description="Function exceeds 80 lines of logic.",
        severity="high",
        line_number=10,
        function_name="complex_calc",
    )
    assert smell_1.analysis_id is not None
    assert smell_1.file_id == file.file_id
    assert smell_1.smell_type == "Long Method"
    assert smell_1.severity == "high"

    # Batch insertion
    findings = [
        {
            "smell_type": "Dead Code",
            "description": "Unreachable branch detected.",
            "severity": "medium",
            "line_number": 45,
            "function_name": "unused_helper",
        },
        {
            "smell_type": "Magic Numbers",
            "description": "Hardcoded literal 86400 used without constant name.",
            "severity": "low",
            "line_number": 62,
            "function_name": None,
        },
    ]
    batch_results = crud.save_analysis_results_batch(db_session, file.file_id, findings)
    assert len(batch_results) == 2

    # Query all results for file
    all_smells = crud.get_analysis_results_by_file_id(db_session, file.file_id)
    assert len(all_smells) == 3
    types = [s.smell_type for s in all_smells]
    assert "Long Method" in types
    assert "Dead Code" in types
    assert "Magic Numbers" in types


# ---------------------------------------------------------------------------
# 4. Test Inserting AI Refactoring Results
# ---------------------------------------------------------------------------
def test_04_insert_refactoring_result(db_session: Session):
    """
    Test Step 4: Insert AI refactoring attempts for an identified code smell.
    """
    project = crud.create_project(db_session, "Refactor Project")
    file = crud.add_source_file(
        db_session, project.project_id, "legacy.py", "legacy.py", "x = 1", "python"
    )
    analysis = crud.save_analysis_result(
        db_session, file.file_id, "Bad Naming", "Variable x lacks descriptive name.", "low", 1
    )

    refactor = crud.save_refactoring_result(
        db=db_session,
        analysis_id=analysis.analysis_id,
        original_code="x = 1",
        improved_code="max_retry_limit = 1",
        explanation="Renamed single letter variable x to self-descriptive constant.",
        ai_model="gemini-2.0-flash",
        status="completed",
        attempt_number=1,
    )

    assert refactor.refactor_id is not None
    assert refactor.analysis_id == analysis.analysis_id
    assert refactor.improved_code == "max_retry_limit = 1"
    assert refactor.ai_model == "gemini-2.0-flash"
    assert refactor.status == "completed"

    # Verify history query
    history = crud.get_refactoring_history(db_session, analysis.analysis_id)
    assert len(history) == 1
    assert history[0].refactor_id == refactor.refactor_id


# ---------------------------------------------------------------------------
# 5. Test Inserting Automated Testing Reports
# ---------------------------------------------------------------------------
def test_05_insert_testing_report(db_session: Session):
    """
    Test Step 5: Insert test execution reports validating the refactored code.
    """
    project = crud.create_project(db_session, "Testing Report Project")
    file = crud.add_source_file(
        db_session, project.project_id, "calc.py", "calc.py", "def f(): pass", "python"
    )
    analysis = crud.save_analysis_result(
        db_session, file.file_id, "Empty Function", "Function lacks body", "low"
    )
    refactor = crud.save_refactoring_result(
        db_session, analysis.analysis_id, "def f(): pass", "def f(): return True", "Added return", "gemini"
    )

    test_report = crud.save_test_result(
        db=db_session,
        refactor_id=refactor.refactor_id,
        total_tests=10,
        passed_tests=10,
        failed_tests=0,
        execution_time=0.452,
        status="passed",
        error_message=None,
    )

    assert test_report.test_id is not None
    assert test_report.refactor_id == refactor.refactor_id
    assert test_report.passed_tests == 10
    assert test_report.failed_tests == 0
    assert test_report.status == "passed"
    assert test_report.execution_time == 0.452

    # Verify retrieval
    reports = crud.get_testing_reports(db_session, refactor.refactor_id)
    assert len(reports) == 1
    assert reports[0].test_id == test_report.test_id


# ---------------------------------------------------------------------------
# 6. Test Retrieving Complete Project History (Recursive Eager Tree)
# ---------------------------------------------------------------------------
def test_06_retrieve_complete_project_history(db_session: Session):
    """
    Test Step 6: Retrieve full project hierarchy across all 5 tiers:
    Project -> SourceFiles -> AnalysisResults -> RefactoringResults -> TestResults.
    """
    # Build complete hierarchy
    project = crud.create_project(db_session, "Full Hierarchy Project", "Complete tree test")

    file_1 = crud.add_source_file(
        db_session, project.project_id, "module_a.py", "src/module_a.py", "code_a", "python"
    )
    file_2 = crud.add_source_file(
        db_session, project.project_id, "module_b.py", "src/module_b.py", "code_b", "python"
    )

    smell_a1 = crud.save_analysis_result(
        db_session, file_1.file_id, "Duplication", "Duplicate logic", "medium"
    )
    smell_a2 = crud.save_analysis_result(
        db_session, file_1.file_id, "Complexity", "Cyclomatic complexity > 15", "high"
    )

    refactor_a1 = crud.save_refactoring_result(
        db_session, smell_a1.analysis_id, "orig", "imp", "deduped", "gemini-2.0-flash"
    )

    test_run = crud.save_test_result(
        db_session, refactor_a1.refactor_id, 5, 5, 0, 0.12, "passed"
    )

    # Retrieve complete history
    full_project = crud.get_complete_project_history(db_session, project.project_id)
    assert full_project is not None
    assert full_project.project_name == "Full Hierarchy Project"

    # Verify nested collections
    assert len(full_project.source_files) == 2
    f1 = next(f for f in full_project.source_files if f.file_name == "module_a.py")
    assert len(f1.analysis_results) == 2

    smell = next(s for s in f1.analysis_results if s.smell_type == "Duplication")
    assert len(smell.refactoring_results) == 1

    rf = smell.refactoring_results[0]
    assert rf.ai_model == "gemini-2.0-flash"
    assert len(rf.test_results) == 1
    assert rf.test_results[0].passed_tests == 5


# ---------------------------------------------------------------------------
# 7. Test Updating Project Information
# ---------------------------------------------------------------------------
def test_07_update_project(db_session: Session):
    """
    Test Step 7: Update project name and description and verify changes.
    """
    project = crud.create_project(db_session, "Initial Name", "Initial Description")
    original_id = project.project_id

    updated = crud.update_project(
        db=db_session,
        project_id=original_id,
        project_name="Updated RepoRefine",
        description="Refined Description",
    )

    assert updated is not None
    assert updated.project_id == original_id
    assert updated.project_name == "Updated RepoRefine"
    assert updated.description == "Refined Description"

    # Verify update on non-existent project returns None
    missing_update = crud.update_project(db_session, 99999, "Ghost Project")
    assert missing_update is None


# ---------------------------------------------------------------------------
# 8. Test Invalid Foreign Key References
# ---------------------------------------------------------------------------
def test_08_invalid_foreign_key_references(db_session: Session):
    """
    Test Step 8: Validate that referencing non-existent parent records is rejected
    both at the application logic layer and at the database constraint layer.
    """
    # 1. Invalid project_id when adding SourceFile
    with pytest.raises(ValueError, match="Project with id 99999 does not exist"):
        crud.add_source_file(
            db=db_session,
            project_id=99999,
            file_name="ghost.py",
            file_path="ghost.py",
            original_code="pass",
            language="python",
        )

    # 2. Invalid file_id when adding AnalysisResult
    with pytest.raises(ValueError, match="SourceFile with id 99999 does not exist"):
        crud.save_analysis_result(
            db=db_session,
            file_id=99999,
            smell_type="Smell",
            description="Desc",
            severity="low",
        )

    # 3. Invalid analysis_id when adding RefactoringResult
    with pytest.raises(ValueError, match="AnalysisResult with id 99999 does not exist"):
        crud.save_refactoring_result(
            db=db_session,
            analysis_id=99999,
            original_code="orig",
            improved_code="imp",
            explanation="exp",
            ai_model="gemini",
        )

    # 4. Invalid refactor_id when adding TestResult
    with pytest.raises(ValueError, match="RefactoringResult with id 99999 does not exist"):
        crud.save_test_result(
            db=db_session,
            refactor_id=99999,
            total_tests=1,
            passed_tests=1,
            failed_tests=0,
            execution_time=0.1,
            status="passed",
        )

    # 5. Direct DB-level foreign key enforcement (bypassing crud layer)
    # Verifies PRAGMA foreign_keys = ON causes IntegrityError
    invalid_file = SourceFile(
        project_id=99999,  # Does not exist in projects
        file_name="direct_insert.py",
        file_path="direct_insert.py",
        original_code="x = 1",
        language="python",
    )
    db_session.add(invalid_file)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# ---------------------------------------------------------------------------
# 9. Test Cascade Deletion
# ---------------------------------------------------------------------------
def test_09_cascade_deletion(db_session: Session):
    """
    Test Step 9: Deleting a project must automatically delete all of its related records:
    SourceFiles -> AnalysisResults -> RefactoringResults -> TestResults.
    """
    # Create complete chain
    project = crud.create_project(db_session, "Project to Delete")
    file_1 = crud.add_source_file(
        db_session, project.project_id, "del1.py", "del1.py", "code", "python"
    )
    file_2 = crud.add_source_file(
        db_session, project.project_id, "del2.py", "del2.py", "code", "python"
    )

    analysis_1 = crud.save_analysis_result(
        db_session, file_1.file_id, "Smell 1", "Desc 1", "high"
    )
    analysis_2 = crud.save_analysis_result(
        db_session, file_2.file_id, "Smell 2", "Desc 2", "medium"
    )

    refactor_1 = crud.save_refactoring_result(
        db_session, analysis_1.analysis_id, "code", "better", "reason", "gemini"
    )

    test_1 = crud.save_test_result(
        db_session, refactor_1.refactor_id, 2, 2, 0, 0.05, "passed"
    )

    project_id = project.project_id
    file_ids = [file_1.file_id, file_2.file_id]
    analysis_ids = [analysis_1.analysis_id, analysis_2.analysis_id]
    refactor_id = refactor_1.refactor_id
    test_id = test_1.test_id

    # Execute deletion
    success = crud.delete_project(db_session, project_id)
    assert success is True

    # 1. Project must be gone
    assert crud.get_project_by_id(db_session, project_id) is None

    # 2. Source files must be cascade deleted
    remaining_files = db_session.execute(
        select(SourceFile).where(SourceFile.file_id.in_(file_ids))
    ).scalars().all()
    assert len(remaining_files) == 0

    # 3. Analysis results must be cascade deleted
    remaining_analyses = db_session.execute(
        select(AnalysisResult).where(AnalysisResult.analysis_id.in_(analysis_ids))
    ).scalars().all()
    assert len(remaining_analyses) == 0

    # 4. Refactoring results must be cascade deleted
    remaining_refactors = db_session.execute(
        select(RefactoringResult).where(RefactoringResult.refactor_id == refactor_id)
    ).scalars().all()
    assert len(remaining_refactors) == 0

    # 5. Test results must be cascade deleted
    remaining_tests = db_session.execute(
        select(TestResult).where(TestResult.test_id == test_id)
    ).scalars().all()
    assert len(remaining_tests) == 0


# ---------------------------------------------------------------------------
# 10. Complete Integrated Sequence Test
# ---------------------------------------------------------------------------
def test_10_complete_integrated_sequence(db_session: Session):
    """
    Executes the entire requested sequence (1-9) in a single linear journey.
    """
    # 1. Create project
    proj = crud.create_project(db_session, "Lifecycle Project", "Testing complete workflow")
    assert proj.project_id is not None

    # 2. Insert two source files
    f1 = crud.add_source_file(db_session, proj.project_id, "app.py", "app.py", "print(1)", "python")
    f2 = crud.add_source_file(db_session, proj.project_id, "test.py", "test.py", "assert 1", "python")
    assert len(crud.get_files_by_project_id(db_session, proj.project_id)) == 2

    # 3. Insert multiple code smell analyses
    ar1 = crud.save_analysis_result(db_session, f1.file_id, "Long Parameter List", "Too many args", "medium", 5)
    ar2 = crud.save_analysis_result(db_session, f1.file_id, "Duplicate Code", "Same block in 2 places", "high", 12)
    assert len(crud.get_analysis_results_by_file_id(db_session, f1.file_id)) == 2

    # 4. Insert refactoring result
    rf = crud.save_refactoring_result(
        db_session, ar1.analysis_id, "def f(a,b,c,d,e): pass", "def f(config): pass", "Config object pattern", "gemini-2.0-flash"
    )
    assert rf.refactor_id is not None

    # 5. Insert testing report
    tr = crud.save_test_result(db_session, rf.refactor_id, 8, 8, 0, 0.32, "passed")
    assert tr.test_id is not None

    # 6. Retrieve complete project history
    history = crud.get_complete_project_history(db_session, proj.project_id)
    assert history is not None
    assert len(history.source_files) == 2
    assert len(history.source_files[0].analysis_results) == 2
    assert len(history.source_files[0].analysis_results[0].refactoring_results) == 1
    assert len(history.source_files[0].analysis_results[0].refactoring_results[0].test_results) == 1

    # 7. Update project information
    updated_proj = crud.update_project(db_session, proj.project_id, project_name="Lifecycle Project v2")
    assert updated_proj.project_name == "Lifecycle Project v2"

    # 8. Check invalid foreign keys
    with pytest.raises(ValueError):
        crud.add_source_file(db_session, 999999, "bad.py", "bad.py", "", "python")

    # 9. Delete project and verify cascade
    deleted = crud.delete_project(db_session, proj.project_id)
    assert deleted is True
    assert crud.get_project_by_id(db_session, proj.project_id) is None
    assert len(crud.get_files_by_project_id(db_session, proj.project_id)) == 0
