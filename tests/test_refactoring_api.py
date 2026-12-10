"""Comprehensive automated tests for RepoRefine analysis, refactoring, validation, and repository APIs."""

import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend.core.config import MAX_CODE_LENGTH_CHARS


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_health_and_api_info_endpoints(client: TestClient):
    health = client.get("/health")
    assert health.status_code == 200
    hdata = health.json()
    assert hdata["status"] == "healthy"
    assert hdata["database"] == "connected"
    assert "python" in hdata["supported_languages"]

    info = client.get("/api")
    assert info.status_code == 200
    idata = info.json()
    assert "endpoints" in idata
    assert idata["endpoints"]["analyze"] == "POST /api/analyze"


def test_languages_endpoint(client: TestClient):
    resp = client.get("/api/languages")
    assert resp.status_code == 200
    data = resp.json()
    assert data["supported_count"] == 1
    py = data["languages"][0]
    assert py["name"] == "python"
    assert len(py["refactoring_operations"]) >= 6
    assert "ast_syntax_verification" in py["validation_capabilities"]


def test_analyze_valid_code_with_smells_and_unused_imports(client: TestClient):
    code = (
        "import os\n"
        "import json\n\n"
        "def evaluate(x, y, items=[]):\n"
        "    unused_temp = 123\n"
        "    if x > 0:\n"
        "        if y > 0:\n"
        "            if x < 10:\n"
        "                if y < 10:\n"
        "                    return json.dumps({'ok': True})\n"
        "    return json.dumps({'ok': False})\n"
    )
    resp = client.post(
        "/api/analyze",
        json={"source_code": code, "file_name": "eval.py", "language": "python"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "completed"
    assert data["syntax_valid"] is True
    assert data["file_info"]["file_name"] == "eval.py"
    assert data["metrics"]["function_count"] == 1
    assert data["metrics"]["max_nesting_depth"] == 4

    rule_ids = {i["rule_id"] for i in data["issues"]}
    assert "UNUSED_IMPORT" in rule_ids
    assert "UNUSED_VARIABLE" in rule_ids
    assert "MUTABLE_DEFAULT_ARG" in rule_ids
    assert "DEEP_NESTING" in rule_ids
    assert len(data["suggestions"]) > 0


def test_analyze_invalid_python_syntax_graceful(client: TestClient):
    resp = client.post(
        "/api/analyze",
        json={"source_code": "def broken(:\n    pass\n", "file_name": "broken.py", "language": "python"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "syntax_error"
    assert data["syntax_valid"] is False
    assert data["issues"][0]["rule_id"] == "SYNTAX_ERROR"
    assert data["issues"][0]["severity"] == "high"


def test_analyze_empty_and_unsupported_language(client: TestClient):
    empty_resp = client.post(
        "/api/analyze",
        json={"source_code": "   \n  ", "file_name": "empty.py", "language": "python"},
    )
    assert empty_resp.status_code == 422

    unsup_resp = client.post(
        "/api/analyze",
        json={"source_code": "function hi() { return 1; }", "file_name": "hi.js", "language": "javascript"},
    )
    assert unsup_resp.status_code == 400
    assert unsup_resp.json()["error_code"] == "unsupported_language"


def test_refactor_safe_ast_transformations(client: TestClient):
    code = (
        "import os\n"
        "import math\n\n"
        "def process_value(n, items=[]):\n"
        "    dead_var = 99\n"
        "    if n > 0:\n"
        "        if math.sqrt(n) > 2:\n"
        "            return True\n"
        "        else:\n"
        "            return False\n"
        "    return False\n"
        "    print('unreachable')\n"
    )
    resp = client.post(
        "/api/refactor",
        json={"source_code": code, "file_name": "proc.py", "language": "python"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "refactored"
    assert data["changed"] is True
    assert data["refactored_code"] != data["original_code"]
    assert "import os" not in data["refactored_code"]
    assert "import math" in data["refactored_code"]
    assert "dead_var" not in data["refactored_code"]
    assert "items=None" in data["refactored_code"]
    assert "unreachable" not in data["refactored_code"]
    assert len(data["modifications"]) >= 4
    assert data["diff"] != ""
    assert data["validation"]["is_valid"] is True
    assert data["validation"]["verification"]["public_symbols_preserved"] is True


def test_refactor_skips_unsafe_transformations_honestly(client: TestClient):
    # Wildcard import + side-effecting unused variable call -> must NOT silently delete
    code = (
        "from math import *\n\n"
        "def compute(x):\n"
        "    ignored = abs(x)\n"
        "    return sin(x)\n"
    )
    resp = client.post(
        "/api/refactor",
        json={"source_code": code, "file_name": "unsafe.py", "language": "python"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "no_changes"
    assert data["changed"] is False
    assert data["refactored_code"] == code
    assert len(data["skipped_operations"]) >= 2


def test_refactor_invalid_syntax_and_unknown_operation(client: TestClient):
    bad_syntax = client.post(
        "/api/refactor",
        json={"source_code": "def f(:\n", "file_name": "bad.py", "language": "python"},
    )
    assert bad_syntax.status_code == 400
    assert bad_syntax.json()["error_code"] == "invalid_syntax"

    bad_op = client.post(
        "/api/refactor",
        json={
            "source_code": "def f():\n    return 1\n",
            "file_name": "ok.py",
            "language": "python",
            "operations": ["nonexistent_op"],
        },
    )
    assert bad_op.status_code == 400
    assert bad_op.json()["error_code"] == "invalid_operation"


def test_validate_endpoint_valid_and_invalid_cases(client: TestClient):
    orig = "def add(a, b):\n    return a + b\n"
    ref_ok = "def add(a, b):\n    total = a + b\n    return total\n"
    ok_resp = client.post(
        "/api/validate",
        json={"original_code": orig, "refactored_code": ref_ok, "file_name": "m.py", "language": "python"},
    )
    assert ok_resp.status_code == 200
    ok_data = ok_resp.json()
    assert ok_data["is_valid"] is True
    assert ok_data["syntax_valid"] is True
    assert ok_data["verification"]["public_symbols_preserved"] is True

    # Signature changed / missing symbol
    ref_broken_sig = "def add(a):\n    return a\n"
    sig_resp = client.post(
        "/api/validate",
        json={"original_code": orig, "refactored_code": ref_broken_sig, "file_name": "m.py", "language": "python"},
    )
    assert sig_resp.status_code == 200
    sig_data = sig_resp.json()
    assert sig_data["is_valid"] is False
    assert sig_data["verification"]["public_symbols_preserved"] is False

    # Syntax error in refactored code
    syn_resp = client.post(
        "/api/validate",
        json={"refactored_code": "def add(a, b)\n    return a + b\n", "file_name": "m.py", "language": "python"},
    )
    assert syn_resp.status_code == 200
    assert syn_resp.json()["syntax_valid"] is False
    assert syn_resp.json()["is_valid"] is False


def test_repository_analyze_and_refactor_multiple_files(client: TestClient):
    files = [
        {
            "path": "src/retail.py",
            "content": (
                "import sys\n\n"
                "def calc_retail(price, qty):\n"
                "    sub = price * qty\n"
                "    tax = sub * 0.08\n"
                "    total = sub + tax\n"
                "    return round(total, 2)\n"
            ),
        },
        {
            "path": "src/wholesale.py",
            "content": (
                "def calc_wholesale(cost, count):\n"
                "    sub = cost * count\n"
                "    tax = sub * 0.08\n"
                "    total = sub + tax\n"
                "    return round(total, 2)\n"
            ),
        },
        {
            "path": "src/broken.py",
            "content": "def oops(:\n",
        },
        {
            "path": "README.md",
            "content": "# Docs\n",
        },
    ]

    ana = client.post("/api/repository/analyze", json={"repository_name": "demo-repo", "files": files})
    assert ana.status_code == 200
    adata = ana.json()
    assert adata["total_files"] == 4
    assert adata["analyzed_files"] == 2
    assert adata["unsupported_files"] == 1
    assert adata["syntax_error_files"] == 1
    assert adata["repository_metrics"]["cross_file_duplicates"] == 1

    ref = client.post("/api/repository/refactor", json={"repository_name": "demo-repo", "files": files})
    assert ref.status_code == 200
    rdata = ref.json()
    assert rdata["status"] == "partial"
    assert rdata["refactored_files_count"] == 1  # retail.py had unused import sys
    assert rdata["skipped_files_count"] == 2  # broken.py + README.md


def test_invalid_payloads_and_oversized_input(client: TestClient):
    # Path traversal rejected
    trav = client.post(
        "/api/repository/analyze",
        json={"repository_name": "bad", "files": [{"path": "../secret.py", "content": "x = 1\n"}]},
    )
    assert trav.status_code == 422

    # Oversized input rejected with 413
    huge = "x = 1\n" * ((MAX_CODE_LENGTH_CHARS // 6) + 50)
    oversized = client.post(
        "/api/analyze",
        json={"source_code": huge, "file_name": "huge.py", "language": "python"},
    )
    assert oversized.status_code == 413
