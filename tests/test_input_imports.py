"""Coverage for GitHub, ZIP, and individual-source import preparation."""

import io
import uuid
import zipfile
from unittest.mock import patch

import pytest
import requests
from fastapi.testclient import TestClient

from backend.api import app
from backend.core.exceptions import RepoRefineError
from backend.schemas.requests import RepositoryFileInput
from backend.services.github_service import (
    fetch_repository_source_files,
    normalize_github_repository_url,
)


@pytest.fixture
def client():
    return TestClient(app)


def authenticated_headers(client: TestClient):
    unique = uuid.uuid4().hex[:12]
    account = {
        "full_name": "Input Test",
        "email": f"{unique}@example.com",
        "username": f"input_{unique}",
        "password": "Strong-password-1234",
        "confirm_password": "Strong-password-1234",
    }
    assert client.post("/auth/register", json=account).status_code == 201
    login = client.post(
        "/auth/login",
        json={"username_or_email": account["email"], "password": account["password"]},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def make_zip(entries):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path, content in entries:
            bundle.writestr(path, content)
    return archive.getvalue()


class FakeResponse:
    def __init__(self, status_code=200, data=None, content=b"", headers=None):
        self.status_code = status_code
        self._data = data or {}
        self.content = content
        self.headers = headers or {}

    def json(self):
        return self._data

    def iter_content(self, chunk_size):
        for offset in range(0, len(self.content), chunk_size):
            yield self.content[offset:offset + chunk_size]

    def close(self):
        pass


def github_tree_get(url, headers, timeout, params=None, stream=False):
    if url.endswith("/repos/psf/requests"):
        return FakeResponse(data={"full_name": "psf/requests", "default_branch": "main"})
    if url.endswith("/branches/main"):
        return FakeResponse(data={
            "commit": {
                "sha": "commit-sha",
                "commit": {"tree": {"sha": "tree-sha"}},
            }
        })
    if url.endswith("/git/trees/tree-sha"):
        assert params == {"recursive": "1"}
        return FakeResponse(data={"tree": [
            {"path": "src/nested/client.py", "type": "blob", "size": 20},
            {"path": "tests/test_client.py", "type": "blob", "size": 15},
            {"path": ".git/hooks/example.py", "type": "blob", "size": 5},
            {"path": "node_modules/package/index.py", "type": "blob", "size": 5},
            {"path": "README.md", "type": "blob", "size": 10},
        ]})
    if url.endswith("/zipball/commit-sha"):
        return FakeResponse(content=make_zip([
            ("psf-requests-commit/src/nested/client.py", "def client():\n    return True\n"),
            ("psf-requests-commit/tests/test_client.py", "def test_client():\n    pass\n"),
            ("psf-requests-commit/.git/hooks/example.py", "ignored"),
        ]))
    raise AssertionError(f"Unexpected GitHub request URL: {url}")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/owner/repository", ("owner", "repository")),
        ("https://github.com/owner/repository.git", ("owner", "repository")),
        ("https://github.com/owner/repository.git/", ("owner", "repository")),
        ("https://www.github.com/owner/repository/", ("owner", "repository")),
    ],
)
def test_github_url_normalization_accepts_supported_forms(url, expected):
    normalized = normalize_github_repository_url(url)
    assert (normalized["owner"], normalized["repo"]) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/owner/repo",
        "https://github.com/owner/repo/tree/main",
        "https://evil.example/owner/repo",
        "https://github.com/owner/repo?tab=readme",
        "https://github.com/../repo",
    ],
)
def test_github_url_normalization_rejects_non_repository_urls(url):
    with pytest.raises(RepoRefineError) as error:
        normalize_github_repository_url(url)
    assert error.value.error_code == "invalid_github_url"


def test_github_tree_import_uses_default_branch_and_nested_supported_files(monkeypatch):
    requested = []

    def fake_get(url, headers, timeout, params=None, stream=False):
        requested.append(url)
        return github_tree_get(url, headers, timeout, params, stream)

    monkeypatch.setattr("backend.services.github_service.requests.get", fake_get)
    result = fetch_repository_source_files(None, "psf", "requests")

    assert result["branch"] == "main"
    assert result["total_python_files_found"] == 2
    assert [item.path for item in result["files"]] == ["src/nested/client.py", "tests/test_client.py"]
    assert result["files"][0].content == "def client():\n    return True\n"
    assert not any(".git/hooks" in url or "node_modules" in url for url in requested)


def test_github_network_and_rate_limit_errors_are_actionable(monkeypatch):
    def timeout(*_args, **_kwargs):
        raise requests.Timeout()

    monkeypatch.setattr(
        "backend.services.github_service.requests.get",
        timeout,
    )
    with pytest.raises(RepoRefineError, match="Network error") as network_error:
        fetch_repository_source_files(None, "psf", "requests")
    assert network_error.value.error_code == "github_network_error"

    monkeypatch.setattr(
        "backend.services.github_service.requests.get",
        lambda *args, **kwargs: FakeResponse(
            status_code=403,
            headers={"X-RateLimit-Remaining": "0", "Retry-After": "30"},
        ),
    )
    with pytest.raises(RepoRefineError, match="rate limit") as rate_error:
        fetch_repository_source_files(None, "psf", "requests")
    assert rate_error.value.status_code == 429


def test_github_private_and_no_source_repositories_have_clear_errors(monkeypatch):
    monkeypatch.setattr(
        "backend.services.github_service.requests.get",
        lambda *args, **kwargs: FakeResponse(status_code=404),
    )
    with pytest.raises(RepoRefineError, match="private") as private_error:
        fetch_repository_source_files(None, "owner", "private-repo")
    assert private_error.value.status_code == 404

    def no_source_get(url, headers, timeout, params=None, stream=False):
        if url.endswith("/repos/owner/empty"):
            return FakeResponse(data={"full_name": "owner/empty", "default_branch": "trunk"})
        if url.endswith("/branches/trunk"):
            return FakeResponse(data={
                "commit": {
                    "sha": "commit-sha",
                    "commit": {"tree": {"sha": "tree-sha"}},
                }
            })
        return FakeResponse(data={"tree": [{"path": "README.md", "type": "blob", "size": 20}]})

    monkeypatch.setattr("backend.services.github_service.requests.get", no_source_get)
    with pytest.raises(RepoRefineError, match="no supported Python") as no_source_error:
        fetch_repository_source_files(None, "owner", "empty")
    assert no_source_error.value.error_code == "no_supported_files"


def test_github_inspection_and_import_route_are_owner_scoped(client, monkeypatch):
    headers = authenticated_headers(client)

    with patch(
        "backend.routes.github.inspect_github_repository_url",
        return_value={
            "repository": "psf/requests",
            "repository_url": "https://github.com/psf/requests",
            "branch": "main",
            "files_detected": 1,
            "total_supported_files": 1,
            "files_truncated": False,
            "languages_detected": {"python": 1},
            "files": [{"path": "src/client.py", "language": "python"}],
        },
    ):
        inspected = client.post(
            "/api/github/public-repos/inspect",
            headers=headers,
            json={"repository_url": "https://github.com/psf/requests.git/"},
        )
    assert inspected.status_code == 200
    assert inspected.json()["branch"] == "main"
    assert inspected.json()["files_detected"] == 1

    fetched = {
        "full_name": "psf/requests",
        "branch": "main",
        "total_python_files_found": 1,
        "files": [
            RepositoryFileInput(
                path="src/client.py",
                content="def answer():\n    return True if True else False\n",
                language="python",
            )
        ],
    }
    with patch("backend.routes.github.fetch_repository_source_files", return_value=fetched):
        imported = client.post(
            "/api/github/public-repos/psf/requests/scan",
            headers=headers,
            json={"save_run": True},
        )
    assert imported.status_code == 200, imported.text
    body = imported.json()
    assert body["id"] == body["project_id"]
    assert body["refactoring"]["validation_mode"] == "static_ast"
    assert body["refactoring"]["source_executed"] is False
    details = client.get(f"/api/projects/{body['id']}", headers=headers)
    assert details.status_code == 200
    assert "source_code" not in details.json()["source_files"][0]
    source_files = client.get(
        f"/api/projects/{body['id']}/source-files",
        headers=headers,
    )
    assert source_files.status_code == 200
    assert source_files.json()["source_files"][0]["source_code"] == fetched["files"][0].content


def test_zip_inspection_ignores_noise_and_preserves_nested_paths(client):
    headers = authenticated_headers(client)
    archive = make_zip([
        ("src/pkg/main.py", "def main():\n    return 1\n"),
        ("tests/test_main.py", "def test_main():\n    assert True\n"),
        (".git/hooks/ignored.py", "raise RuntimeError('ignored')"),
        ("node_modules/vendor/ignored.py", "raise RuntimeError('ignored')"),
        ("pkg/__pycache__/cached.py", "raise RuntimeError('ignored')"),
        ("README.md", "# ignored"),
    ])
    inspected = client.post(
        "/api/projects/inspect-upload",
        headers=headers,
        files=[("files", ("nested.zip", archive, "application/zip"))],
    )
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["files_detected"] == 2
    assert {item["path"] for item in inspected.json()["files"]} == {
        "src/pkg/main.py",
        "tests/test_main.py",
    }

    imported = client.post(
        "/api/projects/upload",
        headers=headers,
        files=[("files", ("nested.zip", archive, "application/zip"))],
    )
    assert imported.status_code == 201, imported.text
    details = client.get(f"/api/projects/{imported.json()['id']}", headers=headers)
    assert details.status_code == 200
    source_response = client.get(
        f"/api/projects/{imported.json()['id']}/source-files",
        headers=headers,
    )
    source_files = source_response.json()["source_files"]
    assert {item["file_path"] for item in source_files} == {"src/pkg/main.py", "tests/test_main.py"}
    assert all(item["source_code"] and item["refactored_code"] is not None for item in source_files)
    assert "not executed" in details.json()["project"]["notes"]


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("broken.zip", b"not a zip file", "ZIP archive is invalid"),
        ("empty.zip", make_zip([]), "No Python source files"),
        ("unsupported.zip", make_zip([("readme.md", "# no source")]), "No Python source files"),
        ("traversal.zip", make_zip([("../outside.py", "print('no')")]), "unsafe path"),
        ("empty.py", b"", "is empty"),
        ("unsupported.js", b"const x = 1", "Only Python source files"),
    ],
)
def test_invalid_zip_and_source_uploads_return_clear_errors(client, name, content, message):
    headers = authenticated_headers(client)
    response = client.post(
        "/api/projects/inspect-upload",
        headers=headers,
        files=[("files", (name, content, "application/octet-stream"))],
    )
    assert response.status_code == 400
    assert message.lower() in response.json()["detail"].lower()


def test_zip_uncompressed_size_limit_is_enforced(client):
    headers = authenticated_headers(client)
    archive = make_zip([("large.py", "x" * 5_000_001)])
    response = client.post(
        "/api/projects/inspect-upload",
        headers=headers,
        files=[("files", ("large.zip", archive, "application/zip"))],
    )
    assert response.status_code == 413
    assert "uncompressed" in response.json()["detail"].lower()


def test_multiple_source_files_are_persisted_and_downloadable(client):
    headers = authenticated_headers(client)
    contents = {
        "first.py": "def first():\n    return True if True else False\n",
        "second.py": "VALUE = 42\n",
    }
    inspected = client.post(
        "/api/projects/inspect-upload",
        headers=headers,
        files=[("files", (name, code.encode(), "text/x-python")) for name, code in contents.items()],
    )
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["files_detected"] == 2
    assert inspected.json()["languages_detected"] == {"python": 2}

    imported = client.post(
        "/api/projects/upload",
        headers=headers,
        files=[("files", (name, code.encode(), "text/x-python")) for name, code in contents.items()],
    )
    assert imported.status_code == 201, imported.text
    details = client.get(f"/api/projects/{imported.json()['id']}", headers=headers)
    source_response = client.get(
        f"/api/projects/{imported.json()['id']}/source-files",
        headers=headers,
    )
    persisted_files = source_response.json()["source_files"]
    assert {item["file_path"] for item in persisted_files} == set(contents)
    assert TestClient(app).get(
        f"/api/projects/{imported.json()['id']}/source-files"
    ).status_code == 401

    download = client.get(f"/api/projects/{imported.json()['id']}/download", headers=headers)
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as bundle:
        assert set(bundle.namelist()) == set(contents)
        assert all(bundle.read(path).decode("utf-8") for path in contents)

    other_headers = authenticated_headers(TestClient(app))
    forbidden = client.get(f"/api/projects/{imported.json()['id']}", headers=other_headers)
    assert forbidden.status_code == 403
    assert client.get(
        f"/api/projects/{imported.json()['id']}/source-files",
        headers=other_headers,
    ).status_code == 403
