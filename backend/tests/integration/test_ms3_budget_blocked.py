"""MS3 预算触顶语义：BudgetExceeded → task failed + blocked/budget_exceeded，不自动重试（§6.2）。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from traceproof.gateway.contracts import BudgetExceeded
from traceproof.orchestrator.executor import StageContext, StageResult
from traceproof.orchestrator.store import OrchestrationStore
from traceproof.orchestrator.worker import OrchestratorWorker

pytestmark = pytest.mark.integration


class _BudgetExceedingExecutor:
    def __init__(self, limit_type: str = "task") -> None:
        self.limit_type = limit_type
        self.calls = 0

    async def execute(self, ctx: StageContext) -> StageResult:
        self.calls += 1
        raise BudgetExceeded(
            task_id=ctx.task_id,
            limit_type=self.limit_type,  # type: ignore[arg-type]
            spent_usd=0.1234,
            limit_usd=0.1,
        )


def test_budget_exceeded_marks_task_failed_blocked_without_retry(tmp_path: Path) -> None:
    store = OrchestrationStore(tmp_path / "budget.db")
    try:
        created = store.create_task(task_type="regression", env="demo", project_id="demo")
        task_id = created.task.id
        store.start_task(task_id)

        executor = _BudgetExceedingExecutor()
        worker = OrchestratorWorker(store, executor=executor, owner="w1", lease_ttl=5.0)
        assert asyncio.run(worker.run_until_idle()) == 1
        # 不自动重试、不重新入队：再次推进不应再认领
        assert asyncio.run(worker.run_until_idle()) == 0
        assert executor.calls == 1

        detail = store.get_task_detail(task_id)
        task = detail["task"]
        assert task["status"] == "failed"
        assert task["error"]["code"] == "budget_exceeded"
        assert task["error"]["retryable"] is False
        assert task["error"]["details"]["blocked"] is True
        assert task["error"]["details"]["limit_type"] == "task"
        assert task["error"]["details"]["spent_usd"] == pytest.approx(0.1234)
        assert task["error"]["details"]["limit_usd"] == pytest.approx(0.1)

        failed_stage = detail["stages"][0]
        assert failed_stage["status"] == "failed"
        assert failed_stage["attempt"] == 1
        assert failed_stage["error"]["code"] == "budget_exceeded"
        assert failed_stage["error"]["retryable"] is False

        event_types = [e["type"] for e in detail["events"]]
        assert "stage.failed" in event_types
        assert "task.failed" in event_types
        queued_events = [e for e in detail["events"] if e["type"] == "task.queued"]
        assert len(queued_events) == 1
        assert queued_events[0]["payload"].get("reason") != "retry"
        assert store.verify_chains()["ok"]
    finally:
        store.close()


def test_budget_exceeded_day_limit_keeps_limit_type(tmp_path: Path) -> None:
    store = OrchestrationStore(tmp_path / "budget_day.db")
    try:
        created = store.create_task(task_type="eval", env="demo", project_id="demo")
        store.start_task(created.task.id)
        worker = OrchestratorWorker(
            store, executor=_BudgetExceedingExecutor("day"), owner="w1", lease_ttl=5.0
        )
        assert asyncio.run(worker.run_until_idle()) == 1
        task = store.get_task_detail(created.task.id)["task"]
        assert task["status"] == "failed"
        assert task["error"]["code"] == "budget_exceeded"
        assert task["error"]["details"]["blocked"] is True
        assert task["error"]["details"]["limit_type"] == "day"
    finally:
        store.close()
