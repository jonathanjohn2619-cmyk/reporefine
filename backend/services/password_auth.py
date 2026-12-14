"""Password hashing, login throttling, and reset-email delivery."""

import hashlib
import os
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urlencode

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.models import LoginAttempt, User

password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
_DUMMY_PASSWORD_HASH = password_hasher.hash(secrets.token_urlsafe(32))
LOGIN_LIMIT = 10
LOGIN_WINDOW = timedelta(minutes=15)
PASSWORD_RESET_TTL = timedelta(minutes=30)


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        return password_hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_unknown_password(password: str) -> None:
    verify_password(password, _DUMMY_PASSWORD_HASH)


def maybe_rehash_password(user: User, password: str) -> None:
    if user.password_hash and password_hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)


def login_identity_hash(identifier: str, client_ip: str) -> str:
    value = f"{identifier.strip().casefold()}\0{client_ip}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def record_login_attempt(session: Session, identity_hash: str) -> bool:
    """Persist an attempt and return whether the caller exceeded the rolling limit."""
    now = datetime.now(timezone.utc)
    cutoff = now - LOGIN_WINDOW
    session.execute(
        delete(LoginAttempt).where(LoginAttempt.attempted_at < now - timedelta(days=1))
    )
    count = session.scalar(
        select(func.count(LoginAttempt.id)).where(
            LoginAttempt.identity_hash == identity_hash,
            LoginAttempt.attempted_at >= cutoff,
        )
    ) or 0
    session.add(LoginAttempt(identity_hash=identity_hash, attempted_at=now))
    session.commit()
    return count >= LOGIN_LIMIT


def new_reset_token() -> str:
    return secrets.token_urlsafe(48)


def hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def ensure_reset_email_configured() -> None:
    if not os.getenv("SMTP_HOST", "").strip() or not os.getenv("SMTP_FROM", "").strip():
        raise RuntimeError(
            "Password reset email is not configured. Set SMTP_HOST and SMTP_FROM."
        )
    if not os.getenv("FRONTEND_URL", "").strip():
        raise RuntimeError("FRONTEND_URL must be configured for password reset links.")


def send_password_reset_email(email: str, token: str) -> None:
    """Deliver a one-time reset link using explicitly configured SMTP."""
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip()
    frontend_url = os.getenv("FRONTEND_URL", "").strip().rstrip("/")
    ensure_reset_email_configured()

    reset_url = f"{frontend_url}/reset-password?{urlencode({'token': token})}"
    message = EmailMessage()
    message["Subject"] = "Reset your RepoRefine password"
    message["From"] = sender
    message["To"] = email
    message.set_content(
        "A password reset was requested for your RepoRefine account.\n\n"
        f"Use this one-time link within 30 minutes:\n{reset_url}\n\n"
        "If you did not request this, you can ignore this message."
    )

    port = int(os.getenv("SMTP_PORT", "587"))
    username = os.getenv("SMTP_USERNAME", "")
    password = os.getenv("SMTP_PASSWORD", "")
    use_ssl = os.getenv("SMTP_SSL", "false").strip().lower() in {"1", "true", "yes"}
    use_starttls = os.getenv("SMTP_STARTTLS", "true").strip().lower() in {"1", "true", "yes"}
    context = ssl.create_default_context()
    if use_ssl:
        connection = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
    else:
        connection = smtplib.SMTP(host, port, timeout=15)
    with connection as client:
        if use_starttls and not use_ssl:
            client.starttls(context=context)
        if username:
            client.login(username, password)
        client.send_message(message)
