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


# ---------------------------------------------------------------------------
# MS3（G3-2 ~ G3-8）：项目 / 来源 / 生成草稿 / 模型记账
# ---------------------------------------------------------------------------


class ProjectRow(Base):
    __tablename__ = "project"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ApplicationRow(Base):
    __tablename__ = "application"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class EnvironmentRow(Base):
    __tablename__ = "environment"
    __table_args__ = (UniqueConstraint("application_id", "name", name="uq_environment_app_name"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    application_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("application.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default="demo")
    health_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    health_detail_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    health_checked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class CredentialRefRow(Base):
    __tablename__ = "credential_ref"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_credential_project_name"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="api_key")
    provider: Mapped[str] = mapped_column(String(24), nullable=False, default="keyring")
    secret_ref: Mapped[str] = mapped_column(String(240), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class SourceRow(Base):
    __tablename__ = "source"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    meta_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class SourceAnchorRow(Base):
    __tablename__ = "source_anchor"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    source_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("source.id", ondelete="CASCADE"), nullable=False, index=True
    )
    anchor_key: Mapped[str] = mapped_column(String(80), nullable=False)
    section: Mapped[str | None] = mapped_column(String(200))
    line_start: Mapped[int | None] = mapped_column(Integer)
    line_end: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class CandidateRow(Base):
    __tablename__ = "candidate"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_id: Mapped[str | None] = mapped_column(String(24), index=True)
    source_id: Mapped[str | None] = mapped_column(String(40), ForeignKey("source.id", ondelete="SET NULL"))
    origin_anchor_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("source_anchor.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    scenario_type: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")
    authority_level: Mapped[str] = mapped_column(String(4), nullable=False, default="L3")
    preconditions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    steps_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    data_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    expected_json: Mapped[str | None] = mapped_column(Text)
    expected_basis: Mapped[str | None] = mapped_column(String(24))
    citation_json: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False, default="prd")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="proposed")
    dedupe_key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    merged_into_id: Mapped[str | None] = mapped_column(String(40))
    meta_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ConfirmationPointRow(Base):
    __tablename__ = "confirmation_point"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    task_id: Mapped[str | None] = mapped_column(String(24), index=True)
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("candidate.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="candidate_review")
    prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    options_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    action: Mapped[str | None] = mapped_column(String(24))
    actor: Mapped[str | None] = mapped_column(String(80))
    comment: Mapped[str | None] = mapped_column(Text)
    merged_into_id: Mapped[str | None] = mapped_column(String(40))
    resolved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class CandidateDecisionRow(Base):
    __tablename__ = "candidate_decision"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("candidate.id", ondelete="CASCADE"), nullable=False, index=True
    )
    confirmation_point_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("confirmation_point.id", ondelete="SET NULL")
    )
    task_id: Mapped[str | None] = mapped_column(String(24), index=True)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="local")
    comment: Mapped[str | None] = mapped_column(Text)
    merge_target_id: Mapped[str | None] = mapped_column(String(40))
    edited_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class CaseEntityRow(Base):
    __tablename__ = "case_entity"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    priority: Mapped[str] = mapped_column(String(4), nullable=False, default="P1")
    scenario_type: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    source_task_id: Mapped[str | None] = mapped_column(String(40))
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    owner: Mapped[str | None] = mapped_column(String(80))
    journey: Mapped[str | None] = mapped_column(String(160))
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class CaseVersionRow(Base):
    __tablename__ = "case_version"
    __table_args__ = (UniqueConstraint("case_id", "version", name="uq_case_version"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    case_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("case_entity.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    review_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    spec_json: Mapped[str] = mapped_column(Text, nullable=False)
    spec_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    stale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stale_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(80), nullable=False, default="local")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class CaseReviewRow(Base):
    __tablename__ = "case_review"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    case_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("case_entity.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="local")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ModelUsageRow(Base):
    __tablename__ = "model_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str | None] = mapped_column(String(24), index=True)
    stage_id: Mapped[str | None] = mapped_column(String(24))
    provider: Mapped[str] = mapped_column(String(40), nullable=False, default="openai_compatible")
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    model_version: Mapped[str | None] = mapped_column(String(120))
    schema_name: Mapped[str | None] = mapped_column(String(120))
    request_id: Mapped[str | None] = mapped_column(String(120))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    error_code: Mapped[str | None] = mapped_column(String(80))
    prompt_hash: Mapped[str | None] = mapped_column(String(64))
    prompt_json: Mapped[str | None] = mapped_column(Text)
    response_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, index=True)


# ---------------------------------------------------------------------------
# MS4（G4-1 ~ G4-5）：用例库扩展 / 断言库 / 定位器 / 集合 / 执行记录
# ---------------------------------------------------------------------------


class AssertionDefRow(Base):
    """断言模板定义（G4-2）：入库有据，basis 指向 L1 原文或人工确认。"""

    __tablename__ = "assertion_def"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    template_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    basis: Mapped[str | None] = mapped_column(String(24))
    origin_ref: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_by: Mapped[str] = mapped_column(String(80), nullable=False, default="local")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class LocatorRow(Base):
    """定位器注册表（G4-2）：role → testid → css 优先，失效可标记 stale / 候选替换。"""

    __tablename__ = "locator"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="SET NULL"), index=True
    )
    case_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("case_entity.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    strategy: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[str] = mapped_column(String(500), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    candidate_replacement: Mapped[str | None] = mapped_column(String(500))
    stale_reason: Mapped[str | None] = mapped_column(Text)
    last_seen_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class TestSetRow(Base):
    """测试集（G4-3）：只存引用（静态）或规则（动态），不复制用例。"""

    __tablename__ = "test_set"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(80), nullable=False, default="local")


class TestSetRefRow(Base):
    """静态集成员引用（G4-3）：只存 case_id，不存版本 / 内容副本。"""

    __tablename__ = "test_set_ref"

    set_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("test_set.id", ondelete="CASCADE"), primary_key=True
    )
    case_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("case_entity.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class TestSetRuleRow(Base):
    """动态集规则（G4-3）：求值在运行时进行，结果反映用例当前版本。"""

    __tablename__ = "test_set_rule"

    set_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("test_set.id", ondelete="CASCADE"), primary_key=True
    )
    rule_json: Mapped[str] = mapped_column(Text, nullable=False)
    rule_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class BaselineRow(Base):
    """基线（G4-4）：只指向 run_manifest。"""

    __tablename__ = "baseline"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("project.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    manifest_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("run_manifest.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str] = mapped_column(String(80), nullable=False, default="local")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class CaseExecutionRow(Base):
    """一次 Run 中的用例执行记录（G4-5）：钉住 case_version，聚合多个 attempt。"""

    __tablename__ = "case_execution"
    __table_args__ = (UniqueConstraint("run_id", "case_id", name="uq_case_execution_run_case"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("run.id", ondelete="CASCADE"), nullable=False, index=True
    )
    manifest_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("run_manifest.id", ondelete="SET NULL"), index=True
    )
    task_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="SET NULL"), index=True
    )
    case_id: Mapped[str] = mapped_column(String(40), nullable=False)
    case_version: Mapped[int] = mapped_column(Integer, nullable=False)
    case_version_id: Mapped[str | None] = mapped_column(String(40))
    priority: Mapped[str | None] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    verdict_id: Mapped[str | None] = mapped_column(String(24))
    flaky: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class AttemptRow(Base):
    """单次执行尝试（G4-5）：重试 / 超时 / flaky 重跑均追加新 attempt。"""

    __tablename__ = "attempt"
    __table_args__ = (UniqueConstraint("case_execution_id", "attempt_no", name="uq_attempt_execution_no"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    case_execution_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("case_execution.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False, default="initial")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    transient_error: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_code: Mapped[str | None] = mapped_column(String(64))
    evidence_pack_id: Mapped[str | None] = mapped_column(String(24))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class HumanConfirmationRow(Base):
    """append-only 人工确认 / 否决 / 改判记录（I6）。"""

    __tablename__ = "human_confirmation"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    verdict_id: Mapped[str | None] = mapped_column(String(24), index=True)
    task_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("task.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="local")
    comment: Mapped[str | None] = mapped_column(Text)
    evidence_hash: Mapped[str | None] = mapped_column(String(64))
    new_verdict_id: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


# ---------------------------------------------------------------------------
# MS5（G5-3 / G5-4）：种子缺陷 / 评测运行 / 评测指标
# ---------------------------------------------------------------------------


class SeedDefectRow(Base):
    """种子缺陷目录（G5-3）：与 demo SUT 的 8 个缺陷开关一一对应，只读基准定义。"""

    __tablename__ = "seed_defect"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    benchmark: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    switch: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    requirement: Mapped[str] = mapped_column(String(80), nullable=False)
    expected_error: Mapped[str | None] = mapped_column(Text)
    detect_assertion: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="P1")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class EvalRunRow(Base):
    """一次基准评测运行（G5-3）：记录基准、模型 / 版本、镜像 digest 与指标快照。"""

    __tablename__ = "eval_run"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    benchmark: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    model_provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(120))
    model_version: Mapped[str | None] = mapped_column(String(120))
    image_digest: Mapped[str | None] = mapped_column(String(128))
    runner_version: Mapped[str | None] = mapped_column(String(80))
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    error_json: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class EvalMetricRow(Base):
    """单次评测运行的一项指标（G5-3）：检出率 / 误报率 / 证据完整率 / 成本 / 人工耗时等。"""

    __tablename__ = "eval_metric"
    __table_args__ = (UniqueConstraint("eval_run_id", "name", name="uq_eval_metric_run_name"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    eval_run_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("eval_run.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str | None] = mapped_column(String(24))
    details_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
