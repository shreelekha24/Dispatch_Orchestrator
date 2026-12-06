# How it works

- Customer displacement offers now distinguish actual time changes from internal same-time resource swaps; Manager diffs still retain both.
- The reschedule-options endpoint verifies ownership/status and refreshes versioned offers without mutating schedules or incrementing versions, for both stores.
- Customer Reschedule/Refresh buttons share that endpoint, and all customer panels exclude unowned or mismatched-customer records.

- Guardrails now use a direct policy-write operation on both memory and Redis stores, preserving the validated schedule without starting CP-SAT or an approval thread.
- Changed values advance state_version; identical saves are idempotent. AGENT_LOG carries the new policy/version so connected clients refresh immediately.
- Queued event proposals retain their work under the updated policy, while previously paused approvals cannot bypass newer limits.

- [Redis storage](../backend/app/state/redis_store.py) persists validated snapshots using atomic CAS, resource hashes, review metadata and debounce TTL behind the same StateStore contract as memory.
- Startup selects storage by environment; unresolved persisted review metadata becomes stale because executable MemorySaver checkpoints remain process-local.
- [Duration training](../backend/app/ml/train_triage.py) writes P50/P80 LightGBM boosters and a provenance/schema/metrics model card from validated CSV or deterministic synthetic labor data.
- [Duration inference](../backend/app/ml/predictor.py) rounds to ticks, enforces P80 >= P50 and falls back to rule durations; [parts extraction](../backend/app/agents/nodes/parts.py) remains separate schema-validated LLM work.
- The Telegram route normalizes standard text Updates, verifies an optional secret and ignores non-text updates; [CommsAdapter](../backend/app/adapters/comms.py) sends optional bounded Bot API replies.
- Shared store contracts, training/inference tests and Telegram tests use fakes/mocks with no live credentials or network calls.

- Approval badges map backend committed/approved outcomes to APPROVED and retain REJECTED regardless of later shop versions or earlier conflict messages.
- Version-based staleness applies only to unresolved threads; resolved and stale reviews remain in collapsed history while current pending reviews stay first.
- Edited proposals retain the existing backend flow: the replaced candidate is superseded, and its successfully committed replacement displays APPROVED.

- Manager approval threads now put current pending reviews first, newest-first by numeric approval ID, with resolved/stale reviews in collapsed history.
- The review and event columns each have their own bounded scroll area; the parent no longer clips the grid before child scrolling can take effect.
- Historical pending-but-stale cards open only on request and retain Reject; approval request payloads and backend behavior are unchanged.

- Pending approval actions and the optional parts editor now appear above schedule diff rows in the Manager activity panel.
- Approve uses the primary teal style; Reject uses a distinct danger outline. Existing mutation payloads and stale/mock guards are unchanged.
- The review column has a larger scrollable viewport and bottom padding, with independent review/log scrolling on mobile.

- Customer and Technician markup now uses scoped form fields, bordered sub-cards, metadata chips and tier-accented job cards in the existing Manager palette.
- The action-time input pairs its numeric tick with a readable shop-clock output; chat and slot buttons share visible focus and disabled states.
- Shared avatar and footer labels reflect the selected role. This polish changes presentation only, preserving request payloads and state handling.

- [Customer View](../frontend/src/components/customer.tsx) submits intake and versioned slot replies, renders nullable notices and reports conflicts without guessing new availability.
- [Technician View](../frontend/src/components/technician.tsx) shows shifts, skills, efficiency, lunches and ordered assignments; Start/Complete use the existing action endpoint and +30m uses JOB_OVERRUN.
- Both roles share the Manager's existing state hook and WebSocket connection; mock mode disables mutations.
- Manager chaos presets retain all six scenarios and now allow explicit job, bay and technician targets for the demo; unedited approvals remain decision-only.
- Technician action time is explicitly selected in five-minute ticks; completion requires a tick after start, and pending approvals are resolved from Manager.
- [Role endpoint tests](../backend/tests/test_role_actions.py) exercise intake, physical actions, disruptions, validation and WebSocket publication.

- Manager activity columns scroll independently with bottom padding so customer messages remain accessible.
- Event summaries now include explanation-only AGENT_LOG payloads and a nonempty fallback; the timeline has extra right-edge space.
- Next.js permits the 127.0.0.1 development origin; [Manager controls](../frontend/src/components/controls.tsx) call the live approval, chaos, autonomy and reset routes.
- Pure approvals send only the decision; stale approvals disable Approve but retain Reject, and intake edits request a fresh solve.
- Reset requires confirmation, restores the 10:30 seeded day and preserves monotonically increasing versions; demo mode disables every mutation.

- [The Manager View](../frontend/src/components/manager.tsx) joins jobs with committed assignments on a CSS Grid bay timeline, with separate technician lunches, blocks, current time and unscheduled work.
- [Live state](../frontend/src/lib/use-shop.ts) hydrates on mount/reconnect, retries WebSockets with exponential backoff, ignores older versions and retains the last usable schedule.
- [Backend contracts](../frontend/src/lib/contracts.ts) match the current state endpoint and event envelopes; KPIs distinguish planned utilization and scheduled revenue from actual results.
- [Mock data](../frontend/src/lib/mock-state.json) is available at `?mock=1`; its schedule and slot choices pass independent backend validation.
- The frontend proxies only `GET /api/shop/state` to `NEXT_PUBLIC_API_URL` and connects directly to `NEXT_PUBLIC_WS_URL/ws`; no secret values are bundled.
- Tests cover version ordering, equal-version approval refreshes, tick clipping, KPI joins, nullable notices, and fixture parity with the live backend.

- [The OpenRouter adapter](../backend/app/llm/adapter.py) loads explicit environment settings and guards empty keys before constructing the official SDK client.
- Disabled mode makes no network calls; enabled mode shares an eight-second budget across primary and fallback attempts with strict JSON response validation.
- [Offline adapter tests](../backend/tests/test_llm_adapter.py) cover credential isolation, 429/timeouts, double failures, invalid output, cancellation and client cleanup.
- [The compiled LangGraph](../backend/app/agents/graph.py) runs intake, rule triage, mock inventory, candidate solve, checkpointed risk review, customer preparation, atomic commit and explanation.
- [Rule triage](../backend/app/agents/nodes/triage.py) exposes an estimator interface; [mock DMS](../backend/app/adapters/dms.py) provides conservative local/sister/OEM availability.
- Proposals live outside StateStore until validation and approval; MemorySaver preserves interrupts and stale approvals return 409 rather than overwrite newer state.
- [Customer slot search](../backend/app/agents/nodes/customer.py) validates up to two same-day choices, reports shortages and queues manager follow-up without multi-day planning.
- [Explanation](../backend/app/agents/nodes/explain.py) permits only exact diff-derived sentences; provider errors and hallucinations cannot block schedule publication.
- [Graph tests](../backend/tests/test_agents.py) and [offline test configuration](../backend/tests/conftest.py) exercise the real compiled graph without live provider quota.

- [Seed loading](../backend/app/state/seed.py) reads the deterministic 14-job day at tick 30 from checked-in JSON.
- [State storage](../backend/app/state/memory.py) copies snapshots, increments versions atomically, and validates compare-and-commit results.
- [Event transitions](../backend/app/api/events.py) implement explicit event time, six disruptions, physical START guards, completion, and overruns.
- [The worker](../backend/app/api/service.py) debounces for 500 ms and runs OR-Tools in a thread; stale results are discarded and the latest snapshot is re-solved.
- [The API](../backend/app/main.py) provides state, reset, actions, settings and graph communication/approval; [the hub](../backend/app/api/hub.py) publishes all five message types.
- [Core tests](../backend/tests/test_backend_core.py) exercise bursts, stale solves, virtual time, atomic rejection and WebSocket schedule publication.

- The monorepo follows SSOT section 2; unimplemented ML and persistence modules remain placeholders.
- [The FastAPI entry point](../backend/app/main.py) exposes `GET /health` with `status: ok` and initial `state_version: 0`.
- [The Next.js App Router page](../frontend/src/app/page.tsx) is a TypeScript placeholder styled with Tailwind.
- [The Makefile](../Makefile) starts both apps, runs the full test suite and lint, resets the seed and runs the benchmark; replay demo remains pending.
- [Dependency pins](../requirements.txt), npm workspace manifests and the npm lockfile make setup repeatable; no external service or LLM key is needed.
- [CI](../.github/workflows/ci.yml) runs lint, tests, and the frontend build; [Compose](../docker-compose.yml) provides a container startup path.

- [CI](../.github/workflows/ci.yml) pins the runner to Ubuntu 24.04 so runner image upgrades cannot silently change the OS.
- GitHub's [Python build manifest](https://github.com/actions/python-versions/blob/main/versions-manifest.json) provides Python 3.12.12 for Ubuntu 24.04 x64, but not Ubuntu 26.04.
- The Python and dependency pins stay unchanged; future runner updates must first check that the pinned Python build is available.

- [Solver contracts and weights](../backend/app/solver/models.py) use immutable snapshots and five-minute ticks.
- [Greedy seeding](../backend/app/solver/greedy_seed.py) reserves locked jobs and lunches before inserting pending jobs.
- [CP-SAT](../backend/app/solver/cpsat_solver.py) uses constant-size technician intervals, three bay pools, hints, bounded retries and structured HITL errors.
- [Bay coloring](../backend/app/solver/coloring.py) uses a sweep-line fast path; failed coloring invokes exact per-bay repair before greedy fallback.
- [Validation](../backend/app/solver/validator.py) independently checks every returned schedule; [diffs](../backend/app/solver/diff.py) contain exact old/new values.
- [Tests](../backend/tests/solver/test_solver.py) cover hard constraints, recovery, 300 seeded random instances and 20 timing samples of 30 jobs.
- Run `python -m pip install -r backend/requirements.txt`, then `python -m pytest backend/tests/solver -s`; lint with `python -m ruff check backend`.

- [The benchmark runner](../benchmarks/run_benchmark.py) executes 100 paired days with seeds 1001–1100 and prints the real static/greedy/CP-SAT results.
- [Scenario generation](../benchmarks/scenarios.py) samples one immutable workload/event stream per seed before any policy runs; hashes prove pairing.
- [Execution](../benchmarks/simulation.py) guards physical resources, tracks actual work, and exposes only observed completion/overrun notifications to planners.
- [Metrics](../benchmarks/metrics.py) audit the realized work ledger independently and exclude unfinished work from completions/revenue.
- Solver snapshots now preserve started lunches and prohibit newly planned lunches in the past, supporting repeated intraday planning.
- `make bench` writes [summary.json](../benchmarks/output/summary.json) and [results.csv](../benchmarks/output/results.csv); [methodology](../benchmarks/README.md) documents assumptions and denominators.
- [Benchmark tests](../backend/tests/test_benchmark.py) cover pairing, no-shows, delays, safety interruptions, closing, guard behavior, metric accounting and exports.
