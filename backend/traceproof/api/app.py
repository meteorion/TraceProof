"""FastAPI 应用工厂。

- `GET /api/health`：控制进程存活检查（供 `doctor` 与 `make dev` 联调）；
- lifespan：打开 SQLite 编排存储（自动迁移到最新 schema）并启动内嵌 worker（MS1 / G1-3）；
  退出时停止 worker、关闭存储；
- 挂载任务 / 人工待办路由（`/api/tasks`、`/api/human-tasks`）与统一错误信封；
- 若 `web/dist` 存在则托管 Vite 构建产物（ADR-18：单进程托管 SPA）；
- 演练 / 集成测试可调 `TRACEPROOF_FAKE_STAGE_DELAY_MS`（假执行器每阶段耗时）与
  `TRACEPROOF_WORKER_LEASE_TTL_S`（租约时长，便于验证过期恢复）；
- G0-6 S3 spike：设置 `TRACEPROOF_SPIKE_WORKER=1` 时额外挂载 `/api/spike/*` 与 spike worker
  （保留给旧 spike 集成测试，正式链路不依赖）。
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from traceproof import __version__
from traceproof.api.assertion_routes import router as assertion_router
from traceproof.api.case_routes import router as case_router
from traceproof.api.compile_routes import router as compile_router
from traceproof.api.decompose_routes import router as decompose_router
from traceproof.api.errors import install_error_handlers
from traceproof.api.eval_routes import router as eval_router
from traceproof.api.explore_demo_routes import ExploreDemoManager
from traceproof.api.explore_demo_routes import router as explore_demo_router
from traceproof.api.internal_routes import router as internal_router
from traceproof.api.manifest_routes import router as manifest_router
from traceproof.api.project_routes import router as project_router
from traceproof.api.report_routes import router as report_router
from traceproof.api.run_routes import router as run_router
from traceproof.api.set_routes import router as set_router
from traceproof.api.spec_routes import router as spec_router
from traceproof.api.task_routes import router as task_router
from traceproof.config import load_config, resolve_db_path
from traceproof.logging import get_logger
from traceproof.orchestrator.regression import build_evidence_store, build_stage_executor
from traceproof.orchestrator.store import OrchestrationStore
from traceproof.orchestrator.worker import OrchestratorWorker

SPIKE_WORKER_ENV = "TRACEPROOF_SPIKE_WORKER"
FAKE_STAGE_DELAY_ENV = "TRACEPROOF_FAKE_STAGE_DELAY_MS"
WORKER_LEASE_TTL_ENV = "TRACEPROOF_WORKER_LEASE_TTL_S"

logger = get_logger("api")

_WORKER_POLL_INTERVAL_S = 0.05
_WORKER_LEASE_TTL_S = 30.0


def fake_stage_delay_s() -> float:
    """MS1 假执行器每阶段模拟耗时（毫秒 → 秒）；仅测试 / 演练用，默认 0。"""
    raw = os.environ.get(FAKE_STAGE_DELAY_ENV, "0")
    try:
        return max(0.0, float(raw) / 1000.0)
    except ValueError:
        return 0.0


def worker_lease_ttl_s() -> float:
    """worker 租约时长（秒），默认 30；集成测试 / 演练可调短以加速过期恢复。"""
    raw = os.environ.get(WORKER_LEASE_TTL_ENV, "")
    if raw:
        try:
            return max(0.05, float(raw))
        except ValueError:
            pass
    return _WORKER_LEASE_TTL_S


def web_dist_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "web" / "dist"


def spike_enabled() -> bool:
    return os.environ.get(SPIKE_WORKER_ENV) == "1"


def spike_db_path() -> Path:
    configured = os.environ.get("TRACEPROOF_SPIKE_DB")
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[3] / "data" / "spike.db"


def spike_stage_delay_s() -> float:
    raw = os.environ.get("TRACEPROOF_SPIKE_STAGE_DELAY_MS", "150")
    try:
        return max(0.0, float(raw) / 1000.0)
    except ValueError:
        return 0.15


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    cfg = load_config()
    store = OrchestrationStore(resolve_db_path(cfg))
    evidence = build_evidence_store(cfg)
    explore_demo = ExploreDemoManager(cfg)
    worker = OrchestratorWorker(
        store,
        executor=build_stage_executor(cfg, store, evidence=evidence),
        concurrency=cfg.worker.concurrency,
        lease_ttl=worker_lease_ttl_s(),
        poll_interval=_WORKER_POLL_INTERVAL_S,
    )
    app.state.config = cfg
    app.state.store = store
    app.state.evidence_store = evidence
    app.state.explore_demo = explore_demo
    app.state.worker = worker
    await worker.start()
    logger.info("api.worker_started owner=%s concurrency=%s", worker.owner, worker.concurrency)

    spike_worker = None
    if spike_enabled():
        from traceproof.spikes.s4_lease import SpikeWorker

        spike_worker = SpikeWorker(spike_db_path(), stage_delay=spike_stage_delay_s())
        await spike_worker.start()
        app.state.spike_store = spike_worker.store
    try:
        yield
    finally:
        if spike_worker is not None:
            await spike_worker.stop()
            app.state.spike_store = None
        await explore_demo.shutdown()
        await worker.stop()
        store.close()
        app.state.store = None
        app.state.evidence_store = None
        app.state.explore_demo = None
        app.state.worker = None
        app.state.config = None
        logger.info("api.worker_stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title="TraceProof",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=_lifespan,
    )

    install_error_handlers(app)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "traceproof", "version": __version__}

    app.include_router(task_router)
    app.include_router(report_router)
    app.include_router(eval_router)
    app.include_router(explore_demo_router)
    app.include_router(case_router)
    app.include_router(assertion_router)
    app.include_router(set_router)
    app.include_router(manifest_router)
    app.include_router(run_router)
    app.include_router(project_router)
    app.include_router(decompose_router)
    app.include_router(spec_router)
    app.include_router(compile_router)
    app.include_router(internal_router)

    if spike_enabled():
        from traceproof.api.spike_routes import router as spike_router

        app.include_router(spike_router)

    dist = web_dist_dir()
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    else:

        @app.get("/")
        def root_placeholder() -> JSONResponse:
            return JSONResponse(
                {
                    "service": "traceproof",
                    "version": __version__,
                    "hint": "web/dist 尚未构建：开发用 make dev，构建用 pnpm --dir web build",
                }
            )

    return app


app = create_app()
