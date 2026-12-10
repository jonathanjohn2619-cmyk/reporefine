# RepoRefine – Autonomous Code Refactoring Agent

RepoRefine analyses Python repositories, detects code smells (`long_function`, `high_complexity`, `too_many_parameters`, `deep_nesting`, `duplicate_code`) using AST analysis, uses an LLM agent to refactor each smell, validates every change by running the project's test suite in an isolated temporary working copy, keeps changes that pass, reverts and retries changes that fail, and persists the complete history into a SQLite database.

---

## Architecture & Modules

```
reporefine/
├── backend/
│   ├── __init__.py           # Package exports
│   ├── database.py           # SQLite engine, sessionmaker, and foreign key enforcement
│   ├── models.py             # SQLAlchemy 2.0 ORM models (Run, SourceFile, Smell, Attempt, Metrics)
│   ├── crud.py               # Database helper operations and summary aggregations
│   ├── analyzer.py           # AST code smell detector and baseline metrics calculator (Module 1)
│   ├── llm_client.py         # Abstract LLM client with Gemini, Ollama, and Mock implementations (Module 2)
│   ├── refactor_agent.py     # Refactoring prompt builder, code extractor, and retry logic (Module 3)
│   ├── validator.py          # Isolated workdir copy, test runner, baseline check, and patch/revert (Module 4)
│   ├── pipeline.py           # Full autonomous orchestration pipeline and CLI (Module 5)
│   ├── api.py                # FastAPI REST API with BackgroundTasks and ZIP downloads (Module 6)
│   └── sample_repo/          # Sample repository with deliberate code smells and passing tests
├── db/                       # Backward-compatible database package re-exports
│   ├── database.py
│   ├── models.py
│   ├── crud.py
│   └── seed_demo.py          # Demo seeding script
├── tests/
│   ├── test_db.py            # SQLite ORM & CRUD tests
│   ├── test_analyzer.py      # AST smell detection and file scanning tests
│   ├── test_llm_client.py    # LLM client, retry backoff, and mock tests
│   ├── test_refactor_agent.py# Refactoring prompt builder and AST validation tests
│   ├── test_validator.py     # Workdir isolation, patch/revert, and test runner tests
│   ├── test_pipeline.py      # Full pipeline and broken code revert/retry tests
│   └── test_api.py           # FastAPI REST endpoint integration tests
├── reporefine.db             # Local SQLite database
├── .env.example              # Environment variables template
├── .env                      # Active environment configuration
└── requirements.txt          # Python dependencies
```

---

## Setup Instructions

### 1. Requirements
- Python 3.10+
- Windows 11 / Linux / macOS
- No paid services or API keys required (defaults to `mock` mode for offline operation)

### 2. Install Dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure Environment Variables
Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```

Key configuration options in `.env`:
| Variable | Default | Description |
|---|---|---|
| `LLM_PROVIDER` | `mock` | Select `mock` (offline), `ollama` (local LLM), or `gemini` (Google AI free tier) |
| `GEMINI_API_KEY` | *(empty)* | Google AI Gemini API Key (only needed if `LLM_PROVIDER=gemini`) |
| `GEMINI_MODEL` | `gemini-1.5-flash` | Gemini model name |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Local Ollama endpoint |
| `OLLAMA_MODEL` | `qwen2.5-coder` | Ollama model name (e.g. `qwen2.5-coder`, `codellama`) |
| `MAX_RETRIES` | `3` | Maximum refactoring retry attempts per smell |
| `VALIDATION_TIMEOUT` | `120` | Subprocess test execution timeout in seconds |
| `MOCK_MODE` | `false` | Enable simulated demo data for frontend testing |

---

## Running RepoRefine

### 1. Run the CLI Pipeline
Run the autonomous refactoring agent on any Python repository:
```bash
python -m backend.pipeline backend/sample_repo
```

### 2. Run the REST API
Start the FastAPI backend with uvicorn:
```bash
uvicorn backend.api:app --reload --port 8000
```
API Documentation (Swagger UI): `http://localhost:8000/docs`

Available Endpoints:
- `POST /api/projects`: Start refactoring a repository in the background
- `GET /api/projects`: List all refactoring projects
- `GET /api/projects/{id}`: Detailed project report (smells, attempts, metrics)
- `GET /api/projects/{id}/status`: Polling endpoint with stage and progress percentage
- `GET /api/projects/{id}/download`: Download refactored code output as a `.zip` archive

### 3. Run the Test Suite
Execute all unit and integration tests across all modules:
```bash
python -m pytest tests -v
```

### 4. Seed Demo Data
Populate `reporefine.db` with sample refactoring runs and attempt histories:
```bash
python db/seed_demo.py
```
