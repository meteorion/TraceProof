"""MS3 schema v3: 项目 / 来源 / 候选确认 / CaseSpec 版本 / 模型记账

Revision ID: 0003_ms3_generation
Revises: 0002_ms2_report
Create Date: 2026-12-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_ms3_generation"
down_revision = "0002_ms2_report"
branch_labels = None
depends_on = None

_TS = sa.String(32)


def upgrade() -> None:
    op.create_table(
        "project",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )

    op.create_table(
        "application",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(40),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )
    op.create_index("ix_application_project_id", "application", ["project_id"])

    op.create_table(
        "environment",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "application_id",
            sa.String(40),
            sa.ForeignKey("application.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("base_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("kind", sa.String(24), nullable=False, server_default="demo"),
        sa.Column("health_status", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("health_detail_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("health_checked_at", _TS),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
        sa.UniqueConstraint("application_id", "name", name="uq_environment_app_name"),
    )
    op.create_index("ix_environment_application_id", "environment", ["application_id"])

    op.create_table(
        "credential_ref",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(40),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False, server_default="api_key"),
        sa.Column("provider", sa.String(24), nullable=False, server_default="keyring"),
        sa.Column("secret_ref", sa.String(240), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
        sa.UniqueConstraint("project_id", "name", name="uq_credential_project_name"),
    )
    op.create_index("ix_credential_ref_project_id", "credential_ref", ["project_id"])

    op.create_table(
        "source",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(40),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("meta_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )
    op.create_index("ix_source_project_id", "source", ["project_id"])

    op.create_table(
        "source_anchor",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "source_id",
            sa.String(40),
            sa.ForeignKey("source.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("anchor_key", sa.String(80), nullable=False),
        sa.Column("section", sa.String(200)),
        sa.Column("line_start", sa.Integer()),
        sa.Column("line_end", sa.Integer()),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_source_anchor_source_id", "source_anchor", ["source_id"])

    op.create_table(
        "candidate",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(40),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("task_id", sa.String(24)),
        sa.Column(
            "source_id",
            sa.String(40),
            sa.ForeignKey("source.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "origin_anchor_id",
            sa.String(40),
            sa.ForeignKey("source_anchor.id", ondelete="SET NULL"),
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("scenario_type", sa.String(32), nullable=False, server_default="normal"),
        sa.Column("authority_level", sa.String(4), nullable=False, server_default="L3"),
        sa.Column("preconditions_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("steps_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("data_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("expected_json", sa.Text()),
        sa.Column("expected_basis", sa.String(24)),
        sa.Column("citation_json", sa.Text()),
        sa.Column("source_type", sa.String(24), nullable=False, server_default="prd"),
        sa.Column("status", sa.String(24), nullable=False, server_default="proposed"),
        sa.Column("dedupe_key", sa.String(64), nullable=False, server_default=""),
        sa.Column("merged_into_id", sa.String(40)),
        sa.Column("meta_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )
    op.create_index("ix_candidate_project_id", "candidate", ["project_id"])
    op.create_index("ix_candidate_task_id", "candidate", ["task_id"])

    op.create_table(
        "confirmation_point",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("task_id", sa.String(24)),
        sa.Column(
            "project_id",
            sa.String(40),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "candidate_id",
            sa.String(40),
            sa.ForeignKey("candidate.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(32), nullable=False, server_default="candidate_review"),
        sa.Column("prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("options_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("action", sa.String(24)),
        sa.Column("actor", sa.String(80)),
        sa.Column("comment", sa.Text()),
        sa.Column("merged_into_id", sa.String(40)),
        sa.Column("resolved_at", _TS),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )
    op.create_index("ix_confirmation_point_task_id", "confirmation_point", ["task_id"])
    op.create_index("ix_confirmation_point_project_id", "confirmation_point", ["project_id"])
    op.create_index("ix_confirmation_point_candidate_id", "confirmation_point", ["candidate_id"])

    op.create_table(
        "candidate_decision",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "candidate_id",
            sa.String(40),
            sa.ForeignKey("candidate.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "confirmation_point_id",
            sa.String(40),
            sa.ForeignKey("confirmation_point.id", ondelete="SET NULL"),
        ),
        sa.Column("task_id", sa.String(24)),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False, server_default="local"),
        sa.Column("comment", sa.Text()),
        sa.Column("merge_target_id", sa.String(40)),
        sa.Column("edited_json", sa.Text()),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_candidate_decision_candidate_id", "candidate_decision", ["candidate_id"])
    op.create_index("ix_candidate_decision_task_id", "candidate_decision", ["task_id"])

    op.create_table(
        "case_entity",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(40),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("priority", sa.String(4), nullable=False, server_default="P1"),
        sa.Column("scenario_type", sa.String(32), nullable=False, server_default="normal"),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("current_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )
    op.create_index("ix_case_entity_project_id", "case_entity", ["project_id"])

    op.create_table(
        "case_version",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "case_id",
            sa.String(40),
            sa.ForeignKey("case_entity.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("review_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("spec_json", sa.Text(), nullable=False),
        sa.Column("spec_hash", sa.String(64), nullable=False),
        sa.Column("stale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("stale_reason", sa.Text()),
        sa.Column("created_by", sa.String(80), nullable=False, server_default="local"),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
        sa.UniqueConstraint("case_id", "version", name="uq_case_version"),
    )
    op.create_index("ix_case_version_case_id", "case_version", ["case_id"])

    op.create_table(
        "case_review",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "case_id",
            sa.String(40),
            sa.ForeignKey("case_entity.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("comment", sa.Text()),
        sa.Column("actor", sa.String(80), nullable=False, server_default="local"),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_case_review_case_id", "case_review", ["case_id"])

    op.create_table(
        "model_usage",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.String(24)),
        sa.Column("stage_id", sa.String(24)),
        sa.Column("provider", sa.String(40), nullable=False, server_default="openai_compatible"),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("model_version", sa.String(120)),
        sa.Column("schema_name", sa.String(120)),
        sa.Column("request_id", sa.String(120)),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="ok"),
        sa.Column("error_code", sa.String(80)),
        sa.Column("prompt_hash", sa.String(64)),
        sa.Column("prompt_json", sa.Text()),
        sa.Column("response_json", sa.Text()),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_model_usage_task_id", "model_usage", ["task_id"])
    op.create_index("ix_model_usage_created_at", "model_usage", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_model_usage_created_at", table_name="model_usage")
    op.drop_index("ix_model_usage_task_id", table_name="model_usage")
    op.drop_table("model_usage")

    op.drop_index("ix_case_review_case_id", table_name="case_review")
    op.drop_table("case_review")
    op.drop_index("ix_case_version_case_id", table_name="case_version")
    op.drop_table("case_version")
    op.drop_index("ix_case_entity_project_id", table_name="case_entity")
    op.drop_table("case_entity")

    op.drop_index("ix_candidate_decision_task_id", table_name="candidate_decision")
    op.drop_index("ix_candidate_decision_candidate_id", table_name="candidate_decision")
    op.drop_table("candidate_decision")

    op.drop_index("ix_confirmation_point_candidate_id", table_name="confirmation_point")
    op.drop_index("ix_confirmation_point_project_id", table_name="confirmation_point")
    op.drop_index("ix_confirmation_point_task_id", table_name="confirmation_point")
    op.drop_table("confirmation_point")

    op.drop_index("ix_candidate_task_id", table_name="candidate")
    op.drop_index("ix_candidate_project_id", table_name="candidate")
    op.drop_table("candidate")

    op.drop_index("ix_source_anchor_source_id", table_name="source_anchor")
    op.drop_table("source_anchor")

    op.drop_index("ix_source_project_id", table_name="source")
    op.drop_table("source")

    op.drop_index("ix_credential_ref_project_id", table_name="credential_ref")
    op.drop_table("credential_ref")

    op.drop_index("ix_environment_application_id", table_name="environment")
    op.drop_table("environment")

    op.drop_index("ix_application_project_id", table_name="application")
    op.drop_table("application")

    op.drop_table("project")
