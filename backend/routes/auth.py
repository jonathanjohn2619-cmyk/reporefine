"""GitHub OAuth authentication routes."""

import os
from typing import Any, Dict
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import RedirectResponse

from backend.crud import upsert_github_user
from backend.database import get_session
from backend.models import User
from backend.services.auth_service import (
    SESSION_COOKIE_NAME,
    create_oauth_state,
    create_user_session_token,
    get_current_user,
    verify_oauth_state,
)
from backend.services.github_service import (
    build_github_authorize_url,
    exchange_code_for_token,
    fetch_github_user_profile,
)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.get(
    "/github/login",
    summary="Initiate GitHub OAuth login",
    description="Generates a CSRF-protected GitHub OAuth authorization URL (or redirects directly when redirect=true).",
)
def github_login(redirect: bool = Query(default=False, description="Redirect directly to GitHub OAuth")):
    state = create_oauth_state()
    auth_url = build_github_authorize_url(state=state)
    if redirect:
        return RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    return {
        "auth_url": auth_url,
        "state": state,
        "provider": "github",
    }


@router.get(
    "/github/callback",
    summary="Handle GitHub OAuth callback",
    description="Exchanges GitHub authorization code for an access token, creates/updates the user, and issues a session token.",
)
def github_callback(
    response: Response,
    code: str = Query(..., description="Authorization code from GitHub"),
    state: str = Query(..., description="CSRF state token from /api/auth/github/login"),
    mode: str = Query(default="auto", description="Set 'json' to force JSON response even if FRONTEND_URL is set"),
) -> Any:
    if not verify_oauth_state(state):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired OAuth state parameter.",
        )

    gh_token = exchange_code_for_token(code)
    profile = fetch_github_user_profile(gh_token)

    with get_session() as session:
        user = upsert_github_user(
            session=session,
            github_id=profile["github_id"],
            username=profile["username"],
            access_token=gh_token,
            name=profile.get("name"),
            email=profile.get("email"),
            avatar_url=profile.get("avatar_url"),
        )
        user_dict = user.to_dict()
        session_token = create_user_session_token(user)

    frontend_url = os.getenv("FRONTEND_URL", "").strip()
    if frontend_url and mode != "json":
        sep = "&" if "?" in frontend_url else "?"
        redirect_target = f"{frontend_url}{sep}{urlencode({'token': session_token})}"
        redir = RedirectResponse(url=redirect_target, status_code=status.HTTP_302_FOUND)
        redir.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session_token,
            httponly=True,
            samesite="lax",
            max_age=60 * 60 * 24 * 7,
        )
        return redir

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 7,
    )
    return {
        "access_token": session_token,
        "token_type": "bearer",
        "user": user_dict,
    }


@router.get(
    "/me",
    summary="Get currently authenticated user",
    description="Returns the profile of the authenticated GitHub user.",
)
def get_me(current_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    return {"user": current_user.to_dict()}


@router.post(
    "/logout",
    summary="Logout current user",
    description="Clears the authentication session cookie.",
)
def logout(response: Response) -> Dict[str, str]:
    response.delete_cookie(key=SESSION_COOKIE_NAME)
    return {"status": "logged_out", "message": "Session cleared."}
