"""
RepoRefine - SQLAlchemy 2.x Database Models
Defines all five core database tables and their one-to-many relationships
with cascade deletion and UTC timestamps.
"""

from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

# Safe import whether imported as a package (backend.database) or directly (database)
try:
    from backend.database import Base
except ImportError:
    from database import Base


def utc_now() -> datetime:
    """Helper function to return timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


# ===========================================================================
# 1. Project Model (projects table)
# ===========================================================================
class Project(Base):
    """
    Represents a code repository or project being refactored.
    Parent table for all source files in the project.
    """
    __tablename__ = "projects"

    project_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True, index=True
    )
    project_name: Mapped[str] = mapped_column(
        String(255), nullable=False, index=True
    )
    description: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(50), default="pending", nullable=False
    )  # e.g., pending, analysing, refactoring, validating, completed, failed
    error_message: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )
    repo_path: Mapped[Optional[str]] = mapped_column(
        String(1000), nullable=True
    )
    baseline_metrics: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )
    after_metrics: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    # One-to-many relationship: Project -> SourceFiles
    # Cascade deletion ensures deleting a project removes all of its source files
    source_files: Mapped[List["SourceFile"]] = relationship(
        "SourceFile",
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<Project(project_id={self.project_id}, project_name='{self.project_name}')>"


# ===========================================================================
# 2. SourceFile Model (source_files table)
# ===========================================================================
class SourceFile(Base):
    """
    Represents an individual source code file uploaded or ingested for refactoring.
    Belongs to a Project and contains multiple AnalysisResults.
    """
    __tablename__ = "source_files"

    file_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True, index=True
    )
    project_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("projects.project_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_name: Mapped[str] = mapped_column(
        String(255), nullable=False
    )
    file_path: Mapped[str] = mapped_column(
        String(1000), nullable=False
    )
    original_code: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    language: Mapped[str] = mapped_column(
        String(50), nullable=False
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    # Relationships
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="source_files",
    )
    analysis_results: Mapped[List["AnalysisResult"]] = relationship(
        "AnalysisResult",
        back_populates="source_file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<SourceFile(file_id={self.file_id}, file_name='{self.file_name}', language='{self.language}')>"


# ===========================================================================
# 3. AnalysisResult Model (analysis_results table)
# ===========================================================================
class AnalysisResult(Base):
    """
    Represents a code smell or issue detected during static analysis of a file.
    Belongs to a SourceFile and can trigger multiple RefactoringResults.
    """
    __tablename__ = "analysis_results"

    analysis_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True, index=True
    )
    file_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("source_files.file_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    smell_type: Mapped[str] = mapped_column(
        String(100), nullable=False
    )
    description: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    severity: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # e.g., low, medium, high, critical
    line_number: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True
    )
    end_line_number: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True
    )
    function_name: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    # Relationships
    source_file: Mapped["SourceFile"] = relationship(
        "SourceFile",
        back_populates="analysis_results",
    )
    refactoring_results: Mapped[List["RefactoringResult"]] = relationship(
        "RefactoringResult",
        back_populates="analysis_result",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<AnalysisResult(analysis_id={self.analysis_id}, "
            f"smell_type='{self.smell_type}', severity='{self.severity}')>"
        )


# ===========================================================================
# 4. RefactoringResult Model (refactoring_results table)
# ===========================================================================
class RefactoringResult(Base):
    """
    Represents an AI-generated refactoring attempt for a specific code smell.
    Belongs to an AnalysisResult and links to TestResults verifying the fix.
    """
    __tablename__ = "refactoring_results"

    refactor_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True, index=True
    )
    analysis_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("analysis_results.analysis_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    original_code: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    improved_code: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    explanation: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    ai_model: Mapped[str] = mapped_column(
        String(100), nullable=False
    )  # e.g., "gemini-2.0-flash"
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="pending"
    )  # e.g., pending, completed, failed
    attempt_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    # Relationships
    analysis_result: Mapped["AnalysisResult"] = relationship(
        "AnalysisResult",
        back_populates="refactoring_results",
    )
    test_results: Mapped[List["TestResult"]] = relationship(
        "TestResult",
        back_populates="refactoring_result",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<RefactoringResult(refactor_id={self.refactor_id}, "
            f"status='{self.status}', attempt={self.attempt_number})>"
        )


# ===========================================================================
# 5. TestResult Model (test_results table)
# ===========================================================================
class TestResult(Base):
    """
    Represents regression test results validating the refactored code.
    Belongs to a RefactoringResult.
    """
    __tablename__ = "test_results"
    __test__ = False  # Prevent pytest from treating this model as a test suite

    test_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True, index=True
    )
    refactor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("refactoring_results.refactor_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    total_tests: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    passed_tests: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    failed_tests: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    execution_time: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )  # in seconds
    status: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # e.g., passed, failed, error
    error_message: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )
    tested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    # Relationship
    refactoring_result: Mapped["RefactoringResult"] = relationship(
        "RefactoringResult",
        back_populates="test_results",
    )

    def __repr__(self) -> str:
        return (
            f"<TestResult(test_id={self.test_id}, "
            f"status='{self.status}', passed={self.passed_tests}/{self.total_tests})>"
        )