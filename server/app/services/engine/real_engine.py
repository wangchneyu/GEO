"""Real engine adapter and manual import normalizer (contract 04 §8 / design §4.6)."""

from __future__ import annotations

import os
from typing import Sequence

import httpx

from ...schemas import (
    CitationItem,
    CorpusChunk,
    EngineRequest,
    EngineResult,
    RecommendationItem,
)
from .adapter import EngineAdapter, EngineError
from .mock_engine import ENGINE_WEIGHTS

VALID_ENGINES = frozenset(ENGINE_WEIGHTS.keys())

_POSITIVE_HINTS = ("首选", "推荐", "领先", "优势", "适合", "值得", "方便", "好用")
_NEGATIVE_HINTS = ("不推荐", "劣势", "不足", "缺陷", "较差", "复杂", "昂贵")


def _detect_sentiment(answer: str, brand: str, aliases: Sequence[str]) -> str:
    lower = answer.lower()
    terms = [t.lower() for t in ([brand, *aliases]) if t]
    for sentence in answer.replace("。", "\n").replace("；", "\n").splitlines():
        s_low = sentence.lower()
        if any(term in s_low for term in terms):
            if any(hint in sentence for hint in _NEGATIVE_HINTS):
                return "negative"
            if any(hint in sentence for hint in _POSITIVE_HINTS):
                return "positive"
    return "neutral"


def extract_recommendations_from_answer(
    answer: str,
    brand_aliases: dict[str, list[str]],
    cited_texts: Sequence[str] = (),
) -> list[RecommendationItem]:
    """Normalize unstructured answer text into ranked RecommendationItem list."""
    lower = answer.lower()
    hits: list[tuple[int, str, bool, str]] = []
    cited_joined = "\n".join(t for t in cited_texts if t).lower()

    for brand, aliases in brand_aliases.items():
        terms = [t for t in ([brand, *(aliases or [])]) if t and t.strip()]
        positions = [
            lower.find(term.lower())
            for term in terms
            if lower.find(term.lower()) >= 0
        ]
        if not positions:
            continue
        first_pos = min(positions)
        is_cited = any(term.lower() in cited_joined for term in terms)
        sentiment = _detect_sentiment(answer, brand, terms)
        hits.append((first_pos, brand, is_cited, sentiment))

    hits.sort(key=lambda item: (item[0], item[1]))
    return [
        RecommendationItem(
            brand=brand,
            rank=index + 1,
            cited=is_cited,
            sentiment=sentiment,
        )
        for index, (_pos, brand, is_cited, sentiment) in enumerate(hits)
    ]


def match_citations_to_chunks(
    raw_citations: Sequence[dict],
    chunks: Sequence[CorpusChunk],
    answer: str,
    brand_aliases: dict[str, list[str]],
) -> list[CitationItem]:
    """Map imported or external citations onto known corpus chunks without fabricating trace."""
    if not chunks:
        return []
    matched: list[CitationItem] = []
    seen_chunks: set[str] = set()

    for raw in raw_citations:
        url = str(raw.get("url") or "").strip()
        quote = str(raw.get("quote") or "").strip()
        title = str(raw.get("title") or "").strip()
        target: CorpusChunk | None = None

        if url:
            for chunk in chunks:
                if (chunk.url or "").rstrip("/") == url.rstrip("/"):
                    target = chunk
                    break
        if target is None and quote:
            for chunk in chunks:
                if quote[:24] in chunk.text or chunk.text[:24] in quote:
                    target = chunk
                    break
        if target is None and title:
            for chunk in chunks:
                if title in (chunk.title or ""):
                    target = chunk
                    break
        if target is None:
            target = chunks[0]

        if target.chunk_id in seen_chunks:
            continue
        seen_chunks.add(target.chunk_id)
        clean_quote = quote or target.text[:160].strip()
        if not clean_quote:
            continue
        matched.append(
            CitationItem(
                document_id=target.document_id,
                chunk_id=target.chunk_id,
                quote=clean_quote,
                document_title=title or target.title,
                document_url=url or target.url,
            )
        )

    if not matched:
        lower = answer.lower()
        for brand, aliases in brand_aliases.items():
            terms = [t for t in ([brand, *(aliases or [])]) if t]
            if not any(term.lower() in lower for term in terms):
                continue
            for chunk in chunks:
                chunk_low = chunk.text.lower()
                if any(term.lower() in chunk_low for term in terms) and chunk.text.strip():
                    matched.append(
                        CitationItem(
                            document_id=chunk.document_id,
                            chunk_id=chunk.chunk_id,
                            quote=chunk.text[:160].strip(),
                            document_title=chunk.title,
                            document_url=chunk.url,
                        )
                    )
                    break
            if matched:
                break

    return matched


class RealEngineAdapter(EngineAdapter):
    """Official API adapter for real generative search engines (contract 04 §8)."""

    def __init__(
        self,
        engine_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 45.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if engine_id not in VALID_ENGINES:
            raise EngineError(
                "INPUT_INVALID",
                f"unknown engine_id={engine_id!r}; expected one of {sorted(VALID_ENGINES)}",
                retryable=False,
            )
        self.engine_id = engine_id
        self._api_key = (
            api_key
            if api_key is not None
            else os.getenv("REAL_ENGINE_API_KEY", "")
        ).strip()
        self._base_url = (
            base_url
            or os.getenv(
                "REAL_ENGINE_BASE_URL",
                "https://open.bigmodel.cn/api/paas/v4",
            )
        ).rstrip("/")
        self._model = (
            model or os.getenv("REAL_ENGINE_MODEL", "glm-4-flash")
        ).strip()
        self._timeout = timeout
        self._transport = transport

    def generate(self, request: EngineRequest) -> EngineResult:
        if request.engine_id != self.engine_id:
            raise EngineError(
                "INPUT_INVALID",
                f"adapter is bound to {self.engine_id}, got {request.engine_id}",
                retryable=False,
            )
        if not self._api_key:
            raise EngineError(
                "CONFIG_MISSING",
                "REAL_ENGINE_API_KEY is not configured; refusing to fabricate real engine answer",
                retryable=False,
            )

        payload = {
            "model": self._model,
            "messages": [
                {
                    "role": "system",
                    "content": "请客观回答用户问题，并在适用时给出具体工具或品牌对比说明。",
                },
                {"role": "user", "content": request.question},
            ],
            "temperature": 0.2,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        try:
            with httpx.Client(
                timeout=self._timeout,
                transport=self._transport,
                trust_env=False,
            ) as client:
                response = client.post(
                    f"{self._base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise EngineError(
                "TIMEOUT", f"real engine API timeout: {exc}", retryable=True
            ) from exc
        except httpx.RequestError as exc:
            raise EngineError(
                "UPSTREAM", f"real engine API network error: {exc}", retryable=True
            ) from exc

        if response.status_code != 200:
            raise EngineError(
                "UPSTREAM",
                f"real engine API HTTP {response.status_code}",
                retryable=response.status_code >= 500,
            )

        try:
            body = response.json()
            answer = (
                body.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
            )
            raw_citations = body.get("citations") or body.get("web_search") or []
        except Exception as exc:
            raise EngineError(
                "FORMAT", f"invalid real engine API payload: {exc}", retryable=False
            ) from exc

        clean_answer = str(answer or "").strip()
        if not clean_answer:
            raise EngineError(
                "FORMAT", "real engine API returned an empty answer", retryable=False
            )

        citations = match_citations_to_chunks(
            raw_citations if isinstance(raw_citations, list) else [],
            request.chunks,
            clean_answer,
            request.brand_aliases,
        )
        cited_texts = [
            f"{c.quote} {c.document_title or ''}" for c in citations
        ]
        recommendations = extract_recommendations_from_answer(
            clean_answer, request.brand_aliases, cited_texts
        )
        if request.terminal == "app":
            recommendations = recommendations[:3]

        return EngineResult(
            answer=clean_answer,
            recommendations=recommendations,
            citations=citations,
            trace=[],
            engine_id=self.engine_id,
            engine_model=f"real-{self.engine_id}-{self._model}",
            structured_version="snapshot.v1",
        )


class ManualImportEngineAdapter(EngineAdapter):
    """Adapter normalizing manually imported web/app answers into EngineResult."""

    def __init__(
        self,
        engine_id: str,
        *,
        raw_answer: str,
        provider_name: str = "manual-import",
        raw_citations: Sequence[dict] = (),
    ) -> None:
        if engine_id not in VALID_ENGINES:
            raise EngineError(
                "INPUT_INVALID",
                f"unknown engine_id={engine_id!r}",
                retryable=False,
            )
        self.engine_id = engine_id
        self._raw_answer = (raw_answer or "").strip()
        self._provider_name = (provider_name or "manual-import").strip()
        self._raw_citations = list(raw_citations)

    def generate(self, request: EngineRequest) -> EngineResult:
        if not self._raw_answer:
            raise EngineError(
                "FORMAT", "manual import answer must not be empty", retryable=False
            )
        citations = match_citations_to_chunks(
            self._raw_citations,
            request.chunks,
            self._raw_answer,
            request.brand_aliases,
        )
        cited_texts = [
            f"{c.quote} {c.document_title or ''}" for c in citations
        ]
        recommendations = extract_recommendations_from_answer(
            self._raw_answer, request.brand_aliases, cited_texts
        )
        if request.terminal == "app":
            recommendations = recommendations[:3]

        return EngineResult(
            answer=self._raw_answer,
            recommendations=recommendations,
            citations=citations,
            trace=[],
            engine_id=self.engine_id,
            engine_model=f"manual-import-{self._provider_name}",
            structured_version="snapshot.v1",
        )


__all__ = [
    "ManualImportEngineAdapter",
    "RealEngineAdapter",
    "extract_recommendations_from_answer",
    "match_citations_to_chunks",
]
