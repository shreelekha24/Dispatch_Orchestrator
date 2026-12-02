# How it works

- The monorepo skeleton follows SSOT section 2; future backend modules contain only docstrings.
- [The FastAPI entry point](../backend/app/main.py) exposes `GET /health` with `status: ok` and initial `state_version: 0`.
- [The Next.js App Router page](../frontend/src/app/page.tsx) is a TypeScript placeholder styled with Tailwind.
- [The Makefile](../Makefile) starts both apps, runs the health smoke test, and checks Python/TypeScript lint; seed, bench, and demo explicitly report pending implementation.
- [Dependency pins](../requirements.txt), npm workspace manifests and the npm lockfile make setup repeatable; no external service or LLM key is needed.
- [CI](../.github/workflows/ci.yml) runs lint, tests, and the frontend build; [Compose](../docker-compose.yml) provides a container startup path.
