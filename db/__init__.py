"""Database package for RepoRefine."""

from .database import (
    DEFAULT_DB_URL,
    SessionLocal,
    create_db_engine,
    drop_db,
    engine,
    get_session,
    init_db,
)
from .models import (
    Attempt,
    Base,
    Metrics,
    Run,
    RunStatus,
    Severity,
    Smell,
    SmellStatus,
    SmellType,
)
from .crud import (
    add_attempt,
    add_smell,
    create_run,
    finish_run,
    get_run_summary,
    list_runs,
    save_metrics,
    update_smell_status,
)

__all__ = [
    "DEFAULT_DB_URL",
    "SessionLocal",
    "create_db_engine",
    "drop_db",
    "engine",
    "get_session",
    "init_db",
    "Base",
    "Run",
    "Smell",
    "Attempt",
    "Metrics",
    "RunStatus",
    "SmellType",
    "Severity",
    "SmellStatus",
    "create_run",
    "finish_run",
    "add_smell",
    "update_smell_status",
    "add_attempt",
    "save_metrics",
    "get_run_summary",
    "list_runs",
]
