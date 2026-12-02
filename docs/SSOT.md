# SSOT: Build spec for the 7-day prototype

Autonomous Appointment & Dispatch Orchestrator. A real-time, self-healing dispatch system for a dealership service department.
Principle: the LLM handles language, OR-Tools CP-SAT decides the schedule, and every change is explained from a solver diff.

## 1. Scope

**MUST (build first)**
- CP-SAT solver, an independent validator, and tests
- Shop state, events, 6 chaos triggers, WebSocket updates
- Live Gantt board, agent reasoning terminal, KPI strip, role switcher
- Human approval gate (risk-tiered), grounded explanations
- Customer chat with 2 reschedule slot offers when a job is bumped
- Benchmark script, deploy (Vercel + Render), docker-compose, README

**SHOULD (the deck promises these, so build after MUST)**
- LightGBM P50/P80 duration model
- Redis (Upstash) for the state version and the 500 ms debounce
- Telegram bot webhook
- Technician mobile view
- Postgres (Supabase) persistence

**CUT:** SHAP, multi-day planning, real authentication, real DMS or IoT hardware.

If a SHOULD item is not built, the demo must not claim it. The code keeps an interface for it instead (for example `StateStore`).

## 2. Stack and repo layout

- Frontend: Next.js (App Router), TypeScript, Tailwind. Display-only Gantt built with CSS grid.
- Backend: FastAPI (`uvicorn --workers 1`), LangGraph, OR-Tools, pydantic v2, SQLAlchemy, LightGBM (SHOULD).
- LLM: OpenRouter through the OpenAI SDK (`base_url=https://openrouter.ai/api/v1`). Model name comes from `LLM_MODEL` in `.env`.
- State: `StateStore` interface. `InMemoryStateStore` is the default and `RedisStateStore` is a SHOULD.
- Database: `DATABASE_URL`. SQLite locally and Supabase Postgres (Session Pooler, port 5432) in production.
- Deploy: Vercel (frontend), Render (backend, 512 MB RAM, one worker), plus `docker-compose.yml` for local fallback.

```
/frontend            Next.js app
/backend/app
  main.py            FastAPI, /ws, /health
  api/               routers
  solver/            greedy_seed.py, cpsat_solver.py, validator.py, diff.py
  agents/            graph.py, nodes/
  llm/adapter.py     OpenRouter + fallback
  ml/                predictor.py, train_triage.py
  adapters/          dms.py (mock), comms.py
  state/             store.py, memory.py, redis_store.py
  sim/               scenarios.py
/backend/tests
/benchmarks          run_benchmark.py, output/
/docs                SSOT.md, HOW_IT_WORKS.md
```

## 3. Shop model

- Operating day 08:00 to 17:00 = 540 minutes = **108 ticks of 5 minutes** (tick 0 = 08:00). Horizon `H = max(close, max end of locked jobs + 12 ticks)`.
- Bays: B1 to B5 STANDARD, B6 to B7 HEAVY_LIFT, B8 EV_CHARGER.
  - STANDARD jobs may use any bay (prefer standard bays so specialist bays stay free).
  - HEAVY_LIFT jobs need B6 or B7. EV jobs need B8.
- Customer types and priority: URGENT_WALK_IN (180000), WAITER (90000), DROP_OFF (15000).
- Promised time `D_j`: urgent = arrival + P80 + 45 min. Waiter = arrival + P80 + 35 to 65 min. Drop-off = 17:00.
- Ready time `r_j = max(customer arrival, parts ETA, now)`.
  - Parts local: ready now.
  - Parts at sister store: ready at now + 60 to 120 min.
  - OEM backorder of 24 hours or more: job is not scheduled today (`y_j = 0`) and goes to the next-day queue.
- Technician break: one 45-minute flexible interval per technician inside a policy window (see seed data).

## 4. Solver spec (backend/app/solver)

**Variables (per job j, per compatible technician t)**
- `y_j` boolean: scheduled today.
- `x_jt` boolean, with `sum_t x_jt = y_j`.
- `start_j` integer ticks. `d_j = sum_t d_jt * x_jt`, where `d_jt` is the P80 duration in ticks scaled by the technician's efficiency.
- One constant-size optional interval per (j, t): `NewOptionalIntervalVar(start_j, d_jt, end_j, x_jt)`. No per-bay variables.

**Hard constraints**
1. Skill: only technicians whose skills cover the job.
2. Shift and readiness: if `x_jt` then `start_j >= max(now, r_j, shift_start_t)` and `end_j <= shift_end_t`.
3. Technician no-overlap: `AddNoOverlap` over that technician's optional intervals plus a flexible break interval (45 min, start free inside the break window).
4. Locked jobs: `IN_PROGRESS` jobs are fixed (same technician, start and end, `y_j = 1`). Only `STALLED_PARTS` unlocks them.
5. Bay capacity with three `AddCumulative` constraints using the technician intervals plus fixed intervals for locked jobs and IoT bay blocks:
   - active EV jobs + blocked EV bays <= number of EV bays
   - active HEAVY jobs + blocked heavy bays <= number of heavy bays
   - all active jobs + all blocked bays <= total bays
6. After solving, assign concrete bays with a left-to-right interval-coloring pass. Order: EV, then HEAVY, then STANDARD. Tie-break by previous bay, then exact equipment match, then lowest bay index.

**Objective (integers)**
Maximize `sum (100*R_j + P_j) * y_j`, minus flow time `lambda_j * (end_j - r_j)` (high for urgent and waiter, small for drop-off), minus tardiness `mu_j * max(0, end_j - D_j)`, minus nervousness `beta * |start_j - prev_start_j| + theta * technician_switch_j` for jobs already in the previous schedule. Every job has the soft `y_j`, so overbooking bumps the lowest-priority drop-off instead of failing.

**Solve policy**
- Seed with a feasible greedy schedule and pass it with `AddHint`.
- `max_time_in_seconds` 0.5, `relative_gap_limit` 0.015, report `solve_time_ms` and `optimality_gap_pct`.
- UNKNOWN (timeout): retry once with 3x time, then commit the validated greedy seed. Never throw a 500.
- INFEASIBLE: relaxation ladder. Level 1 widens break windows (11:00 to 15:30) and makes breaks optional with a large penalty. Level 2 unlocks only the bay of a locked job that collides with a new IoT block. Level 3 allows non-completed jobs to defer (`y_j = 0`).
- Concurrency guard: read `state_version` before solving and compare before committing. If it changed, discard the result and re-solve on the latest state.

**Independent validator** (`validate_schedule`, no shared code with the model): re-checks skills, shifts, readiness, locked jobs, no technician overlap, break inside window and no double-booked bays. Must return zero violations on every schedule the app commits.

## 5. Events and API

Chaos and event types: `URGENT_WALK_IN`, `PARTS_DELAY`, `NO_SHOW`, `JOB_OVERRUN` (+30 min), `TECH_ABSENT`, `IOT_BAY_BLOCK`. Technician actions: `START`, `COMPLETE`, `ADD_30M_OVERRUN`.

Burst control: coalesce events within a 500 ms debounce window, increment a monotonic `state_version`, run one solve.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness and `state_version` (used to warm Render) |
| `GET /api/shop/state` | Full state for page load or reconnect |
| `POST /api/comms/inbound` | Customer chat message or slot reply |
| `POST /api/comms/telegram` | Telegram webhook (SHOULD) |
| `POST /api/events/chaos` | Fire a chaos trigger |
| `POST /api/tech/action` | Technician START, COMPLETE or +30 min |
| `POST /api/hitl/{thread_id}/resume` | Manager approve, edit or reject |
| `PATCH /api/settings/autonomy` | Auto-approve threshold (default 15 min) |
| `POST /api/shop/reset` | Reload the seeded day |
| `WS /ws` | Pushes `SCHEDULE_UPDATED`, `AGENT_LOG`, `HITL_REQUIRED`, `CUSTOMER_MESSAGE`, `KPI_UPDATE` |

`SCHEDULE_UPDATED` payload: `state_version`, `solve_time_ms`, `optimality_gap_pct`, `relaxation_level`, `assignments[]`, `tech_lunches[]`, `bay_blocks[]`, `unscheduled_ids[]`, and `diff {newly_scheduled, moved, bumped}`.

## 6. Agents (LangGraph)

Graph: `intake -> triage -> inventory -> risk_gate -> [approval interrupt] -> solver -> explain -> customer`.

- **intake**: LLM turns text into `{intent, customer_type, symptoms, vehicle}`. Safety-critical words (overheating, no brakes, no start, EV high-voltage fault) force URGENT_WALK_IN. Fallback: keyword parser.
- **triage**: duration P50/P80, required skill, bay type, parts list. Rule table first. LightGBM when the model file exists. Label synthetic training data as synthetic.
- **inventory**: mock `DMSAdapter` with local, sister-store and OEM stock. Sets `r_j` and drafts a transfer.
- **risk_gate**: auto-approve if the largest shift of any existing job is <= 15 minutes, no waiter SLA is broken, no drop-off is bumped, and parts cost is under the threshold. Otherwise `interrupt()` for manager approval.
- **solver**: runs the solver and commits the schedule and the diff.
- **explain**: LLM narrates only the facts in the diff. Fallback: template. Reject any output containing a time or job id not in the diff.
- **customer**: for each bumped job, offer 2 open slots. A reply (for example "Option 2") books the slot and triggers a re-solve.

Checkpointer: `MemorySaver` first, Postgres saver if time allows. All steps are logged as `AGENT_LOG`.

## 7. UI spec (Next.js)

- Top bar: role switcher (Manager, Technician, Customer) and KPI strip (ROs completed, revenue protected, waiter SLA, tech utilization, last solve ms and gap, hard violations).
- Manager view: Gantt (rows = bays, 08:00 to 17:00, 30-minute grid lines). Cards colored by type (urgent red, waiter amber, drop-off blue, locked padlock/outline, flexible lunch grey, IoT block hatched). Click a card for P50/P80, parts status and last move reason.
- Right sidebar: six chaos buttons, autonomy slider, reset button.
- Bottom drawer: agent reasoning terminal streaming `AGENT_LOG`.
- Approval modal on `HITL_REQUIRED`: symptoms, P50/P80, parts list (editable), stock badge, Approve and Reject.
- Technician view (SHOULD): current job, next job, lunch window, Start, +30m, Complete.
- Customer chat: messages, quick-reply chips for slot offers.
- Connection indicator and a "solving" spinner. Never show a blank board.

## 8. Seed data (placeholders, tune so the day is loaded but feasible)

Technicians (break window, efficiency):

| ID | Tier | Skills | Efficiency | Break window |
|---|---|---|---|---|
| T1 | Master EV | EV, TRANSMISSION, ENGINE, BRAKES, LUBE | 0.85 | 11:45 to 13:30 |
| T2 | Senior | ENGINE, BRAKES, SUSPENSION, LUBE | 0.95 | 11:45 to 13:30 |
| T3 | Senior | TRANSMISSION, BRAKES, LUBE | 1.00 | 12:15 to 14:00 |
| T4 | Intermediate | BRAKES, SUSPENSION, LUBE | 1.05 | 12:15 to 14:00 |
| T5 | Junior | LUBE | 1.15 | 11:45 to 13:30 |
| T6 | Junior | LUBE | 1.15 | 12:15 to 14:00 |

Repair orders at demo start (clock 10:30): RO-01 30k service (in progress), RO-02 brake pads (in progress), RO-03 transmission service (in progress, heavy bay), RO-04 oil change (waiter), RO-05 AC repair, RO-06 tire rotation (waiter), RO-07 suspension fix, RO-08 EV battery check (waiter), RO-09 wheel bearing, RO-10 coolant flush, RO-11 brake rotors (waiter, parts at sister store, ready +90 min), RO-12 EV charger fault, RO-13 water pump (parts at sister store, ready +120 min), RO-14 axle repair (heavy). Each has P50/P80, revenue and arrival time in `seed.json`.

Inventory: local (brake pads, filters, coolant hose, tires), sister store (rotors 90 min, water pump 120 min), OEM (valve body, 24 hours or more).

## 9. Demo script (about 5 minutes)

1. Calm board: Gantt, lunches, KPI strip at 0 violations, role switcher, autonomy slider.
2. Chat: "My engine is overheating and smoking, pulling in now." Terminal streams intake, triage, parts gate, approval modal. Approve. Board re-weaves and the explanation narrates the exact move.
3. Parts delay (90 min) then technician +30m overrun: stalled car clears, a quick job fills the gap, lunch slides with no overlap.
4. IoT oil spill blocks a bay: hatched block appears and work reroutes.
5. A bumped drop-off gets 2 slots in chat. Click one to close the loop. Close on the benchmark.

## 10. Benchmark and acceptance tests

Benchmark (`benchmarks/run_benchmark.py`): 100 paired simulated days (seeds 1001 to 1100), same shop and same disruptions for three policies: static calendar, greedy advisor, CP-SAT. Workload 20 to 24 prebooked ROs plus 2 to 4 walk-ins. Randomness: lognormal duration overruns, 12% no-shows, parts delays (75% sister store 60 to 120 min, 25% OEM), 25% daily chance of a 60-minute IoT block, 15% daily chance of a technician absence. Guard: a queued job cannot start until its technician and bay are physically free.
Metrics: completed ROs per day, daily revenue, waiter and urgent SLA (finished by `D_j`), average tardiness of completed ROs, technician productive utilization, schedule churn (start shifts >= 15 min or technician changes), hard violations, solve ms (median and P95). Output `benchmarks/output/summary.json` and a CSV.

Acceptance:
- Solver: unit tests per hard constraint, 300 random instances with zero validator violations, performance test with median and P95 recorded.
- Scenario tests: walk-in, parts delay, no-show, overrun, technician absence, IoT block.
- Concurrency: 3 events within 400 ms produce one solve. A stale solve is discarded.
- Approval: the graph pauses and resumes. `LLM_ENABLED=false` still runs the full demo.
- Benchmark: CP-SAT has zero violations and is at least as good as greedy on completed ROs and revenue. Report the real numbers, and update the pitch if they differ.
