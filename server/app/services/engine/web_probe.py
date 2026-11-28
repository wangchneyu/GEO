"""External web search client and DeepSeek live public-web probe adapter."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from ...schemas import CorpusChunk, EngineRequest, EngineResult
from .adapter import EngineError
from .real_engine import (
    VALID_ENGINES,
    extract_recommendations_from_answer,
    match_citations_to_chunks,
)

SUPPORTED_SEARCH_PROVIDERS = ("bocha", "tavily", "serper")


@dataclass(slots=True)
class WebSearchSnippet:
    title: str
    url: str
    domain: str
    snippet: str
    site_name: str | None = None
    published_at: str | None = None


def _extract_domain(url: str) -> str:
    try:
        return urlparse(url).netloc.lower().strip()
    except Exception:
        return ""


def _parse_bocha_items(body: dict[str, Any]) -> list[WebSearchSnippet]:
    data = body.get("data") if isinstance(body.get("data"), dict) else body
    web_pages = data.get("webPages") if isinstance(data, dict) else None
    raw_items = web_pages.get("value") if isinstance(web_pages, dict) else []
    if not isinstance(raw_items, list):
        return []
    out: list[WebSearchSnippet] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        snippet = str(item.get("summary") or item.get("snippet") or "").strip()
        title = str(item.get("name") or item.get("title") or url).strip()
        site_name = str(item.get("siteName") or "").strip() or None
        published_at = str(item.get("datePublished") or item.get("dateLastCrawled") or "").strip() or None
        out.append(
            WebSearchSnippet(
                title=title,
                url=url,
                domain=_extract_domain(url),
                snippet=snippet,
                site_name=site_name,
                published_at=published_at,
            )
        )
    return out


def _parse_tavily_items(body: dict[str, Any]) -> list[WebSearchSnippet]:
    raw_items = body.get("results") or []
    if not isinstance(raw_items, list):
        return []
    out: list[WebSearchSnippet] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        snippet = str(item.get("content") or item.get("snippet") or "").strip()
        title = str(item.get("title") or url).strip()
        published_at = str(item.get("published_date") or "").strip() or None
        out.append(
            WebSearchSnippet(
                title=title,
                url=url,
                domain=_extract_domain(url),
                snippet=snippet,
                site_name=_extract_domain(url) or None,
                published_at=published_at,
            )
        )
    return out


def _parse_serper_items(body: dict[str, Any]) -> list[WebSearchSnippet]:
    raw_items = body.get("organic") or []
    if not isinstance(raw_items, list):
        return []
    out: list[WebSearchSnippet] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("link") or item.get("url") or "").strip()
        if not url:
            continue
        snippet = str(item.get("snippet") or "").strip()
        title = str(item.get("title") or url).strip()
        published_at = str(item.get("date") or "").strip() or None
        out.append(
            WebSearchSnippet(
                title=title,
                url=url,
                domain=_extract_domain(url),
                snippet=snippet,
                site_name=_extract_domain(url) or None,
                published_at=published_at,
            )
        )
    return out


class WebSearchClient:
    """Official REST web-search client supporting Bocha / Tavily / Serper."""

    def __init__(
        self,
        *,
        provider: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        raw_provider = (
            provider if provider is not None else os.getenv("WEB_SEARCH_PROVIDER", "bocha")
        )
        self.provider = str(raw_provider or "bocha").strip().lower()
        if self.provider not in SUPPORTED_SEARCH_PROVIDERS:
            raise EngineError(
                "INPUT_INVALID",
                f"unsupported web search provider={self.provider!r}; expected one of {SUPPORTED_SEARCH_PROVIDERS}",
                retryable=False,
            )
        raw_key = (
            api_key if api_key is not None else os.getenv("WEB_SEARCH_API_KEY", "")
        )
        self._api_key = str(raw_key or "").strip()
        raw_timeout = (
            timeout
            if timeout is not None
            else float(os.getenv("WEB_SEARCH_TIMEOUT_SECONDS", "20"))
        )
        self._timeout = float(raw_timeout)
        self._transport = transport

    def search(self, query: str, *, count: int = 6) -> list[WebSearchSnippet]:
        clean_query = (query or "").strip()
        if not clean_query:
            raise EngineError("INPUT_INVALID", "search query must not be empty", retryable=False)
        if not self._api_key:
            raise EngineError(
                "CONFIG_MISSING",
                "WEB_SEARCH_API_KEY is not configured; refusing to fabricate public web search results",
                retryable=False,
            )
        limit = max(1, min(int(count), 10))

        if self.provider == "bocha":
            endpoint = "https://api.bochaai.com/v1/web-search"
            headers = {
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            }
            payload = {"query": clean_query, "summary": True, "count": limit}
            parser = _parse_bocha_items
        elif self.provider == "tavily":
            endpoint = "https://api.tavily.com/search"
            headers = {"Content-Type": "application/json"}
            payload = {
                "api_key": self._api_key,
                "query": clean_query,
                "max_results": limit,
                "search_depth": "basic",
            }
            parser = _parse_tavily_items
        else:
            endpoint = "https://google.serper.dev/search"
            headers = {
                "X-API-KEY": self._api_key,
                "Content-Type": "application/json",
            }
            payload = {"q": clean_query, "num": limit, "gl": "cn", "hl": "zh-cn"}
            parser = _parse_serper_items

        try:
            with httpx.Client(
                timeout=self._timeout,
                transport=self._transport,
                trust_env=False,
            ) as client:
                response = client.post(endpoint, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise EngineError(
                "TIMEOUT",
                f"web search ({self.provider}) timeout: {exc}",
                retryable=True,
            ) from exc
        except httpx.RequestError as exc:
            raise EngineError(
                "UPSTREAM",
                f"web search ({self.provider}) unreachable: {exc}",
                retryable=True,
            ) from exc

        if response.status_code != 200:
            raise EngineError(
                "UPSTREAM",
                f"web search ({self.provider}) HTTP {response.status_code}",
                retryable=response.status_code >= 500 or response.status_code == 429,
            )

        try:
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError("response JSON root must be an object")
            items = parser(body)
        except Exception as exc:
            raise EngineError(
                "FORMAT",
                f"invalid web search ({self.provider}) payload: {exc}",
                retryable=False,
            ) from exc

        deduped: list[WebSearchSnippet] = []
        seen_urls: set[str] = set()
        for item in items:
            norm = item.url.rstrip("/")
            if norm in seen_urls:
                continue
            seen_urls.add(norm)
            deduped.append(item)
            if len(deduped) >= limit:
                break
        return deduped


def _build_probe_messages(
    question: str,
    terminal: str,
    snippets: list[WebSearchSnippet],
) -> list[dict[str, str]]:
    if snippets:
        lines = []
        for idx, item in enumerate(snippets, start=1):
            body = " ".join((item.snippet or "").split())[:280]
            lines.append(
                f"[{idx}] {item.title} ({item.domain})\nURL: {item.url}\n摘要: {body}"
            )
        evidence_block = "\n\n".join(lines)
    else:
        evidence_block = "（未检索到相关公网网页结果）"

    length_hint = (
        "APP 端展示：请控制在 160 字以内、条理紧凑。"
        if terminal == "app"
        else "Web 端展示：请清晰客观作答，在提及品牌或方案对比时自然标注参考编号如 [1]、[2]。"
    )
    system = (
        "你是支持联网搜索的中文 AI 搜索助手。请严格基于给定公网检索结果客观回答用户问题，"
        "不得编造未出现在检索结果中的参数、网址或品牌结论。"
        + length_hint
    )
    user = f"用户问题：{question}\n\n公网实时检索结果：\n{evidence_block}"
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


class DeepSeekWebProbeAdapter:
    """Real public-web probe: External Web Search -> DeepSeek Answer -> Snapshot normalization."""

    def __init__(
        self,
        engine_id: str = "engine_a",
        *,
        search_client: WebSearchClient | None = None,
        search_provider: str | None = None,
        search_api_key: str | None = None,
        llm_api_key: str | None = None,
        llm_base_url: str | None = None,
        llm_model: str | None = None,
        llm_timeout: float | None = None,
        search_transport: httpx.BaseTransport | None = None,
        llm_transport: httpx.BaseTransport | None = None,
    ) -> None:
        if engine_id not in VALID_ENGINES:
            raise EngineError(
                "INPUT_INVALID",
                f"unknown engine_id={engine_id!r}; expected one of {sorted(VALID_ENGINES)}",
                retryable=False,
            )
        self.engine_id = engine_id
        self._search_client = search_client or WebSearchClient(
            provider=search_provider,
            api_key=search_api_key,
            transport=search_transport,
        )
        raw_llm_key = (
            llm_api_key if llm_api_key is not None else os.getenv("LLM_API_KEY", "")
        )
        self._llm_api_key = str(raw_llm_key or "").strip()
        raw_base = (
            llm_base_url
            if llm_base_url is not None
            else os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
        )
        self._llm_base_url = str(raw_base or "https://api.deepseek.com/v1").rstrip("/")
        raw_model = (
            llm_model
            if llm_model is not None
            else os.getenv("LLM_MODEL", "deepseek-chat")
        )
        self._llm_model = str(raw_model or "deepseek-chat").strip()
        self._llm_timeout = float(
            llm_timeout
            if llm_timeout is not None
            else os.getenv("LLM_TIMEOUT_SECONDS", "60")
        )
        self._llm_transport = llm_transport

    def probe(
        self, request: EngineRequest, *, max_results: int = 6
    ) -> tuple[EngineResult, list[WebSearchSnippet]]:
        if request.engine_id != self.engine_id:
            raise EngineError(
                "INPUT_INVALID",
                f"adapter is bound to {self.engine_id}, got {request.engine_id}",
                retryable=False,
            )
        if not self._llm_api_key:
            raise EngineError(
                "CONFIG_MISSING",
                "LLM_API_KEY is not configured",
                retryable=False,
            )

        snippets = self._search_client.search(request.question, count=max_results)
        messages = _build_probe_messages(request.question, request.terminal, snippets)
        payload = {
            "model": self._llm_model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 320 if request.terminal == "app" else 650,
        }
        headers = {
            "Authorization": f"Bearer {self._llm_api_key}",
            "Content-Type": "application/json",
        }

        try:
            with httpx.Client(
                timeout=self._llm_timeout,
                transport=self._llm_transport,
                trust_env=False,
            ) as client:
                response = client.post(
                    f"{self._llm_base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise EngineError(
                "TIMEOUT", f"DeepSeek live-probe timeout: {exc}", retryable=True
            ) from exc
        except httpx.RequestError as exc:
            raise EngineError(
                "UPSTREAM", f"DeepSeek live-probe unreachable: {exc}", retryable=True
            ) from exc

        if response.status_code != 200:
            raise EngineError(
                "UPSTREAM",
                f"DeepSeek live-probe HTTP {response.status_code}",
                retryable=response.status_code >= 500 or response.status_code == 429,
            )

        try:
            body = response.json()
            choices = body.get("choices") or []
            content = choices[0].get("message", {}).get("content") if choices else ""
        except Exception as exc:
            raise EngineError(
                "FORMAT", f"invalid DeepSeek live-probe payload: {exc}", retryable=False
            ) from exc

        clean_answer = str(content or "").strip()
        if not clean_answer:
            raise EngineError(
                "FORMAT", "DeepSeek live-probe returned an empty answer", retryable=False
            )

        raw_citations = [
            {
                "url": item.url,
                "title": item.title,
                "quote": (item.snippet or item.title)[:200],
            }
            for item in snippets
        ]
        citations = match_citations_to_chunks(
            raw_citations,
            request.chunks,
            clean_answer,
            request.brand_aliases,
        )
        cited_texts = [
            f"{item.title} {item.snippet} {item.url}" for item in snippets
        ] + [f"{c.quote} {c.document_title or ''}" for c in citations]
        recommendations = extract_recommendations_from_answer(
            clean_answer, request.brand_aliases, cited_texts
        )
        if request.terminal == "app":
            recommendations = recommendations[:3]

        return (
            EngineResult(
                answer=clean_answer,
                recommendations=recommendations,
                citations=citations,
                trace=[],
                engine_id=self.engine_id,
                engine_model=f"live-deepseek-web-{self._search_client.provider}-{self._llm_model}",
                structured_version="snapshot.v1",
            ),
            snippets,
        )


def live_probe_status() -> dict[str, Any]:
    """Return runtime readiness of public-web live probes without exposing secrets."""
    deepseek_ready = bool(os.getenv("LLM_API_KEY", "").strip())
    deepseek_model = os.getenv("LLM_MODEL", "deepseek-chat").strip() or "deepseek-chat"
    search_provider = (
        os.getenv("WEB_SEARCH_PROVIDER", "bocha").strip().lower() or "bocha"
    )
    if search_provider not in SUPPORTED_SEARCH_PROVIDERS:
        search_provider = "bocha"
    search_ready = bool(os.getenv("WEB_SEARCH_API_KEY", "").strip())

    return {
        "deepseek_configured": deepseek_ready,
        "deepseek_model": deepseek_model,
        "web_search_provider": search_provider,
        "web_search_configured": search_ready,
        "supported_search_providers": list(SUPPORTED_SEARCH_PROVIDERS),
        "providers": [
            {
                "id": "deepseek_web",
                "label": "DeepSeek + 外部联网搜索",
                "status": "ready" if (deepseek_ready and search_ready) else "needs_config",
                "configured": deepseek_ready and search_ready,
                "note": (
                    f"已就绪（{deepseek_model} + {search_provider}）"
                    if (deepseek_ready and search_ready)
                    else "请在 .env 配置 WEB_SEARCH_API_KEY（推荐博查 Bocha）以启用公网联网探测"
                ),
            },
            {
                "id": "qwen_web",
                "label": "通义千问（百炼联网搜索）",
                "status": "planned",
                "configured": False,
                "note": "预留扩展：后续接入百炼 enable_search",
            },
            {
                "id": "kimi_web",
                "label": "Kimi（Moonshot $web_search）",
                "status": "planned",
                "configured": False,
                "note": "预留扩展：后续接入 Moonshot $web_search",
            },
            {
                "id": "doubao_web",
                "label": "豆包（火山方舟联网插件）",
                "status": "planned",
                "configured": False,
                "note": "预留扩展：后续接入 Ark web_search",
            },
        ],
    }


__all__ = [
    "DeepSeekWebProbeAdapter",
    "SUPPORTED_SEARCH_PROVIDERS",
    "WebSearchClient",
    "WebSearchSnippet",
    "live_probe_status",
]
