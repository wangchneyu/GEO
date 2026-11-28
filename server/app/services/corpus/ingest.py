"""演示语料入库：解析 data/demo_site 下的 HTML/Markdown，写 documents 与 chunks。

范围与边界：
- 只使用标准库解析（HTMLParser），不依赖网络、不抓取真实站点；
- 向量用 `embedding.embed_text`（local-hash-v1，1024 维 JSON list[float]），不用 pgvector；
- 语料版本不可变：内容未变时复用同一 `demo-v2` 版本；内容或元数据变化时
  新建 `demo-v2-<content_hash>` 版本，旧版本、旧片段和已有快照引用保持不变。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import models
from . import ensure_demo_seed
from .chunker import (
    MAX_CHUNK_CHARS,
    MIN_CHUNK_CHARS,
    Block,
    chunk_blocks,
)
from .embedding import EMBEDDING_DIM, EMBEDDING_MODEL, embed_text

DATA_DIR = Path(__file__).resolve().parents[4] / "data" / "demo_site"
DEMO_V2_VERSION = "demo-v2"
DEMO_V2_REASON = (
    "A1 演示语料：协研台 7 页 + 竞品 4×2 页 + 第三方 7 篇；"
    "向量为 local-hash-v1 本地哈希，非真实语义 embedding"
)
ALLOWED_SOURCE_TYPES = {"owned", "competitor", "third_party", "qa", "media"}
ALLOWED_INTENTS = {"场景词", "对比词", "品牌词", "通用词"}


@dataclass(frozen=True)
class DocumentSpec:
    file: str
    url: str
    title: str
    source_type: str
    authority: float
    published_days_ago: int | None = None
    brand: str | None = None


@dataclass(frozen=True)
class BrandSpec:
    name: str
    aliases: tuple[str, ...]
    is_self: bool = False


@dataclass
class ParsedDocument:
    spec: DocumentSpec
    blocks: list[Block]
    content: str


@dataclass
class IngestReport:
    workbench_id: str
    workbench_name: str
    version_id: str
    version_name: str
    version_created: bool
    documents_total: int
    documents_created: int
    documents_reused: int
    documents_updated: int
    documents_stale: int
    chunks_total: int
    chunks_created: int
    questions_total: int
    questions_created: int
    source_types: dict[str, int]
    embedding_dim: int
    embedding_model: str
    documents: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class _HTMLExtractor(HTMLParser):
    """把简单静态 HTML 解析为标题/段落/列表/表格块。"""

    _HEADINGS = {"h1": 1, "h2": 2, "h3": 3}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self._buffer: list[str] | None = None
        self._kind: str | None = None
        self._level = 0
        self._skip_depth = 0
        self._cell_buffer: list[str] | None = None
        self._row_cells: list[str] | None = None

    def _start_block(self, kind: str, level: int = 0) -> None:
        self._buffer = []
        self._kind = kind
        self._level = level

    def _flush_block(self) -> None:
        if self._buffer is None:
            return
        text = re.sub(r"\s+", " ", "".join(self._buffer)).strip()
        if text and self._kind:
            self.blocks.append(Block(kind=self._kind, text=text, level=self._level))
        self._buffer = None
        self._kind = None
        self._level = 0

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        tag = tag.lower()
        if tag in {"script", "style"}:
            self._skip_depth += 1
        elif tag in self._HEADINGS:
            self._start_block("heading", self._HEADINGS[tag])
        elif tag == "p":
            self._start_block("paragraph")
        elif tag == "li":
            self._start_block("list")
        elif tag == "tr":
            self._row_cells = []
        elif tag in {"td", "th"}:
            self._cell_buffer = []

    def handle_endtag(self, tag):  # noqa: ANN001
        tag = tag.lower()
        if tag in {"script", "style"}:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in {"h1", "h2", "h3", "p", "li"}:
            self._flush_block()
        elif tag in {"td", "th"}:
            if self._cell_buffer is not None and self._row_cells is not None:
                cell = re.sub(r"\s+", " ", "".join(self._cell_buffer)).strip()
                if cell:
                    self._row_cells.append(cell)
            self._cell_buffer = None
        elif tag == "tr":
            if self._row_cells:
                self.blocks.append(
                    Block(kind="table", text=" | ".join(self._row_cells))
                )
            self._row_cells = None

    def handle_data(self, data):  # noqa: ANN001
        if self._skip_depth:
            return
        if self._cell_buffer is not None:
            self._cell_buffer.append(data)
        elif self._buffer is not None:
            self._buffer.append(data)


def parse_html(text: str) -> list[Block]:
    parser = _HTMLExtractor()
    parser.feed(text)
    parser.close()
    return parser.blocks


_MD_LIST_RE = re.compile(r"^\s*(?:[-*•·]|\d+[.、)）])\s+")
_MD_HEADING_RE = re.compile(r"^(#{1,3})\s+(.*)$")
_MD_TABLE_SEPARATOR_RE = re.compile(r"^[\s|:-]+$")


def parse_markdown(text: str) -> list[Block]:
    blocks: list[Block] = []
    paragraph: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            merged = re.sub(r"\s+", " ", " ".join(paragraph)).strip()
            if merged:
                blocks.append(Block(kind="paragraph", text=merged))
            paragraph.clear()

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            continue
        heading_match = _MD_HEADING_RE.match(stripped)
        if heading_match:
            flush_paragraph()
            blocks.append(
                Block(
                    kind="heading",
                    text=heading_match.group(2).strip(),
                    level=len(heading_match.group(1)),
                )
            )
            continue
        if "|" in stripped:
            if _MD_TABLE_SEPARATOR_RE.match(stripped):
                continue
            flush_paragraph()
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            blocks.append(Block(kind="table", text=" | ".join(cells)))
            continue
        if _MD_LIST_RE.match(stripped):
            flush_paragraph()
            blocks.append(
                Block(kind="list", text=_MD_LIST_RE.sub("", stripped).strip())
            )
            continue
        paragraph.append(stripped)

    flush_paragraph()
    return blocks


def parse_source_file(path: Path) -> list[Block]:
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix in {".html", ".htm"}:
        return parse_html(text)
    if suffix in {".md", ".markdown"}:
        return parse_markdown(text)
    raise ValueError(f"unsupported demo source file: {path}")


def load_manifest(data_dir: Path | None = None) -> dict:
    directory = data_dir or DATA_DIR
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    _validate_manifest(manifest)
    return manifest


def _validate_manifest(manifest: dict) -> None:
    documents = manifest.get("documents") or []
    if not documents:
        raise ValueError("manifest.json 缺少 documents")
    seen_urls: set[str] = set()
    for entry in documents:
        for key in ("file", "url", "title", "source_type", "authority"):
            if key not in entry:
                raise ValueError(f"manifest 文档缺少字段 {key}: {entry}")
        if entry["source_type"] not in ALLOWED_SOURCE_TYPES:
            raise ValueError(f"未知 source_type: {entry['source_type']}")
        if not 0.0 <= float(entry["authority"]) <= 1.0:
            raise ValueError(f"authority 越界: {entry}")
        if entry["url"] in seen_urls:
            raise ValueError(f"manifest 中 url 重复: {entry['url']}")
        seen_urls.add(entry["url"])


def load_questions(data_dir: Path | None = None) -> list[dict]:
    directory = data_dir or DATA_DIR
    payload = json.loads((directory / "questions.json").read_text(encoding="utf-8"))
    questions = payload.get("questions") or []
    if not questions:
        raise ValueError("questions.json 缺少 questions")
    texts: set[str] = set()
    for item in questions:
        text = (item.get("text") or "").strip()
        intent = item.get("intent")
        if not text:
            raise ValueError(f"问题文本为空: {item}")
        if intent not in ALLOWED_INTENTS:
            raise ValueError(f"未知 intent: {intent}")
        if text in texts:
            raise ValueError(f"问题重复: {text}")
        texts.add(text)
    return questions


def _published_at(spec: DocumentSpec, now: datetime) -> datetime | None:
    if spec.published_days_ago is None:
        return None
    return now - timedelta(days=spec.published_days_ago)


def parse_document(data_dir: Path, spec: DocumentSpec) -> ParsedDocument:
    blocks = parse_source_file(data_dir / spec.file)
    content = "\n".join(block.text for block in blocks if block.text).strip()
    if not content:
        raise ValueError(f"文档解析后为空: {spec.file}")
    return ParsedDocument(spec=spec, blocks=blocks, content=content)


def _ensure_brands(db: Session, workbench_id: str, specs: list[BrandSpec]) -> None:
    existing = {
        brand.name: brand
        for brand in db.scalars(
            select(models.Brand).where(models.Brand.workbench_id == workbench_id)
        ).all()
    }
    for spec in specs:
        brand = existing.get(spec.name)
        if brand is None:
            brand = models.Brand(
                workbench_id=workbench_id,
                name=spec.name,
                aliases=list(spec.aliases),
                is_self=spec.is_self,
            )
            db.add(brand)
            existing[spec.name] = brand
            continue
        merged = list(brand.aliases or [])
        for alias in spec.aliases:
            if alias not in merged:
                merged.append(alias)
        brand.aliases = merged
        if spec.is_self:
            brand.is_self = True
    db.flush()


def _ensure_questions(db: Session, workbench_id: str, questions: list[dict]) -> tuple[int, int]:
    existing = {
        question.text: question
        for question in db.scalars(
            select(models.Question).where(models.Question.workbench_id == workbench_id)
        ).all()
    }
    created = 0
    for item in questions:
        text = item["text"].strip()
        question = existing.get(text)
        if question is None:
            question = models.Question(
                workbench_id=workbench_id, text=text, intent=item["intent"]
            )
            db.add(question)
            existing[text] = question
            created += 1
        elif question.intent != item["intent"]:
            question.intent = item["intent"]
    db.flush()
    return len(questions), created


def _chunk_documents(
    parsed: ParsedDocument,
) -> list[models.Chunk]:
    drafts = chunk_blocks(parsed.spec.title, parsed.blocks)
    chunks: list[models.Chunk] = []
    for draft in drafts:
        if not (MIN_CHUNK_CHARS <= len(draft.text) <= MAX_CHUNK_CHARS):
            raise ValueError(
                f"片段长度越界({len(draft.text)}): {parsed.spec.file} position={draft.position}"
            )
        embedding = embed_text(draft.text)
        if len(embedding) != EMBEDDING_DIM:
            raise ValueError(f"embedding 维度异常: {len(embedding)}")
        chunks.append(
            models.Chunk(
                text=draft.text,
                position=draft.position,
                structure=draft.structure,
                embedding=embedding,
            )
        )
    if not chunks:
        raise ValueError(f"文档未生成片段: {parsed.spec.file}")
    return chunks


def _specs_from_manifest(manifest: dict) -> list[DocumentSpec]:
    return [
        DocumentSpec(
            file=entry["file"],
            url=entry["url"],
            title=entry["title"],
            source_type=entry["source_type"],
            authority=float(entry["authority"]),
            published_days_ago=entry.get("published_days_ago"),
            brand=entry.get("brand"),
        )
        for entry in manifest["documents"]
    ]


def _parse_manifest_documents(
    data_dir: Path, manifest: dict
) -> list[ParsedDocument]:
    return [
        parse_document(data_dir, spec) for spec in _specs_from_manifest(manifest)
    ]


def _signature_payload(entries: list[dict]) -> str:
    entries = sorted(entries, key=lambda item: item["url"])
    encoded = json.dumps(
        entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _documents_signature(parsed_documents: list[ParsedDocument]) -> str:
    return _signature_payload(
        [
            {
                "url": parsed.spec.url,
                "title": parsed.spec.title,
                "source_type": parsed.spec.source_type,
                "authority": round(float(parsed.spec.authority), 6),
                "published_days_ago": parsed.spec.published_days_ago,
                "content": parsed.content,
            }
            for parsed in parsed_documents
        ]
    )


def _version_signature(db: Session, version: models.CorpusVersion) -> str:
    documents = db.scalars(
        select(models.Document).where(models.Document.version_id == version.id)
    ).all()
    entries = []
    for document in documents:
        if document.published_at is None:
            published_days_ago = None
        else:
            created_at = version.created_at
            published_at = document.published_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if published_at.tzinfo is None:
                published_at = published_at.replace(tzinfo=timezone.utc)
            published_days_ago = round(
                (created_at - published_at).total_seconds() / 86400
            )
        entries.append(
            {
                "url": document.url,
                "title": document.title,
                "source_type": document.source_type,
                "authority": round(float(document.authority), 6),
                "published_days_ago": published_days_ago,
                "content": document.content,
            }
        )
    return _signature_payload(entries)


def _ingest_documents(
    db: Session,
    version_id: str,
    parsed_documents: list[ParsedDocument],
    now: datetime,
) -> tuple[int, int]:
    existing = db.scalar(
        select(func.count(models.Document.id)).where(
            models.Document.version_id == version_id
        )
    )
    if existing:
        raise RuntimeError("demo corpus version is immutable; refusing to overwrite")

    created = 0
    chunks_created = 0
    for parsed in parsed_documents:
        chunks = _chunk_documents(parsed)
        document = models.Document(
            version_id=version_id,
            url=parsed.spec.url,
            title=parsed.spec.title,
            source_type=parsed.spec.source_type,
            authority=parsed.spec.authority,
            published_at=_published_at(parsed.spec, now),
            content=parsed.content,
        )
        db.add(document)
        db.flush()
        for chunk in chunks:
            chunk.document_id = document.id
            db.add(chunk)
        created += 1
        chunks_created += len(chunks)
    db.flush()
    return created, chunks_created


def _stale_document_count(
    db: Session,
    previous_version_id: str | None,
    parsed_documents: list[ParsedDocument],
) -> int:
    if previous_version_id is None:
        return 0
    previous_urls = set(
        db.scalars(
            select(models.Document.url).where(
                models.Document.version_id == previous_version_id
            )
        )
    )
    return len(previous_urls - {parsed.spec.url for parsed in parsed_documents})


def ingest_demo_site(
    db: Session,
    data_dir: Path | None = None,
    now: datetime | None = None,
) -> IngestReport:
    """幂等地构建 demo-v2：内容相同复用，内容变化另建版本；返回真实统计。"""
    directory = data_dir or DATA_DIR
    manifest = load_manifest(directory)
    questions = load_questions(directory)
    now = now or datetime.now(timezone.utc)

    ctx = ensure_demo_seed(db)
    workbench = db.get(models.Workbench, ctx.workbench_id)
    if workbench is None:
        raise RuntimeError("demo workbench missing")
    workbench_name = workbench.name

    brand_specs = [
        BrandSpec(
            name=item["name"],
            aliases=tuple(item.get("aliases") or [item["name"]]),
            is_self=bool(item.get("is_self", False)),
        )
        for item in manifest.get("brands", [])
    ]
    _ensure_brands(db, ctx.workbench_id, brand_specs)

    parsed_documents = _parse_manifest_documents(directory, manifest)
    signature = _documents_signature(parsed_documents)
    candidates = db.scalars(
        select(models.CorpusVersion)
        .where(
            models.CorpusVersion.workbench_id == ctx.workbench_id,
            models.CorpusVersion.name.like(f"{DEMO_V2_VERSION}%"),
        )
        .order_by(models.CorpusVersion.created_at.desc())
    ).all()
    latest = candidates[0] if candidates else None
    version = next(
        (
            candidate
            for candidate in candidates
            if _version_signature(db, candidate) == signature
        ),
        None,
    )
    version_created = version is None
    if version is None:
        existing_names = {candidate.name for candidate in candidates}
        if latest is None:
            name = DEMO_V2_VERSION
        else:
            base = f"{DEMO_V2_VERSION}-{signature[:12]}"
            name = base
            suffix = 2
            while name in existing_names:
                name = f"{base}-{suffix}"
                suffix += 1
        version = models.CorpusVersion(
            workbench_id=ctx.workbench_id,
            name=name,
            parent_id=latest.id if latest is not None else ctx.version_id,
            reason=f"{DEMO_V2_REASON}；content_hash={signature[:16]}",
        )
        db.add(version)
        db.flush()

    questions_total, questions_created = _ensure_questions(
        db, ctx.workbench_id, questions
    )
    if version_created:
        created, chunks_created = _ingest_documents(
            db, version.id, parsed_documents, now
        )
        reused = 0
        stale = _stale_document_count(
            db, latest.id if latest is not None else None, parsed_documents
        )
    else:
        created = chunks_created = stale = 0
        reused = len(parsed_documents)
    updated = 0
    db.commit()

    documents_total = db.scalar(
        select(func.count(models.Document.id)).where(
            models.Document.version_id == version.id
        )
    )
    chunks_total = db.scalar(
        select(func.count(models.Chunk.id))
        .join(models.Document, models.Chunk.document_id == models.Document.id)
        .where(models.Document.version_id == version.id)
    )
    source_rows = db.execute(
        select(models.Document.source_type, func.count(models.Document.id))
        .where(models.Document.version_id == version.id)
        .group_by(models.Document.source_type)
    ).all()

    doc_rows = db.execute(
        select(models.Document)
        .where(models.Document.version_id == version.id)
        .order_by(models.Document.title)
    ).scalars()
    documents_summary = [
        {
            "title": doc.title,
            "source_type": doc.source_type,
            "authority": round(float(doc.authority), 4),
            "published_at": doc.published_at.isoformat() if doc.published_at else None,
            "url": doc.url,
        }
        for doc in doc_rows
    ]

    return IngestReport(
        workbench_id=ctx.workbench_id,
        workbench_name=workbench_name,
        version_id=version.id,
        version_name=version.name,
        version_created=version_created,
        documents_total=int(documents_total or 0),
        documents_created=created,
        documents_reused=reused,
        documents_updated=updated,
        documents_stale=stale,
        chunks_total=int(chunks_total or 0),
        chunks_created=chunks_created,
        questions_total=int(
            db.scalar(
                select(func.count(models.Question.id)).where(
                    models.Question.workbench_id == ctx.workbench_id
                )
            )
            or 0
        ),
        questions_created=questions_created,
        source_types={row[0]: int(row[1]) for row in source_rows},
        embedding_dim=EMBEDDING_DIM,
        embedding_model=EMBEDDING_MODEL,
        documents=documents_summary,
    )