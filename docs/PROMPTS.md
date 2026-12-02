# PROMPTS.md: paste these into Codex in order

Use one prompt per Codex task. Wait for tests to pass, read the diff, run it yourself, commit, then move on.
If you already have solver or benchmark code from earlier, put it in the repo first and add this line to Prompt 1 or 2: "Existing code is at <path>. Refactor it to match the SSOT and keep its behavior."

## Daily routine
1. `git pull`, run `make test`.
2. Give Codex one prompt below.
3. Read the diff. Run the feature yourself. Ask Codex to explain anything you don't understand.
4. Commit. Check that `docs/HOW_IT_WORKS.md` was updated.
5. Stuck? Paste the exact error and the command that produced it, and say "diagnose, then fix the smallest thing".

## Prompt 0: Skeleton (Dec 1)
```text
Read AGENTS.md and docs/SSOT.md. Create the monorepo skeleton from SSOT section 2: /frontend (Next.js App Router, TypeScript, Tailwind), /backend (FastAPI with GET /health), /benchmarks, /docs, docker-compose.yml, Makefile (dev, test, seed, bench, demo), .env.example, .gitignore and a GitHub Actions workflow running lint and tests. Pin exact versions. Do not implement features yet.
Acceptance: `make dev` starts both apps, and `make test` runs and passes a placeholder test. Summarize files created.
```

## Prompt 1: Solver and validator (Dec 1 to 2)
```text
Implement backend/app/solver per SSOT section 4: greedy_seed.py, cpsat_solver.py (decoupled x_jt, constant-size optional technician intervals, three cumulative bay pools, bay coloring pass, flexible breaks, locked jobs, 0.5 s time limit, 1.5% gap, AddHint from the greedy seed, UNKNOWN vs INFEASIBLE handling with the 3-level ladder), validator.py (independent, no shared code with the model) and diff.py.
Tests: one unit test per hard constraint, a property test with 300 random instances (validator must report zero violations), and a performance test recording median and P95 solve ms for 30 jobs.
Acceptance: `pytest backend/tests/solver` passes. Print the timings.
```

## Prompt 2: Simulator and benchmark (Dec 2)
```text
Implement benchmarks/run_benchmark.py per SSOT section 10: 100 paired days (seeds 1001 to 1100), policies static, greedy and cpsat, the same disruptions for each, the physical-availability guard, and all listed metrics. Write benchmarks/output/summary.json and a CSV.
Acceptance: `make bench` finishes, CP-SAT has zero hard violations, and a results table is printed. Do not tune the simulator to hit target numbers. Report the real results.
```

## Prompt 3: Backend core (Dec 2 to 3)
```text
Implement the backend core per SSOT sections 3 and 5 with stub agents: StateStore interface with InMemoryStateStore, seed loader, event queue with 500 ms debounce and monotonic state_version, solver invocation with the stale-solve discard, all REST endpoints, and the WebSocket hub with the five message types.
Tests: three events within 400 ms produce one solve, a stale solve is discarded, and the WebSocket broadcasts SCHEDULE_UPDATED after a chaos trigger.
Acceptance: curl to /api/events/chaos changes /api/shop/state and pushes a WebSocket message.
```

## Prompt 4: Agents (Dec 3)
```text
Implement the LangGraph graph per SSOT section 6. Build llm/adapter.py (OpenRouter through the OpenAI SDK, 8 s timeout, at most 2 retries, JSON-schema validation, LLM_ENABLED=false path), the intake node with keyword fallback, triage with a rule table, the mock DMSAdapter (local, sister, OEM), risk_gate with interrupt() and the resume endpoint, the grounded explain node that rejects any time or id not in the diff, and the customer node that offers 2 slots and re-solves on reply.
Tests: walk-in with LLM disabled, high-impact change pauses and resumes, explanation with an invented time is rejected, bumped job produces 2 slot offers.
```

## Prompt 5: Control Tower UI (Dec 4)
```text
Implement the manager view per SSOT section 7: top bar with role switcher and KPI strip, Gantt board built with CSS grid (rows = bays, 08:00 to 17:00, lunch blocks, IoT blocks, locked outline), agent reasoning terminal, and WebSocket client with reconnect and a connection indicator. Add a mock-data mode (?mock=1) so the UI can be developed without the backend. Types come from the API contract in SSOT section 5.
Acceptance: the board updates live from a chaos trigger, and the page never renders blank.
```

## Prompt 6: Chaos, approval, chat, KPIs (Dec 5)
```text
Implement the sidebar with six chaos buttons, the autonomy slider and the reset button; the approval modal on HITL_REQUIRED with editable parts; the customer chat with quick-reply slot chips; and live KPI updates. Keep the code simple.
Acceptance: every scene in the SSOT demo script (section 9) runs end to end from the UI.
```

## Prompt 7: SHOULD items (Dec 5 to 6), one task each
```text
(a) Add RedisStateStore using Upstash (state_version, debounce lock, bay and tech hashes) behind StateStore, selectable by env var. Keep the in-memory default and add a test for both.
(b) Add ml/train_triage.py and predictor.py (LightGBM P50/P80). Train on the CSV at DATA_PATH if present, otherwise on generated synthetic data and mark the model card "synthetic". The rule table remains the fallback.
(c) Add the Telegram webhook at /api/comms/telegram using the same inbound path as web chat.
(d) Add the technician mobile view with Start, +30m and Complete.
```

## Prompt 8: Deploy (Dec 6)
```text
Prepare deployment: render.yaml (uvicorn with --workers 1), Vercel config with NEXT_PUBLIC_API_URL and NEXT_PUBLIC_WS_URL (wss), CORS, DATABASE_URL via the Supabase session pooler (port 5432) with SQLite fallback, /health warm-up, and docker-compose.yml that runs the full stack locally. Write README.md with run steps, environment variables and the demo script.
Acceptance: a clean clone runs with `docker compose up`, and the deploy steps are documented.
```

## Prompt 9: Hardening and replay mode (Dec 6 to 7)
```text
Add replay mode (`make demo`): scripted events plus cached LLM responses so the demo is identical every time. Add a stress test firing 6 chaos events in 5 seconds and assert the board ends valid with zero violations. Finish docs/HOW_IT_WORKS.md with an overview of every module, how data flows, and the 10 questions a jury might ask about the code, with answers.
Acceptance: `make test` and `make demo` pass.
```

## If Codex goes off track
- Say: "Stop. Re-read AGENTS.md and SSOT section X. List what you changed that was not in the task, and revert it."
- Ask for a plan first: "Do not write code yet. Give me a plan with the files you will touch."
- Keep tasks small. If a task touches more than about 8 files, split it.
