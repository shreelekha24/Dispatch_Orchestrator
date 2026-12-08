# Dispatch Orchestrator

**Autonomous Appointment & Dispatch Orchestrator for Automotive Service Operations**

[![Live Frontend](https://img.shields.io/badge/Live%20Demo-Vercel-000000?logo=vercel)](https://dispatch-orchestrator.vercel.app)
[![Live Backend](https://img.shields.io/badge/API-Render-46E3B7?logo=render&logoColor=000)](https://dispatch-orchestrator.onrender.com/docs)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-App%20Router-000000?logo=nextdotjs)](https://nextjs.org/)
[![OR-Tools CP-SAT](https://img.shields.io/badge/Solver-OR--Tools%20CP--SAT-4285F4)](https://developers.google.com/optimization)
[![LightGBM](https://img.shields.io/badge/ML-LightGBM%20Quantile-009688)](https://lightgbm.readthedocs.io/)

Dispatch Orchestrator is a real-time service-bay scheduling and disruption-healing platform. It combines **Google OR-Tools CP-SAT** constraint optimization, **LangGraph** human-in-the-loop (HITL) multi-agent orchestration, **OpenRouter** LLM symptom intake & parts extraction (with deterministic rule fallback), **LightGBM** P50/P80 labor-duration quantile boosters, **Upstash Redis** state persistence, and a live **Next.js** WebSocket control tower.

---

## Live Deployment

| Service | Endpoint | Purpose |
| --- | --- | --- |
| **Control Tower UI (Vercel)** | https://dispatch-orchestrator.vercel.app | Live Manager, Customer & Technician workspace (`/?mock=1` for offline preview) |
| **Dispatch API (Render)** | https://dispatch-orchestrator.onrender.com | FastAPI REST + WebSocket (`wss://`) backend |
| **Health Check** | https://dispatch-orchestrator.onrender.com/health | Live service status & monotonic `state_version` |
| **OpenAPI Docs** | https://dispatch-orchestrator.onrender.com/docs | Interactive Swagger documentation |

---

## Key Features

1. **Predictive Repair Triage** — Parses free-text customer symptoms via OpenRouter LLM (with deterministic fallback) and estimates hands-on bay duration (`P50` / `P80` ticks) using native LightGBM quantile boosters across 7 shop skills.
2. **Proactive Parts & Inventory Gate** — Validates extracted replacement parts against the shop catalog and checks stock readiness before scheduling, preventing bay starvation and mid-job stalls.
3. **Mathematical Conflict-Free Solver** — Uses Google OR-Tools CP-SAT to schedule 8 service bays, technician skills, staggered lunches, and locked in-progress jobs with zero double-booking.
4. **Risk-Tiered Manager Approvals (HITL)** — Automatically commits low-impact schedule shifts (`<= 15 min`) while pausing high-impact, parts-constrained, or costly re-plans in LangGraph for Manager approval, rejection, or intake edit & re-solve.
5. **Real-Time Gantt Dispatch Board** — Streams versioned schedule updates over WebSockets (`wss://`) with unified role switching across **Manager**, **Technician**, and **Customer** views.
6. **Automated Customer Communication** — Generates grounded plain-English schedule explanations and up to two validated, versioned same-day slot offers (plus an explicit next-day queue option) across Web Chat and Telegram.

---

## System Architecture

~~~mermaid
flowchart LR
    A["Customer Chat / Telegram /<br/>Chaos & Shop Events"] --> B["500ms Debounce<br/>& State Lock"]
    B --> C["LangGraph Intake<br/>+ OpenRouter LLM<br/>+ LightGBM P50/P80 Triage"]
    C --> D["Parts & Inventory Gate<br/>(Catalog Validation<br/>& Stock Ready-Time)"]
    D --> E["OR-Tools CP-SAT<br/>Candidate Solver<br/>+ Bay Coloring"]
    E --> F{"Risk-Tiered<br/>Impact Gate"}
    F -->|"Low Impact (<=15m)"| G["Auto-Approve<br/>& Commit"]
    F -->|"High Impact / Large Shift /<br/>Parts Constraint"| H["Manager HITL Gate<br/>(Approve / Reject /<br/>Edit & Re-solve)"]
    G --> I["Grounded Diff<br/>Explainer"]
    H -->|"Approved"| I
    I --> J[("Upstash Redis<br/>State & Audit Store")]
    J --> K["WebSocket Broadcast<br/>Control Tower Gantt<br/>+ Customer Slot Offers"]
    K -. "Customer Slot Reply /<br/>Tech Update" .-> A
~~~

---

## Execution Workflow

~~~mermaid
sequenceDiagram
    autonumber
    participant Event as Customer / Shop Event
    participant Triage as Triage (LLM + LightGBM)
    participant Parts as Parts Gate (Stock Check)
    participant Solver as Solver (OR-Tools CP-SAT)
    participant Gate as Approval (Risk-Tiered)
    participant Tower as Dispatch Control Tower

    Event->>Triage: Symptom text, walk-in, or chaos event
    Triage->>Parts: Classified skill, tier, catalog parts & P50/P80 duration
    Parts->>Solver: Verified parts ready-time & constraints
    Solver->>Gate: Conflict-free candidate plan + schedule diff

    alt Low impact (<= 15 min shift)
        Gate->>Tower: Auto-commit plan + grounded diff
    else High impact / large shift / parts delay
        Gate-->>Tower: Pause candidate for Manager Approve / Reject / Edit
        Tower->>Gate: Manager approval decision
        Gate->>Tower: Commit approved plan + increment state_version
    end

    Tower-->>Event: Live Gantt update + ETA & up to 2 validated same-day slots
    Note over Event,Tower: Customer slot selection or technician update restarts the loop
~~~

---

## Tech Stack & Architecture Layers

| Layer | Technology | Role in Production |
| --- | --- | --- |
| **Frontend** | Next.js (App Router), React, TypeScript, Tailwind CSS | Responsive Gantt Control Tower, Manager/Tech/Customer role switcher, Chaos Simulator, HITL approval threads, and offline `?mock=1` preview |
| **AI & Triage Core** | LangGraph, OpenRouter (`openrouter/free` + fallback), LightGBM (`4.7.0`) | Stateful HITL agent orchestration, structured symptom & parts extraction with deterministic rule fallback, and native text P50/P80 labor-duration quantile boosters |
| **Optimization Engine** | Google OR-Tools (CP-SAT) | Exact conflict-free scheduling across 8 bays, 7 skills, technician shifts/lunches, locked in-progress ROs, and parts arrival constraints |
| **Backend & Real-Time** | FastAPI, Uvicorn (single worker), WebSockets (`wss://`) | Async event debouncing (500 ms), versioned state APIs, live WebSocket broadcast, and optional Telegram webhook intake |
| **Persistence & Extensibility** | Upstash Redis REST API (`STATE_STORE=redis`), Docker | Survives backend restarts for shop snapshots, audit logs, and review metadata; pluggable DMS interface & durable PostgreSQL checkpointing planned for production DMS rollout |
| **Deployment & CI** | Vercel, Render (`backend/Dockerfile`), GitHub Actions | Automated `ruff`, `pytest` (448 tests), `eslint`, TypeScript typecheck, and Next.js production build checks on push/PR |

---

## Intelligent Control Tower & Self-Healing Dispatch

### Three Pillars of the Live Experience
* **Dynamic Visual Schedule:** Live view of all **8 service bays** (5 standard, 2 heavy-lift, 1 EV), **7 technician skills**, staggered lunch windows, and locked in-progress repair orders.
* **Self-Healing Automation:** Automatically absorbs walk-ins, parts delays, technician overruns, and blocked bays without double-booking or breaking locked work.
* **Transparent AI Reasoning:** Every candidate shift is paired with a grounded schedule diff and plain-English explanation before or upon commit.

### How the System Heals Disruptions
* **Urgent Walk-In:** Safety keywords trigger urgent priority; parts are pre-checked, an eligible bay/technician is assigned, and existing waiters are protected within risk guardrails.
* **Parts Delay (+90 min):** The delayed RO shifts past the new parts ready-time while shorter queued jobs backfill the vacated bay slot to preserve utilization.
* **Bay Obstruction:** Affected work reroutes automatically around the blocked bay while keeping in-progress jobs locked and technician lunches staggered.

---

## Role Workspaces

Switch between all three workspaces from the top bar using one shared WebSocket state stream:

* **Manager:** Interactive Gantt board, KPI strip (planned utilization & scheduled revenue derived from committed assignments), Shop Controls (6 chaos presets, autonomy guardrails, confirmed Reset to `10:30` baseline), and Agent Activity (`Approve`, `Reject`, schedule diffs, and intake-only `Edit & Re-solve`). Stale candidates disable `Approve` while remaining rejectable.
* **Customer:** Natural-language symptom chat returning up to two versioned same-day slot chips (`option: 1 | 2`) or an explicit `"next_day"` follow-up queue when capacity or parts prevent same-day options.
* **Technician:** Active repair order cards exposing `Start`, `+30m` overrun, and `Complete` with an explicit action-time tick field (`Complete` requires a tick after job start).

---

## ML Triage Model & Dataset Audit

Train the optional labor-duration P50/P80 boosters from the repository root:

~~~powershell
# Windows PowerShell
.venv/Scripts/python.exe -m backend.app.ml.train_triage --output backend/app/ml/artifacts

# macOS / Linux
.venv/bin/python -m backend.app.ml.train_triage --output backend/app/ml/artifacts
~~~

* **Schema:** `opened_at,skill,service_category,vehicle_age_years,mileage_km,tier,labor_minutes`
* **Valid Domains:** Timezone-qualified ISO-8601 timestamps; 7 shop skills (`LUBE`, `BRAKES`, `SUSPENSION`, `ENGINE`, `TRANSMISSION`, `EV`, `GENERAL`); `service_category` (`routine|noise|fault|overheating`); `tier` (`urgent|waiter|dropoff`); positive labor-only minutes excluding parts wait delays.
* **Chronological Validation:** Strict 80/20 non-overlapping chronological holdout with pinball loss and MAE recorded in `backend/app/ml/artifacts/model_card.json`.
* **Public Dataset Audit Note:** Public 135k-row auto-repair turnaround datasets (e.g., the Kaggle Auto Repair Work Order Timeliness CSV) were profiled and intentionally excluded because their target measures multi-hour lot turnaround (`336-900 min` medians) with uniform distributions across all fault types rather than bay-level hands-on labor. `DATA_PATH` remains ready for direct ingestion of real dealership DMS flat-rate exports.
* **Safety Guardrails:** Native LightGBM text boosters (`p50.txt`, `p80.txt`) require zero pickle deserialization; any missing artifact or invalid prediction falls back cleanly to deterministic rule durations. Parts are always catalog-validated LLM/rule outputs and never ML labels.

---

## Backend Integrations & Configuration

Defaults remain offline for deterministic local development and testing (`STATE_STORE=memory`, `LLM_ENABLED=false`, no Telegram token):

* **Upstash Redis / Redis:** Set `STATE_STORE=redis` with `UPSTASH_REDIS_URL` + `UPSTASH_REDIS_TOKEN` (REST takes precedence) or `REDIS_URL=redis://...` / `rediss://...`. Run a single backend worker (`--workers 1`). Shop snapshots and review metadata survive restarts; unresolved approvals are marked stale because executable LangGraph checkpoints remain in memory.
* **OpenRouter LLM:** Set `LLM_ENABLED=true` with `OPENROUTER_API_KEY`, `OPENROUTER_BASE_URL`, `OPENROUTER_MODEL`, and `OPENROUTER_FALLBACK_MODEL`. Empty keys, timeouts, or malformed JSON automatically fall back to deterministic rules.
* **Telegram Webhook:** `POST /api/comms/telegram` accepts standard Telegram Update JSON (e.g., `{"update_id":1,"message":{"chat":{"id":42},"text":"oil change"}}`). Configure optional `TELEGRAM_WEBHOOK_SECRET` (`X-Telegram-Bot-Api-Secret-Token` header verification) and `TELEGRAM_BOT_TOKEN` (outbound `sendMessage` replies).

---

## Local Setup

**Prerequisites:** Python 3.12 (`3.12.12` in CI), Node.js 22 (`>= 22.14.0`), npm, and GNU Make (optional).

~~~sh
python -m venv .venv

# macOS / Linux
.venv/bin/python -m pip install -r requirements.txt

# Windows PowerShell
.venv/Scripts/python.exe -m pip install -r requirements.txt

npm ci
make dev
~~~

* **Frontend:** http://localhost:3000 (defaults to `NEXT_PUBLIC_API_URL=http://127.0.0.1:8000` and `NEXT_PUBLIC_WS_URL=ws://127.0.0.1:8000`; override in `frontend/.env.local`).
* **Backend Health:** http://localhost:8000/health -> `{"status":"ok","state_version":0,...}`.
* Optionally copy `.env.example` to `.env` for local overrides. Never commit `.env` or secrets.

### Commands

| Command | Behavior |
| --- | --- |
| `make dev` | Start FastAPI backend (`:8000`) and Next.js frontend (`:3000`); stop both if either exits. |
| `make test` | Run backend, solver, agent, and benchmark tests via `pytest`. |
| `make lint` | Run Ruff lint/format checks, ESLint, and TypeScript typechecking. |
| `make build` | Build the Next.js frontend for production. |
| `make seed` | Reset the running local backend to the `10:30` baseline. |
| `make bench` | Run the paired 100-day benchmark suite. |

*(Use `npm run dev` when GNU Make is unavailable.)*

### Docker & Verification

~~~sh
# Local full-stack containers
docker compose up --build

# Isolated end-to-end REST + WebSocket smoke check (Windows PowerShell)
.venv/Scripts/python.exe scripts/check_backend.py
~~~

### Quick API Example

The seeded shop starts at `10:30` (`tick 30`; 5-minute ticks):

~~~powershell
'{"type":"URGENT_WALK_IN","event_tick":31}' | curl.exe -sS -H "Content-Type: application/json" --data-binary "@-" http://localhost:8000/api/events/chaos
curl.exe -sS http://localhost:8000/api/shop/state
~~~

---

## Documentation

* **Build Specification:** [docs/SSOT.md](docs/SSOT.md)
* **Implementation Notes:** [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)
* **Contributor Rules:** [AGENTS.md](AGENTS.md)
* **Build Specification:** [docs/SSOT.md](docs/SSOT.md)
* **Implementation Notes:** [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)
* **Contributor Rules:** [AGENTS.md](AGENTS.md)
