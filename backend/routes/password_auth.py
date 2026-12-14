"""Email/username and password authentication routes."""

import smtplib
from datetime import datetime, timezone
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from backend.database import get_session
from backend.models import AuthSession, PasswordReset, User, utc_now
from backend.schemas.auth import (
    AuthenticatedUserResponse,
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    RegisterRequest,
    ResetPasswordRequest,
    UserProfile,
)
from backend.services.auth_service import (
    SESSION_COOKIE_NAME,
    clear_auth_cookies,
    create_user_session_token,
    get_current_user,
    revoke_session_token,
    set_auth_cookies,
    validate_csrf,
)
from backend.services.password_auth import (
    LOGIN_LIMIT,
    PASSWORD_RESET_TTL,
    ensure_reset_email_configured,
    hash_password,
    hash_reset_token,
    login_identity_hash,
    maybe_rehash_password,
    new_reset_token,
    record_login_attempt,
    send_password_reset_email,
    verify_password,
    verify_unknown_password,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])
REMEMBER_ME_TTL = 60 * 60 * 24 * 7
SESSION_TTL = 60 * 60
GENERIC_RESET_MESSAGE = (
    "If an active account exists for that email, password reset instructions will be sent."
)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _profile(user: User) -> UserProfile:
    return UserProfile.model_validate(user.to_dict())


def _require_csrf_for_cookie(request: Request) -> None:
    if request.cookies.get(SESSION_COOKIE_NAME) and not request.headers.get("authorization"):
        if not validate_csrf(request):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF validation failed.",
            )


@router.post("/register", response_model=AuthenticatedUserResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, request: Request, response: Response) -> Dict[str, UserProfile]:
    _require_csrf_for_cookie(request)
    with get_session() as session:
        existing = session.scalar(
            select(User.id).where(
                or_(
                    func.lower(User.email) == str(payload.email).lower(),
                    func.lower(User.username) == payload.username.lower(),
                )
            )
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email address or username is already registered.",
            )
        user = User(
            username=payload.username,
            email=str(payload.email).lower(),
            full_name=payload.full_name,
            name=payload.full_name,
            password_hash=hash_password(payload.password),
            is_active=True,
        )
        session.add(user)
        try:
            session.flush()
        except IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email address or username is already registered.",
            ) from exc
        profile = _profile(user)
    return {"user": profile}


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request, response: Response) -> LoginResponse:
    _require_csrf_for_cookie(request)
    identity = payload.username_or_email.casefold()
    throttle_key = login_identity_hash(identity, _client_ip(request))

    with get_session() as session:
        if record_login_attempt(session, throttle_key):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts. Try again in 15 minutes.",
                headers={"Retry-After": "900"},
            )

        user = session.scalar(
            select(User).where(
                or_(
                    func.lower(User.username) == identity,
                    func.lower(User.email) == identity,
                ),
                User.password_hash.is_not(None),
            )
        )
        valid = (
            verify_password(payload.password, user.password_hash)
            if user is not None and user.password_hash
            else False
        )
        if user is None or not valid or not user.is_active:
            if user is None or not user.password_hash:
                verify_unknown_password(payload.password)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email/username or password.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        maybe_rehash_password(user, payload.password)
        user.last_login = utc_now()
        ttl = REMEMBER_ME_TTL if payload.remember_me else SESSION_TTL
        access_token = create_user_session_token(user, session=session, ttl_seconds=ttl)
        profile = _profile(user)
    set_auth_cookies(response, access_token, ttl)
    return LoginResponse(
        access_token=access_token,
        expires_in=ttl,
        user=profile,
    )


@router.post("/logout")
def logout(request: Request, response: Response) -> Dict[str, str]:
    _require_csrf_for_cookie(request)
    token = request.cookies.get(SESSION_COOKIE_NAME)
    authorization = request.headers.get("authorization", "")
    if not token and authorization.lower().startswith("bearer "):
        token = authorization.partition(" ")[2].strip()
    revoke_session_token(token)
    clear_auth_cookies(response)
    return {"status": "logged_out"}


@router.get("/me", response_model=AuthenticatedUserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return {"user": _profile(current_user)}


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest) -> Dict[str, str]:
    try:
        ensure_reset_email_configured()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Password reset email delivery is not configured.",
        ) from exc

    with get_session() as session:
        user = session.scalar(
            select(User).where(
                func.lower(User.email) == str(payload.email).lower(),
                User.password_hash.is_not(None),
                User.is_active.is_(True),
            )
        )
        if user is None:
            return {"message": GENERIC_RESET_MESSAGE}

        token = new_reset_token()
        reset = PasswordReset(
            user_id=user.id,
            token_hash=hash_reset_token(token),
            expires_at=datetime.now(timezone.utc) + PASSWORD_RESET_TTL,
        )
        session.add(reset)
        session.flush()
        reset_id = reset.id
        email = user.email
        if email is None:
            session.delete(reset)
            return {"message": GENERIC_RESET_MESSAGE}

    try:
        send_password_reset_email(email, token)
    except (OSError, RuntimeError, smtplib.SMTPException) as exc:
        with get_session() as session:
            reset = session.get(PasswordReset, reset_id)
            if reset is not None and reset.used_at is None:
                session.delete(reset)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to deliver password reset email.",
        ) from exc
    return {"message": GENERIC_RESET_MESSAGE}


@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest) -> Dict[str, str]:
    token_hash = hash_reset_token(payload.token)
    now = datetime.now(timezone.utc)
    with get_session() as session:
        claimed = session.execute(
            update(PasswordReset)
            .where(
                PasswordReset.token_hash == token_hash,
                PasswordReset.used_at.is_(None),
                PasswordReset.expires_at > now,
            )
            .values(used_at=now)
        )
        if claimed.rowcount != 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reset token is invalid, expired, or already used.",
            )
        reset = session.scalar(
            select(PasswordReset).where(
                PasswordReset.token_hash == token_hash,
            )
        )
        if reset is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reset token is invalid, expired, or already used.",
            )
        user = session.get(User, reset.user_id)
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reset token is invalid, expired, or already used.",
            )
        user.password_hash = hash_password(payload.password)
        user.updated_at = utc_now()
        session.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=utc_now())
        )
    return {"message": "Password reset successful. Please sign in with your new password."}
