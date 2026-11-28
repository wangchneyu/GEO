"""A7：新增 agent_sessions / agent_steps / agent_memories。

Revision ID: 0005_a7_agent
Revises: 0004_a5_auth
Create Date: 2026-11-19

契约锚点：docs/contracts/01-db-schema.md §2B。
- 只新增表/索引/唯一约束/外键，不改 A0-A5 表；不填历史数据。
- 空库与当前旧库都可直接 `alembic upgrade head`。
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_a7_agent"
down_revision: Union[str, None] = "0004_a5_auth"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(length=24), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("pending_step_id", sa.String(length=36), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["workbench_id"],
            ["workbenches.id"],
            name="agent_sessions_workbench_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="agent_sessions_user_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="agent_sessions_pkey"),
    )
    op.create_index(
        "ix_agent_sessions_workbench_id", "agent_sessions", ["workbench_id"]
    )
    op.create_index("ix_agent_sessions_user_id", "agent_sessions", ["user_id"])
    op.create_index(
        "ix_agent_sessions_workbench_created",
        "agent_sessions",
        ["workbench_id", "created_at"],
    )
    op.create_index(
        "ix_agent_sessions_user_created",
        "agent_sessions",
        ["user_id", "created_at"],
    )

    op.create_table(
        "agent_steps",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("tool", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("requires_confirmation", sa.Boolean(), nullable=False),
        sa.Column("input", sa.JSON(), nullable=True),
        sa.Column("output", sa.JSON(), nullable=True),
        sa.Column("observation", sa.Text(), nullable=True),
        sa.Column("decision", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["session_id"], ["agent_sessions.id"], name="agent_steps_session_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="agent_steps_pkey"),
        sa.UniqueConstraint("session_id", "seq", name="uq_agent_step_seq"),
    )
    op.create_index("ix_agent_steps_session_id", "agent_steps", ["session_id"])

    op.create_table(
        "agent_memories",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("memory_type", sa.String(length=24), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("source_session_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"],
            ["workbenches.id"],
            name="agent_memories_workbench_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["source_session_id"],
            ["agent_sessions.id"],
            name="agent_memories_source_session_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="agent_memories_pkey"),
    )
    op.create_index(
        "ix_agent_memories_workbench_id", "agent_memories", ["workbench_id"]
    )
    op.create_index(
        "ix_agent_memories_workbench_type_created",
        "agent_memories",
        ["workbench_id", "memory_type", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_agent_memories_workbench_type_created", table_name="agent_memories"
    )
    op.drop_index("ix_agent_memories_workbench_id", table_name="agent_memories")
    op.drop_table("agent_memories")

    op.drop_index("ix_agent_steps_session_id", table_name="agent_steps")
    op.drop_table("agent_steps")

    op.drop_index(
        "ix_agent_sessions_user_created", table_name="agent_sessions"
    )
    op.drop_index(
        "ix_agent_sessions_workbench_created", table_name="agent_sessions"
    )
    op.drop_index("ix_agent_sessions_user_id", table_name="agent_sessions")
    op.drop_index("ix_agent_sessions_workbench_id", table_name="agent_sessions")
    op.drop_table("agent_sessions")