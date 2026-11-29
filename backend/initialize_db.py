"""
RepoRefine - Database Initializer
Creates and verifies all five SQLite database tables without overwriting existing data.
"""

import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Path Setup (Supports running from repo root or backend folder)
# ---------------------------------------------------------------------------
CURRENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CURRENT_DIR.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(CURRENT_DIR))

# ---------------------------------------------------------------------------
# 1 & 2. Imports: Database Engine, Base, and Models
# ---------------------------------------------------------------------------
try:
    from backend.database import Base, engine, DATABASE_URL, DEFAULT_DB_FILE
    from backend.models import (
        Project,
        SourceFile,
        AnalysisResult,
        RefactoringResult,
        TestResult,
    )
except ImportError:
    from database import Base, engine, DATABASE_URL, DEFAULT_DB_FILE
    from models import (
        Project,
        SourceFile,
        AnalysisResult,
        RefactoringResult,
        TestResult,
    )

from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError


def initialize_database() -> None:
    """
    Initializes the RepoRefine database:
    - Verifies the database path.
    - Preserves existing data (does not drop or overwrite).
    - Creates any missing tables defined in models.py.
    - Prints database path and registered tables.
    """
    print("=" * 65)
    print("  RepoRefine - Autonomous Code Refactoring Agent")
    print("  Database Initialization")
    print("=" * 65)

    # 5. Determine and display database location
    db_file_path = DEFAULT_DB_FILE.resolve()
    print(f"\n[+] Database URL:      {DATABASE_URL}")
    print(f"[+] Database file:     {db_file_path}")

    # 7. Check if database file already exists (do not delete or overwrite)
    if db_file_path.exists():
        print("[i] Existing database file detected. Existing records will be preserved.")
    else:
        print("[i] New database file will be created.")

    # 6. Proper error handling
    try:
        print("\n[+] Creating tables from registered models...")
        # 3. Create tables using Base.metadata.create_all() (only creates missing tables)
        Base.metadata.create_all(bind=engine)

        # Inspect verified tables
        inspector = inspect(engine)
        created_tables = inspector.get_table_names()

        # 4. Success message & summary
        print("\n[✓] Database initialization completed successfully!")
        print(f"[✓] Active tables ({len(created_tables)}):")
        for table in sorted(created_tables):
            print(f"    - {table}")

        print("\n" + "=" * 65)
        print("  Database is ready for RepoRefine operations!")
        print("=" * 65)

    except SQLAlchemyError as err:
        print(f"\n[✗] Database Error: Failed to initialize database: {err}", file=sys.stderr)
        sys.exit(1)
    except Exception as err:
        print(f"\n[✗] Unexpected Error during database initialization: {err}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    initialize_database()
