"""真实 browser-use 探索阶段执行器（generate 的 explore 阶段）。

与 `docs/execution-plan` T3-3 / G3-5 对齐：
- 探索失败 / 预算耗尽不阻塞生成主链：阶段以输出记录失败原因并完成；
- 证据（步骤、截图、Network/Console 摘要）落到证据目录，阶段产物登记
  `explore_result` 与逐张 screenshot 的 `ArtifactSpec`；
- 只允许访问配置的 demo SUT（`validate_demo_target`），且不绕过 `DomainGuard`。
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from traceproof.config import AppConfig, resolve_evidence_root
from traceproof.orchestrator.executor import ArtifactSpec, StageContext, StageResult
from traceproof.runners.explore_runner import (
    DEFAULT_TIME_BUDGET_S,
    build_explore_plan,
    default_demo_task,
    persist_explore_result,
    run_browser_use_explore,
)
from traceproof.runners.explorer import ExplorePlan, ExploreResult

if TYPE_CHECKING:
    from traceproof.orchestrator.store import OrchestrationStore

HEADLESS_ENV = "TRACEPROOF_EXPLORE_HEADLESS"
MAX_STEPS_ENV = "TRACEPROOF_EXPLORE_MAX_STEPS"

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")

ExplorerRunner = Callable[[ExplorePlan, AppConfig, Path], Awaitable[ExploreResult]]


def _file_sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _plan_from_task(detail: dict[str, Any], config: AppConfig) -> ExplorePlan:
    task = detail.get("task") or {}
    goal = str(task.get("goal") or "").strip()
    source = str(task.get("source") or "").strip()
    text = goal or source
    target_url: str | None = None
    for candidate in (source, goal):
        match = _URL_RE.search(candidate or "")
        if match:
            target_url = match.group(0).rstrip(").,;，。；")
            break
    try:
        headless_raw = os.environ.get(HEADLESS_ENV, "1").strip().lower()
        steps_raw = os.environ.get(MAX_STEPS_ENV, "").strip()
        return build_explore_plan(
            config,
            target_url=target_url,
            task=text[:2000] if text else None,
            max_steps=int(steps_raw) if steps_raw else None,
            time_budget_s=DEFAULT_TIME_BUDGET_S,
            headless=headless_raw not in ("0", "false", "no", "off"),
        )
    except ValueError:
        # 任务说明里若写了非 demo SUT 地址，回退到默认 demo 入口（探索失败不阻塞主链）
        base = build_explore_plan(
            config,
            headless=os.environ.get(HEADLESS_ENV, "1").strip().lower() not in ("0", "false", "no", "off"),
        )
        task_text = text[:2000] if text else default_demo_task(base.target_url)
        return base.model_copy(update={"task": task_text})


class ExploreExecutor:
    """generate 任务 `explore` 阶段的真实执行器（可注入 runner 便于单测）。"""

    def __init__(
        self,
        *,
        store: OrchestrationStore,
        config: AppConfig,
        runner: ExplorerRunner | None = None,
    ) -> None:
        self.store = store
        self.config = config
        self._runner = runner

    async def execute(self, ctx: StageContext) -> StageResult:
        if ctx.cancelled():
            return StageResult(cancelled=True)
        detail = self.store.get_task_detail(ctx.task_id)
        plan = _plan_from_task(detail, self.config)
        run_dir = resolve_evidence_root(self.config) / "explore" / ctx.task_id / ctx.stage_id
        base_output: dict[str, Any] = {
            "stage": ctx.stage_key,
            "executor": ctx.executor,
            "attempt": ctx.attempt,
            "plan": plan.model_dump(mode="json"),
        }
        try:
            if self._runner is not None:
                result = await self._runner(plan, self.config, run_dir)
            else:
                result = await run_browser_use_explore(plan, config=self.config, run_dir=run_dir)
        except Exception as exc:  # noqa: BLE001 - 探索不可用不阻塞生成主链
            return StageResult(
                output={
                    **base_output,
                    "status": "failed",
                    "reason": f"{type(exc).__name__}: {exc}"[:2000],
                    "step_count": 0,
                    "screenshots": [],
                }
            )
        summary, digest, result_path = persist_explore_result(result, run_dir)
        if ctx.cancelled():
            return StageResult(cancelled=True)
        artifacts: list[ArtifactSpec] = [
            ArtifactSpec(
                kind="explore_result",
                name="explore.json",
                sha256=digest,
                meta={
                    "path": str(result_path),
                    "status": summary["status"],
                    "step_count": summary["step_count"],
                    "screenshot_count": len(summary["screenshots"]),
                },
            )
        ]
        for shot in summary["screenshots"]:
            shot_path = run_dir / shot["file"]
            artifacts.append(
                ArtifactSpec(
                    kind="screenshot",
                    name=shot["name"],
                    sha256=_file_sha256(shot_path),
                    meta={
                        "path": str(shot_path),
                        "step": shot["step"],
                        "size_bytes": shot["size_bytes"],
                    },
                )
            )
        return StageResult(output={**base_output, **summary}, artifacts=tuple(artifacts))


__all__ = ["ExplorerRunner", "ExploreExecutor"]
