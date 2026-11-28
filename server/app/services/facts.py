"""品牌事实库（契约 01 §2 brand_facts / 契约 02 §3A brand-facts 端点）。

边界：
- 只从该工作台**最新语料版本**的 `source_type=owned` 片段抽取事实；不读快照/轨迹。
- 事实文本按 `(workbench_id, source_chunk_id, text)` 幂等；手工事实（无 chunk）
  靠服务层按 `(workbench_id, text)` 查重（PostgreSQL 唯一约束对 NULL 不生效）。
- 单事务一次提交；错误用 `MonitoringError`，由 API 层转 HTTPException。
"""

from __future__ import annotations

import re
from typing import Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models
from ..schemas import FACT_STATUSES, FACT_TYPES, MAX_FACT_TEXT_CHARS
from .llm import (
    FACT_EXTRACT_SCHEMA,
    LLMError,
    build_fact_extract_messages,
    get_llm_provider,
    validate_fact_extract_payload,
)
from .monitoring import MonitoringError, get_self_brand, get_workbench_or_404

SOURCE_OWNED_DOCUMENTS = "owned_documents"

# 契约 02 §3A：fact_type 推断规则，顺序即优先级。
FACT_TYPE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("price", ("收费", "价格", "定价", "免费", "元")),
    ("case", ("案例", "客户", "课题组使用")),
    ("faq", ("FAQ", "常见问题", "怎么", "如何")),
    ("policy", ("政策", "退款", "隐私", "条款")),
)

# 每个 chunk 至少 1 条事实；句子过长时截断，避免超过 btree 唯一索引行上限。
MAX_FACTS_PER_CHUNK = 3
MAX_FACT_SOURCE_CHARS = 300
MIN_FACT_SENTENCE_CHARS = 8

_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")


def infer_fact_type(text: str) -> str:
    lower = (text or "").lower()
    for fact_type, keywords in FACT_TYPE_KEYWORDS:
        if any(keyword.lower() in lower for keyword in keywords):
            return fact_type
    return "product"


def extract_fact_texts(chunk_text: str) -> list[str]:
    """把一个 owned chunk 拆成 1–3 条事实文本（确定性、长度受限）。"""
    clean = " ".join((chunk_text or "").split())
    if not clean:
        return []
    facts: list[str] = []
    for sentence in _SENTENCE_RE.findall(clean):
        candidate = sentence.strip()
        if len(candidate) < MIN_FACT_SENTENCE_CHARS:
            continue
        candidate = candidate[:MAX_FACT_SOURCE_CHARS].strip()
        if candidate and candidate not in facts:
            facts.append(candidate)
        if len(facts) >= MAX_FACTS_PER_CHUNK:
            break
    if not facts:
        facts.append(clean[:MAX_FACT_SOURCE_CHARS].strip())
    return facts


def fact_payload(fact: models.BrandFact) -> dict:
    return {
        "fact_id": fact.id,
        "text": fact.text,
        "fact_type": fact.fact_type,
        "source_document_id": fact.source_document_id,
        "source_chunk_id": fact.source_chunk_id,
        "created_at": fact.created_at,
    }


def list_facts(
    db: Session,
    *,
    workbench_id: str,
    status: str = "active",
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    get_workbench_or_404(db, workbench_id)
    if status not in FACT_STATUSES:
        raise MonitoringError(422, "invalid fact status")
    filters = [
        models.BrandFact.workbench_id == workbench_id,
        models.BrandFact.status == status,
    ]
    total = int(
        db.scalar(
            select(func.count()).select_from(models.BrandFact).where(*filters)
        )
        or 0
    )
    rows = db.scalars(
        select(models.BrandFact)
        .where(*filters)
        .order_by(models.BrandFact.created_at.asc(), models.BrandFact.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return total, [fact_payload(fact) for fact in rows]


def _latest_version(db: Session, workbench_id: str) -> models.CorpusVersion | None:
    return db.scalar(
        select(models.CorpusVersion)
        .where(models.CorpusVersion.workbench_id == workbench_id)
        .order_by(
            models.CorpusVersion.created_at.desc(), models.CorpusVersion.id.desc()
        )
        .limit(1)
    )


def _known_keys(
    db: Session, workbench_id: str
) -> tuple[set[tuple[str, str]], set[str]]:
    """返回 (chunk 事实键集合, 无 chunk 的手工事实文本集合)。"""
    rows = db.execute(
        select(models.BrandFact.source_chunk_id, models.BrandFact.text).where(
            models.BrandFact.workbench_id == workbench_id
        )
    ).all()
    chunk_keys: set[tuple[str, str]] = set()
    manual_texts: set[str] = set()
    for chunk_id, fact_text in rows:
        if chunk_id is None:
            manual_texts.add(fact_text)
        else:
            chunk_keys.add((chunk_id, fact_text))
    return chunk_keys, manual_texts


def _import_owned_documents(db: Session, workbench_id: str) -> dict[str, int]:
    version = _latest_version(db, workbench_id)
    if version is None:
        raise MonitoringError(422, "no owned chunks in latest corpus version")
    rows = db.execute(
        select(models.Chunk, models.Document)
        .join(models.Document, models.Chunk.document_id == models.Document.id)
        .where(
            models.Document.version_id == version.id,
            models.Document.source_type == "owned",
        )
        .order_by(
            models.Document.created_at,
            models.Document.id,
            models.Chunk.position,
            models.Chunk.id,
        )
    ).all()
    if not rows:
        raise MonitoringError(422, "no owned chunks in latest corpus version")

    chunk_keys, _manual_texts = _known_keys(db, workbench_id)
    created = 0
    skipped = 0
    for chunk, document in rows:
        for fact_text in extract_fact_texts(chunk.text):
            if not fact_text:
                continue
            key = (chunk.id, fact_text)
            if key in chunk_keys:
                skipped += 1
                continue
            chunk_keys.add(key)
            db.add(
                models.BrandFact(
                    workbench_id=workbench_id,
                    text=fact_text,
                    fact_type=infer_fact_type(fact_text),
                    source_document_id=document.id,
                    source_chunk_id=chunk.id,
                    status="active",
                )
            )
            created += 1
    try:
        db.commit()
    except IntegrityError as exc:  # 并发导入：整批回滚，由调用方重试
        db.rollback()
        raise MonitoringError(409, "duplicate brand fact in import batch") from exc
    return {"created": created, "skipped": skipped, "total": created + skipped}


def _chunk_document_map(
    db: Session, workbench_id: str, chunk_ids: Sequence[str]
) -> dict[str, str]:
    """校验手工事实的 source_chunk_id 属于该工作台，返回 chunk -> document。"""
    if not chunk_ids:
        return {}
    rows = db.execute(
        select(models.Chunk.id, models.Document.id)
        .join(models.Document, models.Chunk.document_id == models.Document.id)
        .join(
            models.CorpusVersion,
            models.Document.version_id == models.CorpusVersion.id,
        )
        .where(
            models.Chunk.id.in_(list(dict.fromkeys(chunk_ids))),
            models.CorpusVersion.workbench_id == workbench_id,
        )
    ).all()
    return {chunk_id: document_id for chunk_id, document_id in rows}


def _import_manual(
    db: Session, workbench_id: str, items: Sequence[dict]
) -> dict[str, int]:
    chunk_ids = [
        item.get("source_chunk_id")
        for item in items
        if item.get("source_chunk_id") is not None
    ]
    chunk_map = _chunk_document_map(db, workbench_id, chunk_ids)

    chunk_keys, manual_texts = _known_keys(db, workbench_id)
    created = 0
    skipped = 0
    for item in items:
        text = (item.get("text") or "").strip()
        fact_type = item.get("fact_type")
        source_chunk_id = item.get("source_chunk_id")
        if not text:
            raise MonitoringError(422, "fact text must not be empty")
        if len(text) > MAX_FACT_TEXT_CHARS:
            raise MonitoringError(422, "fact text is too long")
        if fact_type not in FACT_TYPES:
            raise MonitoringError(422, "invalid fact_type")
        source_document_id: str | None = None
        if source_chunk_id is not None:
            source_document_id = chunk_map.get(source_chunk_id)
            if source_document_id is None:
                raise MonitoringError(
                    422, "source_chunk_id not found in workbench"
                )
            key = (source_chunk_id, text)
            if key in chunk_keys:
                skipped += 1
                continue
            chunk_keys.add(key)
        else:
            if text in manual_texts:
                skipped += 1
                continue
            manual_texts.add(text)
        db.add(
            models.BrandFact(
                workbench_id=workbench_id,
                text=text,
                fact_type=fact_type,
                source_document_id=source_document_id,
                source_chunk_id=source_chunk_id,
                status="active",
            )
        )
        created += 1
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise MonitoringError(409, "duplicate brand fact in import batch") from exc
    return {"created": created, "skipped": skipped, "total": created + skipped}


def import_facts(
    db: Session,
    *,
    workbench_id: str,
    source: str | None = None,
    items: Sequence[dict] | None = None,
) -> dict[str, int]:
    """两种导入形态二选一：owned_documents 自动抽取，或 items 手工补录。"""
    get_workbench_or_404(db, workbench_id)
    if (source is None) == (items is None):
        raise MonitoringError(422, "provide exactly one of source or items")
    if source is not None:
        if source != SOURCE_OWNED_DOCUMENTS:
            raise MonitoringError(422, "unsupported import source")
        return _import_owned_documents(db, workbench_id)
    if not items:
        raise MonitoringError(422, "items must not be empty")
    return _import_manual(db, workbench_id, items)


def extract_facts_with_llm(
    db: Session,
    *,
    workbench_id: str,
    max_chunks: int = 8,
) -> dict:
    """调用已配置 LLM（如 DeepSeek）从 owned 文档片段提炼结构化 BrandFact 并幂等落库。"""
    get_workbench_or_404(db, workbench_id)
    version = _latest_version(db, workbench_id)
    if version is None:
        raise MonitoringError(422, "no corpus version in workbench")
    rows = db.execute(
        select(models.Chunk, models.Document)
        .join(models.Document, models.Chunk.document_id == models.Document.id)
        .where(
            models.Document.version_id == version.id,
            models.Document.source_type == "owned",
        )
        .order_by(
            models.Document.created_at.desc(),
            models.Chunk.position.asc(),
            models.Chunk.id.asc(),
        )
        .limit(max(1, min(20, int(max_chunks))))
    ).all()
    if not rows:
        raise MonitoringError(422, "no owned chunks in latest corpus version")

    self_brand = get_self_brand(db, workbench_id)
    brand_name = self_brand.name if self_brand else "当前品牌"
    chunk_inputs = [
        {"chunk_id": chunk.id, "title": doc.title, "text": chunk.text}
        for chunk, doc in rows
    ]
    chunk_to_doc = {chunk.id: doc.id for chunk, doc in rows}

    try:
        provider = get_llm_provider()
        response = provider.chat(
            build_fact_extract_messages(brand=brand_name, chunks=chunk_inputs),
            response_schema=FACT_EXTRACT_SCHEMA,
            temperature=0.1,
            call_site="fact_extract",
            validator=validate_fact_extract_payload,
        )
    except LLMError as exc:
        raise MonitoringError(502, f"llm fact extraction failed: {exc}") from exc

    extracted = list((response.parsed or {}).get("facts") or [])
    chunk_keys, _manual_texts = _known_keys(db, workbench_id)
    created = 0
    skipped = 0
    for item in extracted:
        text = " ".join(str(item.get("text") or "").split()).strip()
        chunk_id = str(item.get("source_chunk_id") or "").strip()
        fact_type = str(item.get("fact_type") or "product").strip()
        if fact_type not in FACT_TYPES:
            fact_type = infer_fact_type(text)
        if not text or chunk_id not in chunk_to_doc:
            skipped += 1
            continue
        text = text[:MAX_FACT_TEXT_CHARS]
        key = (chunk_id, text)
        if key in chunk_keys:
            skipped += 1
            continue
        chunk_keys.add(key)
        db.add(
            models.BrandFact(
                workbench_id=workbench_id,
                text=text,
                fact_type=fact_type,
                source_document_id=chunk_to_doc[chunk_id],
                source_chunk_id=chunk_id,
                status="active",
            )
        )
        created += 1

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise MonitoringError(409, "duplicate brand fact in extract batch") from exc

    return {
        "created": created,
        "skipped": skipped,
        "total": created + skipped,
        "model": response.model,
    }


__all__ = [
    "FACT_TYPE_KEYWORDS",
    "SOURCE_OWNED_DOCUMENTS",
    "extract_fact_texts",
    "extract_facts_with_llm",
    "fact_payload",
    "import_facts",
    "infer_fact_type",
    "list_facts",
]