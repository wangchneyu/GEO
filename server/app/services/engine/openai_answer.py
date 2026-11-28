"""OpenAI-compatible / DeepSeek RAG answer generator for the sandbox engine.

Only the prose answer is model-generated from the retrieved RAG context chunks.
Rankings, citations, and retrieval traces remain deterministic (contract 04 §7.3).
"""

from __future__ import annotations

import httpx

from ...schemas import CorpusChunk, EngineRequest, RecommendationItem
from .adapter import EngineError
from .rag_prompt import (
    EMPTY_ANSWER,
    append_brand_order_retry,
    build_rag_messages,
    validate_answer_brands,
)


class OpenAIAnswerGenerator:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 45.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = (api_key or "").strip()
        self.model = (model or "deepseek-chat").strip()
        self._timeout = float(timeout)
        self._transport = transport

    @property
    def model_label(self) -> str:
        if "deepseek" in self.base_url.lower() or self.model.lower().startswith(
            "deepseek"
        ):
            return f"deepseek-{self.model}"
        return f"openai-{self.model}"

    def __call__(
        self,
        request: EngineRequest,
        selected: list[tuple[float, CorpusChunk, float, float]],
        cited: list[tuple[float, CorpusChunk, float, float]],
        recommendations: list[RecommendationItem],
    ) -> str:
        if not recommendations:
            return EMPTY_ANSWER
        if not self.api_key:
            raise EngineError(
                "CONFIG_MISSING",
                "SANDBOX_LLM_API_KEY is not configured; refusing to fabricate LLM answer",
                retryable=False,
            )
        if not self.base_url:
            raise EngineError(
                "CONFIG_MISSING",
                "SANDBOX_LLM_BASE_URL is not configured",
                retryable=False,
            )

        messages = build_rag_messages(request, selected, cited, recommendations)
        last_problem = ""
        for attempt in range(3):
            if attempt >= 1:
                messages = append_brand_order_retry(messages, last_problem)
            answer = self._chat(messages, request.terminal)
            ok, problem = validate_answer_brands(answer, request, recommendations)
            if ok:
                return answer
            last_problem = problem
        raise EngineError("FORMAT", f"LLM answer rejected: {last_problem}")

    def _chat(self, messages: list[dict[str, str]], terminal: str) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": 220 if terminal == "app" else 420,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(
                timeout=self._timeout,
                transport=self._transport,
                trust_env=False,
            ) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise EngineError(
                "TIMEOUT", f"sandbox LLM timeout: {exc}", retryable=True
            ) from exc
        except httpx.RequestError as exc:
            raise EngineError(
                "UPSTREAM", f"sandbox LLM unreachable: {exc}", retryable=True
            ) from exc

        if response.status_code != 200:
            retryable = response.status_code in {408, 429} or response.status_code >= 500
            raise EngineError(
                "UPSTREAM",
                f"sandbox LLM HTTP {response.status_code}",
                retryable=retryable,
            )

        try:
            body = response.json()
            choices = body.get("choices") or []
            content = choices[0].get("message", {}).get("content") if choices else ""
        except Exception as exc:
            raise EngineError("FORMAT", "invalid OpenAI-compatible response") from exc

        answer = str(content or "").strip()
        if not answer:
            raise EngineError("FORMAT", "sandbox LLM returned an empty answer")
        return answer


__all__ = ["OpenAIAnswerGenerator"]
