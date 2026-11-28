"""发布 / 复测 / 前后对比 / 归因（契约 01 §3.13-14、契约 02 §3A、任务卡 §7）。

关键约束：
- 发布必须先通过草稿核验闸门，不通过 409 且不写 publications/corpus；
- 语料不可变：新版本复制旧 documents/chunks（新 id，保留 url/embedding/position），
  旧版本行与内容不动；
- 复测复用 A2 `create_monitor_job` 与执行器，幂等键 `publication-retest-{id}`；
- comparison 的四指标与 delta CI 全部由快照 + 固定种子 bootstrap 程序计算；
- attribution 只统计该 run 快照的 citations，命中 publications.document_id 才计数。
"""

from __future__ import annotations

import random
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models
from ..schemas import (
    CHANNELS,
    AttributionItemOut,
    AttributionOut,
    ComparisonDeltaOut,
    ComparisonOut,
    MetricOut,
)
from .corpus.chunker import chunk_blocks
from .corpus.embedding import embed_text
from .corpus.ingest import parse_markdown
from .drafts import verify_markdown
from .metrics import (
    BOOTSTRAP_ALPHA,
    BOOTSTRAP_ITERATIONS,
    METRIC_NAMES,
    _bootstrap_mean_ci,
    _percentile,
    _seed,
    _snapshot_values,
)
from .monitoring import (
    VALID_ENGINES,
    VALID_TERMINALS,
    MonitoringError,
    create_monitor_job,
    get_self_brand,
    get_workbench_or_404,
)

PUBLISHED_CHANNEL_AUTHORITY = 0.80
THIRD_PARTY_CHANNEL_AUTHORITY = 0.65
SANDBOX_URL_PREFIX = "https://sandbox.geo.local/p/"
PUBLISHED_SOURCE_TYPE = "owned"
THIRD_PARTY_SOURCE_TYPE = "third_party"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 查询 / 序列化
# ---------------------------------------------------------------------------


def _active_facts(db: Session, workbench_id: str) -> list[models.BrandFact]:
    return list(
        db.scalars(
            select(models.BrandFact)
            .where(
                models.BrandFact.workbench_id == workbench_id,
                models.BrandFact.status == "active",
            )
            .order_by(models.BrandFact.created_at, models.BrandFact.id)
        ).all()
    )


def publication_payload(publication: models.Publication) -> dict[str, Any]:
    return {
        "publication_id": publication.id,
        "workbench_id": publication.workbench_id,
        "draft_id": publication.draft_id,
        "channel": publication.channel,
        "status": publication.status,
        "corpus_version_id": publication.corpus_version_id,
        "document_id": publication.document_id,
        "url": publication.url,
        "retest_run_id": publication.retest_run_id,
        "created_at": publication.created_at,
        "published_at": publication.published_at,
    }


def get_publication_or_404(db: Session, publication_id: str) -> models.Publication:
    publication = db.get(models.Publication, publication_id)
    if publication is None:
        raise MonitoringError(404, "publication not found")
    return publication


def list_publications(
    db: Session,
    *,
    workbench_id: str,
    draft_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    get_workbench_or_404(db, workbench_id)
    conditions = [models.Publication.workbench_id == workbench_id]
    if draft_id:
        conditions.append(models.Publication.draft_id == draft_id)
    total = db.scalar(
        select(func.count())
        .select_from(models.Publication)
        .where(*conditions)
    ) or 0
    rows = db.scalars(
        select(models.Publication)
        .where(*conditions)
        .order_by(
            models.Publication.created_at.desc(), models.Publication.id.desc()
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return {"total": total, "items": [publication_payload(row) for row in rows]}


# ---------------------------------------------------------------------------
# 发布（事务 + 语料不可变）
# ---------------------------------------------------------------------------


def _latest_version(db: Session, workbench_id: str) -> models.CorpusVersion | None:
    return db.scalar(
        select(models.CorpusVersion)
        .where(models.CorpusVersion.workbench_id == workbench_id)
        .order_by(
            models.CorpusVersion.created_at.desc(), models.CorpusVersion.id.desc()
        )
        .limit(1)
    )


def _verification_gate(
    db: Session, draft: models.Draft
) -> list[dict[str, Any]]:
    """发布前重新核验；返回 claims，失败抛 409。"""
    facts = _active_facts(db, draft.workbench_id)
    claims = verify_markdown(
        title=draft.title, body_markdown=draft.body_markdown, facts=facts, hints={}
    )
    problems = [
        claim
        for claim in claims
        if claim["verdict"] in ("unsupported", "forbidden")
    ]
    if not claims:
        raise MonitoringError(409, "draft has no verifiable claims")
    if problems:
        raise MonitoringError(
            409,
            f"draft verification failed: {len(problems)} unsupported/forbidden claim(s)",
        )
    return claims


def _copy_version_documents(
    db: Session, parent: models.CorpusVersion, version: models.CorpusVersion
) -> None:
    """复制旧版全部 documents/chunks，生成新 id，字段/向量/位置保持原样。"""
    documents = db.scalars(
        select(models.Document)
        .where(models.Document.version_id == parent.id)
        .order_by(models.Document.created_at, models.Document.id)
    ).all()
    for document in documents:
        chunks = db.scalars(
            select(models.Chunk)
            .where(models.Chunk.document_id == document.id)
            .order_by(models.Chunk.position, models.Chunk.id)
        ).all()
        copied_document = models.Document(
            id=str(uuid.uuid4()),
            version_id=version.id,
            url=document.url,
            title=document.title,
            source_type=document.source_type,
            authority=document.authority,
            published_at=document.published_at,
            content=document.content,
            created_at=document.created_at,
        )
        db.add(copied_document)
        db.flush()
        for chunk in chunks:
            db.add(
                models.Chunk(
                    id=str(uuid.uuid4()),
                    document_id=copied_document.id,
                    text=chunk.text,
                    position=chunk.position,
                    structure=chunk.structure,
                    embedding=chunk.embedding,
                    created_at=chunk.created_at,
                )
            )


def _published_document(
    db: Session,
    *,
    draft: models.Draft,
    publication: models.Publication,
    version: models.CorpusVersion,
    channel: str,
    now: datetime,
) -> models.Document:
    url = f"{SANDBOX_URL_PREFIX}{publication.id}"
    authority = (
        PUBLISHED_CHANNEL_AUTHORITY
        if channel == "hosted_site"
        else THIRD_PARTY_CHANNEL_AUTHORITY
    )
    source_type = (
        PUBLISHED_SOURCE_TYPE if channel == "hosted_site" else THIRD_PARTY_SOURCE_TYPE
    )
    content = (draft.body_markdown or "").strip() or f"# {draft.title}"
    document = models.Document(
        id=str(uuid.uuid4()),
        version_id=version.id,
        url=url,
        title=draft.title,
        source_type=source_type,
        authority=authority,
        published_at=now,
        content=content,
        created_at=now,
    )
    db.add(document)
    db.flush()

    blocks = parse_markdown(content)
    chunk_drafts = chunk_blocks(draft.title, blocks)
    if not chunk_drafts:
        db.add(
            models.Chunk(
                id=str(uuid.uuid4()),
                document_id=document.id,
                text=content,
                position=0,
                structure=0.5,
                embedding=embed_text(content),
                created_at=now,
            )
        )
        return document
    for chunk in chunk_drafts:
        db.add(
            models.Chunk(
                id=str(uuid.uuid4()),
                document_id=document.id,
                text=chunk.text,
                position=chunk.position,
                structure=chunk.structure,
                embedding=embed_text(chunk.text),
                created_at=now,
            )
        )
    return document


def create_publication(
    db: Session, *, workbench_id: str, draft_id: str, channel: str
) -> tuple[models.Publication, bool]:
    """创建发布；返回 (publication, created)。

    重复 (draft_id, channel) 直接返回已有记录（created=False），不产生新语料版本。
    """
    get_workbench_or_404(db, workbench_id)
    if channel not in CHANNELS:
        raise MonitoringError(422, "channel must be hosted_site/zhihu/36kr/sspai/campus_bbs")
    draft = db.get(models.Draft, draft_id)
    if draft is None or draft.workbench_id != workbench_id:
        raise MonitoringError(404, "draft not found")

    existing = db.scalar(
        select(models.Publication).where(
            models.Publication.draft_id == draft_id,
            models.Publication.channel == channel,
        )
    )
    if existing is not None:
        return existing, False

    if draft.status not in ("verified", "published"):
        raise MonitoringError(409, "draft verification failed: draft is not verified")
    _verification_gate(db, draft)

    parent = _latest_version(db, workbench_id)
    if parent is None:
        raise MonitoringError(409, "workbench has no corpus version")

    try:
        now = _now()
        publication = models.Publication(
            id=str(uuid.uuid4()),
            workbench_id=workbench_id,
            draft_id=draft.id,
            channel=channel,
            status="pending",
            created_at=now,
        )
        db.add(publication)
        db.flush()

        version = models.CorpusVersion(
            id=str(uuid.uuid4()),
            workbench_id=workbench_id,
            name=f"发布语料 {publication.id[:8]}",
            parent_id=parent.id,
            reason=(
                f"publication:{publication.id} draft:{draft.id} channel:{channel}"
            ),
            created_at=now,
        )
        db.add(version)
        db.flush()

        _copy_version_documents(db, parent, version)
        document = _published_document(
            db,
            draft=draft,
            publication=publication,
            version=version,
            channel=channel,
            now=now,
        )

        publication.status = "published"
        publication.corpus_version_id = version.id
        publication.document_id = document.id
        publication.url = document.url
        publication.published_at = now
        draft.status = "published"

        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(models.Publication).where(
                models.Publication.draft_id == draft_id,
                models.Publication.channel == channel,
            )
        )
        if existing is not None:
            return existing, False
        raise
    except Exception:
        db.rollback()
        raise
    db.refresh(publication)
    return publication, True


# ---------------------------------------------------------------------------
# 复测
# ---------------------------------------------------------------------------


def _resolve_baseline(
    db: Session, publication: models.Publication, draft: models.Draft
) -> models.MonitoringRun | None:
    if draft.diagnosis_id:
        diagnosis = db.get(models.Diagnosis, draft.diagnosis_id)
        if diagnosis is not None and diagnosis.workbench_id == publication.workbench_id:
            run = db.get(models.MonitoringRun, diagnosis.current_run_id)
            if (
                run is not None
                and run.workbench_id == publication.workbench_id
                and run.status == "succeeded"
                and run.corpus_version_id != publication.corpus_version_id
            ):
                return run
    cutoff = publication.published_at or _now()
    return db.scalar(
        select(models.MonitoringRun)
        .where(
            models.MonitoringRun.workbench_id == publication.workbench_id,
            models.MonitoringRun.status == "succeeded",
            models.MonitoringRun.created_at <= cutoff,
            models.MonitoringRun.corpus_version_id != publication.corpus_version_id,
            models.MonitoringRun.id != publication.retest_run_id,
        )
        .order_by(
            models.MonitoringRun.created_at.desc(), models.MonitoringRun.id.desc()
        )
        .limit(1)
    )


def _baseline_slots(
    db: Session, run: models.MonitoringRun
) -> tuple[list[str], list[str]]:
    job = db.get(models.Job, run.id)
    payload = (job.payload if job is not None else {}) or {}
    engines = [item for item in payload.get("engines") or [] if item in VALID_ENGINES]
    terminals = [
        item for item in payload.get("terminals") or [] if item in VALID_TERMINALS
    ]
    if not engines:
        found = set(
            db.scalars(
                select(models.Snapshot.engine)
                .where(models.Snapshot.run_id == run.id)
                .distinct()
            ).all()
        )
        engines = [item for item in VALID_ENGINES if item in found]
    else:
        engines = list(dict.fromkeys(engines))
    if not terminals:
        found = set(
            db.scalars(
                select(models.Snapshot.terminal)
                .where(models.Snapshot.run_id == run.id)
                .distinct()
            ).all()
        )
        terminals = [item for item in VALID_TERMINALS if item in found]
    else:
        terminals = list(dict.fromkeys(terminals))
    engines = sorted(engines, key=VALID_ENGINES.index)
    terminals = sorted(terminals, key=VALID_TERMINALS.index)
    return engines, terminals


def retest_publication(
    db: Session, publication_id: str
) -> tuple[models.MonitoringRun, models.Job, bool]:
    """发起复测；返回 (run, job, created)。重复调用返回同一 run（created=False）。"""
    publication = get_publication_or_404(db, publication_id)
    if publication.status != "published" or not publication.corpus_version_id:
        raise MonitoringError(409, "publication is not published")

    if publication.retest_run_id:
        run = db.get(models.MonitoringRun, publication.retest_run_id)
        if run is not None:
            job = db.get(models.Job, publication.retest_job_id or run.id)
            if job is None:
                job = db.get(models.Job, run.id)
            if job is not None:
                return run, job, False
            raise MonitoringError(409, "retest job not found")

    draft = db.get(models.Draft, publication.draft_id)
    if draft is None or draft.workbench_id != publication.workbench_id:
        raise MonitoringError(409, "draft not found for publication")

    baseline = _resolve_baseline(db, publication, draft)
    if baseline is None:
        raise MonitoringError(409, "baseline run not determined")
    engines, terminals = _baseline_slots(db, baseline)
    if not engines or not terminals:
        raise MonitoringError(409, "baseline engines/terminals not determined")

    try:
        job, run, created = create_monitor_job(
            db,
            workbench_id=publication.workbench_id,
            corpus_version_id=publication.corpus_version_id,
            question_ids=[draft.question_id],
            engines=engines,
            terminals=terminals,
            samples=1,
            idempotency_key=f"publication-retest-{publication.id}",
        )
    except MonitoringError as exc:
        if exc.status_code == 422:
            raise MonitoringError(409, exc.detail) from exc
        raise

    publication.retest_run_id = run.id
    publication.retest_job_id = job.id
    db.commit()
    db.refresh(publication)
    return run, job, created


# ---------------------------------------------------------------------------
# 前后对比
# ---------------------------------------------------------------------------


def _bootstrap_delta_ci(
    before_values: list[float], after_values: list[float], seed_key: str
) -> tuple[float, float, float]:
    """独立重采样 before/after 的 delta 95% percentile CI（百分点）。"""
    before_count = len(before_values)
    after_count = len(after_values)
    if before_count == 0 or after_count == 0:
        return 0.0, 0.0, 0.0
    before_mean = sum(before_values) / before_count
    after_mean = sum(after_values) / after_count
    point = round((after_mean - before_mean) * 100, 1)
    if before_count <= 1 and after_count <= 1:
        return point, point, point

    rng = random.Random(_seed(seed_key))
    deltas: list[float] = []
    for _ in range(BOOTSTRAP_ITERATIONS):
        before_total = 0.0
        for _ in range(before_count):
            before_total += before_values[rng.randrange(before_count)]
        after_total = 0.0
        for _ in range(after_count):
            after_total += after_values[rng.randrange(after_count)]
        deltas.append(
            (after_total / after_count - before_total / before_count) * 100
        )
    deltas.sort()
    low = round(_percentile(deltas, BOOTSTRAP_ALPHA / 2), 1)
    high = round(_percentile(deltas, 1 - BOOTSTRAP_ALPHA / 2), 1)
    return point, low, high


def build_comparison(db: Session, publication_id: str) -> ComparisonOut:
    publication = get_publication_or_404(db, publication_id)
    if not publication.retest_run_id:
        raise MonitoringError(409, "retest has not been started")
    retest = db.get(models.MonitoringRun, publication.retest_run_id)
    if retest is None:
        raise MonitoringError(409, "retest run not found")
    if retest.status != "succeeded":
        raise MonitoringError(409, "retest run has not succeeded")
    draft = db.get(models.Draft, publication.draft_id)
    if draft is None:
        raise MonitoringError(409, "draft not found for publication")
    baseline = _resolve_baseline(db, publication, draft)
    if baseline is None:
        raise MonitoringError(409, "baseline run not determined")
    if baseline.status != "succeeded":
        raise MonitoringError(409, "baseline run has not succeeded")
    if baseline.id == retest.id:
        raise MonitoringError(409, "baseline and retest run are identical")

    brand = get_self_brand(db, publication.workbench_id)
    if brand is None:
        raise MonitoringError(409, "workbench has no self brand")

    before_rows = _snapshot_values(db, baseline.id, brand.name)
    after_rows = _snapshot_values(db, retest.id, brand.name)

    before: dict[str, MetricOut] = {}
    after: dict[str, MetricOut] = {}
    delta: dict[str, ComparisonDeltaOut] = {}
    for name in METRIC_NAMES:
        before_values = [row[name] for _, row in before_rows]
        after_values = [row[name] for _, row in after_rows]
        value_before, low_before, high_before = _bootstrap_mean_ci(
            before_values, f"{baseline.id}|{brand.name}|all|{name}"
        )
        value_after, low_after, high_after = _bootstrap_mean_ci(
            after_values, f"{retest.id}|{brand.name}|all|{name}"
        )
        before[name] = MetricOut(
            metric_name=name,
            value=value_before,
            ci_low=low_before,
            ci_high=high_before,
            sample_count=len(before_values),
        )
        after[name] = MetricOut(
            metric_name=name,
            value=value_after,
            ci_low=low_after,
            ci_high=high_after,
            sample_count=len(after_values),
        )
        point, low, high = _bootstrap_delta_ci(
            before_values,
            after_values,
            f"{baseline.id}|{retest.id}|{brand.name}|{name}|delta",
        )
        delta[name] = ComparisonDeltaOut(
            value=point,
            ci_low=low,
            ci_high=high,
            significant=low > 0 or high < 0,
        )

    return ComparisonOut(
        baseline_run_id=baseline.id,
        retest_run_id=retest.id,
        brand_name=brand.name,
        before=before,
        after=after,
        delta=delta,
        sample_count_before=len(before_rows),
        sample_count_after=len(after_rows),
    )


# ---------------------------------------------------------------------------
# 归因
# ---------------------------------------------------------------------------


def build_attribution(db: Session, run_id: str) -> AttributionOut:
    run = db.get(models.MonitoringRun, run_id)
    if run is None:
        raise MonitoringError(404, "run not found")

    total_citations = db.scalar(
        select(func.count(models.Citation.id))
        .join(models.Snapshot, models.Citation.snapshot_id == models.Snapshot.id)
        .where(models.Snapshot.run_id == run_id)
    ) or 0

    rows = db.execute(
        select(
            models.Publication,
            models.Citation.quote,
            models.Citation.snapshot_id,
            models.Citation.id,
        )
        .join(
            models.Snapshot, models.Citation.snapshot_id == models.Snapshot.id
        )
        .join(
            models.Publication,
            models.Publication.document_id == models.Citation.document_id,
        )
        .where(models.Snapshot.run_id == run_id)
        .order_by(
            models.Publication.created_at,
            models.Publication.id,
            models.Snapshot.engine,
            models.Snapshot.terminal,
            models.Snapshot.sample_index,
            models.Citation.id,
        )
    ).all()

    aggregated: dict[str, dict[str, Any]] = {}
    for publication, quote, snapshot_id, _citation_id in rows:
        item = aggregated.get(publication.id)
        if item is None:
            item = {
                "publication": publication,
                "citation_count": 0,
                "snapshot_ids": set(),
                "quote": quote,
            }
            aggregated[publication.id] = item
        item["citation_count"] += 1
        item["snapshot_ids"].add(snapshot_id)

    items: list[AttributionItemOut] = []
    for item in aggregated.values():
        publication = item["publication"]
        draft = db.get(models.Draft, publication.draft_id)
        question_id = draft.question_id if draft is not None else ""
        question = (
            db.get(models.Question, question_id) if question_id else None
        )
        items.append(
            AttributionItemOut(
                publication_id=publication.id,
                draft_id=publication.draft_id,
                channel=publication.channel,
                question_id=question_id,
                question=question.text if question is not None else "",
                citation_count=item["citation_count"],
                snapshot_count=len(item["snapshot_ids"]),
                quote=item["quote"],
            )
        )

    return AttributionOut(
        run_id=run_id,
        total_citations=total_citations,
        attributed_citations=len(rows),
        items=items,
    )