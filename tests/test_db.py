"""Unit and integration tests for RepoRefine database layer using in-memory SQLite."""

import os
import sys
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

# Ensure parent directory is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    from db.database import create_db_engine, drop_db, init_db
    from db.models import (
        Attempt,
        Base,
        Metrics,
        Run,
        RunStatus,
        Severity,
        Smell,
        SmellStatus,
        SmellType,
    )
    from db.crud import (
        add_attempt,
        add_smell,
        create_run,
        finish_run,
        get_run_summary,
        list_runs,
        save_metrics,
        update_smell_status,
    )
except ImportError:
    from reporefine.db.database import create_db_engine, drop_db, init_db
    from reporefine.db.models import (
        Attempt,
        Base,
        Metrics,
        Run,
        RunStatus,
        Severity,
        Smell,
        SmellStatus,
        SmellType,
    )
    from reporefine.db.crud import (
        add_attempt,
        add_smell,
        create_run,
        finish_run,
        get_run_summary,
        list_runs,
        save_metrics,
        update_smell_status,
    )


@pytest.fixture(scope="function")
def in_memory_engine():
    """Create a fresh in-memory SQLite database engine with foreign keys enabled."""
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
    """Provide a database session connected to the in-memory database."""
    session_factory = sessionmaker(bind=in_memory_engine, autocommit=False, autoflush=False)
    sess: Session = session_factory()
    try:
        yield sess
    finally:
        sess.close()


# -------------------------------------------------------------------------
# Test Cases
# -------------------------------------------------------------------------

def test_create_run(session: Session):
    """Test creating a run with initial running status and timestamps."""
    run = create_run(
        session=session,
        repo_path="/projects/my-python-app",
        branch_name="feature/cleanup",
        notes="First AST refactoring pass",
        baseline_tests_passed=True,
    )

    assert run.id is not None
    assert run.repo_path == "/projects/my-python-app"
    assert run.branch_name == "feature/cleanup"
    assert run.status == RunStatus.RUNNING
    assert run.started_at is not None
    assert run.finished_at is None
    assert run.baseline_tests_passed is True
    assert run.notes == "First AST refactoring pass"


def test_finish_run(session: Session):
    """Test finishing a run with completed status and timestamp."""
    run = create_run(session=session, repo_path="/repo", branch_name="main")
    assert run.finished_at is None

    # Finish run using enum
    updated_run = finish_run(session=session, run_id=run.id, status=RunStatus.COMPLETED)
    assert updated_run.status == RunStatus.COMPLETED
    assert updated_run.finished_at is not None

    # Finish run with string value and notes update
    updated_again = finish_run(
        session=session,
        run_id=run.id,
        status="failed",
        notes="Tests failed on master branch",
    )
    assert updated_again.status == RunStatus.FAILED
    assert updated_again.notes == "Tests failed on master branch"

    # Finish non-existent run raises ValueError
    with pytest.raises(ValueError, match="Run with id 9999 not found"):
        finish_run(session=session, run_id=9999, status=RunStatus.COMPLETED)


def test_add_smell_and_attempts(session: Session):
    """Test adding smells and multiple refactoring attempts to a run."""
    run = create_run(session=session, repo_path="/repo", branch_name="main")

    smell = add_smell(
        session=session,
        run_id=run.id,
        file_path="src/parser.py",
        line_start=10,
        line_end=45,
        smell_type=SmellType.DUPLICATE_CODE,
        severity=Severity.HIGH,
        description="Duplicate tokenizer logic found.",
    )
    assert smell.id is not None
    assert smell.status == SmellStatus.DETECTED
    assert smell.run_id == run.id

    # Attempt 1: Failed
    attempt1 = add_attempt(
        session=session,
        smell_id=smell.id,
        attempt_number=1,
        original_code="def tokenize(): pass",
        new_code="def tokenize(): return []",
        tests_passed=False,
        test_output="AssertionError: Tokens empty",
        accepted=False,
    )
    assert attempt1.id is not None
    assert attempt1.accepted is False

    # Attempt 2: Passed & Accepted
    attempt2 = add_attempt(
        session=session,
        smell_id=smell.id,
        attempt_number=2,
        original_code="def tokenize(): pass",
        new_code="def tokenize(): return [Token()]",
        tests_passed=True,
        test_output="All 10 tests passed",
        accepted=True,
    )
    assert attempt2.id is not None
    assert attempt2.accepted is True

    # Check relationships
    assert len(run.smells) == 1
    assert run.smells[0].id == smell.id
    assert len(smell.attempts) == 2
    assert smell.attempts[0].id == attempt1.id
    assert smell.attempts[1].id == attempt2.id
    assert attempt1.smell.id == smell.id


def test_update_smell_status(session: Session):
    """Test updating the status of a detected smell."""
    run = create_run(session=session, repo_path="/repo", branch_name="main")
    smell = add_smell(
        session=session,
        run_id=run.id,
        file_path="src/core.py",
        line_start=1,
        line_end=50,
        smell_type=SmellType.LONG_FUNCTION,
        severity=Severity.MEDIUM,
        description="Core function too long",
    )
    assert smell.status == SmellStatus.DETECTED

    updated = update_smell_status(session=session, smell_id=smell.id, status=SmellStatus.REFACTORED)
    assert updated.status == SmellStatus.REFACTORED

    # Updating with string also works
    updated2 = update_smell_status(session=session, smell_id=smell.id, status="rejected")
    assert updated2.status == SmellStatus.REJECTED

    # Non-existent smell raises ValueError
    with pytest.raises(ValueError, match="Smell with id 9999 not found"):
        update_smell_status(session=session, smell_id=9999, status=SmellStatus.SKIPPED)


def test_save_metrics(session: Session):
    """Test creating and subsequently updating metrics for a run."""
    run = create_run(session=session, repo_path="/repo", branch_name="main")

    metrics = save_metrics(
        session=session,
        run_id=run.id,
        avg_complexity_before=12.5,
        avg_complexity_after=6.0,
        duplicate_lines_before=50,
        duplicate_lines_after=5,
        long_functions_before=4,
        long_functions_after=1,
        tests_total=30,
        tests_passing=30,
    )
    assert metrics.id is not None
    assert metrics.run_id == run.id
    assert metrics.avg_complexity_before == 12.5
    assert metrics.tests_passing == 30

    # Ensure 1-to-1 relationship from run
    assert run.metrics is not None
    assert run.metrics.id == metrics.id

    # Update existing metrics (should update in-place without duplicate row error)
    updated_metrics = save_metrics(
        session=session,
        run_id=run.id,
        avg_complexity_before=12.5,
        avg_complexity_after=4.5,
        duplicate_lines_before=50,
        duplicate_lines_after=0,
        long_functions_before=4,
        long_functions_after=0,
        tests_total=30,
        tests_passing=30,
    )
    assert updated_metrics.id == metrics.id
    assert updated_metrics.avg_complexity_after == 4.5
    assert updated_metrics.duplicate_lines_after == 0


def test_cascade_delete_run(session: Session):
    """Test that deleting a run cascades and removes its smells, attempts, and metrics."""
    run = create_run(session=session, repo_path="/repo", branch_name="main")

    # Add smell 1 with 2 attempts
    smell1 = add_smell(
        session=session,
        run_id=run.id,
        file_path="mod1.py",
        line_start=10,
        line_end=20,
        smell_type=SmellType.DUPLICATE_CODE,
        severity=Severity.LOW,
        description="Duplicate lines in mod1",
    )
    add_attempt(session, smell1.id, 1, "code", "new_code", False, "fail", False)
    add_attempt(session, smell1.id, 2, "code", "new_code2", True, "pass", True)

    # Add smell 2 with 1 attempt
    smell2 = add_smell(
        session=session,
        run_id=run.id,
        file_path="mod2.py",
        line_start=5,
        line_end=100,
        smell_type=SmellType.LONG_FUNCTION,
        severity=Severity.HIGH,
        description="Long function in mod2",
    )
    add_attempt(session, smell2.id, 1, "code", "new_code", True, "pass", True)

    # Add metrics
    save_metrics(
        session=session,
        run_id=run.id,
        avg_complexity_before=8.0,
        avg_complexity_after=4.0,
        duplicate_lines_before=20,
        duplicate_lines_after=0,
        long_functions_before=1,
        long_functions_after=0,
        tests_total=10,
        tests_passing=10,
    )

    # Verify everything exists before deletion
    assert session.query(Run).count() == 1
    assert session.query(Smell).count() == 2
    assert session.query(Attempt).count() == 3
    assert session.query(Metrics).count() == 1

    # Delete the run
    session.delete(run)
    session.commit()

    # Cascade delete should have cleaned up everything
    assert session.query(Run).count() == 0
    assert session.query(Smell).count() == 0
    assert session.query(Attempt).count() == 0
    assert session.query(Metrics).count() == 0


def test_cascade_delete_smell(session: Session):
    """Test that deleting a single smell deletes its attempts while preserving the run."""
    run = create_run(session=session, repo_path="/repo", branch_name="main")
    smell = add_smell(
        session=session,
        run_id=run.id,
        file_path="test.py",
        line_start=1,
        line_end=20,
        smell_type=SmellType.CONFUSING_STRUCTURE,
        severity=Severity.MEDIUM,
        description="Deep nesting",
    )
    add_attempt(session, smell.id, 1, "orig", "new", True, "ok", True)
    assert session.query(Attempt).count() == 1

    # Delete smell
    session.delete(smell)
    session.commit()

    # Attempts deleted, run still exists
    assert session.query(Smell).count() == 0
    assert session.query(Attempt).count() == 0
    assert session.query(Run).count() == 1


def test_get_run_summary(session: Session):
    """Test get_run_summary returns correct counts for smells, attempts, and metrics."""
    run = create_run(session=session, repo_path="/repo", branch_name="main")

    # Add 2 duplicate_code (1 refactored, 1 detected)
    s1 = add_smell(session, run.id, "a.py", 1, 10, SmellType.DUPLICATE_CODE, Severity.HIGH, "dup 1")
    update_smell_status(session, s1.id, SmellStatus.REFACTORED)

    s2 = add_smell(session, run.id, "b.py", 5, 15, SmellType.DUPLICATE_CODE, Severity.LOW, "dup 2")
    # s2 status stays detected

    # Add 1 long_function (refactored)
    s3 = add_smell(session, run.id, "c.py", 1, 100, SmellType.LONG_FUNCTION, Severity.MEDIUM, "long 1")
    update_smell_status(session, s3.id, SmellStatus.REFACTORED)

    # Add 1 confusing_structure (rejected)
    s4 = add_smell(session, run.id, "d.py", 10, 50, SmellType.CONFUSING_STRUCTURE, Severity.LOW, "confuse 1")
    update_smell_status(session, s4.id, SmellStatus.REJECTED)

    # Add attempts: 2 accepted, 2 rejected (total 4)
    add_attempt(session, s1.id, 1, "old", "new", False, "fail", accepted=False)
    add_attempt(session, s1.id, 2, "old", "new", True, "pass", accepted=True)
    add_attempt(session, s3.id, 1, "old", "new", True, "pass", accepted=True)
    add_attempt(session, s4.id, 1, "old", "new", False, "fail", accepted=False)

    # Add metrics
    save_metrics(
        session=session,
        run_id=run.id,
        avg_complexity_before=10.0,
        avg_complexity_after=5.0,
        duplicate_lines_before=40,
        duplicate_lines_after=10,
        long_functions_before=3,
        long_functions_after=1,
        tests_total=25,
        tests_passing=25,
    )

    summary = get_run_summary(session=session, run_id=run.id)

    # Validate Run
    assert summary["run"].id == run.id

    # Validate Smells by Type
    assert summary["smells_by_type"]["duplicate_code"] == 2
    assert summary["smells_by_type"]["long_function"] == 1
    assert summary["smells_by_type"]["confusing_structure"] == 1

    # Validate Smells by Status
    assert summary["smells_by_status"]["refactored"] == 2
    assert summary["smells_by_status"]["detected"] == 1
    assert summary["smells_by_status"]["rejected"] == 1
    assert summary["smells_by_status"]["skipped"] == 0

    # Validate Attempts
    assert summary["accepted_attempts"] == 2
    assert summary["rejected_attempts"] == 2
    assert summary["attempts"]["accepted"] == 2
    assert summary["attempts"]["rejected"] == 2
    assert summary["attempts"]["total"] == 4

    # Validate Metrics
    assert summary["metrics"] is not None
    assert summary["metrics"].avg_complexity_before == 10.0
    assert summary["metrics"].avg_complexity_after == 5.0
    assert summary["metrics"].tests_passing == 25

    # Non-existent run raises ValueError
    with pytest.raises(ValueError, match="Run with id 9999 not found"):
        get_run_summary(session=session, run_id=9999)


def test_list_runs_order(session: Session):
    """Test list_runs returns runs newest first."""
    run1 = create_run(session, "/repo1", "main")
    run2 = create_run(session, "/repo2", "dev")
    run3 = create_run(session, "/repo3", "staging")

    runs = list_runs(session)
    assert len(runs) == 3
    # Check descending order by id/started_at
    assert runs[0].id == run3.id
    assert runs[1].id == run2.id
    assert runs[2].id == run1.id


def test_enum_validation(session: Session):
    """Test that invalid enum values raise ValueError."""
    run = create_run(session, "/repo", "main")

    # Invalid RunStatus
    with pytest.raises(ValueError, match="Invalid value 'non_existent_status' for RunStatus"):
        finish_run(session, run.id, "non_existent_status")

    # Invalid SmellType
    with pytest.raises(ValueError, match="Invalid value 'spaghetti_code' for SmellType"):
        add_smell(
            session=session,
            run_id=run.id,
            file_path="main.py",
            line_start=1,
            line_end=10,
            smell_type="spaghetti_code",
            severity=Severity.LOW,
            description="desc",
        )

    # Invalid Severity
    with pytest.raises(ValueError, match="Invalid value 'critical' for Severity"):
        add_smell(
            session=session,
            run_id=run.id,
            file_path="main.py",
            line_start=1,
            line_end=10,
            smell_type=SmellType.DUPLICATE_CODE,
            severity="critical",
            description="desc",
        )

    # Invalid SmellStatus in add_smell
    with pytest.raises(ValueError, match="Invalid value 'archived' for SmellStatus"):
        add_smell(
            session=session,
            run_id=run.id,
            file_path="main.py",
            line_start=1,
            line_end=10,
            smell_type=SmellType.DUPLICATE_CODE,
            severity=Severity.LOW,
            description="desc",
            status="archived",
        )

    # Invalid SmellStatus in update_smell_status
    smell = add_smell(
        session=session,
        run_id=run.id,
        file_path="main.py",
        line_start=1,
        line_end=10,
        smell_type=SmellType.DUPLICATE_CODE,
        severity=Severity.LOW,
        description="desc",
    )
    with pytest.raises(ValueError, match="Invalid value 'deleted' for SmellStatus"):
        update_smell_status(session, smell.id, "deleted")


def test_sqlite_foreign_key_enforcement(session: Session):
    """Test SQLite foreign key constraints reject orphan inserts."""
    # Attempting to add a Smell directly with non-existent run_id
    orphan_smell = Smell(
        run_id=88888,
        file_path="orphan.py",
        line_start=1,
        line_end=10,
        smell_type=SmellType.LONG_FUNCTION,
        severity=Severity.LOW,
        description="Orphan smell",
    )
    session.add(orphan_smell)
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    # Attempting to add an Attempt directly with non-existent smell_id
    orphan_attempt = Attempt(
        smell_id=99999,
        attempt_number=1,
        original_code="code",
        new_code="new",
        tests_passed=True,
        accepted=True,
    )
    session.add(orphan_attempt)
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
