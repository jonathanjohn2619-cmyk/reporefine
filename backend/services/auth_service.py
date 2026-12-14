"""Authentication, signed session tokens, and FastAPI user dependencies."""

import hashlib
import hmac
import os
import secrets
import time
from typing import Any, Dict, Optional

import jwt
from fastapi import Cookie, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.crud import get_user_by_id
from backend.database import get_session
from backend.models import AuthSession, User, utc_now

SESSION_COOKIE_NAME = "reporefine_session"
CSRF_COOKIE_NAME = "reporefine_csrf"
DEFAULT_TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days
OAUTH_STATE_TTL_SECONDS = 600  # 10 minutes

_EPHEMERAL_DEVELOPMENT_SECRET = secrets.token_bytes(48)


def _get_secret() -> bytes:
    secret = os.getenv("SESSION_SECRET") or os.getenv("JWT_SECRET")
    if not secret:
        if os.getenv("APP_ENV", "development").lower() == "production":
            raise RuntimeError("SESSION_SECRET must be configured in production.")
        return _EPHEMERAL_DEVELOPMENT_SECRET
    if os.getenv("APP_ENV", "development").lower() == "production" and len(secret) < 32:
        raise RuntimeError("SESSION_SECRET must contain at least 32 characters in production.")
    return secret.encode("utf-8")


def create_signed_token(payload: Dict[str, Any], ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS) -> str:
    """Create a compact HS256-signed JWT with an explicit expiration."""
    now = int(time.time())
    body = {
        **payload,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    return jwt.encode(body, _get_secret(), algorithm="HS256")


def verify_signed_token(token: str) -> Optional[Dict[str, Any]]:
    """Verify HMAC-SHA256 signature and expiration of a signed token."""
    try:
        payload = jwt.decode(token.strip(), _get_secret(), algorithms=["HS256"])
        return payload if isinstance(payload, dict) else None
    except (jwt.PyJWTError, TypeError, ValueError):
        return None


def create_oauth_state() -> str:
    """Generate a short-lived signed CSRF state token for GitHub OAuth."""
    return create_signed_token({"nonce": secrets.token_urlsafe(16), "purpose": "github_oauth"}, ttl_seconds=OAUTH_STATE_TTL_SECONDS)


def verify_oauth_state(state: str) -> bool:
    """Verify the GitHub OAuth CSRF state token."""
    payload = verify_signed_token(state)
    return bool(payload and payload.get("purpose") == "github_oauth")


def create_user_session_token(
    user: User,
    session: Optional[Session] = None,
    ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS,
) -> str:
    """Issue a JWT and persist only a hash of its identifier for revocation."""
    jti = secrets.token_urlsafe(32)
    token = create_signed_token(
        {
            "sub": str(user.id),
            "github_id": user.github_id,
            "username": user.username,
            "purpose": "session",
            "jti": jti,
        },
        ttl_seconds=ttl_seconds,
    )
    expiry = datetime_from_timestamp(int(time.time()) + ttl_seconds)
    session_record = AuthSession(
        user_id=user.id,
        jti_hash=hashlib.sha256(jti.encode("utf-8")).hexdigest(),
        expires_at=expiry,
    )
    if session is not None:
        session.add(session_record)
    else:
        with get_session() as db_session:
            db_session.add(session_record)
    return token


def datetime_from_timestamp(timestamp: int):
    """Convert a JWT timestamp to the UTC datetime used by the session table."""
    from datetime import datetime, timezone

    return datetime.fromtimestamp(timestamp, timezone.utc)


def revoke_session_token(token: Optional[str]) -> None:
    """Revoke a JWT session by its identifier; never persist the raw token."""
    if not token:
        return
    payload = verify_signed_token(token)
    jti = payload.get("jti") if payload else None
    if not isinstance(jti, str):
        return
    token_hash = hashlib.sha256(jti.encode("utf-8")).hexdigest()
    with get_session() as session:
        record = session.scalar(select(AuthSession).where(AuthSession.jti_hash == token_hash))
        if record is not None and record.revoked_at is None:
            record.revoked_at = utc_now()


def cookie_secure() -> bool:
    configured = os.getenv("COOKIE_SECURE")
    if configured is not None:
        return configured.strip().lower() in {"1", "true", "yes"}
    return os.getenv("APP_ENV", "development").lower() == "production"


def cookie_samesite() -> str:
    value = os.getenv("COOKIE_SAMESITE", "lax").strip().lower()
    if value not in {"lax", "strict", "none"}:
        raise RuntimeError("COOKIE_SAMESITE must be 'lax', 'strict', or 'none'.")
    if value == "none" and not cookie_secure():
        raise RuntimeError("COOKIE_SECURE must be enabled when COOKIE_SAMESITE is 'none'.")
    return value


def set_auth_cookies(response: Response, token: str, max_age: int) -> str:
    """Set an HttpOnly session cookie and a readable double-submit CSRF cookie."""
    csrf_token = secrets.token_urlsafe(32)
    common = {
        "secure": cookie_secure(),
        "samesite": cookie_samesite(),
        "path": "/",
        "max_age": max_age,
    }
    response.set_cookie(
        key=SESSION_COOKIE_NAME, value=token, httponly=True, **common
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME, value=csrf_token, httponly=False, **common
    )
    return csrf_token


def clear_auth_cookies(response: Response) -> None:
    common = {"secure": cookie_secure(), "samesite": cookie_samesite(), "path": "/"}
    response.delete_cookie(key=SESSION_COOKIE_NAME, **common)
    response.delete_cookie(key=CSRF_COOKIE_NAME, **common)


def validate_csrf(request: Request) -> bool:
    cookie_token = request.cookies.get(CSRF_COOKIE_NAME)
    header_token = request.headers.get("X-CSRF-Token")
    return bool(
        cookie_token
        and header_token
        and hmac.compare_digest(cookie_token, header_token)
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
    jti = payload.get("jti")
    if jti is not None:
        if not isinstance(jti, str):
            return None
        token_hash = hashlib.sha256(jti.encode("utf-8")).hexdigest()
        with get_session() as session:
            active = session.scalar(
                select(AuthSession.id).where(
                    AuthSession.jti_hash == token_hash,
                    AuthSession.revoked_at.is_(None),
                    AuthSession.expires_at > utc_now(),
                )
            )
        if active is None:
            return None
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError, TypeError):
        return None
    with get_session() as session:
        user = get_user_by_id(session, user_id)
        if user is not None and user.is_active:
            session.expunge(user)
        else:
            user = None
        return user


def get_current_user(
    user: Optional[User] = Depends(get_optional_user),
) -> User:
    """Require an authenticated user; raises 401 Unauthorized otherwise."""
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user
