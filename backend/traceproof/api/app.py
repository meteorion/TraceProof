"""FastAPI 应用工厂。

G0-1 只提供：
- `GET /api/health`：控制进程存活检查（供 `doctor` 与 `make dev` 联调）；
- 若 `web/dist` 存在则托管 Vite 构建产物（ADR-18：单进程托管 SPA）。
业务路由在 MS1 / MS3 / MS4 / MS5 按执行计划 §6.2 追加。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from traceproof import __version__


def web_dist_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "web" / "dist"


def create_app() -> FastAPI:
    app = FastAPI(
        title="TraceProof",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "traceproof", "version": __version__}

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
