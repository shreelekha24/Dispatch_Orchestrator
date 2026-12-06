# Dispatch Orchestrator

## Optional Step 2 backend integrations

Defaults remain offline: `STATE_STORE=memory`, `LLM_ENABLED=false`, and no Telegram token.
Set `STATE_STORE=redis` with `REDIS_URL=redis://...` / `rediss://...`, or set
`UPSTASH_REDIS_URL=https://...` and `UPSTASH_REDIS_TOKEN` for REST. The latter
has precedence. Use one backend worker. Review metadata survives restart, but
unresolved approvals become stale because executable graph checkpoints remain
in memory; durable Postgres checkpoint recovery is not implemented here.

Train the optional labor-duration models from the repo root:

```powershell
.venv/Scripts/python.exe -m backend.app.ml.train_triage --output backend/app/ml/artifacts
```

On Linux use `.venv/bin/python`. `DATA_PATH` selects an existing CSV; unset or
missing files use deterministic synthetic data. Invalid existing CSVs fail explicitly.
The exact columns are `opened_at,skill,service_category,vehicle_age_years,mileage_km,tier,labor_minutes`.
Use timezone-qualified ISO dates, one of the six shop skills, service_category
`routine|noise|fault|overheating`, tier `urgent|waiter|dropoff`, and positive
labor-only minutes. The generated model card records ranges, provenance and
chronological holdout pinball/MAE. Set `TRIAGE_MODEL_DIR` to load the artifact
directory on startup. Missing/failed inference uses rule durations. Parts remain
catalog-validated LLM output with rule fallback; they are never ML labels.

`POST /api/comms/telegram` now accepts Telegram Update JSON, for example
`{"update_id":1,"message":{"chat":{"id":42},"text":"oil change"}}`.
When `TELEGRAM_WEBHOOK_SECRET` is configured, send the matching
`X-Telegram-Bot-Api-Secret-Token` header; otherwise no header is required.
Non-text updates return 200 unchanged. `TELEGRAM_BOT_TOKEN` enables optional
sendMessage replies; unset means no outbound calls. Keep secrets in your local
environment. Tests force offline defaults and allow only explicitly mocked transports.

Local prototype for the Autonomous Appointment & Dispatch Orchestrator.
The build specification is [docs/SSOT.md](docs/SSOT.md), and contributor rules
are in [AGENTS.md](AGENTS.md).

The backend includes the solver, benchmark, seeded shop state, debounced events,
REST endpoints and WebSocket updates. The frontend includes the Manager schedule,
KPI strip, approval/activity feed and offline mock mode.
Storage and LangGraph checkpoints are in-memory. Agents perform intake, rule-based
triage, mock inventory lookup, candidate solving, risk approval, grounded explanations
and same-day slot offers. Redis/Upstash storage, duration-only LightGBM artifacts,
OpenRouter and Telegram replies are optional. Durable database checkpoints remain planned.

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
| `make test` | Run backend, solver and benchmark tests with pytest. |
| `make lint` | Run Ruff lint/format checks, ESLint, and TypeScript checking. |
| `make build` | Build the frontend for production. |
| `make seed` | Reset the running local backend to the 10:30 seeded day. |
| `make bench` | Run the paired 100-day benchmark. |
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

## Manager View

Run `make dev` and open http://localhost:3000. For a backend-free preview, open
http://localhost:3000/?mock=1. The board retains the last valid schedule during
planning/reconnection and shows a retry banner on API errors. The role selector
switches Manager, Customer and Technician workspaces using one shared state connection.

Customer chat accepts symptoms and displays versioned same-day slot chips and the
next-day follow-up option. Choose the matching demo customer ID (this prototype
has no authentication). Technician cards expose Start, +30m and Complete, with
an explicit action-time tick field. Complete requires a time after the job's start.
Actions may pause for manager approval; switch back to Manager to resolve them.
Mock mode preserves all three views but disables mutations.

For the SSOT demo, send the overheating sentence from Customer, approve in Manager,
select an active RO for a 90-minute parts delay in Shop controls, use Technician
+30m on another active job, then block a bay. Resolve each pending approval before
the next scene. Customer slot offers appear for bumped/rescheduled jobs; choose a
current same-day chip or the explicit next-day queue. A lightly loaded seed does
not guarantee a bump, and no infeasible offer is fabricated for the demonstration.

Defaults are `NEXT_PUBLIC_API_URL=http://127.0.0.1:8000` and
`NEXT_PUBLIC_WS_URL=ws://127.0.0.1:8000`. Put public overrides in
`frontend/.env.local` and restart Next.js (rebuild for production); the root
backend environment file is not automatically loaded by Next.js. The state route
is proxied through Next.js to avoid cross-origin REST configuration; WebSocket
connections go directly to the backend. Never put secrets in public variables.

Open Shop controls for six chaos presets, autonomy guardrails and a confirmed
reset. Agent activity offers Approve/Reject, readable schedule diffs and intake-only
Edit & Re-solve. Pure approvals send only the decision. Stale candidates disable
Approve but remain rejectable while the backend marks them pending. Mock mode
disables all mutations. Reset restores the 10:30 baseline and keeps versions
increasing; historical thread entries may remain marked stale, never pending.
All WebSocket event types trigger state refresh,
including unversioned approval/agent events; lower state versions are ignored.
If the backend is restarted and its in-memory version counter resets, reload the
page to begin a new client session. Scheduled revenue and planned utilization
are derived from committed assignments, not realized revenue or actual labor.

Run `npm run test --workspace frontend`, `npm run typecheck --workspace frontend`
and `npm run build` for the frontend checks.

## Backend event examples

The shop starts at 10:30 (tick 30). Send optional `event_tick` integers to
advance the virtual clock; omitted ticks keep it fixed. Reset returns to tick 30
while the state version keeps increasing. All API time fields are labelled ticks,
except explicitly named minute fields such as `delay_minutes`.

With `make dev` running, this PowerShell example adds a synthetic urgent job:

```powershell
'{"type":"URGENT_WALK_IN","event_tick":31}' | curl.exe -sS -H "Content-Type: application/json" --data-binary "@-" http://localhost:8000/api/events/chaos
curl.exe -sS http://localhost:8000/api/shop/state
```

The POST returns 202 immediately with a prospective version; after 500 ms without
another event, the graph plans a private candidate. Low-impact changes commit
automatically; higher-impact candidates pause without changing live shop state.
Check `solving` and `threads` on the state endpoint for pending approvals.
OpenAPI request schemas are at http://localhost:8000/docs.

WebSocket clients connect to `ws://localhost:8000/ws` and receive
`{"type": "...", "payload": {...}}` envelopes. Reconnect via the full-state
endpoint; slow clients are disconnected rather than blocking the solve worker.
Run `.venv/Scripts/python.exe scripts/check_backend.py` on Windows
(`.venv/bin/python scripts/check_backend.py` on Linux) to start an isolated
server and verify curl, state mutation and a real WebSocket update automatically.

Send chat to `POST /api/comms/inbound` with `thread_id`, `customer_id` and
`text`. Safety keywords force urgent intake. Triage estimates and inventory
are deterministic rules and mock stock, not trained predictions or live DMS data.
Respond to `POST /api/hitl/{approval_id}/resume` with
`{"decision":"approve"}` or `{"decision":"reject"}`.
An edit with `modified_parts` or `priority_override` creates a newly reviewed
candidate; it does not implicitly approve it. Stale approvals return HTTP 409.

Customer messages include up to two validated same-day choices. Reply through
the inbound endpoint with `job_id`, `offer_version`, and `option` (1, 2, or
`"next_day"`), alongside the normal thread/customer/text fields. Offers are
versioned choices, not reservations; acceptance re-solves with the selected slot
fixed and uses the normal risk gate. If capacity or parts prevent two choices,
the message explicitly reports manager follow-up. Zero choices queues the RO;
no multi-day schedule is invented.

Copy [.env.example](.env.example) to `.env` to configure optional OpenRouter.
Keep `LLM_ENABLED=false` for deterministic operation and zero provider calls.
When enabled, supply `OPENROUTER_API_KEY`, `OPENROUTER_BASE_URL`,
`OPENROUTER_MODEL` and `OPENROUTER_FALLBACK_MODEL`. Model slugs are
configuration, not guaranteed provider availability. No Gemini key is required.
Empty keys, failures and invalid JSON fall back to deterministic behavior.
The full pytest suite disables network-backed LLM construction and uses mocks.
The Telegram endpoint accepts standard Updates with optional secret-header verification
and token-enabled replies, as described in the Step 2 configuration above.
