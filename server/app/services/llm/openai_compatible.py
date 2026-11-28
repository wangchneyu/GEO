"""OpenAI 兼容 Provider（契约 05 §6.2）。

- `POST {base_url}/chat/completions` 与 `POST {base_url}/embeddings`；
- 有 response_schema 时同时使用 response_format=json_object 且把 schema 附在
  system prompt 中（端点不支持 response_format 时仍能按提示输出 JSON）；
- 超时/连接失败/429/5xx：指数退避重试，最多 `max_retries` 次；
- 400/401/403/404：直接失败，不重试；
- JSON 解析/校验失败：最多重试 2 次，仍失败抛 `LLMFormatError`；
- API Key 只从配置读入内存，不写日志/异常文本/数据库。
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from typing import Any

from .base import (
    LLMConfigError,
    LLMFormatError,
    LLMProvider,
    LLMRequestError,
    LLMResponse,
    LlmMessage,
    normalize_messages,
    parse_structured,
    resolve_call_site,
)

PROVIDER_NAME = "openai_compatible"
FORMAT_RETRIES = 2
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_MAX_SECONDS = 8.0
SCHEMA_HINT_TEMPLATE = (
    "只输出一个 JSON 对象，不要输出解释性文字。必须符合以下 JSON Schema：\n{schema}"
)


class OpenAICompatibleProvider:
    name = PROVIDER_NAME

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or ""
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))

    # -- 配置 -----------------------------------------------------------
    def _require_config(self) -> None:
        missing = []
        if not self.api_key:
            missing.append("LLM_API_KEY")
        if not self.base_url:
            missing.append("LLM_BASE_URL")
        if not self.model:
            missing.append("LLM_MODEL")
        if missing:
            raise LLMConfigError(
                "llm provider not configured, missing: " + ", ".join(missing)
            )

    # -- HTTP -----------------------------------------------------------
    def _post(self, path: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        self._require_config()
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        finally:
            latency_ms = int((time.perf_counter() - started) * 1000)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LLMFormatError("upstream response is not json") from exc
        if not isinstance(data, dict):
            raise LLMFormatError("upstream response json root must be object")
        return data, latency_ms

    def _is_retryable(self, exc: Exception) -> bool:
        if isinstance(exc, urllib.error.HTTPError):
            return exc.code in (408, 429) or exc.code >= 500
        return isinstance(
            exc, (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError)
        )

    def _http_call(self, payload: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
        """执行 chat/completions；返回 (data, latency_ms, attempts)。

        只对网络类/429/5xx 重试；400/401/403/404 直接抛 LLMRequestError。
        """
        attempts = 0
        while True:
            attempts += 1
            try:
                data, latency_ms = self._post("/chat/completions", payload)
                return data, latency_ms, attempts
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    raw = exc.read().decode("utf-8", errors="replace")
                    detail = raw[:300]
                except Exception:  # noqa: BLE001 - 错误体不可读时不阻塞
                    detail = ""
                if not self._is_retryable(exc):
                    raise LLMRequestError(
                        f"llm http error {exc.code}: {detail or exc.reason}"
                    ) from exc
                last_error: Exception = LLMRequestError(
                    f"llm http error {exc.code}: {detail or exc.reason}"
                )
            except Exception as exc:  # noqa: BLE001 - 统一分类
                if not self._is_retryable(exc):
                    raise
                last_error = LLMRequestError(f"llm connection error: {exc}")

            if attempts > self.max_retries:
                raise last_error
            time.sleep(
                min(BACKOFF_BASE_SECONDS * (2 ** (attempts - 1)), BACKOFF_MAX_SECONDS)
            )

    # -- 接口 -----------------------------------------------------------
    def _request_payload(
        self,
        messages: list[LlmMessage],
        response_schema: dict[str, Any] | None,
        temperature: float,
    ) -> dict[str, Any]:
        serialized = [message.as_dict() for message in messages]
        if response_schema is not None:
            hint = SCHEMA_HINT_TEMPLATE.format(
                schema=json.dumps(response_schema, ensure_ascii=False)
            )
            serialized = [
                {
                    "role": "system",
                    "content": f"{serialized[0]['content']}\n{hint}"
                    if serialized and serialized[0]["role"] == "system"
                    else hint,
                },
                *(
                    serialized[1:]
                    if serialized and serialized[0]["role"] == "system"
                    else serialized
                ),
            ]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": serialized,
            "temperature": temperature,
        }
        if response_schema is not None and "reasoner" not in self.model.lower():
            payload["response_format"] = {"type": "json_object"}
        return payload

    def chat(
        self,
        messages: list[LlmMessage] | list[dict[str, str]],
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        *,
        call_site: str | None = None,
        validator=None,
    ) -> LLMResponse:
        self._require_config()
        normalized = normalize_messages(messages)
        site = resolve_call_site(call_site)
        working = list(normalized)
        format_attempts = 0
        total_latency = 0
        prompt_tokens = 0
        completion_tokens = 0
        last_error: Exception | None = None
        while format_attempts <= FORMAT_RETRIES:
            format_attempts += 1
            payload = self._request_payload(working, response_schema, temperature)
            data, latency_ms, _http_attempts = self._http_call(payload)
            total_latency += latency_ms
            usage = data.get("usage") or {}
            prompt_tokens += int(usage.get("prompt_tokens") or 0)
            completion_tokens += int(usage.get("completion_tokens") or 0)
            try:
                choices = data.get("choices") or []
                if not choices:
                    raise ValueError("empty choices")
                content = choices[0].get("message", {}).get("content")
                text = content or ""
                parsed = parse_structured(text, response_schema, validator)
                last_error = None
            except Exception as exc:  # noqa: BLE001 - 解析/校验类
                last_error = exc
                working = [
                    *normalized,
                    LlmMessage(
                        "user",
                        "上一次输出不可用："
                        f"{exc}。请只输出符合 Schema 的 JSON 对象，不要解释。",
                    ),
                ]
                continue
            result_usage = {
                "provider": self.name,
                "model": self.model,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "latency_ms": total_latency,
                "call_site": site,
                "attempts": format_attempts,
                "estimated": False,
            }
            return LLMResponse(
                text=text,
                parsed=parsed,
                model=self.model,
                usage=result_usage,
                latency_ms=total_latency,
                provider=self.name,
            )
        raise LLMFormatError(
            f"structured output invalid after {format_attempts} attempts: {last_error}"
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        self._require_config()
        data, _latency, _attempts = self._http_call_embeddings(
            {"model": self.model, "input": list(texts)}
        )
        rows = data.get("data") or []
        vectors = [row.get("embedding") for row in rows if isinstance(row, dict)]
        if len(vectors) != len(texts) or any(not isinstance(v, list) for v in vectors):
            raise LLMFormatError("embedding response shape mismatch")
        return [[float(value) for value in vector] for vector in vectors]

    def _http_call_embeddings(
        self, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], int, int]:
        attempts = 0
        while True:
            attempts += 1
            try:
                data, latency_ms = self._post("/embeddings", payload)
                return data, latency_ms, attempts
            except urllib.error.HTTPError as exc:
                if not self._is_retryable(exc):
                    raise LLMRequestError(f"llm http error {exc.code}") from exc
                last_error: Exception = LLMRequestError(
                    f"llm http error {exc.code}"
                )
            except Exception as exc:  # noqa: BLE001
                if not self._is_retryable(exc):
                    raise
                last_error = LLMRequestError(f"llm connection error: {exc}")
            if attempts > self.max_retries:
                raise last_error
            time.sleep(
                min(BACKOFF_BASE_SECONDS * (2 ** (attempts - 1)), BACKOFF_MAX_SECONDS)
            )


__all__ = ["FORMAT_RETRIES", "OpenAICompatibleProvider", "PROVIDER_NAME"]