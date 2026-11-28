"""LLM Provider 工厂（契约 05 §6.1）。

业务代码只 import 本包：
    from app.services.llm import LLMProvider, get_llm_provider

`get_llm_provider()` 每次调用时读取 `app.config` 的当前值：
- 换供应商只改 .env（LLM_PROVIDER/LLM_MODEL/LLM_BASE_URL/LLM_API_KEY）；
- 无密钥时工厂不抛错，第一次 chat/embed 才抛 LLMConfigError。
"""

from __future__ import annotations

import os

from ... import config
from .base import (
    LLMConfigError,
    LLMError,
    LLMFormatError,
    LLMProvider,
    LLMRequestError,
    LLMResponse,
    LlmMessage,
    Validator,
)
from .mock import MOCK_MODEL, MOCK_PROVIDER_NAME, MockLLMProvider
from .openai_compatible import OpenAICompatibleProvider
from .prompts import (
    DRAFT_SCHEMA,
    FACT_EXTRACT_SCHEMA,
    GAP_ANALYSIS_SCHEMA,
    REWRITE_SCHEMA,
    build_draft_messages,
    build_fact_extract_messages,
    build_gap_analysis_messages,
    build_rewrite_messages,
    validate_draft_payload,
    validate_fact_extract_payload,
    validate_gap_analysis_payload,
    validate_rewrite_payload,
)

SUPPORTED_PROVIDERS = ("mock", "openai_compatible")


def _mock_allowed() -> bool:
    return bool(os.getenv("PYTEST_CURRENT_TEST")) or bool(
        getattr(config, "ALLOW_MOCK_FALLBACK", False)
    )


def get_llm_provider(provider: str | None = None) -> LLMProvider:
    """按 LLM_PROVIDER 返回 Provider；实战模式下禁止回退 mock，未知值抛 LLMConfigError。"""
    default_provider = MOCK_PROVIDER_NAME if _mock_allowed() else "openai_compatible"
    selected = (
        provider or getattr(config, "LLM_PROVIDER", default_provider) or default_provider
    ).strip()
    if selected == MOCK_PROVIDER_NAME:
        if not _mock_allowed():
            raise LLMConfigError(
                "mock LLM provider is disabled in production mode; configure LLM_PROVIDER=openai_compatible with LLM_API_KEY"
            )
        return MockLLMProvider()
    if selected == "openai_compatible":
        return OpenAICompatibleProvider(
            base_url=getattr(config, "LLM_BASE_URL", ""),
            api_key=getattr(config, "LLM_API_KEY", ""),
            model=getattr(config, "LLM_MODEL", ""),
            timeout=float(getattr(config, "LLM_TIMEOUT_SECONDS", 30.0) or 30.0),
            max_retries=int(getattr(config, "LLM_MAX_RETRIES", 3) or 0),
        )
    raise LLMConfigError(
        f"unsupported LLM_PROVIDER={selected!r}; expected one of {SUPPORTED_PROVIDERS}"
    )


__all__ = [
    "DRAFT_SCHEMA",
    "FACT_EXTRACT_SCHEMA",
    "GAP_ANALYSIS_SCHEMA",
    "LLMConfigError",
    "LLMError",
    "LLMFormatError",
    "LLMProvider",
    "LLMRequestError",
    "LLMResponse",
    "LlmMessage",
    "MOCK_MODEL",
    "MOCK_PROVIDER_NAME",
    "MockLLMProvider",
    "OpenAICompatibleProvider",
    "REWRITE_SCHEMA",
    "SUPPORTED_PROVIDERS",
    "Validator",
    "build_draft_messages",
    "build_fact_extract_messages",
    "build_gap_analysis_messages",
    "build_rewrite_messages",
    "get_llm_provider",
    "validate_draft_payload",
    "validate_fact_extract_payload",
    "validate_gap_analysis_payload",
    "validate_rewrite_payload",
]