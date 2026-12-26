"""MS1 schema v1: 任务 / 阶段 / 阶段运行 / 运行 / 清单 / 人工待办 / 产物 / 事件 / 审计

Revision ID: 0001_ms1_schema
Revises:
Create Date: 2026-12-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_ms1_schema"
down_revision = None
branch_labels = None
depends_on = None

_TS = sa.String(32)


def upgrade() -> None:
    op.create_table(
        "task",
        sa.Column("id", sa.String(24), primary_key=True),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("entry", sa.String(16)),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("project_id", sa.String(40), nullable=False),
        sa.Column("app_id", sa.String(80)),
        sa.Column("env", sa.String(80), nullable=False),
        sa.Column("journey", sa.String(120)),
        sa.Column("priority", sa.String(4), nullable=False),
        sa.Column("tags_json", sa.Text(), nullable=False),
        sa.Column("source", sa.Text()),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("current_stage", sa.String(32)),
        sa.Column("auto_start", sa.Boolean(), nullable=False),
        sa.Column("budget_json", sa.Text()),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column("created_by", sa.String(80), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
        sa.Column("ended_at", _TS),
        sa.Column("error_json", sa.Text()),
        sa.Column("lease_owner", sa.String(80)),
        sa.Column("lease_until", sa.Float()),
        sa.UniqueConstraint("idempotency_key", name="uq_task_idempotency_key"),
    )
    op.create_index("ix_task_status", "task", ["status"])

    op.create_table(
        "task_stage",
        sa.Column("id", sa.String(24), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(24),
            sa.ForeignKey("task.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("executor", sa.String(80)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("input_json", sa.Text(), nullable=False),
        sa.Column("output_json", sa.Text(), nullable=False),
        sa.Column("error_json", sa.Text()),
        sa.Column("started_at", _TS),
        sa.Column("ended_at", _TS),
        sa.UniqueConstraint("task_id", "key", name="uq_task_stage_task_key"),
    )
    op.create_index("ix_task_stage_task_id", "task_stage", ["task_id"])

    op.create_table(
        "stage_run",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "task_id",
            sa.String(24),
            sa.ForeignKey("task.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "stage_id",
            sa.String(24),
            sa.ForeignKey("task_stage.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stage_key", sa.String(32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("owner", sa.String(80), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("started_at", _TS, nullable=False),
        sa.Column("ended_at", _TS),
        sa.UniqueConstraint("task_id", "stage_key", "attempt", name="uq_stage_run_attempt"),
    )
    op.create_index("ix_stage_run_task_id", "stage_run", ["task_id"])

    op.create_table(
        "run_manifest",
        sa.Column("id", sa.String(24), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(24),
            sa.ForeignKey("task.id", ondelete="SET NULL"),
        ),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("content_json", sa.Text(), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_run_manifest_task_id", "run_manifest", ["task_id"])

    op.create_table(
        "manifest_entry",
        sa.Column(
            "manifest_id",
            sa.String(24),
            sa.ForeignKey("run_manifest.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("seq", sa.Integer(), primary_key=True),
        sa.Column("case_id", sa.String(40), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
    )

    op.create_table(
        "run",
        sa.Column("id", sa.String(24), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(24),
            sa.ForeignKey("task.id", ondelete="CASCADE"),
        ),
        sa.Column(
            "manifest_id",
            sa.String(24),
            sa.ForeignKey("run_manifest.id", ondelete="SET NULL"),
        ),
        sa.Column("env", sa.String(80)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("summary_json", sa.Text(), nullable=False),
        sa.Column("cost_usd", sa.Float()),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("started_at", _TS),
        sa.Column("ended_at", _TS),
    )
    op.create_index("ix_run_task_id", "run", ["task_id"])

    op.create_table(
        "human_task",
        sa.Column("id", sa.String(24), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(24),
            sa.ForeignKey("task.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "stage_id",
            sa.String(24),
            sa.ForeignKey("task_stage.id", ondelete="SET NULL"),
        ),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200)),
        sa.Column("assignee", sa.String(80)),
        sa.Column("options_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(80)),
        sa.Column("comment", sa.String(2000)),
        sa.Column("evidence_hash", sa.String(64)),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("resolved_at", _TS),
        sa.Column("resolved_by", sa.String(80)),
    )
    op.create_index("ix_human_task_task_id", "human_task", ["task_id"])

    op.create_table(
        "artifact",
        sa.Column("id", sa.String(24), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(24),
            sa.ForeignKey("task.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "stage_id",
            sa.String(24),
            sa.ForeignKey("task_stage.id", ondelete="SET NULL"),
        ),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("meta_json", sa.Text(), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_artifact_task_id", "artifact", ["task_id"])

    op.create_table(
        "event",
        sa.Column("seq", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("id", sa.String(24), nullable=False),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("task_id", sa.String(24)),
        sa.Column("run_id", sa.String(24)),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("prev_hash", sa.String(64)),
        sa.Column("hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("id", name="uq_event_id"),
    )
    op.create_index("ix_event_type", "event", ["type"])
    op.create_index("ix_event_task_id", "event", ["task_id"])

    op.create_table(
        "audit_log",
        sa.Column("seq", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("id", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("action", sa.String(120), nullable=False),
        sa.Column("resource", sa.String(200), nullable=False),
        sa.Column("before_json", sa.Text()),
        sa.Column("after_json", sa.Text()),
        sa.Column("evidence_hash", sa.String(64)),
        sa.Column("timestamp", _TS, nullable=False),
        sa.Column("prev_hash", sa.String(64)),
        sa.Column("hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("id", name="uq_audit_id"),
    )


def downgrade() -> None:
    for table in (
        "audit_log",
        "event",
        "artifact",
        "human_task",
        "run",
        "manifest_entry",
        "run_manifest",
        "stage_run",
        "task_stage",
        "task",
    ):
        op.drop_table(table)
