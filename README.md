# Dispatch Orchestrator

Autonomous Appointment & Dispatch Orchestrator for automotive service operations, combining **Google OR-Tools CP-SAT** constraint scheduling, **LangGraph** human-in-the-loop (HITL) orchestration, **OpenRouter** LLM intake/parts extraction (with deterministic rule fallback), **LightGBM** P50/P80 labor-duration quantile boosters, **Upstash Redis** state persistence, and a live **Next.js** WebSocket dispatch board.

## Live Deployment

* **Frontend (Vercel):** https://dispatch-orchestrator.vercel.app
* **Backend API (Render):** https://dispatch-orchestrator.onrender.com
* **Health & OpenAPI Docs:** https://dispatch-orchestrator.onrender.com/health | https://dispatch-orchestrator.onrender.com/docs

### Production Architecture
* **Frontend:** Next.js App Router (`frontend/`) deployed on Vercel, connected to Render via `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_WS_URL` (`wss://`).
* **Backend:** FastAPI + OR-Tools CP-SAT + LangGraph (`backend/Dockerfile`) deployed on Render.
* **Persistence:** Upstash Redis REST API (`STATE_STORE=redis`, `UPSTASH_REDIS_URL`, `UPSTASH_REDIS_TOKEN`) persisting shop snapshots, audit logs, and review metadata across restarts.
* **AI & ML Triage:** OpenRouter (`LLM_ENABLED=true`, `openrouter/free` with `nvidia/nemotron-3.5-lightning:free` fallback) for structured symptom intake and catalog-validated parts extraction, paired with native LightGBM P50/P80 quantile boosters (`TRIAGE_MODEL_DIR=backend/app/ml/artifacts`).

## Backend Integrations & ML Triage

Defaults remain offline for local testing: `STATE_STORE=memory`, `LLM_ENABLED=false`, and no Telegram token. Set `STATE_STORE=redis` with `REDIS_URL=redis://...` / `rediss://...`, or set `UPSTASH_REDIS_URL=https://...` and `UPSTASH_REDIS_TOKEN` for REST (which takes precedence). Use one backend worker. Review metadata survives restart, while unresolved approvals are marked stale because executable graph checkpoints remain in memory.

Train the optional labor-duration models from the repo root:

~~~powershell
.venv/Scripts/python.exe -m backend.app.ml.train_triage --output backend/app/ml/artifacts
~~~

On Linux use `.venv/bin/python`. `DATA_PATH` selects an existing CSV; unset or missing files use deterministic synthetic data calibrated to shop floor flat-rate labor distributions. Invalid existing CSVs fail explicitly.

* **Exact schema:** `opened_at,skill,service_category,vehicle_age_years,mileage_km,tier,labor_minutes`
* **Valid domains:** timezone-qualified ISO dates, one of the **seven** shop skills (`LUBE`, `BRAKES`, `SUSPENSION`, `ENGINE`, `TRANSMISSION`, `EV`, `GENERAL`), `service_category` (`routine|noise|fault|overheating`), `tier` (`urgent|waiter|dropoff`), and positive labor-only minutes excluding parts delays.
* **Dataset audit note:** Public 135k-row auto-repair turnaround datasets (such as the Kaggle Auto Repair Work Order Timeliness CSV) were evaluated and excluded because their target measures multi-hour lot turnaround (`336-900 min` medians) with uniform distributions across all fault types rather than bay-level hands-on labor. `DATA_PATH` remains ready for real dealership DMS flat-rate exports.
* **Guardrails:** Missing or failed inference falls back to deterministic rule durations. Parts remain catalog-validated LLM output with rule fallback and are never ML labels.

`POST /api/comms/telegram` accepts Telegram Update JSON, for example `{"update_id":1,"message":{"chat":{"id":42},"text":"oil change"}}`. When `TELEGRAM_WEBHOOK_SECRET` is configured, send the matching `X-Telegram-Bot-Api-Secret-Token` header; otherwise no header is required. Non-text updates return 200 unchanged. `TELEGRAM_BOT_TOKEN` enables optional `sendMessage` replies; unset means no outbound calls.

The build specification is [docs/SSOT.md](docs/SSOT.md), contributor rules are in [AGENTS.md](AGENTS.md), and implementation details are in [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

## Local Setup

Prerequisites: Python 3.12 (CI uses 3.12.12), Node.js 22 (22.14.0 or newer), npm, and GNU Make (or run the Python/npm commands directly).

From the repository root:

~~~sh
python -m venv .venv
# macOS/Linux
.venv/bin/python -m pip install -r requirements.txt
# Windows PowerShell: use this instead of the preceding pip command
.venv/Scripts/python.exe -m pip install -r requirements.txt
npm ci
make dev
~~~

Open `http://localhost:3000` and `http://localhost:8000/health`. Health responds with `{"status":"ok","state_version":0,...}`. Stop both apps with `Ctrl+C`. The backend runs one worker; restart after backend edits, while the frontend uses Next.js hot reload.

No environment file is required for local offline mode. Optionally copy [.env.example](.env.example) to `.env`; the local backend launcher loads it when present. Never commit credentials.

## Commands

| Command | Current behavior |
| --- | --- |
| `make dev` | Start backend on 8000 and frontend on 3000; stop both if either exits. |
| `make test` | Run backend, solver, and benchmark tests with pytest. |
| `make lint` | Run Ruff lint/format checks, ESLint, and TypeScript checking. |
| `make build` | Build the frontend for production. |
| `make seed` | Reset the running local backend to the 10:30 seeded day. |
| `make bench` | Run the paired 100-day benchmark. |

`npm run dev` also starts both apps when Make is not available.

## Containers and CI

With Docker Engine and Compose v2 installed, run `docker compose up --build` (the frontend waits for the backend health check; stop with `docker compose down`). Production deployment uses `backend/Dockerfile` on Render and `frontend/` on Vercel.

[GitHub Actions](.github/workflows/ci.yml) installs pinned dependencies and runs `make lint`, `make test`, and `make build` on pushes and pull requests.

## Manager, Customer & Technician Views

Open `http://localhost:3000` (or `https://dispatch-orchestrator.vercel.app`). For a backend-free preview, open `/?mock=1`. The board retains the last valid schedule during planning/reconnection and shows a retry banner on API errors. The role selector switches Manager, Customer, and Technician workspaces using one shared state connection.

* **Customer:** Chat accepts symptoms and displays versioned same-day slot chips and the next-day follow-up option. Choose the matching demo customer ID (no authentication in prototype).
* **Technician:** Cards expose `Start`, `+30m`, and `Complete` with an explicit action-time tick field (`Complete` requires a time after the job's start). Actions may pause for manager approval.
* **Manager:** Shop controls provide six chaos presets, autonomy guardrails, and a confirmed reset. Agent activity offers `Approve`/`Reject`, schedule diffs, and intake-only `Edit & Re-solve`. Stale candidates disable `Approve` while remaining rejectable. Reset restores the 10:30 baseline while keeping `state_version` strictly increasing.

Defaults are `NEXT_PUBLIC_API_URL=http://127.0.0.1:8000` and `NEXT_PUBLIC_WS_URL=ws://127.0.0.1:8000`. Put local public overrides in `frontend/.env.local` and restart Next.js.

## Backend Event Examples

The shop starts at 10:30 (tick 30). Send optional `event_tick` integers to advance the virtual clock; omitted ticks keep it fixed. All API time fields are labelled ticks except explicitly named minute fields such as `delay_minutes`.

~~~powershell
'{"type":"URGENT_WALK_IN","event_tick":31}' | curl.exe -sS -H "Content-Type: application/json" --data-binary "@-" http://localhost:8000/api/events/chaos
curl.exe -sS http://localhost:8000/api/shop/state
~~~

`POST /api/events/chaos` returns `202` immediately with a prospective version; after 500 ms without another event, the graph plans a private candidate. Low-impact changes commit automatically; higher-impact candidates pause without changing live shop state until approved via `POST /api/hitl/{approval_id}/resume`.

WebSocket clients connect to `/ws` (`ws://` locally, `wss://` in production) and receive `{"type": "...", "payload": {...}}` envelopes. Run `.venv/Scripts/python.exe scripts/check_backend.py` on Windows (`.venv/bin/python scripts/check_backend.py` on Linux) to start an isolated server and verify REST mutation and WebSocket delivery end-to-end.
