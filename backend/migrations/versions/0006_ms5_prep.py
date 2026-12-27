"""MS5 schema v6: 种子缺陷 / 评测运行 / 评测指标

Revision ID: 0006_ms5_prep
Revises: 0005_ms4_prep
Create Date: 2026-12-27

迁移号说明：执行计划 T5-P0 写 `0005_ms5` 时实际 head 已是 `0005_ms4_prep`，
本迁移顺延为 `0006_ms5_prep`，内容为 MS5 基准评测所需表。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_ms5_prep"
down_revision = "0005_ms4_prep"
branch_labels = None
depends_on = None

_TS = sa.String(32)


def upgrade() -> None:
    op.create_table(
        "seed_defect",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("benchmark", sa.String(80), nullable=False),
        sa.Column("switch", sa.String(80), nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("requirement", sa.String(80), nullable=False),
        sa.Column("expected_error", sa.Text()),
        sa.Column("detect_assertion", sa.Text()),
        sa.Column("severity", sa.String(16), nullable=False, server_default="P1"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", _TS, nullable=False),
        sa.UniqueConstraint("switch", name="uq_seed_defect_switch"),
    )
    op.create_index("ix_seed_defect_benchmark", "seed_defect", ["benchmark"])

    op.create_table(
        "eval_run",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("benchmark", sa.String(80), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("model_provider", sa.String(40)),
        sa.Column("model", sa.String(120)),
        sa.Column("model_version", sa.String(120)),
        sa.Column("image_digest", sa.String(128)),
        sa.Column("runner_version", sa.String(80)),
        sa.Column("metrics_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error_json", sa.Text()),
        sa.Column("started_at", _TS),
        sa.Column("ended_at", _TS),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
    )
    op.create_index("ix_eval_run_benchmark", "eval_run", ["benchmark"])

    op.create_table(
        "eval_metric",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "eval_run_id",
            sa.String(40),
            sa.ForeignKey("eval_run.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(24)),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", _TS, nullable=False),
        sa.UniqueConstraint("eval_run_id", "name", name="uq_eval_metric_run_name"),
    )
    op.create_index("ix_eval_metric_eval_run_id", "eval_metric", ["eval_run_id"])


def downgrade() -> None:
    op.drop_index("ix_eval_metric_eval_run_id", table_name="eval_metric")
    op.drop_table("eval_metric")
    op.drop_index("ix_eval_run_benchmark", table_name="eval_run")
    op.drop_table("eval_run")
    op.drop_index("ix_seed_defect_benchmark", table_name="seed_defect")
    op.drop_table("seed_defect")
