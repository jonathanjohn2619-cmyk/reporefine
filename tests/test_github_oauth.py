"""Automated tests for GitHub OAuth authentication, repo listing/scanning, and per-user data isolation."""

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend.crud import upsert_github_user
from backend.database import get_session
from backend.services.auth_service import create_oauth_state, create_user_session_token


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_github_login_generates_state_and_url(client: TestClient, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "test-client-id")
    resp = client.get("/api/auth/github/login")
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "github"
    assert "client_id=test-client-id" in data["auth_url"]
    assert "state=" in data["auth_url"]


def test_github_callback_rejects_invalid_state(client: TestClient):
    resp = client.get("/api/auth/github/callback", params={"code": "abc", "state": "tampered.state.token"})
    assert resp.status_code == 400
    assert "Invalid or expired OAuth state" in resp.json()["detail"]


def test_github_oauth_callback_and_me_endpoint(client: TestClient, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")
    state = create_oauth_state()

    with (
        patch("backend.routes.auth.exchange_code_for_token", return_value="gho_mock_token_123"),
        patch(
            "backend.routes.auth.fetch_github_user_profile",
            return_value={
                "github_id": 900001,
                "username": "octocat-dev",
                "name": "Octo Dev",
                "email": "octo@example.com",
                "avatar_url": "https://avatars.githubusercontent.com/u/900001",
            },
        ),
    ):
        cb = client.get("/api/auth/github/callback", params={"code": "valid_code", "state": state, "mode": "json"})

    assert cb.status_code == 200
    body = cb.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["username"] == "octocat-dev"
    assert "access_token" not in body["user"]  # Never leak GitHub OAuth token in user payload

    token = body["access_token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["username"] == "octocat-dev"

    # Logout clears session cookie; unauthenticated client receives 401
    logout_resp = client.post("/api/auth/logout")
    assert logout_resp.status_code == 200
    unauth_me = TestClient(app).get("/api/auth/me")
    assert unauth_me.status_code == 401


def test_github_repos_and_scan_require_auth_and_work_for_user(client: TestClient):
    # Unauthenticated calls must be rejected
    assert client.get("/api/github/repos").status_code == 401
    assert client.post("/api/github/repos/alice/demo/scan").status_code == 401

    with get_session() as session:
        user = upsert_github_user(
            session=session,
            github_id=900002,
            username="alice-gh",
            access_token="gho_alice_secret",
            name="Alice",
        )
        token = create_user_session_token(user)

    mock_repos = [
        {
            "id": 101,
            "name": "alice-repo",
            "full_name": "alice-gh/alice-repo",
            "owner": "alice-gh",
            "private": True,
            "description": "Alice private repo",
            "language": "Python",
            "default_branch": "main",
            "html_url": "https://github.com/alice-gh/alice-repo",
            "stargazers_count": 5,
            "updated_at": "2026-12-01T00:00:00Z",
        }
    ]

    with patch("backend.routes.github.list_user_repositories", return_value=mock_repos):
        repos_resp = client.get("/api/github/repos", headers={"Authorization": f"Bearer {token}"})
    assert repos_resp.status_code == 200
    rdata = repos_resp.json()
    assert rdata["username"] == "alice-gh"
    assert rdata["count"] == 1
    assert rdata["repositories"][0]["full_name"] == "alice-gh/alice-repo"

    from backend.schemas.requests import RepositoryFileInput

    fetched_payload = {
        "full_name": "alice-gh/alice-repo",
        "branch": "main",
        "total_python_files_found": 1,
        "files": [
            RepositoryFileInput(
                path="app.py",
                content="import os\n\ndef greet(items=[]):\n    return 'hi'\n",
                language="python",
            )
        ],
    }

    with patch("backend.routes.github.fetch_repository_source_files", return_value=fetched_payload):
        scan_resp = client.post(
            "/api/github/repos/alice-gh/alice-repo/scan",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert scan_resp.status_code == 200
    sdata = scan_resp.json()
    assert sdata["repository"] == "alice-gh/alice-repo"
    assert sdata["project_id"] is not None
    assert sdata["analysis"]["repository_metrics"]["total_issues"] >= 2


def test_user_specific_project_isolation(client: TestClient):
    sample_repo = Path(__file__).resolve().parent.parent / "backend" / "sample_repo"

    with get_session() as session:
        user_a = upsert_github_user(
            session=session,
            github_id=900003,
            username="user-a",
            access_token="gho_a",
        )
        user_b = upsert_github_user(
            session=session,
            github_id=900004,
            username="user-b",
            access_token="gho_b",
        )
        token_a = create_user_session_token(user_a)
        token_b = create_user_session_token(user_b)

    # User A creates a project
    create_a = client.post(
        "/api/projects",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"repo_path": str(sample_repo), "branch_name": "main", "notes": "User A private run"},
    )
    assert create_a.status_code == 201
    proj_a_id = create_a.json()["id"]
    assert create_a.json()["user_id"] is not None

    # User A sees their project
    list_a = client.get("/api/projects", headers={"Authorization": f"Bearer {token_a}"})
    assert list_a.status_code == 200
    ids_a = [p["id"] for p in list_a.json()]
    assert proj_a_id in ids_a

    # User B does NOT see User A's project in list
    list_b = client.get("/api/projects", headers={"Authorization": f"Bearer {token_b}"})
    assert list_b.status_code == 200
    ids_b = [p["id"] for p in list_b.json()]
    assert proj_a_id not in ids_b

    # User B cannot access User A's project details (403)
    detail_b = client.get(f"/api/projects/{proj_a_id}", headers={"Authorization": f"Bearer {token_b}"})
    assert detail_b.status_code == 403

    # Unauthenticated caller cannot access User A's project (401) or see it in /api/projects
    unauth_list = client.get("/api/projects")
    assert proj_a_id not in [p["id"] for p in unauth_list.json()]
    unauth_detail = client.get(f"/api/projects/{proj_a_id}")
    assert unauth_detail.status_code == 401
