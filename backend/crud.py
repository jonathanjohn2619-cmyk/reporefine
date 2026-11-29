"""
RepoRefine - Database CRUD Operations
Reusable functions for managing Projects, Source Files, Code Smell Analyses,
AI Refactoring Attempts, and Automated Test Results using SQLAlchemy 2.x.
"""

from typing import List, Optional
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

# Safe import whether backend is imported as a package or directly
try:
    from backend.models import (
        Project,
        SourceFile,
        AnalysisResult,
        RefactoringResult,
        TestResult,
    )
except ImportError:
    from models import (
        Project,
        SourceFile,
        AnalysisResult,
        RefactoringResult,
        TestResult,
    )


# ===========================================================================
# 1. Project Operations
# ===========================================================================

def create_project(
    db: Session,
    project_name: str,
    description: Optional[str] = None,
    status: str = "pending",
    repo_path: Optional[str] = None,
    baseline_metrics: Optional[str] = None,
    after_metrics: Optional[str] = None,
) -> Project:
    """
    1. Create a new project record.
    """
    try:
        project = Project(
            project_name=project_name.strip(),
            description=description.strip() if description else None,
            status=status.strip().lower(),
            repo_path=repo_path.strip() if repo_path else None,
            baseline_metrics=baseline_metrics,
            after_metrics=after_metrics,
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        return project
    except SQLAlchemyError as err:
        db.rollback()
        raise err


def get_projects(
    db: Session,
    skip: int = 0,
    limit: int = 100
) -> List[Project]:
    """
    2. Retrieve all projects with pagination support.
    """
    stmt = select(Project).order_by(Project.project_id.desc()).offset(skip).limit(limit)
    return list(db.execute(stmt).scalars().all())


def get_project_by_id(
    db: Session,
    project_id: int
) -> Optional[Project]:
    """
    3. Retrieve a single project using its primary key (project_id).
    Returns None if not found.
    """
    stmt = select(Project).where(Project.project_id == project_id)
    return db.execute(stmt).scalar_one_or_none()


def update_project(
    db: Session,
    project_id: int,
    project_name: Optional[str] = None,
    description: Optional[str] = None,
    status: Optional[str] = None,
    repo_path: Optional[str] = None,
    baseline_metrics: Optional[str] = None,
    after_metrics: Optional[str] = None,
    error_message: Optional[str] = None,
) -> Optional[Project]:
    """
    4. Update project details, metrics, and the most recent pipeline error.
    Returns None if the project does not exist.
    """
    project = get_project_by_id(db, project_id)
    if not project:
        return None

    try:
        if project_name is not None:
            project.project_name = project_name.strip()
        if description is not None:
            project.description = description.strip()
        if status is not None:
            project.status = status.strip().lower()
        if repo_path is not None:
            project.repo_path = repo_path.strip()
        if baseline_metrics is not None:
            project.baseline_metrics = baseline_metrics
        if after_metrics is not None:
            project.after_metrics = after_metrics
        if error_message is not None:
            project.error_message = error_message.strip() or None

        db.commit()
        db.refresh(project)
        return project
    except SQLAlchemyError as err:
        db.rollback()
        raise err


def delete_project(
    db: Session,
    project_id: int
) -> bool:
    """
    5. Delete a project by its ID.
    Cascade deletion automatically removes all associated source files,
    analyses, refactorings, and test results.
    Returns True if deleted, False if project was not found.
    """
    project = get_project_by_id(db, project_id)
    if not project:
        return False

    try:
        db.delete(project)
        db.commit()
        return True
    except SQLAlchemyError as err:
        db.rollback()
        raise err


# ===========================================================================
# 2. Source File Operations
# ===========================================================================

def add_source_file(
    db: Session,
    project_id: int,
    file_name: str,
    file_path: str,
    original_code: str,
    language: str
) -> SourceFile:
    """
    6. Add a source file to an existing project.
    Validates that the project exists before insertion.
    """
    project = get_project_by_id(db, project_id)
    if not project:
        raise ValueError(f"Cannot add file: Project with id {project_id} does not exist.")

    try:
        source_file = SourceFile(
            project_id=project_id,
            file_name=file_name.strip(),
            file_path=file_path.strip(),
            original_code=original_code,
            language=language.strip().lower(),
        )
        db.add(source_file)
        db.commit()
        db.refresh(source_file)
        return source_file
    except SQLAlchemyError as err:
        db.rollback()
        raise err


def get_source_file_by_id(
    db: Session,
    file_id: int
) -> Optional[SourceFile]:
    """
    Retrieve a single source file by its primary key (file_id).
    """
    stmt = select(SourceFile).where(SourceFile.file_id == file_id)
    return db.execute(stmt).scalar_one_or_none()


def get_files_by_project_id(
    db: Session,
    project_id: int
) -> List[SourceFile]:
    """
    7. Retrieve all source files belonging to a specific project.
    """
    stmt = (
        select(SourceFile)
        .where(SourceFile.project_id == project_id)
        .order_by(SourceFile.file_id.asc())
    )
    return list(db.execute(stmt).scalars().all())


# ===========================================================================
# 3. Code Smell Analysis Operations
# ===========================================================================

def save_analysis_result(
    db: Session,
    file_id: int,
    smell_type: str,
    description: str,
    severity: str,
    line_number: Optional[int] = None,
    function_name: Optional[str] = None,
    end_line_number: Optional[int] = None,
) -> AnalysisResult:
    """
    8. Save a code smell analysis finding for a source file.
    Validates that the source file exists before insertion.
    """
    source_file = get_source_file_by_id(db, file_id)
    if not source_file:
        raise ValueError(f"Cannot save analysis: SourceFile with id {file_id} does not exist.")

    try:
        analysis = AnalysisResult(
            file_id=file_id,
            smell_type=smell_type.strip(),
            description=description.strip(),
            severity=severity.strip().lower(),
            line_number=line_number,
            end_line_number=end_line_number,
            function_name=function_name.strip() if function_name else None,
        )
        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        return analysis
    except SQLAlchemyError as err:
        db.rollback()
        raise err


def save_analysis_results_batch(
    db: Session,
    file_id: int,
    findings: List[dict]
) -> List[AnalysisResult]:
    """
    Batch helper: Save multiple code smell analysis findings for a source file.
    Validates that the source file exists and commits all findings in a single transaction.
    """
    source_file = get_source_file_by_id(db, file_id)
    if not source_file:
        raise ValueError(f"Cannot save analyses: SourceFile with id {file_id} does not exist.")

    results: List[AnalysisResult] = []
    try:
        for item in findings:
            analysis = AnalysisResult(
                file_id=file_id,
                smell_type=item["smell_type"].strip(),
                description=item["description"].strip(),
                severity=item["severity"].strip().lower(),
                line_number=item.get("line_number"),
                end_line_number=item.get("end_line_number"),
                function_name=item.get("function_name"),
            )
            db.add(analysis)
            results.append(analysis)

        db.commit()
        for res in results:
            db.refresh(res)
        return results
    except SQLAlchemyError as err:
        db.rollback()
        raise err


def get_analysis_result_by_id(
    db: Session,
    analysis_id: int
) -> Optional[AnalysisResult]:
    """
    Retrieve a single analysis finding by its primary key (analysis_id).
    """
    stmt = select(AnalysisResult).where(AnalysisResult.analysis_id == analysis_id)
    return db.execute(stmt).scalar_one_or_none()


def get_analysis_results_by_file_id(
    db: Session,
    file_id: int
) -> List[AnalysisResult]:
    """
    9. Retrieve all code smell analysis results for a specific source file.
    """
    stmt = (
        select(AnalysisResult)
        .where(AnalysisResult.file_id == file_id)
        .order_by(AnalysisResult.analysis_id.asc())
    )
    return list(db.execute(stmt).scalars().all())


# ===========================================================================
# 4. AI Refactoring Operations
# ===========================================================================

def save_refactoring_result(
    db: Session,
    analysis_id: int,
    original_code: str,
    improved_code: str,
    explanation: str,
    ai_model: str,
    status: str = "pending",
    attempt_number: int = 1
) -> RefactoringResult:
    """
    10. Save an AI refactoring attempt for an identified code smell.
    Validates that the AnalysisResult exists before insertion.
    """
    analysis = get_analysis_result_by_id(db, analysis_id)
    if not analysis:
        raise ValueError(
            f"Cannot save refactoring: AnalysisResult with id {analysis_id} does not exist."
        )

    try:
        refactoring = RefactoringResult(
            analysis_id=analysis_id,
            original_code=original_code,
            improved_code=improved_code,
            explanation=explanation.strip(),
            ai_model=ai_model.strip(),
            status=status.strip().lower(),
            attempt_number=attempt_number,
        )
        db.add(refactoring)
        db.commit()
        db.refresh(refactoring)
        return refactoring
    except SQLAlchemyError as err:
        db.rollback()
        raise err


def get_refactoring_by_id(
    db: Session,
    refactor_id: int
) -> Optional[RefactoringResult]:
    """
    Retrieve a single refactoring result by its primary key (refactor_id).
    """
    stmt = select(RefactoringResult).where(RefactoringResult.refactor_id == refactor_id)
    return db.execute(stmt).scalar_one_or_none()


def get_refactoring_history(
    db: Session,
    analysis_id: int
) -> List[RefactoringResult]:
    """
    11. Retrieve all refactoring attempts for a specific code smell analysis finding.
    Ordered by attempt_number ascending.
    """
    stmt = (
        select(RefactoringResult)
        .where(RefactoringResult.analysis_id == analysis_id)
        .order_by(RefactoringResult.attempt_number.asc())
    )
    return list(db.execute(stmt).scalars().all())


# ===========================================================================
# 5. Automated Testing Operations
# ===========================================================================

def save_test_result(
    db: Session,
    refactor_id: int,
    total_tests: int,
    passed_tests: int,
    failed_tests: int,
    execution_time: float,
    status: str,
    error_message: Optional[str] = None
) -> TestResult:
    """
    12. Save automated regression testing results for a refactored code attempt.
    Validates that the RefactoringResult exists before insertion.
    """
    refactoring = get_refactoring_by_id(db, refactor_id)
    if not refactoring:
        raise ValueError(
            f"Cannot save test result: RefactoringResult with id {refactor_id} does not exist."
        )

    try:
        test_result = TestResult(
            refactor_id=refactor_id,
            total_tests=total_tests,
            passed_tests=passed_tests,
            failed_tests=failed_tests,
            execution_time=execution_time,
            status=status.strip().lower(),
            error_message=error_message.strip() if error_message else None,
        )
        db.add(test_result)
        db.commit()
        db.refresh(test_result)
        return test_result
    except SQLAlchemyError as err:
        db.rollback()
        raise err


def get_test_result_by_id(
    db: Session,
    test_id: int
) -> Optional[TestResult]:
    """
    Retrieve a single test result by its primary key (test_id).
    """
    stmt = select(TestResult).where(TestResult.test_id == test_id)
    return db.execute(stmt).scalar_one_or_none()


def get_testing_reports(
    db: Session,
    refactor_id: int
) -> List[TestResult]:
    """
    13. Retrieve all automated testing reports for a specific refactoring attempt.
    """
    stmt = (
        select(TestResult)
        .where(TestResult.refactor_id == refactor_id)
        .order_by(TestResult.tested_at.desc())
    )
    return list(db.execute(stmt).scalars().all())


# ===========================================================================
# 6. Complete Project History Retrieval (Hierarchical Eager Loading)
# ===========================================================================

def get_complete_project_history(
    db: Session,
    project_id: int
) -> Optional[Project]:
    """
    14. Retrieve the entire project history in a single optimized query tree:
    Project -> SourceFiles -> AnalysisResults -> RefactoringResults -> TestResults.

    Uses SQLAlchemy 2.x `selectinload` to eager-load all nested children,
    preventing N+1 query problems and DetachedInstanceError when serialized in FastAPI.
    """
    stmt = (
        select(Project)
        .where(Project.project_id == project_id)
        .options(
            selectinload(Project.source_files)
            .selectinload(SourceFile.analysis_results)
            .selectinload(AnalysisResult.refactoring_results)
            .selectinload(RefactoringResult.test_results)
        )
    )
    return db.execute(stmt).scalar_one_or_none()
