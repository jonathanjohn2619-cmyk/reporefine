"""
Unit and integration tests for Module 5 & 6: Pipeline and API (backend/pipeline.py, backend/api.py)
Includes full pipeline lifecycle with MockClient and broken code retry/revert verification.
"""

import os
import shutil
import sqlite3
import pytest
from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

from backend.database import Base, get_db, init_db
from backend.models import Project
from backend import crud
from backend.llm_client import MockClient, LLMClient
from backend.pipeline import run_pipeline
from backend.main import app


@pytest.fixture
def temp_db_session(tmp_path):
    db_file = tmp_path / "pipeline_test.db"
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
def sample_repo_path():
    path = Path(__file__).resolve().parent / "sample_repo"
    assert path.exists()
    return path


def test_full_pipeline_with_mock_client(temp_db_session, sample_repo_path):
    project = crud.create_project(
        db=temp_db_session,
        project_name="SampleRepo_Pipeline_Test",
        repo_path=str(sample_repo_path),
    )

    mock_client = MockClient()
    result = run_pipeline(
        project_id=project.project_id,
        folder_path=sample_repo_path,
        db=temp_db_session,
        llm_client=mock_client,
    )

    assert result["success"] is True
    assert result["status"] == "completed"
    assert result["smells_total"] >= 4
    assert result["smells_refactored"] >= 4

    # Verify project in DB is marked completed
    updated_proj = crud.get_project_by_id(temp_db_session, project.project_id)
    assert updated_proj.status == "completed"
    assert updated_proj.baseline_metrics is not None
    assert updated_proj.after_metrics is not None

    # Verify output directory contains refactored files
    out_dir = Path(result["output_dir"])
    assert out_dir.exists()
    assert (out_dir / "calculator.py").exists()
    assert (out_dir / "processor.py").exists()


def test_pipeline_reverts_and_retries_on_broken_code(tmp_path, temp_db_session):
    """
    Verifies that when the LLM returns code that fails tests or syntax,
    the pipeline reverts the change and retries up to MAX_RETRIES.
    """
    repo = tmp_path / "broken_test_repo"
    repo.mkdir()
    # Has too_many_parameters (> 5 parameters) so it is detected as a code smell
    (repo / "calc.py").write_text(
        "def compute_score(a, b, c, d, e, f, g):\n    return a + b + c + d + e + f + g\n"
    )

    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_calc.py").write_text(
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).parent.parent))\nfrom calc import compute_score\ndef test_score():\n    assert compute_score(1, 2, 3, 4, 5, 6, 7) == 28\n"
    )

    project = crud.create_project(
        db=temp_db_session,
        project_name="Broken_Code_Test",
        repo_path=str(repo),
    )

    # Custom LLM that returns failing code on attempt 1, and working code on attempt 2
    class FlakyClient(LLMClient):
        def __init__(self):
            self.call_count = 0

        def generate(self, system_prompt: str, user_prompt: str) -> str:
            self.call_count += 1
            if self.call_count == 1:
                # Fails tests: returns wrong calculation
                return "```python\ndef compute_score(a, b, c, d, e, f, g):\n    return 0\n```"
            # Working refactored code on attempt 2
            return "```python\ndef compute_score(a, b, c, d, e, f, g):\n    # refactored\n    return sum([a, b, c, d, e, f, g])\n```"

    client = FlakyClient()
    result = run_pipeline(
        project_id=project.project_id,
        folder_path=repo,
        db=temp_db_session,
        llm_client=client,
    )

    assert result["success"] is True
    assert client.call_count == 2  # Proves retry occurred!
    assert result["smells_refactored"] == 1


def test_pipeline_failing_baseline_stops_early(tmp_path, temp_db_session):
    """
    Verifies that if baseline tests fail before any refactoring,
    the pipeline aborts immediately without touching files.
    """
    repo = tmp_path / "failing_baseline_repo"
    repo.mkdir()
    (repo / "app.py").write_text("def broken(): return False\n")

    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_app.py").write_text(
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).parent.parent))\nfrom app import broken\ndef test_should_pass():\n    assert broken() is True\n"
    )

    project = crud.create_project(
        db=temp_db_session,
        project_name="Failing_Baseline_Test",
        repo_path=str(repo),
    )

    result = run_pipeline(
        project_id=project.project_id,
        folder_path=repo,
        db=temp_db_session,
        llm_client=MockClient(),
    )

    assert result["success"] is False
    assert result["status"] == "failed"
    assert "Baseline tests failed" in result["error"]

    db_proj = crud.get_project_by_id(temp_db_session, project.project_id)
    assert db_proj.status == "failed"
    assert db_proj.description is None
    assert "Baseline tests failed" in db_proj.error_message


def test_project_status_returns_pipeline_error(temp_db_session):
    project = crud.create_project(
        db=temp_db_session,
        project_name="Failed_Project",
        description="Keep the user description",
        status="failed",
    )
    crud.update_project(
        db=temp_db_session,
        project_id=project.project_id,
        error_message="Baseline tests failed.",
    )

    def override_get_db():
        yield temp_db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        response = TestClient(app).get(
            f"/api/projects/{project.project_id}/status"
        )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    assert response.json()["error_message"] == "Baseline tests failed."


def test_create_project_rejects_file_path(tmp_path):
    file_path = tmp_path / "not_a_repository"
    file_path.write_text("not a directory")

    response = TestClient(app).post(
        "/api/projects",
        json={"project_name": "Invalid_Path", "folder_path": str(file_path)},
    )

    assert response.status_code == 400


def test_api_endpoints(sample_repo_path):
    """
    Tests FastAPI endpoints:
    POST /api/projects
    GET /api/projects
    GET /api/projects/{id}/status
    GET /api/projects/{id}
    GET /api/projects/{id}/download
    """
    init_db()
    client = TestClient(app)

    # 1. Trigger POST /api/projects
    post_resp = client.post(
        "/api/projects",
        json={
            "project_name": "API_Integration_Test",
            "folder_path": str(sample_repo_path),
            "description": "FastAPI pipeline integration",
        },
    )
    assert post_resp.status_code == 202
    data = post_resp.json()
    proj_id = data["project_id"]
    assert proj_id >= 1

    # 2. GET /api/projects
    list_resp = client.get("/api/projects")
    assert list_resp.status_code == 200
    projects = list_resp.json()
    assert any(p["project_id"] == proj_id for p in projects)

    # 3. GET /api/projects/{id}/status
    status_resp = client.get(f"/api/projects/{proj_id}/status")
    assert status_resp.status_code == 200
    st_data = status_resp.json()
    assert "status" in st_data
    assert "progress_percentage" in st_data

    # 4. GET /api/projects/{id}
    details_resp = client.get(f"/api/projects/{proj_id}")
    assert details_resp.status_code == 200
    det_data = details_resp.json()
    assert det_data["project_name"] == "API_Integration_Test"
