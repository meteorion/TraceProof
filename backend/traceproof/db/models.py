"""ORM 模型：任务 / 阶段 / 阶段运行 / 运行 / 清单 / 人工待办 / 产物 / 事件 / 审计（MS1 / G1-1）。

表结构对齐执行计划 §6.1 的“任务”分组；`run_manifest` / `manifest_entry` 为 G4-4 预留完整结构，
MS1 只建表不写业务数据（假执行器产出的 `run` 允许 `manifest_id` 为空）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from traceproof.db.base import Base, UtcDateTime


class TaskRow(Base):
    __tablename__ = "task"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    entry: Mapped[str | None] = mapped_column(String(16))
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    project_id: Mapped[str] = mapped_column(String(40), nullable=False)
    app_id: Mapped[str | None] = mapped_column(String(80))
    env: Mapped[str] = mapped_column(String(80), nullable=False)
    journey: Mapped[str | None] = mapped_column(String(120))
    priority: Mapped[str] = mapped_column(String(4), nullable=False, default="P1")
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    source: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    current_stage: Mapped[str | None] = mapped_column(String(32))
    auto_start: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    budget_json: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    created_by: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    error_json: Mapped[str | None] = mapped_column(Text)
    lease_owner: Mapped[str | None] = mapped_column(String(80))
    lease_until: Mapped[float | None] = mapped_column(Float)


class StageRow(Base):
    __tablename__ = "task_stage"
    __table_args__ = (UniqueConstraint("task_id", "key", name="uq_task_stage_task_key"),)

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    executor: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    output_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    error_json: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class StageRunRow(Base):
    __tablename__ = "stage_run"
    __table_args__ = (UniqueConstraint("task_id", "stage_key", "attempt", name="uq_stage_run_attempt"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("task_stage.id", ondelete="CASCADE"), nullable=False
    )
    stage_key: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    owner: Mapped[str] = mapped_column(String(80), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class RunRow(Base):
    __tablename__ = "run"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    task_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="CASCADE"), index=True
    )
    manifest_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("run_manifest.id", ondelete="SET NULL")
    )
    env: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    cost_usd: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class RunManifestRow(Base):
    __tablename__ = "run_manifest"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    task_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="SET NULL"), index=True
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ManifestEntryRow(Base):
    __tablename__ = "manifest_entry"

    manifest_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("run_manifest.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[str] = mapped_column(String(40), nullable=False)
    case_version: Mapped[int] = mapped_column(Integer, nullable=False)


class HumanTaskRow(Base):
    __tablename__ = "human_task"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage_id: Mapped[str | None] = mapped_column(String(24), ForeignKey("task_stage.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str | None] = mapped_column(String(200))
    assignee: Mapped[str | None] = mapped_column(String(80))
    options_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    decision: Mapped[str | None] = mapped_column(String(80))
    comment: Mapped[str | None] = mapped_column(String(2000))
    evidence_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    resolved_by: Mapped[str | None] = mapped_column(String(80))


class ArtifactRow(Base):
    __tablename__ = "artifact"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage_id: Mapped[str | None] = mapped_column(String(24), ForeignKey("task_stage.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    meta_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class EventRow(Base):
    """append-only 事件；`seq` 决定链顺序，`prev_hash` 指向前一条事件。"""

    __tablename__ = "event"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(24), nullable=False, unique=True)
    type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    task_id: Mapped[str | None] = mapped_column(String(24), index=True)
    run_id: Mapped[str | None] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), nullable=False)


class AuditRow(Base):
    """append-only 审计记录（人工动作 / 状态迁移留痕），字段对齐执行计划 §6.4。"""

    __tablename__ = "audit_log"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(24), nullable=False, unique=True)
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    resource: Mapped[str] = mapped_column(String(200), nullable=False)
    before_json: Mapped[str | None] = mapped_column(Text)
    after_json: Mapped[str | None] = mapped_column(Text)
    evidence_hash: Mapped[str | None] = mapped_column(String(64))
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), nullable=False)


class EvidencePackRow(Base):
    """一次 attempt 的证据包（manifest 内容寻址哈希 + completeness + 关联 run）。"""

    __tablename__ = "evidence_pack"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    task_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("run.id", ondelete="SET NULL"), index=True
    )
    case_id: Mapped[str] = mapped_column(String(40), nullable=False)
    case_version: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    manifest_json: Mapped[str] = mapped_column(Text, nullable=False)
    raw_result_hash: Mapped[str | None] = mapped_column(String(64))
    raw_result_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    completeness: Mapped[float] = mapped_column(Float, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class VerdictRow(Base):
    """追加式判定记录：原 Verdict 不可改，改判 = 追加新行（supersedes_id 指向被改判的旧行）。"""

    __tablename__ = "verdict"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(24), nullable=False, unique=True)
    task_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("run.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_id: Mapped[str] = mapped_column(String(40), nullable=False)
    case_version: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence_pack_id: Mapped[str] = mapped_column(String(24), nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(80), nullable=False)
    verdict_json: Mapped[str] = mapped_column(Text, nullable=False)
    evaluations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    supersedes_id: Mapped[str | None] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
