"""MS2 schema v2: 证据包 / 判定（追加式改判记录）

Revision ID: 0002_ms2_report
Revises: 0001_ms1_schema
Create Date: 2026-12-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_ms2_report"
down_revision = "0001_ms1_schema"
branch_labels = None
depends_on = None

_TS = sa.String(32)


def upgrade() -> None:
    op.create_table(
        "evidence_pack",
        sa.Column("id", sa.String(24), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(24),
            sa.ForeignKey("task.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "run_id",
            sa.String(24),
            sa.ForeignKey("run.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("case_id", sa.String(40), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("manifest_hash", sa.String(64), nullable=False),
        sa.Column("manifest_json", sa.Text(), nullable=False),
        sa.Column("raw_result_hash", sa.String(64)),
        sa.Column("raw_result_json", sa.Text(), nullable=False),
        sa.Column("completeness", sa.Float(), nullable=False),
        sa.Column("captured_at", _TS, nullable=False),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_evidence_pack_task_id", "evidence_pack", ["task_id"])
    op.create_index("ix_evidence_pack_run_id", "evidence_pack", ["run_id"])
    op.create_index("ix_evidence_pack_manifest_hash", "evidence_pack", ["manifest_hash"])

    op.create_table(
        "verdict",
        sa.Column("seq", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("id", sa.String(24), nullable=False),
        sa.Column(
            "task_id",
            sa.String(24),
            sa.ForeignKey("task.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "run_id",
            sa.String(24),
            sa.ForeignKey("run.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("case_id", sa.String(40), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("evidence_pack_id", sa.String(24), nullable=False),
        sa.Column("evidence_hash", sa.String(64), nullable=False),
        sa.Column("engine_version", sa.String(80), nullable=False),
        sa.Column("verdict_json", sa.Text(), nullable=False),
        sa.Column("evaluations_json", sa.Text(), nullable=False),
        sa.Column("supersedes_id", sa.String(24)),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
        sa.UniqueConstraint("id", name="uq_verdict_id"),
    )
    op.create_index("ix_verdict_task_id", "verdict", ["task_id"])
    op.create_index("ix_verdict_run_id", "verdict", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_verdict_run_id", table_name="verdict")
    op.drop_index("ix_verdict_task_id", table_name="verdict")
    op.drop_table("verdict")
    op.drop_index("ix_evidence_pack_manifest_hash", table_name="evidence_pack")
    op.drop_index("ix_evidence_pack_run_id", table_name="evidence_pack")
    op.drop_index("ix_evidence_pack_task_id", table_name="evidence_pack")
    op.drop_table("evidence_pack")
