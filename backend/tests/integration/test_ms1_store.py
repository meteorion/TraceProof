"""MS1 集成测试：状态机 / 事件链 / worker / 租约恢复 / 取消 / 幂等 / 并发（G1-1 ~ G1-5）。"""

from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import inspect

from traceproof.core.contracts.base import ErrorInfo
from traceproof.core.contracts.enums import (
    HumanTaskStatus,
    TaskStatus,
)
from traceproof.db.engine import create_sqlite_engine
from traceproof.db.migrate import current_revision, downgrade_db, head_revision, upgrade_db
from traceproof.orchestrator.errors import InvalidStateError, NotFoundError
from traceproof.orchestrator.executor import ArtifactSpec, FakeExecutor, RunSpec, StageResult
from traceproof.orchestrator.store import OrchestrationStore
from traceproof.orchestrator.worker import OrchestratorWorker

pytestmark = pytest.mark.integration

MS1_TABLES = {
    "alembic_version",
    "task",
    "task_stage",
    "stage_run",
    "run_manifest",
    "manifest_entry",
    "run",
    "human_task",
    "artifact",
    "event",
    "audit_log",
    "evidence_pack",
    "verdict",
    "project",
    "application",
    "environment",
    "credential_ref",
    "source",
    "source_anchor",
    "candidate",
    "confirmation_point",
    "candidate_decision",
    "case_entity",
    "case_version",
    "case_review",
    "model_usage",
    "assertion_def",
    "locator",
    "test_set",
    "test_set_ref",
    "test_set_rule",
    "baseline",
    "case_execution",
    "attempt",
    "human_confirmation",
    "seed_defect",
    "eval_run",
    "eval_metric",
}


class FakeClock:
    def __init__(self) -> None:
        self.current = datetime(2026, 12, 26, 8, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


def _open(tmp_path: Path, name: str = "tp.db", **kwargs: object) -> OrchestrationStore:
    return OrchestrationStore(tmp_path / name, **kwargs)  # type: ignore[arg-type]


def _event_types(detail: dict) -> list[str]:
    return [str(item["type"]) for item in detail["events"]]


# ---------------------------------------------------------------- G1-1 迁移与约束


def test_migration_roundtrip_and_wal(tmp_path: Path) -> None:
    db = tmp_path / "mig.db"
    assert current_revision(db) is None
    upgrade_db(db)
    assert current_revision(db) == head_revision()
    engine = create_sqlite_engine(db)
    try:
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
            assert tables == MS1_TABLES
            journal = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
            assert str(journal).lower() == "wal"
            fk = conn.exec_driver_sql("PRAGMA foreign_keys").scalar()
            assert int(fk) == 1
    finally:
        engine.dispose()

    downgrade_db(db)
    engine = create_sqlite_engine(db)
    try:
        with engine.connect() as conn:
            assert set(inspect(conn).get_table_names()) == {"alembic_version"}
    finally:
        engine.dispose()

    upgrade_db(db)
    assert current_revision(db) == head_revision()
    engine = create_sqlite_engine(db)
    try:
        with engine.connect() as conn:
            assert set(inspect(conn).get_table_names()) == MS1_TABLES
    finally:
        engine.dispose()


def test_upgrade_creates_missing_parent_directory(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "state" / "traceproof.db"
    assert not db.parent.exists()
    upgrade_db(db)
    assert db.is_file()
    assert current_revision(db) == head_revision()


def test_stage_run_attempt_is_unique(tmp_path: Path) -> None:
    from sqlalchemy.exc import IntegrityError

    from traceproof.db.models import StageRunRow

    store = _open(tmp_path)
    try:
        created = store.create_task(task_type="eval", env="demo", project_id="demo")
        stage = created.stages[0]
        from sqlalchemy.orm import Session

        with Session(store.engine) as session:
            with pytest.raises(IntegrityError):
                with session.begin():
                    session.add(
                        StageRunRow(
                            task_id=created.task.id,
                            stage_id=stage.id,
                            stage_key=stage.key,
                            attempt=1,
                            owner="a",
                            outcome="started",
                            started_at=store.now(),
                        )
                    )
                    session.add(
                        StageRunRow(
                            task_id=created.task.id,
                            stage_id=stage.id,
                            stage_key=stage.key,
                            attempt=1,
                            owner="b",
                            outcome="started",
                            started_at=store.now(),
                        )
                    )
                    session.flush()
    finally:
        store.close()


# ---------------------------------------------------------------- G1-2 / G1-4 创建与确认去向


def test_create_task_confirmation_targets_and_not_auto_executed(tmp_path: Path) -> None:
    store = _open(tmp_path)
    try:
        generate = store.create_task(
            task_type="generate", entry="prd", env="demo", project_id="demo", goal="PRD 生成"
        )
        assert generate.task.status is TaskStatus.WAITING_HUMAN
        assert generate.created
        assert [s.key for s in generate.stages] == [
            "intake",
            "explore",
            "pre_review",
            "review",
            "compile",
            "dry_run",
            "commit",
        ]
        regression = store.create_task(task_type="regression", env="demo", project_id="demo")
        assert regression.task.status is TaskStatus.PENDING_EXECUTION
        assert regression.task.entry == "test_set"
        evaluation = store.create_task(task_type="eval", env="demo", project_id="demo")
        assert evaluation.task.status is TaskStatus.PENDING_EXECUTION

        # 创建不自动执行：没有 worker / 未 start 时任务状态保持
        worker = OrchestratorWorker(store, executor=FakeExecutor(), owner="w1", lease_ttl=5.0)
        assert asyncio.run(worker.run_until_idle()) == 0

        detail = store.get_task_detail(generate.task.id)
        assert _event_types(detail) == ["task.created", "task.confirmed"]
        assert detail["stages"][0]["status"] == "pending"
        assert detail["runs"] == [] and detail["artifacts"] == []
        assert store.get_task_detail(regression.task.id)["task"]["status"] == "pending_execution"
        assert [t["id"] for t in store.list_tasks()] == [
            evaluation.task.id,
            regression.task.id,
            generate.task.id,
        ]
        assert store.verify_chains()["ok"]

        with pytest.raises(NotFoundError):
            store.get_task_detail("TASK-000000-999")
    finally:
        store.close()


def test_start_only_accepts_pending_execution(tmp_path: Path) -> None:
    store = _open(tmp_path)
    try:
        generate = store.create_task(task_type="generate", entry="prd", env="demo", project_id="demo")
        with pytest.raises(InvalidStateError) as excinfo:
            store.start_task(generate.task.id)
        assert excinfo.value.code == "invalid_state"
        regression = store.create_task(task_type="regression", env="demo", project_id="demo")
        started = store.start_task(regression.task.id, actor="tester")
        assert started.status is TaskStatus.QUEUED
        with pytest.raises(InvalidStateError):
            store.start_task(regression.task.id)
        with pytest.raises(NotFoundError):
            store.start_task("TASK-000000-777")
        events = _event_types(store.get_task_detail(regression.task.id))
        assert events[-2:] == ["task.start_requested", "task.queued"]
    finally:
        store.close()


# ---------------------------------------------------------------- G1-3 全流程 + 多 Run 聚合 + 人工节点


def test_worker_advances_to_human_then_succeeds_with_run_aggregation(tmp_path: Path) -> None:
    store = _open(tmp_path)
    try:
        created = store.create_task(task_type="regression", env="demo", project_id="demo", goal="回归")
        task_id = created.task.id
        store.start_task(task_id, actor="tester")
        worker = OrchestratorWorker(
            store,
            executor=FakeExecutor(stage_delay_s=0.0, runs_per_execute=2),
            owner="w1",
            lease_ttl=5.0,
        )
        # 第一次推进：停在人工确认阶段
        assert asyncio.run(worker.run_until_idle()) == 1
        detail = store.get_task_detail(task_id)
        assert detail["task"]["status"] == "waiting_human"
        assert detail["task"]["current_stage"] == "human_confirm"
        stages = {s["key"]: s for s in detail["stages"]}
        assert stages["human_confirm"]["status"] == "waiting_human"
        assert stages["human_confirm"]["attempt"] == 1
        assert stages["baseline"]["status"] == "pending"
        for key in ("intake", "queue_run", "execute", "verify", "report"):
            assert stages[key]["status"] == "done" and stages[key]["attempt"] == 1

        # 多 Run 聚合
        assert [r["status"] for r in detail["runs"]] == ["passed", "passed"]
        assert detail["run_summary"] == {
            "total_runs": 2,
            "by_status": {"passed": 2},
            "verdicts": {"pass": 4, "fail": 0},
            "cost_usd": 0.03,
        }
        assert len(detail["artifacts"]) == 1
        assert detail["artifacts"][0]["name"] == "execute.json"
        assert detail["artifacts"][0]["sha256"] is None
        assert len(detail["human_tasks"]) == 1
        human = detail["human_tasks"][0]
        assert human["kind"] == "confirm_verdict" and human["status"] == "pending"
        assert human["options"] == ["confirm", "reject"]
        assert human["stage_id"] == stages["human_confirm"]["id"]

        # waiting_human 不被 worker 认领
        assert asyncio.run(worker.run_until_idle()) == 0
        assert store.get_task_detail(task_id)["task"]["status"] == "waiting_human"

        # 决策必须在 options 内
        with pytest.raises(InvalidStateError) as excinfo:
            store.resolve_human_task(human["id"], decision="approve", actor="tester")
        assert excinfo.value.code == "invalid_decision"

        resolved, task = store.resolve_human_task(
            human["id"], decision="confirm", comment="证据齐全", actor="tester"
        )
        assert resolved.status is HumanTaskStatus.RESOLVED
        assert resolved.resolved_by == "tester"
        assert task.status is TaskStatus.QUEUED
        with pytest.raises(InvalidStateError):
            store.resolve_human_task(human["id"], decision="confirm", actor="tester")

        # 第二次推进：baseline 阶段后成功
        assert asyncio.run(worker.run_until_idle()) == 1
        detail = store.get_task_detail(task_id)
        assert detail["task"]["status"] == "succeeded"
        assert detail["task"]["ended_at"] is not None
        assert detail["task"]["error"] is None
        assert all(s["status"] == "done" for s in detail["stages"])
        assert all(s["attempt"] == 1 for s in detail["stages"])
        assert detail["stages"][5]["output"]["human"]["decision"] == "confirm"
        assert detail["run_summary"]["total_runs"] == 2
        events = _event_types(detail)
        for expected in (
            "task.created",
            "task.confirmed",
            "task.start_requested",
            "task.queued",
            "stage.started",
            "stage.completed",
            "artifact.produced",
            "run.completed",
            "stage.waiting_human",
            "human.requested",
            "human.resolved",
            "task.succeeded",
        ):
            assert expected in events, expected
        assert events.count("run.completed") == 2
        assert events.count("human.requested") == 1
        assert events.count("human.resolved") == 1
        assert events[-1] == "task.succeeded"
        assert asyncio.run(worker.run_until_idle()) == 0

        chains = store.verify_chains()
        assert chains["ok"], chains
        assert chains["event"]["count"] == len(detail["events"])
        # 审计动作：task.create / task.confirm / task.start / human.resolve
        assert chains["audit"]["count"] == 4
    finally:
        store.close()


# ---------------------------------------------------------------- G1-3 失败与重试


def test_retryable_error_retries_then_succeeds(tmp_path: Path) -> None:
    store = _open(tmp_path)
    try:
        created = store.create_task(task_type="regression", env="demo", project_id="demo")
        task_id = created.task.id
        store.start_task(task_id)
        seen: list[int] = []

        async def flaky(ctx):
            seen.append(ctx.attempt)
            if ctx.attempt < 3:
                return StageResult(error=ErrorInfo(code="transient", message="瞬时错误", retryable=True))
            return StageResult(
                output={"ok": True, "attempt": ctx.attempt},
                artifacts=(ArtifactSpec(kind="stage_output", name="execute.json"),),
                runs=(RunSpec(status="passed", summary={"verdicts": {"pass": 1}}, cost_usd=0.01),),
            )

        worker = OrchestratorWorker(
            store,
            executor=FakeExecutor(stage_delay_s=0.0, hooks={"execute": flaky}),
            owner="w1",
            lease_ttl=5.0,
        )
        processed = asyncio.run(worker.run_until_idle())
        assert processed >= 1
        detail = store.get_task_detail(task_id)
        assert detail["task"]["status"] == "waiting_human"
        execute = next(s for s in detail["stages"] if s["key"] == "execute")
        assert execute["attempt"] == 3 and execute["output"]["attempt"] == 3
        assert seen == [1, 2, 3]
        runs = [r for r in detail["stage_runs"] if r["stage_key"] == "execute"]
        assert [(r["attempt"], r["outcome"]) for r in runs] == [
            (1, "failed"),
            (2, "failed"),
            (3, "committed"),
        ]
        events = _event_types(detail)
        assert events.count("stage.failed") == 2
        assert events.count("stage.completed") >= 5
        assert "task.failed" not in events
        assert detail["run_summary"] == {
            "total_runs": 1,
            "by_status": {"passed": 1},
            "verdicts": {"pass": 1},
            "cost_usd": 0.01,
        }
        assert store.verify_chains()["ok"]
    finally:
        store.close()


def test_non_retryable_error_fails_task_and_keeps_artifacts(tmp_path: Path) -> None:
    store = _open(tmp_path)
    try:
        created = store.create_task(task_type="regression", env="demo", project_id="demo")
        task_id = created.task.id
        store.start_task(task_id)

        def broken(_ctx):
            return StageResult(
                error=ErrorInfo(code="env_unavailable", message="demo 环境不可用", retryable=False)
            )

        worker = OrchestratorWorker(
            store,
            executor=FakeExecutor(stage_delay_s=0.0, hooks={"verify": broken}),
            owner="w1",
            lease_ttl=5.0,
        )
        assert asyncio.run(worker.run_until_idle()) == 1
        detail = store.get_task_detail(task_id)
        assert detail["task"]["status"] == "failed"
        assert detail["task"]["error"]["code"] == "env_unavailable"
        assert detail["task"]["ended_at"] is not None
        verify = next(s for s in detail["stages"] if s["key"] == "verify")
        assert verify["status"] == "failed" and verify["attempt"] == 1
        assert verify["error"]["code"] == "env_unavailable"
        # 前面阶段产出的产物保留
        assert [a["name"] for a in detail["artifacts"]] == ["execute.json"]
        events = _event_types(detail)
        assert events[-2:] == ["stage.failed", "task.failed"]
        assert asyncio.run(worker.run_until_idle()) == 0
        with pytest.raises(InvalidStateError):
            store.start_task(task_id)
        assert store.verify_chains()["ok"]
    finally:
        store.close()


# ---------------------------------------------------------------- G1-5 租约恢复（in-process）与 fencing


def test_expired_lease_recovery_inprocess_and_fencing(tmp_path: Path) -> None:
    clock = FakeClock()
    store = _open(tmp_path, "recover.db", clock=clock)
    try:
        created = store.create_task(task_type="regression", env="demo", project_id="demo")
        task_id = created.task.id
        store.start_task(task_id, actor="tester")

        old_claim = store.claim_next_stage("w-old", lease_ttl=5.0)
        assert old_claim is not None
        assert (old_claim.stage_key, old_claim.attempt, old_claim.owner) == ("intake", 1, "w-old")
        # 租约未过期：别的 worker 拿不到
        assert store.claim_next_stage("w-other", lease_ttl=5.0) is None

        # 过期后旧 worker 再提交会被 fencing 拒绝（不写任何状态）
        clock.advance(10.0)
        stale = store.commit_stage_result(old_claim, StageResult(output={"stale": True}), lease_ttl=5.0)
        assert stale.outcome == "lease_lost"
        assert store.get_task_detail(task_id)["stages"][0]["status"] == "running"

        worker = OrchestratorWorker(
            store,
            executor=FakeExecutor(stage_delay_s=0.0, runs_per_execute=2),
            owner="w-new",
            lease_ttl=30.0,
        )
        assert asyncio.run(worker.run_until_idle()) == 1
        detail = store.get_task_detail(task_id)
        assert detail["task"]["status"] == "waiting_human"
        intake = detail["stages"][0]
        assert intake["attempt"] == 2 and intake["status"] == "done"
        runs = [r for r in detail["stage_runs"] if r["stage_key"] == "intake"]
        assert [(r["owner"], r["attempt"], r["outcome"]) for r in runs] == [
            ("w-old", 1, "abandoned"),
            ("w-new", 2, "committed"),
        ]
        # 已完成阶段不重复提交
        done_keys = [s["key"] for s in detail["stages"] if s["status"] == "done"]
        assert done_keys == ["intake", "queue_run", "execute", "verify", "report"]
        assert _event_types(detail).count("stage.completed") == 5
        assert len(detail["artifacts"]) == 1
        assert len(detail["human_tasks"]) == 1 and detail["human_tasks"][0]["status"] == "pending"
        assert store.verify_chains()["ok"]
    finally:
        store.close()


# ---------------------------------------------------------------- G1-5 取消保留产物与审计


def test_cancel_mid_run_preserves_artifacts_events_and_audit(tmp_path: Path) -> None:
    store = _open(tmp_path, "cancel.db")
    try:
        created = store.create_task(task_type="regression", env="demo", project_id="demo")
        task_id = created.task.id
        store.start_task(task_id, actor="tester")

        async def wait_for_cancel(ctx):
            while not ctx.cancelled():
                await asyncio.sleep(0.01)
            return StageResult(cancelled=True)

        worker = OrchestratorWorker(
            store,
            executor=FakeExecutor(stage_delay_s=0.0, hooks={"verify": wait_for_cancel}),
            owner="w1",
            lease_ttl=0.3,
            poll_interval=0.01,
        )

        async def scenario() -> None:
            await worker.start()
            try:
                deadline = time.monotonic() + 20
                statuses: dict[str, str] = {}
                while time.monotonic() < deadline:
                    detail = await asyncio.to_thread(store.get_task_detail, task_id)
                    statuses = {s["key"]: s["status"] for s in detail["stages"]}
                    if statuses.get("verify") == "running":
                        break
                    await asyncio.sleep(0.02)
                assert statuses.get("verify") == "running", statuses
                # 取消：执行中的 verify 被取消，后续阶段一并取消；已产出的 execute.json 保留
                cancelled = await asyncio.to_thread(
                    store.cancel_task, task_id, actor="tester", reason="test cancel"
                )
                assert cancelled.status is TaskStatus.CANCELLED
                await asyncio.sleep(0.4)
            finally:
                await worker.stop()

        asyncio.run(asyncio.wait_for(scenario(), timeout=40))

        detail = store.get_task_detail(task_id)
        assert detail["task"]["status"] == "cancelled"
        assert detail["task"]["ended_at"] is not None
        stages = {s["key"]: s for s in detail["stages"]}
        for key in ("intake", "queue_run", "execute"):
            assert stages[key]["status"] == "done"
        for key in ("verify", "report", "human_confirm", "baseline"):
            assert stages[key]["status"] == "cancelled"
        assert [a["name"] for a in detail["artifacts"]] == ["execute.json"]
        runs = [r for r in detail["stage_runs"] if r["stage_key"] == "verify"]
        assert [r["outcome"] for r in runs] == ["cancelled"]
        events = _event_types(detail)
        assert "artifact.produced" in events
        assert events[-1] == "task.cancelled"
        cancelled_payload = detail["events"][-1]["payload"]
        assert cancelled_payload["reason"] == "test cancel"
        assert cancelled_payload["preserved_artifacts"] == 1
        assert "verify" in cancelled_payload["cancelled_stages"]
        assert detail["task"]["lease_owner"] is None

        chains = store.verify_chains()
        assert chains["ok"], chains
        actions = [row.action for row in _audit_rows(store)]
        assert actions[-1] == "task.cancel"

        with pytest.raises(InvalidStateError):
            store.cancel_task(task_id, actor="tester")
        with pytest.raises(InvalidStateError):
            store.start_task(task_id)
    finally:
        store.close()


def _audit_rows(store: OrchestrationStore) -> list:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from traceproof.db.models import AuditRow

    with Session(store.engine) as session:
        return list(session.scalars(select(AuditRow).order_by(AuditRow.seq)))


# ---------------------------------------------------------------- G1-5 幂等与并发创建


def test_idempotent_key_and_concurrent_creates(tmp_path: Path) -> None:
    store = _open(tmp_path, "conc.db")
    try:
        with ThreadPoolExecutor(max_workers=10) as pool:
            same = list(
                pool.map(
                    lambda _: store.create_task(
                        task_type="eval",
                        env="demo",
                        project_id="demo",
                        idempotency_key="same-key",
                    ),
                    range(10),
                )
            )
        assert len({result.task.id for result in same}) == 1
        assert sum(1 for result in same if result.created) == 1
        assert len(store.list_tasks(limit=100)) == 1

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(
                pool.map(
                    lambda index: store.create_task(
                        task_type="eval",
                        env="demo",
                        project_id="demo",
                        goal=f"并发任务 {index}",
                    ),
                    range(10),
                )
            )
        assert len({result.task.id for result in results}) == 10
        assert len(store.list_tasks(limit=100)) == 11
        chains = store.verify_chains()
        assert chains["ok"], chains
        assert chains["event"]["count"] == 22
        assert chains["audit"]["count"] == 22
    finally:
        store.close()


def test_waiting_human_task_survives_worker_restart(tmp_path: Path) -> None:
    """重启（重新打开库 + 新 worker 实例）后 waiting_human 任务不丢、不被重复推进。"""
    db = tmp_path / "restart.db"
    store = _open(tmp_path, "restart.db")
    created = store.create_task(task_type="regression", env="demo", project_id="demo")
    task_id = created.task.id
    store.start_task(task_id)
    worker = OrchestratorWorker(store, executor=FakeExecutor(), owner="w1", lease_ttl=5.0)
    assert asyncio.run(worker.run_until_idle()) == 1
    store.close()

    store2 = OrchestrationStore(db)
    try:
        worker2 = OrchestratorWorker(store2, executor=FakeExecutor(), owner="w2", lease_ttl=5.0)
        assert asyncio.run(worker2.run_until_idle()) == 0
        detail = store2.get_task_detail(task_id)
        assert detail["task"]["status"] == "waiting_human"
        assert [h["status"] for h in detail["human_tasks"]] == ["pending"]
        resolved, task = store2.resolve_human_task(
            detail["human_tasks"][0]["id"], decision="confirm", actor="tester"
        )
        assert resolved.status is HumanTaskStatus.RESOLVED
        assert task.status is TaskStatus.QUEUED
        assert asyncio.run(worker2.run_until_idle()) == 1
        assert store2.get_task_detail(task_id)["task"]["status"] == "succeeded"
        assert store2.verify_chains()["ok"]
    finally:
        store2.close()


def test_human_tasks_store_filter_by_project_before_limit(tmp_path: Path) -> None:
    store = _open(tmp_path, "human-filter.db")
    try:
        worker = OrchestratorWorker(store, executor=FakeExecutor(), owner="w1", lease_ttl=5.0)
        task_ids: dict[str, list[str]] = {"demo": [], "other": []}
        for project_id in ("demo", "other", "demo"):
            created = store.create_task(task_type="regression", env="demo", project_id=project_id)
            task_ids[project_id].append(created.task.id)
            store.start_task(created.task.id)
        assert asyncio.run(worker.run_until_idle()) == 3

        demo = store.list_human_tasks(project_id="demo", status="pending")
        other = store.list_human_tasks(project_id="other", status="pending")
        assert {item["task_id"] for item in demo} == set(task_ids["demo"])
        assert {item["task_id"] for item in other} == set(task_ids["other"])
        assert store.count_human_tasks(project_id="demo", status="pending") == 2
        assert store.count_human_tasks(project_id="other", status="pending") == 1
        assert store.count_human_tasks(status="pending") == 3
        assert len(store.list_human_tasks(project_id="demo", limit=1)) == 1
        assert store.list_human_tasks(project_id="ghost") == []
        assert store.count_human_tasks(project_id="ghost") == 0
        assert len(store.list_human_tasks()) == 3
    finally:
        store.close()


def test_list_tasks_filter_by_type_before_limit(tmp_path: Path) -> None:
    store = _open(tmp_path, "task-type-filter.db")
    try:
        generate = store.create_task(task_type="generate", entry="prd", env="demo", project_id="demo")
        regression_a = store.create_task(task_type="regression", env="demo", project_id="demo")
        regression_b = store.create_task(task_type="regression", env="demo", project_id="other")
        eval_task = store.create_task(task_type="eval", env="demo", project_id="demo")

        assert {t["id"] for t in store.list_tasks(task_type="generate")} == {generate.task.id}
        assert {t["id"] for t in store.list_tasks(task_type="regression")} == {
            regression_a.task.id,
            regression_b.task.id,
        }
        assert {t["id"] for t in store.list_tasks(task_type="regression", project_id="demo")} == {
            regression_a.task.id
        }
        # 过滤先于 limit：即使更新的任务不匹配，也能返回匹配类型的任务
        assert {t["id"] for t in store.list_tasks(task_type="generate", limit=1)} == {generate.task.id}
        assert store.list_tasks(task_type="diagnose") == []
        assert store.list_tasks(task_type="bogus") == []
        assert {t["id"] for t in store.list_tasks()} == {
            generate.task.id,
            regression_a.task.id,
            regression_b.task.id,
            eval_task.task.id,
        }
    finally:
        store.close()


def test_generate_and_eval_stage_shapes(tmp_path: Path) -> None:
    store = _open(tmp_path, "shapes.db")
    try:
        evaluation = store.create_task(task_type="eval", env="demo", project_id="demo")
        store.start_task(evaluation.task.id)
        worker = OrchestratorWorker(store, executor=FakeExecutor(), owner="w1", lease_ttl=5.0)
        assert asyncio.run(worker.run_until_idle()) == 1
        detail = store.get_task_detail(evaluation.task.id)
        assert detail["task"]["status"] == "waiting_human"
        assert detail["stages"][-1]["key"] == "review"
        assert detail["stages"][-1]["status"] == "waiting_human"
        human = detail["human_tasks"][0]
        assert human["kind"] == "eval_review"
        assert human["options"] == ["accept", "reject"]
        assert detail["run_summary"]["total_runs"] == 0

        generate = store.create_task(task_type="generate", entry="prd", env="demo", project_id="demo")
        # generate 不自动执行：即使有 worker 也停在 waiting_human、阶段全部 pending
        assert asyncio.run(worker.run_until_idle()) == 0
        gen_detail = store.get_task_detail(generate.task.id)
        assert gen_detail["task"]["status"] == "waiting_human"
        assert all(s["status"] == "pending" for s in gen_detail["stages"])
        assert gen_detail["human_tasks"] == []
    finally:
        store.close()
