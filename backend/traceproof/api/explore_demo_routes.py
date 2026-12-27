"""UI 自动化探索演示 API（browser-use 真实模型 + demo SUT）。

仅本机演示用（控制进程默认绑定 127.0.0.1）：
- `POST /api/explore-demo/runs` 启动一次有界探索（目标仅允许 `runner.demo_base_url` 同源）；
- `GET /api/explore-demo/runs` 列出最近演示运行；
- `GET /api/explore-demo/runs/{run_id}` 查询状态 / 步骤 / 最终结果 / 截图 URL；
- `GET /api/explore-demo/runs/{run_id}/screenshots/{name}` 读取落盘截图；
- `GET /api/explore-demo/model` 返回模型配置摘要（不含密钥）。

不做任意 URL 导航（防 SSRF）；`headless=false` 时由 browser-use 驱动弹出可见浏览器窗口，
用户可实时看到 UI 自动化操作，再在页面里回看步骤与截图。
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from traceproof.config import AppConfig, resolve_evidence_root
from traceproof.orchestrator.errors import InvalidInputError, InvalidStateError, NotFoundError
from traceproof.runners.explore_runner import (
    default_task_for_target,
    domain_allowlist_for,
    explore_allowed_domains,
    is_demo_sut_url,
    model_summary,
    persist_explore_result,
    run_browser_use_explore,
    validate_demo_target,
)
from traceproof.runners.explorer import ExplorePlan, ExploreResult

router = APIRouter(prefix="/api/explore-demo", tags=["explore-demo"])

_RUN_ID_RE = re.compile(r"^EXP-[A-Za-z0-9_-]{4,64}$")
_FILE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,140}$")


class ExploreDemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_url: str | None = Field(
        default=None, max_length=2000, description="演示入口，默认 demo SUT /login"
    )
    task: str | None = Field(
        default=None,
        max_length=2000,
        description="自然语言探索任务；留空使用内置 CUT30 下单任务",
    )
    max_steps: int | None = Field(default=None, ge=1, le=50)
    time_budget_s: float | None = Field(default=None, ge=30, le=900)
    headless: bool = Field(default=False, description="false 时弹出可见浏览器窗口（演示效果）")


def _now() -> str:
    return datetime.now(UTC).isoformat()


class ExploreDemoManager:
    """演示运行的进程内状态 + 磁盘结果（`data/evidence/explore-demo/<run_id>/`）。"""

    def __init__(
        self,
        config: AppConfig,
        *,
        runner: Any | None = None,
    ) -> None:
        self.config = config
        self._runner = runner or run_browser_use_explore
        self._base_dir = resolve_evidence_root(config) / "explore-demo"
        self._runs: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ 查询 / 启动

    def _run_dir(self, run_id: str) -> Path:
        if not _RUN_ID_RE.match(run_id):
            raise NotFoundError("explore_demo_run", run_id)
        return self._base_dir / run_id

    def _public(self, state: dict[str, Any]) -> dict[str, Any]:
        run_id = state["run_id"]
        payload = {key: value for key, value in state.items() if key != "_task"}
        result = payload.get("result")
        if isinstance(result, dict):
            shots = []
            for shot in result.get("screenshots") or []:
                if not isinstance(shot, dict):
                    continue
                item = dict(shot)
                name = item.get("name")
                if isinstance(name, str) and name:
                    item["url"] = f"/api/explore-demo/runs/{run_id}/screenshots/{name}"
                shots.append(item)
            payload["result"] = {**result, "screenshots": shots}
        return payload

    def _write_state(self, state: dict[str, Any]) -> None:
        run_dir = self._run_dir(state["run_id"])
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            raw = json.dumps(self._public(state), ensure_ascii=False, indent=2).encode("utf-8")
            (run_dir / "state.json").write_bytes(raw)
        except OSError:
            pass

    def _load_state(self, run_id: str) -> dict[str, Any] | None:
        run_dir = self._run_dir(run_id)
        path = run_dir / "state.json"
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("run_id") == run_id else None

    async def start(self, payload: ExploreDemoRequest) -> dict[str, Any]:
        try:
            target = validate_demo_target(self.config, payload.target_url)
        except ValueError as exc:
            raise InvalidInputError(str(exc)) from None
        task_text = (payload.task or "").strip()
        if not task_text:
            if is_demo_sut_url(self.config, target):
                task_text = default_task_for_target(self.config, target)
            else:
                raise InvalidInputError("外部白名单目标需要填写任务说明；内置 CUT30 任务仅适用于 demo SUT")
        if len(task_text) > 2000:
            raise InvalidInputError("task 说明不能超过 2000 字符")
        max_steps = 16 if payload.max_steps is None else payload.max_steps
        budget = 300.0 if payload.time_budget_s is None else payload.time_budget_s
        plan = ExplorePlan(
            target_url=target,
            task=task_text,
            max_steps=max_steps,
            time_budget_s=budget,
            domain_allowlist=domain_allowlist_for(self.config, target),
            headless=payload.headless,
        )
        async with self._lock:
            active = next(
                (run_id for run_id, state in self._runs.items() if state.get("status") == "running"),
                None,
            )
            if active is not None:
                raise InvalidStateError(
                    "已有探索演示正在运行，请等待完成后再启动下一次",
                    details={"running_run_id": active},
                )
            stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
            run_id = f"EXP-{stamp}-{secrets.token_hex(2)}"
            state: dict[str, Any] = {
                "run_id": run_id,
                "status": "running",
                "phase": "exploring",
                "created_at": _now(),
                "finished_at": None,
                "plan": plan.model_dump(mode="json"),
                "result": None,
                "error": None,
                "model": model_summary(self.config),
            }
            self._runs[run_id] = state
            self._write_state(state)
            task = asyncio.create_task(self._execute(run_id, plan, self._run_dir(run_id)))
            self._tasks[run_id] = task
            return self._public(state)

    async def _execute(self, run_id: str, plan: ExplorePlan, run_dir: Path) -> None:
        state = self._runs[run_id]
        try:
            result: ExploreResult = await self._runner(plan, config=self.config, run_dir=run_dir)
            summary, _digest, _path = persist_explore_result(result, run_dir)
            state["result"] = summary
            if result.status == "ok":
                state["status"] = "succeeded"
                state["phase"] = "done"
            else:
                state["status"] = "failed"
                state["phase"] = "failed"
                state["error"] = result.reason or f"explore_status={result.status}"
        except asyncio.CancelledError:
            state["status"] = "cancelled"
            state["phase"] = "cancelled"
            state["error"] = "cancelled"
            raise
        except Exception as exc:  # noqa: BLE001 - 演示错误需要清楚回传且不含密钥
            state["status"] = "failed"
            state["phase"] = "failed"
            state["error"] = f"{type(exc).__name__}: {exc}"[:2000]
        finally:
            state["finished_at"] = _now()
            self._write_state(state)
            self._tasks.pop(run_id, None)

    async def get(self, run_id: str) -> dict[str, Any]:
        state = self._runs.get(run_id)
        if state is None:
            state = self._load_state(run_id)
        if state is None:
            raise NotFoundError("explore_demo_run", run_id)
        return self._public(state)

    async def list(self, limit: int = 20) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        if self._base_dir.is_dir():
            for path in sorted(self._base_dir.glob("EXP-*/state.json"), reverse=True)[:limit]:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict) and isinstance(data.get("run_id"), str):
                    merged[data["run_id"]] = data
        for run_id, state in self._runs.items():
            merged[run_id] = self._public(state)
        runs = sorted(
            merged.values(),
            key=lambda item: str(item.get("created_at") or ""),
            reverse=True,
        )
        return runs[:limit]

    def screenshot_path(self, run_id: str, name: str) -> Path:
        if not _FILE_NAME_RE.match(name) or ".." in name:
            raise NotFoundError("explore_demo_screenshot", name)
        run_dir = self._run_dir(run_id)
        path = (run_dir / "screenshots" / name).resolve()
        try:
            path.relative_to((run_dir / "screenshots").resolve())
        except ValueError:
            raise NotFoundError("explore_demo_screenshot", name) from None
        if not path.is_file():
            raise NotFoundError("explore_demo_screenshot", name)
        return path

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()


def _manager(request: Request) -> ExploreDemoManager:
    manager = getattr(request.app.state, "explore_demo", None)
    if not isinstance(manager, ExploreDemoManager):
        raise InvalidStateError(
            "探索演示未初始化（服务未完成启动）",
            code="manager_unavailable",
            status_code=503,
        )
    return manager


@router.get("/model")
def get_explore_demo_model(request: Request) -> dict[str, Any]:
    manager = _manager(request)
    return {
        "model": model_summary(manager.config),
        "default_task": default_task_for_target(manager.config, None),
        "allowed_domains": list(explore_allowed_domains(manager.config)),
    }


@router.post("/runs", status_code=202)
async def start_explore_demo(payload: ExploreDemoRequest, request: Request) -> dict[str, Any]:
    return await _manager(request).start(payload)


@router.get("/runs")
async def list_explore_demo_runs(request: Request, limit: int = 20) -> dict[str, Any]:
    runs = await _manager(request).list(limit)
    return {"runs": runs, "total": len(runs)}


@router.get("/runs/{run_id}")
async def get_explore_demo_run(run_id: str, request: Request) -> dict[str, Any]:
    return await _manager(request).get(run_id)


@router.get("/runs/{run_id}/screenshots/{name}")
def get_explore_demo_screenshot(run_id: str, name: str, request: Request) -> FileResponse:
    path = _manager(request).screenshot_path(run_id, name)
    media = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return FileResponse(path, media_type=media)


__all__ = ["ExploreDemoManager", "ExploreDemoRequest", "router"]
