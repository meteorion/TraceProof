"""G1-2 状态机表驱动测试：Task 9 态 / Stage 7 态 / HumanTask 4 态（合法与非法迁移全覆盖）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from traceproof.core.contracts.base import ErrorInfo
from traceproof.core.contracts.enums import (
    TERMINAL_TASK_STATUSES,
    Entry,
    EventType,
    HumanTaskKind,
    HumanTaskStatus,
    StageKind,
    StageStatus,
    TaskStatus,
    TaskType,
)
from traceproof.core.contracts.orchestration import HumanTask, Stage, Task
from traceproof.core.state_machine import (
    HUMAN_TASK_TRANSITIONS,
    STAGE_TRANSITIONS,
    TASK_TRANSITIONS,
    IllegalTransitionError,
    human_event_type,
    human_task_transition,
    stage_event_type,
    stage_transition,
    task_event_type,
    task_transition,
)

T0 = datetime(2026, 12, 26, 8, 0, 0, tzinfo=UTC)
T1 = T0 + timedelta(seconds=5)
ERR = ErrorInfo(code="env_unavailable", message="环境不可用", retryable=False)


def make_task(status: TaskStatus) -> Task:
    data: dict[str, object] = {
        "id": "TASK-261226-001",
        "type": TaskType.REGRESSION,
        "entry": Entry.TEST_SET,
        "goal": "回归",
        "project_id": "demo",
        "env": "demo",
        "priority": "P1",
        "status": status,
        "created_at": T0,
    }
    if status in TERMINAL_TASK_STATUSES:
        data["ended_at"] = T0
    if status is TaskStatus.FAILED:
        data["error"] = ERR
    return Task(**data)  # type: ignore[arg-type]


def make_stage(status: StageStatus) -> Stage:
    data: dict[str, object] = {
        "id": "STG-261226-001",
        "task_id": "TASK-261226-001",
        "key": "execute",
        "name": "执行",
        "seq": 0,
        "kind": StageKind.RUN,
        "executor": "run",
        "status": status,
        "attempt": 0,
    }
    if status in (StageStatus.RUNNING, StageStatus.WAITING_HUMAN):
        data.update(attempt=1, started_at=T0)
    elif status in (StageStatus.DONE, StageStatus.FAILED):
        data.update(attempt=1, started_at=T0, ended_at=T0)
        if status is StageStatus.FAILED:
            data["error"] = ERR
    elif status in (StageStatus.SKIPPED, StageStatus.CANCELLED):
        data["ended_at"] = T0
    return Stage(**data)  # type: ignore[arg-type]


def make_human(status: HumanTaskStatus) -> HumanTask:
    data: dict[str, object] = {
        "id": "HT-261226-001",
        "task_id": "TASK-261226-001",
        "kind": HumanTaskKind.CONFIRM_VERDICT,
        "status": status,
        "options": ("confirm", "reject"),
        "created_at": T0,
    }
    if status is HumanTaskStatus.RESOLVED:
        data.update(decision="confirm", resolved_at=T0, resolved_by="tester")
    return HumanTask(**data)  # type: ignore[arg-type]


# ---------------------------------------------------------------- Task 9×9 全表


@pytest.mark.parametrize("source", list(TaskStatus))
@pytest.mark.parametrize("target", list(TaskStatus))
def test_task_transition_table(source: TaskStatus, target: TaskStatus) -> None:
    task = make_task(source)
    allowed = target in TASK_TRANSITIONS[source]
    if allowed:
        error = ERR if target is TaskStatus.FAILED else None
        moved = task_transition(task, target, at=T1, error=error)
        assert moved.status is target
        assert moved.ended_at == (T1 if target in TERMINAL_TASK_STATUSES else None)
        if target is TaskStatus.FAILED:
            assert moved.error == ERR
            assert moved.ended_at == T1
        else:
            assert moved.error is None
        # 原对象不可变（frozen）
        assert task.status is source
    else:
        with pytest.raises(IllegalTransitionError) as excinfo:
            task_transition(task, target, at=T1)
        assert excinfo.value.source is source and excinfo.value.target is target


def test_task_failed_requires_error_and_retry_clears_it() -> None:
    running = make_task(TaskStatus.RUNNING)
    with pytest.raises(ValueError):
        task_transition(running, TaskStatus.FAILED, at=T1)
    failed = task_transition(running, TaskStatus.FAILED, at=T1, error=ERR)
    retried = task_transition(failed, TaskStatus.QUEUED, at=T1, error=None)
    assert retried.status is TaskStatus.QUEUED
    assert retried.error is None and retried.ended_at is None
    with pytest.raises(ValueError):
        task_transition(running, TaskStatus.SUCCEEDED, at=T1, error=ERR)


def test_task_transition_state_paths() -> None:
    # generate：draft → waiting_human；regression：draft → pending_execution → queued → running → succeeded
    task = make_task(TaskStatus.PENDING_EXECUTION)
    for target in (
        TaskStatus.QUEUED,
        TaskStatus.RUNNING,
        TaskStatus.WAITING_HUMAN,
        TaskStatus.QUEUED,
        TaskStatus.RUNNING,
        TaskStatus.SUCCEEDED,
        TaskStatus.ARCHIVED,
    ):
        task = task_transition(task, target, at=T1)
    assert task.status is TaskStatus.ARCHIVED
    assert task.ended_at == T1
    # archived 是终态
    with pytest.raises(IllegalTransitionError):
        task_transition(task, TaskStatus.CANCELLED, at=T1)


def test_task_event_type_mapping() -> None:
    assert task_event_type(TaskStatus.PENDING_EXECUTION, TaskStatus.QUEUED) is EventType.TASK_QUEUED
    assert task_event_type(TaskStatus.RUNNING, TaskStatus.SUCCEEDED) is EventType.TASK_SUCCEEDED
    assert task_event_type(TaskStatus.RUNNING, TaskStatus.FAILED) is EventType.TASK_FAILED
    assert task_event_type(TaskStatus.QUEUED, TaskStatus.CANCELLED) is EventType.TASK_CANCELLED
    assert task_event_type(TaskStatus.QUEUED, TaskStatus.RUNNING) is None
    assert task_event_type(TaskStatus.DRAFT, TaskStatus.WAITING_HUMAN) is None


# ---------------------------------------------------------------- Stage 7×7 全表


@pytest.mark.parametrize("source", list(StageStatus))
@pytest.mark.parametrize("target", list(StageStatus))
def test_stage_transition_table(source: StageStatus, target: StageStatus) -> None:
    stage = make_stage(source)
    allowed = target in STAGE_TRANSITIONS[source]
    if allowed:
        kwargs: dict[str, object] = {"at": T1}
        if target is StageStatus.FAILED:
            kwargs["error"] = ERR
        if source is StageStatus.RUNNING and target is StageStatus.RUNNING:
            kwargs["attempt"] = stage.attempt + 1
        moved = stage_transition(stage, target, **kwargs)  # type: ignore[arg-type]
        assert moved.status is target
        if target is StageStatus.RUNNING and source is not StageStatus.WAITING_HUMAN:
            assert moved.attempt == stage.attempt + 1
            assert moved.started_at == T1 and moved.ended_at is None
        if target is StageStatus.RUNNING and source is StageStatus.WAITING_HUMAN:
            # 人工节点恢复执行：沿用原 attempt
            assert moved.attempt == stage.attempt
        if target is StageStatus.DONE:
            assert moved.ended_at == T1
        if target is StageStatus.FAILED:
            assert moved.error == ERR and moved.ended_at == T1
        if target is StageStatus.PENDING:
            assert moved.started_at is None and moved.ended_at is None and moved.error is None
        if target is StageStatus.CANCELLED:
            assert moved.ended_at == T1
    else:
        with pytest.raises(IllegalTransitionError):
            stage_transition(stage, target, at=T1, error=ERR if target is StageStatus.FAILED else None)


def test_stage_recovery_requires_incremented_attempt() -> None:
    running = make_stage(StageStatus.RUNNING)
    with pytest.raises(ValueError):
        stage_transition(running, StageStatus.RUNNING, at=T1)
    with pytest.raises(ValueError):
        stage_transition(running, StageStatus.RUNNING, at=T1, attempt=running.attempt)
    recovered = stage_transition(running, StageStatus.RUNNING, at=T1, attempt=running.attempt + 1)
    assert recovered.attempt == 2 and recovered.status is StageStatus.RUNNING


def test_stage_output_passthrough_and_event_type() -> None:
    running = make_stage(StageStatus.RUNNING)
    done = stage_transition(running, StageStatus.DONE, at=T1, output={"ok": True})
    assert done.output == {"ok": True}
    with pytest.raises(ValueError):
        stage_transition(running, StageStatus.FAILED, at=T1)
    assert stage_event_type(StageStatus.PENDING, StageStatus.RUNNING) is EventType.STAGE_STARTED
    assert stage_event_type(StageStatus.RUNNING, StageStatus.DONE) is EventType.STAGE_COMPLETED
    assert stage_event_type(StageStatus.RUNNING, StageStatus.FAILED) is EventType.STAGE_FAILED
    assert stage_event_type(StageStatus.PENDING, StageStatus.WAITING_HUMAN) is EventType.STAGE_WAITING_HUMAN
    assert stage_event_type(StageStatus.PENDING, StageStatus.CANCELLED) is None


# ---------------------------------------------------------------- HumanTask 4×4 全表


@pytest.mark.parametrize("source", list(HumanTaskStatus))
@pytest.mark.parametrize("target", list(HumanTaskStatus))
def test_human_task_transition_table(source: HumanTaskStatus, target: HumanTaskStatus) -> None:
    human = make_human(source)
    allowed = target in HUMAN_TASK_TRANSITIONS[source]
    if allowed:
        kwargs: dict[str, object] = {"at": T1}
        if target is HumanTaskStatus.RESOLVED:
            kwargs.update(decision="reject", comment="缺依据", resolved_by="tester")
        moved = human_task_transition(human, target, **kwargs)  # type: ignore[arg-type]
        assert moved.status is target
        if target is HumanTaskStatus.RESOLVED:
            assert moved.decision == "reject" and moved.resolved_by == "tester"
            assert moved.resolved_at == T1 and moved.comment == "缺依据"
        else:
            assert moved.decision is None and moved.resolved_at is None
            assert moved.resolved_by is None
    else:
        with pytest.raises(IllegalTransitionError):
            human_task_transition(human, target, at=T1)


def test_human_resolve_validates_decision() -> None:
    human = make_human(HumanTaskStatus.PENDING)
    with pytest.raises(ValueError):
        human_task_transition(human, HumanTaskStatus.RESOLVED, at=T1, decision="confirm")
    with pytest.raises(ValueError):
        human_task_transition(
            human, HumanTaskStatus.RESOLVED, at=T1, decision="approve", resolved_by="tester"
        )
    assert human_event_type(HumanTaskStatus.RESOLVED) is EventType.HUMAN_RESOLVED
    assert human_event_type(HumanTaskStatus.CANCELLED) is None
