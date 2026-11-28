"""HTTP adapter for the containerized sandbox engine (contract 04 §7)."""

from __future__ import annotations

import httpx

from ...schemas import EngineRequest, EngineResult
from .adapter import EngineAdapter, EngineError

_STATUS_TO_CODE = {
    422: "INPUT_INVALID",
    504: "TIMEOUT",
    502: "UPSTREAM",
}


class HttpEngineAdapter(EngineAdapter):
    def __init__(
        self,
        engine_id: str,
        base_url: str,
        *,
        timeout: float = 90.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.engine_id = engine_id
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport

    def generate(self, request: EngineRequest) -> EngineResult:
        try:
            with httpx.Client(
                timeout=self._timeout,
                transport=self._transport,
                trust_env=False,
            ) as client:
                response = client.post(
                    f"{self._base_url}/internal/generate",
                    json=request.model_dump(mode="json"),
                )
        except httpx.TimeoutException as exc:
            raise EngineError(
                "TIMEOUT", f"sandbox engine timeout: {exc}", retryable=True
            ) from exc
        except httpx.RequestError as exc:
            raise EngineError(
                "UPSTREAM", f"sandbox engine unreachable: {exc}", retryable=True
            ) from exc

        if response.status_code != 200:
            raise self._error_from_response(response)

        try:
            result = EngineResult.model_validate(response.json())
        except Exception as exc:
            raise EngineError(
                "FORMAT", f"invalid sandbox engine response: {exc}"
            ) from exc

        if result.engine_id != request.engine_id:
            raise EngineError(
                "FORMAT",
                f"engine_id mismatch: requested {request.engine_id}, got {result.engine_id}",
            )
        if not result.answer.strip():
            raise EngineError("FORMAT", "sandbox engine returned an empty answer")
        return result

    @staticmethod
    def _error_from_response(response: httpx.Response) -> EngineError:
        code = _STATUS_TO_CODE.get(response.status_code, "UPSTREAM")
        message = f"sandbox engine HTTP {response.status_code}"
        retryable = response.status_code >= 500
        try:
            detail = response.json().get("detail")
            if isinstance(detail, dict):
                code = detail.get("code") or code
                message = str(detail.get("message") or message)
                retryable = bool(detail.get("retryable", retryable))
            elif isinstance(detail, str):
                message = detail
        except Exception:
            pass
        return EngineError(code, message, retryable=retryable)


__all__ = ["HttpEngineAdapter"]
