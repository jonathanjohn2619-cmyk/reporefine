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
    """Create all tables in the database and apply lightweight column migrations."""
    eng = target_engine if target_engine is not None else engine
    Base.metadata.create_all(bind=eng)
    # Ensure user_id column exists on pre-existing SQLite runs tables
    with eng.begin() as conn:
        cols = [row[1] for row in conn.execute(text("PRAGMA table_info(runs)")).fetchall()]
        if cols and "user_id" not in cols:
            conn.execute(text("ALTER TABLE runs ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE"))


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
