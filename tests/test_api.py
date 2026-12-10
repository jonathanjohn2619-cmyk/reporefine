"""Tests for Module 6: FastAPI REST API Endpoints."""

import io
from pathlib import Path
import zipfile
import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend.database import get_session
from backend.models import RunStatus, SmellStatus, SmellType, Severity
from backend.crud import add_smell, create_run, update_run_status


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def sample_repo_path() -> Path:
    return Path(__file__).resolve().parent.parent / "backend" / "sample_repo"


def test_root_endpoint(client: TestClient):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "RepoRefine" in resp.json()["service"]


def test_create_project_endpoint(client: TestClient, sample_repo_path: Path):
    payload = {
        "repo_path": str(sample_repo_path),
        "branch_name": "feature/api-test",
        "notes": "Testing API project creation",
    }
    resp = client.post("/api/projects", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert "id" in data
    assert data["branch_name"] == "feature/api-test"
    assert data["status"] in ("running", "analysing", "completed")


def test_create_project_invalid_path(client: TestClient):
    payload = {
        "repo_path": "/non/existent/path/xyz123",
        "branch_name": "main",
    }
    resp = client.post("/api/projects", json=payload)
    assert resp.status_code == 400
    assert "does not exist" in resp.json()["detail"]


def test_get_projects_list(client: TestClient, sample_repo_path: Path):
    resp = client.get("/api/projects")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


def test_get_project_details_and_status(client: TestClient, sample_repo_path: Path):
    # Create a project directly in DB
    with get_session() as session:
        run = create_run(session, str(sample_repo_path), "main", "Direct test")
        add_smell(
            session=session,
            run_id=run.id,
            file_path="math_utils.py",
            line_start=1,
            line_end=50,
            smell_type=SmellType.LONG_FUNCTION,
            severity=Severity.HIGH,
            description="Long function",
            status=SmellStatus.DETECTED,
        )
        project_id = run.id

    # Test GET details
    resp = client.get(f"/api/projects/{project_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["project"]["id"] == project_id
    assert "smells" in data
    assert len(data["smells"]) >= 1

    # Test GET status polling
    status_resp = client.get(f"/api/projects/{project_id}/status")
    assert status_resp.status_code == 200
    sdata = status_resp.json()
    assert sdata["id"] == project_id
    assert sdata["smells_total"] >= 1
    assert "progress_percent" in sdata


def test_get_non_existent_project(client: TestClient):
    resp = client.get("/api/projects/999999")
    assert resp.status_code == 404


def test_download_project_zip(client: TestClient, tmp_path: Path):
    # Setup dummy output folder
    project_id = 999
    out_dir = Path("data/outputs") / str(project_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "sample.py").write_text("print('test')\n")

    try:
        resp = client.get(f"/api/projects/{project_id}/download")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/zip"

        # Verify zip content
        zip_buf = io.BytesIO(resp.content)
        with zipfile.ZipFile(zip_buf, "r") as zf:
            assert "sample.py" in zf.namelist()
    finally:
        import shutil
        shutil.rmtree(out_dir, ignore_errors=True)
