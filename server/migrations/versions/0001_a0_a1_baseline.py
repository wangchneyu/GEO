"""A0/A1 baseline：显式创建 12 张现有表（不含 jobs / job_events）。

Revision ID: 0001_a0_a1_baseline
Revises:
Create Date: 2026-11-18

说明（契约 01 §4）：
- 本基线按 A0/A1 **实际物理表**建立，唯一约束/索引与既有开发库一致。
- `recommendations` 的历史 CHECK/UNIQUE 约束**故意不在本基线补齐**：旧库有 168 条
  重复品牌与 46 条 rank<1 历史行，补约束会让 stamp 后的 upgrade 失败；新库同样
  依赖 `models.py` 的 ORM guard 与读路径过滤，等历史数据清理后再单独迁移。
- A0/A1 的 JSON 列在 PostgreSQL 中实际为 `json`（契约 01 §4）。
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001_a0_a1_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "workbenches",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="workbenches_pkey"),
    )
    op.create_index("ix_workbenches_name", "workbenches", ["name"], unique=True)

    op.create_table(
        "brands",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("is_self", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"], ["workbenches.id"], name="brands_workbench_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="brands_pkey"),
        sa.UniqueConstraint(
            "workbench_id", "name", name="uq_brand_workbench_name"
        ),
    )
    op.create_index("ix_brands_workbench_id", "brands", ["workbench_id"])

    op.create_table(
        "corpus_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("parent_id", sa.String(length=36), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["corpus_versions.id"],
            name="corpus_versions_parent_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["workbench_id"],
            ["workbenches.id"],
            name="corpus_versions_workbench_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="corpus_versions_pkey"),
    )
    op.create_index(
        "ix_corpus_versions_workbench_id", "corpus_versions", ["workbench_id"]
    )

    op.create_table(
        "documents",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("authority", sa.Float(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id"], ["corpus_versions.id"], name="documents_version_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="documents_pkey"),
    )
    op.create_index("ix_documents_version_id", "documents", ["version_id"])

    op.create_table(
        "chunks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("structure", sa.Float(), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name="chunks_document_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="chunks_pkey"),
    )
    op.create_index("ix_chunks_document_id", "chunks", ["document_id"])

    op.create_table(
        "questions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workbench_id"],
            ["workbenches.id"],
            name="questions_workbench_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="questions_pkey"),
    )
    op.create_index("ix_questions_workbench_id", "questions", ["workbench_id"])

    op.create_table(
        "monitoring_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workbench_id", sa.String(length=36), nullable=False),
        sa.Column("corpus_version_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("total_samples", sa.Integer(), nullable=False),
        sa.Column("completed_samples", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["corpus_version_id"],
            ["corpus_versions.id"],
            name="monitoring_runs_corpus_version_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["workbench_id"],
            ["workbenches.id"],
            name="monitoring_runs_workbench_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="monitoring_runs_pkey"),
    )
    op.create_index(
        "ix_monitoring_runs_corpus_version_id",
        "monitoring_runs",
        ["corpus_version_id"],
    )
    op.create_index("ix_monitoring_runs_status", "monitoring_runs", ["status"])
    op.create_index(
        "ix_monitoring_runs_workbench_id", "monitoring_runs", ["workbench_id"]
    )

    op.create_table(
        "snapshots",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("question_id", sa.String(length=36), nullable=False),
        sa.Column("engine", sa.String(length=32), nullable=False),
        sa.Column("terminal", sa.String(length=8), nullable=False),
        sa.Column("sample_index", sa.Integer(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("structured_output", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["question_id"], ["questions.id"], name="snapshots_question_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["monitoring_runs.id"], name="snapshots_run_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="snapshots_pkey"),
        sa.UniqueConstraint(
            "run_id",
            "question_id",
            "engine",
            "terminal",
            "sample_index",
            name="uq_snapshot_slot",
        ),
    )
    op.create_index("ix_snapshots_question_id", "snapshots", ["question_id"])
    op.create_index("ix_snapshots_run_id", "snapshots", ["run_id"])

    # 历史偏差：不补 CHECK(rank>=1) / UNIQUE(snapshot_id, rank|brand_name)，
    # 见文件头与契约 01 §4。
    op.create_table(
        "recommendations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("brand_name", sa.String(length=120), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("cited", sa.Boolean(), nullable=False),
        sa.Column("sentiment", sa.String(length=16), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshots.id"],
            name="recommendations_snapshot_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="recommendations_pkey"),
    )
    op.create_index(
        "ix_recommendations_snapshot_id", "recommendations", ["snapshot_id"]
    )

    op.create_table(
        "citations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_id", sa.String(length=36), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["chunk_id"], ["chunks.id"], name="citations_chunk_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name="citations_document_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"], ["snapshots.id"], name="citations_snapshot_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="citations_pkey"),
    )
    op.create_index("ix_citations_snapshot_id", "citations", ["snapshot_id"])

    op.create_table(
        "retrieval_traces",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_id", sa.String(length=36), nullable=False),
        sa.Column("relevance", sa.Float(), nullable=False),
        sa.Column("authority", sa.Float(), nullable=False),
        sa.Column("freshness", sa.Float(), nullable=False),
        sa.Column("structure", sa.Float(), nullable=False),
        sa.Column("selected", sa.Boolean(), nullable=False),
        sa.Column("cited", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["chunk_id"], ["chunks.id"], name="retrieval_traces_chunk_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshots.id"],
            name="retrieval_traces_snapshot_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="retrieval_traces_pkey"),
    )
    op.create_index(
        "ix_retrieval_traces_chunk_id", "retrieval_traces", ["chunk_id"]
    )
    op.create_index(
        "ix_retrieval_traces_snapshot_id", "retrieval_traces", ["snapshot_id"]
    )

    op.create_table(
        "metric_results",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("brand_name", sa.String(length=120), nullable=False),
        sa.Column("dimension", sa.String(length=40), nullable=False),
        sa.Column("metric_name", sa.String(length=60), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("ci_low", sa.Float(), nullable=False),
        sa.Column("ci_high", sa.Float(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"], ["monitoring_runs.id"], name="metric_results_run_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="metric_results_pkey"),
        sa.UniqueConstraint(
            "run_id",
            "brand_name",
            "dimension",
            "metric_name",
            name="uq_metric_result",
        ),
    )
    op.create_index("ix_metric_results_run_id", "metric_results", ["run_id"])


def downgrade() -> None:
    op.drop_table("metric_results")
    op.drop_table("retrieval_traces")
    op.drop_table("citations")
    op.drop_table("recommendations")
    op.drop_table("snapshots")
    op.drop_table("monitoring_runs")
    op.drop_table("questions")
    op.drop_table("chunks")
    op.drop_table("documents")
    op.drop_table("corpus_versions")
    op.drop_table("brands")
    op.drop_table("workbenches")