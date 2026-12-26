"""阶段执行器协议与 MS1 假执行器（G1-3 / G1-5）。

阶段执行器只负责产出一个 `StageResult`（output / artifacts / runs / error），不直接写业务表；
落库、状态推进、事件与审计由存储层在提交事务里完成。真实执行器（AI / 编译 / Playwright）在
MS2–MS4 实现同一协议。
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from traceproof.core.contracts.base import ErrorInfo
from traceproof.core.contracts.evidence import EvidencePack


@dataclass(frozen=True)
class ArtifactSpec:
    kind: str
    name: str
    sha256: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvidenceSpec:
    """Run 产出的证据包（G2-2 / G2-4）：由执行器在临时目录构建、提交事务时与 Run 一起落库。"""

    pack: EvidencePack
    manifest_hash: str
    raw_result: dict[str, Any] = field(default_factory=dict)
    raw_result_hash: str | None = None


@dataclass(frozen=True)
class RunSpec:
    """一次回归 / 评测运行的结果摘要（G4 起绑定 run_manifest；MS1 允许无清单）。"""

    status: str
    summary: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    manifest_id: str | None = None
    evidence: EvidenceSpec | None = None


@dataclass(frozen=True)
class StageResult:
    output: dict[str, Any] = field(default_factory=dict)
    artifacts: tuple[ArtifactSpec, ...] = ()
    runs: tuple[RunSpec, ...] = ()
    error: ErrorInfo | None = None
    cancelled: bool = False


@dataclass(frozen=True)
class StageContext:
    task_id: str
    task_type: str
    env: str
    stage_id: str
    stage_key: str
    stage_kind: str
    executor: str
    attempt: int
    cancelled: Callable[[], bool] = field(default=lambda: False)


class StageExecutor(Protocol):
    async def execute(self, ctx: StageContext) -> StageResult: ...


HookFn = Callable[[StageContext], "StageResult | Awaitable[StageResult]"]

_RUN_LIKE_EXECUTORS = frozenset({"run", "explore", "dry_run", "eval"})


class FakeExecutor:
    """MS1 假执行器：不碰浏览器 / 模型，用来跑通编排状态机与 G1 验收。

    - `stage_delay_s`：每个阶段模拟耗时（取消轮询时按小片 sleep，可及时响应取消信号）；
    - `runs_per_execute`：`run` 执行器每次产出多少条 `run`（验证多 Run 聚合）；
    - `hooks`：按阶段 key 覆盖行为（抛错、返回多 Run、等待取消等测试用）。
    """

    def __init__(
        self,
        *,
        stage_delay_s: float = 0.0,
        runs_per_execute: int = 2,
        hooks: Mapping[str, HookFn] | None = None,
    ) -> None:
        self.stage_delay_s = max(0.0, float(stage_delay_s))
        self.runs_per_execute = max(1, int(runs_per_execute))
        self.hooks: dict[str, HookFn] = dict(hooks or {})

    async def execute(self, ctx: StageContext) -> StageResult:
        hook = self.hooks.get(ctx.stage_key)
        if hook is not None:
            outcome = hook(ctx)
            if inspect.isawaitable(outcome):
                return await outcome
            return outcome
        await self._delay(ctx)
        if ctx.cancelled():
            return StageResult(cancelled=True)
        return self._default_result(ctx)

    async def _delay(self, ctx: StageContext) -> None:
        deadline = time.monotonic() + self.stage_delay_s
        while True:
            if ctx.cancelled():
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            await asyncio.sleep(min(remaining, 0.02))

    def _default_result(self, ctx: StageContext) -> StageResult:
        output: dict[str, Any] = {
            "stage": ctx.stage_key,
            "executor": ctx.executor,
            "attempt": ctx.attempt,
            "fake": True,
        }
        if ctx.executor in _RUN_LIKE_EXECUTORS:
            artifact = ArtifactSpec(
                kind="stage_output",
                name=f"{ctx.stage_key}.json",
                meta={"stage": ctx.stage_key, "attempt": ctx.attempt},
            )
            runs: tuple[RunSpec, ...] = ()
            if ctx.executor == "run":
                runs = tuple(
                    RunSpec(
                        status="passed",
                        summary={
                            "seq": index + 1,
                            "verdicts": {"pass": 2, "fail": 0},
                            "fake": True,
                        },
                        cost_usd=round(0.01 * (index + 1), 4),
                    )
                    for index in range(self.runs_per_execute)
                )
                output["runs"] = len(runs)
            return StageResult(output=output, artifacts=(artifact,), runs=runs)
        return StageResult(output=output)


__all__ = [
    "ArtifactSpec",
    "EvidenceSpec",
    "FakeExecutor",
    "RunSpec",
    "StageContext",
    "StageExecutor",
    "StageResult",
]
