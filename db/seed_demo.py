"""Seed script to populate a sample run with realistic smells, attempts, and metrics for demos."""

import os
import sys

# Ensure repository root is in sys.path when executed directly
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

try:
    from db.database import SessionLocal, init_db
    from db.models import RunStatus, Severity, SmellStatus, SmellType
    from db.crud import (
        add_attempt,
        add_smell,
        create_run,
        finish_run,
        get_run_summary,
        save_metrics,
        update_smell_status,
    )
except ImportError:
    from reporefine.db.database import SessionLocal, init_db
    from reporefine.db.models import RunStatus, Severity, SmellStatus, SmellType
    from reporefine.db.crud import (
        add_attempt,
        add_smell,
        create_run,
        finish_run,
        get_run_summary,
        save_metrics,
        update_smell_status,
    )


def seed_demo_data() -> int:
    """Insert demo refactoring data into reporefine.db and return run id."""
    print("Initializing RepoRefine database...")
    init_db()

    session = SessionLocal()
    try:
        print("Creating demo refactoring run...")
        run = create_run(
            session=session,
            repo_path="/workspace/sample-service",
            branch_name="refactor/cleanup-auth-and-orders",
            notes="Demo automated refactoring pass on legacy order and authentication modules.",
            baseline_tests_passed=True,
        )
        print(f"-> Created Run ID: {run.id}")

        # Smell 1: Duplicate Code in auth module
        smell1 = add_smell(
            session=session,
            run_id=run.id,
            file_path="services/auth_service.py",
            line_start=45,
            line_end=82,
            smell_type=SmellType.DUPLICATE_CODE,
            severity=Severity.HIGH,
            description="Duplicated password hashing and JWT token generation across login and register endpoints.",
        )
        print(f"-> Added Smell #{smell1.id}: {smell1.smell_type.value} in {smell1.file_path}")

        # Attempt 1 for Smell 1 (Failed tests)
        add_attempt(
            session=session,
            smell_id=smell1.id,
            attempt_number=1,
            original_code="def hash_password(pwd):\n    import hashlib\n    return hashlib.sha256(pwd.encode()).hexdigest()",
            new_code="def hash_password(pwd):\n    import argon2\n    return argon2.hash_password(pwd)",
            tests_passed=False,
            test_output="FAIL: test_hash_compat\nAssertionError: Hash algorithm mismatch with existing DB hashes.",
            accepted=False,
        )

        # Attempt 2 for Smell 1 (Passed & Accepted)
        add_attempt(
            session=session,
            smell_id=smell1.id,
            attempt_number=2,
            original_code="def hash_password(pwd):\n    import hashlib\n    return hashlib.sha256(pwd.encode()).hexdigest()",
            new_code="from core.security import unified_hasher\n\ndef hash_password(pwd):\n    return unified_hasher.hash(pwd)",
            tests_passed=True,
            test_output="SUCCESS: 14/14 tests passed in 0.38s",
            accepted=True,
        )
        update_smell_status(session, smell1.id, SmellStatus.REFACTORED)

        # Smell 2: Long Function in order controller
        smell2 = add_smell(
            session=session,
            run_id=run.id,
            file_path="controllers/order_controller.py",
            line_start=15,
            line_end=145,
            smell_type=SmellType.LONG_FUNCTION,
            severity=Severity.MEDIUM,
            description="process_checkout() function spans 130 lines handling validation, payment, inventory check, and receipt emails.",
        )
        print(f"-> Added Smell #{smell2.id}: {smell2.smell_type.value} in {smell2.file_path}")

        # Attempt 1 for Smell 2 (Passed & Accepted)
        add_attempt(
            session=session,
            smell_id=smell2.id,
            attempt_number=1,
            original_code="def process_checkout(cart):\n    # 130 lines of mixed concerns\n    ...",
            new_code="def process_checkout(cart):\n    validate_cart(cart)\n    charge_payment(cart)\n    update_inventory(cart)\n    send_receipt_email(cart)",
            tests_passed=True,
            test_output="SUCCESS: 28/28 tests passed in 1.12s",
            accepted=True,
        )
        update_smell_status(session, smell2.id, SmellStatus.REFACTORED)

        # Smell 3: Confusing Structure in parsing utility
        smell3 = add_smell(
            session=session,
            run_id=run.id,
            file_path="utils/date_parser.py",
            line_start=60,
            line_end=110,
            smell_type=SmellType.CONFUSING_STRUCTURE,
            severity=Severity.LOW,
            description="Deeply nested 5-level if/else hierarchy for timezone fallback detection.",
            status=SmellStatus.DETECTED,
        )
        print(f"-> Added Smell #{smell3.id}: {smell3.smell_type.value} in {smell3.file_path}")

        # Metrics
        save_metrics(
            session=session,
            run_id=run.id,
            avg_complexity_before=9.6,
            avg_complexity_after=4.2,
            duplicate_lines_before=84,
            duplicate_lines_after=10,
            long_functions_before=6,
            long_functions_after=1,
            tests_total=42,
            tests_passing=42,
        )
        print(f"-> Saved metrics for Run ID: {run.id}")

        # Finish Run
        finish_run(
            session=session,
            run_id=run.id,
            status=RunStatus.COMPLETED,
            notes="Refactoring completed: 2 smells refactored and accepted, 1 pending review.",
        )
        print(f"-> Marked Run ID {run.id} as COMPLETED")

        # Display summary
        summary = get_run_summary(session, run.id)
        print("\n" + "=" * 50)
        print("DEMO RUN SUMMARY")
        print("=" * 50)
        print(f"Run ID: {summary['run'].id} | Status: {summary['run'].status.value}")
        print(f"Repository: {summary['run'].repo_path} ({summary['run'].branch_name})")
        print(f"Smells by Type: {summary['smells_by_type']}")
        print(f"Smells by Status: {summary['smells_by_status']}")
        print(f"Accepted Attempts: {summary['accepted_attempts']}, Rejected: {summary['rejected_attempts']}")
        m = summary["metrics"]
        if m:
            print(f"Complexity: {m.avg_complexity_before} -> {m.avg_complexity_after}")
            print(f"Duplicate lines: {m.duplicate_lines_before} -> {m.duplicate_lines_after}")
            print(f"Tests passing: {m.tests_passing}/{m.tests_total}")
        print("=" * 50)

        return run.id
    finally:
        session.close()


if __name__ == "__main__":
    seed_demo_data()
