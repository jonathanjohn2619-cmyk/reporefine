from fastapi.testclient import TestClient

from backend.main import app


client = TestClient(app)


def test_existing_system_endpoints():
    assert client.get("/").status_code == 200
    assert client.get("/health").json()["status"] == "healthy"
    assert client.get("/api").status_code == 200


def test_demo_mode_blocks_repository_pipeline_endpoints(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")

    assert client.post("/api/projects", json={"repo_path": "unused"}).status_code == 403
    assert client.post(
        "/api/repositories/import",
        json={"url": "https://github.com/example/repo"},
    ).status_code == 403
    assert client.post("/api/analysis", json={"files": []}).status_code == 403
    assert client.post(
        "/api/uploads",
        files={"files": ("sample.py", "print('not executed')", "text/x-python")},
    ).status_code == 403


def test_vercel_origin_is_allowed_by_default():
    response = client.options(
        "/api/languages",
        headers={
            "Origin": "https://reporefine.vercel.app",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://reporefine.vercel.app"


def test_analyze_valid_and_unused_import():
    response = client.post("/api/analyze", json={
        "source_code": "import os\n\ndef add(a, b):\n    return a + b\n",
        "file_name": "math_ops.py",
        "language": "python",
    })
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "issues_found"
    assert any(issue["type"] == "unused_import" for issue in body["issues"])
    assert body["metrics"]["function_count"] == 1


def test_analyze_invalid_and_empty():
    invalid = client.post("/api/analyze", json={
        "source_code": "def broken(:\n    pass\n",
        "file_name": "broken.py",
        "language": "python",
    })
    assert invalid.status_code == 200
    assert invalid.json()["status"] == "invalid"
    assert invalid.json()["syntax"]["valid"] is False

    empty = client.post("/api/analyze", json={
        "source_code": "",
        "file_name": "empty.py",
        "language": "python",
    })
    assert empty.status_code == 422


def test_analyze_unsupported_and_invalid_payload():
    unsupported = client.post("/api/analyze", json={
        "source_code": "const x = 1;",
        "file_name": "main.js",
        "language": "javascript",
    })
    assert unsupported.status_code == 400

    missing = client.post("/api/analyze", json={"file_name": "main.py"})
    assert missing.status_code == 422


def test_refactor_removes_unused_import():
    original = "import os\n\nvalue = 1\n\ndef add(a, b):\n    return a + b\n"
    response = client.post("/api/refactor", json={
        "source_code": original,
        "file_name": "main.py",
        "language": "python",
        "operations": ["remove_unused_imports", "remove_unused_variables"],
    })
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "refactored"
    assert body["refactored_source"] != original
    assert "import os" not in body["refactored_source"]
    assert body["modifications"]
    validation = client.post("/api/validate", json={
        "original_code": original,
        "refactored_code": body["refactored_source"],
        "language": "python",
    })
    assert validation.status_code == 200
    assert validation.json()["status"] == "valid"


def test_refactor_invalid_and_constant_condition():
    invalid = client.post("/api/refactor", json={
        "source_code": "def broken(: pass",
        "language": "python",
    })
    assert invalid.json()["status"] == "invalid"
    assert invalid.json()["refactored_source"] != ""

    response = client.post("/api/refactor", json={
        "source_code": "def choose():\n    if True:\n        return 42\n    return 0\n",
        "language": "python",
        "operations": ["simplify_constant_conditions"],
    })
    assert response.status_code == 200
    assert "if True" not in response.json()["refactored_source"]


def test_validate_reports_syntax_error_and_signature_loss():
    response = client.post("/api/validate", json={
        "original_code": "def add(a, b):\n    return a + b\n",
        "refactored_code": "def broken(:\n    pass\n",
        "language": "python",
    })
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "invalid"
    assert body["syntax"]["valid"] is False
    assert body["errors"]


def test_languages_endpoint():
    response = client.get("/api/languages")
    assert response.status_code == 200
    assert response.json()["languages"][0]["id"] == "python"


def test_repository_analyze_and_refactor():
    payload = {
        "files": [
            {"path": "src/main.py", "content": "import os\n\ndef greet():\n    return 'hello'\n"},
            {"path": "README.md", "content": "# Documentation"},
        ],
    }
    analysis = client.post("/api/repository/analyze", json=payload)
    assert analysis.status_code == 200
    body = analysis.json()
    assert body["repository"]["supported_files"] == 1
    assert body["repository"]["unsupported_files"] == 1

    refactor = client.post("/api/repository/refactor", json={
        "files": payload["files"],
        "operations": ["remove_unused_imports"],
    })
    assert refactor.status_code == 200
    assert refactor.json()["repository"]["modified_files"] == 1
    assert "import os" not in refactor.json()["files"][0]["refactored_source"]


def test_repository_empty_and_large_request():
    empty = client.post("/api/repository/analyze", json={"files": []})
    assert empty.status_code == 422

    large = client.post("/api/refactor", json={
        "source_code": "x = 1\n" * 100000,
        "language": "python",
    })
    assert large.status_code in (413, 422)
