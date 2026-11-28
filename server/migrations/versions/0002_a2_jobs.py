"""A2：新增 jobs / job_events 与 questions 唯一约束。

Revision ID: 0002_a2_jobs
Revises: 0001_a0_a1_baseline
Create Date: 2026-11-18

迁移前已核对现有库 `questions(workbench_id, text)` 无重复（726 行，0 组重复）。
不触碰 `recommendations` 历史脏数据（契约 01 §4）。
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_a2_jobs"
down_revision: Union[str, None] = "0001_a0_a1_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("completed", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"], ["workbenches.id"], name="jobs_workbench_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="jobs_pkey"),
        sa.UniqueConstraint(
            "workbench_id", "idempotency_key", name="uq_job_workbench_idempotency"
        ),
    )
    op.create_index("ix_jobs_workbench_id", "jobs", ["workbench_id"])
    op.create_index("ix_jobs_status", "jobs", ["status"])

    op.create_table(
        "job_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("from_status", sa.String(length=20), nullable=True),
        sa.Column("to_status", sa.String(length=20), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name="job_events_job_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="job_events_pkey"),
    )
    op.create_index("ix_job_events_job_id", "job_events", ["job_id"])

    op.create_unique_constraint(
        "uq_question_workbench_text", "questions", ["workbench_id", "text"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_question_workbench_text", "questions", type_="unique")
    op.drop_table("job_events")
    op.drop_table("jobs")