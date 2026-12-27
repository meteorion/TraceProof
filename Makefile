SHELL := /bin/sh

DEMO_SUT_PORT ?= 8790
BENCHMARK ?= seed-demo

.PHONY: help install dev demo-sut pilot-setup check test test-int test-v8 contracts bench eval-golden golden-calibrate e2e clean

GOLDEN_SET ?= ../examples/golden/golden_set.json
GOLDEN_RESULT ?= ../data/golden-generation.json
GOLDEN_REPORT ?= ../data/golden-report.json

help:
	@echo "TraceProof targets:"
	@echo "  make install   uv sync (backend) + pnpm install (web)"
	@echo "  make dev       control process (127.0.0.1:8765) + web dev server (127.0.0.1:5173)"
	@echo "  make demo-sut  demo SUT settlement app with 8 defect switches (127.0.0.1:$${DEMO_SUT_PORT:-8790})"
	@echo "  make pilot-setup  provision G6-1 pilot project/app/env/credential/PRD on the running control process"
	@echo "  make check     backend ruff + unit/contract tests + schema freshness; web tsc --noEmit + vite build"
	@echo "  make test-int  backend integration tests (tests/integration)"
	@echo "  make test-v8   V8 真实 Docker 沙箱测试（integration + unit，要求 0 skipped）"
	@echo "  make contracts re-export contract v0 JSON Schemas to schemas/*.schema.json and verify"
	@echo "  make bench     seed-defect benchmark (G5-3 / MS5; traceproof eval --benchmark $(BENCHMARK) --start)"
	@echo "  make eval-golden evaluate golden set (G4-2 / T3-5; GOLDEN_RESULT=<generation result json>)"
	@echo "  make golden-calibrate run real model decomposition on golden set, then evaluate (requires configured model)"
	@echo "  make e2e       end-to-end acceptance (MS6, not implemented yet)"
	@echo "  make clean     remove build output and caches (keeps data/)"

install:
	uv sync --directory backend
	pnpm --dir web install --frozen-lockfile

dev:
	uv run --directory backend python ../scripts/dev.py

demo-sut:
	uv run --directory backend python ../examples/demo-sut/server.py --port $(DEMO_SUT_PORT)

pilot-setup:
	uv run --directory backend python ../examples/pilot/setup_pilot.py

check:
	uv run --directory backend ruff check .
	uv run --directory backend ruff format --check .
	uv run --directory backend pytest -q tests/unit tests/contract tests/golden
	uv run --directory backend traceproof contracts export --check
	pnpm --dir web typecheck
	pnpm --dir web build

test:
	uv run --directory backend pytest -q tests/unit tests/contract tests/golden

test-int:
	uv run --directory backend --group runner pytest -q tests/integration

test-v8:
	@out=$$(uv run --directory backend pytest -q tests/unit/test_sandbox.py tests/integration/test_sandbox.py -rs 2>&1); rc=$$?; \
	printf '%s\n' "$$out"; \
	if printf '%s\n' "$$out" | grep -Eq '[0-9]+ skipped'; then \
		echo "test-v8: 检测到 skipped 测试；V8 要求 0 skipped（Docker 不可用必须失败，不得跳过）" >&2; \
		exit 1; \
	fi; \
	exit $$rc

contracts:
	uv run --directory backend traceproof contracts export
	uv run --directory backend traceproof contracts export --check

bench:
	uv run --directory backend traceproof eval --benchmark $(BENCHMARK) --start

eval-golden:
	uv run --directory backend python -m traceproof.generation.golden_eval \
		--golden $(GOLDEN_SET) --result $(GOLDEN_RESULT) --out $(GOLDEN_REPORT)

golden-calibrate:
	uv run --directory backend python -m traceproof.generation.golden_run \
		--golden $(GOLDEN_SET) --result-out $(GOLDEN_RESULT) --report-out $(GOLDEN_REPORT)

e2e:
	@echo "e2e: not implemented yet (MS6 end-to-end acceptance)"

clean:
	rm -rf web/dist backend/.pytest_cache backend/.ruff_cache
	find backend -type d -name __pycache__ -prune -exec rm -rf {} +
