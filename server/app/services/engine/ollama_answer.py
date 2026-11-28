"""Optional local-LLM answer writer for the containerized sandbox engine.

Only the prose answer is model-generated. Rankings, citations and trace stay
deterministic (contract 04 §7.3). Failures raise EngineError; there is no
silent fallback to the template writer.
"""

from __future__ import annotations

import httpx

from ...schemas import (
    CorpusChunk,
    EngineRequest,
    RecommendationItem,
)
from .adapter import EngineError
from .rag_prompt import (
    EMPTY_ANSWER,
    append_brand_order_retry,
    build_rag_messages,
    validate_answer_brands,
)


class OllamaAnswerGenerator:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout: float = 75.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._timeout = timeout
        self._transport = transport

    @property
    def model_label(self) -> str:
        return f"ollama-{self.model}"

    def __call__(
        self,
        request: EngineRequest,
        selected: list[tuple[float, CorpusChunk, float, float]],
        cited: list[tuple[float, CorpusChunk, float, float]],
        recommendations: list[RecommendationItem],
    ) -> str:
        if not recommendations:
            return EMPTY_ANSWER

        messages = self._messages(request, selected, cited, recommendations)
        last_problem = ""
        for attempt in range(2):
            if attempt == 1:
                messages = append_brand_order_retry(messages, last_problem)
            answer = self._chat(messages, request.terminal)
            ok, problem = self._validate(answer, request, recommendations)
            if ok:
                return answer
            last_problem = problem
        raise EngineError("FORMAT", f"LLM answer rejected: {last_problem}")

    def _chat(self, messages: list[dict], terminal: str) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": 0.1,
                "top_p": 0.9,
                "num_predict": 160 if terminal == "app" else 260,
                "seed": 42,
            },
        }
        try:
            with httpx.Client(
                timeout=self._timeout,
                transport=self._transport,
                trust_env=False,
            ) as client:
                response = client.post(f"{self.base_url}/api/chat", json=payload)
        except httpx.TimeoutException as exc:
            raise EngineError(
                "TIMEOUT", f"local LLM timeout: {exc}", retryable=True
            ) from exc
        except httpx.RequestError as exc:
            raise EngineError(
                "UPSTREAM", f"local LLM unreachable: {exc}", retryable=True
            ) from exc

        if response.status_code != 200:
            raise EngineError(
                "UPSTREAM",
                f"local LLM HTTP {response.status_code}",
                retryable=response.status_code >= 500,
            )
        try:
            content = response.json()["message"]["content"]
        except Exception as exc:
            raise EngineError("FORMAT", "invalid Ollama response") from exc
        answer = str(content or "").strip()
        if not answer:
            raise EngineError("FORMAT", "local LLM returned an empty answer")
        return answer

    @staticmethod
    def _messages(
        request: EngineRequest,
        selected: list[tuple[float, CorpusChunk, float, float]],
        cited: list[tuple[float, CorpusChunk, float, float]],
        recommendations: list[RecommendationItem],
    ) -> list[dict]:
        return build_rag_messages(request, selected, cited, recommendations)

    @staticmethod
    def _validate(
        answer: str,
        request: EngineRequest,
        recommendations: list[RecommendationItem],
    ) -> tuple[bool, str]:
        return validate_answer_brands(answer, request, recommendations)


__all__ = ["OllamaAnswerGenerator"]
