"""FastAPI 应用工厂。

- `GET /api/health`：控制进程存活检查（供 `doctor` 与 `make dev` 联调）；
- 若 `web/dist` 存在则托管 Vite 构建产物（ADR-18：单进程托管 SPA）；
- G0-6 S3 spike：设置 `TRACEPROOF_SPIKE_WORKER=1` 时在同进程事件循环里启动内嵌
  worker（SQLite WAL + 租约），并挂载 `/api/spike/*` 以便验证“单进程托管 SPA + 任务状态可推进”。
  正式 worker 与业务路由在 MS1 / MS3 / MS4 / MS5 按执行计划 §6.2 追加。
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

SPIKE_WORKER_ENV = "TRACEPROOF_SPIKE_WORKER"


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
    worker = None
    if spike_enabled():
        from traceproof.spikes.s4_lease import SpikeWorker

        worker = SpikeWorker(spike_db_path(), stage_delay=spike_stage_delay_s())
        await worker.start()
        app.state.spike_store = worker.store
    try:
        yield
    finally:
        if worker is not None:
            await worker.stop()
            app.state.spike_store = None


def create_app() -> FastAPI:
    app = FastAPI(
        title="TraceProof",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=_lifespan,
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "traceproof", "version": __version__}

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
