"""V2 深度闭环：questions.is_benchmark + benchmark_schedules

Revision ID: 0007_v2_closed_loop
Revises: 0006_v2_intelligence
Create Date: 2026-11-24
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_v2_closed_loop"
down_revision: Union[str, Sequence[str], None] = "0006_v2_intelligence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "questions",
        sa.Column(
            "is_benchmark",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )

    op.create_table(
        "benchmark_schedules",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "interval_hours",
            sa.Integer(),
            nullable=False,
            server_default="24",
        ),
        sa.Column("engines", sa.JSON(), nullable=False),
        sa.Column("terminals", sa.JSON(), nullable=False),
        sa.Column("samples", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_drift_check_id", sa.String(length=36), nullable=True),
        sa.Column(
            "last_status",
            sa.String(length=32),
            nullable=False,
            server_default="idle",
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["last_drift_check_id"], ["drift_checks.id"]),
        sa.ForeignKeyConstraint(["workbench_id"], ["workbenches.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workbench_id", name="uq_benchmark_schedule_workbench"),
    )
    op.create_index(
        "ix_benchmark_schedules_workbench_id",
        "benchmark_schedules",
        ["workbench_id"],
    )
    op.create_index(
        "ix_benchmark_schedules_next_run_at",
        "benchmark_schedules",
        ["next_run_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_benchmark_schedules_next_run_at",
        table_name="benchmark_schedules",
    )
    op.drop_index(
        "ix_benchmark_schedules_workbench_id",
        table_name="benchmark_schedules",
    )
    op.drop_table("benchmark_schedules")
    op.drop_column("questions", "is_benchmark")
