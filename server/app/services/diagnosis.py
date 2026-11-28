"""诊断规则与证据（契约 01 §2 diagnoses / 契约 02 §3A / 任务卡 §5）。

隔离（契约 01 §3.10、任务卡 §2）：
- 输入只读快照的 `answer` / `recommendations` / `citations`（含 citation 片段正文）
  与 A2 的程序聚合 `compute_run_funnel`；
- **不查询、不导入检索轨迹表**（trace 只允许在 AI 视角页面展示）；
  `chunk_id/quote` 只从 citation 取；
- 无证据的问题不生成建议；建议最多 8 条；`expected_gain` 恒为 None
  （没有历史效果库，rationale 注明“暂无历史效果数据”）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models
from ..schemas import SUGGESTION_STATUSES
from .metrics import _score as _visibility_score  # 与 A2 指标同一计分口径
from .metrics import compute_run_funnel
from .monitoring import MonitoringError, get_self_brand, get_workbench_or_404

RECALL_THRESHOLD = 60.0
CONVERSION_THRESHOLD = 50.0
MENTION_THRESHOLD = 50.0
TOP1_THRESHOLD = 50.0
ENGINE_SPREAD_THRESHOLD = 30.0
ENGINE_DROP_THRESHOLD = 20.0
MAX_SUGGESTIONS = 8
MAX_EVIDENCE_PER_SUGGESTION = 3
NO_HISTORY_NOTE = "暂无历史效果数据，expected_gain 置空，不做收益承诺。"

_STAGE_LABELS = {
    "recall": "召回（recall）",
    "conversion": "引用转化（conversion）",
    "rank": "排名（rank）",
    "engine": "引擎差异（engine）",
    "unknown": "未定位（unknown）",
}


@dataclass
class _CitationView:
    chunk_id: str
    quote: str
    chunk_text: str


@dataclass
class _SnapshotView:
    snapshot: models.Snapshot
    recommendations: list[models.Recommendation]
    citations: list[_CitationView]
    best_self: models.Recommendation | None
    mentioned: bool
    cited: bool
    top1: bool
    score: float


@dataclass
class _QuestionView:
    question_id: str
    question_text: str
    snapshots: list[_SnapshotView] = field(default_factory=list)
    baseline_engine_scores: dict[str, float] = field(default_factory=dict)

    @property
    def engine_scores(self) -> dict[str, float]:
        return _engine_scores(self.snapshots)


def _alias_list(brand: models.Brand) -> list[str]:
    aliases = [alias for alias in (brand.aliases or []) if alias]
    return list(dict.fromkeys(aliases or [brand.name]))


def _text_hits_alias(text: str, aliases: list[str]) -> bool:
    lower = (text or "").lower()
    return any(alias.lower() in lower for alias in aliases)


def _load_snapshot_views(
    db: Session, run_id: str, self_name: str, aliases: list[str]
) -> list[_SnapshotView]:
    """只读快照 + recommendations + citations（不触碰检索轨迹）。"""
    snapshots = db.scalars(
        select(models.Snapshot)
        .where(models.Snapshot.run_id == run_id)
        .order_by(
            models.Snapshot.engine,
            models.Snapshot.terminal,
            models.Snapshot.sample_index,
            models.Snapshot.id,
        )
    ).all()
    if not snapshots:
        return []
    snapshot_ids = [snapshot.id for snapshot in snapshots]

    recommendations = db.scalars(
        select(models.Recommendation)
        .where(
            models.Recommendation.snapshot_id.in_(snapshot_ids),
            models.Recommendation.rank >= 1,
        )
        .order_by(models.Recommendation.rank, models.Recommendation.id)
    ).all()
    rec_by_snapshot: dict[str, list[models.Recommendation]] = {}
    for item in recommendations:
        rec_by_snapshot.setdefault(item.snapshot_id, []).append(item)

    citation_rows = db.execute(
        select(
            models.Citation.snapshot_id,
            models.Citation.chunk_id,
            models.Citation.quote,
            models.Chunk.text,
        )
        .join(models.Chunk, models.Citation.chunk_id == models.Chunk.id)
        .join(
            models.Snapshot, models.Citation.snapshot_id == models.Snapshot.id
        )
        .where(models.Snapshot.run_id == run_id)
        .order_by(
            models.Snapshot.engine,
            models.Snapshot.terminal,
            models.Snapshot.sample_index,
            models.Citation.id,
        )
    ).all()
    cite_by_snapshot: dict[str, list[_CitationView]] = {}
    for snapshot_id, chunk_id, quote, chunk_text in citation_rows:
        cite_by_snapshot.setdefault(snapshot_id, []).append(
            _CitationView(chunk_id=chunk_id, quote=quote, chunk_text=chunk_text or "")
        )

    views: list[_SnapshotView] = []
    for snapshot in snapshots:
        recs = rec_by_snapshot.get(snapshot.id, [])
        cites = cite_by_snapshot.get(snapshot.id, [])
        self_recs = [item for item in recs if item.brand_name == self_name]
        best_self = min(self_recs, key=lambda item: item.rank) if self_recs else None
        citation_hit = any(
            _text_hits_alias(cite.chunk_text, aliases) for cite in cites
        )
        mentioned = best_self is not None or citation_hit
        cited = bool(best_self.cited) if best_self is not None else False
        cited = cited or citation_hit
        top1 = best_self is not None and best_self.rank == 1
        score = (
            _visibility_score(best_self.rank, best_self.cited)
            if best_self is not None
            else 0.0
        )
        views.append(
            _SnapshotView(
                snapshot=snapshot,
                recommendations=recs,
                citations=cites,
                best_self=best_self,
                mentioned=mentioned,
                cited=cited,
                top1=top1,
                score=score,
            )
        )
    return views


def _engine_scores(snapshots: list[_SnapshotView]) -> dict[str, float]:
    totals: dict[str, list[float]] = {}
    for view in snapshots:
        totals.setdefault(view.snapshot.engine, []).append(view.score)
    return {
        engine: round(sum(values) / len(values) * 100, 1)
        for engine, values in totals.items()
        if values
    }


def _evidence_from_snapshot(
    view: _SnapshotView,
    brands: list[models.Brand],
    alias_map: dict[str, list[str]],
    self_name: str,
) -> list[dict]:
    """证据只从 citation 生成；品牌名用片段正文别名匹配，退化为首位推荐品牌。"""
    items: list[dict] = []
    for cite in view.citations:
        brand_name: str | None = None
        rank: int | None = None
        for brand in brands:
            if _text_hits_alias(cite.chunk_text, alias_map[brand.name]):
                brand_name = brand.name
                break
        if brand_name is not None:
            rec = next(
                (
                    item
                    for item in view.recommendations
                    if item.brand_name == brand_name
                ),
                None,
            )
            rank = rec.rank if rec is not None else None
        else:
            top = view.recommendations[0] if view.recommendations else None
            if top is not None:
                brand_name = top.brand_name
                rank = top.rank
        if brand_name is None:
            brand_name = self_name
        items.append(
            {
                "snapshot_id": view.snapshot.id,
                "chunk_id": cite.chunk_id,
                "brand_name": brand_name,
                "rank": rank,
                "quote": cite.quote,
                "is_self": brand_name == self_name,
            }
        )
    return items


def _dedupe_evidence(items: list[dict]) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    result: list[dict] = []
    for item in items:
        key = (item["snapshot_id"], item["chunk_id"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= MAX_EVIDENCE_PER_SUGGESTION:
            break
    return result


def _competitor_top1(view: _SnapshotView, self_name: str) -> bool:
    competitors = [
        item for item in view.recommendations if item.brand_name != self_name
    ]
    if not competitors:
        return False
    best = min(competitors, key=lambda item: item.rank)
    return best.rank == 1 and not view.cited


def _dropped_engines(view: _QuestionView) -> list[str]:
    current = view.engine_scores
    dropped = []
    for engine, before in view.baseline_engine_scores.items():
        after = current.get(engine)
        if after is not None and before - after >= ENGINE_DROP_THRESHOLD:
            dropped.append(engine)
    return dropped


def _build_suggestion(
    view: _QuestionView,
    *,
    self_name: str,
    brands: list[models.Brand],
    alias_map: dict[str, list[str]],
) -> dict | None:
    """按任务卡 §5 生成 1 条建议；没有 citation 证据则返回 None。"""
    snapshot_count = len(view.snapshots)
    if snapshot_count == 0:
        return None

    evidence_pool: list[dict] = []
    for snapshot_view in view.snapshots:
        evidence_pool.extend(
            _evidence_from_snapshot(
                snapshot_view, brands, alias_map, self_name
            )
        )
    if not evidence_pool:
        return None

    mentioned_count = sum(1 for item in view.snapshots if item.mentioned)
    cited_count = sum(1 for item in view.snapshots if item.cited)
    top1_count = sum(1 for item in view.snapshots if item.top1)
    competitor_top1 = any(
        _competitor_top1(item, self_name) for item in view.snapshots
    )

    gap_type: str | None = None
    execution_mode = "platform"
    evidence_type = ""
    chosen: list[dict] = []

    if mentioned_count == 0:
        gap_type = "content_missing"
        evidence_type = "self_absent"
        chosen = [item for item in evidence_pool if not item["is_self"]]
        action = (
            f"为问题「{view.question_text}」新增一页直接回答该问题的内容："
            "标题即问题、结论前置，并用品牌事实（产品/价格/案例）支撑，发布后复测。"
        )
    elif competitor_top1:
        gap_type = "competitor_pressure"
        evidence_type = "rank_gap"
        chosen = [
            item
            for item in evidence_pool
            if not item["is_self"] and item["rank"] == 1
        ] or [item for item in evidence_pool if not item["is_self"]]
        action = (
            f"针对问题「{view.question_text}」竞品占据首位的现状，"
            "补充对比性证据（第三方测评、客户案例、带口径数字）并强化权威信源。"
        )
    elif cited_count == 0:
        gap_type = "source_gap"
        evidence_type = "self_recalled_not_cited"
        chosen = [item for item in evidence_pool if not item["is_self"]] or evidence_pool
        action = (
            f"问题「{view.question_text}」已召回本品但未被引用："
            "在自有页面补充可引用的事实/数据/结构（FAQ 块、数字带口径、实体统一），提升被引概率。"
        )
    else:
        dropped = _dropped_engines(view)
        if dropped:
            gap_type = "engine_gap"
            execution_mode = "need_info"
            evidence_type = "competitor_cited"
            chosen = [
                evidence
                for snapshot_view in view.snapshots
                if snapshot_view.snapshot.engine in dropped
                for evidence in _evidence_from_snapshot(
                    snapshot_view, brands, alias_map, self_name
                )
            ]
            competitor_only = [item for item in chosen if not item["is_self"]]
            chosen = competitor_only or chosen
            action = (
                f"问题「{view.question_text}」在引擎 {', '.join(sorted(dropped))} 的可见度"
                "较基线下降 ≥20 分：先人工确认引擎侧变动（排序/语料更新），"
                "再按该引擎偏好补充信源与格式。"
            )

    chosen = _dedupe_evidence(chosen)
    if gap_type is None or not chosen:
        return None

    engine_note = ""
    if gap_type == "engine_gap":
        engine_note = f"；下降引擎 {', '.join(sorted(dropped))}"
    rationale = (
        f"该问题 {snapshot_count} 个成功快照中，提及 {mentioned_count} 个、"
        f"被引用 {cited_count} 个、首位 {top1_count} 个{engine_note}；"
        f"{NO_HISTORY_NOTE}"
    )
    return {
        "question_id": view.question_id,
        "question": view.question_text,
        "gap_type": gap_type,
        "execution_mode": execution_mode,
        "action": action,
        "rationale": rationale,
        "expected_gain": None,
        "evidence_type": evidence_type,
        "evidence": [
            {
                "snapshot_id": item["snapshot_id"],
                "chunk_id": item["chunk_id"],
                "brand_name": item["brand_name"],
                "rank": item["rank"],
                "quote": item["quote"],
            }
            for item in chosen
        ],
    }


def _resolve_current_run(
    db: Session, workbench_id: str, current_run_id: str | None
) -> models.MonitoringRun:
    if current_run_id is not None:
        run = db.get(models.MonitoringRun, current_run_id)
        if run is None or run.workbench_id != workbench_id:
            raise MonitoringError(404, "current run not found in workbench")
        if run.status != "succeeded":
            raise MonitoringError(422, "current run is not succeeded")
        return run
    run = db.scalar(
        select(models.MonitoringRun)
        .where(
            models.MonitoringRun.workbench_id == workbench_id,
            models.MonitoringRun.status == "succeeded",
        )
        .order_by(
            models.MonitoringRun.created_at.desc(), models.MonitoringRun.id.desc()
        )
        .limit(1)
    )
    if run is None:
        raise MonitoringError(404, "no succeeded run in workbench")
    return run


def _resolve_baseline_run(
    db: Session,
    workbench_id: str,
    current: models.MonitoringRun,
    baseline_run_id: str | None,
) -> models.MonitoringRun | None:
    if baseline_run_id is not None:
        run = db.get(models.MonitoringRun, baseline_run_id)
        if run is None or run.workbench_id != workbench_id:
            raise MonitoringError(404, "baseline run not found in workbench")
        if run.id == current.id:
            raise MonitoringError(422, "baseline run must differ from current run")
        if run.status != "succeeded":
            raise MonitoringError(422, "baseline run is not succeeded")
        return run
    return db.scalar(
        select(models.MonitoringRun)
        .where(
            models.MonitoringRun.workbench_id == workbench_id,
            models.MonitoringRun.status == "succeeded",
            models.MonitoringRun.id != current.id,
            or_(
                models.MonitoringRun.created_at < current.created_at,
                and_(
                    models.MonitoringRun.created_at == current.created_at,
                    models.MonitoringRun.id < current.id,
                ),
            ),
        )
        .order_by(
            models.MonitoringRun.created_at.desc(), models.MonitoringRun.id.desc()
        )
        .limit(1)
    )


def _question_views(
    db: Session,
    run: models.MonitoringRun,
    self_name: str,
    aliases: list[str],
) -> list[_QuestionView]:
    views = _load_snapshot_views(db, run.id, self_name, aliases)
    question_ids = list(dict.fromkeys(view.snapshot.question_id for view in views))
    questions = {
        question.id: question
        for question in db.scalars(
            select(models.Question).where(models.Question.id.in_(question_ids))
        ).all()
    } if question_ids else {}
    grouped: dict[str, _QuestionView] = {}
    for view in views:
        question_id = view.snapshot.question_id
        item = grouped.get(question_id)
        if item is None:
            question = questions.get(question_id)
            item = _QuestionView(
                question_id=question_id,
                question_text=question.text if question is not None else "",
            )
            grouped[question_id] = item
        item.snapshots.append(view)
    ordered = sorted(
        grouped.values(),
        key=lambda item: (
            questions[item.question_id].created_at
            if item.question_id in questions
            else run.created_at,
            item.question_id,
        ),
    )
    return ordered


def _weakest_stage(
    *,
    recall_rate: float,
    conversion_rate: float,
    mention_rate: float,
    top1_rate: float,
    engine_spread: float,
) -> str:
    if recall_rate < RECALL_THRESHOLD:
        return "recall"
    if conversion_rate < CONVERSION_THRESHOLD:
        return "conversion"
    if mention_rate >= MENTION_THRESHOLD and top1_rate < TOP1_THRESHOLD:
        return "rank"
    if engine_spread >= ENGINE_SPREAD_THRESHOLD:
        return "engine"
    return "unknown"


def _stage_reason(stage: str, stats: dict) -> str:
    if stage == "recall":
        return f"召回率 {stats['recall_rate']:.1f}% < {RECALL_THRESHOLD:.0f}%"
    if stage == "conversion":
        return (
            f"引用转化率 {stats['conversion_rate']:.1f}% < "
            f"{CONVERSION_THRESHOLD:.0f}%"
        )
    if stage == "rank":
        return (
            f"提及率 {stats['mention_rate']:.1f}% ≥ {MENTION_THRESHOLD:.0f}% 但"
            f"首位率 {stats['top1_rate']:.1f}% < {TOP1_THRESHOLD:.0f}%"
        )
    if stage == "engine":
        return (
            f"同问题跨引擎可见度最大差 {stats['engine_spread']:.1f} ≥ "
            f"{ENGINE_SPREAD_THRESHOLD:.0f}"
        )
    return "四档规则均未触发"


def create_diagnosis(
    db: Session,
    *,
    workbench_id: str,
    baseline_run_id: str | None = None,
    current_run_id: str | None = None,
) -> dict:
    """生成并落库一次诊断（同一 run 可多次诊断，不覆盖旧诊断）。"""
    get_workbench_or_404(db, workbench_id)
    self_brand = get_self_brand(db, workbench_id)
    if self_brand is None:
        raise MonitoringError(422, "workbench has no self brand")
    aliases = _alias_list(self_brand)

    current = _resolve_current_run(db, workbench_id, current_run_id)
    baseline = _resolve_baseline_run(
        db, workbench_id, current, baseline_run_id
    )

    question_views = _question_views(db, current, self_brand.name, aliases)
    snapshot_count = sum(len(view.snapshots) for view in question_views)
    mention_count = sum(
        1
        for view in question_views
        for snapshot_view in view.snapshots
        if snapshot_view.mentioned
    )
    top1_count = sum(
        1
        for view in question_views
        for snapshot_view in view.snapshots
        if snapshot_view.top1
    )
    mention_rate = (
        round(mention_count / snapshot_count * 100, 1) if snapshot_count else 0.0
    )
    top1_rate = (
        round(top1_count / snapshot_count * 100, 1) if snapshot_count else 0.0
    )

    funnel = compute_run_funnel(db, current.id, self_brand.name, aliases)
    recall_rate = funnel["metrics"]["recall_rate"].value
    conversion_rate = funnel["metrics"]["citation_conversion_rate"].value

    engine_spread = 0.0
    for view in question_views:
        scores = list(view.engine_scores.values())
        if len(scores) >= 2:
            engine_spread = max(engine_spread, max(scores) - min(scores))

    stats = {
        "recall_rate": recall_rate,
        "conversion_rate": conversion_rate,
        "mention_rate": mention_rate,
        "top1_rate": top1_rate,
        "engine_spread": engine_spread,
    }
    weakest_stage = _weakest_stage(**stats)

    if baseline is not None:
        baseline_views = _question_views(db, baseline, self_brand.name, aliases)
        baseline_scores = {
            view.question_id: view.engine_scores for view in baseline_views
        }
        for view in question_views:
            view.baseline_engine_scores = baseline_scores.get(view.question_id, {})

    brands = db.scalars(
        select(models.Brand)
        .where(models.Brand.workbench_id == workbench_id)
        .order_by(models.Brand.created_at, models.Brand.id)
    ).all()
    alias_map = {brand.name: _alias_list(brand) for brand in brands}

    suggestions: list[dict] = []
    for view in question_views:
        if len(suggestions) >= MAX_SUGGESTIONS:
            break
        suggestion = _build_suggestion(
            view,
            self_name=self_brand.name,
            brands=list(brands),
            alias_map=alias_map,
        )
        if suggestion is not None:
            suggestions.append(suggestion)

    conclusion = (
        f"基于 run {current.id} 的 {snapshot_count} 个成功快照"
        f"（基线 run：{baseline.id if baseline is not None else '无'}）："
        f"召回率 {recall_rate:.1f}%、引用转化率 {conversion_rate:.1f}%、"
        f"提及率 {mention_rate:.1f}%、首位率 {top1_rate:.1f}%；"
        f"最弱一关为 {_STAGE_LABELS[weakest_stage]}"
        f"（{_stage_reason(weakest_stage, stats)}）。"
    )

    diagnosis = models.Diagnosis(
        workbench_id=workbench_id,
        baseline_run_id=baseline.id if baseline is not None else None,
        current_run_id=current.id,
        weakest_stage=weakest_stage,
        conclusion=conclusion,
        status="open",
    )
    db.add(diagnosis)
    db.flush()
    for item in suggestions:
        suggestion_row = models.DiagnosisSuggestion(
            diagnosis_id=diagnosis.id,
            question_id=item["question_id"],
            gap_type=item["gap_type"],
            execution_mode=item["execution_mode"],
            action=item["action"],
            rationale=item["rationale"],
            expected_gain=None,
            status="open",
        )
        db.add(suggestion_row)
        db.flush()
        for evidence in item["evidence"]:
            db.add(
                models.SuggestionEvidence(
                    suggestion_id=suggestion_row.id,
                    snapshot_id=evidence["snapshot_id"],
                    chunk_id=evidence["chunk_id"],
                    brand_name=evidence["brand_name"],
                    rank=evidence["rank"],
                    quote=evidence["quote"],
                    evidence_type=item["evidence_type"],
                )
            )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise MonitoringError(409, "failed to persist diagnosis") from exc
    db.refresh(diagnosis)
    return diagnosis_payload(db, diagnosis)


def _evidence_payload(evidence: models.SuggestionEvidence) -> dict:
    return {
        "snapshot_id": evidence.snapshot_id,
        "chunk_id": evidence.chunk_id,
        "brand_name": evidence.brand_name,
        "rank": evidence.rank,
        "quote": evidence.quote,
        "evidence_type": evidence.evidence_type,
    }


def _suggestion_payload(
    suggestion: models.DiagnosisSuggestion,
    question_text: str,
    evidence_rows: list[models.SuggestionEvidence],
) -> dict:
    return {
        "suggestion_id": suggestion.id,
        "question_id": suggestion.question_id,
        "question": question_text,
        "gap_type": suggestion.gap_type,
        "execution_mode": suggestion.execution_mode,
        "action": suggestion.action,
        "rationale": suggestion.rationale,
        "expected_gain": suggestion.expected_gain,
        "status": suggestion.status,
        "evidence": [_evidence_payload(row) for row in evidence_rows],
    }


def _suggestions_with_evidence(
    db: Session, diagnosis_id: str
) -> list[dict]:
    suggestions = db.scalars(
        select(models.DiagnosisSuggestion)
        .where(models.DiagnosisSuggestion.diagnosis_id == diagnosis_id)
        .order_by(
            models.DiagnosisSuggestion.created_at, models.DiagnosisSuggestion.id
        )
    ).all()
    if not suggestions:
        return []
    question_ids = {suggestion.question_id for suggestion in suggestions}
    questions = {
        question.id: question.text
        for question in db.scalars(
            select(models.Question).where(models.Question.id.in_(question_ids))
        ).all()
    }
    suggestion_ids = [suggestion.id for suggestion in suggestions]
    evidence_rows = db.scalars(
        select(models.SuggestionEvidence)
        .where(models.SuggestionEvidence.suggestion_id.in_(suggestion_ids))
        .order_by(
            models.SuggestionEvidence.snapshot_id, models.SuggestionEvidence.id
        )
    ).all()
    evidence_by_suggestion: dict[str, list[models.SuggestionEvidence]] = {}
    for row in evidence_rows:
        evidence_by_suggestion.setdefault(row.suggestion_id, []).append(row)
    return [
        _suggestion_payload(
            suggestion,
            questions.get(suggestion.question_id, ""),
            evidence_by_suggestion.get(suggestion.id, []),
        )
        for suggestion in suggestions
    ]


def diagnosis_payload(db: Session, diagnosis: models.Diagnosis) -> dict:
    return {
        "diagnosis_id": diagnosis.id,
        "workbench_id": diagnosis.workbench_id,
        "baseline_run_id": diagnosis.baseline_run_id,
        "current_run_id": diagnosis.current_run_id,
        "weakest_stage": diagnosis.weakest_stage,
        "conclusion": diagnosis.conclusion,
        "status": diagnosis.status,
        "created_at": diagnosis.created_at,
        "suggestions": _suggestions_with_evidence(db, diagnosis.id),
    }


def get_diagnosis_or_404(db: Session, diagnosis_id: str) -> models.Diagnosis:
    diagnosis = db.get(models.Diagnosis, diagnosis_id)
    if diagnosis is None:
        raise MonitoringError(404, "diagnosis not found")
    return diagnosis


def list_diagnoses(
    db: Session,
    *,
    workbench_id: str,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    get_workbench_or_404(db, workbench_id)
    filters = [models.Diagnosis.workbench_id == workbench_id]
    total = int(
        db.scalar(
            select(func.count()).select_from(models.Diagnosis).where(*filters)
        )
        or 0
    )
    rows = db.scalars(
        select(models.Diagnosis)
        .where(*filters)
        .order_by(
            models.Diagnosis.created_at.desc(), models.Diagnosis.id.desc()
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return total, [
        {
            "diagnosis_id": diagnosis.id,
            "weakest_stage": diagnosis.weakest_stage,
            "current_run_id": diagnosis.current_run_id,
            "created_at": diagnosis.created_at,
        }
        for diagnosis in rows
    ]


def update_suggestion_status(
    db: Session,
    *,
    diagnosis_id: str,
    suggestion_id: str,
    status: str,
) -> dict:
    if status not in SUGGESTION_STATUSES:
        raise MonitoringError(422, "invalid suggestion status")
    diagnosis = get_diagnosis_or_404(db, diagnosis_id)
    if diagnosis.status == "archived":
        raise MonitoringError(409, "diagnosis is archived")
    suggestion = db.get(models.DiagnosisSuggestion, suggestion_id)
    if suggestion is None or suggestion.diagnosis_id != diagnosis_id:
        raise MonitoringError(404, "suggestion not found in diagnosis")
    suggestion.status = status
    db.commit()
    db.refresh(suggestion)
    question = db.get(models.Question, suggestion.question_id)
    evidence_rows = list(
        db.scalars(
            select(models.SuggestionEvidence)
            .where(models.SuggestionEvidence.suggestion_id == suggestion.id)
            .order_by(
                models.SuggestionEvidence.snapshot_id,
                models.SuggestionEvidence.id,
            )
        ).all()
    )
    return _suggestion_payload(
        suggestion,
        question.text if question is not None else "",
        evidence_rows,
    )


__all__ = [
    "CONVERSION_THRESHOLD",
    "ENGINE_SPREAD_THRESHOLD",
    "MAX_SUGGESTIONS",
    "MENTION_THRESHOLD",
    "NO_HISTORY_NOTE",
    "RECALL_THRESHOLD",
    "TOP1_THRESHOLD",
    "create_diagnosis",
    "diagnosis_payload",
    "get_diagnosis_or_404",
    "list_diagnoses",
    "update_suggestion_status",
]