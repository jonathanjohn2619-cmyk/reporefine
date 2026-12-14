"""Database engine, session factory, and initialization for RepoRefine."""

from contextlib import contextmanager
import os
import sqlite3
from typing import Generator, Optional

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

try:
    from .models import Base
except ImportError:
    from backend.models import Base

DEFAULT_DB_FILE = os.getenv("REPOREFINE_DB_FILE", "reporefine.db")
DEFAULT_DB_URL = os.getenv("REPOREFINE_DB_URL", f"sqlite:///{DEFAULT_DB_FILE}")


@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record) -> None:
    """Enforce SQLite foreign key constraints on every connection."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


def create_db_engine(db_url: str = DEFAULT_DB_URL, **kwargs) -> Engine:
    """Create a new SQLAlchemy engine configured for RepoRefine SQLite databases."""
    engine_kwargs = {
        "connect_args": {"check_same_thread": False},
        "echo": False,
    }
    engine_kwargs.update(kwargs)
    return create_engine(db_url, **engine_kwargs)


# Default engine and sessionmaker bound to sqlite:///reporefine.db
engine: Engine = create_db_engine(DEFAULT_DB_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, expire_on_commit=False, bind=engine)


def init_db(target_engine: Optional[Engine] = None) -> None:
    """Create application tables and apply additive, data-preserving SQLite migrations."""
    eng = target_engine if target_engine is not None else engine
    with eng.begin() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            ).fetchall()
        }
        if "source_files" in tables:
            source_columns = {
                row[1] for row in conn.execute(text("PRAGMA table_info(source_files)")).fetchall()
            }
            if "run_id" not in source_columns and {"file_id", "project_id"} <= source_columns:
                if "legacy_source_files" in tables:
                    raise RuntimeError(
                        "Both legacy and current source_files tables exist; refusing to overwrite legacy data."
                    )
                conn.execute(
                    text("ALTER TABLE source_files RENAME TO legacy_source_files")
                )

    Base.metadata.create_all(bind=eng)
    with eng.begin() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            ).fetchall()
        }
        if "users" in tables:
            user_columns = {
                row[1] for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()
            }
            if "access_token" in user_columns:
                conn.execute(
                    text(
                        "INSERT OR REPLACE INTO github_credentials (user_id, access_token) "
                        "SELECT id, access_token FROM users "
                        "WHERE access_token IS NOT NULL AND access_token != ''"
                    )
                )
                conn.execute(text("ALTER TABLE users DROP COLUMN access_token"))
                user_columns.remove("access_token")
            additions = {
                "full_name": "VARCHAR(255)",
                "password_hash": "VARCHAR(255)",
                "is_active": "BOOLEAN NOT NULL DEFAULT 1",
                "last_login": "DATETIME",
            }
            for column, definition in additions.items():
                if column not in user_columns:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {column} {definition}"))
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_local_username "
                    "ON users(lower(username)) WHERE password_hash IS NOT NULL"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_local_email "
                    "ON users(lower(email)) WHERE password_hash IS NOT NULL"
                )
            )

        # Older RepoRefine databases used a `projects` table instead of `runs`.
        # Keep legacy rows unowned rather than assigning or deleting user data.
        if "projects" in tables:
            project_columns = {
                row[1] for row in conn.execute(text("PRAGMA table_info(projects)")).fetchall()
            }
            if "user_id" not in project_columns:
                conn.execute(
                    text(
                        "ALTER TABLE projects ADD COLUMN user_id INTEGER "
                        "REFERENCES users(id) ON DELETE CASCADE"
                    )
                )
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS idx_projects_user_id ON projects(user_id)")
            )

        if "runs" in tables:
            run_columns = {
                row[1] for row in conn.execute(text("PRAGMA table_info(runs)")).fetchall()
            }
            if "user_id" not in run_columns:
                conn.execute(
                    text(
                        "ALTER TABLE runs ADD COLUMN user_id INTEGER "
                        "REFERENCES users(id) ON DELETE CASCADE"
                    )
                )

        if "source_files" in tables:
            source_columns = {
                row[1] for row in conn.execute(text("PRAGMA table_info(source_files)")).fetchall()
            }
            additions = {
                "language": "VARCHAR(50) NOT NULL DEFAULT 'python'",
                "source_code": "TEXT",
                "refactored_code": "TEXT",
                "validation_passed": "BOOLEAN",
            }
            for column, definition in additions.items():
                if column not in source_columns:
                    conn.execute(
                        text(f"ALTER TABLE source_files ADD COLUMN {column} {definition}")
                    )


def drop_db(target_engine: Optional[Engine] = None) -> None:
    """Drop all tables from the database (useful for test resets)."""
    eng = target_engine if target_engine is not None else engine
    Base.metadata.drop_all(bind=eng)


@contextmanager
def get_session(session_factory: Optional[sessionmaker[Session]] = None) -> Generator[Session, None, None]:
    """Provide a transactional scope around a series of operations."""
    factory = session_factory if session_factory is not None else SessionLocal
    session: Session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
