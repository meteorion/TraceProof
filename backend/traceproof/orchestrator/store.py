"""编排存储层：任务 / 阶段 / 人工待办 / 事件 / 审计的持久化与状态推进（MS1 / G1-2 ~ G1-4）。

- 所有写操作在一个 `BEGIN IMMEDIATE` 事务里完成（见 `db.engine`），并发安全靠 SQLite 写锁 + `busy_timeout`；
- 所有任务 / 阶段 / 人工待办的状态变化都经 `core.state_machine` 的 transition 函数（I8）；
- 每次迁移追加带 `prev_hash` 的事件，人工动作追加审计记录（同事务，链不会断）；
- 阶段执行（慢操作）在事务之外，由 worker 调 `claim_next_stage` / `commit_stage_result` 两段提交。
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from traceproof.core.contracts.base import ErrorInfo
from traceproof.core.contracts.enums import (
    TERMINAL_STAGE_STATUSES,
    TERMINAL_TASK_STATUSES,
    ArtifactStatus,
    Entry,
    EventType,
    HumanTaskKind,
    HumanTaskStatus,
    StageKind,
    StageStatus,
    TaskStatus,
    TaskType,
)
from traceproof.core.contracts.orchestration import (
    AuditRecord,
    Event,
    HumanTask,
    Stage,
    Task,
    TaskBudget,
)
from traceproof.core.events import (
    event_row_to_record,
    verify_audit_rows,
    verify_event_rows,
)
from traceproof.core.state_machine import (
    IllegalTransitionError,
    human_task_transition,
    stage_transition,
    task_event_type,
    task_transition,
)
from traceproof.db.base import utcnow
from traceproof.db.engine import create_sqlite_engine
from traceproof.db.migrate import upgrade_db
from traceproof.db.models import (
    ArtifactRow,
    AuditRow,
    EventRow,
    HumanTaskRow,
    RunRow,
    StageRow,
    StageRunRow,
    TaskRow,
    VerdictRow,
)
from traceproof.orchestrator.errors import (
    InvalidStateError,
    NotFoundError,
    OrchestrationError,
)
from traceproof.orchestrator.executor import StageResult
from traceproof.orchestrator.ms2_store import EvidenceReportMixin
from traceproof.orchestrator.planner import (
    confirmation_target,
    ensure_supported,
    stage_templates_for,
    template_for,
)

DEFAULT_STAGE_ATTEMPTS = 3
DEFAULT_LEASE_TTL_S = 30.0

_DEFAULT_ENTRY: dict[TaskType, Entry] = {
    TaskType.GENERATE: Entry.PRD,
    TaskType.REGRESSION: Entry.TEST_SET,
    TaskType.EVAL: Entry.EVAL,
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _loads(raw: str | None, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    return json.loads(raw)


def _next_id(session: Session, column: Any, prefix: str, now: datetime) -> str:
    """生成 `PREFIX-YYMMDD-NNN` 序号（在写事务内查询当天最大值 +1）。"""
    day = now.strftime("%y%m%d")
    pattern = f"{prefix}-{day}-%"
    latest = session.scalar(select(column).where(column.like(pattern)).order_by(column.desc()).limit(1))
    seq = 1
    if latest is not None:
        tail = str(latest).rsplit("-", 1)[-1]
        if tail.isdigit():
            seq = int(tail) + 1
    candidate = f"{prefix}-{day}-{seq:03d}"
    while session.scalar(select(column).where(column == candidate)) is not None:
        seq += 1
        candidate = f"{prefix}-{day}-{seq:03d}"
    return candidate


# ---------------------------------------------------------------- 行 ↔ 契约


def _task_from_row(row: TaskRow) -> Task:
    return Task(
        id=row.id,
        type=TaskType(row.type),
        entry=Entry(row.entry) if row.entry else None,
        goal=row.goal,
        project_id=row.project_id,
        app_id=row.app_id,
        env=row.env,
        journey=row.journey,
        priority=row.priority,
        tags=tuple(_loads(row.tags_json, [])),
        source=row.source,
        status=TaskStatus(row.status),
        current_stage=row.current_stage,
        auto_start=row.auto_start,
        budget=TaskBudget.model_validate_json(row.budget_json) if row.budget_json else None,
        idempotency_key=row.idempotency_key,
        created_by=row.created_by,
        created_at=row.created_at,
        ended_at=row.ended_at,
        error=ErrorInfo.model_validate_json(row.error_json) if row.error_json else None,
    )


def _write_task(row: TaskRow, task: Task, now: datetime) -> None:
    row.id = task.id
    row.type = task.type.value
    row.entry = task.entry.value if task.entry else None
    row.goal = task.goal
    row.project_id = task.project_id
    row.app_id = task.app_id
    row.env = task.env
    row.journey = task.journey
    row.priority = task.priority
    row.tags_json = _json(list(task.tags))
    row.source = task.source
    row.status = task.status.value
    row.current_stage = task.current_stage
    row.auto_start = task.auto_start
    row.budget_json = task.budget.model_dump_json() if task.budget else None
    row.idempotency_key = task.idempotency_key
    row.created_by = task.created_by
    row.created_at = task.created_at
    row.updated_at = now
    row.ended_at = task.ended_at
    row.error_json = task.error.model_dump_json() if task.error else None


def _stage_from_row(row: StageRow) -> Stage:
    return Stage(
        id=row.id,
        task_id=row.task_id,
        key=row.key,
        name=row.name,
        seq=row.seq,
        kind=StageKind(row.kind),
        executor=row.executor,
        status=StageStatus(row.status),
        attempt=row.attempt,
        input=_loads(row.input_json, {}),
        output=_loads(row.output_json, {}),
        error=ErrorInfo.model_validate_json(row.error_json) if row.error_json else None,
        started_at=row.started_at,
        ended_at=row.ended_at,
    )


def _write_stage(row: StageRow, stage: Stage) -> None:
    row.id = stage.id
    row.task_id = stage.task_id
    row.key = stage.key
    row.name = stage.name
    row.seq = stage.seq
    row.kind = stage.kind.value
    row.executor = stage.executor
    row.status = stage.status.value
    row.attempt = stage.attempt
    row.input_json = _json(stage.input)
    row.output_json = _json(stage.output)
    row.error_json = stage.error.model_dump_json() if stage.error else None
    row.started_at = stage.started_at
    row.ended_at = stage.ended_at


def _human_from_row(row: HumanTaskRow) -> HumanTask:
    return HumanTask(
        id=row.id,
        task_id=row.task_id,
        stage_id=row.stage_id,
        kind=HumanTaskKind(row.kind),
        status=HumanTaskStatus(row.status),
        title=row.title,
        assignee=row.assignee,
        options=tuple(_loads(row.options_json, [])),
        payload=_loads(row.payload_json, {}),
        decision=row.decision,
        comment=row.comment,
        evidence_hash=row.evidence_hash,
        created_at=row.created_at,
        resolved_at=row.resolved_at,
        resolved_by=row.resolved_by,
    )


def _write_human(row: HumanTaskRow, human: HumanTask) -> None:
    row.id = human.id
    row.task_id = human.task_id
    row.stage_id = human.stage_id
    row.kind = human.kind.value
    row.status = human.status.value
    row.title = human.title
    row.assignee = human.assignee
    row.options_json = _json(list(human.options))
    row.payload_json = _json(human.payload)
    row.decision = human.decision
    row.comment = human.comment
    row.evidence_hash = human.evidence_hash
    row.created_at = human.created_at
    row.resolved_at = human.resolved_at
    row.resolved_by = human.resolved_by


def _run_to_dict(row: RunRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "task_id": row.task_id,
        "manifest_id": row.manifest_id,
        "env": row.env,
        "status": row.status,
        "summary": _loads(row.summary_json, {}),
        "cost_usd": row.cost_usd,
        "created_at": row.created_at.isoformat().replace("+00:00", "Z"),
        "started_at": row.started_at.isoformat().replace("+00:00", "Z") if row.started_at else None,
        "ended_at": row.ended_at.isoformat().replace("+00:00", "Z") if row.ended_at else None,
    }


def _artifact_to_dict(row: ArtifactRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "task_id": row.task_id,
        "stage_id": row.stage_id,
        "kind": row.kind,
        "name": row.name,
        "sha256": row.sha256,
        "status": row.status,
        "meta": _loads(row.meta_json, {}),
        "created_at": row.created_at.isoformat().replace("+00:00", "Z"),
    }


def _event_to_dict(row: EventRow) -> dict[str, Any]:
    record = event_row_to_record(
        {
            "id": row.id,
            "type": row.type,
            "task_id": row.task_id,
            "run_id": row.run_id,
            "actor": row.actor,
            "payload": _loads(row.payload_json, {}),
            "created_at": row.created_at,
            "prev_hash": row.prev_hash,
            "hash": row.hash,
        }
    )
    payload = record.model_dump(mode="json")
    payload["seq"] = row.seq
    return payload


def _human_to_dict(row: HumanTaskRow) -> dict[str, Any]:
    return _human_from_row(row).model_dump(mode="json")


def _stage_run_to_dict(row: StageRunRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "task_id": row.task_id,
        "stage_id": row.stage_id,
        "stage_key": row.stage_key,
        "attempt": row.attempt,
        "owner": row.owner,
        "outcome": row.outcome,
        "started_at": row.started_at.isoformat().replace("+00:00", "Z"),
        "ended_at": row.ended_at.isoformat().replace("+00:00", "Z") if row.ended_at else None,
    }


def _task_to_api(task: Task) -> dict[str, Any]:
    return task.model_dump(mode="json")


def summarize_runs(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """多 Run 聚合：条数、状态分布、verdict 累计、总成本（G1-5）。"""
    by_status: dict[str, int] = {}
    verdicts: dict[str, int] = {}
    cost = 0.0
    for run in runs:
        status = str(run.get("status", "unknown"))
        by_status[status] = by_status.get(status, 0) + 1
        summary = run.get("summary")
        if isinstance(summary, Mapping):
            raw_verdicts = summary.get("verdicts")
            if isinstance(raw_verdicts, Mapping):
                for key, value in raw_verdicts.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        verdicts[str(key)] = verdicts.get(str(key), 0) + int(value)
        raw_cost = run.get("cost_usd")
        if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool):
            cost += float(raw_cost)
    return {
        "total_runs": len(runs),
        "by_status": by_status,
        "verdicts": verdicts,
        "cost_usd": round(cost, 6),
    }


# ---------------------------------------------------------------- 结果对象


@dataclass(frozen=True)
class CreateTaskResult:
    task: Task
    stages: tuple[Stage, ...]
    created: bool


@dataclass(frozen=True)
class ClaimedStage:
    task_id: str
    task_type: str
    env: str
    stage_id: str
    stage_key: str
    stage_name: str
    stage_kind: str
    executor: str
    attempt: int
    owner: str
    lease_until: float


@dataclass(frozen=True)
class CommitOutcome:
    """一次阶段结果提交的结果。

    outcome: continue（下一阶段已启动）/ succeeded / waiting_human / retry / failed /
    cancelled / duplicate / lease_lost。
    """

    outcome: str
    next: ClaimedStage | None = None
    human_task_id: str | None = None
    task_status: TaskStatus | None = None
    error: str | None = None


# ---------------------------------------------------------------- Store


class OrchestrationStore(EvidenceReportMixin):
    """SQLite 编排存储（同步 API；worker 经 `asyncio.to_thread` 调用，FastAPI 同步端点直接调用）。

    MS2 的报告能力（运行清单 / 证据包 / 追加式 Verdict / 确认改判 / 报告聚合）由
    `EvidenceReportMixin` 提供（见 `orchestrator/ms2_store.py`）。
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        clock: Any = None,
        auto_upgrade: bool = True,
        max_stage_attempts: int = DEFAULT_STAGE_ATTEMPTS,
    ) -> None:
        self.db_path = Path(db_path)
        self._clock = clock or utcnow
        self.max_stage_attempts = max(1, int(max_stage_attempts))
        if auto_upgrade:
            upgrade_db(self.db_path)
        self.engine = create_sqlite_engine(self.db_path)

    def close(self) -> None:
        self.engine.dispose()

    def now(self) -> datetime:
        current = self._clock()
        if current.tzinfo is None:
            raise ValueError("store 时钟必须返回带时区的 UTC 时间")
        return current.astimezone(UTC)

    @contextmanager
    def _session(self) -> Iterator[Session]:
        session = Session(self.engine, expire_on_commit=False)
        try:
            with session.begin():
                yield session
        finally:
            session.close()

    # ------------------------------------------------------------ 内部：事件 / 审计

    def _append_event(
        self,
        session: Session,
        *,
        event_type: EventType,
        actor: str,
        now: datetime,
        task_id: str | None = None,
        run_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Event:
        last_hash = session.scalar(select(EventRow.hash).order_by(EventRow.seq.desc()).limit(1))
        event_id = _next_id(session, EventRow.id, "EVT", now)
        event = Event.seal(
            id=event_id,
            type=event_type,
            task_id=task_id,
            run_id=run_id,
            actor=actor,
            payload=dict(payload or {}),
            created_at=now,
            prev_hash=last_hash,
        )
        session.add(
            EventRow(
                id=event.id,
                type=event.type.value,
                task_id=event.task_id,
                run_id=event.run_id,
                actor=event.actor,
                payload_json=_json(event.payload),
                created_at=event.created_at,
                prev_hash=event.prev_hash,
                hash=event.hash,
            )
        )
        session.flush()
        return event

    def _append_audit(
        self,
        session: Session,
        *,
        actor: str,
        action: str,
        resource: str,
        now: datetime,
        before: Any = None,
        after: Any = None,
        evidence_hash: str | None = None,
    ) -> AuditRecord:
        last_hash = session.scalar(select(AuditRow.hash).order_by(AuditRow.seq.desc()).limit(1))
        audit_id = _next_id(session, AuditRow.id, "AUD", now)
        record = AuditRecord.seal(
            id=audit_id,
            actor=actor,
            action=action,
            resource=resource,
            before=before,
            after=after,
            evidence_hash=evidence_hash,
            timestamp=now,
            prev_hash=last_hash,
        )
        session.add(
            AuditRow(
                id=record.id,
                actor=record.actor,
                action=record.action,
                resource=record.resource,
                before_json=_json(record.before) if record.before is not None else None,
                after_json=_json(record.after) if record.after is not None else None,
                evidence_hash=record.evidence_hash,
                timestamp=record.timestamp,
                prev_hash=record.prev_hash,
                hash=record.hash,
            )
        )
        session.flush()
        return record

    # ------------------------------------------------------------ 内部：查询

    @staticmethod
    def _stage_rows(session: Session, task_id: str) -> list[StageRow]:
        return list(
            session.scalars(select(StageRow).where(StageRow.task_id == task_id).order_by(StageRow.seq))
        )

    @staticmethod
    def _finish_stage_run(
        session: Session, task_id: str, stage_key: str, attempt: int, outcome: str, at: datetime
    ) -> None:
        session.execute(
            update(StageRunRow)
            .where(
                StageRunRow.task_id == task_id,
                StageRunRow.stage_key == stage_key,
                StageRunRow.attempt == attempt,
                StageRunRow.outcome == "started",
            )
            .values(outcome=outcome, ended_at=at)
        )

    def _create_result(self, session: Session, row: TaskRow, *, created: bool) -> CreateTaskResult:
        stages = tuple(_stage_from_row(item) for item in self._stage_rows(session, row.id))
        return CreateTaskResult(task=_task_from_row(row), stages=stages, created=created)

    # ------------------------------------------------------------ 创建 / 启动 / 取消

    def create_task(
        self,
        *,
        task_type: TaskType | str,
        env: str,
        project_id: str,
        goal: str | None = None,
        entry: Entry | str | None = None,
        app_id: str | None = None,
        journey: str | None = None,
        priority: str = "P1",
        tags: Sequence[str] = (),
        source: str | None = None,
        auto_start: bool = False,
        budget: TaskBudget | None = None,
        idempotency_key: str | None = None,
        actor: str = "local",
    ) -> CreateTaskResult:
        """创建任务（draft）→ 确认迁移到类型去向：
        generate → waiting_human；regression / eval → pending_execution。

        `auto_start=True` 且为 pending_execution 时再迁到 queued（唯一立即执行入口的语义）。
        相同 `idempotency_key` 重复调用返回已有任务（`created=False`），不新建、不重发事件。
        """
        task_type = TaskType(task_type)
        ensure_supported(task_type)
        entry_value = Entry(entry) if entry is not None else _DEFAULT_ENTRY[task_type]
        goal_value = goal if goal and goal.strip() else f"{task_type.value} 任务（{project_id} / {env}）"
        try:
            return self._create_task_locked(
                task_type=task_type,
                entry=entry_value,
                goal=goal_value,
                env=env,
                project_id=project_id,
                app_id=app_id,
                journey=journey,
                priority=priority,
                tags=tuple(tags),
                source=source,
                auto_start=auto_start,
                budget=budget,
                idempotency_key=idempotency_key,
                actor=actor,
            )
        except IntegrityError:
            if not idempotency_key:
                raise
            existing = self.get_task_by_idempotency_key(idempotency_key)
            if existing is None:
                raise
            return existing

    def _create_task_locked(
        self,
        *,
        task_type: TaskType,
        entry: Entry,
        goal: str,
        env: str,
        project_id: str,
        app_id: str | None,
        journey: str | None,
        priority: str,
        tags: tuple[str, ...],
        source: str | None,
        auto_start: bool,
        budget: TaskBudget | None,
        idempotency_key: str | None,
        actor: str,
    ) -> CreateTaskResult:
        with self._session() as session:
            if idempotency_key:
                existing = session.scalar(select(TaskRow).where(TaskRow.idempotency_key == idempotency_key))
                if existing is not None:
                    return self._create_result(session, existing, created=False)
            now = self.now()
            task_id = _next_id(session, TaskRow.id, "TASK", now)
            task = Task(
                id=task_id,
                type=task_type,
                entry=entry,
                goal=goal,
                project_id=project_id,
                app_id=app_id,
                env=env,
                journey=journey,
                priority=priority,
                tags=tags,
                source=source,
                status=TaskStatus.DRAFT,
                auto_start=bool(auto_start),
                budget=budget,
                idempotency_key=idempotency_key,
                created_by=actor,
                created_at=now,
            )
            row = TaskRow()
            _write_task(row, task, now)
            session.add(row)
            session.flush()

            templates = stage_templates_for(task_type)
            stage_rows: list[StageRow] = []
            for seq, tpl in enumerate(templates):
                stage_id = _next_id(session, StageRow.id, "STG", now)
                stage = Stage(
                    id=stage_id,
                    task_id=task_id,
                    key=tpl.key,
                    name=tpl.name,
                    seq=seq,
                    kind=tpl.kind,
                    executor=tpl.executor,
                    status=StageStatus.PENDING,
                )
                srow = StageRow()
                _write_stage(srow, stage)
                session.add(srow)
                stage_rows.append(srow)
            session.flush()

            self._append_event(
                session,
                event_type=EventType.TASK_CREATED,
                actor=actor,
                now=now,
                task_id=task_id,
                payload={
                    "type": task_type.value,
                    "entry": entry.value,
                    "env": env,
                    "project_id": project_id,
                    "stage_keys": [tpl.key for tpl in templates],
                },
            )
            self._append_audit(
                session,
                actor=actor,
                action="task.create",
                resource=f"task:{task_id}",
                now=now,
                before=None,
                after={"status": "draft", "type": task_type.value, "env": env},
            )
            target = confirmation_target(task_type)
            confirmed = task_transition(task, target, at=now)
            _write_task(row, confirmed, now)
            self._append_event(
                session,
                event_type=EventType.TASK_CONFIRMED,
                actor=actor,
                now=now,
                task_id=task_id,
                payload={"status": target.value},
            )
            self._append_audit(
                session,
                actor=actor,
                action="task.confirm",
                resource=f"task:{task_id}",
                now=now,
                before={"status": "draft"},
                after={"status": target.value},
            )
            task = confirmed
            if auto_start and task.status is TaskStatus.PENDING_EXECUTION:
                task = self._start_in_session(session, task, row, actor=actor, trigger="auto_start", now=now)
            return CreateTaskResult(
                task=task,
                stages=tuple(_stage_from_row(item) for item in stage_rows),
                created=True,
            )

    def get_task_by_idempotency_key(self, key: str) -> CreateTaskResult | None:
        with self._session() as session:
            row = session.scalar(select(TaskRow).where(TaskRow.idempotency_key == key))
            if row is None:
                return None
            return self._create_result(session, row, created=False)

    def _start_in_session(
        self,
        session: Session,
        task: Task,
        row: TaskRow,
        *,
        actor: str,
        trigger: str,
        now: datetime,
    ) -> Task:
        self._append_event(
            session,
            event_type=EventType.TASK_START_REQUESTED,
            actor=actor,
            now=now,
            task_id=task.id,
            payload={"trigger": trigger, "actor": actor},
        )
        queued = task_transition(task, TaskStatus.QUEUED, at=now)
        _write_task(row, queued, now)
        event_type = task_event_type(task.status, queued.status) or EventType.TASK_QUEUED
        self._append_event(
            session,
            event_type=event_type,
            actor=actor,
            now=now,
            task_id=task.id,
            payload={"trigger": trigger},
        )
        self._append_audit(
            session,
            actor=actor,
            action="task.start",
            resource=f"task:{task.id}",
            now=now,
            before={"status": task.status.value},
            after={"status": queued.status.value, "trigger": trigger},
        )
        return queued

    def start_task(self, task_id: str, *, actor: str = "local", trigger: str = "api") -> Task:
        """显式开始：仅 `pending_execution` 任务可迁到 `queued`。"""
        with self._session() as session:
            row = session.get(TaskRow, task_id)
            if row is None:
                raise NotFoundError("task", task_id)
            task = _task_from_row(row)
            if task.status is not TaskStatus.PENDING_EXECUTION:
                raise InvalidStateError(
                    f"只有 pending_execution 任务可以 start（当前 {task.status.value}）",
                    code="invalid_state",
                    details={"task_id": task_id, "status": task.status.value},
                )
            now = self.now()
            return self._start_in_session(session, task, row, actor=actor, trigger=trigger, now=now)

    def cancel_task(self, task_id: str, *, actor: str = "local", reason: str | None = None) -> Task:
        """取消任务：任意非终态可取消；取消活跃阶段 / 未处理人工待办；已产出产物、事件、审计全部保留。"""
        with self._session() as session:
            row = session.get(TaskRow, task_id)
            if row is None:
                raise NotFoundError("task", task_id)
            task = _task_from_row(row)
            if task.status in TERMINAL_TASK_STATUSES:
                raise InvalidStateError(
                    f"任务已处于终态 {task.status.value}，不能取消",
                    code="task_terminal",
                    details={"task_id": task_id, "status": task.status.value},
                )
            now = self.now()
            cancelled_stages: list[str] = []
            for srow in self._stage_rows(session, task_id):
                status = StageStatus(srow.status)
                if status in TERMINAL_STAGE_STATUSES:
                    continue
                stage = _stage_from_row(srow)
                cancelled_stage = stage_transition(stage, StageStatus.CANCELLED, at=now)
                _write_stage(srow, cancelled_stage)
                cancelled_stages.append(stage.key)
                if status is StageStatus.RUNNING:
                    self._finish_stage_run(session, task_id, stage.key, stage.attempt, "cancelled", now)
            cancelled_human: list[str] = []
            pending_humans = session.scalars(
                select(HumanTaskRow).where(
                    HumanTaskRow.task_id == task_id,
                    HumanTaskRow.status == HumanTaskStatus.PENDING.value,
                )
            )
            for hrow in pending_humans:
                human = _human_from_row(hrow)
                try:
                    cancelled_human_task = human_task_transition(human, HumanTaskStatus.CANCELLED, at=now)
                except IllegalTransitionError:
                    continue
                _write_human(hrow, cancelled_human_task)
                cancelled_human.append(human.id)
            cancelled = task_transition(task, TaskStatus.CANCELLED, at=now)
            _write_task(row, cancelled, now)
            row.lease_owner = None
            row.lease_until = None
            preserved = int(
                session.scalar(
                    select(func.count()).select_from(ArtifactRow).where(ArtifactRow.task_id == task_id)
                )
                or 0
            )
            self._append_event(
                session,
                event_type=EventType.TASK_CANCELLED,
                actor=actor,
                now=now,
                task_id=task_id,
                payload={
                    "reason": reason,
                    "cancelled_stages": cancelled_stages,
                    "cancelled_human_tasks": cancelled_human,
                    "preserved_artifacts": preserved,
                },
            )
            self._append_audit(
                session,
                actor=actor,
                action="task.cancel",
                resource=f"task:{task_id}",
                now=now,
                before={"status": task.status.value},
                after={"status": "cancelled", "reason": reason},
            )
            return cancelled

    def resolve_human_task(
        self,
        human_task_id: str,
        *,
        decision: str,
        comment: str | None = None,
        actor: str = "local",
    ) -> tuple[HumanTask, Task]:
        """处理人工待办：pending → resolved；人工阶段完成，任务回 `queued` 由 worker 继续后续阶段。"""
        with self._session() as session:
            hrow = session.get(HumanTaskRow, human_task_id)
            if hrow is None:
                raise NotFoundError("human_task", human_task_id)
            human = _human_from_row(hrow)
            if human.status is not HumanTaskStatus.PENDING:
                raise InvalidStateError(
                    f"人工待办已处理（{human.status.value}）",
                    code="human_task_closed",
                    details={"human_task_id": human_task_id, "status": human.status.value},
                )
            now = self.now()
            payload_evidence = human.payload.get("evidence_hash") if isinstance(human.payload, dict) else None
            evidence_hash = (
                payload_evidence
                if isinstance(payload_evidence, str) and len(payload_evidence) == 64
                else None
            )
            try:
                resolved = human_task_transition(
                    human,
                    HumanTaskStatus.RESOLVED,
                    at=now,
                    decision=decision,
                    comment=comment,
                    resolved_by=actor,
                    evidence_hash=evidence_hash,
                )
            except ValueError as exc:
                raise InvalidStateError(str(exc), code="invalid_decision") from exc
            _write_human(hrow, resolved)
            self._append_event(
                session,
                event_type=EventType.HUMAN_RESOLVED,
                actor=actor,
                now=now,
                task_id=human.task_id,
                payload={
                    "human_task_id": human.id,
                    "decision": decision,
                    "comment": comment,
                },
            )
            if human.kind is HumanTaskKind.CONFIRM_VERDICT and isinstance(human.payload, dict):
                self._confirm_from_human_in_session(
                    session,
                    payload=human.payload,
                    decision=decision,
                    comment=comment,
                    actor=actor,
                    at=now,
                )
            if human.stage_id:
                srow = session.get(StageRow, human.stage_id)
                if srow is not None and srow.status == StageStatus.WAITING_HUMAN.value:
                    stage = _stage_from_row(srow)
                    done_stage = stage_transition(
                        stage,
                        StageStatus.DONE,
                        at=now,
                        output={
                            **stage.output,
                            "human": {
                                "human_task_id": human.id,
                                "decision": decision,
                                "comment": comment,
                                "resolved_by": actor,
                            },
                        },
                    )
                    _write_stage(srow, done_stage)
                    self._append_event(
                        session,
                        event_type=EventType.STAGE_COMPLETED,
                        actor=actor,
                        now=now,
                        task_id=human.task_id,
                        payload={
                            "stage_key": stage.key,
                            "attempt": stage.attempt,
                            "human_decision": decision,
                        },
                    )
            trow = session.get(TaskRow, human.task_id)
            if trow is None:
                raise NotFoundError("task", human.task_id)
            task = _task_from_row(trow)
            new_task = task
            if task.status is TaskStatus.WAITING_HUMAN:
                new_task = task_transition(task, TaskStatus.QUEUED, at=now)
                _write_task(trow, new_task, now)
                self._append_event(
                    session,
                    event_type=EventType.TASK_QUEUED,
                    actor=actor,
                    now=now,
                    task_id=task.id,
                    payload={"resumed_by": human.id},
                )
            self._append_audit(
                session,
                actor=actor,
                action="human.resolve",
                resource=f"human_task:{human.id}",
                now=now,
                before={"status": "pending"},
                after={
                    "status": "resolved",
                    "decision": decision,
                    "task_status": new_task.status.value,
                },
                evidence_hash=resolved.evidence_hash,
            )
            return resolved, new_task

    # ------------------------------------------------------------ 查询

    def list_human_tasks(
        self,
        *,
        status: HumanTaskStatus | str | None = None,
        project_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._session() as session:
            stmt = select(HumanTaskRow).order_by(HumanTaskRow.created_at.desc(), HumanTaskRow.id.desc())
            if status is not None:
                stmt = stmt.where(HumanTaskRow.status == HumanTaskStatus(status).value)
            if project_id:
                stmt = stmt.join(TaskRow, TaskRow.id == HumanTaskRow.task_id).where(
                    TaskRow.project_id == project_id
                )
            stmt = stmt.limit(limit)
            return [_human_to_dict(row) for row in session.scalars(stmt)]

    def count_human_tasks(
        self, *, status: HumanTaskStatus | str | None = None, project_id: str | None = None
    ) -> int:
        with self._session() as session:
            stmt = select(func.count()).select_from(HumanTaskRow)
            if status is not None:
                stmt = stmt.where(HumanTaskRow.status == HumanTaskStatus(status).value)
            if project_id:
                stmt = stmt.join(TaskRow, TaskRow.id == HumanTaskRow.task_id).where(
                    TaskRow.project_id == project_id
                )
            return int(session.scalar(stmt) or 0)

    def list_tasks(
        self,
        *,
        status: TaskStatus | str | None = None,
        project_id: str | None = None,
        task_type: TaskType | str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self._session() as session:
            stmt = select(TaskRow).order_by(TaskRow.created_at.desc(), TaskRow.id.desc())
            if status is not None:
                stmt = stmt.where(TaskRow.status == TaskStatus(status).value)
            if project_id:
                stmt = stmt.where(TaskRow.project_id == project_id)
            if task_type is not None:
                type_value = task_type.value if isinstance(task_type, TaskType) else task_type
                stmt = stmt.where(TaskRow.type == type_value)
            rows = list(session.scalars(stmt.limit(limit)))
            out: list[dict[str, Any]] = []
            for row in rows:
                detail = _task_to_api(_task_from_row(row))
                detail["lease_owner"] = row.lease_owner
                detail["lease_until"] = row.lease_until
                detail["updated_at"] = row.updated_at.isoformat().replace("+00:00", "Z")
                out.append(detail)
            return out

    def get_task_detail(self, task_id: str) -> dict[str, Any]:
        with self._session() as session:
            row = session.get(TaskRow, task_id)
            if row is None:
                raise NotFoundError("task", task_id)
            task = _task_to_api(_task_from_row(row))
            task["lease_owner"] = row.lease_owner
            task["lease_until"] = row.lease_until
            task["updated_at"] = row.updated_at.isoformat().replace("+00:00", "Z")
            stages = [
                _stage_from_row(item).model_dump(mode="json") for item in self._stage_rows(session, task_id)
            ]
            runs = [
                _run_to_dict(item)
                for item in session.scalars(
                    select(RunRow).where(RunRow.task_id == task_id).order_by(RunRow.id)
                )
            ]
            human_rows = list(
                session.scalars(
                    select(HumanTaskRow).where(HumanTaskRow.task_id == task_id).order_by(HumanTaskRow.id)
                )
            )
            artifact_rows = list(
                session.scalars(
                    select(ArtifactRow).where(ArtifactRow.task_id == task_id).order_by(ArtifactRow.id)
                )
            )
            event_rows = list(
                session.scalars(select(EventRow).where(EventRow.task_id == task_id).order_by(EventRow.seq))
            )
            stage_run_rows = list(
                session.scalars(
                    select(StageRunRow).where(StageRunRow.task_id == task_id).order_by(StageRunRow.id)
                )
            )
            detail = {
                "task": task,
                "stages": stages,
                "runs": runs,
                "run_summary": summarize_runs(runs),
                "human_tasks": [_human_from_row(r).model_dump(mode="json") for r in human_rows],
                "artifacts": [_artifact_to_dict(r) for r in artifact_rows],
                "events": [_event_to_dict(r) for r in event_rows],
                "stage_runs": [_stage_run_to_dict(r) for r in stage_run_rows],
            }
        detail["report"] = self.build_report(task_id)
        return detail

    # ------------------------------------------------------------ 哈希链校验

    def verify_chains(self) -> dict[str, Any]:
        """校验事件链与审计链（`traceproof audit verify`）。"""
        with self._session() as session:
            event_rows = [
                {
                    "seq": row.seq,
                    "id": row.id,
                    "type": row.type,
                    "task_id": row.task_id,
                    "run_id": row.run_id,
                    "actor": row.actor,
                    "payload": _loads(row.payload_json, {}),
                    "created_at": row.created_at,
                    "prev_hash": row.prev_hash,
                    "hash": row.hash,
                }
                for row in session.scalars(select(EventRow).order_by(EventRow.seq))
            ]
            audit_rows = [
                {
                    "seq": row.seq,
                    "id": row.id,
                    "actor": row.actor,
                    "action": row.action,
                    "resource": row.resource,
                    "before": _loads(row.before_json, None),
                    "after": _loads(row.after_json, None),
                    "evidence_hash": row.evidence_hash,
                    "timestamp": row.timestamp,
                    "prev_hash": row.prev_hash,
                    "hash": row.hash,
                }
                for row in session.scalars(select(AuditRow).order_by(AuditRow.seq))
            ]
        event_check = verify_event_rows(event_rows)
        audit_check = verify_audit_rows(audit_rows)
        return {
            "ok": event_check.ok and audit_check.ok,
            "event": event_check.to_dict(),
            "audit": audit_check.to_dict(),
        }

    # ------------------------------------------------------------ worker：认领 / 提交 / 心跳

    def claim_next_stage(self, owner: str, lease_ttl: float = DEFAULT_LEASE_TTL_S) -> ClaimedStage | None:
        """认领一个可执行阶段：优先接管租约过期的 running 任务，其次按优先级 FIFO 取 queued 任务。

        认领即启动当前阶段（stage → running、记 stage_run、写 stage.started 事件），
        过期 running 任务的未完成阶段以新 attempt 重放。没有可执行任务返回 None。
        """
        with self._session() as session:
            for _ in range(8):
                at = self.now()
                now_ts = at.timestamp()
                row = self._pick_claimable(session, now_ts)
                if row is None:
                    return None
                task = _task_from_row(row)
                stage_rows = self._stage_rows(session, task.id)
                if task.status is TaskStatus.QUEUED:
                    task = task_transition(task, TaskStatus.RUNNING, at=at)
                    _write_task(row, task, at)
                    row.lease_owner = owner
                    row.lease_until = round(now_ts + lease_ttl, 6)
                    claim = self._start_next_actionable(session, row, task, stage_rows, owner, lease_ttl, at)
                else:  # RUNNING 且租约过期 → 恢复
                    session.execute(
                        update(StageRunRow)
                        .where(
                            StageRunRow.task_id == task.id,
                            StageRunRow.outcome == "started",
                        )
                        .values(outcome="abandoned", ended_at=at)
                    )
                    row.lease_owner = owner
                    row.lease_until = round(now_ts + lease_ttl, 6)
                    row.updated_at = at
                    running_row = next((s for s in stage_rows if s.status == StageStatus.RUNNING.value), None)
                    if running_row is not None:
                        stage = _stage_from_row(running_row)
                        resumed = stage_transition(
                            stage, StageStatus.RUNNING, at=at, attempt=stage.attempt + 1
                        )
                        _write_stage(running_row, resumed)
                        row.current_stage = resumed.key
                        claim = self._begin_stage_run(
                            session, task, resumed, owner, at, lease_ttl, recovered=True
                        )
                    else:
                        claim = self._start_next_actionable(
                            session, row, task, stage_rows, owner, lease_ttl, at
                        )
                if claim is not None:
                    return claim
                # 认领时任务直接进入终态 / waiting_human，继续找下一个可执行任务
            return None

    @staticmethod
    def _pick_claimable(session: Session, now_ts: float) -> TaskRow | None:
        expired = session.scalars(
            select(TaskRow)
            .where(
                TaskRow.status == TaskStatus.RUNNING.value,
                or_(TaskRow.lease_until.is_(None), TaskRow.lease_until < now_ts),
            )
            .order_by(TaskRow.lease_until.asc().nulls_first(), TaskRow.id.asc())
            .limit(1)
        ).first()
        if expired is not None:
            return expired
        return session.scalars(
            select(TaskRow)
            .where(TaskRow.status == TaskStatus.QUEUED.value)
            .order_by(TaskRow.priority.asc(), TaskRow.created_at.asc(), TaskRow.id.asc())
            .limit(1)
        ).first()

    def _begin_stage_run(
        self,
        session: Session,
        task: Task,
        stage: Stage,
        owner: str,
        at: datetime,
        lease_ttl: float,
        *,
        recovered: bool,
    ) -> ClaimedStage:
        session.add(
            StageRunRow(
                task_id=task.id,
                stage_id=stage.id,
                stage_key=stage.key,
                attempt=stage.attempt,
                owner=owner,
                outcome="started",
                started_at=at,
            )
        )
        payload: dict[str, Any] = {
            "stage_key": stage.key,
            "stage_id": stage.id,
            "attempt": stage.attempt,
        }
        if recovered:
            payload["recovered"] = True
            payload["owner"] = owner
        self._append_event(
            session,
            event_type=EventType.STAGE_STARTED,
            actor="system",
            now=at,
            task_id=task.id,
            payload=payload,
        )
        return ClaimedStage(
            task_id=task.id,
            task_type=task.type.value,
            env=task.env,
            stage_id=stage.id,
            stage_key=stage.key,
            stage_name=stage.name,
            stage_kind=stage.kind.value,
            executor=stage.executor or "fake",
            attempt=stage.attempt,
            owner=owner,
            lease_until=round(at.timestamp() + lease_ttl, 6),
        )

    def _start_next_actionable(
        self,
        session: Session,
        row: TaskRow,
        task: Task,
        stage_rows: Sequence[StageRow],
        owner: str,
        lease_ttl: float,
        at: datetime,
    ) -> ClaimedStage | None:
        pending = next(
            (
                item
                for item in stage_rows
                if StageStatus(item.status)
                not in (StageStatus.DONE, StageStatus.SKIPPED, StageStatus.CANCELLED)
            ),
            None,
        )
        if pending is None:
            succeeded = task_transition(task, TaskStatus.SUCCEEDED, at=at)
            _write_task(row, succeeded, at)
            row.lease_owner = None
            row.lease_until = None
            self._append_event(
                session,
                event_type=EventType.TASK_SUCCEEDED,
                actor="system",
                now=at,
                task_id=task.id,
                payload={"stages": len(stage_rows)},
            )
            return None
        status = StageStatus(pending.status)
        stage = _stage_from_row(pending)
        if status is StageStatus.PENDING:
            started = stage_transition(stage, StageStatus.RUNNING, at=at)
            _write_stage(pending, started)
            row.current_stage = started.key
            return self._begin_stage_run(session, task, started, owner, at, lease_ttl, recovered=False)
        if status is StageStatus.FAILED:
            retry = stage_transition(stage, StageStatus.PENDING, at=at)
            _write_stage(pending, retry)
            started = stage_transition(retry, StageStatus.RUNNING, at=at)
            _write_stage(pending, started)
            row.current_stage = started.key
            return self._begin_stage_run(session, task, started, owner, at, lease_ttl, recovered=False)
        if status is StageStatus.RUNNING:
            resumed = stage_transition(stage, StageStatus.RUNNING, at=at, attempt=stage.attempt + 1)
            _write_stage(pending, resumed)
            row.current_stage = resumed.key
            return self._begin_stage_run(session, task, resumed, owner, at, lease_ttl, recovered=True)
        # WAITING_HUMAN：任务被错误地置于 queued / running；兜底把任务停回 waiting_human
        waiting = task_transition(task, TaskStatus.WAITING_HUMAN, at=at)
        _write_task(row, waiting, at)
        row.lease_owner = None
        row.lease_until = None
        return None

    def renew_lease(self, task_id: str, owner: str, lease_ttl: float) -> bool:
        """租约心跳：仍持有 running 任务时把 `lease_until` 续到 now + ttl。"""
        with self._session() as session:
            at = self.now()
            row = session.get(TaskRow, task_id)
            if (
                row is None
                or row.status != TaskStatus.RUNNING.value
                or row.lease_owner != owner
                or row.lease_until is None
                or row.lease_until < at.timestamp()
            ):
                return False
            row.lease_until = round(at.timestamp() + lease_ttl, 6)
            return True

    def is_task_cancelled(self, task_id: str) -> bool:
        """取消信号：executor 在长耗时阶段里轮询，任务已取消时尽快退出。"""
        with self._session() as session:
            row = session.get(TaskRow, task_id)
            return row is not None and row.status == TaskStatus.CANCELLED.value

    def commit_stage_result(
        self,
        claim: ClaimedStage,
        result: StageResult,
        *,
        lease_ttl: float = DEFAULT_LEASE_TTL_S,
    ) -> CommitOutcome:
        """提交一次阶段执行结果（fencing：租约 / owner / attempt 不符时不写任何状态）。"""
        with self._session() as session:
            at = self.now()
            trow = session.get(TaskRow, claim.task_id)
            if trow is None:
                raise NotFoundError("task", claim.task_id)
            task = _task_from_row(trow)
            if task.status is TaskStatus.CANCELLED:
                return CommitOutcome(outcome="cancelled", task_status=task.status)
            if (
                task.status is not TaskStatus.RUNNING
                or trow.lease_owner != claim.owner
                or trow.lease_until is None
                or trow.lease_until < at.timestamp()
            ):
                return CommitOutcome(outcome="lease_lost", task_status=task.status)
            srow = session.get(StageRow, claim.stage_id)
            if srow is None:
                raise NotFoundError("stage", claim.stage_id)
            stage = _stage_from_row(srow)
            if stage.status is StageStatus.DONE:
                return CommitOutcome(outcome="duplicate", task_status=task.status)
            if stage.status is not StageStatus.RUNNING or stage.attempt != claim.attempt:
                return CommitOutcome(outcome="lease_lost", task_status=task.status)
            if result.cancelled:
                # 执行器看到取消信号后提前退出；任务若已被 cancel_task 置 cancelled 上面已返回
                return CommitOutcome(outcome="cancelled", task_status=task.status)

            if result.error is not None:
                return self._commit_stage_error(session, trow, task, srow, stage, claim, result, at)

            # 1) 产物
            for spec in result.artifacts:
                artifact_id = _next_id(session, ArtifactRow.id, "ART", at)
                session.add(
                    ArtifactRow(
                        id=artifact_id,
                        task_id=task.id,
                        stage_id=stage.id,
                        kind=spec.kind,
                        name=spec.name,
                        sha256=spec.sha256,
                        status=ArtifactStatus.COMMITTED.value,
                        meta_json=_json(spec.meta),
                        created_at=at,
                    )
                )
                self._append_event(
                    session,
                    event_type=EventType.ARTIFACT_PRODUCED,
                    actor="system",
                    now=at,
                    task_id=task.id,
                    payload={
                        "artifact_id": artifact_id,
                        "kind": spec.kind,
                        "name": spec.name,
                        "sha256": spec.sha256,
                    },
                )
            # 2) 运行（多 Run 可一次产出；可绑定运行清单与证据包）
            for spec in result.runs:
                run_id = _next_id(session, RunRow.id, "RUN", at)
                session.add(
                    RunRow(
                        id=run_id,
                        task_id=task.id,
                        manifest_id=spec.manifest_id,
                        env=task.env,
                        status=spec.status,
                        summary_json=_json(spec.summary),
                        cost_usd=spec.cost_usd,
                        created_at=at,
                        started_at=at,
                        ended_at=at,
                    )
                )
                self._append_event(
                    session,
                    event_type=EventType.RUN_COMPLETED,
                    actor="system",
                    now=at,
                    task_id=task.id,
                    run_id=run_id,
                    payload={
                        "status": spec.status,
                        "cost_usd": spec.cost_usd,
                        "manifest_id": spec.manifest_id,
                    },
                )
                if spec.evidence is not None:
                    self._persist_evidence_pack_in_session(
                        session,
                        pack=spec.evidence.pack,
                        manifest_hash=spec.evidence.manifest_hash,
                        raw_result=spec.evidence.raw_result,
                        raw_result_hash=spec.evidence.raw_result_hash,
                        task_id=task.id,
                        run_id=run_id,
                        at=at,
                        actor="system",
                    )
            # 3) 阶段完成
            done_stage = stage_transition(stage, StageStatus.DONE, at=at, output=dict(result.output))
            _write_stage(srow, done_stage)
            self._finish_stage_run(session, task.id, stage.key, stage.attempt, "committed", at)
            self._append_event(
                session,
                event_type=EventType.STAGE_COMPLETED,
                actor="system",
                now=at,
                task_id=task.id,
                payload={"stage_key": stage.key, "attempt": claim.attempt},
            )
            # 4) 推进到下一阶段 / 成功 / 人工节点
            next_row = session.scalars(
                select(StageRow)
                .where(StageRow.task_id == task.id, StageRow.seq > srow.seq)
                .order_by(StageRow.seq)
                .limit(1)
            ).first()
            if next_row is None:
                succeeded = task_transition(task, TaskStatus.SUCCEEDED, at=at)
                _write_task(trow, succeeded, at)
                trow.lease_owner = None
                trow.lease_until = None
                trow.current_stage = None
                self._append_event(
                    session,
                    event_type=EventType.TASK_SUCCEEDED,
                    actor="system",
                    now=at,
                    task_id=task.id,
                    payload={"stages": len(self._stage_rows(session, task.id))},
                )
                return CommitOutcome(outcome="succeeded", task_status=succeeded.status)

            next_stage = _stage_from_row(next_row)
            if next_stage.kind is StageKind.HUMAN:
                waiting_stage = stage_transition(next_stage, StageStatus.WAITING_HUMAN, at=at)
                _write_stage(next_row, waiting_stage)
                self._append_event(
                    session,
                    event_type=EventType.STAGE_WAITING_HUMAN,
                    actor="system",
                    now=at,
                    task_id=task.id,
                    payload={"stage_key": waiting_stage.key},
                )
                template = template_for(task.type, waiting_stage.key)
                human_id = _next_id(session, HumanTaskRow.id, "HT", at)
                human_payload: dict[str, Any] = {
                    "stage_key": waiting_stage.key,
                    "task_type": task.type.value,
                    "env": task.env,
                }
                if (template.human_kind or HumanTaskKind.CONFIRM_VERDICT) is HumanTaskKind.CONFIRM_VERDICT:
                    prior_verdict = session.scalars(
                        select(VerdictRow)
                        .where(VerdictRow.task_id == task.id)
                        .order_by(VerdictRow.seq.desc())
                        .limit(1)
                    ).first()
                    if prior_verdict is not None:
                        human_payload.update(
                            {
                                "evidence_hash": prior_verdict.evidence_hash,
                                "verdict_id": prior_verdict.id,
                                "run_id": prior_verdict.run_id,
                                "case_id": prior_verdict.case_id,
                                "outcome": prior_verdict.outcome,
                            }
                        )
                human = HumanTask(
                    id=human_id,
                    task_id=task.id,
                    stage_id=waiting_stage.id,
                    kind=template.human_kind or HumanTaskKind.CONFIRM_VERDICT,
                    status=HumanTaskStatus.PENDING,
                    title=waiting_stage.name,
                    options=template.human_options,
                    payload=human_payload,
                    created_at=at,
                )
                hrow = HumanTaskRow()
                _write_human(hrow, human)
                session.add(hrow)
                self._append_event(
                    session,
                    event_type=EventType.HUMAN_REQUESTED,
                    actor="system",
                    now=at,
                    task_id=task.id,
                    payload={
                        "human_task_id": human_id,
                        "kind": human.kind.value,
                        "stage_key": waiting_stage.key,
                    },
                )
                waiting_task = task_transition(task, TaskStatus.WAITING_HUMAN, at=at)
                waiting_task = waiting_task.model_copy(update={"current_stage": waiting_stage.key})
                _write_task(trow, waiting_task, at)
                trow.lease_owner = None
                trow.lease_until = None
                return CommitOutcome(
                    outcome="waiting_human",
                    human_task_id=human_id,
                    task_status=waiting_task.status,
                )

            started = stage_transition(next_stage, StageStatus.RUNNING, at=at)
            _write_stage(next_row, started)
            trow.current_stage = started.key
            trow.lease_until = round(at.timestamp() + lease_ttl, 6)
            trow.updated_at = at
            next_claim = self._begin_stage_run(
                session, task, started, claim.owner, at, lease_ttl, recovered=False
            )
            return CommitOutcome(outcome="continue", next=next_claim, task_status=task.status)

    def _commit_stage_error(
        self,
        session: Session,
        trow: TaskRow,
        task: Task,
        srow: StageRow,
        stage: Stage,
        claim: ClaimedStage,
        result: StageResult,
        at: datetime,
    ) -> CommitOutcome:
        assert result.error is not None
        error = result.error
        failed_stage = stage_transition(stage, StageStatus.FAILED, at=at, error=error)
        _write_stage(srow, failed_stage)
        self._finish_stage_run(session, task.id, stage.key, stage.attempt, "failed", at)
        self._append_event(
            session,
            event_type=EventType.STAGE_FAILED,
            actor="system",
            now=at,
            task_id=task.id,
            payload={
                "stage_key": stage.key,
                "attempt": claim.attempt,
                "error": error.model_dump(mode="json"),
            },
        )
        if error.retryable and stage.attempt < self.max_stage_attempts:
            pending_stage = stage_transition(failed_stage, StageStatus.PENDING, at=at)
            _write_stage(srow, pending_stage)
            queued = task_transition(task, TaskStatus.QUEUED, at=at)
            _write_task(trow, queued, at)
            trow.lease_owner = None
            trow.lease_until = None
            self._append_event(
                session,
                event_type=EventType.TASK_QUEUED,
                actor="system",
                now=at,
                task_id=task.id,
                payload={"reason": "retry", "stage_key": stage.key},
            )
            return CommitOutcome(outcome="retry", task_status=queued.status)
        failed = task_transition(task, TaskStatus.FAILED, at=at, error=error)
        _write_task(trow, failed, at)
        trow.lease_owner = None
        trow.lease_until = None
        self._append_event(
            session,
            event_type=EventType.TASK_FAILED,
            actor="system",
            now=at,
            task_id=task.id,
            payload={"stage_key": stage.key, "error": error.model_dump(mode="json")},
        )
        return CommitOutcome(outcome="failed", task_status=failed.status, error=error.message)


def open_store(db_path: str | Path, *, clock: Any = None) -> OrchestrationStore:
    """便捷入口：打开（必要时建库 / 迁移）编排存储。"""
    return OrchestrationStore(db_path, clock=clock)


def ensure_store_ready(db_path: str | Path) -> None:
    """确保 SQLite 库已迁移到最新版本。"""
    upgrade_db(db_path)


__all__ = [
    "ClaimedStage",
    "CommitOutcome",
    "CreateTaskResult",
    "OrchestrationStore",
    "OrchestrationError",
    "ensure_store_ready",
    "open_store",
    "summarize_runs",
]
