# RepoRefine Backend

The RepoRefine backend provides code smell analysis, autonomous refactoring with LLM integration, automated testing validation, and persistence via SQLite and SQLAlchemy 2.x.

---

## Setup & Virtual Environment

From the repository root:

```powershell
backend\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt
```

---

## Quick Start Commands

### 1. Run the Pipeline CLI
```powershell
python -m backend.pipeline backend/sample_repo
```

### 2. Start the FastAPI Server
```powershell
python -m uvicorn backend.main:app --reload
```
- Web Documentation: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/

### 3. Run All Unit & Integration Tests
```powershell
pytest backend/ -v
```

---

## Backend Modules

- `analyzer.py` - Module 1: AST parsing, Radon cyclomatic complexity, code smell detection, baseline metrics
- `llm_client.py` - Module 2: LLM providers (Gemini, Ollama, Mock) with retry and exponential backoff
- `refactor_agent.py` - Module 3: Prompt builder, strategy templates, and AST code block validator
- `validator.py` - Module 4: Temp working directory, test runner, function replacer, and exact backup revert
- `pipeline.py` - Module 5: End-to-end refactoring pipeline orchestrator and CLI entrypoint
- `api.py` - Module 6: FastAPI routes for background execution, polling status, and zip download
- `database.py` - SQLAlchemy engine, sessions, foreign key PRAGMA listener, and table migrations
- `models.py` - Declarative SQLAlchemy 2.x models for all tables
- `crud.py` - Transactional CRUD operations
- `sample_repo/` - Realistic testbed repository containing all 5 smells and passing pytest test suite
