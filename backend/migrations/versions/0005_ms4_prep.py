"""MS4 schema v5: 用例库扩展 / 断言模板 / 定位器 / 测试集 / 基线 / 执行记录

Revision ID: 0005_ms4_prep
Revises: 0004_ms3_case_source_task
Create Date: 2026-12-26

迁移号说明：多智能体执行计划写 `0004_ms4` 时实际 head 已到 `0004_ms3_case_source_task`，
本迁移顺延为 `0005_ms4_prep`，内容仍为 T4-P0 要求的资产表与执行表。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_ms4_prep"
down_revision = "0004_ms3_case_source_task"
branch_labels = None
depends_on = None

_TS = sa.String(32)


def upgrade() -> None:
    with op.batch_alter_table("case_entity") as batch_op:
        batch_op.add_column(sa.Column("tags_json", sa.Text(), nullable=False, server_default="[]"))
        batch_op.add_column(sa.Column("owner", sa.String(80), nullable=True))
        batch_op.add_column(sa.Column("journey", sa.String(160), nullable=True))

    op.create_table(
        "assertion_def",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("project.id", ondelete="SET NULL")),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("template_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("basis", sa.String(24)),
        sa.Column("origin_ref", sa.String(300)),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_by", sa.String(80), nullable=False, server_default="local"),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )
    op.create_index("ix_assertion_def_project_id", "assertion_def", ["project_id"])
    op.create_index("ix_assertion_def_kind", "assertion_def", ["kind"])

    op.create_table(
        "locator",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("project.id", ondelete="SET NULL")),
        sa.Column("case_id", sa.String(40), sa.ForeignKey("case_entity.id", ondelete="SET NULL")),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("strategy", sa.String(16), nullable=False),
        sa.Column("value", sa.String(500), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("candidate_replacement", sa.String(500)),
        sa.Column("stale_reason", sa.Text()),
        sa.Column("last_seen_at", _TS),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )
    op.create_index("ix_locator_project_id", "locator", ["project_id"])
    op.create_index("ix_locator_case_id", "locator", ["case_id"])

    op.create_table(
        "test_set",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("project.id", ondelete="SET NULL")),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("description", sa.String(500)),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
        sa.Column("updated_by", sa.String(80), nullable=False, server_default="local"),
    )
    op.create_index("ix_test_set_project_id", "test_set", ["project_id"])

    op.create_table(
        "test_set_ref",
        sa.Column(
            "set_id",
            sa.String(40),
            sa.ForeignKey("test_set.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "case_id",
            sa.String(40),
            sa.ForeignKey("case_entity.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("created_at", _TS, nullable=False),
    )

    op.create_table(
        "test_set_rule",
        sa.Column(
            "set_id",
            sa.String(40),
            sa.ForeignKey("test_set.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("rule_json", sa.Text(), nullable=False),
        sa.Column("rule_depth", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", _TS, nullable=False),
    )

    op.create_table(
        "baseline",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("project.id", ondelete="SET NULL")),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column(
            "manifest_id",
            sa.String(24),
            sa.ForeignKey("run_manifest.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("note", sa.String(500)),
        sa.Column("created_by", sa.String(80), nullable=False, server_default="local"),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_baseline_project_id", "baseline", ["project_id"])
    op.create_index("ix_baseline_manifest_id", "baseline", ["manifest_id"])

    op.create_table(
        "case_execution",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("run_id", sa.String(24), sa.ForeignKey("run.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "manifest_id",
            sa.String(24),
            sa.ForeignKey("run_manifest.id", ondelete="SET NULL"),
        ),
        sa.Column("task_id", sa.String(24), sa.ForeignKey("task.id", ondelete="SET NULL")),
        sa.Column("case_id", sa.String(40), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        sa.Column("case_version_id", sa.String(40)),
        sa.Column("priority", sa.String(4)),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("verdict_id", sa.String(24)),
        sa.Column("flaky", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
        sa.UniqueConstraint("run_id", "case_id", name="uq_case_execution_run_case"),
    )
    op.create_index("ix_case_execution_run_id", "case_execution", ["run_id"])
    op.create_index("ix_case_execution_manifest_id", "case_execution", ["manifest_id"])
    op.create_index("ix_case_execution_task_id", "case_execution", ["task_id"])

    op.create_table(
        "attempt",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "case_execution_id",
            sa.String(40),
            sa.ForeignKey("case_execution.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("attempt_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("trigger", sa.String(20), nullable=False, server_default="initial"),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("transient_error", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("evidence_pack_id", sa.String(24)),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column("started_at", _TS, nullable=False),
        sa.Column("ended_at", _TS),
        sa.UniqueConstraint("case_execution_id", "attempt_no", name="uq_attempt_execution_no"),
    )
    op.create_index("ix_attempt_case_execution_id", "attempt", ["case_execution_id"])

    op.create_table(
        "human_confirmation",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("verdict_id", sa.String(24)),
        sa.Column("task_id", sa.String(24), sa.ForeignKey("task.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False, server_default="local"),
        sa.Column("comment", sa.Text()),
        sa.Column("evidence_hash", sa.String(64)),
        sa.Column("new_verdict_id", sa.String(24)),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_human_confirmation_verdict_id", "human_confirmation", ["verdict_id"])
    op.create_index("ix_human_confirmation_task_id", "human_confirmation", ["task_id"])


def downgrade() -> None:
    op.drop_index("ix_human_confirmation_task_id", table_name="human_confirmation")
    op.drop_index("ix_human_confirmation_verdict_id", table_name="human_confirmation")
    op.drop_table("human_confirmation")
    op.drop_index("ix_attempt_case_execution_id", table_name="attempt")
    op.drop_table("attempt")
    op.drop_index("ix_case_execution_task_id", table_name="case_execution")
    op.drop_index("ix_case_execution_manifest_id", table_name="case_execution")
    op.drop_index("ix_case_execution_run_id", table_name="case_execution")
    op.drop_table("case_execution")
    op.drop_index("ix_baseline_manifest_id", table_name="baseline")
    op.drop_index("ix_baseline_project_id", table_name="baseline")
    op.drop_table("baseline")
    op.drop_table("test_set_rule")
    op.drop_table("test_set_ref")
    op.drop_index("ix_test_set_project_id", table_name="test_set")
    op.drop_table("test_set")
    op.drop_index("ix_locator_case_id", table_name="locator")
    op.drop_index("ix_locator_project_id", table_name="locator")
    op.drop_table("locator")
    op.drop_index("ix_assertion_def_kind", table_name="assertion_def")
    op.drop_index("ix_assertion_def_project_id", table_name="assertion_def")
    op.drop_table("assertion_def")
    with op.batch_alter_table("case_entity") as batch_op:
        batch_op.drop_column("journey")
        batch_op.drop_column("owner")
        batch_op.drop_column("tags_json")
