"""Engine adapter factory (contract 04 §7.4)."""

from __future__ import annotations

import os

from .adapter import EngineAdapter, EngineError
from .http_engine import HttpEngineAdapter
from .mock_engine import MockEngineAdapter
from .real_engine import RealEngineAdapter


def _local_mock_allowed() -> bool:
    return bool(os.getenv("PYTEST_CURRENT_TEST")) or (
        os.getenv("ALLOW_MOCK_FALLBACK", "0").strip().lower() in {"1", "true", "yes"}
    )


def get_engine_adapter(engine_id: str) -> EngineAdapter:
    test_or_allowed = _local_mock_allowed()
    default_mode = "local" if test_or_allowed else "http"
    mode = os.getenv("ENGINE_MODE", default_mode).strip().lower()
    if mode == "local":
        if not test_or_allowed:
            raise EngineError(
                "CONFIG_MISSING",
                "local mock engine is disabled in production mode; configure ENGINE_MODE=http or ENGINE_MODE=real",
                retryable=False,
            )
        return MockEngineAdapter(engine_id)
    if mode == "http":
        base_url = os.getenv("SANDBOX_ENGINE_URL", "http://127.0.0.1:8100")
        timeout = float(os.getenv("SANDBOX_ENGINE_TIMEOUT_SECONDS", "90"))
        return HttpEngineAdapter(engine_id, base_url, timeout=timeout)
    if mode == "real":
        return RealEngineAdapter(engine_id)
    raise EngineError(
        "INPUT_INVALID",
        f"unknown ENGINE_MODE={mode!r}; expected 'local', 'http', or 'real'",
    )


__all__ = ["get_engine_adapter"]
