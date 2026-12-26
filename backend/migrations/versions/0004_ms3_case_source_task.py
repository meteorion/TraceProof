"""MS3 schema v4: case_entity.source_task_id（草稿来源任务关联）

Revision ID: 0004_ms3_case_source_task
Revises: 0003_ms3_generation
Create Date: 2026-12-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_ms3_case_source_task"
down_revision = "0003_ms3_generation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("case_entity", sa.Column("source_task_id", sa.String(40), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("case_entity") as batch_op:
        batch_op.drop_column("source_task_id")
