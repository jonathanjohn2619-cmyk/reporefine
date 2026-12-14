"""SQLAlchemy 2.0 declarative models for RepoRefine."""

from datetime import datetime, timezone
import enum
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SQLEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy declarative models."""
    pass


class RunStatus(str, enum.Enum):
    """Status/stage of an autonomous refactoring run."""
    RUNNING = "running"
    ANALYSING = "analysing"
    REFACTORING = "refactoring"
    VALIDATING = "validating"
    COMPLETED = "completed"
    FAILED = "failed"


class SmellType(str, enum.Enum):
    """Category of code smell detected by AST analysis."""
    DUPLICATE_CODE = "duplicate_code"
    LONG_FUNCTION = "long_function"
    CONFUSING_STRUCTURE = "confusing_structure"
    HIGH_COMPLEXITY = "high_complexity"
    TOO_MANY_PARAMETERS = "too_many_parameters"
    DEEP_NESTING = "deep_nesting"


class Severity(str, enum.Enum):
    """Severity level of a detected code smell."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class SmellStatus(str, enum.Enum):
    """Lifecycle status of a detected code smell."""
    DETECTED = "detected"
    REFACTORED = "refactored"
    REJECTED = "rejected"
    SKIPPED = "skipped"


def utc_now() -> datetime:
    """Return current UTC datetime with timezone awareness."""
    return datetime.now(timezone.utc)


class User(Base):
    """Represents a RepoRefine account, authenticated locally or with GitHub."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    github_id: Mapped[Optional[int]] = mapped_column(Integer, unique=True, nullable=True, index=True)
    username: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    avatar_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    password_hash: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    last_login: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    runs: Mapped[List["Run"]] = relationship(
        "Run",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def to_dict(self) -> Dict[str, Any]:
        """Return the public user profile without credential data."""
        return {
            "id": self.id,
            "github_id": self.github_id,
            "username": self.username,
            "name": self.full_name or self.name,
            "full_name": self.full_name or self.name,
            "email": self.email,
            "avatar_url": self.avatar_url,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "last_login": self.last_login.isoformat() if self.last_login else None,
        }


class GitHubCredential(Base):
    """Keep the GitHub OAuth credential separate from the user profile."""

    __tablename__ = "github_credentials"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    access_token: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class AuthSession(Base):
    """Persist only a hash of each JWT identifier for revocation."""

    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    jti_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )


class PasswordReset(Base):
    """Single-use, time-limited password reset challenge."""

    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )


class LoginAttempt(Base):
    """Database-backed login throttling without storing submitted credentials."""

    __tablename__ = "auth_login_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    identity_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False, index=True
    )


class Run(Base):
    """Represents a single execution run/project of RepoRefine on a repository."""

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    repo_path: Mapped[str] = mapped_column(String(500), nullable=False)
    branch_name: Mapped[str] = mapped_column(String(255), default="main", nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        index=True,
    )
    finished_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    status: Mapped[RunStatus] = mapped_column(
        SQLEnum(RunStatus, native_enum=False, validate_strings=True),
        default=RunStatus.RUNNING,
        nullable=False,
        index=True,
    )
    baseline_tests_passed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Relationships
    user: Mapped[Optional["User"]] = relationship("User", back_populates="runs")
    source_files: Mapped[List["SourceFile"]] = relationship(
        "SourceFile",
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SourceFile.id",
    )
    smells: Mapped[List["Smell"]] = relationship(
        "Smell",
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Smell.id",
    )
    metrics: Mapped[Optional["Metrics"]] = relationship(
        "Metrics",
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )

    __table_args__ = (
        Index("idx_runs_started_status", "started_at", "status"),
    )

    def __repr__(self) -> str:
        return (
            f"<Run(id={self.id}, repo='{self.repo_path}', branch='{self.branch_name}', "
            f"status='{self.status.value if isinstance(self.status, RunStatus) else self.status}')>"
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert model instance to a dictionary representation."""
        return {
            "id": self.id,
            "user_id": self.user_id,
            "repo_path": self.repo_path,
            "branch_name": self.branch_name,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "status": self.status.value if isinstance(self.status, RunStatus) else self.status,
            "baseline_tests_passed": self.baseline_tests_passed,
            "notes": self.notes,
        }


# Alias Run as Project for API consistency
Project = Run


class SourceFile(Base):
    """Source snapshot and static-analysis result for a repository file."""

    __tablename__ = "source_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    language: Mapped[str] = mapped_column(
        String(50), default="python", server_default="python", nullable=False
    )
    source_code: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    refactored_code: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    validation_passed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    lines_of_code: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ast_parsed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    # Relationship
    run: Mapped["Run"] = relationship("Run", back_populates="source_files")

    __table_args__ = (
        Index("idx_source_files_run_path", "run_id", "file_path"),
    )

    def __repr__(self) -> str:
        return f"<SourceFile(id={self.id}, run_id={self.run_id}, path='{self.file_path}')>"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "file_path": self.file_path,
            "language": self.language,
            "source_code": self.source_code,
            "refactored_code": self.refactored_code,
            "validation_passed": self.validation_passed,
            "lines_of_code": self.lines_of_code,
            "ast_parsed": self.ast_parsed,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Smell(Base):
    """Represents a code smell detected in a file during a run."""

    __tablename__ = "smells"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    function_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    line_start: Mapped[int] = mapped_column(Integer, nullable=False)
    line_end: Mapped[int] = mapped_column(Integer, nullable=False)
    smell_type: Mapped[SmellType] = mapped_column(
        SQLEnum(SmellType, native_enum=False, validate_strings=True),
        nullable=False,
        index=True,
    )
    severity: Mapped[Severity] = mapped_column(
        SQLEnum(Severity, native_enum=False, validate_strings=True),
        nullable=False,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[SmellStatus] = mapped_column(
        SQLEnum(SmellStatus, native_enum=False, validate_strings=True),
        default=SmellStatus.DETECTED,
        nullable=False,
        index=True,
    )

    # Relationships
    run: Mapped["Run"] = relationship("Run", back_populates="smells")
    attempts: Mapped[List["Attempt"]] = relationship(
        "Attempt",
        back_populates="smell",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Attempt.attempt_number",
    )

    __table_args__ = (
        Index("idx_smells_run_type", "run_id", "smell_type"),
        Index("idx_smells_run_status", "run_id", "status"),
    )

    def __repr__(self) -> str:
        stype = self.smell_type.value if isinstance(self.smell_type, SmellType) else self.smell_type
        status = self.status.value if isinstance(self.status, SmellStatus) else self.status
        return (
            f"<Smell(id={self.id}, run_id={self.run_id}, file='{self.file_path}', "
            f"func='{self.function_name}', type='{stype}', status='{status}')>"
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert model instance to a dictionary representation."""
        return {
            "id": self.id,
            "run_id": self.run_id,
            "file_path": self.file_path,
            "function_name": self.function_name,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "smell_type": self.smell_type.value if isinstance(self.smell_type, SmellType) else self.smell_type,
            "severity": self.severity.value if isinstance(self.severity, Severity) else self.severity,
            "description": self.description,
            "status": self.status.value if isinstance(self.status, SmellStatus) else self.status,
        }


class Attempt(Base):
    """Represents an agent refactoring attempt for a specific code smell."""

    __tablename__ = "attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    smell_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("smells.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_code: Mapped[str] = mapped_column(Text, nullable=False)
    new_code: Mapped[str] = mapped_column(Text, nullable=False)
    tests_passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    test_output: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    accepted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    # Relationships
    smell: Mapped["Smell"] = relationship("Smell", back_populates="attempts")

    __table_args__ = (
        Index("idx_attempts_smell_attempt_num", "smell_id", "attempt_number"),
        Index("idx_attempts_smell_accepted", "smell_id", "accepted"),
    )

    def __repr__(self) -> str:
        return (
            f"<Attempt(id={self.id}, smell_id={self.smell_id}, attempt={self.attempt_number}, "
            f"tests_passed={self.tests_passed}, accepted={self.accepted})>"
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert model instance to a dictionary representation."""
        return {
            "id": self.id,
            "smell_id": self.smell_id,
            "attempt_number": self.attempt_number,
            "original_code": self.original_code,
            "new_code": self.new_code,
            "tests_passed": self.tests_passed,
            "test_output": self.test_output,
            "accepted": self.accepted,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Metrics(Base):
    """Aggregated complexity, smell, and test metrics for a refactoring run."""

    __tablename__ = "metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("runs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    avg_complexity_before: Mapped[float] = mapped_column(Float, nullable=False)
    avg_complexity_after: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    duplicate_lines_before: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_lines_after: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    long_functions_before: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    long_functions_after: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tests_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tests_passing: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Relationships
    run: Mapped["Run"] = relationship("Run", back_populates="metrics")

    def __repr__(self) -> str:
        return (
            f"<Metrics(id={self.id}, run_id={self.run_id}, "
            f"complexity={self.avg_complexity_before:.1f}->{self.avg_complexity_after:.1f})>"
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert model instance to a dictionary representation."""
        return {
            "id": self.id,
            "run_id": self.run_id,
            "avg_complexity_before": self.avg_complexity_before,
            "avg_complexity_after": self.avg_complexity_after,
            "duplicate_lines_before": self.duplicate_lines_before,
            "duplicate_lines_after": self.duplicate_lines_after,
            "long_functions_before": self.long_functions_before,
            "long_functions_after": self.long_functions_after,
            "tests_total": self.tests_total,
            "tests_passing": self.tests_passing,
        }
