"""
RepoRefine - Database Configuration & Session Management
SQLAlchemy 2.x configuration for SQLite with foreign key enforcement and environment support.
"""

import os
import sqlite3
from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# ---------------------------------------------------------------------------
# Database URL & Path Configuration
# ---------------------------------------------------------------------------
# Resolve the default database path to 'reporefine.db' inside the backend folder
BACKEND_DIR = Path(__file__).resolve().parent
DEFAULT_DB_FILE = BACKEND_DIR / "reporefine.db"
DEFAULT_DATABASE_URL = f"sqlite:///{DEFAULT_DB_FILE.as_posix()}"

# Allow overriding via environment variable (e.g. for testing or production deployment)
DATABASE_URL = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)

# SQLite-specific connection arguments (needed for multithreading in FastAPI)
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

# ---------------------------------------------------------------------------
# Engine Creation
# ---------------------------------------------------------------------------
engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    echo=False,  # Set to True or export SQLALCHEMY_ECHO=1 for SQL query debugging
)


# ---------------------------------------------------------------------------
# SQLite Foreign Key Enforcement
# ---------------------------------------------------------------------------
# By default, SQLite disables foreign key constraint checks.
# This listener ensures PRAGMA foreign_keys = ON is executed on every new connection.
@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


# ---------------------------------------------------------------------------
# Declarative Base
# ---------------------------------------------------------------------------
class Base(DeclarativeBase):
    """
    Base class for all SQLAlchemy 2.x declarative models in RepoRefine.
    """
    pass


# ---------------------------------------------------------------------------
# Session Factory
# ---------------------------------------------------------------------------
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


# ---------------------------------------------------------------------------
# Database Session Dependency (Reusable for FastAPI / scripts)
# ---------------------------------------------------------------------------
def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency and context generator that yields a database session.
    Guarantees session cleanup (closing) after request completion.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Schema Initialization Helper
# ---------------------------------------------------------------------------
def init_db() -> None:
    """
    Initializes all database tables registered under Base.metadata.
    Safe to call multiple times (creates tables only if they do not exist).
    Also ensures newly added columns exist in existing SQLite databases.
    """
    try:
        from backend import models  # noqa: F401
    except ImportError:
        import models  # noqa: F401

    Base.metadata.create_all(bind=engine)

    # Perform lightweight schema migrations for columns added after initial release.
    with engine.begin() as conn:
        project_columns = {
            column["name"] for column in inspect(conn).get_columns("projects")
        }
        project_migrations = {
            "status": "VARCHAR(50) DEFAULT 'pending'",
            "repo_path": "VARCHAR(1000)",
            "baseline_metrics": "TEXT",
            "after_metrics": "TEXT",
            "error_message": "TEXT",
        }
        for column_name, column_type in project_migrations.items():
            if column_name not in project_columns:
                conn.execute(
                    text(
                        f"ALTER TABLE projects ADD COLUMN "
                        f"{column_name} {column_type}"
                    )
                )

        analysis_columns = {
            column["name"] for column in inspect(conn).get_columns("analysis_results")
        }
        if "end_line_number" not in analysis_columns:
            conn.execute(
                text(
                    "ALTER TABLE analysis_results "
                    "ADD COLUMN end_line_number INTEGER"
                )
            )


if __name__ == "__main__":
    print(f"Connecting to database: {DATABASE_URL}")
    init_db()
    print("Database tables created successfully!")