"""`Task`、`Stage`、`HumanTask`、`Event`、`AuditRecord` 契约（对齐任务编排方案 §1–§3、§6）。

- 状态枚举对齐 9 / 7 / 4 态；终态 Task 必须有 ended_at，failed 必须带 error；
- Event 与 AuditRecord 为 append-only 记录，hash 由内容 + prev_hash 复算校验（I8）；
- 所有模型 frozen，状态迁移在 MS1 由 `task_transition()`（G1-2）产生新对象并落库。
"""

from __future__ import annotations

from typing import Any

from pydantic import Field, model_validator

from traceproof.core.contracts.base import (
    AuditId,
    CasePriority,
    ContractModel,
    ErrorInfo,
    EventId,
    HumanTaskId,
    ProjectId,
    RunId,
    Sha256,
    StageId,
    StageKey,
    TaskId,
    UtcDatetime,
    canonical_json,
    sha256_hex,
)
from traceproof.core.contracts.enums import (
    ALLOWED_ENTRIES,
    ENTRY_REQUIRED_TASK_TYPES,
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


class TaskBudget(ContractModel):
    """任务级模型费用硬上限（触顶 blocked / budget_exceeded，不自动重试，I10）。"""

    limit_usd: float = Field(gt=0, le=1000)
    spent_usd: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _within_limit(self) -> TaskBudget:
        if self.spent_usd > self.limit_usd + 1e-9:
            raise ValueError("已花费 spent_usd 不得超过硬上限 limit_usd")
        return self


class Task(ContractModel):
    """一次业务意图（创建即 draft，不自动执行；显式 start 才进入 queued）。"""

    id: TaskId
    type: TaskType
    entry: Entry | None = None
    goal: str = Field(min_length=1, max_length=500)
    project_id: ProjectId
    app_id: str | None = Field(default=None, max_length=80)
    env: str = Field(min_length=1, max_length=80)
    journey: str | None = Field(default=None, max_length=120)
    priority: CasePriority = "P1"
    tags: tuple[str, ...] = ()
    source: str | None = Field(default=None, max_length=2000)
    status: TaskStatus = TaskStatus.DRAFT
    current_stage: StageKey | None = None
    auto_start: bool = False
    budget: TaskBudget | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    created_by: str = Field(default="local", min_length=1, max_length=80)
    created_at: UtcDatetime
    ended_at: UtcDatetime | None = None
    error: ErrorInfo | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Task:
        if self.entry is not None:
            allowed = ALLOWED_ENTRIES[self.type]
            if self.entry not in allowed:
                names = ", ".join(sorted(item.value for item in allowed))
                raise ValueError(
                    f"任务类型 {self.type.value} 不接受入口 {self.entry.value}；允许入口：{names}"
                )
        elif self.type in ENTRY_REQUIRED_TASK_TYPES:
            raise ValueError(f"任务类型 {self.type.value} 必须声明入口 entry")
        if len(set(self.tags)) != len(self.tags):
            raise ValueError("tags 不得重复")
        terminal = self.status in TERMINAL_TASK_STATUSES
        if terminal and self.ended_at is None:
            raise ValueError(f"终态任务（{self.status.value}）必须有 ended_at")
        if not terminal and self.ended_at is not None:
            raise ValueError(f"非终态任务（{self.status.value}）不得有 ended_at")
        if self.status is TaskStatus.FAILED and self.error is None:
            raise ValueError("status=failed 必须带 error")
        if self.ended_at is not None and self.ended_at < self.created_at:
            raise ValueError("ended_at 不得早于 created_at")
        return self


class Stage(ContractModel):
    """任务内的一个阶段实例（TaskStage）；每次执行尝试对应一条 stage_run（MS1 表）。"""

    id: StageId
    task_id: TaskId
    key: StageKey
    name: str = Field(min_length=1, max_length=120)
    seq: int = Field(ge=0, le=99)
    kind: StageKind
    executor: str | None = Field(default=None, max_length=80)
    status: StageStatus = StageStatus.PENDING
    attempt: int = Field(default=0, ge=0, le=20)
    input: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] = Field(default_factory=dict)
    error: ErrorInfo | None = None
    started_at: UtcDatetime | None = None
    ended_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Stage:
        status = self.status
        if status is StageStatus.PENDING:
            if self.started_at is not None or self.ended_at is not None:
                raise ValueError("pending 阶段不得带 started_at / ended_at")
            if self.error is not None:
                raise ValueError("pending 阶段不得带 error")
        elif status in (StageStatus.RUNNING, StageStatus.WAITING_HUMAN):
            if self.started_at is None:
                raise ValueError(f"{status.value} 阶段必须有 started_at")
            if self.ended_at is not None:
                raise ValueError(f"{status.value} 阶段不得有 ended_at")
            if self.error is not None:
                raise ValueError(f"{status.value} 阶段不得带 error")
            if self.attempt < 1:
                raise ValueError(f"{status.value} 阶段 attempt 至少为 1")
        if status in (StageStatus.DONE, StageStatus.FAILED):
            if self.started_at is None or self.ended_at is None:
                raise ValueError(f"{status.value} 阶段必须有 started_at 与 ended_at")
            if self.attempt < 1:
                raise ValueError(f"{status.value} 阶段 attempt 至少为 1")
        elif status in (StageStatus.SKIPPED, StageStatus.CANCELLED):
            if self.ended_at is None:
                raise ValueError(f"{status.value} 阶段必须有 ended_at")
        if status is StageStatus.FAILED:
            if self.error is None:
                raise ValueError("failed 阶段必须带 error")
        elif self.error is not None:
            raise ValueError("只有 failed 阶段可以带 error")
        if self.ended_at is not None and self.started_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at 不得早于 started_at")
        return self


class HumanTask(ContractModel):
    """显式人工待办；未 resolved 不能进入下一阶段。"""

    id: HumanTaskId
    task_id: TaskId
    stage_id: StageId | None = None
    kind: HumanTaskKind
    status: HumanTaskStatus = HumanTaskStatus.PENDING
    title: str | None = Field(default=None, max_length=200)
    assignee: str | None = Field(default=None, max_length=80)
    options: tuple[str, ...] = Field(default=(), description="可选项（如 approve / reject / edit）")
    payload: dict[str, Any] = Field(default_factory=dict)
    decision: str | None = Field(default=None, max_length=80)
    comment: str | None = Field(default=None, max_length=2000)
    evidence_hash: Sha256 | None = None
    created_at: UtcDatetime
    resolved_at: UtcDatetime | None = None
    resolved_by: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def _consistent(self) -> HumanTask:
        if len(set(self.options)) != len(self.options):
            raise ValueError("options 不得重复")
        if any(not item for item in self.options):
            raise ValueError("options 不得含空字符串")
        if self.status is HumanTaskStatus.PENDING:
            if self.decision is not None or self.resolved_at is not None or self.resolved_by is not None:
                raise ValueError("pending 的人工待办不得带 decision / resolved_at / resolved_by")
            if self.evidence_hash is not None:
                raise ValueError("pending 的人工待办不得带 evidence_hash")
        elif self.status is HumanTaskStatus.RESOLVED:
            if not self.decision:
                raise ValueError("resolved 的人工待办必须有 decision")
            if self.options and self.decision not in self.options:
                raise ValueError(f"decision={self.decision} 不在可选项 {list(self.options)} 中")
            if self.resolved_at is None or self.resolved_by is None:
                raise ValueError("resolved 的人工待办必须有 resolved_at 与 resolved_by")
            if self.resolved_at < self.created_at:
                raise ValueError("resolved_at 不得早于 created_at")
        else:  # cancelled / expired
            if self.decision is not None or self.resolved_at is not None or self.resolved_by is not None:
                raise ValueError(f"{self.status.value} 的人工待办不得带 decision / resolved_at / resolved_by")
            if self.evidence_hash is not None:
                raise ValueError(f"{self.status.value} 的人工待办不得带 evidence_hash")
        return self


# ---------------------------------------------------------------- 事件 / 审计（append-only 哈希链）


class _EventBody(ContractModel):
    id: EventId
    type: EventType
    task_id: TaskId | None = None
    run_id: RunId | None = None
    actor: str = Field(default="system", min_length=1, max_length=80)
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: UtcDatetime
    prev_hash: Sha256 | None = Field(default=None, description="前一条事件 hash；首条为 null")


class Event(_EventBody):
    """append-only 任务事件；`hash = sha256(canonical_json(事件体含 prev_hash))`（I8）。"""

    hash: Sha256

    @model_validator(mode="after")
    def _verify_hash(self) -> Event:
        expected = sha256_hex(canonical_json(self.model_dump(mode="json", exclude={"hash"})))
        if self.hash != expected:
            raise ValueError(f"事件 hash 与内容 / prev_hash 不符：期望 {expected}（I8）")
        return self

    @classmethod
    def seal(cls, **data: Any) -> Event:
        """由事件体字段计算 hash 并生成事件。"""
        body = _EventBody(**data)
        digest = sha256_hex(canonical_json(body.model_dump(mode="json")))
        return cls(**body.model_dump(), hash=digest)


class _AuditBody(ContractModel):
    id: AuditId
    actor: str = Field(min_length=1, max_length=80)
    action: str = Field(
        min_length=1, max_length=120, description="如 task.create / human.resolve / spec.edit"
    )
    resource: str = Field(min_length=1, max_length=200, description="如 task:TASK-261226-001")
    before: Any = None
    after: Any = None
    evidence_hash: Sha256 | None = None
    timestamp: UtcDatetime
    prev_hash: Sha256 | None = Field(default=None, description="前一条审计 hash；首条为 null")


class AuditRecord(_AuditBody):
    """人工动作审计记录（确认 / 否决 / 改判 / 改集合 / 改断言），只追加不覆盖。"""

    hash: Sha256

    @model_validator(mode="after")
    def _verify_hash(self) -> AuditRecord:
        expected = sha256_hex(canonical_json(self.model_dump(mode="json", exclude={"hash"})))
        if self.hash != expected:
            raise ValueError(f"审计 hash 与内容 / prev_hash 不符：期望 {expected}（I8）")
        return self

    @classmethod
    def seal(cls, **data: Any) -> AuditRecord:
        body = _AuditBody(**data)
        digest = sha256_hex(canonical_json(body.model_dump(mode="json")))
        return cls(**body.model_dump(), hash=digest)
