"""A5：新增 users / auth_sessions / workbench_members / audit_logs。

Revision ID: 0004_a5_auth
Revises: 0003_a4_optimization
Create Date: 2026-11-18

契约锚点：docs/contracts/01-db-schema.md §2A。
- 只新增表/索引/唯一约束/外键，不改 A0-A4 表；不填历史数据。
- 空库与当前旧库都可直接 `alembic upgrade head`。
- 密码与 token 的哈希格式由 `services/auth.py` 保证；库里不存明文。
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_a5_auth"
down_revision: Union[str, None] = "0003_a4_optimization"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("is_system_admin", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="users_pkey"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="auth_sessions_user_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="auth_sessions_pkey"),
        sa.UniqueConstraint("token_hash", name="uq_auth_sessions_token_hash"),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])

    op.create_table(
        "workbench_members",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"],
            ["workbenches.id"],
            name="workbench_members_workbench_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="workbench_members_user_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="workbench_members_pkey"),
        sa.UniqueConstraint(
            "workbench_id", "user_id", name="uq_workbench_member"
        ),
    )
    op.create_index(
        "ix_workbench_members_workbench_id", "workbench_members", ["workbench_id"]
    )
    op.create_index(
        "ix_workbench_members_user_id", "workbench_members", ["user_id"]
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=True),
        sa.Column("actor_user_id", sa.String(length=36), nullable=True),
        sa.Column("action", sa.String(length=160), nullable=False),
        sa.Column("object_type", sa.String(length=64), nullable=True),
        sa.Column("object_id", sa.String(length=36), nullable=True),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"], ["workbenches.id"], name="audit_logs_workbench_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name="audit_logs_actor_user_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="audit_logs_pkey"),
    )
    op.create_index("ix_audit_logs_workbench_id", "audit_logs", ["workbench_id"])
    op.create_index("ix_audit_logs_actor_user_id", "audit_logs", ["actor_user_id"])
    op.create_index(
        "ix_audit_logs_workbench_created",
        "audit_logs",
        ["workbench_id", "created_at"],
    )
    op.create_index(
        "ix_audit_logs_action_created", "audit_logs", ["action", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_audit_logs_action_created", table_name="audit_logs")
    op.drop_index("ix_audit_logs_workbench_created", table_name="audit_logs")
    op.drop_index("ix_audit_logs_actor_user_id", table_name="audit_logs")
    op.drop_index("ix_audit_logs_workbench_id", table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_index("ix_workbench_members_user_id", table_name="workbench_members")
    op.drop_index("ix_workbench_members_workbench_id", table_name="workbench_members")
    op.drop_table("workbench_members")

    op.drop_index("ix_auth_sessions_expires_at", table_name="auth_sessions")
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")

    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")