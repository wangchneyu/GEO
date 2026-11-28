"""Benchmark schedule probe_mode / search_provider / max_results for daily/weekly live retests.

Revision ID: 0008_live_schedule_probe_mode
Revises: 0007_v2_closed_loop
Create Date: 2026-11-28
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_live_schedule_probe_mode"
down_revision: Union[str, Sequence[str], None] = "0007_v2_closed_loop"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "benchmark_schedules",
        sa.Column(
            "probe_mode",
            sa.String(length=32),
            nullable=False,
            server_default="sandbox",
        ),
    )
    op.add_column(
        "benchmark_schedules",
        sa.Column("search_provider", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "benchmark_schedules",
        sa.Column("max_results", sa.Integer(), nullable=False, server_default="6"),
    )


def downgrade() -> None:
    op.drop_column("benchmark_schedules", "max_results")
    op.drop_column("benchmark_schedules", "search_provider")
    op.drop_column("benchmark_schedules", "probe_mode")
