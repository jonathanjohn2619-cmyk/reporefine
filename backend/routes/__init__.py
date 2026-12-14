"""FastAPI route modules for RepoRefine."""

from .analysis import router as analysis_router
from .auth import router as auth_router
from .password_auth import router as password_auth_router
from .project_upload import router as project_upload_router
from .github import router as github_router
from .refactoring import router as refactoring_router
from .repository import router as repository_router
from .validation import router as validation_router

__all__ = [
    "analysis_router",
    "auth_router",
    "password_auth_router",
    "project_upload_router",
    "github_router",
    "refactoring_router",
    "repository_router",
    "validation_router",
]
