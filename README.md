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

### 2. Configure and run the REST API
Start the FastAPI backend with uvicorn:
```bash
cp .env.example .env
uvicorn backend.api:app --reload --port 8000
```
API Documentation (Swagger UI): `http://localhost:8000/docs`

For the React dashboard, install and start the frontend in a second terminal:
```bash
cd backend/frontend
npm install
npm run dev
```
The frontend runs at `http://localhost:5173`. On Windows PowerShell, use
`Copy-Item .env.example .env` instead of `cp`.

Available Endpoints:
- `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`
- `GET /auth/me`, `POST /auth/forgot-password`, `POST /auth/reset-password`
- `POST /api/projects`: Start refactoring a repository in the background
- `GET /api/projects`: List all refactoring projects
- `GET /api/projects/{id}`: Detailed project report (smells, attempts, metrics)
- `GET /api/projects/{id}/status`: Polling endpoint with stage and progress percentage
- `GET /api/projects/{id}/download`: Download refactored code output as a `.zip` archive
- `POST /api/github/public-repos/inspect`: Validate a public GitHub URL and inspect its source tree
- `POST /api/projects/upload`: Process source files or ZIP archives through the import pipeline
- `POST /api/projects/inspect-upload`: Validate uploaded Python files or ZIP archives
- `GET /api/projects/{id}/source-files`: Owner-scoped original and refactored source snapshots

## User authentication

The React dashboard requires a signed-in user. Accounts can be created with an email,
username, and password, or users can continue with the existing GitHub OAuth flow.
Passwords are hashed with Argon2id. Browser sessions use HttpOnly JWT cookies, a
double-submit CSRF token for state-changing requests, short-lived JWTs, and persisted
session-ID hashes so logout and password resets revoke active sessions. Login attempts
are rate-limited per account identifier and client address. GitHub OAuth credentials are
stored separately from user profile records.

The New Analysis page supports public GitHub URLs (including optional `.git` suffixes
and trailing slashes), ZIP archives, and multiple `.py`/`.pyw` files. It inspects input
first and shows the supported file count and detected languages before enabling analysis.
ZIP paths are validated without extracting files to disk; common cache, virtualenv,
`.git`, and `node_modules` directories are ignored. Uploads are limited to 100 supported
files and 5 MB of compressed/input and source content; GitHub downloads are capped at
100 files, 5 MB of source, and 50 MB per repository archive.

All imported source uses one owner-scoped workflow: analysis, safe AST refactoring, and
static AST validation. Original and refactored text is retained in project `source_files`
records and available in Results/downloads. Imported source and its tests are not
executed. Existing local repository paths continue to use `POST /api/projects` and the
existing isolated test-running pipeline.

1. Copy `.env.example` to `.env` and set a random `SESSION_SECRET` (at least 32
   characters in production). For example:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

2. Set `REPOREFINE_DB_FILE=backend/reporefine.db` to use the existing SQLite database,
   or set `REPOREFINE_DB_URL` to your chosen SQLite URL. Startup runs additive,
   idempotent migrations: it creates the auth/session and GitHub credential tables,
   moves any existing GitHub access tokens out of `users`, adds a nullable `user_id`
   foreign key to legacy `projects` and current `runs`, and renames the incompatible
   legacy `source_files` table to `legacy_source_files` while preserving its references.
   Existing rows and related records are retained; rows with no known owner remain
   unassigned and are not exposed in a signed-in user's history.
3. Configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and `FRONTEND_URL` to enable password
   reset emails. Set `SMTP_USERNAME`/`SMTP_PASSWORD` when the provider requires login.
   Reset links are single-use and expire after 30 minutes. If SMTP is not configured,
   the endpoint returns `503` rather than pretending an email was sent.
4. `REQUIRE_AUTH` defaults to `true`; keep it enabled for multi-user deployments.
   For a local frontend at
   `http://localhost:5173`, the example cookie settings work with `COOKIE_SAMESITE=lax`
   and `COOKIE_SECURE=false`. In production, use HTTPS and `COOKIE_SECURE=true`; when
   frontend and API are on different sites, configure `COOKIE_SAMESITE=none` and
   `FRONTEND_ORIGINS` for the exact frontend origin.
5. Install backend requirements and run the API/frontend as shown above. Test auth
   routes and data isolation with:

   ```powershell
   python -m pytest tests/test_auth.py -v
   ```

The login response also includes an access token for non-browser API clients. The
browser does not persist or send that token: it authenticates using cookies, and the
frontend stores only its visual theme preference in local storage.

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

---

## Deploying the Frontend and Backend Separately

The frontend can be hosted on Vercel and the FastAPI backend on Render. Replace `<your-service>` below with your Render service hostname.

### GitHub OAuth App

Create or update a GitHub OAuth App at [github.com/settings/developers](https://github.com/settings/developers):

- **Homepage URL:** `https://reporefine.vercel.app`
- **Authorization callback URL:** `https://reporefine.vercel.app/api/auth/github/callback`

Vercel forwards `/api/*` requests to the Render API. Keeping the callback on the
frontend origin lets the browser receive the backend's HttpOnly cookies as first-party
cookies instead of relying on cross-site cookie support.

### Render environment variables

Set these variables for the Render backend:

```text
GITHUB_CLIENT_ID=<your GitHub OAuth client ID>
GITHUB_CLIENT_SECRET=<your GitHub OAuth client secret>
GITHUB_REDIRECT_URI=https://reporefine.vercel.app/api/auth/github/callback
FRONTEND_URL=https://reporefine.vercel.app
SESSION_SECRET=<long random string>
APP_ENV=production
COOKIE_SECURE=true
COOKIE_SAMESITE=none
REQUIRE_AUTH=true
FRONTEND_ORIGINS=https://reporefine.vercel.app
```

The free Render blueprint stores SQLite at `/tmp/reporefine.db`. Render free web
services have ephemeral filesystems, so accounts, projects, and history can be lost
when the service restarts or redeploys. This is suitable only for a temporary/demo
deployment, not durable production use. Persistent SQLite storage requires a paid
Render service with a disk, or a separately configured persistent database. Render
generates `SESSION_SECRET` for the blueprint. For deployments managed outside the
blueprint, generate a unique random value of at least 32 characters with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set a unique `SESSION_SECRET` of at least 32 characters in production. The development
fallback is an ephemeral per-process random key and is not suitable for production.

### Vercel frontend

Vercel rewrites `/auth/*`, `/api/*`, and `/health` to the Render API. The frontend
uses same-origin API paths in production, so no `VITE_API_URL` variable is needed for
the configured `reporefine.vercel.app` deployment. For a different frontend/API
deployment, set this build-time variable:

```text
VITE_API_URL=https://<your-service>.onrender.com
```

In local development the frontend defaults to `http://localhost:8000`.

### Sessions and database storage

The OAuth callback redirects to the frontend without putting a token in the URL. The
backend sets an HttpOnly session cookie and a CSRF cookie; frontend API requests include
cookies and the CSRF header. The Render blueprint sets secure cookies, `SameSite=None`,
and the exact Vercel origin in `FRONTEND_ORIGINS`. Configure `SMTP_HOST`, `SMTP_FROM`,
and provider credentials (`SMTP_USERNAME`/`SMTP_PASSWORD` when required) in Render if
password reset email delivery is needed.
