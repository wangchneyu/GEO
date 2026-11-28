from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, validates

from .db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Workbench(Base):
    __tablename__ = "workbenches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Brand(Base):
    __tablename__ = "brands"
    __table_args__ = (
        UniqueConstraint("workbench_id", "name", name="uq_brand_workbench_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(ForeignKey("workbenches.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_self: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CorpusVersion(Base):
    __tablename__ = "corpus_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(ForeignKey("workbenches.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("corpus_versions.id"), nullable=True
    )
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    version_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_versions.id"), index=True
    )
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(32))
    authority: Mapped[float] = mapped_column(Float)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    text: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0)
    structure: Mapped[float] = mapped_column(Float, default=0.5)
    embedding: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        UniqueConstraint("workbench_id", "text", name="uq_question_workbench_text"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(ForeignKey("workbenches.id"), index=True)
    text: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(String(32))
    is_benchmark: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class MonitoringRun(Base):
    __tablename__ = "monitoring_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(ForeignKey("workbenches.id"), index=True)
    corpus_version_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_versions.id"), index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    total_samples: Mapped[int] = mapped_column(Integer, default=0)
    completed_samples: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Snapshot(Base):
    __tablename__ = "snapshots"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "question_id",
            "engine",
            "terminal",
            "sample_index",
            name="uq_snapshot_slot",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("monitoring_runs.id"), index=True
    )
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id"), index=True)
    engine: Mapped[str] = mapped_column(String(32))
    terminal: Mapped[str] = mapped_column(String(8))
    sample_index: Mapped[int] = mapped_column(Integer, default=0)
    answer: Mapped[str] = mapped_column(Text)
    structured_output: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Recommendation(Base):
    __tablename__ = "recommendations"
    __table_args__ = (
        CheckConstraint("rank >= 1", name="ck_recommendation_rank_positive"),
        UniqueConstraint(
            "snapshot_id", "brand_name", name="uq_recommendation_snapshot_brand"
        ),
        UniqueConstraint(
            "snapshot_id", "rank", name="uq_recommendation_snapshot_rank"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("snapshots.id"), index=True
    )
    brand_name: Mapped[str] = mapped_column(String(120))
    rank: Mapped[int] = mapped_column(Integer)
    cited: Mapped[bool] = mapped_column(Boolean, default=False)
    sentiment: Mapped[str] = mapped_column(String(16), default="neutral")

    @validates("rank")
    def _validate_rank(self, _key: str, value: int) -> int:
        if value < 1:
            raise ValueError("recommendation rank must be >= 1")
        return value


class Citation(Base):
    __tablename__ = "citations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("snapshots.id"), index=True
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"))
    chunk_id: Mapped[str] = mapped_column(ForeignKey("chunks.id"))
    quote: Mapped[str] = mapped_column(Text)


class RetrievalTrace(Base):
    __tablename__ = "retrieval_traces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("snapshots.id"), index=True
    )
    chunk_id: Mapped[str] = mapped_column(ForeignKey("chunks.id"), index=True)
    relevance: Mapped[float] = mapped_column(Float)
    authority: Mapped[float] = mapped_column(Float)
    freshness: Mapped[float] = mapped_column(Float)
    structure: Mapped[float] = mapped_column(Float)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    cited: Mapped[bool] = mapped_column(Boolean, default=False)


class MetricResult(Base):
    __tablename__ = "metric_results"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "brand_name",
            "dimension",
            "metric_name",
            name="uq_metric_result",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("monitoring_runs.id"), index=True
    )
    brand_name: Mapped[str] = mapped_column(String(120))
    dimension: Mapped[str] = mapped_column(String(40), default="all")
    metric_name: Mapped[str] = mapped_column(String(60))
    value: Mapped[float] = mapped_column(Float)
    ci_low: Mapped[float] = mapped_column(Float)
    ci_high: Mapped[float] = mapped_column(Float)
    sample_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Job(Base):
    """长任务状态机（契约 06）。monitor_run 的 job.id 与 monitoring_runs.id 相同。"""

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint(
            "workbench_id",
            "idempotency_key",
            name="uq_job_workbench_idempotency",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    type: Mapped[str] = mapped_column(String(32), default="monitor_run")
    workbench_id: Mapped[str] = mapped_column(ForeignKey("workbenches.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    completed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


class JobEvent(Base):
    __tablename__ = "job_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str] = mapped_column(String(20))
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---------------------------------------------------------------------------
# A4：诊断 / 品牌事实 / 循证写作 / 发稿（迁移 0003_a4_optimization）
# ---------------------------------------------------------------------------


class BrandFact(Base):
    """品牌事实库；事实文本非空，demo 事实均指向 owned chunk。"""

    __tablename__ = "brand_facts"
    __table_args__ = (
        UniqueConstraint(
            "workbench_id",
            "source_chunk_id",
            "text",
            name="uq_brand_fact_workbench_chunk_text",
        ),
        Index("ix_brand_facts_workbench_status", "workbench_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    fact_type: Mapped[str] = mapped_column(String(24), default="product")
    source_document_id: Mapped[str | None] = mapped_column(
        ForeignKey("documents.id"), nullable=True
    )
    source_chunk_id: Mapped[str | None] = mapped_column(
        ForeignKey("chunks.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Diagnosis(Base):
    """一次监测 run 的漏斗诊断；同一 run 可多次诊断，不覆盖旧记录。"""

    __tablename__ = "diagnoses"
    __table_args__ = (
        Index(
            "ix_diagnoses_workbench_created",
            "workbench_id",
            text("created_at DESC"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    baseline_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("monitoring_runs.id"), nullable=True
    )
    current_run_id: Mapped[str] = mapped_column(ForeignKey("monitoring_runs.id"))
    weakest_stage: Mapped[str] = mapped_column(String(24))
    conclusion: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DiagnosisSuggestion(Base):
    """诊断建议；服务层保证每条建议至少 1 条 evidence 才落库。"""

    __tablename__ = "diagnosis_suggestions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    diagnosis_id: Mapped[str] = mapped_column(
        ForeignKey("diagnoses.id"), index=True
    )
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id"))
    gap_type: Mapped[str] = mapped_column(String(32))
    execution_mode: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text)
    expected_gain: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SuggestionEvidence(Base):
    """建议证据：chunk_id/quote 只能来自 citation，禁止用 retrieval_traces 凑数。"""

    __tablename__ = "suggestion_evidence"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    suggestion_id: Mapped[str] = mapped_column(
        ForeignKey("diagnosis_suggestions.id"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("snapshots.id"))
    chunk_id: Mapped[str] = mapped_column(ForeignKey("chunks.id"))
    brand_name: Mapped[str] = mapped_column(String(120))
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote: Mapped[str] = mapped_column(Text)
    evidence_type: Mapped[str] = mapped_column(String(32))


class Draft(Base):
    """循证草稿（A4b 写入）；model/usage 保留可复核的生成信息。"""

    __tablename__ = "drafts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id"))
    diagnosis_id: Mapped[str | None] = mapped_column(
        ForeignKey("diagnoses.id"), nullable=True
    )
    draft_type: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(Text, default="")
    body_markdown: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")
    model: Mapped[str] = mapped_column(String(120), default="")
    usage: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class DraftClaim(Base):
    """草稿逐句核验结果（A4b 写入）。"""

    __tablename__ = "draft_claims"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    draft_id: Mapped[str] = mapped_column(ForeignKey("drafts.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    sentence: Mapped[str] = mapped_column(Text)
    fact_id: Mapped[str | None] = mapped_column(
        ForeignKey("brand_facts.id"), nullable=True
    )
    verdict: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class Publication(Base):
    """发布记录；`(draft_id, channel)` 唯一，重复发布返回已有记录（A4b 使用）。"""

    __tablename__ = "publications"
    __table_args__ = (
        UniqueConstraint("draft_id", "channel", name="uq_publication_draft_channel"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    draft_id: Mapped[str] = mapped_column(ForeignKey("drafts.id"))
    channel: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    corpus_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("corpus_versions.id"), nullable=True
    )
    document_id: Mapped[str | None] = mapped_column(
        ForeignKey("documents.id"), nullable=True
    )
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retest_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("monitoring_runs.id"), nullable=True
    )
    retest_job_id: Mapped[str | None] = mapped_column(
        ForeignKey("jobs.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


# ---------------------------------------------------------------------------
# A5：登录 / 工作台成员 / 审计（迁移 0004_a5_auth）
# ---------------------------------------------------------------------------


class User(Base):
    """平台用户；密码只存 PBKDF2 编码串，邮箱应用层小写规范化。"""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(String(128))
    is_system_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AuthSession(Base):
    """登录会话；库中只存 token 的 SHA-256 hex。"""

    __tablename__ = "auth_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class WorkbenchMember(Base):
    """工作台成员与角色；系统管理员不依赖本表。"""

    __tablename__ = "workbench_members"
    __table_args__ = (
        UniqueConstraint("workbench_id", "user_id", name="uq_workbench_member"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuditLog(Base):
    """审计日志；detail 只放必要字段，禁止密码/token/cookie/密钥。"""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_workbench_created", "workbench_id", "created_at"),
        Index("ix_audit_logs_action_created", "action", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str | None] = mapped_column(
        ForeignKey("workbenches.id"), nullable=True, index=True
    )
    actor_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(160))
    object_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    object_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    result: Mapped[str] = mapped_column(String(16))
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---------------------------------------------------------------------------
# A7：Agent 会话 / 步骤 / 记忆（迁移 0005_a7_agent）
# ---------------------------------------------------------------------------


class AgentSession(Base):
    """一次 Agent 任务；工具按 user_id 的权限执行。"""

    __tablename__ = "agent_sessions"
    __table_args__ = (
        Index("ix_agent_sessions_workbench_created", "workbench_id", "created_at"),
        Index("ix_agent_sessions_user_created", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    goal: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(String(24))
    plan: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24))
    pending_step_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AgentStep(Base):
    """会话步骤：可回放；input/output 不含密码/token/cookie/密钥。"""

    __tablename__ = "agent_steps"
    __table_args__ = (
        UniqueConstraint("session_id", "seq", name="uq_agent_step_seq"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("agent_sessions.id"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)
    tool: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(24))
    requires_confirmation: Mapped[bool] = mapped_column(Boolean, default=False)
    input: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    output: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    observation: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AgentMemory(Base):
    """长期记忆；数字只能来自工具输出或落库数据。"""

    __tablename__ = "agent_memories"
    __table_args__ = (
        Index(
            "ix_agent_memories_workbench_type_created",
            "workbench_id",
            "memory_type",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    memory_type: Mapped[str] = mapped_column(String(24))
    content: Mapped[dict] = mapped_column(JSON)
    source_session_id: Mapped[str | None] = mapped_column(
        ForeignKey("agent_sessions.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---------------------------------------------------------------------------
# V2：AI 幻觉告警 / 算法漂移巡检（迁移 0006_v2_intelligence）
# ---------------------------------------------------------------------------


class HallucinationAlert(Base):
    """AI 回答与品牌事实库（Ground Truth）冲突告警。"""

    __tablename__ = "hallucination_alerts"
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "sentence_hash",
            "alert_type",
            name="uq_hallucination_snapshot_sentence",
        ),
        Index(
            "ix_hallucination_alerts_wb_status",
            "workbench_id",
            "status",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    run_id: Mapped[str] = mapped_column(ForeignKey("monitoring_runs.id"), index=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("snapshots.id"), index=True)
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id"))
    fact_id: Mapped[str | None] = mapped_column(
        ForeignKey("brand_facts.id"), nullable=True
    )
    engine: Mapped[str] = mapped_column(String(32))
    terminal: Mapped[str] = mapped_column(String(8))
    alert_type: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(16), default="medium")
    sentence_hash: Mapped[str] = mapped_column(String(64))
    answer_sentence: Mapped[str] = mapped_column(Text)
    expected_fact: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open")
    correction_draft_id: Mapped[str | None] = mapped_column(
        ForeignKey("drafts.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class DriftCheck(Base):
    """算法漂移与 Benchmark 回归巡检记录。"""

    __tablename__ = "drift_checks"
    __table_args__ = (
        Index("ix_drift_checks_wb_created", "workbench_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    baseline_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("monitoring_runs.id"), nullable=True
    )
    current_run_id: Mapped[str] = mapped_column(ForeignKey("monitoring_runs.id"))
    severity: Mapped[str] = mapped_column(String(16), default="normal")
    max_visibility_drop: Mapped[float] = mapped_column(Float, default=0.0)
    citation_domain_shift: Mapped[float] = mapped_column(Float, default=0.0)
    engine_deltas: Mapped[dict] = mapped_column(JSON, default=dict)
    alerts: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class BenchmarkSchedule(Base):
    __tablename__ = "benchmark_schedules"
    __table_args__ = (
        UniqueConstraint("workbench_id", name="uq_benchmark_schedule_workbench"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workbench_id: Mapped[str] = mapped_column(
        ForeignKey("workbenches.id"), index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    engines: Mapped[list] = mapped_column(JSON, default=lambda: ["engine_a", "engine_b"])
    terminals: Mapped[list] = mapped_column(JSON, default=lambda: ["web"])
    samples: Mapped[int] = mapped_column(Integer, default=2)
    probe_mode: Mapped[str] = mapped_column(String(32), default="sandbox")
    search_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    max_results: Mapped[int] = mapped_column(Integer, default=6)
    last_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_drift_check_id: Mapped[str | None] = mapped_column(
        ForeignKey("drift_checks.id"), nullable=True
    )
    last_status: Mapped[str] = mapped_column(String(32), default="idle")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# 现有开发库的历史 recommendations 行不满足 CHECK/UNIQUE（契约 01 §4），
# A2 基线未补约束；用 ORM 拦截同一次 flush 内的重复推荐与非法 rank。
@event.listens_for(Session, "before_flush")
def _enforce_recommendation_invariants(
    session: Session, _flush_context, _instances
) -> None:
    brand_keys: set[tuple[str, str]] = set()
    rank_keys: set[tuple[str, int]] = set()
    for obj in list(session.new) + list(session.dirty):
        if not isinstance(obj, Recommendation):
            continue
        if obj.rank is not None and obj.rank < 1:
            raise ValueError("recommendation rank must be >= 1")
        if not obj.snapshot_id:
            continue
        brand_key = (obj.snapshot_id, obj.brand_name)
        rank_key = (obj.snapshot_id, obj.rank)
        if brand_key in brand_keys:
            raise ValueError(
                f"duplicate recommendation brand in snapshot: {obj.brand_name}"
            )
        if rank_key in rank_keys:
            raise ValueError(f"duplicate recommendation rank in snapshot: {obj.rank}")
        brand_keys.add(brand_key)
        rank_keys.add(rank_key)