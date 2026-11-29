# RepoRefine Frontend

Production-style React/Vite frontend for RepoRefine – Autonomous Code Refactoring Agent.

## Run

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173.

## Environment

Copy `.env.example` to `.env` and set:

```env
VITE_API_URL=http://localhost:8000
```

The UI keeps API communication in `src/api.js`. Mock/demo rows are only used for visual empty-workspace states when the backend has not returned project data; real analysis actions require backend responses and do not fabricate success.
