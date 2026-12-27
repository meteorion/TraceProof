"""内嵌 asyncio worker：从 `queued` 取任务、租约心跳、过期 `running` 恢复、取消信号（MS1 / G1-3）。

- 单进程协程循环，按 `concurrency`（默认 1）并发推进任务；
- 认领由 `OrchestrationStore.claim_next_stage` 在 `BEGIN IMMEDIATE` 事务内完成（跨进程互斥）；
- 每个阶段执行期间跑租约心跳（`renew_lease`）并轮询取消信号（`is_task_cancelled`）；
- 阶段执行（可能慢）在事务之外，提交结果时校验 fencing（租约 / owner / attempt）；
- `waiting_human` 任务不被认领；人工 resolve 后任务回 `queued`，worker 从下一阶段继续。
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections import Counter
from typing import Any

from traceproof.core.contracts.base import ErrorInfo
from traceproof.gateway.contracts import BudgetExceeded
from traceproof.logging import get_logger
from traceproof.orchestrator.executor import (
    FakeExecutor,
    StageContext,
    StageExecutor,
    StageResult,
)
from traceproof.orchestrator.store import (
    DEFAULT_LEASE_TTL_S,
    ClaimedStage,
    OrchestrationStore,
)

logger = get_logger("worker")


class OrchestratorWorker:
    """内嵌 worker：`start()` 起后台协程，`stop()` 停；测试用 `run_until_idle()` 同步推进。"""

    def __init__(
        self,
        store: OrchestrationStore,
        *,
        executor: StageExecutor | None = None,
        owner: str | None = None,
        concurrency: int = 1,
        lease_ttl: float = DEFAULT_LEASE_TTL_S,
        poll_interval: float = 0.05,
    ) -> None:
        self.store = store
        self.executor: StageExecutor = executor or FakeExecutor()
        self.owner = owner or f"worker-{uuid.uuid4().hex[:8]}"
        self.concurrency = max(1, int(concurrency))
        self.lease_ttl = max(0.05, float(lease_ttl))
        self.poll_interval = max(0.01, float(poll_interval))
        self._loop_task: asyncio.Task[None] | None = None
        self._active: set[asyncio.Task[None]] = set()
        self._stopping = False
        self.stats: Counter[str] = Counter()

    # ------------------------------------------------------------ 生命周期

    async def start(self) -> None:
        if self._loop_task is not None:
            return
        self._stopping = False
        self._loop_task = asyncio.create_task(self._main_loop(), name=f"traceproof-worker-{self.owner}")
        logger.info(
            "worker.started owner=%s concurrency=%s lease_ttl=%s",
            self.owner,
            self.concurrency,
            self.lease_ttl,
        )

    async def stop(self, *, timeout: float = 15.0) -> None:
        self._stopping = True
        if self._loop_task is not None:
            self._loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._loop_task
            self._loop_task = None
        pending = list(self._active)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending, timeout=timeout)
            for task in pending:
                if not task.done():
                    task.cancel()
        self._active.clear()
        logger.info("worker.stopped owner=%s stats=%s", self.owner, dict(self.stats))

    # ------------------------------------------------------------ 主循环

    async def _main_loop(self) -> None:
        while not self._stopping:
            try:
                await self._fill_slots()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单轮异常不让循环退出
                self.stats["errors"] += 1
                logger.error("worker.loop_failed error=%s", f"{type(exc).__name__}: {exc}")
            await asyncio.sleep(self.poll_interval)

    async def _fill_slots(self) -> None:
        done = {task for task in self._active if task.done()}
        for task in done:
            self._active.discard(task)
            if task.cancelled():
                continue
            exc = task.exception()
            if exc is not None:
                self.stats["errors"] += 1
                logger.error("worker.task_failed error=%s", f"{type(exc).__name__}: {exc}")
        while not self._stopping and len(self._active) < self.concurrency:
            claim = await asyncio.to_thread(self.store.claim_next_stage, self.owner, self.lease_ttl)
            if claim is None:
                break
            self.stats["claimed"] += 1
            self._active.add(asyncio.create_task(self._run_claim(claim)))

    async def run_until_idle(self, *, timeout: float = 30.0) -> int:
        """顺序处理掉当前所有可执行任务（不轮询等待，测试 / 一次清空队列用）。返回认领次数。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        processed = 0
        while loop.time() < deadline:
            claim = await asyncio.to_thread(self.store.claim_next_stage, self.owner, self.lease_ttl)
            if claim is None:
                return processed
            processed += 1
            self.stats["claimed"] += 1
            await self._run_claim(claim)
        return processed

    # ------------------------------------------------------------ 阶段执行

    async def _run_claim(self, claim: ClaimedStage) -> None:
        current: ClaimedStage | None = claim
        while current is not None:
            result = await self._execute_stage(current)
            outcome = await asyncio.to_thread(
                self.store.commit_stage_result, current, result, lease_ttl=self.lease_ttl
            )
            self.stats[f"outcome_{outcome.outcome}"] += 1
            if outcome.next is None:
                logger.info(
                    "worker.stage_finished task_id=%s stage=%s attempt=%s outcome=%s",
                    current.task_id,
                    current.stage_key,
                    current.attempt,
                    outcome.outcome,
                )
                return
            current = outcome.next

    async def _execute_stage(self, claim: ClaimedStage) -> StageResult:
        cancel_event = asyncio.Event()
        heartbeat = asyncio.create_task(
            self._heartbeat(claim, cancel_event), name=f"traceproof-heartbeat-{claim.task_id}"
        )
        ctx = StageContext(
            task_id=claim.task_id,
            task_type=claim.task_type,
            env=claim.env,
            stage_id=claim.stage_id,
            stage_key=claim.stage_key,
            stage_kind=claim.stage_kind,
            executor=claim.executor,
            attempt=claim.attempt,
            cancelled=cancel_event.is_set,
        )
        try:
            return await self.executor.execute(ctx)
        except asyncio.CancelledError:
            raise
        except BudgetExceeded as exc:
            # 预算触顶：不重试、不重新入队，任务终态 failed + blocked/budget_exceeded
            # （docs/contracts/ms3-api-contract.md §6.2；v0 TaskStatus 无 blocked 枚举值）。
            details = dict(exc.details or {})
            details["blocked"] = True
            return StageResult(
                error=ErrorInfo(
                    code="budget_exceeded",
                    message=str(exc),
                    retryable=False,
                    details=details,
                )
            )
        except Exception as exc:  # noqa: BLE001 - 执行器崩溃按可重试错误提交
            return StageResult(
                error=ErrorInfo(
                    code="executor_error",
                    message=f"{type(exc).__name__}: {exc}",
                    retryable=True,
                )
            )
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat

    async def _heartbeat(self, claim: ClaimedStage, cancel_event: asyncio.Event) -> None:
        """执行期间续租；检测到取消信号或租约丢失时通知执行器尽快退出。"""
        interval = max(0.02, self.lease_ttl / 3.0)
        while True:
            await asyncio.sleep(interval)
            try:
                renewed = await asyncio.to_thread(
                    self.store.renew_lease, claim.task_id, claim.owner, self.lease_ttl
                )
                cancelled = await asyncio.to_thread(self.store.is_task_cancelled, claim.task_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("worker.heartbeat_failed task_id=%s error=%s", claim.task_id, exc)
                continue
            if cancelled or not renewed:
                cancel_event.set()
                return


def worker_summary(worker: OrchestratorWorker) -> dict[str, Any]:
    return {"owner": worker.owner, "stats": dict(worker.stats)}


__all__ = ["OrchestratorWorker", "worker_summary"]
