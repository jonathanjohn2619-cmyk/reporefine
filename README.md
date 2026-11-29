# RepoRefine - Autonomous Code Refactoring Agent

RepoRefine takes a Python repository, detects code smells with AST and cyclomatic complexity analysis, generates targeted refactorings using an LLM agent, validates every modification in a temporary working copy against the repository's test suite, keeps passing changes, reverts and retries failing changes, and stores all history in an SQLite database.

---

## Architecture & Modules

The backend architecture consists of six modules:

1. **`backend/analyzer.py` (Module 1 - Code Smell Detection & Metrics)**
   - Recursively walks repository files while skipping `.venv`, `venv`, `__pycache__`, `.git`, `node_modules`, `build`, `dist`, and test suites.
   - Saves source files in `source_files` table.
   - Detects five core smells using AST and Radon:
     - `long_function`: Functions exceeding 40 lines.
     - `high_complexity`: Cyclomatic complexity exceeding 10.
     - `too_many_parameters`: Functions accepting more than 5 parameters.
     - `deep_nesting`: Control flow nesting depth exceeding 3 levels.
     - `duplicate_code`: Functions with identical normalized AST structure.
   - Computes baseline metrics: average complexity, duplicate line count, and long function count.

2. **`backend/llm_client.py` (Module 2 - Multi-Provider LLM Client)**
   - Abstract `LLMClient` interface with `generate(system_prompt, user_prompt)`.
   - Concrete implementations:
     - `GeminiClient`: Google Gemini API (`gemini-2.0-flash` / free tier).
     - `OllamaClient`: Local open-source models via HTTP (`qwen2.5-coder`, `codellama`).
     - `MockClient`: Offline refactorer that returns the function with refactoring comments (supports broken-code simulation).
   - Built-in exponential backoff retry mechanism and request timeouts.

3. **`backend/refactor_agent.py` (Module 3 - Refactoring Agent)**
   - Constructs smell-specific prompts with strategy templates.
   - Injects surrounding file imports and target function source for context.
   - Extracts and validates replacement code blocks with `ast.parse`.
   - On retry, injects previous attempt source and pytest failure diagnostics.

4. **`backend/validator.py` (Module 4 - Test Validation & Atomic Revert)**
   - Creates an isolated temporary working copy (`shutil.copytree`). **Never modifies the user's original directory.**
   - Auto-detects test runners (`pytest` with `sys.executable`). Fallback to AST syntax validation if no tests exist.
   - Validates baseline tests before any changes. Aborts if baseline tests fail.
   - `apply_change`: Replaces functions by line range while preserving indentation and creating `.orig` backup.
   - `revert_change`: Restores file byte-for-byte upon test failures.

5. **`backend/pipeline.py` (Module 5 - Pipeline Orchestrator)**
   - Executes stages: `analysing` -> `validating` -> `refactoring` -> `completed` / `failed`.
   - Sorts candidate smells by severity (`high` -> `medium` -> `low`).
   - Retries failing refactorings up to `MAX_RETRIES` (default: 3).
   - Re-analyzes working copy to produce `AFTER` metrics.
   - Exports verified refactored code to `data/outputs/<project_id>/`.
   - Dual file and console logging (`data/logs/pipeline.log`).

6. **`backend/api.py` & `backend/main.py` (Module 6 - FastAPI & CLI)**
   - `POST /api/projects`: Starts pipeline in background (`FastAPI BackgroundTasks`) and returns immediately.
   - `GET /api/projects`: Lists stored projects.
   - `GET /api/projects/{id}/status`: Real-time polling endpoint with progress percentage (`smells_processed / total`).
   - `GET /api/projects/{id}`: Returns complete 5-tier project history.
   - `GET /api/projects/{id}/download`: Downloads refactored project as a ZIP archive.
   - **CLI Tool**: `python -m backend.pipeline <folder_path>`.

---

## Environment Setup

### 1. Requirements
- Python 3.10+
- Windows PowerShell or Command Prompt

### 2. Virtual Environment & Dependencies
From the repository root:
```powershell
python -m venv backend\.venv
.\backend\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r backend\requirements.txt
```

### 3. Environment Configuration (`.env`)
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```

Configuration keys:
| Variable | Default | Description |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | `mock` | Select `mock`, `gemini`, or `ollama` |
| `GEMINI_API_KEY` | *(empty)* | Free tier API key from Google AI Studio |
| `GEMINI_MODEL` | `gemini-2.0-flash` | Gemini model name |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama local endpoint |
| `OLLAMA_MODEL` | `qwen2.5-coder` | Ollama model name |
| `MAX_RETRIES` | `3` | Maximum retry attempts per smell |
| `LLM_TIMEOUT` | `60` | Request timeout in seconds |
| `DATABASE_URL` | `sqlite:///backend/reporefine.db` | SQLite database path |
| `MOCK_MODE` | `false` | When true, API returns mock responses |

---

## Database Initialization

Initialize or verify the SQLite database schema:
```powershell
python -m backend.initialize_db
```

---

## How to Run

### 1. Run the CLI
Refactor any repository directly from the command line:
```powershell
python -m backend.pipeline backend/sample_repo
```

### 2. Run the FastAPI Server
Start Uvicorn server:
```powershell
python -m uvicorn backend.main:app --reload
```
Interactive API docs: **http://127.0.0.1:8000/docs**

### 3. Run the Test Suite
All 50 tests run against isolated temporary SQLite databases:
```powershell
pytest backend/ -v
```

---

## Public Demo Deployment (Vercel + Render)

The public demo allows source analysis and AST-based refactoring, but disables
repository uploads and pipeline jobs. Those jobs run uploaded repositories'
tests and must not be exposed publicly without an isolated execution service.

1. Push this project to a GitHub repository.
2. In Render, create a **Blueprint** from that repository. Render reads
   `render.yaml` and deploys the FastAPI service. Wait for its URL, for example
   `https://reporefine-api.onrender.com`.
3. In Vercel, import the same GitHub repository and set **Root Directory** to
   `backend/frontend`.
4. In Vercel project settings, add the environment variable
   `VITE_API_URL` with the Render service URL (no trailing slash), then deploy.
5. If you use a custom Vercel domain, add its exact origin to Render's
   `CORS_ORIGINS` environment variable, for example
   `https://refine.example.com`.

The Render configuration sets `DEMO_MODE=true`; do not turn it off on a public
service. The free Render service uses temporary SQLite storage, so project
history is not persistent. To enable repository pipeline jobs, deploy privately
or first add authenticated, isolated execution and persistent storage.

---

## Schema Changes Made

The following backward-compatible enhancements were added to support the pipeline and status tracking:

1. **`projects` Table**:
   - `status` (`VARCHAR(50)`, default `'pending'`): Tracks real-time stage (`analysing`, `validating`, `refactoring`, `completed`, `failed`).
   - `repo_path` (`VARCHAR(1000)`): Stores target repository directory.
   - `baseline_metrics` (`TEXT`): Stores JSON-serialized initial metrics (average CC, long functions, duplicate lines).
   - `after_metrics` (`TEXT`): Stores JSON-serialized post-refactoring metrics.

2. **`analysis_results` Table**:
   - `end_line_number` (`INTEGER`, nullable): Accurately defines the end line of the target function to enable precise function-level replacement and revert operations in `validator.py`.

3. **`projects` Table**:
   - `error_message` (`TEXT`, nullable): Stores the latest pipeline failure separately from the user-provided project description.
