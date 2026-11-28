"""真实网页抓取与正文入库服务（含 SSRF 校验 + 不可变 CorpusVersion 增量构建）。"""

from __future__ import annotations

import ipaddress
import re
import socket
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Sequence
from urllib.parse import urljoin, urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models
from ..monitoring import MonitoringError, get_workbench_or_404
from .chunker import Block, chunk_blocks, score_structure
from .embedding import embed_text
from .ingest import ALLOWED_SOURCE_TYPES, parse_html, parse_markdown

_DEFAULT_AUTHORITY: dict[str, float] = {
    "owned": 0.85,
    "media": 0.80,
    "third_party": 0.75,
    "qa": 0.70,
    "competitor": 0.65,
}
_MAX_FETCH_BYTES = 1_500_000
_MAX_REDIRECTS = 3
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_http_url(url: str, *, resolve_dns: bool = True) -> str:
    """校验 HTTP(S) URL 合法性并拦截回环、内网、链路本地地址以防 SSRF。"""
    clean = (url or "").strip()
    if not clean:
        raise MonitoringError(422, "url must not be empty")
    parsed = urlparse(clean)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise MonitoringError(422, f"unsupported url scheme: {parsed.scheme!r}")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise MonitoringError(422, "url hostname is missing")
    if host in {"localhost", "0.0.0.0", "::", "::1"} or host.endswith(".local"):
        raise MonitoringError(422, f"forbidden internal host: {host}")
    if _is_forbidden_ip(host):
        raise MonitoringError(422, f"forbidden internal IP address: {host}")

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        except OSError as exc:
            raise MonitoringError(422, f"failed to resolve url host {host}: {exc}") from exc
        for info in infos:
            addr = info[4][0]
            if _is_forbidden_ip(addr):
                raise MonitoringError(
                    422, f"url host {host} resolved to forbidden internal address"
                )
    return clean


class _TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_title = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        if tag.lower() == "title":
            self._in_title = True

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data):  # noqa: ANN001
        if self._in_title:
            self.parts.append(data)


def _extract_html_title(raw_html: str) -> str:
    parser = _TitleParser()
    try:
        parser.feed(raw_html)
        parser.close()
    except Exception:  # noqa: BLE001
        return ""
    return re.sub(r"\s+", " ", "".join(parser.parts)).strip()


def _fallback_html_text(raw_html: str) -> str:
    cleaned = re.sub(
        r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html or ""
    )
    cleaned = _TAG_STRIP_RE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def fetch_url_content(
    url: str,
    *,
    timeout: float = 15.0,
    transport: httpx.BaseTransport | None = None,
) -> tuple[str, list[Block], str]:
    """抓取公开 HTTP(S) 网页并解析出 (title, blocks, raw_text)。"""
    current = validate_public_http_url(url, resolve_dns=(transport is None))
    headers = {
        "User-Agent": "GEO-Lens-Bot/1.0 (+https://github.com/geo-lens)",
        "Accept": "text/html,application/xhtml+xml,text/plain,text/markdown;q=0.9,*/*;q=0.8",
    }
    response: httpx.Response | None = None
    try:
        with httpx.Client(
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            for _ in range(_MAX_REDIRECTS + 1):
                response = client.get(current, headers=headers)
                if response.status_code in {301, 302, 303, 307, 308}:
                    loc = response.headers.get("location")
                    if not loc:
                        break
                    current = validate_public_http_url(
                        urljoin(current, loc), resolve_dns=(transport is None)
                    )
                    continue
                break
    except MonitoringError:
        raise
    except httpx.TimeoutException as exc:
        raise MonitoringError(504, f"fetching url timed out: {current}") from exc
    except httpx.RequestError as exc:
        raise MonitoringError(502, f"failed to fetch url {current}: {exc}") from exc

    if response is None or response.status_code >= 400:
        code = response.status_code if response is not None else 502
        raise MonitoringError(
            422 if code in {400, 403, 404} else 502,
            f"target url returned HTTP {code}: {current}",
        )

    raw_bytes = response.content[:_MAX_FETCH_BYTES]
    text = raw_bytes.decode(response.encoding or "utf-8", errors="replace")
    ctype = (response.headers.get("content-type") or "").lower()

    if "html" in ctype or "<html" in text[:400].lower() or "<body" in text[:800].lower():
        title = _extract_html_title(text)
        blocks = parse_html(text)
        if not blocks:
            fallback = _fallback_html_text(text)
            if fallback:
                blocks = [Block(kind="paragraph", text=fallback[:12000])]
        raw_text = "\n\n".join(b.text for b in blocks).strip()
    else:
        title = ""
        blocks = parse_markdown(text)
        raw_text = text.strip()

    if len(raw_text) < 20:
        raise MonitoringError(
            422,
            f"fetched url {current} yielded insufficient readable text; please paste content manually",
        )
    if not title:
        title = next(
            (b.text[:80] for b in blocks if b.kind == "heading"),
            urlparse(current).netloc or current,
        )
    return title, blocks, raw_text


def _copy_retained_documents(
    db: Session,
    *,
    parent_version_id: str,
    target_version_id: str,
    skip_urls: set[str],
) -> None:
    documents = db.scalars(
        select(models.Document)
        .where(models.Document.version_id == parent_version_id)
        .order_by(models.Document.created_at, models.Document.id)
    ).all()
    for doc in documents:
        if doc.url in skip_urls:
            continue
        chunks = db.scalars(
            select(models.Chunk)
            .where(models.Chunk.document_id == doc.id)
            .order_by(models.Chunk.position, models.Chunk.id)
        ).all()
        copied_doc = models.Document(
            id=str(uuid.uuid4()),
            version_id=target_version_id,
            url=doc.url,
            title=doc.title,
            source_type=doc.source_type,
            authority=doc.authority,
            published_at=doc.published_at,
            content=doc.content,
            created_at=doc.created_at,
        )
        db.add(copied_doc)
        db.flush()
        for chunk in chunks:
            db.add(
                models.Chunk(
                    id=str(uuid.uuid4()),
                    document_id=copied_doc.id,
                    text=chunk.text,
                    position=chunk.position,
                    structure=chunk.structure,
                    embedding=chunk.embedding,
                    created_at=chunk.created_at,
                )
            )


def ingest_corpus_items(
    db: Session,
    *,
    workbench_id: str,
    items: Sequence[dict],
    version_name: str | None = None,
    reason: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """抓取真实网页或接收直填正文，构建不可变新 CorpusVersion 并切分入库。"""
    get_workbench_or_404(db, workbench_id)
    if not items:
        raise MonitoringError(422, "items must not be empty")

    prepared: list[dict] = []
    for raw in items:
        source_type = str(raw.get("source_type") or "owned").strip()
        if source_type not in ALLOWED_SOURCE_TYPES:
            raise MonitoringError(422, f"invalid source_type: {source_type}")
        authority_val = raw.get("authority")
        authority = (
            float(authority_val)
            if authority_val is not None
            else _DEFAULT_AUTHORITY[source_type]
        )
        raw_url = str(raw.get("url") or "").strip()
        raw_content = str(raw.get("content") or "").strip()
        raw_title = str(raw.get("title") or "").strip()

        if not raw_url and not raw_content:
            raise MonitoringError(422, "each item requires url or content")

        if raw_content:
            if raw_url:
                url = validate_public_http_url(raw_url, resolve_dns=False)
            else:
                url = f"https://docs.internal/{workbench_id[:8]}/{uuid.uuid4().hex[:8]}"
            blocks = (
                parse_html(raw_content)
                if "<p" in raw_content.lower() or "<html" in raw_content.lower()
                else parse_markdown(raw_content)
            )
            if not blocks:
                blocks = [Block(kind="paragraph", text=raw_content)]
            title = raw_title or next(
                (b.text[:80] for b in blocks if b.kind == "heading"),
                urlparse(url).netloc or "自定义文档",
            )
            body_text = raw_content
        else:
            fetched_title, blocks, body_text = fetch_url_content(
                raw_url, transport=transport
            )
            url = validate_public_http_url(raw_url, resolve_dns=False)
            title = raw_title or fetched_title

        draft_chunks = chunk_blocks(title, blocks)
        if not draft_chunks:
            fallback_text = f"{title}\n{body_text}".strip()[:1200]
            draft_chunks_data = [
                (fallback_text, 0, score_structure(fallback_text, title))
            ]
        else:
            draft_chunks_data = [
                (dc.text, dc.position, dc.structure) for dc in draft_chunks
            ]

        prepared.append(
            {
                "url": url,
                "title": title,
                "source_type": source_type,
                "authority": authority,
                "content": body_text,
                "chunks": draft_chunks_data,
            }
        )

    now = _now()
    parent = db.scalar(
        select(models.CorpusVersion)
        .where(models.CorpusVersion.workbench_id == workbench_id)
        .order_by(
            models.CorpusVersion.created_at.desc(),
            models.CorpusVersion.id.desc(),
        )
        .limit(1)
    )
    resolved_version_name = (
        (version_name or "").strip()
        or f"ingest-{now.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
    )
    version = models.CorpusVersion(
        id=str(uuid.uuid4()),
        workbench_id=workbench_id,
        name=resolved_version_name,
        parent_id=parent.id if parent is not None else None,
        reason=(reason or "").strip() or f"真实网页/文档入库（{len(prepared)} 篇）",
        created_at=now,
    )
    db.add(version)
    db.flush()

    if parent is not None:
        _copy_retained_documents(
            db,
            parent_version_id=parent.id,
            target_version_id=version.id,
            skip_urls={item["url"] for item in prepared},
        )

    chunks_created = 0
    doc_summaries: list[dict] = []
    for item in prepared:
        doc = models.Document(
            id=str(uuid.uuid4()),
            version_id=version.id,
            url=item["url"],
            title=item["title"],
            source_type=item["source_type"],
            authority=item["authority"],
            published_at=now,
            content=item["content"],
            created_at=now,
        )
        db.add(doc)
        db.flush()
        for text, pos, structure in item["chunks"]:
            db.add(
                models.Chunk(
                    id=str(uuid.uuid4()),
                    document_id=doc.id,
                    text=text,
                    position=pos,
                    structure=structure,
                    embedding=embed_text(text),
                    created_at=now,
                )
            )
            chunks_created += 1
        doc_summaries.append(
            {
                "document_id": doc.id,
                "url": doc.url,
                "title": doc.title,
                "source_type": doc.source_type,
                "authority": doc.authority,
                "chunk_count": len(item["chunks"]),
            }
        )

    db.commit()
    return {
        "workbench_id": workbench_id,
        "version_id": version.id,
        "version_name": version.name,
        "documents_added": len(doc_summaries),
        "chunks_created": chunks_created,
        "documents": doc_summaries,
    }


__all__ = [
    "fetch_url_content",
    "ingest_corpus_items",
    "validate_public_http_url",
]
