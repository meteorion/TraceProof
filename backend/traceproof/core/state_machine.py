"""任务 / 阶段 / 人工待办状态机（MS1 / G1-2，对齐 `docs/design/architecture.md` 附录 E §3）。

- 迁移表是唯一事实来源：`TASK_TRANSITIONS` / `STAGE_TRANSITIONS` / `HUMAN_TASK_TRANSITIONS`；
- `task_transition()` 是 Task 状态迁移的唯一入口（I8），内部重新调用契约模型校验不变量；
- 非法迁移抛 `IllegalTransitionError`（API 层映射 409 `invalid_transition`）；
- 阶段 `running → running` 仅用于“过期租约恢复，新 attempt 重放”，必须显式递增 attempt。
"""

from __future__ import annotations

from datetime import datetime

from traceproof.core.contracts.base import ErrorInfo
from traceproof.core.contracts.enums import (
    TERMINAL_TASK_STATUSES,
    EventType,
    HumanTaskStatus,
    StageStatus,
    TaskStatus,
)
from traceproof.core.contracts.orchestration import HumanTask, Stage, Task

TASK_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.DRAFT: frozenset(
        {
            TaskStatus.WAITING_HUMAN,
            TaskStatus.PENDING_EXECUTION,
            TaskStatus.SUCCEEDED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.PENDING_EXECUTION: frozenset({TaskStatus.QUEUED, TaskStatus.CANCELLED}),
    TaskStatus.WAITING_HUMAN: frozenset(
        {TaskStatus.RUNNING, TaskStatus.QUEUED, TaskStatus.SUCCEEDED, TaskStatus.CANCELLED}
    ),
    TaskStatus.QUEUED: frozenset({TaskStatus.RUNNING, TaskStatus.CANCELLED}),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.WAITING_HUMAN,
            TaskStatus.QUEUED,
            TaskStatus.SUCCEEDED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.SUCCEEDED: frozenset({TaskStatus.ARCHIVED}),
    # 不可恢复失败：只能手动重试（新 attempt）或新建任务
    TaskStatus.FAILED: frozenset({TaskStatus.QUEUED}),
    TaskStatus.CANCELLED: frozenset({TaskStatus.ARCHIVED}),
    TaskStatus.ARCHIVED: frozenset(),
}

STAGE_TRANSITIONS: dict[StageStatus, frozenset[StageStatus]] = {
    StageStatus.PENDING: frozenset(
        {
            StageStatus.RUNNING,
            StageStatus.WAITING_HUMAN,
            StageStatus.SKIPPED,
            StageStatus.CANCELLED,
        }
    ),
    StageStatus.RUNNING: frozenset(
        {
            StageStatus.DONE,
            StageStatus.FAILED,
            StageStatus.WAITING_HUMAN,
            StageStatus.CANCELLED,
            # 同态仅用于恢复：过期租约后的新 attempt（必须递增 attempt）
            StageStatus.RUNNING,
        }
    ),
    StageStatus.WAITING_HUMAN: frozenset(
        {
            StageStatus.RUNNING,
            StageStatus.DONE,
            StageStatus.SKIPPED,
            StageStatus.FAILED,
            StageStatus.CANCELLED,
        }
    ),
    StageStatus.FAILED: frozenset({StageStatus.PENDING, StageStatus.CANCELLED}),
    StageStatus.DONE: frozenset(),
    StageStatus.SKIPPED: frozenset(),
    StageStatus.CANCELLED: frozenset(),
}

HUMAN_TASK_TRANSITIONS: dict[HumanTaskStatus, frozenset[HumanTaskStatus]] = {
    HumanTaskStatus.PENDING: frozenset(
        {HumanTaskStatus.RESOLVED, HumanTaskStatus.CANCELLED, HumanTaskStatus.EXPIRED}
    ),
    HumanTaskStatus.RESOLVED: frozenset(),
    HumanTaskStatus.CANCELLED: frozenset(),
    HumanTaskStatus.EXPIRED: frozenset(),
}


class IllegalTransitionError(ValueError):
    """状态机不允许的迁移。"""

    def __init__(
        self,
        entity: str,
        entity_id: str,
        source: TaskStatus | StageStatus | HumanTaskStatus,
        target: TaskStatus | StageStatus | HumanTaskStatus,
        allowed: frozenset[TaskStatus | StageStatus | HumanTaskStatus],
        reason: str | None = None,
    ) -> None:
        allowed_text = ", ".join(sorted(item.value for item in allowed)) or "（无，终态）"
        detail = f"：{reason}" if reason else ""
        super().__init__(
            f"{entity} {entity_id} 不允许 {source.value} → {target.value}（允许：{allowed_text}）{detail}"
        )
        self.entity = entity
        self.entity_id = entity_id
        self.source = source
        self.target = target
        self.allowed = allowed
        self.reason = reason


# ---------------------------------------------------------------- Task


def task_transition(
    task: Task,
    target: TaskStatus,
    *,
    at: datetime,
    error: ErrorInfo | None = None,
) -> Task:
    """Task 状态迁移唯一入口：校验迁移表 + 终态 / 错误不变量，返回新 Task（不修改入参）。"""
    allowed = TASK_TRANSITIONS[task.status]
    if target not in allowed:
        raise IllegalTransitionError("task", task.id, task.status, target, allowed)
    update: dict[str, object] = {"status": target}
    if target in TERMINAL_TASK_STATUSES:
        update["ended_at"] = at
    else:
        update["ended_at"] = None
    if target is TaskStatus.FAILED:
        if error is None:
            raise ValueError("迁移到 failed 必须提供 error（不可恢复失败原因）")
        update["error"] = error
    else:
        if error is not None:
            raise ValueError("只有迁移到 failed 时才能带 error")
        # 脱离 failed（重试）或进入其他状态时清掉旧错误
        update["error"] = None
    # model_copy 不重跑校验器：迁移结果重新过一遍契约模型，保证终态 / error / 选项约束仍然成立
    return Task.model_validate(task.model_copy(update=update).model_dump())


def task_event_type(source: TaskStatus, target: TaskStatus) -> EventType | None:
    """Task 状态迁移对应的核心事件（无对应事件返回 None，例如 queued → running 由 stage.started 表达）。"""
    del source
    mapping = {
        TaskStatus.QUEUED: EventType.TASK_QUEUED,
        TaskStatus.SUCCEEDED: EventType.TASK_SUCCEEDED,
        TaskStatus.FAILED: EventType.TASK_FAILED,
        TaskStatus.CANCELLED: EventType.TASK_CANCELLED,
    }
    return mapping.get(target)


# ---------------------------------------------------------------- Stage


def stage_transition(
    stage: Stage,
    target: StageStatus,
    *,
    at: datetime,
    error: ErrorInfo | None = None,
    attempt: int | None = None,
    output: dict[str, object] | None = None,
) -> Stage:
    """Stage 状态迁移；`running → running` 必须显式给新 attempt（比当前大 1）。"""
    allowed = STAGE_TRANSITIONS[stage.status]
    if target not in allowed:
        raise IllegalTransitionError("stage", stage.id, stage.status, target, allowed)
    update: dict[str, object] = {"status": target}
    if target is StageStatus.FAILED:
        if error is None:
            raise ValueError("阶段迁移到 failed 必须提供 error")
        update["error"] = error
    else:
        if error is not None:
            raise ValueError("只有迁移到 failed 时才能带 error")
        update["error"] = None
    if stage.status is StageStatus.PENDING and target is StageStatus.RUNNING:
        next_attempt = stage.attempt + 1 if attempt is None else attempt
        if next_attempt != stage.attempt + 1:
            raise ValueError(f"阶段开始时 attempt 必须递增 1：{stage.attempt} → {next_attempt}")
        update |= {"attempt": next_attempt, "started_at": at, "ended_at": None}
    elif stage.status is StageStatus.PENDING and target is StageStatus.WAITING_HUMAN:
        # 人工节点阶段：不执行脚本，直接进入 waiting_human（attempt 记 1）
        next_attempt = stage.attempt + 1 if attempt is None else attempt
        if next_attempt != stage.attempt + 1:
            raise ValueError(f"阶段进入人工等待时 attempt 必须递增 1：{stage.attempt} → {next_attempt}")
        update |= {"attempt": next_attempt, "started_at": at, "ended_at": None}
    elif stage.status is StageStatus.RUNNING and target is StageStatus.RUNNING:
        if attempt is None or attempt != stage.attempt + 1:
            raise ValueError(
                f"running → running 仅用于恢复重放，必须显式给新 attempt（当前 {stage.attempt}）"
            )
        update |= {"attempt": attempt, "started_at": at, "ended_at": None}
    elif target is StageStatus.PENDING:
        # failed → pending：重试准备，清掉上次执行痕迹（attempt 保留，下次开始再 +1）
        update |= {"started_at": None, "ended_at": None}
    elif target in (StageStatus.DONE, StageStatus.SKIPPED, StageStatus.FAILED, StageStatus.CANCELLED):
        update |= {"ended_at": at}
    elif target is StageStatus.WAITING_HUMAN:
        update |= {"ended_at": None}
    if output is not None:
        update["output"] = dict(output)
    return Stage.model_validate(stage.model_copy(update=update).model_dump())


def stage_event_type(source: StageStatus, target: StageStatus) -> EventType | None:
    """Stage 状态迁移对应的核心事件（无对应事件返回 None）。"""
    del source
    mapping = {
        StageStatus.RUNNING: EventType.STAGE_STARTED,
        StageStatus.DONE: EventType.STAGE_COMPLETED,
        StageStatus.SKIPPED: EventType.STAGE_COMPLETED,
        StageStatus.FAILED: EventType.STAGE_FAILED,
        StageStatus.WAITING_HUMAN: EventType.STAGE_WAITING_HUMAN,
    }
    return mapping.get(target)


# ---------------------------------------------------------------- HumanTask


def human_task_transition(
    human_task: HumanTask,
    target: HumanTaskStatus,
    *,
    at: datetime,
    decision: str | None = None,
    comment: str | None = None,
    resolved_by: str | None = None,
    evidence_hash: str | None = None,
) -> HumanTask:
    """人工待办状态迁移：pending → resolved / cancelled / expired。"""
    allowed = HUMAN_TASK_TRANSITIONS[human_task.status]
    if target not in allowed:
        raise IllegalTransitionError("human_task", human_task.id, human_task.status, target, allowed)
    update: dict[str, object] = {"status": target}
    if target is HumanTaskStatus.RESOLVED:
        if not decision:
            raise ValueError("resolve 人工待办必须给 decision")
        if not resolved_by:
            raise ValueError("resolve 人工待办必须给 resolved_by")
        update |= {
            "decision": decision,
            "comment": comment,
            "resolved_at": at,
            "resolved_by": resolved_by,
            "evidence_hash": evidence_hash,
        }
    else:
        update |= {"decision": None, "comment": comment, "resolved_at": None, "resolved_by": None}
    return HumanTask.model_validate(human_task.model_copy(update=update).model_dump())


def human_event_type(target: HumanTaskStatus) -> EventType | None:
    mapping = {HumanTaskStatus.RESOLVED: EventType.HUMAN_RESOLVED}
    return mapping.get(target)


__all__ = [
    "HUMAN_TASK_TRANSITIONS",
    "STAGE_TRANSITIONS",
    "TASK_TRANSITIONS",
    "IllegalTransitionError",
    "human_event_type",
    "human_task_transition",
    "stage_event_type",
    "stage_transition",
    "task_event_type",
    "task_transition",
]
