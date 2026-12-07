.DEFAULT_GOAL := dev

ifeq ($(OS),Windows_NT)
PYTHON ?= .venv/Scripts/python.exe
else
PYTHON ?= .venv/bin/python
endif
export PYTHON
BENCH_ARGS ?=

.PHONY: dev test lint build seed bench demo

dev:
	npm run dev

test:
	"$(PYTHON)" -m pytest
	npm run test --workspace frontend

lint:
	"$(PYTHON)" -m ruff check backend benchmarks
	"$(PYTHON)" -m ruff format --check backend benchmarks
	npm run lint --workspace frontend
	npm run typecheck --workspace frontend

build:
	npm run build

seed:
	"$(PYTHON)" -m backend.app.state.seed

bench:
	"$(PYTHON)" benchmarks/run_benchmark.py $(BENCH_ARGS)

demo:
	"$(PYTHON)" -m scripts.run_demo

.PHONY: stress
stress:
	"$(PYTHON)" -m benchmarks.stress_concurrency
