"""Authentication, signed session tokens, and FastAPI user dependencies."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Dict, Optional

from fastapi import Cookie, Depends, Header, HTTPException, status

from backend.crud import get_user_by_id
from backend.database import get_session
from backend.models import User

SESSION_COOKIE_NAME = "reporefine_session"
DEFAULT_TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days
OAUTH_STATE_TTL_SECONDS = 600  # 10 minutes

_DEV_FALLBACK_SECRET = "reporefine-dev-secret-change-in-production"


def _get_secret() -> bytes:
    secret = os.getenv("SESSION_SECRET") or os.getenv("JWT_SECRET") or _DEV_FALLBACK_SECRET
    return secret.encode("utf-8")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def create_signed_token(payload: Dict[str, Any], ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS) -> str:
    """Create a compact HMAC-SHA256 signed token (JWT-compatible structure)."""
    now = int(time.time())
    body = {
        **payload,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    header_b64 = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(body, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(_get_secret(), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def verify_signed_token(token: str) -> Optional[Dict[str, Any]]:
    """Verify HMAC-SHA256 signature and expiration of a signed token."""
    try:
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(_get_secret(), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def create_oauth_state() -> str:
    """Generate a short-lived signed CSRF state token for GitHub OAuth."""
    return create_signed_token({"nonce": secrets.token_urlsafe(16), "purpose": "github_oauth"}, ttl_seconds=OAUTH_STATE_TTL_SECONDS)


def verify_oauth_state(state: str) -> bool:
    """Verify the GitHub OAuth CSRF state token."""
    payload = verify_signed_token(state)
    return bool(payload and payload.get("purpose") == "github_oauth")


def create_user_session_token(user: User) -> str:
    """Issue a signed session/bearer token for an authenticated user."""
    return create_signed_token(
        {
            "sub": str(user.id),
            "github_id": user.github_id,
            "username": user.username,
            "purpose": "session",
        }
    )


def _extract_token(
    authorization: Optional[str] = Header(default=None),
    session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> Optional[str]:
    if authorization:
        scheme, _, creds = authorization.partition(" ")
        if scheme.lower() == "bearer" and creds.strip():
            return creds.strip()
    if session_cookie and session_cookie.strip():
        return session_cookie.strip()
    return None


def get_optional_user(
    token: Optional[str] = Depends(_extract_token),
) -> Optional[User]:
    """Return the authenticated User if a valid token/cookie is present, otherwise None."""
    if not token:
        return None
    payload = verify_signed_token(token)
    if not payload or payload.get("purpose") != "session":
        return None
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError, TypeError):
        return None
    with get_session() as session:
        user = get_user_by_id(session, user_id)
        if user is not None:
            session.expunge(user)
        return user


def get_current_user(
    user: Optional[User] = Depends(get_optional_user),
) -> User:
    """Require an authenticated user; raises 401 Unauthorized otherwise."""
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in with GitHub.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user
