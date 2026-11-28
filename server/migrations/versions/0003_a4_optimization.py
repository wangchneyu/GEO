"""A4：新增 7 张优化表（brand_facts / diagnoses / diagnosis_suggestions /
suggestion_evidence / drafts / draft_claims / publications）。

Revision ID: 0003_a4_optimization
Revises: 0002_a2_jobs
Create Date: 2026-11-18

契约锚点：docs/contracts/01-db-schema.md §2「A4 增量表」。
- 只新增表/索引/唯一约束/外键，不改 A2 的 12 张表；不填历史数据。
- 空库与当前旧库都可直接 `alembic upgrade head`。
- `publications` 含 A4b 复测幂等用的 `retest_run_id` / `retest_job_id`（可空；
  monitor_run 的 run_id == job_id，两列值相同）。
- 服务层不变量（至少 1 条 evidence、证据只取 citation）由 `services/diagnosis.py` 保证。
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_a4_optimization"
down_revision: Union[str, None] = "0002_a2_jobs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "brand_facts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("fact_type", sa.String(length=24), nullable=False),
        sa.Column("source_document_id", sa.String(length=36), nullable=True),
        sa.Column("source_chunk_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"], ["workbenches.id"], name="brand_facts_workbench_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["source_document_id"],
            ["documents.id"],
            name="brand_facts_source_document_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["source_chunk_id"], ["chunks.id"], name="brand_facts_source_chunk_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="brand_facts_pkey"),
        sa.UniqueConstraint(
            "workbench_id",
            "source_chunk_id",
            "text",
            name="uq_brand_fact_workbench_chunk_text",
        ),
    )
    op.create_index("ix_brand_facts_workbench_id", "brand_facts", ["workbench_id"])
    op.create_index(
        "ix_brand_facts_workbench_status", "brand_facts", ["workbench_id", "status"]
    )

    op.create_table(
        "diagnoses",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("baseline_run_id", sa.String(length=36), nullable=True),
        sa.Column("current_run_id", sa.String(length=36), nullable=False),
        sa.Column("weakest_stage", sa.String(length=24), nullable=False),
        sa.Column("conclusion", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["baseline_run_id"],
            ["monitoring_runs.id"],
            name="diagnoses_baseline_run_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["current_run_id"],
            ["monitoring_runs.id"],
            name="diagnoses_current_run_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["workbench_id"], ["workbenches.id"], name="diagnoses_workbench_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="diagnoses_pkey"),
    )
    op.create_index("ix_diagnoses_workbench_id", "diagnoses", ["workbench_id"])
    op.create_index(
        "ix_diagnoses_workbench_created",
        "diagnoses",
        ["workbench_id", sa.text("created_at DESC")],
    )

    op.create_table(
        "diagnosis_suggestions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("diagnosis_id", sa.String(length=36), nullable=False),
        sa.Column("question_id", sa.String(length=36), nullable=False),
        sa.Column("gap_type", sa.String(length=32), nullable=False),
        sa.Column("execution_mode", sa.String(length=16), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("expected_gain", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["diagnosis_id"],
            ["diagnoses.id"],
            name="diagnosis_suggestions_diagnosis_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["questions.id"],
            name="diagnosis_suggestions_question_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="diagnosis_suggestions_pkey"),
    )
    op.create_index(
        "ix_diagnosis_suggestions_diagnosis_id",
        "diagnosis_suggestions",
        ["diagnosis_id"],
    )

    op.create_table(
        "suggestion_evidence",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("suggestion_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_id", sa.String(length=36), nullable=False),
        sa.Column("brand_name", sa.String(length=120), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("evidence_type", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(
            ["suggestion_id"],
            ["diagnosis_suggestions.id"],
            name="suggestion_evidence_suggestion_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshots.id"],
            name="suggestion_evidence_snapshot_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"], ["chunks.id"], name="suggestion_evidence_chunk_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="suggestion_evidence_pkey"),
    )
    op.create_index(
        "ix_suggestion_evidence_suggestion_id",
        "suggestion_evidence",
        ["suggestion_id"],
    )

    op.create_table(
        "drafts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("question_id", sa.String(length=36), nullable=False),
        sa.Column("diagnosis_id", sa.String(length=36), nullable=True),
        sa.Column("draft_type", sa.String(length=24), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body_markdown", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("usage", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"], ["workbenches.id"], name="drafts_workbench_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["question_id"], ["questions.id"], name="drafts_question_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["diagnosis_id"], ["diagnoses.id"], name="drafts_diagnosis_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="drafts_pkey"),
    )
    op.create_index("ix_drafts_workbench_id", "drafts", ["workbench_id"])

    op.create_table(
        "draft_claims",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("draft_id", sa.String(length=36), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("sentence", sa.Text(), nullable=False),
        sa.Column("fact_id", sa.String(length=36), nullable=True),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["draft_id"], ["drafts.id"], name="draft_claims_draft_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["fact_id"], ["brand_facts.id"], name="draft_claims_fact_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="draft_claims_pkey"),
    )
    op.create_index("ix_draft_claims_draft_id", "draft_claims", ["draft_id"])

    op.create_table(
        "publications",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("draft_id", sa.String(length=36), nullable=False),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("corpus_version_id", sa.String(length=36), nullable=True),
        sa.Column("document_id", sa.String(length=36), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retest_run_id", sa.String(length=36), nullable=True),
        sa.Column("retest_job_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["workbench_id"], ["workbenches.id"], name="publications_workbench_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"], ["drafts.id"], name="publications_draft_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["corpus_version_id"],
            ["corpus_versions.id"],
            name="publications_corpus_version_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name="publications_document_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["retest_run_id"],
            ["monitoring_runs.id"],
            name="publications_retest_run_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["retest_job_id"], ["jobs.id"], name="publications_retest_job_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="publications_pkey"),
        sa.UniqueConstraint(
            "draft_id", "channel", name="uq_publication_draft_channel"
        ),
    )
    op.create_index(
        "ix_publications_workbench_id", "publications", ["workbench_id"]
    )


def downgrade() -> None:
    op.drop_table("publications")
    op.drop_table("draft_claims")
    op.drop_table("drafts")
    op.drop_table("suggestion_evidence")
    op.drop_table("diagnosis_suggestions")
    op.drop_table("diagnoses")
    op.drop_table("brand_facts")