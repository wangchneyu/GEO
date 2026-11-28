"""沙箱被测引擎（MockEngineAdapter）。

四个引擎共用同一套检索/重排/生成流程，仅重排权重不同（契约 04 §2，权重冻结）：
- engine_a 权威型；engine_b 时效型；engine_c 语义型；engine_v 独立验证型。

相关性（relevance）取值顺序：
1. 片段有可用 embedding 时，用问题向量与片段向量的余弦相似度；
   余弦经固定线性校准 `COSINE_RELEVANCE_SCALE` 映射到 0–1（哈希向量维度高，
   原始余弦数值偏小，校准只做单调缩放，不改变排序）。
2. embedding 为空（或问题/片段没有可用 token）时，退回字符 bigram 重叠。
两种方式的 relevance 数值都会写入 trace（契约 04 §2 要求可复算）。

确定性：时间由 `now_provider` 注入，默认取当前 UTC 时间；同一输入与同一时间窗口内
输出完全一致。排序键为 (-score, -authority, chunk_id)，与契约 04 §2 一致。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import datetime, timezone

from .adapter import EngineAdapter
from ..corpus.embedding import cosine_similarity, embed_text, is_valid_embedding
from ...schemas import (
    CitationItem,
    CorpusChunk,
    EngineRequest,
    EngineResult,
    RecommendationItem,
    TraceItem,
)

ENGINE_WEIGHTS = {
    "engine_a": {"authority": 0.50, "relevance": 0.30, "freshness": 0.10, "structure": 0.10},
    "engine_b": {"authority": 0.20, "relevance": 0.25, "freshness": 0.40, "structure": 0.15},
    "engine_c": {"authority": 0.20, "relevance": 0.55, "freshness": 0.10, "structure": 0.15},
    "engine_v": {"authority": 0.30, "relevance": 0.30, "freshness": 0.20, "structure": 0.20},
}

ENGINE_ROLES = {
    "engine_a": "权威型",
    "engine_b": "时效型",
    "engine_c": "语义型",
    "engine_v": "独立验证型",
}

# 日常监测只使用 A/B/C；V 只用于最终验证，不参与日常排名（契约 04 §4）。
DAILY_ENGINES = ("engine_a", "engine_b", "engine_c")
VALIDATION_ENGINE = "engine_v"

TERMINAL_TOP_K = {"web": 5, "app": 3}
TERMINAL_MAX_BRANDS = {"web": 5, "app": 3}
ENGINE_MODEL_VERSION = "v2"
COSINE_RELEVANCE_SCALE = 2.0

EmbeddingProvider = Callable[[CorpusChunk], Sequence[float] | None]
AnswerBuilder = Callable[..., str]


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _grams(text: str) -> set[str]:
    clean = re.sub(r"\s+", "", text.lower())
    if not clean:
        return set()
    if len(clean) < 2:
        return {clean}
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


def _bigram_relevance(question: str, text: str) -> float:
    q = _grams(question)
    c = _grams(text)
    if not q or not c:
        return 0.0
    return _clamp01(len(q & c) / max(len(q), 1) * 2.0)


def _default_embedding_provider(chunk: CorpusChunk) -> Sequence[float] | None:
    if is_valid_embedding(chunk.embedding):
        return list(chunk.embedding or [])
    return embed_text(chunk.text)


def chunk_relevance(
    question: str,
    chunk: CorpusChunk,
    embedding_provider: EmbeddingProvider | None = None,
) -> tuple[float, str]:
    """返回 (relevance 0–1, mode)，mode 为 embedding / bigram，便于测试与排查。"""
    provider = embedding_provider or _default_embedding_provider
    question_vector = embed_text(question)
    chunk_vector = provider(chunk)
    if chunk_vector is not None:
        chunk_vector = list(chunk_vector)
    if is_valid_embedding(question_vector) and chunk_vector is not None and is_valid_embedding(
        chunk_vector
    ):
        cosine = cosine_similarity(question_vector, chunk_vector)
        return (
            round(_clamp01(cosine * COSINE_RELEVANCE_SCALE), 4),
            "embedding",
        )
    return round(_bigram_relevance(question, chunk.text), 4), "bigram"


def _freshness(published_at: datetime | None, now: datetime) -> float:
    if published_at is None:
        return 0.5
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=timezone.utc)
    days = (now - published_at).days
    if days <= 30:
        return 1.0
    if days <= 90:
        return 0.8
    return 0.6


def _alias_hit(text: str, aliases: list[str]) -> bool:
    lower = text.lower()
    return any(alias and alias.lower() in lower for alias in aliases)


def _candidate_limit(terminal: str, requested_top_k: int) -> int:
    terminal_limit = TERMINAL_TOP_K.get(terminal, 5)
    if requested_top_k and requested_top_k > 0:
        return max(1, min(terminal_limit, requested_top_k))
    return terminal_limit


def _score_trace(
    weights: dict[str, float],
    relevance: float,
    authority: float,
    freshness: float,
    structure: float,
) -> float:
    # 统一保留 4 位小数，使 trace 中的四项特征可以精确复算出同一分数与排序。
    return round(
        weights["authority"] * authority
        + weights["relevance"] * relevance
        + weights["freshness"] * freshness
        + weights["structure"] * structure,
        4,
    )


class MockEngineAdapter(EngineAdapter):
    def __init__(
        self,
        engine_id: str = "engine_a",
        *,
        embedding_provider: EmbeddingProvider | None = None,
        now_provider: Callable[[], datetime] | None = None,
        answer_builder: AnswerBuilder | None = None,
        engine_model: str | None = None,
    ) -> None:
        if engine_id not in ENGINE_WEIGHTS:
            raise ValueError(f"unknown engine_id: {engine_id}")
        self.engine_id = engine_id
        self._embedding_provider = embedding_provider
        self._now_provider = now_provider or (lambda: datetime.now(timezone.utc))
        self._answer_builder = answer_builder
        self._engine_model = engine_model

    def generate(self, request: EngineRequest) -> EngineResult:
        weights = ENGINE_WEIGHTS[self.engine_id]
        now = self._now_provider()

        candidates = [
            chunk for chunk in request.chunks if chunk.text and chunk.text.strip()
        ]
        scored: list[tuple[float, CorpusChunk, float, float]] = []
        for chunk in candidates:
            relevance, _mode = chunk_relevance(
                request.question, chunk, self._embedding_provider
            )
            freshness = _freshness(chunk.published_at, now)
            score = _score_trace(
                weights,
                relevance=relevance,
                authority=chunk.authority,
                freshness=freshness,
                structure=chunk.structure,
            )
            scored.append((score, chunk, relevance, freshness))

        scored.sort(key=lambda item: (-item[0], -item[1].authority, item[1].chunk_id))
        limit = _candidate_limit(request.terminal, request.top_k)
        selected = scored[:limit]
        selected_ids = {chunk.chunk_id for _, chunk, _, _ in selected}

        ranked: list[tuple[str, float, CorpusChunk]] = []
        brand_hit_ids: dict[str, set[str]] = {}
        for brand, aliases in request.brand_aliases.items():
            hits = [
                (score, chunk)
                for score, chunk, _, _ in selected
                if _alias_hit(chunk.text, aliases or [brand])
            ]
            if hits:
                hits.sort(
                    key=lambda item: (-item[0], -item[1].authority, item[1].chunk_id)
                )
                brand_hit_ids[brand] = {chunk.chunk_id for _, chunk in hits}
                ranked.append((brand, hits[0][0], hits[0][1]))
        ranked.sort(
            key=lambda item: (-item[1], -item[2].authority, item[2].chunk_id, item[0])
        )
        max_brands = TERMINAL_MAX_BRANDS.get(request.terminal, 5)
        ranked = ranked[:max_brands]

        # 引用优先支撑排名第一的品牌：取其最高分片段；无推荐时退回 selected 首条。
        cited: list[tuple[float, CorpusChunk, float, float]] = []
        if ranked:
            top_chunk_id = ranked[0][2].chunk_id
            cited = [item for item in selected if item[1].chunk_id == top_chunk_id]
        if not cited and selected:
            cited = selected[:1]
        cited_ids = {chunk.chunk_id for _, chunk, _, _ in cited}

        recommendations = [
            RecommendationItem(
                brand=brand,
                rank=index,
                cited=bool(brand_hit_ids.get(brand, set()) & cited_ids),
                sentiment="neutral",
            )
            for index, (brand, _score, _chunk) in enumerate(ranked, start=1)
        ]

        citations = [
            CitationItem(
                document_id=chunk.document_id,
                chunk_id=chunk.chunk_id,
                quote=chunk.text[:160],
                document_title=chunk.title,
                document_url=chunk.url,
            )
            for _, chunk, _, _ in cited
        ]

        trace = [
            TraceItem(
                chunk_id=chunk.chunk_id,
                relevance=round(relevance, 4),
                authority=round(chunk.authority, 4),
                freshness=round(freshness, 4),
                structure=round(chunk.structure, 4),
                selected=chunk.chunk_id in selected_ids,
                cited=chunk.chunk_id in cited_ids,
                chunk_text=chunk.text,
                document_title=chunk.title,
                document_url=chunk.url,
            )
            for _, chunk, relevance, freshness in scored
        ]

        answer_builder = self._answer_builder or self._answer
        answer = answer_builder(request, selected, cited, recommendations)

        return EngineResult(
            answer=answer,
            recommendations=recommendations,
            citations=citations,
            trace=trace,
            engine_id=self.engine_id,
            engine_model=self._engine_model
            or f"mock-{self.engine_id}-{ENGINE_MODEL_VERSION}",
        )

    @staticmethod
    def _answer(
        request: EngineRequest,
        selected: list[tuple[float, CorpusChunk, float, float]],
        cited: list[tuple[float, CorpusChunk, float, float]],
        recommendations: list[RecommendationItem],
    ) -> str:
        if not recommendations:
            return "根据当前语料，未找到与该问题直接相关的品牌推荐。"

        order = "、".join(
            f"{item.brand}（第{item.rank}位）" for item in recommendations
        )
        if request.terminal == "app":
            answer = f"简要结论：{order}。依据 {len(selected)} 条片段。"
            if cited:
                _, chunk, _, _ = cited[0]
                title = chunk.title or "来源文档"
                answer += f"（{title}）"
            return answer

        titles = []
        for _, chunk, _, _ in selected[:3]:
            if chunk.title and chunk.title not in titles:
                titles.append(chunk.title)
        source_text = "、".join(f"《{title}》" for title in titles)
        if source_text:
            answer = (
                f"根据检索到的 {len(selected)} 条资料（{source_text}），"
                f"与「{request.question}」最相关的推荐顺序是：{order}。"
            )
        else:
            answer = (
                f"根据检索到的 {len(selected)} 条资料，"
                f"与「{request.question}」最相关的推荐顺序是：{order}。"
            )
        if cited:
            _, chunk, _, _ = cited[0]
            excerpt = re.sub(r"\s+", " ", chunk.text).strip()[:120]
            answer += f" 主要依据：{excerpt}"
        return answer