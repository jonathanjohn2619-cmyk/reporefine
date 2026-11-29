import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .database import init_db
from .api import router as projects_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="RepoRefine - Autonomous Code Refactoring Agent", lifespan=lifespan)
cors_origins = [
    "http://localhost",
    "https://localhost",
    "capacitor://localhost",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
cors_origins.extend(
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=os.getenv(
        "CORS_ORIGIN_REGEX",
        r"^https://[a-zA-Z0-9-]+\.vercel\.app$",
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(projects_router)


@app.get("/health", summary="Health check", tags=["System"])
def health():
    return {"status": "healthy", "service": "RepoRefine"}


@app.get("/api", summary="API information", tags=["System"])
def api_information():
    return {
        "name": "RepoRefine API",
        "version": "1.0.0",
        "status": "running",
        "documentation": "/docs",
        "endpoints": {
            "analyze": "POST /api/analyze",
            "refactor": "POST /api/refactor",
            "validate": "POST /api/validate",
            "languages": "GET /api/languages",
            "repository_analyze": "POST /api/repository/analyze",
            "repository_refactor": "POST /api/repository/refactor",
        },
    }


@app.get("/")
def root():
    return {
        "status": "RepoRefine API running",
        "endpoints": {
            "create_project": "POST /api/projects",
            "list_projects": "GET /api/projects",
            "project_status": "GET /api/projects/{id}/status",
            "project_history": "GET /api/projects/{id}",
            "download_zip": "GET /api/projects/{id}/download",
        }
    }