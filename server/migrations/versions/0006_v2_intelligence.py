"""V2：新增 hallucination_alerts / drift_checks。

Revision ID: 0006_v2_intelligence
Revises: 0005_a7_agent
Create Date: 2026-11-24

契约锚点：docs/contracts/01-db-schema.md §2C。
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_v2_intelligence"
down_revision: Union[str, None] = "0005_a7_agent"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hallucination_alerts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("question_id", sa.String(length=36), nullable=False),
        sa.Column("fact_id", sa.String(length=36), nullable=True),
        sa.Column("engine", sa.String(length=32), nullable=False),
        sa.Column("terminal", sa.String(length=8), nullable=False),
        sa.Column("alert_type", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("sentence_hash", sa.String(length=64), nullable=False),
        sa.Column("answer_sentence", sa.Text(), nullable=False),
        sa.Column("expected_fact", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("correction_draft_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"],
            ["workbenches.id"],
            name="hallucination_alerts_workbench_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["monitoring_runs.id"],
            name="hallucination_alerts_run_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshots.id"],
            name="hallucination_alerts_snapshot_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["questions.id"],
            name="hallucination_alerts_question_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["fact_id"],
            ["brand_facts.id"],
            name="hallucination_alerts_fact_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["correction_draft_id"],
            ["drafts.id"],
            name="hallucination_alerts_correction_draft_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="hallucination_alerts_pkey"),
        sa.UniqueConstraint(
            "snapshot_id",
            "sentence_hash",
            "alert_type",
            name="uq_hallucination_snapshot_sentence",
        ),
    )
    op.create_index(
        "ix_hallucination_alerts_workbench_id",
        "hallucination_alerts",
        ["workbench_id"],
    )
    op.create_index(
        "ix_hallucination_alerts_run_id",
        "hallucination_alerts",
        ["run_id"],
    )
    op.create_index(
        "ix_hallucination_alerts_snapshot_id",
        "hallucination_alerts",
        ["snapshot_id"],
    )
    op.create_index(
        "ix_hallucination_alerts_wb_status",
        "hallucination_alerts",
        ["workbench_id", "status", "created_at"],
    )

    op.create_table(
        "drift_checks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("baseline_run_id", sa.String(length=36), nullable=True),
        sa.Column("current_run_id", sa.String(length=36), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("max_visibility_drop", sa.Float(), nullable=False),
        sa.Column("citation_domain_shift", sa.Float(), nullable=False),
        sa.Column("engine_deltas", sa.JSON(), nullable=False),
        sa.Column("alerts", sa.JSON(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"],
            ["workbenches.id"],
            name="drift_checks_workbench_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["baseline_run_id"],
            ["monitoring_runs.id"],
            name="drift_checks_baseline_run_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["current_run_id"],
            ["monitoring_runs.id"],
            name="drift_checks_current_run_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="drift_checks_pkey"),
    )
    op.create_index(
        "ix_drift_checks_workbench_id", "drift_checks", ["workbench_id"]
    )
    op.create_index(
        "ix_drift_checks_wb_created",
        "drift_checks",
        ["workbench_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_drift_checks_wb_created", table_name="drift_checks")
    op.drop_index("ix_drift_checks_workbench_id", table_name="drift_checks")
    op.drop_table("drift_checks")

    op.drop_index(
        "ix_hallucination_alerts_wb_status", table_name="hallucination_alerts"
    )
    op.drop_index(
        "ix_hallucination_alerts_snapshot_id", table_name="hallucination_alerts"
    )
    op.drop_index(
        "ix_hallucination_alerts_run_id", table_name="hallucination_alerts"
    )
    op.drop_index(
        "ix_hallucination_alerts_workbench_id", table_name="hallucination_alerts"
    )
    op.drop_table("hallucination_alerts")
