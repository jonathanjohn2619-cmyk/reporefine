"""Tests for Module 5: Refactoring Pipeline Orchestration."""

from pathlib import Path
import pytest
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import create_db_engine, drop_db, init_db
from backend.models import RunStatus, SmellStatus
from backend.crud import create_run
from backend.llm_client import MockClient
from backend.pipeline import run_pipeline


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
def session_factory(in_memory_engine):
    return sessionmaker(bind=in_memory_engine, autocommit=False, autoflush=False, expire_on_commit=False)


@pytest.fixture(scope="function")
def session(session_factory):
    sess: Session = session_factory()
    try:
        yield sess
    finally:
        sess.close()


@pytest.fixture
def sample_repo_path() -> Path:
    return Path(__file__).resolve().parent.parent / "backend" / "sample_repo"


def test_full_pipeline_with_mock_client(session: Session, session_factory, sample_repo_path: Path):
    """Test full pipeline end-to-end execution on sample repo using MockClient."""
    run = create_run(
        session=session,
        repo_path=str(sample_repo_path),
        branch_name="main",
        notes="End-to-end pipeline test",
    )
    project_id = run.id

    client = MockClient(comment="# Autonomous Refactoring Complete")
    summary = run_pipeline(
        project_id=project_id,
        repo_path=sample_repo_path,
        llm_client=client,
        session_factory=session_factory,
    )

    # Check status
    assert summary["run"].status == RunStatus.COMPLETED
    assert summary["run"].baseline_tests_passed is True

    # Check smells were refactored
    assert summary["accepted_attempts"] > 0
    assert summary["smells_by_status"]["refactored"] > 0

    # Check metrics
    m = summary["metrics"]
    assert m is not None
    assert m.avg_complexity_before > 0
    assert m.tests_passing > 0

    # Check output directory
    output_dir = Path("data/outputs") / str(project_id)
    assert output_dir.exists()
    assert (output_dir / "math_utils.py").exists()


def test_pipeline_broken_code_revert_and_retry(session: Session, session_factory, tmp_path: Path):
    """Test that broken code from LLM is reverted and retried."""
    # Create small repo with 1 function and 1 test
    repo_dir = tmp_path / "retry_repo"
    repo_dir.mkdir()
    (repo_dir / "calc.py").write_text(
        "def compute_total(a, b):\n"
        "    v1 = 1\n"
        "    v2 = 2\n"
        "    v3 = 3\n"
        "    v4 = 4\n"
        "    v5 = 5\n"
        "    v6 = 6\n"
        "    v7 = 7\n"
        "    v8 = 8\n"
        "    v9 = 9\n"
        "    v10 = 10\n"
        "    v11 = 11\n"
        "    v12 = 12\n"
        "    v13 = 13\n"
        "    v14 = 14\n"
        "    v15 = 15\n"
        "    v16 = 16\n"
        "    v17 = 17\n"
        "    v18 = 18\n"
        "    v19 = 19\n"
        "    v20 = 20\n"
        "    v21 = 21\n"
        "    v22 = 22\n"
        "    v23 = 23\n"
        "    v24 = 24\n"
        "    v25 = 25\n"
        "    v26 = 26\n"
        "    v27 = 27\n"
        "    v28 = 28\n"
        "    v29 = 29\n"
        "    v30 = 30\n"
        "    v31 = 31\n"
        "    v32 = 32\n"
        "    v33 = 33\n"
        "    v34 = 34\n"
        "    v35 = 35\n"
        "    v36 = 36\n"
        "    v37 = 37\n"
        "    v38 = 38\n"
        "    v39 = 39\n"
        "    v40 = 40\n"
        "    return a + b\n"
    )
    (repo_dir / "test_calc.py").write_text(
        "from calc import compute_total\n"
        "def test_compute(): assert compute_total(2, 3) == 5\n"
    )

    run = create_run(session=session, repo_path=str(repo_dir), branch_name="retry-test")

    # Flaky LLM Client: returns broken code on attempt 1, valid on attempt 2
    class FlakyClient(MockClient):
        def __init__(self):
            super().__init__()
            self.call_count = 0

        def generate(self, system_prompt, user_prompt):
            self.call_count += 1
            if self.call_count == 1:
                # Attempt 1: return code that fails the test
                return "```python\ndef compute_total(a, b):\n    return a + b + 9999\n```"
            # Attempt 2: return code that passes
            return "```python\ndef compute_total(a, b):\n    # fixed on retry\n    return a + b\n```"

    client = FlakyClient()
    summary = run_pipeline(
        project_id=run.id,
        repo_path=repo_dir,
        llm_client=client,
        session_factory=session_factory,
    )

    # Pipeline completed and smell was eventually refactored
    assert summary["run"].status == RunStatus.COMPLETED
    assert summary["attempts"]["total"] == 2
    assert summary["accepted_attempts"] == 1
    assert summary["rejected_attempts"] == 1


def test_pipeline_aborts_on_failing_baseline(session: Session, session_factory, tmp_path: Path):
    """Test pipeline stops immediately if baseline tests fail."""
    repo_dir = tmp_path / "broken_baseline"
    repo_dir.mkdir()
    (repo_dir / "app.py").write_text("def run(): pass\n")
    (repo_dir / "test_app.py").write_text("def test_broken(): assert False, 'Pre-existing bug'\n")

    run = create_run(session=session, repo_path=str(repo_dir), branch_name="broken")
    summary = run_pipeline(
        project_id=run.id,
        repo_path=repo_dir,
        llm_client=MockClient(),
        session_factory=session_factory,
    )

    assert summary["run"].status == RunStatus.FAILED
    assert summary["run"].baseline_tests_passed is False
    assert "Baseline tests failed" in summary["run"].notes
