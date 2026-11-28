"""A1 交付测试：demo 语料入库幂等、分块元数据、embedding、A/B/C/V 引擎行为。

这些测试使用真实 Postgres（与 A0 相同，conftest 提供 DATABASE_URL），
但只读写 demo-v2 与 baseline，不修改 baseline 行，也不改 A0 的 60.0 期望。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.schemas import CorpusChunk, EngineRequest
from app.services.corpus import DEMO_QUESTION, ensure_demo_seed, load_chunks
from app.services.corpus.chunker import (
    MAX_CHUNK_CHARS,
    MIN_CHUNK_CHARS,
    score_structure,
)
from app.services.corpus.embedding import (
    EMBEDDING_DIM,
    EMBEDDING_MODEL,
    cosine_similarity,
    embed_text,
    is_valid_embedding,
)
from app.services.corpus.ingest import (
    DATA_DIR,
    DEMO_V2_VERSION,
    _documents_signature,
    _ingest_documents,
    _parse_manifest_documents,
    ingest_demo_site,
    load_manifest,
)
from app.services.engine.mock_engine import (
    DAILY_ENGINES,
    ENGINE_WEIGHTS,
    TERMINAL_TOP_K,
    VALIDATION_ENGINE,
    MockEngineAdapter,
    chunk_relevance,
)

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_SCHEMA = json.loads(
    (ROOT / "docs" / "contracts" / "03-snapshot.schema.json").read_text(
        encoding="utf-8"
    )
)
VALIDATOR = Draft202012Validator(SNAPSHOT_SCHEMA)
FIXED_NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
ALL_ENGINES = ("engine_a", "engine_b", "engine_c", "engine_v")


def _fixed_now() -> datetime:
    return FIXED_NOW


def _chunk(
    chunk_id: str,
    text: str,
    *,
    authority: float = 0.8,
    structure: float = 0.7,
    published_at: datetime | None = None,
) -> CorpusChunk:
    return CorpusChunk(
        chunk_id=chunk_id,
        document_id=f"doc-{chunk_id}",
        text=text,
        source_type="owned",
        authority=authority,
        structure=structure,
        published_at=published_at,
        url=f"https://demo.local/{chunk_id}",
        title=f"测试文档 {chunk_id}",
    )


def _request(
    engine_id: str,
    chunks: list[CorpusChunk],
    aliases: dict[str, list[str]],
    *,
    question: str = DEMO_QUESTION,
    terminal: str = "web",
    top_k: int = 5,
) -> EngineRequest:
    return EngineRequest(
        question=question,
        engine_id=engine_id,
        terminal=terminal,
        top_k=top_k,
        chunks=chunks,
        brand_aliases=aliases,
    )


def _generate(
    engine_id: str,
    chunks: list[CorpusChunk],
    aliases: dict[str, list[str]],
    **kwargs,
):
    return MockEngineAdapter(engine_id, now_provider=_fixed_now).generate(
        _request(engine_id, chunks, aliases, **kwargs)
    )


def _snapshot_document(result, question: str, terminal: str) -> dict:
    document = result.model_dump(mode="json")
    document.pop("engine_id", None)
    document.pop("structured_version", None)
    document.update(
        {
            "schema_version": result.structured_version,
            "snapshot_id": f"test-{result.engine_id}-{terminal}",
            "run_id": "test-run",
            "question": question,
            "engine": result.engine_id,
            "terminal": terminal,
            "sample_index": 0,
            "created_at": FIXED_NOW.isoformat(),
        }
    )
    return document


def _validate(document: dict) -> None:
    errors = list(VALIDATOR.iter_errors(document))
    assert not errors, "; ".join(error.message for error in errors)


def _alias_hit(text: str, aliases: list[str]) -> bool:
    lower = text.lower()
    return any(alias and alias.lower() in lower for alias in aliases)


@pytest.fixture(scope="module")
def demo_env() -> dict:
    """构建（幂等）demo-v2 并返回引擎测试所需的只读快照。"""
    with SessionLocal() as db:
        report = ingest_demo_site(db)
        version = db.get(models.CorpusVersion, report.version_id)
        assert version is not None
        chunks = load_chunks(db, version.id)
        brands = db.scalars(
            select(models.Brand).where(
                models.Brand.workbench_id == report.workbench_id
            )
        ).all()
        aliases = {brand.name: list(brand.aliases or []) for brand in brands}
        chunk_rows = db.execute(
            select(models.Chunk, models.Document)
            .join(models.Document, models.Chunk.document_id == models.Document.id)
            .where(models.Document.version_id == version.id)
            .order_by(models.Document.id, models.Chunk.position)
        ).all()
        chunk_snapshot = [
            {
                "chunk_id": chunk.id,
                "document_id": document.id,
                "document_url": document.url,
                "text": chunk.text,
                "position": chunk.position,
                "structure": float(chunk.structure),
                "embedding": chunk.embedding,
                "source_type": document.source_type,
                "authority": float(document.authority),
                "published_at": document.published_at,
            }
            for chunk, document in chunk_rows
        ]

    return {
        "workbench_id": report.workbench_id,
        "version_id": version.id,
        "version_name": version.name,
        "documents_total": report.documents_total,
        "chunks_total": report.chunks_total,
        "source_types": report.source_types,
        "chunks": chunks,
        "aliases": aliases,
        "chunk_snapshot": chunk_snapshot,
    }


# ---------------------------------------------------------------------------
# 入库与语料规模
# ---------------------------------------------------------------------------


def test_ingest_is_idempotent_and_keeps_corpus_scale(demo_env):
    with SessionLocal() as db:
        version_id = demo_env["version_id"]
        questions_before = db.scalar(
            select(func.count())
            .select_from(models.Question)
            .where(models.Question.workbench_id == demo_env["workbench_id"])
        )
        first_ids = sorted(
            db.scalars(
                select(models.Chunk.id)
                .join(models.Document, models.Chunk.document_id == models.Document.id)
                .where(models.Document.version_id == version_id)
            ).all()
        )
        report = ingest_demo_site(db)
        second_ids = sorted(
            db.scalars(
                select(models.Chunk.id)
                .join(models.Document, models.Chunk.document_id == models.Document.id)
                .where(models.Document.version_id == version_id)
            ).all()
        )
        doc_urls = db.execute(
            select(models.Document.url, func.count(models.Document.id))
            .where(models.Document.version_id == version_id)
            .group_by(models.Document.url)
        ).all()

        assert report.version_id == version_id
        assert report.documents_created == 0
        assert report.chunks_created == 0
        assert report.documents_total == demo_env["documents_total"] >= 21
        assert report.chunks_total == demo_env["chunks_total"] == len(first_ids)
        assert first_ids == second_ids, "重复运行不得产生新的片段"
        assert all(count == 1 for _, count in doc_urls), "文档 URL 不得重复"

        assert report.source_types["owned"] == 7
        assert report.source_types["competitor"] == 8
        third_party_like = sum(
            report.source_types.get(key, 0)
            for key in ("third_party", "qa", "media")
        )
        assert third_party_like >= 6
        assert report.questions_total == questions_before >= 30
        assert report.embedding_dim == EMBEDDING_DIM == 1024
        assert report.embedding_model == EMBEDDING_MODEL == "local-hash-v1"

        demo_questions = db.scalars(
            select(models.Question.text).where(
                models.Question.workbench_id == demo_env["workbench_id"]
            )
        ).all()
        assert demo_questions.count(DEMO_QUESTION) == 1
        assert len(demo_questions) == questions_before


def test_content_change_changes_corpus_signature():
    """内容签名是版本选择依据：任一文档内容变化都必须换签名。"""
    parsed = _parse_manifest_documents(DATA_DIR, load_manifest())
    original = _documents_signature(parsed)
    parsed[0].content += "\n新增演示句。"
    assert _documents_signature(parsed) != original


def test_ingest_refuses_to_overwrite_existing_version(demo_env):
    """已存在的语料版本不可写；新内容只能另建版本。"""
    parsed = _parse_manifest_documents(DATA_DIR, load_manifest())[:1]
    with SessionLocal() as db:
        with pytest.raises(RuntimeError, match="immutable"):
            _ingest_documents(
                db,
                demo_env["version_id"],
                parsed,
                datetime.now(timezone.utc),
            )
        db.rollback()


def test_chunks_have_required_metadata(demo_env):
    chunks = demo_env["chunk_snapshot"]
    assert chunks, "demo-v2 必须包含片段"

    positions: dict[str, list[int]] = {}
    for item in chunks:
        text = item["text"]
        assert MIN_CHUNK_CHARS <= len(text) <= MAX_CHUNK_CHARS, (
            item["document_url"],
            len(text),
        )
        assert item["position"] >= 0
        assert 0.0 <= item["structure"] <= 1.0
        positions.setdefault(item["document_id"], []).append(item["position"])

        embedding = item["embedding"]
        assert isinstance(embedding, list) and len(embedding) == 1024
        assert is_valid_embedding(embedding)
        norm = sum(value * value for value in embedding) ** 0.5
        assert norm == pytest.approx(1.0, abs=1e-9)
        assert embedding == pytest.approx(embed_text(text), abs=1e-12)

    for doc_id, values in positions.items():
        assert sorted(values) == list(range(len(values))), doc_id


def test_structure_score_uses_content_signals():
    plain = score_structure("一段没有任何结构的普通文字，只描述事情本身，没有列表和数字。")
    rich = score_structure(
        "任务管理\n- 任务列表：按课题筛选\n- 看板视图：四列拖动更新\n- 截止提醒：提前 3 天\n| 指标 | 口径 |\n结论：适合学生团队。",
        "任务管理",
    )
    assert 0.0 <= plain < rich <= 1.0


# ---------------------------------------------------------------------------
# Embedding
# ---------------------------------------------------------------------------


def test_embedding_is_deterministic_normalized_and_1024_dim():
    text = "协研台 课题组 任务 进度 里程碑"
    first = embed_text(text)
    second = embed_text(text)
    assert first == second
    assert len(first) == 1024
    assert is_valid_embedding(first)
    assert sum(value * value for value in first) ** 0.5 == pytest.approx(1.0, abs=1e-12)
    assert cosine_similarity(first, second) == pytest.approx(1.0, abs=1e-12)
    assert embed_text("") == [0.0] * 1024
    assert not is_valid_embedding(embed_text(""))


def test_relevance_prefers_embedding_and_falls_back_to_bigram():
    chunk = _chunk("c1", "协研台支持课题任务分配与进度跟踪，适合大学生课题组。")
    relevance, mode = chunk_relevance(DEMO_QUESTION, chunk)
    expected = min(
        1.0,
        max(
            0.0,
            cosine_similarity(embed_text(DEMO_QUESTION), embed_text(chunk.text)) * 2.0,
        ),
    )
    assert mode == "embedding"
    assert relevance == pytest.approx(round(expected, 4), abs=1e-9)

    fallback, fallback_mode = chunk_relevance(
        DEMO_QUESTION, chunk, embedding_provider=lambda _chunk: None
    )
    assert fallback_mode == "bigram"
    assert fallback >= 0.0

    empty_chunk = _chunk("c2", "... !!!")
    empty_relevance, empty_mode = chunk_relevance(DEMO_QUESTION, empty_chunk)
    assert empty_mode == "bigram"
    assert empty_relevance == 0.0


# ---------------------------------------------------------------------------
# 引擎：确定性、trace 复算、终端差异
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("engine_id", ALL_ENGINES)
def test_engine_is_deterministic(engine_id, demo_env):
    first = _generate(engine_id, demo_env["chunks"], demo_env["aliases"])
    second = _generate(engine_id, demo_env["chunks"], demo_env["aliases"])
    assert first.model_dump() == second.model_dump()

    app_first = _generate(
        engine_id, demo_env["chunks"], demo_env["aliases"], terminal="app"
    )
    app_second = _generate(
        engine_id, demo_env["chunks"], demo_env["aliases"], terminal="app"
    )
    assert app_first.model_dump() == app_second.model_dump()


@pytest.mark.parametrize("engine_id", ALL_ENGINES)
def test_trace_reproduces_ranking(engine_id, demo_env):
    result = _generate(engine_id, demo_env["chunks"], demo_env["aliases"])
    weights = ENGINE_WEIGHTS[engine_id]

    def score(item) -> float:
        return round(
            weights["authority"] * item.authority
            + weights["relevance"] * item.relevance
            + weights["freshness"] * item.freshness
            + weights["structure"] * item.structure,
            4,
        )

    expected = sorted(
        result.trace, key=lambda item: (-score(item), -item.authority, item.chunk_id)
    )
    assert [item.chunk_id for item in result.trace] == [
        item.chunk_id for item in expected
    ]

    limit = TERMINAL_TOP_K["web"]
    assert [item.chunk_id for item in result.trace if item.selected] == [
        item.chunk_id for item in expected[:limit]
    ]
    assert result.recommendations, "演示语料应至少命中一个品牌"
    top_brand = result.recommendations[0].brand
    top_aliases = demo_env["aliases"].get(top_brand, [top_brand])
    top_hit = next(
        item
        for item in expected[:limit]
        if _alias_hit(item.chunk_text or "", top_aliases)
    )
    assert [item.chunk_id for item in result.citations] == [top_hit.chunk_id]
    assert all(
        item.cited == (item.chunk_id == top_hit.chunk_id) for item in result.trace
    )
    for recommendation in result.recommendations:
        aliases = demo_env["aliases"].get(
            recommendation.brand, [recommendation.brand]
        )
        cited_hit = any(
            item.chunk_id == top_hit.chunk_id
            and _alias_hit(item.chunk_text or "", aliases)
            for item in result.trace
        )
        assert recommendation.cited == cited_hit

    # 品牌排名 = selected 片段中该品牌最高分片段的分数，降序；同分按 authority/chunk_id/brand。
    ranked = []
    for brand, aliases in demo_env["aliases"].items():
        hits = [
            item
            for item in expected[:limit]
            if _alias_hit(item.chunk_text or "", aliases or [brand])
        ]
        if hits:
            best = max(hits, key=lambda item: (score(item), item.authority))
            ranked.append((brand, best))
    ranked.sort(key=lambda pair: (-score(pair[1]), -pair[1].authority, pair[1].chunk_id, pair[0]))
    assert [item.brand for item in result.recommendations] == [
        brand for brand, _ in ranked
    ]


def test_terminal_limits_and_answer_length(demo_env):
    web = _generate("engine_a", demo_env["chunks"], demo_env["aliases"], terminal="web")
    app_result = _generate(
        "engine_a", demo_env["chunks"], demo_env["aliases"], terminal="app"
    )

    assert sum(1 for item in web.trace if item.selected) == TERMINAL_TOP_K["web"] == 5
    assert sum(1 for item in app_result.trace if item.selected) == TERMINAL_TOP_K["app"] == 3
    assert len(app_result.recommendations) <= 3
    assert len(web.answer) > len(app_result.answer)
    assert app_result.answer.startswith("简要结论")


@pytest.mark.parametrize("engine_id", ALL_ENGINES)
def test_engine_result_passes_snapshot_schema(engine_id, demo_env):
    for terminal in ("web", "app"):
        result = _generate(
            engine_id, demo_env["chunks"], demo_env["aliases"], terminal=terminal
        )
        _validate(_snapshot_document(result, DEMO_QUESTION, terminal))


# ---------------------------------------------------------------------------
# A/B/C 差异与权重解释；V 独立
# ---------------------------------------------------------------------------


def test_abc_difference_is_explained_by_weights(demo_env):
    chunks = demo_env["chunks"]
    aliases = demo_env["aliases"]
    results = {engine_id: _generate(engine_id, chunks, aliases) for engine_id in ALL_ENGINES}

    signatures = {
        engine_id: [(item.brand, item.rank) for item in result.recommendations]
        for engine_id, result in results.items()
    }
    citations = {
        engine_id: [item.chunk_id for item in result.citations]
        for engine_id, result in results.items()
    }

    assert signatures["engine_a"] != signatures["engine_b"]
    assert signatures["engine_a"] != signatures["engine_c"]
    assert signatures["engine_a"][0] == ("竞品A", 1)
    assert signatures["engine_b"][0] == ("协研台", 1)
    assert signatures["engine_c"][0] == ("协研台", 1)
    assert citations["engine_a"] != citations["engine_b"]

    # 权重表本身决定了差异方向：A 重权威，B 重新鲜，C 重相关。
    assert ENGINE_WEIGHTS["engine_a"]["authority"] > ENGINE_WEIGHTS["engine_b"]["authority"]
    assert ENGINE_WEIGHTS["engine_b"]["freshness"] > ENGINE_WEIGHTS["engine_a"]["freshness"]
    assert ENGINE_WEIGHTS["engine_c"]["relevance"] > ENGINE_WEIGHTS["engine_a"]["relevance"]

    def best_for_brand(result, engine_id, brand):
        weights = ENGINE_WEIGHTS[engine_id]
        hits = [
            item
            for item in result.trace
            if _alias_hit(item.chunk_text or "", aliases.get(brand, [brand]))
        ]
        assert hits, f"{engine_id} 未召回 {brand}"
        return max(
            hits,
            key=lambda item: round(
                weights["authority"] * item.authority
                + weights["relevance"] * item.relevance
                + weights["freshness"] * item.freshness
                + weights["structure"] * item.structure,
                4,
            ),
        )

    rival_a = best_for_brand(results["engine_a"], "engine_a", "竞品A")
    self_a = best_for_brand(results["engine_a"], "engine_a", "协研台")
    assert rival_a.authority >= 0.9
    assert self_a.freshness == 1.0
    assert (
        ENGINE_WEIGHTS["engine_a"]["authority"] * rival_a.authority
        > ENGINE_WEIGHTS["engine_a"]["authority"] * self_a.authority
    )
    assert self_a.relevance > rival_a.relevance

    rival_b = best_for_brand(results["engine_b"], "engine_b", "竞品A")
    self_b = best_for_brand(results["engine_b"], "engine_b", "协研台")
    assert self_b.freshness == 1.0
    assert rival_b.freshness < self_b.freshness
    assert self_b.selected and not rival_b.selected
    assert (
        ENGINE_WEIGHTS["engine_b"]["freshness"] * self_b.freshness
        > ENGINE_WEIGHTS["engine_b"]["freshness"] * rival_b.freshness
    )


def test_validation_engine_is_independent_from_daily_ranking():
    assert VALIDATION_ENGINE == "engine_v"
    assert VALIDATION_ENGINE not in DAILY_ENGINES
    assert set(DAILY_ENGINES) == {"engine_a", "engine_b", "engine_c"}
    for engine_id in DAILY_ENGINES:
        assert ENGINE_WEIGHTS["engine_v"] != ENGINE_WEIGHTS[engine_id]


# ---------------------------------------------------------------------------
# 边界：同分、缺日期、别名冲突、空语料
# ---------------------------------------------------------------------------


def test_tie_breaks_by_authority_then_chunk_id():
    provider = lambda _chunk: embed_text("固定向量")  # noqa: E731
    chunks = [
        _chunk("chunk-b", "竞品A 提供课题任务与进度管理。", authority=0.8),
        _chunk("chunk-a", "竞品A 提供课题任务与进度管理。", authority=0.8),
        _chunk("chunk-c", "竞品A 提供课题任务与进度管理。", authority=0.95),
    ]
    result = MockEngineAdapter(
        "engine_a", embedding_provider=provider, now_provider=_fixed_now
    ).generate(_request("engine_a", chunks, {"竞品A": ["竞品A"]}))

    assert [item.chunk_id for item in result.trace] == [
        "chunk-c",
        "chunk-a",
        "chunk-b",
    ]
    assert result.trace[0].selected is True
    assert result.trace[0].cited is True


def test_missing_published_date_uses_neutral_freshness():
    chunk = _chunk("chunk-1", "协研台 课题 进度 管理", published_at=None)
    result = _generate("engine_a", [chunk], {"协研台": ["协研台"]})
    assert result.trace[0].freshness == 0.5


def test_alias_conflict_keeps_unique_ranks():
    chunk = _chunk("chunk-1", "协作工具支持课题任务与进度管理。")
    aliases = {"品牌甲": ["协作工具"], "品牌乙": ["协作工具"]}
    result = _generate("engine_a", [chunk], aliases)
    brands = [item.brand for item in result.recommendations]
    ranks = [item.rank for item in result.recommendations]
    assert sorted(brands) == ["品牌乙", "品牌甲"]
    assert len(set(brands)) == 2
    assert ranks == [1, 2]


def test_empty_corpus_is_safe():
    result = _generate("engine_v", [], {"协研台": ["协研台"]})
    assert result.answer.strip()
    assert result.recommendations == []
    assert result.citations == []
    assert result.trace == []
    _validate(_snapshot_document(result, DEMO_QUESTION, "web"))


# ---------------------------------------------------------------------------
# A0 兼容
# ---------------------------------------------------------------------------


def test_a0_baseline_is_unchanged_and_still_ranks_second(demo_env):
    with SessionLocal() as db:
        ctx = ensure_demo_seed(db)
        baseline = db.get(models.CorpusVersion, ctx.version_id)
        assert baseline is not None and baseline.name == "baseline"

        baseline_docs = db.scalars(
            select(models.Document).where(models.Document.version_id == baseline.id)
        ).all()
        baseline_chunks = db.execute(
            select(models.Chunk)
            .join(models.Document, models.Chunk.document_id == models.Document.id)
            .where(models.Document.version_id == baseline.id)
        ).scalars().all()
        assert len(baseline_docs) == 2
        assert all(chunk.embedding is None for chunk in baseline_chunks)

        chunks = load_chunks(db, baseline.id)
        assert len(chunks) == 2

    result = _generate("engine_a", chunks, ctx.brand_aliases, question=ctx.question_text)
    recommendations = [(item.brand, item.rank, item.cited) for item in result.recommendations]
    assert recommendations == [("竞品A", 1, True), ("协研台", 2, False)]

    self_item = result.recommendations[1]
    score = 1.0 if self_item.rank == 1 and self_item.cited else 0.6
    assert round(score * 100, 1) == 60.0
    assert demo_env["version_name"].startswith(DEMO_V2_VERSION)
    assert demo_env["version_id"] != ctx.version_id