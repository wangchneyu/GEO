"""V2 智能分析服务（平台认知镜像 / 竞品信源缺口 / AI 幻觉纠偏 / 算法漂移 / 效果库）。

隔离硬约束（P3，契约 01 §3.10）：
- 本模块严禁查询或导入 `models.RetrievalTrace`；
- 所有分析仅读取 `snapshots.answer`、`recommendations`、`citations` 及其关联 `documents`/`chunks`、`brand_facts` 与 `metric_results`；
- 所有统计指标、漂移率与对比收益均由程序确定性计算，不让 LLM 编造数字。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import models
from ..db import SessionLocal
from ..schemas import CHANNELS
from .corpus.embedding import cosine_similarity, embed_text
from .diagnosis import ENGINE_DROP_THRESHOLD, _alias_list, _text_hits_alias
from .drafts import (
    _numbers,
    _overlap,
    _tokens,
    create_draft,
    draft_payload,
    get_draft_or_404,
    split_sentences,
)
from .engine.mock_engine import ENGINE_ROLES
from .jobs import run_job
from .llm import (
    GAP_ANALYSIS_SCHEMA,
    LLMError,
    build_gap_analysis_messages,
    get_llm_provider,
    validate_gap_analysis_payload,
)
from .monitoring import (
    VALID_ENGINES,
    VALID_TERMINALS,
    MonitoringError,
    create_monitor_job,
    get_self_brand,
    get_workbench_or_404,
)
from .publications import build_comparison, create_publication, publication_payload

logger = logging.getLogger("geo.intelligence")

_TRUSTED_CHANNEL_BY_SOURCE_TYPE = {
    "owned": "hosted_site",
    "media": "36kr",
    "qa": "zhihu",
    "third_party": "sspai",
}
_TRUSTED_CHANNEL_FALLBACK_ORDER: tuple[str, ...] = (
    "hosted_site",
    "36kr",
    "zhihu",
    "sspai",
    "campus_bbs",
)
_CHANNEL_LABELS: dict[str, str] = {
    "hosted_site": "品牌官方托管事实页（最高权威官方源）",
    "36kr": "权威科技/行业媒体背书渠道",
    "zhihu": "高权重深度问答讨论社区",
    "sspai": "第三方评测与结构化对比专栏",
    "campus_bbs": "泛讨论社区补充覆盖",
}

HALLUCINATION_STATUSES: tuple[str, ...] = (
    "open",
    "drafting",
    "resolved",
    "dismissed",
)

_NEGATIVE_CLAIM_WORDS: tuple[str, ...] = (
    "不支持",
    "不免费",
    "没有免费",
    "已停服",
    "停止维护",
    "卡顿",
    "泄露",
    "跑路",
    "故障",
    "差评",
    "收费较高",
    "无法导出",
    "缺少",
)
_POSITIVE_FACT_WORDS: tuple[str, ...] = (
    "免费",
    "支持",
    "导出",
    "开源",
    "提供",
    "涵盖",
)
_YEAR_RE = re.compile(r"(20[12]\d)\s*年")
_CHANNEL_BY_SOURCE_TYPE = {
    "owned": "hosted_site",
    "qa": "zhihu",
    "media": "36kr",
    "third_party": "sspai",
    "competitor": "zhihu",
}
_FORMAT_BY_ENGINE = {
    "engine_a": "白皮书/高权威官网事实页 + 权威媒体引用",
    "engine_b": "近期实测/更新日志 + 问答社区时效贴（30天内）",
    "engine_c": "问题直答 FAQ + 结构化对比表（高语义覆盖）",
    "engine_v": "独立交叉验证均衡型内容（权威+结构+时效）",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _resolve_succeeded_run(
    db: Session, workbench_id: str, run_id: str | None
) -> models.MonitoringRun:
    get_workbench_or_404(db, workbench_id)
    if run_id is not None:
        run = db.get(models.MonitoringRun, run_id)
        if run is None or run.workbench_id != workbench_id:
            raise MonitoringError(404, "run not found in workbench")
        if run.status != "succeeded":
            raise MonitoringError(422, "run must be succeeded")
        return run
    run = db.scalar(
        select(models.MonitoringRun)
        .where(
            models.MonitoringRun.workbench_id == workbench_id,
            models.MonitoringRun.status == "succeeded",
        )
        .order_by(
            models.MonitoringRun.created_at.desc(),
            models.MonitoringRun.id.desc(),
        )
        .limit(1)
    )
    if run is None:
        raise MonitoringError(422, "workbench has no succeeded run")
    return run


def _domain_key(url: str | None) -> str:
    if not url:
        return "unknown.local"
    parsed = urlparse(url)
    host = parsed.netloc or "unknown.local"
    parts = [p for p in (parsed.path or "").split("/") if p]
    if parts and host in ("demo.local", "sandbox.geo.local"):
        return f"{host}/{parts[0]}"
    return host


def _load_run_citations(
    db: Session, run_id: str
) -> list[tuple[models.Snapshot, models.Citation, models.Document, models.Chunk]]:
    rows = db.execute(
        select(
            models.Snapshot,
            models.Citation,
            models.Document,
            models.Chunk,
        )
        .join(models.Citation, models.Citation.snapshot_id == models.Snapshot.id)
        .join(models.Document, models.Citation.document_id == models.Document.id)
        .join(models.Chunk, models.Citation.chunk_id == models.Chunk.id)
        .where(models.Snapshot.run_id == run_id)
        .order_by(models.Snapshot.engine, models.Snapshot.created_at, models.Citation.id)
    ).all()
    return [(s, c, d, ch) for s, c, d, ch in rows]


# ---------------------------------------------------------------------------
# 1. 平台认知镜像 & 信源权重画像
# ---------------------------------------------------------------------------


def build_source_profile(
    db: Session, *, workbench_id: str, run_id: str | None = None
) -> dict:
    run = _resolve_succeeded_run(db, workbench_id, run_id)
    self_brand = get_self_brand(db, workbench_id)
    aliases = _alias_list(self_brand) if self_brand else []

    snapshots = db.scalars(
        select(models.Snapshot).where(models.Snapshot.run_id == run.id)
    ).all()
    citation_rows = _load_run_citations(db, run.id)

    now = _now()
    by_engine: dict[str, list[tuple[models.Snapshot, models.Citation, models.Document, models.Chunk]]] = defaultdict(list)
    domain_stats: dict[tuple[str, str], dict] = {}

    for snap, cite, doc, chunk in citation_rows:
        by_engine[snap.engine].append((snap, cite, doc, chunk))
        dom = _domain_key(doc.url)
        key = (dom, doc.source_type)
        entry = domain_stats.setdefault(
            key,
            {
                "domain": dom,
                "source_type": doc.source_type,
                "citation_count": 0,
                "self_hit_count": 0,
                "authorities": [],
                "engines": set(),
            },
        )
        entry["citation_count"] += 1
        if aliases and _text_hits_alias(f"{cite.quote} {chunk.text}", aliases):
            entry["self_hit_count"] += 1
        entry["authorities"].append(float(doc.authority))
        entry["engines"].add(snap.engine)

    # 覆盖本次 run 出现过的所有引擎，即使某些引擎没有 citation 也如实输出
    seen_engines = sorted(
        {s.engine for s in snapshots} | set(by_engine.keys())
    )
    engine_profiles: list[dict] = []
    for engine_id in seen_engines:
        items = by_engine.get(engine_id, [])
        total = len(items)
        type_counts = Counter(doc.source_type for _, _, doc, _ in items)
        dom_counts = Counter(_domain_key(doc.url) for _, _, doc, _ in items)
        self_hits = sum(
            1
            for _, cite, _, chunk in items
            if aliases and _text_hits_alias(f"{cite.quote} {chunk.text}", aliases)
        )
        avg_auth = (
            round(sum(float(doc.authority) for _, _, doc, _ in items) / total, 2)
            if total
            else 0.0
        )
        avg_struct = (
            round(sum(float(chunk.structure) for _, _, _, chunk in items) / total, 2)
            if total
            else 0.0
        )
        age_days: list[float] = []
        for _, _, doc, _ in items:
            if doc.published_at is not None:
                pub = (
                    doc.published_at
                    if doc.published_at.tzinfo is not None
                    else doc.published_at.replace(tzinfo=timezone.utc)
                )
                age_days.append(max(0.0, (now - pub).total_seconds() / 86400.0))
        avg_days = round(sum(age_days) / len(age_days), 1) if age_days else None

        shares = [
            {
                "source_type": stype,
                "count": cnt,
                "share": round(cnt / total * 100.0, 1) if total else 0.0,
            }
            for stype, cnt in type_counts.most_common()
        ]
        top_domains = [
            {"domain": dom, "count": cnt} for dom, cnt in dom_counts.most_common(5)
        ]
        dominant_type = type_counts.most_common(1)[0][0] if type_counts else "owned"
        rec_channel = _CHANNEL_BY_SOURCE_TYPE.get(dominant_type, "hosted_site")
        pref_format = _FORMAT_BY_ENGINE.get(
            engine_id, "结论前置 + 结构化列表 + 可溯源品牌事实"
        )
        if total == 0:
            note = f"{engine_id} 本轮无 citation 记录，建议先补齐结构化自有问答页（hosted_site）。"
        else:
            note = (
                f"{ENGINE_ROLES.get(engine_id, engine_id)}引用中 {dominant_type} 占比最高"
                f"（{shares[0]['share']}%），平均权威度 {avg_auth}、结构分 {avg_struct}，"
                f"优先建议投放 {rec_channel}。"
            )
        engine_profiles.append(
            {
                "engine": engine_id,
                "engine_role": ENGINE_ROLES.get(engine_id, engine_id),
                "citation_count": total,
                "self_citation_count": self_hits,
                "avg_authority": avg_auth,
                "avg_structure": avg_struct,
                "avg_freshness_days": avg_days,
                "source_shares": shares,
                "top_domains": top_domains,
                "recommended_channel": rec_channel,
                "preferred_format": pref_format,
                "strategy_note": note,
            }
        )

    domains = [
        {
            "domain": item["domain"],
            "source_type": item["source_type"],
            "citation_count": item["citation_count"],
            "self_hit_count": item["self_hit_count"],
            "avg_authority": round(
                sum(item["authorities"]) / len(item["authorities"]), 2
            ),
            "engines": sorted(item["engines"]),
        }
        for item in sorted(
            domain_stats.values(),
            key=lambda x: (-x["citation_count"], -x["self_hit_count"], x["domain"]),
        )
    ]

    return {
        "workbench_id": workbench_id,
        "run_id": run.id,
        "sample_count": len(snapshots),
        "total_citations": len(citation_rows),
        "engines": engine_profiles,
        "domains": domains,
    }


# ---------------------------------------------------------------------------
# 2. 引用链剥离 + 竞品信源缺口分析（严格不碰 retrieval_traces）
# ---------------------------------------------------------------------------


def analyze_citation_gaps(
    db: Session,
    *,
    workbench_id: str,
    run_id: str | None = None,
    question_id: str | None = None,
    max_questions: int = 5,
) -> dict:
    run = _resolve_succeeded_run(db, workbench_id, run_id)
    self_brand = get_self_brand(db, workbench_id)
    if self_brand is None:
        raise MonitoringError(422, "workbench has no self brand")

    if question_id is not None:
        q_row = db.get(models.Question, question_id)
        if q_row is None or q_row.workbench_id != workbench_id:
            raise MonitoringError(404, "question not found in workbench")

    source_profile = build_source_profile(
        db, workbench_id=workbench_id, run_id=run.id
    )
    active_facts = db.scalars(
        select(models.BrandFact)
        .where(
            models.BrandFact.workbench_id == workbench_id,
            models.BrandFact.status == "active",
        )
        .order_by(models.BrandFact.created_at.asc(), models.BrandFact.id.asc())
    ).all()
    facts_payload = [
        {"fact_id": f.id, "text": f.text} for f in active_facts[:20]
    ]

    snapshots = db.scalars(
        select(models.Snapshot)
        .where(models.Snapshot.run_id == run.id)
        .order_by(models.Snapshot.created_at.asc(), models.Snapshot.id.asc())
    ).all()
    if question_id is not None:
        snapshots = [s for s in snapshots if s.question_id == question_id]
    if not snapshots:
        return {
            "workbench_id": workbench_id,
            "run_id": run.id,
            "analyzed_questions": 0,
            "items": [],
        }

    snap_ids = [s.id for s in snapshots]
    recs = db.scalars(
        select(models.Recommendation)
        .where(
            models.Recommendation.snapshot_id.in_(snap_ids),
            models.Recommendation.rank >= 1,
        )
        .order_by(models.Recommendation.rank.asc(), models.Recommendation.id.asc())
    ).all()
    recs_by_snap: dict[str, list[models.Recommendation]] = defaultdict(list)
    for r in recs:
        recs_by_snap[r.snapshot_id].append(r)

    cite_rows = db.execute(
        select(
            models.Citation,
            models.Document,
            models.Chunk,
        )
        .join(models.Document, models.Citation.document_id == models.Document.id)
        .join(models.Chunk, models.Citation.chunk_id == models.Chunk.id)
        .where(models.Citation.snapshot_id.in_(snap_ids))
    ).all()
    cites_by_snap: dict[str, list[tuple[models.Citation, models.Document, models.Chunk]]] = defaultdict(list)
    for c, d, ch in cite_rows:
        cites_by_snap[c.snapshot_id].append((c, d, ch))

    by_question: dict[str, list[models.Snapshot]] = defaultdict(list)
    for s in snapshots:
        by_question[s.question_id].append(s)

    questions_map = {
        q.id: q.text
        for q in db.scalars(
            select(models.Question).where(
                models.Question.id.in_(list(by_question.keys()))
            )
        ).all()
    }

    # 优先挑本品未拿第 1 且存在竞品引用的问题
    candidates: list[tuple[int, str, int | None, str | None, list[dict]]] = []
    for qid, q_snaps in by_question.items():
        self_ranks: list[int] = []
        top_comp: str | None = None
        comp_cites: list[dict] = []
        seen_quotes: set[str] = set()
        for s in q_snaps:
            s_recs = recs_by_snap.get(s.id, [])
            for r in s_recs:
                if r.brand_name == self_brand.name:
                    self_ranks.append(r.rank)
                elif top_comp is None and r.rank <= 3:
                    top_comp = r.brand_name
            for cite, doc, chunk in cites_by_snap.get(s.id, []):
                # 仅剥离非本品或竞品领跑下的引用片段
                comp_rec = next(
                    (
                        r
                        for r in s_recs
                        if r.brand_name != self_brand.name and r.rank <= 3
                    ),
                    None,
                )
                brand_label = comp_rec.brand_name if comp_rec else "竞品/第三方"
                dedup_key = f"{cite.chunk_id}:{s.engine}"
                if dedup_key in seen_quotes:
                    continue
                seen_quotes.add(dedup_key)
                comp_cites.append(
                    {
                        "snapshot_id": s.id,
                        "engine": s.engine,
                        "brand_name": brand_label,
                        "rank": comp_rec.rank if comp_rec else None,
                        "document_title": doc.title,
                        "document_url": doc.url,
                        "source_type": doc.source_type,
                        "quote": cite.quote,
                        "chunk_text": chunk.text,
                    }
                )
        best_rank = min(self_ranks) if self_ranks else None
        priority = 0 if best_rank is None else best_rank
        candidates.append((priority, qid, best_rank, top_comp, comp_cites[:4]))

    candidates.sort(key=lambda x: (-x[0] if x[2] is not None else -999, x[1]))
    non_top1 = [c for c in candidates if c[2] != 1 or question_id is not None]
    chosen = (non_top1 or candidates)[:max_questions]

    provider = get_llm_provider()
    items_out: list[dict] = []
    for _prio, qid, best_rank, top_comp, comp_cites in chosen:
        q_text = questions_map.get(qid, "")
        messages = build_gap_analysis_messages(
            question=q_text,
            brand=self_brand.name,
            engine_profile=source_profile["engines"],
            competitor_citations=comp_cites,
            facts=facts_payload,
        )
        try:
            resp = provider.chat(
                messages,
                response_schema=GAP_ANALYSIS_SCHEMA,
                temperature=0.2,
                call_site="citation_gap_analysis",
                validator=validate_gap_analysis_payload,
            )
            parsed = resp.parsed or {}
            model_name = resp.model
        except LLMError as exc:
            raise MonitoringError(502, f"citation gap analysis failed: {exc}") from exc

        items_out.append(
            {
                "question_id": qid,
                "question": q_text,
                "self_best_rank": best_rank,
                "top_competitor": top_comp,
                "model": model_name,
                "competitor_citations": [
                    {
                        "snapshot_id": c["snapshot_id"],
                        "engine": c["engine"],
                        "brand_name": c["brand_name"],
                        "rank": c["rank"],
                        "document_title": c["document_title"],
                        "document_url": c["document_url"],
                        "source_type": c["source_type"],
                        "quote": c["quote"],
                    }
                    for c in comp_cites
                ],
                "competitor_strengths": parsed.get("competitor_strengths", []),
                "content_gaps": parsed.get("content_gaps", []),
            }
        )

    return {
        "workbench_id": workbench_id,
        "run_id": run.id,
        "analyzed_questions": len(items_out),
        "items": items_out,
    }


# ---------------------------------------------------------------------------
# 3. Ground Truth vs AI 回答幻觉/过时事实扫描与一键纠偏
# ---------------------------------------------------------------------------


def _match_best_fact(
    sentence: str, facts: list[models.BrandFact]
) -> tuple[models.BrandFact | None, float]:
    if not facts:
        return None, 0.0
    sent_tokens = _tokens(sentence)
    sent_vec = embed_text(sentence)
    best_fact: models.BrandFact | None = None
    best_score = 0.0
    for fact in facts:
        ov = _overlap(sent_tokens, _tokens(fact.text))
        cos = max(0.0, cosine_similarity(sent_vec, embed_text(fact.text)))
        score = max(ov, cos * 1.5)
        if score > best_score:
            best_score = score
            best_fact = fact
    return best_fact, best_score


def _detect_sentence_hallucination(
    sentence: str, facts: list[models.BrandFact], current_year: int
) -> tuple[str, str, models.BrandFact | None, str] | None:
    """返回 (alert_type, severity, matched_fact, reason) 或 None。"""
    best_fact, score = _match_best_fact(sentence, facts)
    sent_nums = _numbers(sentence)

    # 1) 负面/极性反转检测
    neg_hits = [w for w in _NEGATIVE_CLAIM_WORDS if w in sentence]
    if neg_hits:
        # 优先在事实库找包含正面对应词的事实
        pos_fact = best_fact
        for f in facts:
            if any(pw in f.text for pw in _POSITIVE_FACT_WORDS) and (
                _overlap(_tokens(sentence), _tokens(f.text)) >= 0.2
                or any(k in sentence and k in f.text for k in ("免费", "导出", "支持", "周会"))
            ):
                pos_fact = f
                break
        if pos_fact is not None and any(pw in pos_fact.text for pw in _POSITIVE_FACT_WORDS):
            return (
                "contradicted",
                "high",
                pos_fact,
                f"AI 回答包含否定表述「{neg_hits[0]}」，与品牌最新事实库冲突。",
            )
        return (
            "negative_claim",
            "medium",
            pos_fact,
            f"AI 回答包含负面/风险描述「{neg_hits[0]}」，建议核实并输出权威澄清语料。",
        )

    # 2) 数值冲突检测：回答句与高度相关事实都有数字，且存在未出现在事实中的新数字
    if best_fact is not None and score >= 0.25 and sent_nums:
        fact_nums = _numbers(best_fact.text)
        if fact_nums and not sent_nums.issubset(fact_nums):
            extra = sorted(sent_nums - fact_nums)
            return (
                "contradicted",
                "high",
                best_fact,
                f"数值幻觉：AI 回答提及数字 {extra}，与事实库数值 {sorted(fact_nums)} 不一致。",
            )

    # 3) 过时年份检测
    years = [int(y) for y in _YEAR_RE.findall(sentence)]
    stale_years = [y for y in years if y <= current_year - 2]
    if stale_years:
        return (
            "outdated",
            "medium",
            best_fact,
            f"检测到过时年份标记 {stale_years[0]} 年，可能引用了陈旧历史资料。",
        )

    return None


def _alert_payload(
    db: Session, alert: models.HallucinationAlert
) -> dict:
    question = db.get(models.Question, alert.question_id)
    return {
        "alert_id": alert.id,
        "workbench_id": alert.workbench_id,
        "run_id": alert.run_id,
        "snapshot_id": alert.snapshot_id,
        "question_id": alert.question_id,
        "question": question.text if question else "",
        "fact_id": alert.fact_id,
        "engine": alert.engine,
        "terminal": alert.terminal,
        "alert_type": alert.alert_type,
        "severity": alert.severity,
        "answer_sentence": alert.answer_sentence,
        "expected_fact": alert.expected_fact,
        "reason": alert.reason,
        "status": alert.status,
        "correction_draft_id": alert.correction_draft_id,
        "created_at": alert.created_at,
        "updated_at": alert.updated_at,
    }


def scan_hallucinations(
    db: Session, *, workbench_id: str, run_id: str | None = None
) -> dict:
    run = _resolve_succeeded_run(db, workbench_id, run_id)
    self_brand = get_self_brand(db, workbench_id)
    if self_brand is None:
        raise MonitoringError(422, "workbench has no self brand")
    aliases = _alias_list(self_brand)
    facts = db.scalars(
        select(models.BrandFact)
        .where(
            models.BrandFact.workbench_id == workbench_id,
            models.BrandFact.status == "active",
        )
        .order_by(models.BrandFact.created_at.asc(), models.BrandFact.id.asc())
    ).all()
    if not facts:
        raise MonitoringError(422, "workbench has no active brand facts")

    snapshots = db.scalars(
        select(models.Snapshot)
        .where(models.Snapshot.run_id == run.id)
        .order_by(models.Snapshot.created_at.asc(), models.Snapshot.id.asc())
    ).all()
    current_year = _now().year
    created = 0
    existing = 0
    alerts_out: list[models.HallucinationAlert] = []

    for snap in snapshots:
        for line in (snap.answer or "").splitlines():
            for sent in split_sentences(line):
                if not _text_hits_alias(sent, aliases):
                    continue
                detected = _detect_sentence_hallucination(sent, list(facts), current_year)
                if detected is None:
                    continue
                alert_type, severity, matched_fact, reason = detected
                s_hash = hashlib.sha256(sent.encode("utf-8")).hexdigest()
                found = db.scalar(
                    select(models.HallucinationAlert).where(
                        models.HallucinationAlert.snapshot_id == snap.id,
                        models.HallucinationAlert.sentence_hash == s_hash,
                        models.HallucinationAlert.alert_type == alert_type,
                    )
                )
                if found is not None:
                    existing += 1
                    alerts_out.append(found)
                    continue
                now = _now()
                alert = models.HallucinationAlert(
                    workbench_id=workbench_id,
                    run_id=run.id,
                    snapshot_id=snap.id,
                    question_id=snap.question_id,
                    fact_id=matched_fact.id if matched_fact else None,
                    engine=snap.engine,
                    terminal=snap.terminal,
                    alert_type=alert_type,
                    severity=severity,
                    sentence_hash=s_hash,
                    answer_sentence=sent,
                    expected_fact=matched_fact.text if matched_fact else None,
                    reason=reason,
                    status="open",
                    created_at=now,
                    updated_at=now,
                )
                db.add(alert)
                db.flush()
                created += 1
                alerts_out.append(alert)

    db.commit()
    return {
        "workbench_id": workbench_id,
        "run_id": run.id,
        "scanned_snapshots": len(snapshots),
        "created": created,
        "existing": existing,
        "items": [_alert_payload(db, item) for item in alerts_out],
    }


def list_hallucinations(
    db: Session,
    *,
    workbench_id: str,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    get_workbench_or_404(db, workbench_id)
    if status is not None and status not in HALLUCINATION_STATUSES:
        raise MonitoringError(422, "invalid hallucination status filter")
    filters = [models.HallucinationAlert.workbench_id == workbench_id]
    if status is not None:
        filters.append(models.HallucinationAlert.status == status)
    total = int(
        db.scalar(
            select(func.count())
            .select_from(models.HallucinationAlert)
            .where(*filters)
        )
        or 0
    )
    rows = db.scalars(
        select(models.HallucinationAlert)
        .where(*filters)
        .order_by(
            models.HallucinationAlert.created_at.desc(),
            models.HallucinationAlert.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return total, [_alert_payload(db, row) for row in rows]


def get_hallucination_or_404(
    db: Session, alert_id: str
) -> models.HallucinationAlert:
    row = db.get(models.HallucinationAlert, alert_id)
    if row is None:
        raise MonitoringError(404, "hallucination alert not found")
    return row


def update_hallucination_status(
    db: Session, *, alert_id: str, status: str
) -> dict:
    if status not in HALLUCINATION_STATUSES:
        raise MonitoringError(422, "invalid hallucination status")
    alert = get_hallucination_or_404(db, alert_id)
    alert.status = status
    alert.updated_at = _now()
    db.commit()
    db.refresh(alert)
    return _alert_payload(db, alert)


def recommend_trusted_channels(
    db: Session,
    *,
    workbench_id: str,
    engine: str | None = None,
    top_n: int = 3,
) -> list[dict]:
    """基于平台认知镜像聚合高权威可投递 Top 2–3 渠道，排除竞品官网域名。"""
    get_workbench_or_404(db, workbench_id)
    limit = max(2, min(3, int(top_n)))
    channel_scores: dict[str, dict] = {
        ch: {
            "channel": ch,
            "score": 0.0,
            "citation_count": 0,
            "avg_authority": 0.0,
            "preferred_format": _FORMAT_BY_ENGINE.get(
                engine or "", "结论前置 + 结构化列表 + 可溯源品牌事实"
            ),
            "reasons": [],
        }
        for ch in CHANNELS
    }
    try:
        profile = build_source_profile(db, workbench_id=workbench_id)
        for dom in profile.get("domains") or []:
            stype = str(dom.get("source_type") or "")
            mapped = _TRUSTED_CHANNEL_BY_SOURCE_TYPE.get(stype)
            if not mapped or mapped not in channel_scores:
                continue
            cnt = int(dom.get("citation_count") or 0)
            auth = float(dom.get("avg_authority") or 0.0)
            bucket = channel_scores[mapped]
            bucket["citation_count"] += cnt
            bucket["score"] += cnt * (0.6 + auth)
            bucket["avg_authority"] = max(bucket["avg_authority"], auth)

        for eng in profile.get("engines") or []:
            ch = str(eng.get("recommended_channel") or "")
            if ch not in channel_scores:
                continue
            cnt = int(eng.get("citation_count") or 0)
            auth = float(eng.get("avg_authority") or 0.0)
            weight = 1.5 if engine and eng.get("engine") == engine else 1.0
            bucket = channel_scores[ch]
            bucket["score"] += (cnt + 1) * (0.5 + auth) * weight
            bucket["avg_authority"] = max(bucket["avg_authority"], auth)
            if eng.get("preferred_format") and (
                not engine or eng.get("engine") == engine
            ):
                bucket["preferred_format"] = str(eng["preferred_format"])
            if cnt > 0:
                bucket["reasons"].append(
                    f"{eng.get('engine_role') or eng.get('engine')} 镜像引用 {cnt} 次（均权威度 {auth:.2f}）"
                )
    except MonitoringError:
        pass

    channel_scores["hosted_site"]["score"] += 0.25
    for idx, ch in enumerate(_TRUSTED_CHANNEL_FALLBACK_ORDER):
        channel_scores[ch]["score"] += (len(_TRUSTED_CHANNEL_FALLBACK_ORDER) - idx) * 0.01

    ranked = sorted(
        channel_scores.values(),
        key=lambda item: (round(item["score"], 4), item["avg_authority"]),
        reverse=True,
    )[:limit]
    return [
        {
            "channel": item["channel"],
            "score": round(item["score"], 2),
            "citation_count": item["citation_count"],
            "avg_authority": round(item["avg_authority"], 2),
            "preferred_format": item["preferred_format"],
            "reason": (
                "；".join(item["reasons"][:2])
                if item["reasons"]
                else _CHANNEL_LABELS.get(item["channel"], item["channel"])
            ),
        }
        for item in ranked
    ]


def create_correction_draft_for_alert(
    db: Session, *, alert_id: str, channel: str = "hosted_site"
) -> tuple[dict, dict]:
    if channel not in CHANNELS:
        raise MonitoringError(422, f"invalid channel: {channel}")
    alert = get_hallucination_or_404(db, alert_id)
    draft_type = "hosted_page" if channel == "hosted_site" else "third_party_article"
    trusted = recommend_trusted_channels(
        db, workbench_id=alert.workbench_id, engine=alert.engine, top_n=3
    )
    ts_label = _now().strftime("%Y年%m月")
    correction_context = {
        "timestamp_label": ts_label,
        "alert_type": alert.alert_type,
        "answer_sentence": alert.answer_sentence,
        "expected_fact": alert.expected_fact,
        "reason": alert.reason,
    }
    pref_format = trusted[0]["preferred_format"] if trusted else None
    draft = create_draft(
        db,
        workbench_id=alert.workbench_id,
        question_id=alert.question_id,
        draft_type=draft_type,
        preferred_format=pref_format,
        gap_dimensions=[f"{ts_label}最新事实核验与澄清", "多源高权威交叉印证"],
        correction_context=correction_context,
        priority_fact_ids=[alert.fact_id] if alert.fact_id else None,
    )
    alert.correction_draft_id = draft["draft_id"]
    alert.status = "drafting"
    alert.updated_at = _now()
    db.commit()
    db.refresh(alert)
    return _alert_payload(db, alert), draft


def publish_correction_to_trusted_channels(
    db: Session,
    *,
    alert_id: str,
    channels: list[str] | None = None,
    top_n: int = 3,
    regenerate: bool = False,
) -> dict:
    """生成或复用最新时间戳循证澄清稿，批量发布至 Top 2–3 高权威信任渠道并标记告警已解决。"""
    alert = get_hallucination_or_404(db, alert_id)
    recommended = recommend_trusted_channels(
        db, workbench_id=alert.workbench_id, engine=alert.engine, top_n=top_n
    )
    if channels is not None:
        cleaned = list(dict.fromkeys(channels))
        if not cleaned:
            raise MonitoringError(422, "channels cannot be empty")
        invalid = [ch for ch in cleaned if ch not in CHANNELS]
        if invalid:
            raise MonitoringError(422, f"invalid channel: {invalid[0]}")
        target_channels = cleaned
    else:
        target_channels = [item["channel"] for item in recommended]

    draft_obj: models.Draft | None = None
    if alert.correction_draft_id and not regenerate:
        existing = db.get(models.Draft, alert.correction_draft_id)
        if existing is not None and existing.status == "verified":
            draft_obj = existing

    if draft_obj is None:
        _, created_draft = create_correction_draft_for_alert(
            db, alert_id=alert.id, channel=target_channels[0]
        )
        draft_obj = get_draft_or_404(db, created_draft["draft_id"])

    if draft_obj.status != "verified":
        raise MonitoringError(422, "correction draft must be verified before publishing")

    publications: list[dict] = []
    for ch in target_channels:
        pub, _ = create_publication(
            db,
            workbench_id=alert.workbench_id,
            draft_id=draft_obj.id,
            channel=ch,
        )
        publications.append(publication_payload(pub))

    alert.status = "resolved"
    alert.updated_at = _now()
    db.commit()
    db.refresh(alert)
    return {
        "alert": _alert_payload(db, alert),
        "draft": draft_payload(db, draft_obj),
        "recommended_channels": recommended,
        "publications": publications,
    }


# ---------------------------------------------------------------------------
# 4. 算法漂移自动检测 & 建议效果库
# ---------------------------------------------------------------------------


def _engine_domain_distribution(
    db: Session, run_id: str
) -> dict[str, Counter[str]]:
    dist: dict[str, Counter[str]] = defaultdict(Counter)
    for snap, _cite, doc, _chunk in _load_run_citations(db, run_id):
        dist[snap.engine][_domain_key(doc.url)] += 1
    return dist


def _l1_shift_pct(c1: Counter[str], c2: Counter[str]) -> float:
    t1 = sum(c1.values())
    t2 = sum(c2.values())
    if t1 == 0 and t2 == 0:
        return 0.0
    if t1 == 0 or t2 == 0:
        return 100.0
    keys = set(c1.keys()) | set(c2.keys())
    l1 = sum(abs(c1[k] / t1 - c2[k] / t2) for k in keys)
    return round(min(100.0, l1 / 2.0 * 100.0), 1)


def _drift_payload(check: models.DriftCheck) -> dict:
    return {
        "check_id": check.id,
        "workbench_id": check.workbench_id,
        "baseline_run_id": check.baseline_run_id,
        "current_run_id": check.current_run_id,
        "severity": check.severity,
        "max_visibility_drop": check.max_visibility_drop,
        "citation_domain_shift": check.citation_domain_shift,
        "engine_deltas": check.engine_deltas or [],
        "alerts": check.alerts or [],
        "summary": check.summary,
        "created_at": check.created_at,
    }


def run_drift_check(
    db: Session,
    *,
    workbench_id: str,
    baseline_run_id: str | None = None,
    current_run_id: str | None = None,
) -> dict:
    current = _resolve_succeeded_run(db, workbench_id, current_run_id)
    self_brand = get_self_brand(db, workbench_id)
    if self_brand is None:
        raise MonitoringError(422, "workbench has no self brand")

    if baseline_run_id is not None:
        baseline = _resolve_succeeded_run(db, workbench_id, baseline_run_id)
    else:
        baseline = db.scalar(
            select(models.MonitoringRun)
            .where(
                models.MonitoringRun.workbench_id == workbench_id,
                models.MonitoringRun.status == "succeeded",
                models.MonitoringRun.id != current.id,
            )
            .order_by(
                models.MonitoringRun.created_at.desc(),
                models.MonitoringRun.id.desc(),
            )
            .limit(1)
        )

    cur_metrics = {
        row.dimension: row.value
        for row in db.scalars(
            select(models.MetricResult).where(
                models.MetricResult.run_id == current.id,
                models.MetricResult.brand_name == self_brand.name,
                models.MetricResult.metric_name == "visibility_score",
            )
        ).all()
    }
    base_metrics: dict[str, float] = {}
    if baseline is not None:
        base_metrics = {
            row.dimension: row.value
            for row in db.scalars(
                select(models.MetricResult).where(
                    models.MetricResult.run_id == baseline.id,
                    models.MetricResult.brand_name == self_brand.name,
                    models.MetricResult.metric_name == "visibility_score",
                )
            ).all()
        }

    cur_dist = _engine_domain_distribution(db, current.id)
    base_dist = (
        _engine_domain_distribution(db, baseline.id) if baseline is not None else {}
    )

    engines = sorted(
        {
            d.split(":", 1)[1]
            for d in list(cur_metrics.keys()) + list(base_metrics.keys())
            if d.startswith("engine:")
        }
        | set(cur_dist.keys())
        | set(base_dist.keys())
    )

    engine_deltas: list[dict] = []
    alerts: list[str] = []
    max_drop = 0.0
    max_shift = 0.0

    for eng in engines:
        dim = f"engine:{eng}"
        b_val = base_metrics.get(dim)
        c_val = cur_metrics.get(dim)
        delta = (
            round(c_val - b_val, 1)
            if b_val is not None and c_val is not None
            else None
        )
        shift = (
            _l1_shift_pct(base_dist.get(eng, Counter()), cur_dist.get(eng, Counter()))
            if baseline is not None
            else 0.0
        )
        drop = max(0.0, -(delta or 0.0))
        max_drop = max(max_drop, drop)
        max_shift = max(max_shift, shift)

        status = "normal"
        if drop >= ENGINE_DROP_THRESHOLD or shift >= 50.0:
            status = "critical"
            alerts.append(
                f"[{eng}] 算法策略疑似发生显著变化：可见度波动 {delta if delta is not None else '—'} 分，引用域名分布漂移 {shift}%。"
            )
        elif drop >= 10.0 or shift >= 30.0:
            status = "warning"
            alerts.append(
                f"[{eng}] 检测到中度波动：可见度变化 {delta if delta is not None else '—'} 分，引用域名漂移 {shift}%。"
            )

        engine_deltas.append(
            {
                "engine": eng,
                "baseline_visibility": b_val,
                "current_visibility": c_val,
                "visibility_delta": delta,
                "domain_shift_pct": shift,
                "status": status,
            }
        )

    if any(item["status"] == "critical" for item in engine_deltas):
        severity = "critical"
    elif any(item["status"] == "warning" for item in engine_deltas):
        severity = "warning"
    else:
        severity = "normal"

    if baseline is None:
        summary = f"已完成首次基准巡检（run {current.id[:8]}），暂无可对照的历史基线 run。"
    elif alerts:
        summary = f"巡检对比 {baseline.id[:8]} → {current.id[:8]}：触发 {len(alerts)} 项漂移预警（最大下跌 {max_drop} 分，最大引用分布漂移 {max_shift}%）。"
    else:
        summary = f"巡检对比 {baseline.id[:8]} → {current.id[:8]}：各引擎可见度与引用信源分布稳定，未发现算法策略剧烈漂移。"

    check = models.DriftCheck(
        workbench_id=workbench_id,
        baseline_run_id=baseline.id if baseline is not None else None,
        current_run_id=current.id,
        severity=severity,
        max_visibility_drop=round(max_drop, 1),
        citation_domain_shift=round(max_shift, 1),
        engine_deltas=engine_deltas,
        alerts=alerts,
        summary=summary,
        created_at=_now(),
    )
    db.add(check)
    db.commit()
    db.refresh(check)
    return _drift_payload(check)


def list_drift_checks(
    db: Session, *, workbench_id: str, limit: int = 20, offset: int = 0
) -> tuple[int, list[dict]]:
    get_workbench_or_404(db, workbench_id)
    total = int(
        db.scalar(
            select(func.count())
            .select_from(models.DriftCheck)
            .where(models.DriftCheck.workbench_id == workbench_id)
        )
        or 0
    )
    rows = db.scalars(
        select(models.DriftCheck)
        .where(models.DriftCheck.workbench_id == workbench_id)
        .order_by(
            models.DriftCheck.created_at.desc(), models.DriftCheck.id.desc()
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return total, [_drift_payload(r) for r in rows]


def build_effect_library(db: Session, *, workbench_id: str) -> dict:
    get_workbench_or_404(db, workbench_id)
    publications = db.scalars(
        select(models.Publication)
        .where(
            models.Publication.workbench_id == workbench_id,
            models.Publication.status == "published",
            models.Publication.retest_run_id.is_not(None),
        )
        .order_by(models.Publication.published_at.desc())
    ).all()

    records: list[dict] = []
    for pub in publications:
        try:
            comp = build_comparison(db, pub.id)
        except MonitoringError:
            continue
        draft = db.get(models.Draft, pub.draft_id)
        question = db.get(models.Question, draft.question_id) if draft else None
        before_metric = comp.before.get("visibility_score")
        after_metric = comp.after.get("visibility_score")
        delta_metric = comp.delta.get("visibility_score")
        before_vis = before_metric.value if before_metric is not None else 0.0
        after_vis = after_metric.value if after_metric is not None else 0.0
        records.append(
            {
                "publication_id": pub.id,
                "draft_id": pub.draft_id,
                "channel": pub.channel,
                "question": question.text if question else "",
                "baseline_run_id": comp.baseline_run_id,
                "retest_run_id": comp.retest_run_id,
                "visibility_before": before_vis,
                "visibility_after": after_vis,
                "visibility_delta": delta_metric.value if delta_metric is not None else 0.0,
                "significant": bool(delta_metric.significant) if delta_metric is not None else False,
                "published_at": pub.published_at,
            }
        )

    memories = [
        {
            "memory_id": m.id,
            "content": m.content,
            "created_at": m.created_at,
        }
        for m in db.scalars(
            select(models.AgentMemory)
            .where(
                models.AgentMemory.workbench_id == workbench_id,
                models.AgentMemory.memory_type == "experience",
            )
            .order_by(models.AgentMemory.created_at.desc())
            .limit(20)
        ).all()
    ]

    wins = sum(1 for r in records if r["significant"] and r["visibility_delta"] > 0)
    avg_delta = (
        round(sum(r["visibility_delta"] for r in records) / len(records), 1)
        if records
        else None
    )
    return {
        "workbench_id": workbench_id,
        "total_records": len(records),
        "significant_wins": wins,
        "avg_visibility_delta": avg_delta,
        "items": records,
        "memories": memories,
    }


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _schedule_payload(
    workbench_id: str, schedule: models.BenchmarkSchedule | None
) -> dict:
    if schedule is None:
        return {
            "workbench_id": workbench_id,
            "enabled": False,
            "interval_hours": 24,
            "engines": ["engine_a", "engine_b"],
            "terminals": ["web"],
            "samples": 2,
            "probe_mode": "sandbox",
            "search_provider": None,
            "max_results": 6,
            "last_run_at": None,
            "next_run_at": None,
            "last_drift_check_id": None,
            "last_status": "idle",
            "last_error": None,
            "updated_at": None,
        }
    return {
        "workbench_id": schedule.workbench_id,
        "enabled": bool(schedule.enabled),
        "interval_hours": int(schedule.interval_hours),
        "engines": list(schedule.engines or ["engine_a", "engine_b"]),
        "terminals": list(schedule.terminals or ["web"]),
        "samples": int(schedule.samples),
        "probe_mode": getattr(schedule, "probe_mode", "sandbox") or "sandbox",
        "search_provider": getattr(schedule, "search_provider", None),
        "max_results": int(getattr(schedule, "max_results", 6) or 6),
        "last_run_at": _as_utc(schedule.last_run_at),
        "next_run_at": _as_utc(schedule.next_run_at),
        "last_drift_check_id": schedule.last_drift_check_id,
        "last_status": schedule.last_status,
        "last_error": schedule.last_error,
        "updated_at": _as_utc(schedule.updated_at),
    }


def _validate_engines_and_terminals(
    engines: list[str] | None, terminals: list[str] | None
) -> tuple[list[str], list[str]]:
    res_engines = list(dict.fromkeys(engines or ["engine_a", "engine_b"]))
    res_terminals = list(dict.fromkeys(terminals or ["web"]))
    if not res_engines or any(eng not in VALID_ENGINES for eng in res_engines):
        raise MonitoringError(422, f"invalid engines: {res_engines}")
    if not res_terminals or any(term not in VALID_TERMINALS for term in res_terminals):
        raise MonitoringError(422, f"invalid terminals: {res_terminals}")
    return res_engines, res_terminals


def get_drift_schedule(db: Session, *, workbench_id: str) -> dict:
    get_workbench_or_404(db, workbench_id)
    row = db.scalar(
        select(models.BenchmarkSchedule).where(
            models.BenchmarkSchedule.workbench_id == workbench_id
        )
    )
    return _schedule_payload(workbench_id, row)


def _validate_probe_config(
    *,
    probe_mode: str | None,
    search_provider: str | None,
    max_results: int | None,
    engine_id: str,
    require_keys: bool,
) -> tuple[str, str | None, int]:
    from .engine.adapter import EngineError
    from .engine.web_probe import DeepSeekWebProbeAdapter, SUPPORTED_SEARCH_PROVIDERS

    mode = str(probe_mode or "sandbox").strip().lower()
    if mode not in ("sandbox", "live_web"):
        raise MonitoringError(422, f"invalid probe_mode: {mode!r}")
    provider = str(search_provider).strip().lower() if search_provider else None
    if provider is not None and provider not in SUPPORTED_SEARCH_PROVIDERS:
        raise MonitoringError(
            422,
            f"unsupported search_provider={provider!r}; expected {SUPPORTED_SEARCH_PROVIDERS}",
        )
    limit = int(max_results if max_results is not None else 6)
    if not 1 <= limit <= 10:
        raise MonitoringError(422, "max_results must be between 1 and 10")
    if mode == "live_web" and require_keys:
        try:
            adapter = DeepSeekWebProbeAdapter(engine_id, search_provider=provider)
        except EngineError as exc:
            code = 400 if exc.code == "CONFIG_MISSING" else 422
            raise MonitoringError(code, exc.message) from exc
        if not adapter._llm_api_key:
            raise MonitoringError(400, "LLM_API_KEY is not configured")
        if not adapter._search_client._api_key:
            raise MonitoringError(
                400,
                "WEB_SEARCH_API_KEY is not configured; cannot enable live_web schedule",
            )
        provider = adapter._search_client.provider
    return mode, provider, limit


def upsert_drift_schedule(
    db: Session,
    *,
    workbench_id: str,
    enabled: bool,
    interval_hours: int,
    engines: list[str],
    terminals: list[str],
    samples: int,
    probe_mode: str = "sandbox",
    search_provider: str | None = None,
    max_results: int = 6,
) -> dict:
    get_workbench_or_404(db, workbench_id)
    res_engines, res_terminals = _validate_engines_and_terminals(engines, terminals)
    res_mode, res_provider, res_max = _validate_probe_config(
        probe_mode=probe_mode,
        search_provider=search_provider,
        max_results=max_results,
        engine_id=res_engines[0],
        require_keys=bool(enabled and probe_mode == "live_web"),
    )
    now = _now()
    row = db.scalar(
        select(models.BenchmarkSchedule).where(
            models.BenchmarkSchedule.workbench_id == workbench_id
        )
    )
    if row is None:
        row = models.BenchmarkSchedule(
            workbench_id=workbench_id,
            enabled=enabled,
            interval_hours=interval_hours,
            engines=res_engines,
            terminals=res_terminals,
            samples=samples,
            probe_mode=res_mode,
            search_provider=res_provider,
            max_results=res_max,
            next_run_at=(now + timedelta(hours=interval_hours)) if enabled else None,
            last_status="idle",
            created_at=now,
            updated_at=now,
        )
        db.add(row)
    else:
        row.enabled = bool(enabled)
        row.interval_hours = int(interval_hours)
        row.engines = res_engines
        row.terminals = res_terminals
        row.samples = int(samples)
        row.probe_mode = res_mode
        row.search_provider = res_provider
        row.max_results = res_max
        row.updated_at = now
        if enabled:
            existing_next = _as_utc(row.next_run_at)
            row.next_run_at = (
                existing_next
                if (existing_next is not None and existing_next > now)
                else now + timedelta(hours=interval_hours)
            )
        else:
            row.next_run_at = None
    db.commit()
    db.refresh(row)
    return _schedule_payload(workbench_id, row)


def run_benchmark_and_check_drift(
    db: Session,
    *,
    workbench_id: str,
    engines: list[str] | None = None,
    terminals: list[str] | None = None,
    samples: int | None = None,
    probe_mode: str | None = None,
    search_provider: str | None = None,
    max_results: int | None = None,
) -> dict:
    """按 Benchmark 核心题库（无勾选则回退最近问题）执行监测（沙箱或公网联网）并立即进行算法漂移比对。"""
    get_workbench_or_404(db, workbench_id)
    if get_self_brand(db, workbench_id) is None:
        raise MonitoringError(422, "workbench has no self brand")

    benchmark_qs = db.scalars(
        select(models.Question)
        .where(
            models.Question.workbench_id == workbench_id,
            models.Question.is_benchmark == True,  # noqa: E712
        )
        .order_by(models.Question.created_at.asc(), models.Question.id.asc())
    ).all()
    if benchmark_qs:
        used_benchmark_only = True
        q_ids = [q.id for q in benchmark_qs]
    else:
        used_benchmark_only = False
        fallback_qs = db.scalars(
            select(models.Question)
            .where(models.Question.workbench_id == workbench_id)
            .order_by(models.Question.created_at.asc(), models.Question.id.asc())
            .limit(10)
        ).all()
        q_ids = [q.id for q in fallback_qs]
    if not q_ids:
        raise MonitoringError(422, "workbench has no questions for benchmark run")

    schedule = db.scalar(
        select(models.BenchmarkSchedule).where(
            models.BenchmarkSchedule.workbench_id == workbench_id
        )
    )
    resolved_engines, resolved_terminals = _validate_engines_and_terminals(
        engines if engines is not None else (schedule.engines if schedule else None),
        terminals if terminals is not None else (schedule.terminals if schedule else None),
    )
    resolved_samples = int(
        samples if samples is not None else (schedule.samples if schedule else 2)
    )
    raw_mode = probe_mode or (getattr(schedule, "probe_mode", None) if schedule else None) or "sandbox"
    raw_provider = search_provider if search_provider is not None else (getattr(schedule, "search_provider", None) if schedule else None)
    raw_max = max_results if max_results is not None else (getattr(schedule, "max_results", None) if schedule else 6)
    resolved_mode, resolved_provider, resolved_max = _validate_probe_config(
        probe_mode=raw_mode,
        search_provider=raw_provider,
        max_results=raw_max,
        engine_id=resolved_engines[0],
        require_keys=(raw_mode == "live_web"),
    )
    if resolved_mode == "live_web" and samples is None and schedule is None:
        resolved_samples = 1

    prev_run = db.scalar(
        select(models.MonitoringRun)
        .where(
            models.MonitoringRun.workbench_id == workbench_id,
            models.MonitoringRun.status == "succeeded",
        )
        .order_by(
            models.MonitoringRun.created_at.desc(),
            models.MonitoringRun.id.desc(),
        )
        .limit(1)
    )
    prev_run_id = prev_run.id if prev_run is not None else None

    now = _now()
    if schedule is None:
        schedule = models.BenchmarkSchedule(
            workbench_id=workbench_id,
            enabled=False,
            interval_hours=24,
            engines=resolved_engines,
            terminals=resolved_terminals,
            samples=resolved_samples,
            probe_mode=resolved_mode,
            search_provider=resolved_provider,
            max_results=resolved_max,
            last_status="running",
            created_at=now,
            updated_at=now,
        )
        db.add(schedule)
    else:
        schedule.last_status = "running"
        schedule.last_error = None
        schedule.updated_at = now
    db.commit()

    extra_payload = (
        {
            "probe_mode": "live_web",
            "search_provider": resolved_provider,
            "max_results": resolved_max,
        }
        if resolved_mode == "live_web"
        else None
    )
    _, run, _ = create_monitor_job(
        db,
        workbench_id=workbench_id,
        question_ids=q_ids,
        engines=resolved_engines,
        terminals=resolved_terminals,
        samples=resolved_samples,
        extra_payload=extra_payload,
    )
    run_id = run.id
    run_job(run_id)
    db.expire_all()

    finished_run = db.get(models.MonitoringRun, run_id)
    schedule = db.scalar(
        select(models.BenchmarkSchedule).where(
            models.BenchmarkSchedule.workbench_id == workbench_id
        )
    )
    done_at = _now()
    if finished_run is None or finished_run.status != "succeeded":
        err = (
            finished_run.error
            if finished_run is not None and finished_run.error
            else "benchmark monitor run did not succeed"
        )
        if schedule is not None:
            schedule.last_run_at = done_at
            schedule.last_status = "error"
            schedule.last_error = err[:500]
            schedule.next_run_at = (
                done_at + timedelta(hours=schedule.interval_hours)
                if schedule.enabled
                else None
            )
            schedule.updated_at = done_at
            db.commit()
        raise MonitoringError(502, err)

    drift_check = run_drift_check(
        db,
        workbench_id=workbench_id,
        baseline_run_id=prev_run_id,
        current_run_id=run_id,
    )
    if schedule is not None:
        schedule.last_run_at = done_at
        schedule.last_drift_check_id = drift_check["check_id"]
        schedule.last_status = (
            "ok" if drift_check["severity"] == "normal" else drift_check["severity"]
        )
        schedule.last_error = None
        schedule.next_run_at = (
            done_at + timedelta(hours=schedule.interval_hours)
            if schedule.enabled
            else None
        )
        schedule.updated_at = done_at
        db.commit()
        db.refresh(schedule)

    return {
        "workbench_id": workbench_id,
        "run_id": run_id,
        "question_count": len(q_ids),
        "used_benchmark_only": used_benchmark_only,
        "drift_check": drift_check,
        "schedule": _schedule_payload(workbench_id, schedule),
    }


def process_due_benchmark_schedules(
    db: Session, *, now: datetime | None = None
) -> list[dict]:
    """执行所有到期的自动 Benchmark 巡检计划（供后台调度器与自动化测试直接调用）。"""
    current_time = _as_utc(now) or _now()
    due = db.scalars(
        select(models.BenchmarkSchedule)
        .where(
            models.BenchmarkSchedule.enabled == True,  # noqa: E712
            or_(
                models.BenchmarkSchedule.next_run_at.is_(None),
                models.BenchmarkSchedule.next_run_at <= current_time,
            ),
        )
        .order_by(models.BenchmarkSchedule.created_at.asc())
    ).all()
    results: list[dict] = []
    for sched in due:
        wb_id = sched.workbench_id
        try:
            res = run_benchmark_and_check_drift(db, workbench_id=wb_id)
            results.append(
                {
                    "workbench_id": wb_id,
                    "status": "ok",
                    "run_id": res["run_id"],
                    "check_id": res["drift_check"]["check_id"],
                    "severity": res["drift_check"]["severity"],
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("scheduled benchmark run failed for %s", wb_id)
            row = db.scalar(
                select(models.BenchmarkSchedule).where(
                    models.BenchmarkSchedule.workbench_id == wb_id
                )
            )
            if row is not None:
                row.last_run_at = current_time
                row.last_status = "error"
                row.last_error = str(exc)[:500]
                row.next_run_at = current_time + timedelta(hours=row.interval_hours)
                row.updated_at = current_time
                db.commit()
            results.append(
                {"workbench_id": wb_id, "status": "error", "error": str(exc)[:200]}
            )
    return results


_SCHEDULER_STOP = threading.Event()
_SCHEDULER_THREAD: threading.Thread | None = None


def _scheduler_worker(poll_seconds: int) -> None:
    while not _SCHEDULER_STOP.wait(poll_seconds):
        try:
            with SessionLocal() as db:
                process_due_benchmark_schedules(db)
        except Exception:  # noqa: BLE001
            logger.exception("benchmark scheduler tick failed")


def start_benchmark_scheduler() -> None:
    global _SCHEDULER_THREAD
    if os.getenv("ENABLE_BENCHMARK_SCHEDULER", "1") == "0":
        return
    if "PYTEST_CURRENT_TEST" in os.environ:
        return
    if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
        return
    _SCHEDULER_STOP.clear()
    poll_seconds = max(5, int(os.getenv("BENCHMARK_POLL_SECONDS", "60")))
    _SCHEDULER_THREAD = threading.Thread(
        target=_scheduler_worker,
        args=(poll_seconds,),
        daemon=True,
        name="benchmark-drift-scheduler",
    )
    _SCHEDULER_THREAD.start()


def stop_benchmark_scheduler() -> None:
    _SCHEDULER_STOP.set()


__all__ = [
    "HALLUCINATION_STATUSES",
    "analyze_citation_gaps",
    "build_effect_library",
    "build_source_profile",
    "create_correction_draft_for_alert",
    "get_drift_schedule",
    "get_hallucination_or_404",
    "list_drift_checks",
    "list_hallucinations",
    "process_due_benchmark_schedules",
    "publish_correction_to_trusted_channels",
    "recommend_trusted_channels",
    "run_benchmark_and_check_drift",
    "run_drift_check",
    "scan_hallucinations",
    "start_benchmark_scheduler",
    "stop_benchmark_scheduler",
    "update_hallucination_status",
    "upsert_drift_schedule",
]
