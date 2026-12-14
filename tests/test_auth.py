"""Integration tests for local accounts, cookie sessions, and project ownership."""

from datetime import datetime, timedelta, timezone
import io
import uuid
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.pool import StaticPool

from backend.api import app
from backend.crud import create_run
from backend.database import create_db_engine, get_session, init_db
from backend.models import Base, PasswordReset, User
from backend.services.auth_service import (
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    create_signed_token,
    create_user_session_token,
    verify_signed_token,
)
from backend.services.password_auth import hash_reset_token, new_reset_token


@pytest.fixture
def client():
    return TestClient(app)


def account_payload(**overrides):
    unique = uuid.uuid4().hex[:12]
    return {
        "full_name": "RepoRefine User",
        "email": f"{unique}@example.com",
        "username": f"user_{unique}",
        "password": "A-strong-password-123",
        "confirm_password": "A-strong-password-123",
        **overrides,
    }


def register(client: TestClient, **overrides):
    payload = account_payload(**overrides)
    response = client.post("/auth/register", json=payload)
    assert response.status_code == 201, response.text
    return payload, response.json()["user"]


def csrf_headers(client: TestClient):
    csrf = client.cookies.get(CSRF_COOKIE_NAME)
    return {"X-CSRF-Token": csrf} if csrf else None


def login(client: TestClient, payload: dict, identifier: str = "email"):
    value = payload["email"] if identifier == "email" else payload["username"]
    response = client.post(
        "/auth/login",
        json={"username_or_email": value, "password": payload["password"]},
        headers=csrf_headers(client),
    )
    return response


def test_register_hashes_password_and_rejects_duplicate_email_or_username(client):
    payload, profile = register(client)
    assert profile["username"] == payload["username"]
    assert "password_hash" not in profile
    with get_session() as session:
        user = session.query(User).filter_by(username=payload["username"]).one()
        assert user.password_hash != payload["password"]
        assert user.password_hash.startswith("$argon2id$")

    duplicate_email = account_payload(username=f"other_{uuid.uuid4().hex[:10]}", email=payload["email"])
    assert client.post("/auth/register", json=duplicate_email).status_code == 409
    duplicate_username = account_payload(username=payload["username"])
    assert client.post("/auth/register", json=duplicate_username).status_code == 409


def test_registration_validation_requires_matching_passwords_and_valid_email(client):
    mismatch = account_payload(confirm_password="A-different-password-123")
    assert client.post("/auth/register", json=mismatch).status_code == 422
    invalid_email = account_payload(email="not-an-email")
    assert client.post("/auth/register", json=invalid_email).status_code == 422


def test_login_accepts_email_or_username_and_rejects_invalid_credentials(client):
    payload, _ = register(client)
    email_response = login(client, payload, "email")
    assert email_response.status_code == 200
    assert email_response.json()["user"]["email"] == payload["email"]
    assert email_response.json()["token_type"] == "bearer"
    assert email_response.cookies.get(SESSION_COOKIE_NAME)
    assert email_response.cookies.get(CSRF_COOKIE_NAME)

    username_response = login(client, payload, "username")
    assert username_response.status_code == 200

    wrong_password = client.post(
        "/auth/login",
        json={"username_or_email": payload["email"], "password": "not-the-password"},
        headers=csrf_headers(client),
    )
    assert wrong_password.status_code == 401
    unknown_user = client.post(
        "/auth/login",
        json={"username_or_email": "unknown@example.com", "password": "not-the-password"},
        headers=csrf_headers(client),
    )
    assert unknown_user.status_code == 401


def test_login_is_rate_limited(client):
    identifier = f"throttle_{uuid.uuid4().hex}@example.com"
    for _ in range(10):
        response = client.post(
            "/auth/login",
            json={"username_or_email": identifier, "password": "not-the-password"},
        )
        assert response.status_code == 401
    limited = client.post(
        "/auth/login",
        json={"username_or_email": identifier, "password": "not-the-password"},
    )
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "900"


def test_jwt_expiration_me_and_logout_invalidation(client):
    payload, _ = register(client)
    response = login(client, payload)
    token = response.json()["access_token"]

    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["username"] == payload["username"]

    expired = create_signed_token({"sub": "1", "purpose": "session"}, ttl_seconds=0)
    assert verify_signed_token(expired) is None
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    csrf = client.cookies.get(CSRF_COOKIE_NAME)
    logged_out = client.post("/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logged_out.status_code == 200
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_protected_dashboard_and_project_history_are_owner_scoped(client):
    payload_a, _ = register(client)
    payload_b, _ = register(client)
    token_a = login(client, payload_a).json()["access_token"]
    token_b = login(client, payload_b).json()["access_token"]
    sample_repo = "backend/sample_repo"

    with get_session() as session:
        owner = session.query(User).filter_by(username=payload_a["username"]).one()
        run = create_run(session, sample_repo, user_id=owner.id)
        project_id = run.id

    own_runs = client.get("/api/projects", headers={"Authorization": f"Bearer {token_a}"})
    other_runs = client.get("/api/projects", headers={"Authorization": f"Bearer {token_b}"})
    assert project_id in [run["id"] for run in own_runs.json()]
    assert project_id not in [run["id"] for run in other_runs.json()]
    assert client.get(
        f"/api/projects/{project_id}", headers={"Authorization": f"Bearer {token_b}"}
    ).status_code == 403
    assert TestClient(app).get("/auth/me").status_code == 401
    assert client.get("/api/projects").status_code == 200


def test_uploaded_projects_are_owned_and_zip_paths_are_validated(client):
    payload_a, _ = register(client)
    payload_b, _ = register(client)
    token_a = login(client, payload_a).json()["access_token"]
    token_b = login(client, payload_b).json()["access_token"]
    uploaded = client.post(
        "/api/projects/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files=[("files", ("sample.py", "def example():\n    return 1\n", "text/x-python"))],
    )
    assert uploaded.status_code == 201, uploaded.text
    project_id = uploaded.json()["id"]
    assert uploaded.json()["user_id"] is not None
    assert client.get(
        f"/api/projects/{project_id}", headers={"Authorization": f"Bearer {token_a}"}
    ).status_code == 200
    assert client.get(
        f"/api/projects/{project_id}", headers={"Authorization": f"Bearer {token_b}"}
    ).status_code == 403

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../outside.py", "print('not extracted')")
    rejected = client.post(
        "/api/projects/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files=[("files", ("unsafe.zip", archive.getvalue(), "application/zip"))],
    )
    assert rejected.status_code == 400


def test_public_repository_import_creates_an_owner_scoped_run(client):
    payload, _ = register(client)
    token = login(client, payload).json()["access_token"]
    from backend.schemas.requests import RepositoryFileInput

    fetched = {
        "full_name": "sample/public-repo",
        "branch": "main",
        "total_python_files_found": 1,
        "files": [RepositoryFileInput(path="main.py", content="def answer():\n    return 42\n", language="python")],
    }
    from unittest.mock import patch

    with patch("backend.routes.github.fetch_repository_source_files", return_value=fetched):
        response = client.post(
            "/api/github/public-repos/sample/public-repo/scan",
            headers={"Authorization": f"Bearer {token}"},
            json={"save_run": True},
        )
    assert response.status_code == 200, response.text
    project_id = response.json()["project_id"]
    projects = client.get("/api/projects", headers={"Authorization": f"Bearer {token}"}).json()
    assert project_id in [project["id"] for project in projects]


def test_projects_require_auth_when_enabled(client, monkeypatch):
    monkeypatch.setenv("REQUIRE_AUTH", "true")
    assert client.get("/api/projects").status_code == 401
    assert client.post("/api/projects", json={"repo_path": "backend/sample_repo"}).status_code == 401


def test_reset_password_requires_valid_single_use_token_and_revokes_sessions(client):
    payload, _ = register(client)
    access_token = login(client, payload).json()["access_token"]
    reset_token = new_reset_token()
    with get_session() as session:
        user = session.query(User).filter_by(username=payload["username"]).one()
        session.add(
            PasswordReset(
                user_id=user.id,
                token_hash=hash_reset_token(reset_token),
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
        )
        expired_token = new_reset_token()
        session.add(
            PasswordReset(
                user_id=user.id,
                token_hash=hash_reset_token(expired_token),
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            )
        )

    invalid = client.post(
        "/auth/reset-password",
        json={
            "token": "x" * 48,
            "password": "New-strong-password-456",
            "confirm_password": "New-strong-password-456",
        },
        headers={"X-CSRF-Token": client.cookies.get(CSRF_COOKIE_NAME)},
    )
    assert invalid.status_code == 400
    expired = client.post(
        "/auth/reset-password",
        json={
            "token": expired_token,
            "password": "New-strong-password-456",
            "confirm_password": "New-strong-password-456",
        },
        headers=csrf_headers(client),
    )
    assert expired.status_code == 400
    mismatch = client.post(
        "/auth/reset-password",
        json={"token": reset_token, "password": "New-strong-password-456", "confirm_password": "mismatch"},
        headers={"X-CSRF-Token": client.cookies.get(CSRF_COOKIE_NAME)},
    )
    assert mismatch.status_code == 422
    changed = client.post(
        "/auth/reset-password",
        json={
            "token": reset_token,
            "password": "New-strong-password-456",
            "confirm_password": "New-strong-password-456",
        },
        headers={"X-CSRF-Token": client.cookies.get(CSRF_COOKIE_NAME)},
    )
    assert changed.status_code == 200
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {access_token}"}).status_code == 401
    assert client.post(
        "/auth/reset-password",
        json={
            "token": reset_token,
            "password": "New-strong-password-456",
            "confirm_password": "New-strong-password-456",
        },
        headers={"X-CSRF-Token": client.cookies.get(CSRF_COOKIE_NAME)},
    ).status_code == 400
    assert login(client, {**payload, "password": "New-strong-password-456"}).status_code == 200


def test_forgot_password_sends_reset_link_without_returning_the_token(client, monkeypatch):
    payload, _ = register(client)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM", "RepoRefine <noreply@example.test>")
    monkeypatch.setenv("FRONTEND_URL", "https://app.example.test")
    delivered = []
    from unittest.mock import patch

    with patch(
        "backend.routes.password_auth.send_password_reset_email",
        side_effect=lambda email, token: delivered.append((email, token)),
    ):
        response = client.post("/auth/forgot-password", json={"email": payload["email"]})
        unknown = client.post("/auth/forgot-password", json={"email": "nobody@example.com"})

    assert response.status_code == 200
    assert response.json() == unknown.json()
    assert "token" not in response.json()
    assert delivered[0][0] == payload["email"]
    assert len(delivered[0][1]) >= 32


def test_legacy_projects_migration_preserves_rows_and_adds_nullable_owner_column():
    engine = create_db_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE projects (project_id INTEGER PRIMARY KEY, "
                    "project_name VARCHAR(255) NOT NULL)"
                )
            )
            conn.execute(text("INSERT INTO projects (project_id, project_name) VALUES (7, 'legacy')"))
        init_db(engine)
        with engine.connect() as conn:
            schema = conn.execute(text("PRAGMA table_info(projects)")).fetchall()
            row = conn.execute(
                text("SELECT project_id, project_name, user_id FROM projects WHERE project_id=7")
            ).one()
        assert "user_id" in [column[1] for column in schema]
        assert row == (7, "legacy", None)
    finally:
        engine.dispose()


def test_legacy_source_file_relations_survive_schema_collision_migration():
    engine = create_db_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE projects (project_id INTEGER PRIMARY KEY, "
                    "project_name VARCHAR(255) NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE source_files (file_id INTEGER PRIMARY KEY, "
                    "project_id INTEGER NOT NULL REFERENCES projects(project_id), "
                    "file_name VARCHAR(255) NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE analysis_results (analysis_id INTEGER PRIMARY KEY, "
                    "file_id INTEGER NOT NULL REFERENCES source_files(file_id))"
                )
            )
            conn.execute(text("INSERT INTO projects VALUES (3, 'old project')"))
            conn.execute(text("INSERT INTO source_files VALUES (8, 3, 'main.py')"))
            conn.execute(text("INSERT INTO analysis_results VALUES (11, 8)"))
        init_db(engine)
        with engine.connect() as conn:
            legacy_file = conn.execute(
                text("SELECT file_id, project_id, file_name FROM legacy_source_files")
            ).one()
            legacy_analysis = conn.execute(
                text("SELECT analysis_id, file_id FROM analysis_results")
            ).one()
            fk_targets = {
                row[2]
                for row in conn.execute(
                    text("PRAGMA foreign_key_list(analysis_results)")
                ).fetchall()
            }
            current_columns = {
                row[1] for row in conn.execute(text("PRAGMA table_info(source_files)")).fetchall()
            }
        assert legacy_file == (8, 3, "main.py")
        assert legacy_analysis == (11, 8)
        assert "legacy_source_files" in fk_targets
        assert {"id", "run_id", "file_path"} <= current_columns
    finally:
        engine.dispose()


def test_legacy_github_tokens_move_out_of_users_table():
    engine = create_db_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    try:
        Base.metadata.create_all(bind=engine)
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE users ADD COLUMN access_token TEXT"))
            conn.execute(
                text(
                    "INSERT INTO users (github_id, username, access_token) "
                    "VALUES (987654, 'legacy-oauth-user', 'old-github-token')"
                )
            )
        init_db(engine)
        with engine.connect() as conn:
            user_columns = {
                row[1] for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()
            }
            credential = conn.execute(
                text(
                    "SELECT access_token FROM github_credentials "
                    "WHERE user_id = (SELECT id FROM users WHERE github_id = 987654)"
                )
            ).scalar_one()
        assert "access_token" not in user_columns
        assert credential == "old-github-token"
    finally:
        engine.dispose()
