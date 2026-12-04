# How it works

- [Seed loading](../backend/app/state/seed.py) reads the deterministic 14-job day at tick 30 from checked-in JSON.
- [State storage](../backend/app/state/memory.py) copies snapshots, increments versions atomically, and validates compare-and-commit results.
- [Event transitions](../backend/app/api/events.py) implement explicit event time, six disruptions, physical START guards, completion, and overruns.
- [The worker](../backend/app/api/service.py) debounces for 500 ms and runs OR-Tools in a thread; stale results are discarded and the latest snapshot is re-solved.
- [The API](../backend/app/main.py) provides state, reset, actions, settings and deterministic stub communication/approval; [the hub](../backend/app/api/hub.py) publishes all five message types.
- [Core tests](../backend/tests/test_backend_core.py) exercise bursts, stale solves, virtual time, atomic rejection and WebSocket schedule publication.

- The monorepo skeleton follows SSOT section 2; future backend modules contain only docstrings.
- [The FastAPI entry point](../backend/app/main.py) exposes `GET /health` with `status: ok` and initial `state_version: 0`.
- [The Next.js App Router page](../frontend/src/app/page.tsx) is a TypeScript placeholder styled with Tailwind.
- [The Makefile](../Makefile) starts both apps, runs the health smoke test, and checks Python/TypeScript lint; seed, bench, and demo explicitly report pending implementation.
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
