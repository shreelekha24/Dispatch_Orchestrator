# AGENTS.md: rules for Codex

## Project
Autonomous Appointment & Dispatch Orchestrator (Tek-Qubit prototype).
Read `docs/SSOT.md` before every task. It is the single source of truth.
If the code and the SSOT disagree, stop and ask before changing either.

## Working rules
1. Do one task at a time. Do not build anything outside the task.
2. Write tests alongside the code. Run them. Paste the command and the result in your summary.
3. Never invent library APIs. Check the installed version (`pip show`, `npm ls`) and read its docs or source. If unsure, say so.
4. Pin exact versions in `requirements.txt` and `package.json`.
5. No secrets in code, logs or commits. Use `.env` and keep `.env.example` current.
6. Make small commits with clear messages. Do not rewrite unrelated files.
7. Write simple, readable code with type hints and short docstrings. Two students must be able to explain every file to a jury.
8. After each task, add 3 to 8 lines to `docs/HOW_IT_WORKS.md` saying what was added and where.
9. Solver correctness comes first. Every schedule must pass `validate_schedule()` with zero violations. Never weaken a hard constraint to make a test pass.
10. All LLM calls go through `backend/app/llm/adapter.py` with: 8 s timeout, at most 2 retries, JSON-schema validation, and a deterministic fallback. The app must work with `LLM_ENABLED=false`.
11. If the spec is ambiguous, ask. Do not guess silently.
12. Never claim something works unless you ran it.

## Commands (keep these working)
- `make dev`: start backend and frontend
- `make test`: run all tests
- `make seed`: load the seeded demo day
- `make bench`: run the 100-day benchmark
- `make demo`: replay mode (cached LLM responses, scripted events)

## Definition of done for any task
Tests pass, lint passes, docs updated, and the summary lists the files changed and how to run them.
