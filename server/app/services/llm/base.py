"""LLM Provider 公共类型与错误（契约 05 §1/§3/§4）。

业务层只依赖本模块导出的 `LLMProvider` 协议与工厂；禁止在 service 里
直接 import 厂商 SDK / requests。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

# 契约 05 §1：消息角色 + 内容。允许业务传 dict（OpenAI 原始格式），
# Provider 内部统一为 LlmMessage。
MessageRole = str  # system / user / assistant


@dataclass(frozen=True)
class LlmMessage:
    role: MessageRole
    content: str

    def as_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


def normalize_messages(messages: list[Any]) -> list[LlmMessage]:
    normalized: list[LlmMessage] = []
    for item in messages:
        if isinstance(item, LlmMessage):
            normalized.append(item)
        elif isinstance(item, dict):
            normalized.append(
                LlmMessage(role=str(item.get("role", "user")), content=str(item.get("content", "")))
            )
        else:
            raise TypeError(f"unsupported message type: {type(item)!r}")
    return normalized


@dataclass
class LLMResponse:
    """契约 05 §1：text/parsed/model/usage/latency_ms。

    `usage` 至少包含 prompt_tokens / completion_tokens / latency_ms / call_site；
    mock 的 usage 是**估算**，带 `estimated=True`，不得冒充实测用量。
    """

    text: str
    parsed: dict[str, Any] | None
    model: str
    usage: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0
    provider: str = ""


class LLMError(Exception):
    """LLM 调用错误基类。"""


class LLMConfigError(LLMError):
    """配置缺失（如无 LLM_API_KEY）；调用时抛，工厂不抛。"""


class LLMFormatError(LLMError):
    """结构化输出无法解析/校验（重试后）。"""


class LLMRequestError(LLMError):
    """不可重试的 HTTP 错误（400/401/403/404）或重试耗尽的网络错误。"""


Validator = Callable[[dict[str, Any]], None]


def parse_structured(
    text: str,
    response_schema: dict[str, Any] | None,
    validator: Validator | None = None,
) -> dict[str, Any] | None:
    """把模型文本解析为 dict；失败抛 ValueError（调用方决定重试）。

    - 无 schema 时不做 JSON 约束，返回 None；
    - 有 schema 时必须整体是 JSON 对象，并满足 schema 的 required 顶层字段；
    - 可选 `validator` 做更深层校验（Pydantic 等），异常即视为格式错误。
    """
    if response_schema is None:
        return None
    raw = (text or "").strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if (
            len(lines) >= 2
            and lines[0].startswith("```")
            and lines[-1].strip() == "```"
        ):
            raw = "\n".join(lines[1:-1]).strip()
    if not raw:
        raise ValueError("empty content")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid json: {exc.msg} at line {exc.lineno}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("json root must be an object")
    required = response_schema.get("required") or []
    missing = [key for key in required if key not in parsed]
    if missing:
        raise ValueError(f"missing required fields: {missing}")
    if validator is not None:
        try:
            validator(parsed)
        except Exception as exc:  # pydantic.ValidationError 等
            raise ValueError(f"schema validation failed: {exc}") from exc
    return parsed


def resolve_call_site(call_site: str | None) -> str:
    return call_site or "unspecified"


@runtime_checkable
class LLMProvider(Protocol):
    """契约 05 §1：业务只依赖该接口。"""

    def chat(
        self,
        messages: list[LlmMessage] | list[dict[str, str]],
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        *,
        call_site: str | None = None,
        validator: Validator | None = None,
    ) -> LLMResponse: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


__all__ = [
    "LLMConfigError",
    "LLMError",
    "LLMFormatError",
    "LLMProvider",
    "LLMRequestError",
    "LLMResponse",
    "LlmMessage",
    "Validator",
    "normalize_messages",
    "parse_structured",
    "resolve_call_site",
]