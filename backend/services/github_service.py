"""GitHub OAuth and GitHub REST API integration service."""

import base64
import os
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import requests

from backend.core.config import MAX_REPO_FILES, MAX_REPO_TOTAL_CHARS
from backend.core.exceptions import RepoRefineError
from backend.schemas.requests import RepositoryFileInput

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API_BASE = "https://api.github.com"

IGNORED_REPO_PARTS = {
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".git",
    "node_modules",
    "build",
    "dist",
    ".pytest_cache",
    ".mypy_cache",
}


def get_github_oauth_config() -> Dict[str, str]:
    """Read GitHub OAuth settings from environment variables."""
    client_id = os.getenv("GITHUB_CLIENT_ID", "").strip()
    client_secret = os.getenv("GITHUB_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("GITHUB_REDIRECT_URI", "http://127.0.0.1:8000/api/auth/github/callback").strip()
    scope = os.getenv("GITHUB_OAUTH_SCOPE", "read:user user:email repo").strip()
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "scope": scope,
    }


def build_github_authorize_url(state: str) -> str:
    """Build the GitHub OAuth authorization URL."""
    cfg = get_github_oauth_config()
    if not cfg["client_id"]:
        raise RepoRefineError(
            "GitHub OAuth is not configured: GITHUB_CLIENT_ID is missing in environment.",
            status_code=503,
            error_code="github_oauth_not_configured",
        )
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": cfg["redirect_uri"],
        "scope": cfg["scope"],
        "state": state,
    }
    return f"{GITHUB_AUTHORIZE_URL}?{urlencode(params)}"


def exchange_code_for_token(code: str) -> str:
    """Exchange GitHub OAuth authorization code for an access token."""
    cfg = get_github_oauth_config()
    if not cfg["client_id"] or not cfg["client_secret"]:
        raise RepoRefineError(
            "GitHub OAuth is not configured: GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET are required.",
            status_code=503,
            error_code="github_oauth_not_configured",
        )

    resp = requests.post(
        GITHUB_TOKEN_URL,
        headers={"Accept": "application/json"},
        data={
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "code": code,
            "redirect_uri": cfg["redirect_uri"],
        },
        timeout=15,
    )
    if resp.status_code != 200:
        raise RepoRefineError(
            f"GitHub token exchange failed with status {resp.status_code}.",
            status_code=502,
            error_code="github_oauth_exchange_failed",
        )
    data = resp.json()
    if "error" in data or not data.get("access_token"):
        raise RepoRefineError(
            data.get("error_description") or data.get("error") or "GitHub did not return an access token.",
            status_code=400,
            error_code="github_oauth_error",
        )
    return str(data["access_token"])


def _github_headers(access_token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def fetch_github_user_profile(access_token: str) -> Dict[str, Any]:
    """Fetch the authenticated user's GitHub profile and primary email."""
    headers = _github_headers(access_token)
    resp = requests.get(f"{GITHUB_API_BASE}/user", headers=headers, timeout=15)
    if resp.status_code == 401:
        raise RepoRefineError("GitHub access token is invalid or expired.", status_code=401, error_code="github_unauthorized")
    if resp.status_code != 200:
        raise RepoRefineError(f"Failed to fetch GitHub user profile (HTTP {resp.status_code}).", status_code=502)

    profile = resp.json()
    email = profile.get("email")
    if not email:
        try:
            emails_resp = requests.get(f"{GITHUB_API_BASE}/user/emails", headers=headers, timeout=10)
            if emails_resp.status_code == 200:
                for entry in emails_resp.json():
                    if entry.get("primary") and entry.get("verified"):
                        email = entry.get("email")
                        break
        except Exception:
            pass

    return {
        "github_id": int(profile["id"]),
        "username": profile["login"],
        "name": profile.get("name"),
        "email": email,
        "avatar_url": profile.get("avatar_url"),
    }


def list_user_repositories(
    access_token: str,
    page: int = 1,
    per_page: int = 50,
    visibility: str = "all",
    search: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Fetch repositories accessible to the authenticated GitHub user."""
    headers = _github_headers(access_token)
    params = {
        "sort": "updated",
        "direction": "desc",
        "per_page": min(max(per_page, 1), 100),
        "page": max(page, 1),
        "visibility": visibility if visibility in {"all", "public", "private"} else "all",
        "affiliation": "owner,collaborator,organization_member",
    }
    resp = requests.get(f"{GITHUB_API_BASE}/user/repos", headers=headers, params=params, timeout=20)
    if resp.status_code == 401:
        raise RepoRefineError("GitHub session expired. Please sign in again.", status_code=401, error_code="github_unauthorized")
    if resp.status_code != 200:
        raise RepoRefineError(f"GitHub API error while listing repositories (HTTP {resp.status_code}).", status_code=502)

    repos = []
    search_lower = search.strip().lower() if search else None
    for r in resp.json():
        full_name = r.get("full_name", "")
        if search_lower and search_lower not in full_name.lower() and search_lower not in (r.get("description") or "").lower():
            continue
        repos.append({
            "id": r["id"],
            "name": r["name"],
            "full_name": full_name,
            "owner": r.get("owner", {}).get("login"),
            "private": bool(r.get("private", False)),
            "description": r.get("description"),
            "language": r.get("language"),
            "default_branch": r.get("default_branch", "main"),
            "html_url": r.get("html_url"),
            "stargazers_count": r.get("stargazers_count", 0),
            "updated_at": r.get("updated_at"),
        })
    return repos


def fetch_repository_source_files(
    access_token: str,
    owner: str,
    repo: str,
    branch: Optional[str] = None,
    max_files: int = MAX_REPO_FILES,
) -> Dict[str, Any]:
    """
    Fetch source files from a user's GitHub repository via Git Trees & Blobs API.
    Skips virtualenvs, node_modules, caches, and oversized files.
    """
    headers = _github_headers(access_token)
    repo_resp = requests.get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}", headers=headers, timeout=15)
    if repo_resp.status_code == 404:
        raise RepoRefineError(f"Repository '{owner}/{repo}' not found or not accessible.", status_code=404)
    if repo_resp.status_code == 401:
        raise RepoRefineError("GitHub session expired. Please sign in again.", status_code=401)
    if repo_resp.status_code != 200:
        raise RepoRefineError(f"Failed to fetch repository metadata (HTTP {repo_resp.status_code}).", status_code=502)

    repo_meta = repo_resp.json()
    target_branch = branch or repo_meta.get("default_branch", "main")

    tree_resp = requests.get(
        f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{target_branch}",
        headers=headers,
        params={"recursive": "1"},
        timeout=20,
    )
    if tree_resp.status_code != 200:
        raise RepoRefineError(
            f"Failed to read repository tree for '{owner}/{repo}'@{target_branch} (HTTP {tree_resp.status_code}).",
            status_code=502,
        )

    tree_items = tree_resp.json().get("tree", [])
    candidate_blobs: List[Dict[str, Any]] = []
    for entry in tree_items:
        if entry.get("type") != "blob":
            continue
        path = str(entry.get("path", ""))
        parts = set(path.split("/"))
        if parts & IGNORED_REPO_PARTS:
            continue
        # Prioritize Python files and skip large binaries (> 200 KB)
        if entry.get("size", 0) > 200_000:
            continue
        if path.endswith((".py", ".pyw")):
            candidate_blobs.append(entry)

    selected = candidate_blobs[: min(max_files, MAX_REPO_FILES)]
    files: List[RepositoryFileInput] = []
    total_chars = 0

    for blob in selected:
        blob_sha = blob["sha"]
        blob_resp = requests.get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/blobs/{blob_sha}",
            headers=headers,
            timeout=15,
        )
        if blob_resp.status_code != 200:
            continue
        blob_data = blob_resp.json()
        raw_content = blob_data.get("content", "")
        encoding = blob_data.get("encoding", "base64")
        try:
            if encoding == "base64":
                text = base64.b64decode(raw_content).decode("utf-8")
            else:
                text = str(raw_content)
        except Exception:
            continue

        if total_chars + len(text) > MAX_REPO_TOTAL_CHARS:
            break
        total_chars += len(text)
        files.append(RepositoryFileInput(path=blob["path"], content=text, language="python"))

    return {
        "full_name": repo_meta.get("full_name", f"{owner}/{repo}"),
        "branch": target_branch,
        "total_python_files_found": len(candidate_blobs),
        "files": files,
    }
