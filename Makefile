.DEFAULT_GOAL := dev

ifeq ($(OS),Windows_NT)
PYTHON ?= .venv/Scripts/python.exe
else
PYTHON ?= .venv/bin/python
endif
export PYTHON

.PHONY: dev test lint build seed bench demo

dev:
	npm run dev

test:
	"$(PYTHON)" -m pytest

lint:
	"$(PYTHON)" -m ruff check backend benchmarks
	"$(PYTHON)" -m ruff format --check backend benchmarks
	npm run lint --workspace frontend
	npm run typecheck --workspace frontend

build:
	npm run build

seed:
	node scripts/pending.mjs seed

bench:
	node scripts/pending.mjs bench

demo:
	node scripts/pending.mjs demo
