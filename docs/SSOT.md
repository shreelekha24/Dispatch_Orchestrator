# SSOT: Master prototype build specification

Authority: the supplied 33-page *Autonomous Appointment & Dispatch Orchestrator — Master Single Source of Truth*, reconciled on 2026-12-04. Its implementation blueprint is a 10-day plan. This file describes requirements, not verified implementation status. Benchmark figures and claims of built/live features in the source are historical source claims; they must be reproduced locally before being presented as this repository's results.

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

**Required prototype integrations (master pages 3 and 19–20)**
- LightGBM P50/P80 duration and overrun-risk model, trained offline on the referenced 135,678 public automotive work orders; chronological 80/20 split and post-event/parts-delay leakage removal. Keep the artifact below 5 MB and inference target below 10 ms. Dataset availability and results must be verified.
- Upstash Redis over HTTPS for state version, live resource status, autonomy policy, and 500 ms debounce
- Telegram bot webhook behind CommsAdapter, alongside primary in-app chat
- Technician mobile view
- Supabase Postgres persistence and LangGraph AsyncPostgresSaver checkpoints

**CUT:** SHAP, multi-day planning, real authentication, real DMS or IoT hardware.

Unimplemented items must not be claimed in the demo. Preserve adapter interfaces for staged implementation. Live Tekion integration, Kafka, AWS IoT/MQTT/ESP32 hardware, enterprise SSO, and WhatsApp Business belong to the enterprise roadmap.

## 2. Stack and repo layout

- Frontend: Next.js (App Router), TypeScript, Tailwind, @dnd-kit custom Gantt timeline. Native WebSockets connect directly to Render using `NEXT_PUBLIC_WS_URL`.
- Backend: FastAPI (`uvicorn --workers 1`), LangGraph, LangChain, OR-Tools, pydantic v2, SQLAlchemy, LightGBM. Avoid torch/transformers; deployment RAM budget is 512 MB.
- LLM: OpenRouter through the official OpenAI Python SDK, with environment-selected primary/fallback models and deterministic templates. This user-approved configuration supersedes the earlier Gemini/Groq integration plan. All calls retain AGENTS.md timeout, retry, schema-validation and disabled-LLM requirements.
- State: `StateStore` interface backed by Upstash Redis over HTTPS for the deployed prototype. In-memory substitutes may support isolated tests.
- Database: Supabase PostgreSQL via Supavisor Session Pooler on port 5432, including durable LangGraph checkpoints. Local substitutes must not be represented as the deployed database.
- Deploy: Vercel (frontend), Render (backend, 512 MB RAM, one worker), plus `docker-compose.yml` for local fallback.

```
/frontend            Next.js app
/backend/app
  main.py            FastAPI, /ws, /health
  api/               routers
  solver/            greedy_seed.py, cpsat_solver.py, validator.py, diff.py
  agents/            graph.py, nodes/
  llm/adapter.py     Provider failover + deterministic fallback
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
2. Shift and readiness: pending jobs require `start_j >= max(now, r_j, shift_start_t)` and `end_j <= shift_end_t`. Locked historical intervals retain their start and end; they are checked against original readiness and shift bounds, not the current clock.
3. Technician no-overlap: `AddNoOverlap` over that technician's optional intervals plus a flexible break interval (45 min, start free inside the break window).
4. Locked jobs: `in_progress` and `completed` jobs are fixed (same technician, historical start and end, `y_j = 1`). Only an explicit upstream STALLED_PARTS transition converts active work to pending; any immovable vehicle must retain a physical BayBlock.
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
- INFEASIBLE: Level 1 widens break windows (11:00 to 15:30) and makes breaks optional with an 80000 missed-break penalty. Level 2 unlocks only the bay of an in-progress job colliding with a new IoT block. Level 3 is a validated greedy circuit breaker, preserving all active/completed locks; pending jobs are already deferrable at every level. Impossible locked work returns a structured Manager HITL error with no schedule.
- Concurrency guard: read `state_version` before solving and compare before committing. If it changed, discard the result and re-solve on the latest state.

**Independent validator** (`validate_schedule`, no shared code with the model): re-checks skills, shifts, readiness, locked jobs, no technician overlap, break inside window and no double-booked bays. Must return zero violations on every schedule the app commits.

## 5. Events and API

### Approved deterministic clock policy (2026-12-04)

- Seed loading and reset initialize `now_tick = 30` (10:30); ticks are five minutes from 08:00.
- An event's optional `event_tick` advances the clock to `max(now_tick, event_tick)`. Omission leaves the clock unchanged. Only reset can move it backward; reset never resets `state_version`.
- START uses the explicit event tick, otherwise current now, and preserves any already-started historical start. Physical resource, skill, readiness and shift guards still apply.
- COMPLETE marks the job completed with end `max(start_tick + 1, event_tick if supplied else now_tick)`; resources are free from that end onward.
- OVERRUN adds the reported delay to the active locked end without implicitly advancing the clock. Minute delays round upward to five-minute ticks.
- The completed-end-at-or-before-now constraint remains mandatory. A same-tick completion whose minimum duration ends in the future cannot produce a valid committed schedule until explicit time catches up; surface structured manager review rather than silently move the clock.
- The current backend stage uses in-memory storage and LangGraph MemorySaver checkpoints. These are local prototype substitutes, not deployed Redis or durable database integrations.

Chaos and event types: `URGENT_WALK_IN`, `PARTS_DELAY`, `NO_SHOW`, `JOB_OVERRUN` (+30 min), `TECH_ABSENT`, `IOT_BAY_BLOCK`. Technician actions: `START`, `COMPLETE`, `ADD_30M_OVERRUN`.

Burst control: coalesce events within a 500 ms debounce window, increment a monotonic `state_version`, run one solve.

Risk-threshold settings are metadata, not scheduling events. PATCH autonomy persists immediately, advances the version only on a real change, preserves assignments and broadcasts AUTONOMY_UPDATED through AGENT_LOG for client hydration. It creates no graph run or approval. Existing queued event work is preserved and uses the new policy; old paused approvals remain protected by version checks. The current strict Policy schema contains no hard-constraint settings; unsupported overtime/buffer fields are rejected.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness and `state_version` (used to warm Render) |
| `GET /api/shop/state` | Full state for page load or reconnect |
| `POST /api/comms/inbound` | Customer chat message or slot reply |
| `POST /api/comms/telegram` | Telegram webhook through CommsAdapter |
| `POST /api/events/chaos` | Fire a chaos trigger |
| `POST /api/tech/action` | Technician START, COMPLETE or +30 min |
| `POST /api/hitl/{thread_id}/resume` | Manager approve, edit or reject |
| `PATCH /api/settings/autonomy` | Auto-approve threshold (default 15 min) |
| `POST /api/shop/reset` | Reload the seeded day |
| `WS /ws` | Pushes `SCHEDULE_UPDATED`, `AGENT_LOG`, `HITL_REQUIRED`, `CUSTOMER_MESSAGE`, `KPI_UPDATE` |

`SCHEDULE_UPDATED` payload: `state_version`, `solve_time_ms`, `optimality_gap_pct`, `relaxation_level`, `assignments[]`, `tech_lunches[]`, `bay_blocks[]`, `unscheduled_ids[]`, and `diff {newly_scheduled, moved, bumped}`.

## 6. Agents (LangGraph)

### Step 2 integration decisions (2026-12-05)

- Local default is `STATE_STORE=memory`; `redis` selects Redis TCP/TLS via `REDIS_URL` or Upstash HTTPS via `UPSTASH_REDIS_URL` plus `UPSTASH_REDIS_TOKEN`. Credentials are never embedded in code.
- Redis uses an atomic Lua compare-and-swap of the entire serialized snapshot, checked against the exact prior value, while updating the monotonic version, bay/technician hashes, offers and autonomy policy. Reset retains the existing increasing-version rule.
- `shop:debounce_lock` has a refreshed 500 ms TTL, consulted by the single solve worker. The deployed process still requires one Uvicorn worker; this is not a distributed event queue.
- Pending approval metadata is stored in `shop:pending_approvals` separately from live shop snapshots. MemorySaver execution checkpoints remain process-local; after restart unresolved metadata is marked stale and its IDs are not reused. Durable approval resumption still requires the planned Postgres checkpointer.
- Parts extraction is schema-validated language output restricted to the mock DMS catalog. Disabled/unavailable LLMs or invalid parts use the deterministic rule-table parts. LightGBM never predicts parts, skills, priorities or revenue.
- Duration training uses two LightGBM quantile objectives (0.5 and 0.8) on labor-only minutes, with chronological 80/20 validation. This stage does not train overrun risk. Available valid `DATA_PATH` CSVs are labeled dataset; otherwise deterministic synthetic work orders are labeled synthetic.
- Exact CSV columns are `opened_at,skill,service_category,vehicle_age_years,mileage_km,tier,labor_minutes`; accepted enums/ranges and raw holdout pinball/MAE metrics are exported in `model_card.json`. Extra/post-event columns are rejected. Inference uses documented age=5/mileage=60000 defaults until structured vehicle facts are supplied.
- Artifact predictions are checked for finite positive values, rounded upward to five-minute ticks, and clamped to `p80 >= p50`. Missing, incompatible or failing artifacts preserve the rule-table duration. Models use native text files, not pickle.
- Telegram accepts standard text Updates at the existing route, with optional constant-time `X-Telegram-Bot-Api-Secret-Token` verification. Non-message/non-text updates return 200 without mutation. Process-local update-ID deduplication handles retries; inbound messages use the same intake service as chat.
- Bot API replies use sendMessage only with an explicit `TELEGRAM_BOT_TOKEN`; failures do not raise into dispatch. Tests clear integration environment settings, block live SDK/Redis connections and unmocked HTTP, and use in-process fake Redis and mock Telegram responses.

### Approved OpenRouter configuration (2026-12-04)

- This implementation stage uses the official OpenAI Python SDK through `OPENROUTER_BASE_URL`, with explicit `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` and `OPENROUTER_FALLBACK_MODEL` settings. No Gemini key is required.
- `LLM_ENABLED=false` constructs no SDK client and makes no network requests. Missing/blank OpenRouter credentials warn and select deterministic fallback; shell OpenAI credentials are never used.
- The adapter disables SDK retries and makes at most two total attempts (primary, then fallback). Each has a 3.5-second ceiling inside an eight-second total budget, leaving time for validation. Responses use at most 400 tokens and request disabled reasoning where supported.
- Strict response-schema validation failure selects the deterministic result immediately. Provider errors, timeouts and rate limits try the configured fallback model first. Logs exclude credentials, input/output bodies and arbitrary exception text.

Graph: `intake -> triage -> inventory -> candidate solve -> risk_gate -> [approval interrupt] -> customer preparation -> atomic commit -> explain`. Candidate solving and customer preparation are side-effect-free with respect to live shop state.

### Approved customer offers and candidate transaction rules (2026-12-04)

- Customer displacement notices apply to changed start/end times or a lost slot, not same-time bay/technician swaps. Newly unscheduled work retains explicit capacity/backorder notices; unchanged unscheduled jobs do not repeatedly receive offers.
- On-demand rescheduling verifies customer ownership and pending status, excludes the RO's own allocation and its exact current time pair, then stores an offer using a version-checked metadata write without advancing state_version or changing the schedule.
- POST `/api/customer/orders/{ro_id}/reschedule-options` accepts `customer_id`, returns up to two choices and next-day fallback with `offer_version` equal to current state_version. Replies continue using the existing inbound atomic acceptance path.
- Customer panels scope orders/offers/messages strictly to owned ROs or an explicit matching customer_id. Unowned seeded ROs are not exposed as belonging to every customer.

- Search up to two individually validated same-day slot choices in chronological order, respecting readiness, skills, efficiency, technician/bay availability, lunch, blocks and the 17:00 horizon. Alternatives are choices, not simultaneous reservations. A rescheduled job's newly valid assignment may be one choice.
- Fewer than two choices includes a structured `INSUFFICIENT_SAME_DAY_SLOTS` notice with manager follow-up and a `next_day` queue option. Never invent a slot or create a multi-day plan. Zero available slots queues the unscheduled RO automatically.
- Queued pending ROs retain their IDs and move their ready bound past closing, with a separate deferred reason. Active/completed locks are never queued. Customer replies supply `job_id`, `offer_version` and `option` (1, 2 or `next_day`); `Option 1/2` text is also accepted with job/version. Stale offers return 409.
- A chosen slot is fixed in a temporary solve snapshot, but stays pending in actual shop state. Independent validation checks original readiness/duration/status, and verifies the exact selected assignment before commit. No booking silently moves after acceptance.
- The 500 ms queue stages private proposals. Only validated, approved candidates change live shop inputs, clock, version or assignments. Returned POST versions are prospective; committed versions remain monotonic and may jump by the batch size. Rejected proposals do not advance them. Reset immediately invalidates proposals/checkpoints and resets the clock, then replans.
- MemorySaver stores the candidate and LangGraph interrupt keyed by generated approval ID; customer thread IDs alias that approval. Review metadata lives outside StateStore. Approval uses atomic version and proposal-generation checks; stale approvals return structured 409 `STALE_STATE`. Duplicate resumes cannot commit twice.
- Edits to parts or priority create a fresh candidate and repeat inventory, solve and risk checks; they never implicitly approve an unseen revised plan. Unknown parts conservatively use OEM availability. Rule-table P50/P80 are documented synthetic estimates, behind an estimator interface.
- Auto-approval requires no shift above the autonomy threshold, no newly broken existing waiter SLA, no drop-off bump, no specialist parts transfer/backorder or excessive cost, and no relaxed solver policy or locked bay relocation. Paused physical-event proposals require operator action; they are not represented as already committed observations.
- All node transitions emit AGENT_LOG. A grounded explanation is selected only from exact sentences generated from the diff (including old/new IDs and times); any unrecognized sentence triggers the deterministic template. Schedule publication happens before optional narration.
- Customer messages and offers are prepared in the private candidate and published after atomic commit. Live Telegram delivery/authentication, trained ML and durable checkpoints remain separate integrations; the current CommsAdapter publishes through the local WebSocket hub.

- **intake**: LLM turns text into `{intent, customer_type, symptoms, vehicle}`. Safety-critical words (overheating, no brakes, no start, EV high-voltage fault) force URGENT_WALK_IN. Fallback: keyword parser.
- **triage**: duration P50/P80, required skill, bay type, parts list. Rule table first. LightGBM when the model file exists. Label synthetic training data as synthetic.
- **inventory**: mock `DMSAdapter` with local, sister-store and OEM stock. Sets `r_j` and drafts a transfer.
- **risk_gate**: auto-approve if the largest shift of any existing job is <= 15 minutes, no waiter SLA is broken, no drop-off is bumped, and parts cost is under the threshold. Otherwise `interrupt()` for manager approval.
- **solver**: runs the solver and commits the schedule and the diff.
- **explain**: LLM narrates only the facts in the diff. Fallback: template. Reject any output containing a time or job id not in the diff.
- **customer**: for each bumped/rescheduled pending job, offer up to two verified same-day choices under the approved policy above. A slot reply triggers a constrained re-solve; next-day selection queues manager follow-up.

Checkpointer: `MemorySaver` for the current local implementation, as approved for this task. Deployed durable checkpoints remain planned via `AsyncPostgresSaver` and Supabase Session Pooler. All steps are logged as `AGENT_LOG`.

## 7. UI spec (Next.js)

- Top bar: role switcher (Manager, Technician, Customer) and KPI strip (ROs completed, revenue protected, waiter SLA, tech utilization, last solve ms and gap, hard violations).
- Manager view: Gantt (rows = bays, 08:00 to 17:00, 30-minute grid lines). Cards colored by type (urgent red, waiter amber, drop-off blue, locked padlock/outline, flexible lunch grey, IoT block hatched). Click a card for P50/P80, parts status and last move reason.
- Right sidebar: six chaos buttons, autonomy slider, reset button.
- Bottom drawer: agent reasoning terminal streaming `AGENT_LOG`.
- Approval modal on `HITL_REQUIRED`: symptoms, P50/P80, parts list (editable), stock badge, Approve and Reject.
- Technician view: current job, next job, lunch window, Start, +30m, Complete.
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

Implementation methodology is documented in [benchmarks/README.md](../benchmarks/README.md). Synthetic defaults left unspecified above are fixed before running: 40% waiter bookings, 20% parts-delay incidence, lognormal sigma 0.25 with continuous 80th percentile at P80, and uniform event times within the documented windows. All policies share these draws and observe future disruptions only when they occur. Active work interrupted by absence or an IoT block is explicitly safety-paused/parked, with elapsed labor retained and remaining work requeued; this is an external intervention, never silent solver preemption. Unfinished work at close earns no completion/revenue. Started lunches are fixed across re-solves; unstarted lunches cannot be backdated. Report missed breaks, rejected plans, planning failures and interruptions separately. SLA includes showing deferred/OEM customers as misses; exclude no-shows. The output records the full configuration, input hashes and source hashes; no parameters may be tuned to reproduce the master's historical figures.

Acceptance:
- Solver: unit tests per hard constraint, 300 random instances with zero validator violations, performance test with median and P95 recorded.
- Scenario tests: walk-in, parts delay, no-show, overrun, technician absence, IoT block.
- Concurrency: 3 events within 400 ms produce one solve. A stale solve is discarded.
- Approval: the graph pauses and resumes. `LLM_ENABLED=false` still runs the full demo.
- Benchmark: CP-SAT has zero violations and is at least as good as greedy on completed ROs and revenue. Report the real numbers, and update the pitch if they differ.

## 11. Master blueprint additions and evidence discipline

- Persistence (master section 7.3): `technicians` stores skills/tier, efficiency, shifts, lunch policy and absence; `bays` stores equipment type, IoT status, blocked-until and active RO; `repair_orders` stores customer/channel, vehicle/symptoms, fault classification, predicted parts, P50/P80, overrun risk, revenue, readiness, promise, status and assignments. Retain durable audit diffs and LangGraph checkpoints.
- SQL time fields and API examples in the master use minutes from 08:00; CP-SAT uses five-minute ticks. Convert explicitly at boundaries and label units. Duration rounding must never shorten required work.
- Redis keys: `shop:state_version` (atomic monotonic increment), `shop:debounce_lock` (500 ms TTL), `shop:bay:{bay_id}`, `shop:tech:{tech_id}`, and `shop:autonomy_policy`.
- Autonomy policy includes `max_auto_shift_mins`, `auto_approve_parts_usd`, and `protect_waiter_sla`. Inbound communication includes channel, thread/customer IDs, text and optional vehicle hint. HITL decisions include approval, optional modified parts and priority override.
- Physical behavior: early completion releases resources; absence redistributes queued work; STALLED_PARTS frees the technician and frees the bay only if the vehicle can roll off. A vehicle that cannot move continues occupying its bay. All simulation START transitions must verify physical technician and bay availability.
- The master layout places dependency pins in `backend/requirements.txt` and deployment configuration in `backend/render.yaml`. Frontend components include GanttBoard, AgentTerminal, HitlModal, ChaosPanel, TechMobileView and CustomerChat. Keep the existing solver module split and independent validator required by this task.
- Ten-day sequence: days 1–2 solver/benchmark; 3–4 ML, adapters, state and agent graph; 5–7 UI and role views; 8–9 chaos and customer loop; day 10 deployment, concurrency stress checks and backup recording.
- Standard, congested (28–34 prebooked ROs), and upgraded cumulative benchmarks are separate runs. Never combine their metrics into one claimed run. The master's 16.8 ms median and 273.5 ms P95 are historical reported figures, not current acceptance measurements. Export a single reproducible run for final charts and report real local timings.
- Warm `/health` before demos, validate WSS/CORS, keep Docker Compose available locally, and prepare a backup recording. Provider pricing, quotas and deployment availability in the master are historical assumptions requiring verification at deployment.

## 12. Approved solver resolutions (2026-12-04)

These user-approved rules resolve the conflicts in the master and take precedence over its broad feasibility claims.

1. **Historical locks:** preserve fixed historical `start_tick` and `end_tick` for `in_progress` and `completed`. Enforce `start_tick >= now_tick` only on unlocked `pending` jobs. Preserve skill, original readiness, resource non-overlap and shift checks for locks. Completed jobs must end at or before now.
2. **Protection:** never defer active or completed work. Relax lunch policies and defer pending low-priority work first. If locked work is physically impossible, return a structured infeasibility error with `manager_hitl_required=true`; return no schedule. Level 2 may move only the bay of active work conflicting with a new IoT block, never its time or technician.
3. **Concrete bays:** use three cumulative pools plus an O(N log N) sweep-line coloring pass for the fixed eight-bay topology. Reserve pre-colored locks/blocks first. On failure, run an exact per-bay NoOverlap model before any greedy fallback. STANDARD work connects specialist pools through overflow, so the repair includes all pools and may change pending times/technicians. Its intervals remain constant-size per (job, technician, bay). Never commit a candidate without independent validation. UNKNOWN retries at the same level with 3x budget; validated greedy is the final circuit breaker, and no valid seed means a structured timeout error, not false infeasibility.
4. **Weights:** one immutable configurable `SolverWeights` holds revenue=100, priority urgent/waiter/dropoff=180000/90000/15000, nervousness=250 per tick, tech_switch=3500, and missed_break=80000. Per-tier tardiness defaults are 6000/3000/100 per tick; earliness (flow-time) defaults are 300/150/5 per tick. These tie-breaker defaults are documented engineering choices, not calibrated benchmark results. Timing and nervousness costs apply only to scheduled pending jobs. Locked history contributes no decision-dependent reward or cost.

The solver uses pure immutable snapshots and returns state_version. A supplied current-version callback rejects stale results. The eventual state-store integration must atomically compare versions at commit and reload/re-solve stale snapshots; this solver-only task does not implement Redis or a commit endpoint. `solve_time_ms` measures total wrapper wall time including seed, model construction, attempts, coloring and validation. Gap is reported for the model that produced the returned solution; greedy fallbacks have no optimality certificate and report null.

The requested solver acceptance remains: `pytest backend/tests/solver`, one test per hard constraint, 300 randomized instances with zero independent-validator violations, and measured median/P95 timings for 30-job instances.
