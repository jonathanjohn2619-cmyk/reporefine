"""ASGI entrypoint alias exposing the FastAPI app from backend.api."""

from backend.api import app

__all__ = ["app"]
