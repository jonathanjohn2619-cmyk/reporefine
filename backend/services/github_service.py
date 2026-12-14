"""GitHub OAuth and GitHub REST API integration service."""

import os
import re
import io
import stat
from typing import Any, Dict, List, Optional
from pathlib import PurePosixPath
from urllib.parse import quote, urlencode, urlsplit
import zipfile

import requests

from backend.core.config import MAX_REPO_FILES, MAX_REPO_TOTAL_CHARS
from backend.core.exceptions import RepoRefineError
from backend.schemas.requests import RepositoryFileInput

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API_BASE = "https://api.github.com"
MAX_GITHUB_ARCHIVE_BYTES = 50_000_000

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


def _github_headers(access_token: Optional[str]) -> Dict[str, str]:
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "RepoRefine",
    }
    if not access_token:
        headers.pop("Authorization")
    return headers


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
    access_token: Optional[str],
    owner: str,
    repo: str,
    branch: Optional[str] = None,
    max_files: int = MAX_REPO_FILES,
) -> Dict[str, Any]:
    """Fetch a bounded recursive GitHub tree and its supported UTF-8 source files."""
    manifest = fetch_repository_manifest(
        owner=owner,
        repo=repo,
        access_token=access_token,
        branch=branch,
        max_files=max_files,
    )
    selected_files = manifest["selected_files"]
    total_source_bytes = sum(item["size"] for item in selected_files)
    if total_source_bytes > MAX_REPO_TOTAL_CHARS:
        raise RepoRefineError(
            f"Selected repository files exceed the {MAX_REPO_TOTAL_CHARS:,}-character import limit.",
            status_code=413,
            error_code="repository_too_large",
        )

    archive_url = (
        f"{GITHUB_API_BASE}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
        f"/zipball/{quote(manifest['commit_sha'], safe='')}"
    )
    response = _github_get(
        archive_url,
        headers=_github_headers(access_token),
        timeout=30,
        context=f"source archive for '{owner}/{repo}'",
        stream=True,
    )
    archive_size = 0
    archive_bytes = io.BytesIO()
    content_length = response.headers.get("Content-Length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_GITHUB_ARCHIVE_BYTES:
        response.close()
        raise RepoRefineError(
            f"The GitHub repository archive exceeds the {MAX_GITHUB_ARCHIVE_BYTES // 1_000_000} MB download limit.",
            status_code=413,
            error_code="github_archive_too_large",
        )
    try:
        for chunk in response.iter_content(chunk_size=64 * 1024):
            archive_size += len(chunk)
            if archive_size > MAX_GITHUB_ARCHIVE_BYTES:
                raise RepoRefineError(
                    f"The GitHub repository archive exceeds the {MAX_GITHUB_ARCHIVE_BYTES // 1_000_000} MB download limit.",
                    status_code=413,
                    error_code="github_archive_too_large",
                )
            archive_bytes.write(chunk)
    except requests.RequestException as exc:
        raise RepoRefineError(
            f"Network error while downloading '{owner}/{repo}' from GitHub. Try again.",
            status_code=502,
            error_code="github_network_error",
        ) from exc
    finally:
        response.close()

    requested_paths = {item["path"]: item for item in selected_files}
    files: List[RepositoryFileInput] = []
    total_extracted_bytes = 0
    seen_paths = set()
    try:
        with zipfile.ZipFile(archive_bytes) as archive:
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                entry_path = PurePosixPath(entry.filename)
                if entry_path.is_absolute() or ".." in entry_path.parts or len(entry_path.parts) < 2:
                    continue
                path = PurePosixPath(*entry_path.parts[1:]).as_posix()
                item = requested_paths.get(path)
                if item is None:
                    continue
                if path in seen_paths:
                    raise RepoRefineError(
                        f"GitHub archive contains duplicate source path '{path}'.",
                        status_code=502,
                        error_code="github_invalid_archive",
                    )
                seen_paths.add(path)
                if stat.S_ISLNK(entry.external_attr >> 16):
                    raise RepoRefineError(
                        f"GitHub archive contains a symbolic link at '{path}'.",
                        status_code=422,
                        error_code="unsafe_repository_file",
                    )
                if entry.file_size > MAX_REPO_TOTAL_CHARS:
                    raise RepoRefineError(
                        f"GitHub source file '{path}' exceeds the per-file import limit.",
                        status_code=413,
                        error_code="repository_too_large",
                    )
                total_extracted_bytes += entry.file_size
                if total_extracted_bytes > MAX_REPO_TOTAL_CHARS:
                    raise RepoRefineError(
                        f"Selected repository files exceed the {MAX_REPO_TOTAL_CHARS:,}-character import limit.",
                        status_code=413,
                        error_code="repository_too_large",
                    )
                try:
                    content_bytes = archive.read(entry)
                except (RuntimeError, NotImplementedError) as exc:
                    raise RepoRefineError(
                        f"Unable to read GitHub source file '{path}' from the archive.",
                        status_code=502,
                        error_code="github_invalid_archive",
                    ) from exc
                try:
                    content = content_bytes.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise RepoRefineError(
                        f"GitHub source file '{path}' is not valid UTF-8 text.",
                        status_code=422,
                        error_code="invalid_source_encoding",
                    ) from exc
                if "\x00" in content:
                    raise RepoRefineError(
                        f"GitHub source file '{path}' contains binary data, not Python source.",
                        status_code=422,
                        error_code="invalid_source_content",
                    )
                files.append(RepositoryFileInput(path=path, content=content, language="python"))
    except zipfile.BadZipFile as exc:
        raise RepoRefineError(
            f"GitHub returned an invalid source archive for '{owner}/{repo}'.",
            status_code=502,
            error_code="github_invalid_archive",
        ) from exc

    found_paths = {item.path for item in files}
    missing_paths = requested_paths.keys() - found_paths
    if missing_paths:
        missing_path = sorted(missing_paths)[0]
        raise RepoRefineError(
            f"GitHub archive did not include source file '{missing_path}'.",
            status_code=502,
            error_code="github_archive_missing_file",
        )

    if not files:
        raise RepoRefineError(
            f"GitHub repository '{owner}/{repo}' contains no supported Python source files.",
            status_code=422,
            error_code="no_supported_files",
        )
    return {
        "full_name": manifest["full_name"],
        "branch": manifest["branch"],
        "total_python_files_found": manifest["total_python_files_found"],
        "files_truncated": manifest["files_truncated"],
        "files": files,
    }


def normalize_github_repository_url(value: str) -> Dict[str, str]:
    """Validate supported GitHub HTTPS repository URLs and return normalized parts."""
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise RepoRefineError(
            "Enter a valid GitHub repository URL.",
            status_code=422,
            error_code="invalid_github_url",
        )
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError as exc:
        raise RepoRefineError(
            "The GitHub repository URL is malformed.",
            status_code=422,
            error_code="invalid_github_url",
        ) from exc
    if (
        parsed.scheme.lower() != "https"
        or (parsed.hostname or "").lower() not in {"github.com", "www.github.com"}
        or parsed.username
        or parsed.password
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
    ):
        raise RepoRefineError(
            "Use an HTTPS GitHub URL in the form https://github.com/owner/repository.",
            status_code=422,
            error_code="invalid_github_url",
        )
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if len(parts) != 2:
        raise RepoRefineError(
            "Use a repository URL with exactly an owner and repository name.",
            status_code=422,
            error_code="invalid_github_url",
        )
    owner, repo = parts
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    if (
        not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", owner)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo)
        or repo in {".", ".."}
    ):
        raise RepoRefineError(
            "The owner or repository name in that GitHub URL is invalid.",
            status_code=422,
            error_code="invalid_github_url",
        )
    return {"owner": owner, "repo": repo, "url": f"https://github.com/{owner}/{repo}"}


def inspect_github_repository_url(value: str) -> Dict[str, Any]:
    """Inspect repository metadata and its recursive tree without downloading source."""
    normalized = normalize_github_repository_url(value)
    manifest = fetch_repository_manifest(
        owner=normalized["owner"],
        repo=normalized["repo"],
        access_token=None,
    )
    return {
        "repository": manifest["full_name"],
        "repository_url": normalized["url"],
        "branch": manifest["branch"],
        "files_detected": len(manifest["selected_files"]),
        "total_supported_files": manifest["total_python_files_found"],
        "files_truncated": manifest["files_truncated"],
        "languages_detected": {"python": len(manifest["selected_files"])},
        "files": [
            {"path": item["path"], "language": "python"}
            for item in manifest["selected_files"]
        ],
    }


def fetch_repository_manifest(
    owner: str,
    repo: str,
    access_token: Optional[str],
    branch: Optional[str] = None,
    max_files: int = MAX_REPO_FILES,
) -> Dict[str, Any]:
    """Fetch repository metadata and a recursive tree using GitHub's REST API."""
    headers = _github_headers(access_token)
    repo_url = f"{GITHUB_API_BASE}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
    metadata = _github_json_get(repo_url, headers, 15, f"repository '{owner}/{repo}'")
    target_branch = branch or metadata.get("default_branch")
    if not isinstance(target_branch, str) or not target_branch.strip():
        raise RepoRefineError(
            f"GitHub did not report a default branch for '{owner}/{repo}'.",
            status_code=502,
            error_code="github_invalid_metadata",
        )
    target_branch = target_branch.strip()
    branch_url = f"{repo_url}/branches/{quote(target_branch, safe='')}"
    branch_data = _github_json_get(
        branch_url, headers, 15, f"branch '{target_branch}' in '{owner}/{repo}'"
    )
    commit_sha = branch_data.get("commit", {}).get("sha")
    if not isinstance(commit_sha, str) or not commit_sha:
        raise RepoRefineError(
            f"GitHub did not return a commit for branch '{target_branch}'.",
            status_code=502,
            error_code="github_invalid_metadata",
        )
    tree_sha = branch_data.get("commit", {}).get("commit", {}).get("tree", {}).get("sha")
    if not isinstance(tree_sha, str) or not tree_sha:
        raise RepoRefineError(
            f"GitHub did not return a tree for branch '{target_branch}'.",
            status_code=502,
            error_code="github_invalid_metadata",
        )
    tree_url = f"{GITHUB_API_BASE}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/git/trees/{quote(tree_sha, safe='')}"
    tree_data = _github_json_get(
        tree_url,
        headers,
        30,
        f"the file tree for '{owner}/{repo}'",
        params={"recursive": "1"},
    )
    if tree_data.get("truncated"):
        raise RepoRefineError(
            f"The GitHub repository tree for '{owner}/{repo}' is too large to import completely.",
            status_code=413,
            error_code="github_tree_too_large",
        )
    tree_items = tree_data.get("tree")
    if not isinstance(tree_items, list):
        raise RepoRefineError(
            f"GitHub returned an invalid file tree for '{owner}/{repo}'.",
            status_code=502,
            error_code="github_invalid_tree",
        )

    ignored_parts = {part.casefold() for part in IGNORED_REPO_PARTS}
    candidates = []
    for entry in tree_items:
        path = entry.get("path")
        if entry.get("type") != "blob" or not isinstance(path, str):
            continue
        if not path.lower().endswith((".py", ".pyw")):
            continue
        if any(part.casefold() in ignored_parts for part in path.split("/")):
            continue
        relative_path = PurePosixPath(path)
        if (
            relative_path.is_absolute()
            or ".." in relative_path.parts
            or "\\" in path
            or ":" in path
            or len(path) > 500
        ):
            raise RepoRefineError(
                f"GitHub returned an unsafe or overlong source path: '{path[:100]}'.",
                status_code=502,
                error_code="github_unsafe_path",
            )
        size = entry.get("size", 0)
        if type(size) is not int or size < 0:
            raise RepoRefineError(
                f"GitHub returned an invalid size for source file '{path}'.",
                status_code=502,
                error_code="github_invalid_tree",
            )
        if size > 1_000_000:
            continue
        candidates.append({"path": path, "size": size})

    if not candidates:
        raise RepoRefineError(
            f"GitHub repository '{owner}/{repo}' contains no supported Python source files.",
            status_code=422,
            error_code="no_supported_files",
        )
    selected = candidates[: min(max(max_files, 1), MAX_REPO_FILES)]
    return {
        "full_name": metadata.get("full_name", f"{owner}/{repo}"),
        "branch": target_branch,
        "commit_sha": commit_sha,
        "total_python_files_found": len(candidates),
        "files_truncated": len(candidates) > len(selected),
        "selected_files": selected,
    }


def _github_get(
    url: str,
    headers: Dict[str, str],
    timeout: int,
    context: str,
    params: Optional[Dict[str, str]] = None,
    stream: bool = False,
):
    try:
        response = requests.get(
            url,
            headers=headers,
            params=params,
            timeout=timeout,
            stream=stream,
        )
    except requests.RequestException as exc:
        raise RepoRefineError(
            f"Network error while fetching {context} from GitHub. Check the connection and try again.",
            status_code=502,
            error_code="github_network_error",
        ) from exc
    if response.status_code == 404:
        response.close()
        raise RepoRefineError(
            f"GitHub could not find {context}. The repository may be private or the name may be incorrect.",
            status_code=404,
            error_code="github_not_found",
        )
    if response.status_code == 401:
        response.close()
        raise RepoRefineError(
            "GitHub authorization failed. Sign in again or use a public repository.",
            status_code=401,
            error_code="github_unauthorized",
        )
    if response.status_code in {403, 429}:
        if response.headers.get("X-RateLimit-Remaining") == "0" or response.status_code == 429:
            response.close()
            raise RepoRefineError(
                "GitHub API rate limit reached. Wait briefly and try importing the repository again.",
                status_code=429,
                error_code="github_rate_limited",
                details={"retry_after": response.headers.get("Retry-After")},
            )
        response.close()
        raise RepoRefineError(
            f"GitHub denied access to {context}. The repository may be private or unavailable.",
            status_code=403,
            error_code="github_forbidden",
        )
    if response.status_code >= 500:
        response.close()
        raise RepoRefineError(
            f"GitHub is temporarily unavailable while fetching {context} (HTTP {response.status_code}).",
            status_code=502,
            error_code="github_unavailable",
        )
    if response.status_code < 200 or response.status_code >= 300:
        response.close()
        raise RepoRefineError(
            f"GitHub returned HTTP {response.status_code} while fetching {context}.",
            status_code=502,
            error_code="github_api_error",
        )
    return response


def _github_json_get(
    url: str,
    headers: Dict[str, str],
    timeout: int,
    context: str,
    params: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    response = _github_get(url, headers, timeout, context, params=params)
    try:
        data = response.json()
    except ValueError as exc:
        raise RepoRefineError(
            f"GitHub returned invalid metadata for {context}.",
            status_code=502,
            error_code="github_invalid_response",
        ) from exc
    if not isinstance(data, dict):
        raise RepoRefineError(
            f"GitHub returned invalid metadata for {context}.",
            status_code=502,
            error_code="github_invalid_response",
        )
    return data
