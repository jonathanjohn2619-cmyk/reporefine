"""CRUD helper functions for RepoRefine database operations."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Type, TypeVar, Union

from sqlalchemy import func, select
from sqlalchemy.orm import Session

try:
    from .models import (
        Attempt,
        GitHubCredential,
        Metrics,
        Project,
        Run,
        RunStatus,
        Severity,
        Smell,
        SmellStatus,
        SmellType,
        SourceFile,
        User,
    )
except ImportError:
    from backend.models import (
        Attempt,
        GitHubCredential,
        Metrics,
        Project,
        Run,
        RunStatus,
        Severity,
        Smell,
        SmellStatus,
        SmellType,
        SourceFile,
        User,
    )

TEnum = TypeVar("TEnum")


def _coerce_enum(val: Any, enum_cls: Type[TEnum]) -> TEnum:
    """Validate and coerce a value or string to the specified Enum type."""
    if isinstance(val, enum_cls):
        return val
    try:
        return enum_cls(val)  # type: ignore
    except (ValueError, KeyError):
        valid = [e.value for e in enum_cls]  # type: ignore
        raise ValueError(
            f"Invalid value '{val}' for {enum_cls.__name__}. Valid options are: {valid}"
        )


def upsert_github_user(
    session: Session,
    github_id: int,
    username: str,
    access_token: str,
    name: Optional[str] = None,
    email: Optional[str] = None,
    avatar_url: Optional[str] = None,
) -> User:
    """Create or update an authenticated GitHub user."""
    stmt = select(User).where(User.github_id == github_id)
    user = session.scalar(stmt)
    if user is None:
        user = User(
            github_id=github_id,
            username=username,
            name=name,
            email=email,
            avatar_url=avatar_url,
        )
        session.add(user)
    else:
        user.username = username
        user.name = name
        if email is not None:
            user.email = email
        user.avatar_url = avatar_url
        user.updated_at = datetime.now(timezone.utc)
    session.flush()
    credential = session.get(GitHubCredential, user.id)
    if credential is None:
        session.add(GitHubCredential(user_id=user.id, access_token=access_token))
    else:
        credential.access_token = access_token
        credential.updated_at = datetime.now(timezone.utc)
    session.commit()
    session.refresh(user)
    return user


def get_github_access_token(session: Session, user_id: int) -> Optional[str]:
    """Return a user's GitHub credential without putting it on the User model."""
    credential = session.get(GitHubCredential, user_id)
    return credential.access_token if credential is not None else None


def get_user_by_id(session: Session, user_id: int) -> Optional[User]:
    """Retrieve an authenticated user by internal ID."""
    return session.get(User, user_id)


def get_user_by_github_id(session: Session, github_id: int) -> Optional[User]:
    """Retrieve an authenticated user by GitHub ID."""
    return session.scalar(select(User).where(User.github_id == github_id))


def create_run(
    session: Session,
    repo_path: str,
    branch_name: str = "main",
    notes: Optional[str] = None,
    baseline_tests_passed: Optional[bool] = None,
    user_id: Optional[int] = None,
) -> Run:
    """Create a new refactoring run/project record with status 'running'."""
    run = Run(
        user_id=user_id,
        repo_path=repo_path,
        branch_name=branch_name,
        status=RunStatus.RUNNING,
        notes=notes,
        baseline_tests_passed=baseline_tests_passed,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def get_run(session: Session, run_id: int) -> Optional[Run]:
    """Retrieve a run by its ID."""
    return session.get(Run, run_id)


def update_run_status(
    session: Session,
    run_id: int,
    status: Union[RunStatus, str],
    notes: Optional[str] = None,
) -> Run:
    """Update the status/stage of a run (e.g. analysing, refactoring, validating)."""
    run = session.get(Run, run_id)
    if run is None:
        raise ValueError(f"Run with id {run_id} not found.")

    run.status = _coerce_enum(status, RunStatus)
    if notes is not None:
        run.notes = notes

    session.commit()
    session.refresh(run)
    return run


def finish_run(
    session: Session,
    run_id: int,
    status: Union[RunStatus, str],
    notes: Optional[str] = None,
    baseline_tests_passed: Optional[bool] = None,
    finished_at: Optional[datetime] = None,
) -> Run:
    """Mark a run as finished, setting its final status and timestamp."""
    run = session.get(Run, run_id)
    if run is None:
        raise ValueError(f"Run with id {run_id} not found.")

    validated_status = _coerce_enum(status, RunStatus)
    run.status = validated_status
    run.finished_at = finished_at or datetime.now(timezone.utc)

    if notes is not None:
        run.notes = notes
    if baseline_tests_passed is not None:
        run.baseline_tests_passed = baseline_tests_passed

    session.commit()
    session.refresh(run)
    return run


def add_source_file(
    session: Session,
    run_id: int,
    file_path: str,
    lines_of_code: int = 0,
    ast_parsed: bool = True,
    error_message: Optional[str] = None,
) -> SourceFile:
    """Save scanned source file metadata linked to a project/run."""
    run = session.get(Run, run_id)
    if run is None:
        raise ValueError(f"Run with id {run_id} not found.")

    source_file = SourceFile(
        run_id=run_id,
        file_path=file_path,
        lines_of_code=lines_of_code,
        ast_parsed=ast_parsed,
        error_message=error_message,
    )
    session.add(source_file)
    session.commit()
    session.refresh(source_file)
    return source_file


def get_source_files(session: Session, run_id: int) -> List[SourceFile]:
    """Retrieve all source files for a given run."""
    stmt = select(SourceFile).where(SourceFile.run_id == run_id).order_by(SourceFile.file_path)
    return list(session.scalars(stmt).all())


def add_smell(
    session: Session,
    run_id: int,
    file_path: str,
    line_start: int,
    line_end: int,
    smell_type: Union[SmellType, str],
    severity: Union[Severity, str],
    description: str,
    status: Union[SmellStatus, str] = SmellStatus.DETECTED,
    function_name: Optional[str] = None,
) -> Smell:
    """Add a detected code smell to a specific run."""
    run = session.get(Run, run_id)
    if run is None:
        raise ValueError(f"Run with id {run_id} not found.")

    v_smell_type = _coerce_enum(smell_type, SmellType)
    v_severity = _coerce_enum(severity, Severity)
    v_status = _coerce_enum(status, SmellStatus)

    smell = Smell(
        run_id=run_id,
        file_path=file_path,
        function_name=function_name,
        line_start=line_start,
        line_end=line_end,
        smell_type=v_smell_type,
        severity=v_severity,
        description=description,
        status=v_status,
    )
    session.add(smell)
    session.commit()
    session.refresh(smell)
    return smell


def get_smells_for_run(session: Session, run_id: int) -> List[Smell]:
    """Retrieve all smells detected in a run."""
    stmt = select(Smell).where(Smell.run_id == run_id).order_by(Smell.id)
    return list(session.scalars(stmt).all())


def update_smell_status(
    session: Session,
    smell_id: int,
    status: Union[SmellStatus, str],
) -> Smell:
    """Update the lifecycle status of a code smell."""
    smell = session.get(Smell, smell_id)
    if smell is None:
        raise ValueError(f"Smell with id {smell_id} not found.")

    v_status = _coerce_enum(status, SmellStatus)
    smell.status = v_status
    session.commit()
    session.refresh(smell)
    return smell


def add_attempt(
    session: Session,
    smell_id: int,
    attempt_number: int,
    original_code: str,
    new_code: str,
    tests_passed: bool,
    test_output: Optional[str] = None,
    accepted: bool = False,
) -> Attempt:
    """Record an agent refactoring attempt and its test results."""
    smell = session.get(Smell, smell_id)
    if smell is None:
        raise ValueError(f"Smell with id {smell_id} not found.")

    attempt = Attempt(
        smell_id=smell_id,
        attempt_number=attempt_number,
        original_code=original_code,
        new_code=new_code,
        tests_passed=tests_passed,
        test_output=test_output,
        accepted=accepted,
    )
    session.add(attempt)
    session.commit()
    session.refresh(attempt)
    return attempt


def save_metrics(
    session: Session,
    run_id: int,
    avg_complexity_before: float,
    avg_complexity_after: float = 0.0,
    duplicate_lines_before: int = 0,
    duplicate_lines_after: int = 0,
    long_functions_before: int = 0,
    long_functions_after: int = 0,
    tests_total: int = 0,
    tests_passing: int = 0,
) -> Metrics:
    """Save or update aggregated run metrics."""
    run = session.get(Run, run_id)
    if run is None:
        raise ValueError(f"Run with id {run_id} not found.")

    metrics = session.query(Metrics).filter(Metrics.run_id == run_id).first()
    if metrics is None:
        metrics = Metrics(
            run_id=run_id,
            avg_complexity_before=avg_complexity_before,
            avg_complexity_after=avg_complexity_after,
            duplicate_lines_before=duplicate_lines_before,
            duplicate_lines_after=duplicate_lines_after,
            long_functions_before=long_functions_before,
            long_functions_after=long_functions_after,
            tests_total=tests_total,
            tests_passing=tests_passing,
        )
        session.add(metrics)
    else:
        metrics.avg_complexity_before = avg_complexity_before
        metrics.avg_complexity_after = avg_complexity_after
        metrics.duplicate_lines_before = duplicate_lines_before
        metrics.duplicate_lines_after = duplicate_lines_after
        metrics.long_functions_before = long_functions_before
        metrics.long_functions_after = long_functions_after
        metrics.tests_total = tests_total
        metrics.tests_passing = tests_passing

    session.commit()
    session.refresh(metrics)
    return metrics


def update_after_metrics(
    session: Session,
    run_id: int,
    avg_complexity_after: float,
    duplicate_lines_after: int,
    long_functions_after: int,
    tests_total: Optional[int] = None,
    tests_passing: Optional[int] = None,
) -> Metrics:
    """Update after-refactoring metrics on an existing metrics record."""
    metrics = session.query(Metrics).filter(Metrics.run_id == run_id).first()
    if metrics is None:
        raise ValueError(f"Metrics record for run {run_id} not found.")

    metrics.avg_complexity_after = avg_complexity_after
    metrics.duplicate_lines_after = duplicate_lines_after
    metrics.long_functions_after = long_functions_after
    if tests_total is not None:
        metrics.tests_total = tests_total
    if tests_passing is not None:
        metrics.tests_passing = tests_passing

    session.commit()
    session.refresh(metrics)
    return metrics


def get_run_summary(session: Session, run_id: int) -> Dict[str, Any]:
    """Return a comprehensive summary of a run, smells, attempts, and metrics."""
    run = session.get(Run, run_id)
    if run is None:
        raise ValueError(f"Run with id {run_id} not found.")

    # 1. Smells count by smell_type
    type_rows = (
        session.query(Smell.smell_type, func.count(Smell.id))
        .filter(Smell.run_id == run_id)
        .group_by(Smell.smell_type)
        .all()
    )
    smells_by_type = {t.value: 0 for t in SmellType}
    for st, count in type_rows:
        key = st.value if isinstance(st, SmellType) else str(st)
        smells_by_type[key] = count

    # 2. Smells count by status
    status_rows = (
        session.query(Smell.status, func.count(Smell.id))
        .filter(Smell.run_id == run_id)
        .group_by(Smell.status)
        .all()
    )
    smells_by_status = {s.value: 0 for s in SmellStatus}
    for ss, count in status_rows:
        key = ss.value if isinstance(ss, SmellStatus) else str(ss)
        smells_by_status[key] = count

    # 3. Accepted vs rejected attempts count
    attempt_rows = (
        session.query(Attempt.accepted, func.count(Attempt.id))
        .join(Smell, Attempt.smell_id == Smell.id)
        .filter(Smell.run_id == run_id)
        .group_by(Attempt.accepted)
        .all()
    )
    accepted_attempts = 0
    rejected_attempts = 0
    for is_accepted, count in attempt_rows:
        if is_accepted:
            accepted_attempts = count
        else:
            rejected_attempts = count

    # 4. Metrics
    metrics = session.query(Metrics).filter(Metrics.run_id == run_id).first()

    return {
        "run": run,
        "smells_by_type": smells_by_type,
        "smells_by_status": smells_by_status,
        "accepted_attempts": accepted_attempts,
        "rejected_attempts": rejected_attempts,
        "attempts": {
            "accepted": accepted_attempts,
            "rejected": rejected_attempts,
            "total": accepted_attempts + rejected_attempts,
        },
        "metrics": metrics,
    }


def list_runs(
    session: Session,
    user_id: Optional[int] = None,
    only_unowned: bool = False,
) -> List[Run]:
    """Retrieve refactoring runs ordered newest first, optionally scoped by user_id."""
    stmt = select(Run)
    if user_id is not None:
        stmt = stmt.where(Run.user_id == user_id)
    elif only_unowned:
        stmt = stmt.where(Run.user_id.is_(None))
    stmt = stmt.order_by(Run.started_at.desc(), Run.id.desc())
    return list(session.scalars(stmt).all())
