SHELL := /bin/sh

.PHONY: help install dev check test test-int contracts bench e2e clean

help:
	@echo "TraceProof targets:"
	@echo "  make install   uv sync (backend) + pnpm install (web)"
	@echo "  make dev       control process (127.0.0.1:8765) + web dev server (127.0.0.1:5173)"
	@echo "  make check     backend ruff + unit/contract tests + schema freshness; web tsc --noEmit + vite build"
	@echo "  make test-int  backend integration tests (tests/integration)"
	@echo "  make contracts re-export contract v0 JSON Schemas to schemas/*.schema.json and verify"
	@echo "  make bench     seed-defect benchmark (G5-3 / MS5, not implemented yet)"
	@echo "  make e2e       end-to-end acceptance (MS6, not implemented yet)"
	@echo "  make clean     remove build output and caches (keeps data/)"

install:
	uv sync --directory backend
	pnpm --dir web install --frozen-lockfile

dev:
	uv run --directory backend python ../scripts/dev.py

check:
	uv run --directory backend ruff check .
	uv run --directory backend ruff format --check .
	uv run --directory backend pytest -q tests/unit tests/contract
	uv run --directory backend traceproof contracts export --check
	pnpm --dir web typecheck
	pnpm --dir web build

test:
	uv run --directory backend pytest -q tests/unit tests/contract

test-int:
	uv run --directory backend pytest -q tests/integration

contracts:
	uv run --directory backend traceproof contracts export
	uv run --directory backend traceproof contracts export --check

bench:
	@echo "bench: not implemented yet (G5-3 / MS5 seed-defect benchmark)"

e2e:
	@echo "e2e: not implemented yet (MS6 end-to-end acceptance)"

clean:
	rm -rf web/dist backend/.pytest_cache backend/.ruff_cache
	find backend -type d -name __pycache__ -prune -exec rm -rf {} +
