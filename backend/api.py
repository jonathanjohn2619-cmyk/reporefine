import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, UploadFile, File
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

try:
    from backend import crud
    from backend.database import get_db
    from backend.models import AnalysisResult, RefactoringResult, SourceFile, TestResult
    from backend.pipeline import run_pipeline
    from backend.code_engine import (
        analyze_source,
        refactor_source,
        validate_source,
        normalize_language,
        MAX_SOURCE_CHARS,
        MAX_REPOSITORY_CHARS,
        MAX_REPOSITORY_FILES,
    )
except ImportError:
    import crud
    from database import get_db
    from models import AnalysisResult, RefactoringResult, SourceFile, TestResult
    from pipeline import run_pipeline
    from code_engine import (
        analyze_source,
        refactor_source,
        validate_source,
        normalize_language,
        MAX_SOURCE_CHARS,
        MAX_REPOSITORY_CHARS,
        MAX_REPOSITORY_FILES,
    )


router = APIRouter(prefix="/api")
UPLOAD_ROOT = Path(tempfile.gettempdir()) / "reporefine_uploads"
UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)


def _require_pipeline_enabled() -> None:
    if os.getenv("DEMO_MODE", "").strip().lower() in {"1", "true", "yes", "on"}:
        raise HTTPException(
            status_code=403,
            detail="Repository uploads and pipeline execution are disabled in demo mode.",
        )


class ProjectCreate(BaseModel):
    project_name: Optional[str] = None
    description: Optional[str] = None
    repo_path: Optional[str] = None
    folder_path: Optional[str] = None


class RepositoryImport(BaseModel):
    url: str


class AnalysisCreate(BaseModel):
    input_type: str = "files"
    files: Any = None


class CodeAnalysisRequest(BaseModel):
    source_code: str = Field(..., max_length=MAX_SOURCE_CHARS)
    file_name: str = Field(default="main.py", max_length=255)
    language: str = Field(default="python", max_length=50)


class CodeRefactorRequest(BaseModel):
    source_code: str = Field(..., max_length=MAX_SOURCE_CHARS)
    file_name: str = Field(default="main.py", max_length=255)
    language: str = Field(default="python", max_length=50)
    operations: list[str] = Field(default_factory=list, max_length=20)


class CodeValidateRequest(BaseModel):
    original_code: Optional[str] = Field(default=None, max_length=MAX_SOURCE_CHARS)
    refactored_code: str = Field(..., max_length=MAX_SOURCE_CHARS)
    language: str = Field(default="python", max_length=50)


class RepositoryFile(BaseModel):
    path: str = Field(..., max_length=1024)
    content: str = Field(..., max_length=MAX_SOURCE_CHARS)
    language: Optional[str] = Field(default=None, max_length=50)


class RepositoryRequest(BaseModel):
    files: list[RepositoryFile] = Field(..., max_length=MAX_REPOSITORY_FILES)
    operations: list[str] = Field(default_factory=list, max_length=20)


@router.post(
    "/analyze",
    summary="Analyze Python source code",
    description="Parse submitted Python source with the AST and report code quality issues and metrics.",
    response_description="Analysis status, issues, metrics, suggestions, and syntax details.",
)
def analyze_code(payload: CodeAnalysisRequest):
    if not payload.source_code.strip():
        raise HTTPException(status_code=422, detail="source_code must not be empty")
    if len(payload.source_code) > MAX_SOURCE_CHARS:
        raise HTTPException(status_code=413, detail="source_code exceeds the configured size limit")
    if normalize_language(payload.language) != "python":
        raise HTTPException(status_code=400, detail=f"Unsupported language: {payload.language}")
    return analyze_source(
        payload.source_code,
        filename=payload.file_name,
        language=payload.language,
    )


@router.post(
    "/refactor",
    summary="Refactor Python source code",
    description="Apply only supported AST-aware Python transformations and return the original and updated source.",
)
def refactor_code(payload: CodeRefactorRequest):
    if not payload.source_code.strip():
        raise HTTPException(status_code=422, detail="source_code must not be empty")
    if len(payload.source_code) > MAX_SOURCE_CHARS:
        raise HTTPException(status_code=413, detail="source_code exceeds the configured size limit")
    if normalize_language(payload.language) != "python":
        raise HTTPException(status_code=400, detail=f"Unsupported language: {payload.language}")
    return refactor_source(
        payload.source_code,
        filename=payload.file_name,
        language=payload.language,
        operations=payload.operations,
    )


@router.post(
    "/validate",
    summary="Validate refactored Python source",
    description="Check syntax and compare public function and class structure with original source.",
)
def validate_code(payload: CodeValidateRequest):
    if not payload.refactored_code.strip():
        raise HTTPException(status_code=422, detail="refactored_code must not be empty")
    if len(payload.refactored_code) > MAX_SOURCE_CHARS:
        raise HTTPException(status_code=413, detail="refactored_code exceeds the configured size limit")
    if normalize_language(payload.language) != "python":
        raise HTTPException(status_code=400, detail=f"Unsupported language: {payload.language}")
    return validate_source(
        payload.original_code,
        payload.refactored_code,
        language=payload.language,
    )


@router.get(
    "/languages",
    summary="List supported languages",
    description="Return only languages with implemented and tested parser, analysis, refactoring, and validation support.",
)
def supported_languages():
    return {
        "languages": [{
            "name": "Python",
            "id": "python",
            "parser": "Python ast",
            "analysis_features": [
                "syntax errors",
                "unused imports",
                "unused variables",
                "function and class structure",
                "cyclomatic complexity",
                "nesting depth",
                "long functions",
                "duplicate function structure",
            ],
            "refactoring_operations": [
                "remove_unused_imports",
                "remove_unused_variables",
                "simplify_constant_conditions",
            ],
            "validation_capabilities": [
                "syntax parsing",
                "function and class API comparison",
                "missing signature detection",
            ],
        }]
    }


def _repository_language(file: RepositoryFile) -> str:
    if file.language:
        return normalize_language(file.language)
    suffix = Path(file.path).suffix.lower()
    return "python" if suffix == ".py" else "unsupported"


def _validate_repository_payload(payload: RepositoryRequest) -> None:
    if not payload.files:
        raise HTTPException(status_code=422, detail="files must contain at least one repository file")
    total_chars = sum(len(file.content) for file in payload.files)
    if total_chars > MAX_REPOSITORY_CHARS:
        raise HTTPException(status_code=413, detail="repository payload exceeds the configured size limit")
    if len(payload.files) > MAX_REPOSITORY_FILES:
        raise HTTPException(status_code=413, detail="repository contains too many files")


@router.post(
    "/repository/analyze",
    summary="Analyze a submitted repository",
    description="Analyze multiple local source-file payloads and aggregate Python repository statistics.",
)
def analyze_repository(payload: RepositoryRequest):
    _validate_repository_payload(payload)
    file_reports = []
    total_issues = 0
    supported_count = 0
    issue_counts: dict[str, int] = {}

    for file in payload.files:
        language = _repository_language(file)
        if language != "python":
            report = {
                "path": file.path,
                "language": language,
                "status": "unsupported",
                "issues": [],
                "metrics": {},
                "summary": f"Unsupported file type '{Path(file.path).suffix or language}'.",
            }
        else:
            supported_count += 1
            result = analyze_source(file.content, filename=file.path, language="python")
            report = {
                "path": file.path,
                "language": "python",
                "status": result["status"],
                "issues": result["issues"],
                "metrics": result["metrics"],
                "summary": result["summary"],
            }
            total_issues += len(result["issues"])
            for issue in result["issues"]:
                issue_type = issue["type"]
                issue_counts[issue_type] = issue_counts.get(issue_type, 0) + 1
        file_reports.append(report)

    return {
        "status": "completed",
        "repository": {
            "total_files": len(payload.files),
            "supported_files": supported_count,
            "unsupported_files": len(payload.files) - supported_count,
            "total_issues": total_issues,
        },
        "issue_counts": issue_counts,
        "files": file_reports,
        "summary": (
            f"Analyzed {supported_count} supported Python file(s); "
            f"{len(payload.files) - supported_count} file(s) were unsupported."
        ),
    }


@router.post(
    "/repository/refactor",
    summary="Refactor files in a submitted repository",
    description="Apply safe AST-aware Python transformations to submitted file contents without touching original files.",
)
def refactor_repository(payload: RepositoryRequest):
    _validate_repository_payload(payload)
    file_results = []
    modified_count = 0
    skipped_count = 0

    for file in payload.files:
        language = _repository_language(file)
        if language != "python":
            file_results.append({
                "path": file.path,
                "status": "unsupported",
                "original_source": file.content,
                "refactored_source": file.content,
                "modifications": [],
                "reason": f"Language '{language}' is unsupported.",
            })
            skipped_count += 1
            continue

        result = refactor_source(
            file.content,
            filename=file.path,
            language="python",
            operations=payload.operations,
        )
        modified = result["status"] == "refactored"
        if modified:
            modified_count += 1
        elif result["status"] in {"invalid", "unsupported"}:
            skipped_count += 1
        file_results.append({
            "path": file.path,
            "status": result["status"],
            "original_source": result["original_source"],
            "refactored_source": result["refactored_source"],
            "modifications": result["modifications"],
            "skipped": result["skipped"],
        })

    return {
        "status": "completed",
        "repository": {
            "total_files": len(payload.files),
            "modified_files": modified_count,
            "unchanged_files": len(payload.files) - modified_count - skipped_count,
            "skipped_files": skipped_count,
        },
        "files": file_results,
        "summary": (
            f"Processed {len(payload.files)} file(s): "
            f"{modified_count} modified and {skipped_count} skipped."
        ),
    }


def _json_object(value: Optional[str]) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _project_payload(project: Any, db: Session) -> dict[str, Any]:
    source_ids = [
        row
        for row in db.execute(
            select(SourceFile.file_id).where(SourceFile.project_id == project.project_id)
        ).scalars()
    ]
    smell_count = 0
    accepted = 0
    rejected = 0
    tests_passed = 0
    tests_failed = 0
    smells_by_type: dict[str, int] = {}
    if source_ids:
        smells = list(
            db.execute(
                select(AnalysisResult).where(AnalysisResult.file_id.in_(source_ids))
            ).scalars()
        )
        smell_count = len(smells)
        for smell in smells:
            smells_by_type[smell.smell_type] = smells_by_type.get(smell.smell_type, 0) + 1
        smell_ids = [smell.analysis_id for smell in smells]
        if smell_ids:
            refs = list(
                db.execute(
                    select(RefactoringResult).where(
                        RefactoringResult.analysis_id.in_(smell_ids)
                    )
                ).scalars()
            )
            accepted = sum(1 for ref in refs if ref.status in {"accepted", "completed"})
            rejected = sum(1 for ref in refs if ref.status in {"rejected", "failed"})
            ref_ids = [ref.refactor_id for ref in refs]
            if ref_ids:
                tests = list(
                    db.execute(
                        select(TestResult).where(TestResult.refactor_id.in_(ref_ids))
                    ).scalars()
                )
                tests_passed = sum(test.passed_tests for test in tests)
                tests_failed = sum(test.failed_tests for test in tests)

    return {
        "id": project.project_id,
        "project_id": project.project_id,
        "project_name": project.project_name,
        "repo_path": project.repo_path or project.project_name,
        "description": project.description,
        "status": project.status,
        "error_message": project.error_message,
        "created_at": project.created_at.isoformat() if project.created_at else None,
        "updated_at": project.updated_at.isoformat() if project.updated_at else None,
        "total_smells": smell_count,
        "smells_found": smell_count,
        "accepted_refactors": accepted,
        "refactors_accepted": accepted,
        "rejected_refactors": rejected,
        "tests_passed": tests_passed,
        "tests_failed": tests_failed,
        "smells_by_type": smells_by_type,
        "baseline_metrics": _json_object(project.baseline_metrics),
        "after_metrics": _json_object(project.after_metrics),
    }


@router.get("/projects")
def list_projects(db: Session = Depends(get_db)):
    projects = crud.get_projects(db)
    return [_project_payload(project, db) for project in projects]


@router.post("/projects", status_code=202)
def create_project(
    payload: ProjectCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    _require_pipeline_enabled()
    folder = payload.folder_path or payload.repo_path
    if not folder:
        raise HTTPException(status_code=400, detail="repo_path or folder_path is required")
    repo_dir = Path(folder).expanduser().resolve()
    if not repo_dir.exists() or not repo_dir.is_dir():
        raise HTTPException(status_code=400, detail="Repository path must be an existing directory")

    name = payload.project_name or payload.repo_path or repo_dir.name
    project = crud.create_project(
        db,
        project_name=name,
        description=payload.description,
        repo_path=str(repo_dir),
    )
    background_tasks.add_task(run_pipeline, project.project_id, str(repo_dir))
    return {"id": project.project_id, "project_id": project.project_id, "status": "pending"}


@router.get("/projects/{project_id}")
def get_project(project_id: int, db: Session = Depends(get_db)):
    project = crud.get_project_by_id(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return _project_payload(project, db)


@router.get("/projects/{project_id}/status")
def get_project_status(project_id: int, db: Session = Depends(get_db)):
    project = crud.get_project_by_id(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    stages = {"pending": 5, "analysing": 25, "validating": 50, "refactoring": 75, "completed": 100, "failed": 100}
    return {
        "project_id": project.project_id,
        "status": project.status,
        "progress_percentage": stages.get(project.status, 0),
        "error_message": project.error_message,
    }


@router.get("/projects/{project_id}/smells")
def get_smells(project_id: int, db: Session = Depends(get_db)):
    project = crud.get_project_by_id(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    result = []
    for source in crud.get_files_by_project_id(db, project_id):
        for smell in crud.get_analysis_results_by_file_id(db, source.file_id):
            result.append({
                "id": smell.analysis_id,
                "analysis_id": smell.analysis_id,
                "file": source.file_name,
                "file_path": source.file_path,
                "type": smell.smell_type,
                "description": smell.description,
                "severity": smell.severity,
                "start_line": smell.line_number,
                "end_line": smell.end_line_number or smell.line_number,
                "function": smell.function_name,
                "status": "detected",
            })
    return result


@router.get("/projects/{project_id}/refactors")
def get_refactors(project_id: int, db: Session = Depends(get_db)):
    project = crud.get_project_by_id(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    source_ids = [
        row
        for row in db.execute(
            select(SourceFile.file_id).where(SourceFile.project_id == project_id)
        ).scalars()
    ]
    result = []
    if source_ids:
        smell_ids = [
            row
            for row in db.execute(
                select(AnalysisResult.analysis_id).where(AnalysisResult.file_id.in_(source_ids))
            ).scalars()
        ]
        if smell_ids:
            refs = db.execute(
                select(RefactoringResult).where(
                    RefactoringResult.analysis_id.in_(smell_ids)
                ).order_by(RefactoringResult.refactor_id.asc())
            ).scalars()
            for ref in refs:
                tests = crud.get_testing_reports(db, ref.refactor_id)
                latest = tests[0] if tests else None
                test_status = latest.status if latest else ("passed" if ref.status == "accepted" else "pending")
                result.append({
                    "id": ref.refactor_id,
                    "smell_id": ref.analysis_id,
                    "status": ref.status,
                    "retry_count": max(0, ref.attempt_number - 1),
                    "original_code": ref.original_code,
                    "refactored_code": ref.improved_code,
                    "explanation": ref.explanation,
                    "ai_model": ref.ai_model,
                    "test_status": test_status,
                    "test_output": latest.error_message if latest and latest.error_message else "",
                })
    return result


@router.get("/projects/{project_id}/metrics")
def get_metrics(project_id: int, db: Session = Depends(get_db)):
    project = crud.get_project_by_id(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    before = _json_object(project.baseline_metrics)
    after = _json_object(project.after_metrics)

    def normalized(metrics: dict[str, Any]) -> dict[str, Any]:
        return {
            "complexity": metrics.get("average_complexity", metrics.get("complexity", 0)),
            "duplicate_lines": metrics.get("duplicate_lines", metrics.get("duplicate_code_lines", 0)),
            "long_functions": metrics.get("long_function_count", metrics.get("long_functions", 0)),
            "tests_passing": metrics.get("tests_passing", 0),
        }

    payload = _project_payload(project, db)
    before_payload = normalized(before)
    after_payload = normalized(after)
    before_payload["tests_passing"] = payload["tests_passed"]
    after_payload["tests_passing"] = payload["tests_passed"]
    return {"before": before_payload, "after": after_payload}


@router.get("/projects/{project_id}/report")
def get_report(project_id: int, db: Session = Depends(get_db)):
    project = crud.get_project_by_id(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    payload = _project_payload(project, db)
    metrics = get_metrics(project_id, db)
    lines = [
        "# RepoRefine Analysis Report",
        "",
        f"- Project: {project.project_name}",
        f"- Repository: {project.repo_path or 'N/A'}",
        f"- Status: {project.status}",
        f"- Detected smells: {payload['total_smells']}",
        f"- Accepted refactors: {payload['accepted_refactors']}",
        f"- Tests passed: {payload['tests_passed']}",
        f"- Tests failed: {payload['tests_failed']}",
        "",
        "## Metrics",
        "",
        f"- Average complexity: {metrics['before']['complexity']} -> {metrics['after']['complexity']}",
        f"- Duplicate lines: {metrics['before']['duplicate_lines']} -> {metrics['after']['duplicate_lines']}",
        f"- Long functions: {metrics['before']['long_functions']} -> {metrics['after']['long_functions']}",
    ]
    if project.error_message:
        lines.extend(["", "## Error", "", project.error_message])
    return Response("\n".join(lines), media_type="text/markdown")


@router.post("/uploads")
async def upload_files(files: list[UploadFile] = File(...)):
    _require_pipeline_enabled()
    run_dir = Path(tempfile.mkdtemp(prefix="reporefine_upload_", dir=str(UPLOAD_ROOT)))
    saved = []
    for upload in files:
        safe_name = Path(upload.filename or "uploaded-file").name
        target = run_dir / safe_name
        content = await upload.read()
        if safe_name.lower().endswith(".zip"):
            zip_path = run_dir / safe_name
            zip_path.write_bytes(content)
            extract_dir = run_dir / "extracted"
            extract_dir.mkdir()
            with zipfile.ZipFile(zip_path) as archive:
                for member in archive.infolist():
                    destination = (extract_dir / member.filename).resolve()
                    if extract_dir.resolve() not in destination.parents:
                        raise HTTPException(status_code=400, detail="Invalid ZIP archive")
                    archive.extract(member, extract_dir)
            saved.append({"name": safe_name, "path": str(extract_dir), "type": "zip"})
        else:
            target.write_bytes(content)
            saved.append({"name": safe_name, "path": str(target), "type": "file"})
    return saved


@router.post("/repositories/import", status_code=202)
def import_repository(
    payload: RepositoryImport,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    _require_pipeline_enabled()
    url = payload.url.strip()
    if not (url.startswith("https://github.com/") or url.startswith("http://github.com/")):
        raise HTTPException(status_code=400, detail="A public GitHub repository URL is required")
    try:
        repo_name = url.rstrip("/").split("/")[-1].replace(".git", "")
        repo_dir = Path(tempfile.mkdtemp(prefix="reporefine_repo_", dir=str(UPLOAD_ROOT)))
        subprocess.run(
            ["git", "clone", "--depth", "1", url, str(repo_dir)],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise HTTPException(status_code=400, detail=f"Unable to import repository: {exc}")

    project = crud.create_project(
        db,
        project_name=repo_name,
        repo_path=str(repo_dir),
    )
    background_tasks.add_task(run_pipeline, project.project_id, str(repo_dir))
    return {"id": project.project_id, "project_id": project.project_id, "status": "pending"}


@router.post("/analysis", status_code=202)
def start_analysis(
    payload: AnalysisCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    _require_pipeline_enabled()
    files = payload.files if isinstance(payload.files, list) else []
    if not files:
        raise HTTPException(status_code=400, detail="At least one uploaded file is required")

    first_path = Path(str(files[0].get("path"))) if isinstance(files[0], dict) else None
    repo_dir = first_path.parent if first_path and first_path.is_file() else first_path
    if not repo_dir or not repo_dir.exists():
        raise HTTPException(status_code=400, detail="Uploaded source path is no longer available")

    project = crud.create_project(
        db,
        project_name=payload.input_type or "Uploaded analysis",
        repo_path=str(repo_dir),
    )
    background_tasks.add_task(run_pipeline, project.project_id, str(repo_dir))
    return {"id": project.project_id, "project_id": project.project_id, "status": "pending"}