# Dispatch Orchestrator

Monorepo skeleton for the Autonomous Appointment & Dispatch Orchestrator.
The build specification is [docs/SSOT.md](docs/SSOT.md), and contributor rules
are in [AGENTS.md](AGENTS.md).

Only the placeholder frontend and `GET /health` are implemented. There is no
solver, shop state, WebSocket, agent, database integration, or LLM call yet.
Backend modules matching the SSOT layout are reserved with docstrings.
Domain dependencies (OR-Tools, LangGraph, SQLAlchemy, OpenAI SDK, and optional
LightGBM/Redis) will be pinned when their features are added.

## Local setup

Prerequisites: Python 3.12 (CI uses 3.12.12), Node.js 22 (22.14.0 or newer),
npm, and GNU Make. Windows users need GNU Make on PATH.

From the repository root:

```sh
python -m venv .venv
# macOS/Linux
.venv/bin/python -m pip install -r requirements.txt
# Windows PowerShell: use this instead of the preceding pip command
.venv/Scripts/python.exe -m pip install -r requirements.txt
npm ci
make dev
```

Open http://localhost:3000 and http://localhost:8000/health.
Health responds with `{"status":"ok","state_version":0}`.
Stop both apps with Ctrl+C. The backend runs one worker; restart after backend edits.
The frontend has Next.js hot reload.

No environment file is required for the skeleton. Optionally copy
[.env.example](.env.example) to `.env`; the local backend launcher loads it
when present. These settings are reserved for future features. The frontend
currently makes no API calls. Never commit credentials.

## Commands

| Command | Current behavior |
| --- | --- |
| `make dev` | Start backend on 8000 and frontend on 3000; stop both if either exits. |
| `make test` | Run the backend health smoke test with pytest. |
| `make lint` | Run Ruff lint/format checks, ESLint, and TypeScript checking. |
| `make build` | Build the frontend for production. |
| `make seed` | Print that seed loading is not implemented yet. |
| `make bench` | Print that the benchmark is not implemented yet. |
| `make demo` | Print that replay mode is not implemented yet. |

The Makefile chooses the repository virtual environment for your OS.
Override it with `make test PYTHON=/path/to/python` if needed.
`npm run dev` also starts both apps when Make is not available.

## Containers and CI

With Docker Engine and Compose v2 installed, run `docker compose up --build`.
The frontend waits for the backend health check. Stop with `docker compose down`.
Images use the same Node/Python versions as CI and expose ports 3000 and 8000.
This is a local fallback; deployment configuration will follow in a later task.

[GitHub Actions](.github/workflows/ci.yml) installs pinned dependencies and runs
`make lint`, `make test`, and `make build` on pushes and pull requests.
See [HOW_IT_WORKS](docs/HOW_IT_WORKS.md) for the implementation notes.
