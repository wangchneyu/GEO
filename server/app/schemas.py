from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class CorpusChunk(BaseModel):
    chunk_id: str
    document_id: str
    text: str
    source_type: str
    authority: float = Field(ge=0, le=1)
    structure: float = Field(default=0.5, ge=0, le=1)
    embedding: list[float] | None = None
    published_at: datetime | None = None
    url: str | None = None
    title: str | None = None


class EngineRequest(BaseModel):
    question: str
    engine_id: str
    terminal: Literal["web", "app"] = "web"
    sample_index: int = 0
    top_k: int = 5
    chunks: list[CorpusChunk] = Field(default_factory=list)
    brand_aliases: dict[str, list[str]] = Field(default_factory=dict)


class RecommendationItem(BaseModel):
    brand: str
    rank: int = Field(ge=1)
    cited: bool = False
    sentiment: Literal["positive", "neutral", "negative"] = "neutral"


class CitationItem(BaseModel):
    document_id: str
    chunk_id: str
    quote: str = Field(min_length=1)
    document_title: str | None = None
    document_url: str | None = None


class TraceItem(BaseModel):
    chunk_id: str
    relevance: float = Field(ge=0, le=1)
    authority: float = Field(ge=0, le=1)
    freshness: float = Field(ge=0, le=1)
    structure: float = Field(ge=0, le=1)
    selected: bool = False
    cited: bool = False
    chunk_text: str | None = None
    document_title: str | None = None
    document_url: str | None = None


class EngineResult(BaseModel):
    answer: str
    recommendations: list[RecommendationItem] = Field(default_factory=list)
    citations: list[CitationItem] = Field(default_factory=list)
    trace: list[TraceItem] = Field(default_factory=list)
    engine_id: str
    engine_model: str
    structured_version: Literal["snapshot.v1"] = "snapshot.v1"


class MetricOut(BaseModel):
    metric_name: str
    value: float
    ci_low: float
    ci_high: float
    sample_count: int


class SkeletonRunOut(BaseModel):
    run_id: str
    snapshot_id: str
    metrics: dict[str, MetricOut]


class SnapshotDetailOut(BaseModel):
    schema_version: Literal["snapshot.v1"] = "snapshot.v1"
    snapshot_id: str
    run_id: str
    question: str
    engine: str
    terminal: str
    sample_index: int
    answer: str
    recommendations: list[RecommendationItem]
    citations: list[CitationItem]
    trace: list[TraceItem]
    engine_model: str
    created_at: datetime


class RunMetricsOut(BaseModel):
    run_id: str
    brand_name: str
    metrics: dict[str, MetricOut]


# ---------------------------------------------------------------------------
# A2：问题集 / 监测 run / 快照列表 / 漏斗 / job
# ---------------------------------------------------------------------------

Intent = Literal["场景词", "对比词", "品牌词", "通用词"]
EngineId = Literal["engine_a", "engine_b", "engine_c", "engine_v"]
Terminal = Literal["web", "app"]
JobStatus = Literal["pending", "running", "succeeded", "failed", "cancelled"]

JOB_STATUSES: tuple[str, ...] = (
    "pending",
    "running",
    "succeeded",
    "failed",
    "cancelled",
)


class WorkbenchOut(BaseModel):
    workbench_id: str
    name: str
    self_brand_name: str | None = None
    question_count: int
    latest_corpus_version_id: str | None = None
    created_at: datetime
    role: str


class WorkbenchListOut(BaseModel):
    total: int
    items: list[WorkbenchOut]


# ---------------------------------------------------------------------------
# A5：登录 / 当前用户 / 审计（契约 02 §3B）
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=200)


class MembershipOut(BaseModel):
    workbench_id: str
    name: str
    role: str


class UserOut(BaseModel):
    user_id: str
    email: str
    display_name: str
    is_system_admin: bool
    memberships: list[MembershipOut]


class LoginOut(BaseModel):
    user: UserOut


class OkOut(BaseModel):
    ok: bool


class AuditLogOut(BaseModel):
    audit_id: str
    workbench_id: str | None = None
    actor_user_id: str | None = None
    actor_email: str | None = None
    action: str
    object_type: str | None = None
    object_id: str | None = None
    result: str
    detail: dict | None = None
    ip: str | None = None
    created_at: datetime


class AuditListOut(BaseModel):
    total: int
    items: list[AuditLogOut]


class QuestionOut(BaseModel):
    question_id: str
    text: str
    intent: str
    is_benchmark: bool = False
    created_at: datetime


class QuestionCreate(BaseModel):
    workbench_id: str
    text: str = Field(min_length=1, max_length=2000)
    intent: Intent


class QuestionImportItem(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    intent: Intent


class QuestionImportRequest(BaseModel):
    workbench_id: str
    questions: list[QuestionImportItem] = Field(min_length=1)


class QuestionImportOut(BaseModel):
    created: int
    skipped: int
    total: int


class QuestionListOut(BaseModel):
    total: int
    items: list[QuestionOut]


class RunCreateRequest(BaseModel):
    workbench_id: str
    corpus_version_id: str | None = None
    question_ids: list[str] | None = None
    engines: list[EngineId] | None = None
    terminals: list[Terminal] | None = None
    samples: int = Field(default=5, ge=1, le=10)
    max_attempts: int = Field(default=3, ge=1, le=5)
    idempotency_key: str | None = Field(default=None, max_length=200)


class RunCreateOut(BaseModel):
    job_id: str
    run_id: str
    status: str
    total_samples: int
    completed_samples: int
    failed_samples: int
    progress: int


class RunSummary(BaseModel):
    run_id: str
    job_id: str | None = None
    workbench_id: str
    corpus_version_id: str
    status: str
    progress: int
    total_samples: int
    completed_samples: int
    failed_samples: int
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RunListOut(BaseModel):
    total: int
    items: list[RunSummary]


class RunDetailOut(BaseModel):
    run_id: str
    job_id: str | None = None
    workbench_id: str
    corpus_version_id: str
    status: str
    progress: int
    total_samples: int
    completed_samples: int
    failed_samples: int
    attempts: int = 0
    max_attempts: int = 0
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    heartbeat_at: datetime | None = None
    engines: list[str] = Field(default_factory=list)
    terminals: list[str] = Field(default_factory=list)
    samples: int = 0
    question_ids: list[str] = Field(default_factory=list)


class SnapshotListItem(BaseModel):
    snapshot_id: str
    question_id: str
    question: str
    engine: str
    terminal: str
    sample_index: int
    answer_excerpt: str
    self_brand_rank: int | None = None
    self_brand_cited: bool = False
    created_at: datetime


class SnapshotListOut(BaseModel):
    total: int
    items: list[SnapshotListItem]


class RunFunnelOut(BaseModel):
    run_id: str
    brand_name: str
    sample_count: int
    candidate_samples: int
    cited_candidate_samples: int
    metrics: dict[str, MetricOut]


class RunTrendPointOut(BaseModel):
    run_id: str
    created_at: datetime
    label: str
    probe_mode: Literal["sandbox", "live_web"] = "sandbox"
    sample_count: int = 0
    visibility_score: float | None = None
    mention_rate: float | None = None
    top1_rate: float | None = None
    top3_rate: float | None = None
    avg_rank: float | None = None
    best_rank: int | None = None


class RunTrendOut(BaseModel):
    workbench_id: str
    brand_name: str
    dimension: str
    days: int
    probe_mode: Literal["all", "sandbox", "live_web"] = "all"
    total_runs: int
    latest_visibility: float | None = None
    visibility_delta: float | None = None
    latest_mention_rate: float | None = None
    latest_avg_rank: float | None = None
    points: list[RunTrendPointOut] = Field(default_factory=list)


class JobOut(BaseModel):
    job_id: str
    type: str
    workbench_id: str
    status: str
    progress: int
    total: int
    completed: int
    failed: int
    attempts: int
    max_attempts: int
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    heartbeat_at: datetime | None = None
    run_id: str | None = None


# ---------------------------------------------------------------------------
# A4a：品牌事实 / 诊断（契约 02 §3A；drafts/publications 由 A4b 追加）
# ---------------------------------------------------------------------------

FactType = Literal["product", "price", "case", "faq", "policy"]
FactStatus = Literal["active", "archived"]
FactImportSource = Literal["owned_documents"]

# 契约 01：唯一约束 (workbench_id, source_chunk_id, text) 落在 btree 上，
# 事实文本按字符数设上限，避免超长文本撑爆索引行（PG 单索引行 ~2704 bytes）。
MAX_FACT_TEXT_CHARS = 800

WeakestStage = Literal["recall", "conversion", "rank", "engine", "unknown"]
GapType = Literal[
    "content_missing", "source_gap", "competitor_pressure", "engine_gap", "technical"
]
ExecutionMode = Literal["platform", "need_info", "outsource"]
SuggestionStatus = Literal["open", "adopted", "done", "ignored"]
EvidenceType = Literal[
    "self_absent", "self_recalled_not_cited", "competitor_cited", "rank_gap"
]

FACT_TYPES: tuple[str, ...] = ("product", "price", "case", "faq", "policy")
FACT_STATUSES: tuple[str, ...] = ("active", "archived")
SUGGESTION_STATUSES: tuple[str, ...] = ("open", "adopted", "done", "ignored")


class BrandFactOut(BaseModel):
    fact_id: str
    text: str
    fact_type: str
    source_document_id: str | None = None
    source_chunk_id: str | None = None
    created_at: datetime


class BrandFactListOut(BaseModel):
    total: int
    items: list[BrandFactOut]


class BrandFactImportItem(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_FACT_TEXT_CHARS)
    fact_type: FactType
    source_chunk_id: str | None = None


class BrandFactImportRequest(BaseModel):
    workbench_id: str
    source: FactImportSource | None = None
    items: list[BrandFactImportItem] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _exactly_one_source(self) -> "BrandFactImportRequest":
        if (self.source is None) == (self.items is None):
            raise ValueError("provide exactly one of source or items")
        return self


class BrandFactImportOut(BaseModel):
    created: int
    skipped: int
    total: int


class DiagnosisCreateRequest(BaseModel):
    workbench_id: str
    baseline_run_id: str | None = None
    current_run_id: str | None = None


class SuggestionEvidenceOut(BaseModel):
    snapshot_id: str
    chunk_id: str
    brand_name: str
    rank: int | None = None
    quote: str
    evidence_type: EvidenceType


class DiagnosisSuggestionOut(BaseModel):
    suggestion_id: str
    question_id: str
    question: str
    gap_type: GapType
    execution_mode: ExecutionMode
    action: str
    rationale: str
    expected_gain: float | None = None
    status: str
    evidence: list[SuggestionEvidenceOut] = Field(default_factory=list)


class DiagnosisOut(BaseModel):
    diagnosis_id: str
    workbench_id: str
    baseline_run_id: str | None = None
    current_run_id: str
    weakest_stage: WeakestStage
    conclusion: str
    status: str
    created_at: datetime
    suggestions: list[DiagnosisSuggestionOut] = Field(default_factory=list)


class DiagnosisSummary(BaseModel):
    diagnosis_id: str
    weakest_stage: str
    current_run_id: str
    created_at: datetime


class DiagnosisListOut(BaseModel):
    total: int
    items: list[DiagnosisSummary]


class SuggestionStatusUpdate(BaseModel):
    status: SuggestionStatus


# ---------------------------------------------------------------------------
# A4b：写作核验 / 发布复测 / 归因（契约 02 §3A）
# ---------------------------------------------------------------------------

DraftType = Literal["hosted_page", "third_party_article", "page_rewrite"]
DraftStatus = Literal["draft", "verified", "rejected", "approved", "published"]
ClaimVerdict = Literal["supported", "unsupported", "forbidden"]
Channel = Literal["hosted_site", "zhihu", "36kr", "sspai", "campus_bbs"]

DRAFT_TYPES: tuple[str, ...] = ("hosted_page", "third_party_article", "page_rewrite")
DRAFT_STATUSES: tuple[str, ...] = (
    "draft",
    "verified",
    "rejected",
    "approved",
    "published",
)
CHANNELS: tuple[str, ...] = ("hosted_site", "zhihu", "36kr", "sspai", "campus_bbs")


class DraftClaimOut(BaseModel):
    position: int
    sentence: str
    fact_id: str | None = None
    verdict: ClaimVerdict
    note: str | None = None


class DraftOut(BaseModel):
    draft_id: str
    workbench_id: str
    question_id: str
    diagnosis_id: str | None = None
    draft_type: str
    title: str
    body_markdown: str
    status: str
    model: str
    usage: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
    claims: list[DraftClaimOut] = Field(default_factory=list)


class DraftListOut(BaseModel):
    total: int
    items: list[DraftOut]


class DraftCreateRequest(BaseModel):
    workbench_id: str
    question_id: str
    diagnosis_id: str | None = None
    draft_type: DraftType


class DraftPatchRequest(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    body_markdown: str | None = Field(default=None, max_length=20000)

    @model_validator(mode="after")
    def _at_least_one(self) -> "DraftPatchRequest":
        if self.title is None and self.body_markdown is None:
            raise ValueError("provide at least one of title or body_markdown")
        return self


class DraftRewriteRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)


class PublicationCreateRequest(BaseModel):
    workbench_id: str
    draft_id: str
    channel: Channel


class PublicationOut(BaseModel):
    publication_id: str
    workbench_id: str
    draft_id: str
    channel: str
    status: str
    corpus_version_id: str | None = None
    document_id: str | None = None
    url: str | None = None
    retest_run_id: str | None = None
    created_at: datetime
    published_at: datetime | None = None


class PublicationListOut(BaseModel):
    total: int
    items: list[PublicationOut]


class RetestOut(BaseModel):
    job_id: str
    run_id: str
    corpus_version_id: str


class ComparisonDeltaOut(BaseModel):
    value: float
    ci_low: float
    ci_high: float
    significant: bool


class ComparisonOut(BaseModel):
    baseline_run_id: str
    retest_run_id: str
    brand_name: str
    before: dict[str, MetricOut]
    after: dict[str, MetricOut]
    delta: dict[str, ComparisonDeltaOut]
    sample_count_before: int
    sample_count_after: int


class AttributionItemOut(BaseModel):
    publication_id: str
    draft_id: str
    channel: str
    question_id: str
    question: str
    citation_count: int
    snapshot_count: int
    quote: str


class AttributionOut(BaseModel):
    run_id: str
    total_citations: int
    attributed_citations: int
    items: list[AttributionItemOut] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# A4c：托管站 / 改造包（契约 02 §3A A4-exec）
# ---------------------------------------------------------------------------


class HostedSitePageOut(BaseModel):
    publication_id: str
    draft_id: str
    title: str
    slug: str
    url: str | None = None
    published_at: datetime | None = None


class HostedSiteMissingOut(BaseModel):
    publication_id: str
    draft_id: str | None = None
    reason: str


class HostedSiteOut(BaseModel):
    workbench_id: str
    built_at: datetime | None = None
    page_count: int = 0
    files: list[str] = Field(default_factory=list)
    pages: list[HostedSitePageOut] = Field(default_factory=list)
    missing: list[HostedSiteMissingOut] = Field(default_factory=list)

# ---------------------------------------------------------------------------
# A7：GEO Agent（契约 02 §3C）
# ---------------------------------------------------------------------------

AgentIntent = Literal["auto", "full", "diagnose", "write", "publish", "retest"]
AgentSessionStatus = Literal[
    "running", "waiting_confirmation", "completed", "failed", "cancelled"
]
AgentStepStatus = Literal[
    "success", "denied", "error", "waiting_confirmation", "skipped", "cancelled"
]

AGENT_INTENTS: tuple[str, ...] = (
    "auto",
    "full",
    "diagnose",
    "write",
    "publish",
    "retest",
)
AGENT_SESSION_STATUSES: tuple[str, ...] = (
    "running",
    "waiting_confirmation",
    "completed",
    "failed",
    "cancelled",
)
AGENT_STEP_STATUSES: tuple[str, ...] = (
    "success",
    "denied",
    "error",
    "waiting_confirmation",
    "skipped",
    "cancelled",
)
AGENT_CONFIRM_TOOLS: frozenset[str] = frozenset(
    {"start_monitor_run", "publish_draft", "start_retest"}
)


class AgentSessionCreateRequest(BaseModel):
    workbench_id: str
    goal: str = Field(min_length=1, max_length=2000)
    intent: AgentIntent = "auto"
    question_id: str | None = None
    draft_id: str | None = None
    publication_id: str | None = None
    channel: Channel | None = None


class AgentMessageRequest(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=2000)


class AgentPlanItemOut(BaseModel):
    seq: int
    tool: str
    title: str
    requires_confirmation: bool


class AgentStepOut(BaseModel):
    step_id: str
    seq: int
    tool: str
    title: str
    status: AgentStepStatus
    requires_confirmation: bool
    input: dict | None = None
    output: dict | None = None
    observation: str | None = None
    decision: str | None = None
    created_at: datetime
    finished_at: datetime | None = None


class AgentSessionOut(BaseModel):
    session_id: str
    workbench_id: str
    goal: str
    intent: str
    status: AgentSessionStatus
    summary: str | None = None
    pending_step_id: str | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    plan: list[AgentPlanItemOut] = Field(default_factory=list)
    steps: list[AgentStepOut] = Field(default_factory=list)


class AgentSessionSummary(BaseModel):
    session_id: str
    workbench_id: str
    goal: str
    intent: str
    status: str
    summary: str | None = None
    created_at: datetime
    updated_at: datetime


class AgentSessionListOut(BaseModel):
    total: int
    items: list[AgentSessionSummary] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# A1 / A1-1 / A11：自动归类、类目排行榜与真实引擎人工导入（契约 02 §3D）
# ---------------------------------------------------------------------------


class ClassificationOverrides(BaseModel):
    brand_name: str | None = None
    primary_category: str | None = None
    secondary_category: str | None = None
    target_users: str | None = None
    competitors: list[dict] | None = None
    questions: list[dict] | None = None


class SiteClassificationRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    workbench_id: str | None = None
    overrides: ClassificationOverrides | None = None


class ClassificationEvidenceOut(BaseModel):
    document_url: str
    title: str
    quote: str


class CategoryInfoOut(BaseModel):
    primary: str
    secondary: str
    label: str
    confidence: float
    is_regulated: bool
    evidence: list[ClassificationEvidenceOut] = Field(default_factory=list)


class ProductProfileOut(BaseModel):
    brand_name: str
    aliases: list[str] = Field(default_factory=list)
    product_type: str
    target_users: str
    core_features: list[str] = Field(default_factory=list)
    selling_points: list[str] = Field(default_factory=list)


class CompetitorClassificationOut(BaseModel):
    brand_name: str
    relation: str
    url: str
    authority: float
    evidence_quote: str


class SiteClassificationOut(BaseModel):
    url: str
    workbench_id: str
    corpus_version_id: str
    profile: ProductProfileOut
    category: CategoryInfoOut
    competitors: list[CompetitorClassificationOut] = Field(default_factory=list)
    question_groups: dict[str, list[str]] = Field(default_factory=dict)
    total_questions: int
    editable_fields: list[str] = Field(default_factory=list)
    modified: bool = False
    taxonomy: dict[str, list[str]] = Field(default_factory=dict)


class CategoryLeaderboardItemOut(BaseModel):
    rank: int
    brand_name: str
    site_url: str
    is_self: bool
    relation: str
    visibility_score: float
    mention_rate: float
    top1_rate: float
    top3_rate: float
    avg_rank: float | None = None
    cited_count: int
    top_source_types: list[str] = Field(default_factory=list)
    diagnosis_entry: str


class CategoryLeaderboardOut(BaseModel):
    category: str
    primary_category: str
    secondary_category: str
    workbench_id: str
    run_id: str
    sample_count: int
    question_count: int
    items: list[CategoryLeaderboardItemOut] = Field(default_factory=list)


class ManualImportCitationIn(BaseModel):
    url: str | None = None
    title: str | None = None
    quote: str | None = None


class ManualImportRequest(BaseModel):
    workbench_id: str
    question_id: str
    engine: EngineId = "engine_a"
    terminal: Terminal = "web"
    provider_name: str = Field(default="manual-import", min_length=1, max_length=120)
    answer: str = Field(min_length=1, max_length=20000)
    citations: list[ManualImportCitationIn] = Field(default_factory=list)


class ManualImportOut(BaseModel):
    run_id: str
    snapshot_id: str
    engine: str
    terminal: str
    engine_model: str
    recommendations: list[RecommendationItem] = Field(default_factory=list)
    metrics: dict[str, MetricOut] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# V2：平台认知镜像 / 竞品信源缺口 / AI 幻觉纠偏 / 算法漂移 / 效果库
# ---------------------------------------------------------------------------


class SourceTypeShareOut(BaseModel):
    source_type: str
    count: int
    share: float


class EngineSourceProfileOut(BaseModel):
    engine: str
    engine_role: str
    citation_count: int
    self_citation_count: int
    avg_authority: float
    avg_structure: float
    avg_freshness_days: float | None = None
    source_shares: list[SourceTypeShareOut] = Field(default_factory=list)
    top_domains: list[dict] = Field(default_factory=list)
    recommended_channel: str
    preferred_format: str
    strategy_note: str


class DomainStatOut(BaseModel):
    domain: str
    source_type: str
    citation_count: int
    self_hit_count: int
    avg_authority: float
    engines: list[str] = Field(default_factory=list)


class SourceProfileOut(BaseModel):
    workbench_id: str
    run_id: str
    sample_count: int
    total_citations: int
    engines: list[EngineSourceProfileOut] = Field(default_factory=list)
    domains: list[DomainStatOut] = Field(default_factory=list)


class CitationGapRequest(BaseModel):
    workbench_id: str
    run_id: str | None = None
    question_id: str | None = None


class CompetitorCitationSourceOut(BaseModel):
    snapshot_id: str
    engine: str
    brand_name: str
    rank: int | None = None
    document_title: str | None = None
    document_url: str | None = None
    source_type: str
    quote: str


class CompetitorStrengthOut(BaseModel):
    dimension: str
    evidence_quote: str
    why_ai_cited: str


class ContentGapItemOut(BaseModel):
    gap_dimension: str
    gap_category: Literal["need_brand_fact", "actionable_by_platform"]
    suggested_format: str
    recommended_channel: str
    action_item: str


class QuestionGapAnalysisOut(BaseModel):
    question_id: str
    question: str
    self_best_rank: int | None = None
    top_competitor: str | None = None
    model: str
    competitor_citations: list[CompetitorCitationSourceOut] = Field(
        default_factory=list
    )
    competitor_strengths: list[CompetitorStrengthOut] = Field(default_factory=list)
    content_gaps: list[ContentGapItemOut] = Field(default_factory=list)


class CitationGapReportOut(BaseModel):
    workbench_id: str
    run_id: str
    analyzed_questions: int
    items: list[QuestionGapAnalysisOut] = Field(default_factory=list)


HallucinationAlertType = Literal["contradicted", "outdated", "negative_claim"]
HallucinationSeverity = Literal["high", "medium", "low"]
HallucinationStatus = Literal["open", "drafting", "resolved", "dismissed"]


class HallucinationScanRequest(BaseModel):
    workbench_id: str
    run_id: str | None = None


class HallucinationStatusUpdate(BaseModel):
    status: HallucinationStatus


class HallucinationCorrectionRequest(BaseModel):
    channel: Channel = "hosted_site"


class HallucinationAlertOut(BaseModel):
    alert_id: str
    workbench_id: str
    run_id: str
    snapshot_id: str
    question_id: str
    question: str
    fact_id: str | None = None
    engine: str
    terminal: str
    alert_type: HallucinationAlertType
    severity: HallucinationSeverity
    answer_sentence: str
    expected_fact: str | None = None
    reason: str
    status: HallucinationStatus
    correction_draft_id: str | None = None
    created_at: datetime
    updated_at: datetime


class HallucinationScanOut(BaseModel):
    workbench_id: str
    run_id: str
    scanned_snapshots: int
    created: int
    existing: int
    items: list[HallucinationAlertOut] = Field(default_factory=list)


class HallucinationListOut(BaseModel):
    total: int
    items: list[HallucinationAlertOut] = Field(default_factory=list)


class HallucinationCorrectionOut(BaseModel):
    alert: HallucinationAlertOut
    draft: DraftOut


class DriftCheckRequest(BaseModel):
    workbench_id: str
    baseline_run_id: str | None = None
    current_run_id: str | None = None


class DriftEngineDeltaOut(BaseModel):
    engine: str
    baseline_visibility: float | None = None
    current_visibility: float | None = None
    visibility_delta: float | None = None
    domain_shift_pct: float = 0.0
    status: Literal["normal", "warning", "critical"]


class DriftCheckOut(BaseModel):
    check_id: str
    workbench_id: str
    baseline_run_id: str | None = None
    current_run_id: str
    severity: Literal["normal", "warning", "critical"]
    max_visibility_drop: float
    citation_domain_shift: float
    engine_deltas: list[DriftEngineDeltaOut] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    summary: str
    created_at: datetime


class DriftCheckListOut(BaseModel):
    total: int
    items: list[DriftCheckOut] = Field(default_factory=list)


class EffectRecordOut(BaseModel):
    publication_id: str
    draft_id: str
    channel: str
    question: str
    baseline_run_id: str
    retest_run_id: str
    visibility_before: float
    visibility_after: float
    visibility_delta: float
    significant: bool
    published_at: datetime | None = None


class EffectLibraryOut(BaseModel):
    workbench_id: str
    total_records: int
    significant_wins: int
    avg_visibility_delta: float | None = None
    items: list[EffectRecordOut] = Field(default_factory=list)
    memories: list[dict] = Field(default_factory=list)


class QuestionBenchmarkUpdate(BaseModel):
    is_benchmark: bool


class HallucinationPublishCorrectionRequest(BaseModel):
    channels: list[str] | None = None
    top_n: int = Field(default=3, ge=2, le=3)
    regenerate: bool = False


class HallucinationPublishCorrectionOut(BaseModel):
    alert: HallucinationAlertOut
    draft: DraftOut
    recommended_channels: list[dict] = Field(default_factory=list)
    publications: list[PublicationOut] = Field(default_factory=list)


ProbeMode = Literal["sandbox", "live_web"]
WebSearchProvider = Literal["bocha", "tavily", "serper"]
LiveProbeProvider = Literal["deepseek_web"]


class DriftScheduleOut(BaseModel):
    workbench_id: str
    enabled: bool
    interval_hours: int
    engines: list[str] = Field(default_factory=list)
    terminals: list[str] = Field(default_factory=list)
    samples: int
    probe_mode: ProbeMode = "sandbox"
    search_provider: str | None = None
    max_results: int = 6
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    last_drift_check_id: str | None = None
    last_status: str
    last_error: str | None = None
    updated_at: datetime | None = None


class DriftScheduleUpdate(BaseModel):
    workbench_id: str
    enabled: bool
    interval_hours: int = Field(default=24, ge=1, le=720)
    engines: list[str] = Field(default_factory=lambda: ["engine_a", "engine_b"])
    terminals: list[str] = Field(default_factory=lambda: ["web"])
    samples: int = Field(default=2, ge=1, le=5)
    probe_mode: ProbeMode = "sandbox"
    search_provider: WebSearchProvider | None = None
    max_results: int = Field(default=6, ge=1, le=10)


class BenchmarkRunRequest(BaseModel):
    workbench_id: str
    engines: list[str] | None = None
    terminals: list[str] | None = None
    samples: int | None = Field(default=None, ge=1, le=5)
    probe_mode: ProbeMode | None = None
    search_provider: WebSearchProvider | None = None
    max_results: int | None = Field(default=None, ge=1, le=10)


class BenchmarkRunOut(BaseModel):
    workbench_id: str
    run_id: str
    question_count: int
    used_benchmark_only: bool
    drift_check: DriftCheckOut
    schedule: DriftScheduleOut


class CompetitorBrandInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    aliases: list[str] = Field(default_factory=list)


class WorkbenchQuestionInput(BaseModel):
    text: str = Field(min_length=2, max_length=500)
    intent: Intent = "场景词"
    is_benchmark: bool = True


class WorkbenchCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    self_brand: str = Field(min_length=1, max_length=120)
    self_aliases: list[str] = Field(default_factory=list)
    competitors: list[CompetitorBrandInput] = Field(default_factory=list)
    site_url: str | None = None
    site_content: str | None = None
    questions: list[WorkbenchQuestionInput] = Field(default_factory=list)
    auto_bootstrap: bool = True


class CorpusUrlItemInput(BaseModel):
    url: str | None = None
    source_type: Literal["owned", "competitor", "third_party", "qa", "media"] = "owned"
    authority: float | None = Field(default=None, ge=0.0, le=1.0)
    title: str | None = None
    content: str | None = None


class CorpusUrlIngestRequest(BaseModel):
    workbench_id: str
    version_name: str | None = None
    reason: str | None = None
    items: list[CorpusUrlItemInput] = Field(min_length=1, max_length=20)


class CorpusUrlIngestOut(BaseModel):
    workbench_id: str
    version_id: str
    version_name: str
    documents_added: int
    chunks_created: int
    documents: list[dict] = Field(default_factory=list)


class BrandFactLlmExtractRequest(BaseModel):
    workbench_id: str
    max_chunks: int = Field(default=8, ge=1, le=20)


class BrandFactLlmExtractOut(BaseModel):
    created: int
    skipped: int
    total: int
    model: str


class WebSearchResultOut(BaseModel):
    title: str
    url: str
    domain: str
    snippet: str
    site_name: str | None = None
    published_at: str | None = None


class LiveProbeProviderStatusOut(BaseModel):
    id: str
    label: str
    status: Literal["ready", "needs_config", "planned"]
    configured: bool
    note: str


class LiveProbeStatusOut(BaseModel):
    deepseek_configured: bool
    deepseek_model: str
    web_search_provider: WebSearchProvider
    web_search_configured: bool
    supported_search_providers: list[WebSearchProvider] = Field(default_factory=list)
    providers: list[LiveProbeProviderStatusOut] = Field(default_factory=list)


class LiveProbeRequest(BaseModel):
    workbench_id: str
    question_id: str
    engine: EngineId = "engine_a"
    terminal: Terminal = "web"
    search_provider: WebSearchProvider | None = None
    max_results: int = Field(default=6, ge=1, le=10)


class LiveProbeOut(BaseModel):
    run_id: str
    snapshot_id: str
    engine: str
    terminal: str
    engine_model: str
    search_provider: str
    answer: str
    web_results: list[WebSearchResultOut] = Field(default_factory=list)
    recommendations: list[RecommendationItem] = Field(default_factory=list)
    citations: list[CitationItem] = Field(default_factory=list)
    metrics: dict[str, MetricOut] = Field(default_factory=dict)


class LiveProbeBatchRequest(BaseModel):
    workbench_id: str
    question_ids: list[str] | None = None
    engine: EngineId = "engine_a"
    terminals: list[Terminal] = Field(default_factory=lambda: ["web"])
    samples: int = Field(default=1, ge=1, le=3)
    search_provider: WebSearchProvider | None = None
    max_results: int = Field(default=6, ge=1, le=10)
    idempotency_key: str | None = Field(default=None, max_length=200)
