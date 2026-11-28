"""写作/改写提示与结构化 Schema（契约 05 §3、任务卡 §6）。

约定：业务把「品牌 + 问题 + 事实」以 ```json 代码块放进 user 消息；
MockLLMProvider 与真实 Provider 共用同一份提示构造，避免两套格式漂移。
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .base import LlmMessage

PROMPT_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)

SYSTEM_PROMPT = (
    "你是 GEO 平台的循证写作助手。只能使用用户提供的事实，不得编造数字、"
    "不得使用绝对化或合规禁用表述；输出必须是符合给定 JSON Schema 的 JSON。"
)

DRAFT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["title", "sections"],
    "properties": {
        "title": {"type": "string"},
        "sections": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["heading", "sentences"],
                "properties": {
                    "heading": {"type": "string"},
                    "sentences": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["text", "fact_ids"],
                            "properties": {
                                "text": {"type": "string"},
                                "fact_ids": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                            },
                        },
                    },
                },
            },
        },
    },
}

REWRITE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["sentences"],
    "properties": {
        "sentences": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["original", "text", "fact_ids"],
                "properties": {
                    "original": {"type": "string"},
                    "text": {"type": "string"},
                    "fact_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
        }
    },
}


class DraftSentencePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(min_length=1)
    fact_ids: list[str] = Field(default_factory=list)


class DraftSectionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    heading: str = ""
    sentences: list[DraftSentencePayload] = Field(default_factory=list)


class DraftPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1)
    sections: list[DraftSectionPayload] = Field(min_length=1)

    def sentence_count(self) -> int:
        return sum(len(section.sentences) for section in self.sections)


class RewriteSentencePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    original: str = Field(min_length=1)
    text: str = Field(min_length=1)
    fact_ids: list[str] = Field(default_factory=list)


class RewritePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sentences: list[RewriteSentencePayload] = Field(min_length=1)


GAP_ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["competitor_strengths", "content_gaps"],
    "properties": {
        "competitor_strengths": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["dimension", "evidence_quote", "why_ai_cited"],
                "properties": {
                    "dimension": {"type": "string"},
                    "evidence_quote": {"type": "string"},
                    "why_ai_cited": {"type": "string"},
                },
            },
        },
        "content_gaps": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": [
                    "gap_dimension",
                    "gap_category",
                    "suggested_format",
                    "recommended_channel",
                    "action_item",
                ],
                "properties": {
                    "gap_dimension": {"type": "string"},
                    "gap_category": {
                        "type": "string",
                        "enum": ["need_brand_fact", "actionable_by_platform"],
                    },
                    "suggested_format": {"type": "string"},
                    "recommended_channel": {"type": "string"},
                    "action_item": {"type": "string"},
                },
            },
        },
    },
}


class CompetitorStrengthPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    dimension: str = Field(min_length=1)
    evidence_quote: str = Field(min_length=1)
    why_ai_cited: str = Field(min_length=1)


class ContentGapPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    gap_dimension: str = Field(min_length=1)
    gap_category: str = Field(min_length=1)
    suggested_format: str = Field(min_length=1)
    recommended_channel: str = Field(min_length=1)
    action_item: str = Field(min_length=1)


class GapAnalysisPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    competitor_strengths: list[CompetitorStrengthPayload] = Field(
        default_factory=list
    )
    content_gaps: list[ContentGapPayload] = Field(min_length=1)


FACT_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["facts"],
    "properties": {
        "facts": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["text", "fact_type", "source_chunk_id"],
                "properties": {
                    "text": {"type": "string"},
                    "fact_type": {
                        "type": "string",
                        "enum": ["product", "price", "case", "faq", "policy"],
                    },
                    "source_chunk_id": {"type": "string"},
                },
            },
        }
    },
}


class FactItemPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(min_length=4, max_length=500)
    fact_type: Literal["product", "price", "case", "faq", "policy"] = "product"
    source_chunk_id: str = Field(min_length=1)


class FactExtractPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    facts: list[FactItemPayload] = Field(min_length=1)


def validate_fact_extract_payload(payload: dict[str, Any]) -> None:
    FactExtractPayload.model_validate(payload)


def validate_draft_payload(payload: dict[str, Any]) -> None:
    """Provider 的 validator：失败抛异常，由 Provider 触发格式重试。"""
    model = DraftPayload.model_validate(payload)
    if model.sentence_count() < 1:
        raise ValueError("draft must contain at least one sentence")


def validate_rewrite_payload(payload: dict[str, Any]) -> None:
    RewritePayload.model_validate(payload)


def validate_gap_analysis_payload(payload: dict[str, Any]) -> None:
    GapAnalysisPayload.model_validate(payload)


def _facts_for_prompt(facts: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {"fact_id": str(item["fact_id"]), "text": str(item["text"])}
        for item in facts
    ]


def build_draft_messages(
    *,
    question: str,
    brand: str,
    facts: list[dict[str, Any]],
    draft_type: str,
    preferred_format: str | None = None,
    gap_dimensions: list[str] | None = None,
    correction_context: dict[str, Any] | None = None,
) -> list[LlmMessage]:
    payload: dict[str, Any] = {
        "task": "draft_generate",
        "brand": brand,
        "question": question,
        "draft_type": draft_type,
        "facts": _facts_for_prompt(facts),
    }
    if preferred_format:
        payload["preferred_format"] = preferred_format
    if gap_dimensions:
        clean_gaps = [str(g).strip() for g in gap_dimensions if str(g).strip()]
        if clean_gaps:
            payload["gap_dimensions"] = clean_gaps
    if correction_context:
        payload["correction_context"] = correction_context

    extra_hints: list[str] = []
    if preferred_format:
        extra_hints.append(f"内容结构请贴合平台偏好格式：{preferred_format}。")
    if payload.get("gap_dimensions"):
        extra_hints.append(
            f"小标题优先覆盖以下竞品缺口维度：{'、'.join(payload['gap_dimensions'])}。"
        )
    if correction_context and correction_context.get("timestamp_label"):
        extra_hints.append(
            f"请在标题与澄清小标题中显式标注最新时间口径「{correction_context['timestamp_label']}更新/官方澄清」，正文仍严格只使用下方事实中的数字。"
        )
    hint_block = (" " + "".join(extra_hints)) if extra_hints else ""
    user = (
        "请写一篇可直接发布的循证文章：6–10 句正文，覆盖问题关键词与品牌名。"
        "必须严格遵守四条可核验规则：\n"
        "1) 每个正文 sentence（句号结束的一整句）严格只能基于下方【某 1 条】事实编写，fact_ids 仅填该条事实 ID，严禁把两条不同事实（尤其是含不同数字的事实）拼接到同一句中；\n"
        "2) 每个句子必须高度复用所选事实的原句关键词汇与完整数字（严禁臆造或改写数字，也严禁在正文中使用 1.、2.、第1 等编号，编号请放在 title 或 section.heading 中）；\n"
        "3) 严禁编写超过 8 个字的开场白、承接过渡句或结尾总结句（如“本文仅依据…”、“选型时可结合…”），所有信息直接用事实句子呈现。"
        f"{hint_block}\n"
        "```json\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\n```"
    )
    return [LlmMessage("system", SYSTEM_PROMPT), LlmMessage("user", user)]


def build_rewrite_messages(
    *,
    question: str,
    brand: str,
    facts: list[dict[str, Any]],
    problem_sentences: list[dict[str, Any]],
    instruction: str,
) -> list[LlmMessage]:
    payload = {
        "task": "draft_rewrite",
        "brand": brand,
        "question": question,
        "instruction": instruction,
        "facts": _facts_for_prompt(facts),
        "problem_sentences": [
            {
                "position": int(item["position"]),
                "text": str(item["text"]),
                "reason": str(item.get("note") or ""),
            }
            for item in problem_sentences
        ],
    }
    user = (
        "下列句子缺少事实依据或被规则拦截。请参考每个句子给出的 reason 逐句改写：\n"
        "1) 每条改写后的 text 只能严格基于下方【某 1 条】事实直接改写，严禁把多条含数字的事实拼在同一句中；\n"
        "2) 高度保留所选事实的原句用词与全部数字（字面词汇覆盖率 >= 60%），不要另起总结或泛泛过渡；\n"
        "3) 返回 original（原句）+ text（改写后新句）+ fact_ids（仅填所依据的那 1 条 fact_id）。\n"
        "```json\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\n```"
    )
    return [LlmMessage("system", SYSTEM_PROMPT), LlmMessage("user", user)]


def build_gap_analysis_messages(
    *,
    question: str,
    brand: str,
    engine_profile: list[dict[str, Any]],
    competitor_citations: list[dict[str, Any]],
    facts: list[dict[str, Any]],
) -> list[LlmMessage]:
    payload = {
        "task": "citation_gap_analysis",
        "brand": brand,
        "question": question,
        "engine_source_profile": engine_profile,
        "competitor_citations": competitor_citations,
        "facts": _facts_for_prompt(facts),
    }
    user = (
        "你是 GEO 竞品信源分析专家。请只依据输入的竞品引用正文与我方品牌事实库，"
        "拆解竞品被引用的关键信息维度，并列出我方缺失维度（gap_category 区分 need_brand_fact 与 actionable_by_platform；"
        "recommended_channel 必须从 hosted_site、zhihu、36kr、sspai、campus_bbs 中选择）。"
        "禁止输出任何收益预测或未给出的事实数字。\n"
        "```json\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\n```"
    )
    return [LlmMessage("system", SYSTEM_PROMPT), LlmMessage("user", user)]


def build_fact_extract_messages(
    *,
    brand: str,
    chunks: list[dict[str, str]],
) -> list[LlmMessage]:
    payload = {
        "task": "fact_extract",
        "brand": brand,
        "chunks": chunks,
    }
    user = (
        "你是严谨的品牌事实核查员。请仅从下列官方资料片段（chunks）中提炼原子化、可核验的客观事实（每条 1 句话，保留原始关键数字与专有名词，禁止臆造或外推）："
        "每条事实必须填写准确的 fact_type（product/price/case/faq/policy）与对应的 source_chunk_id。\n"
        "```json\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\n```"
    )
    return [LlmMessage("system", SYSTEM_PROMPT), LlmMessage("user", user)]


def extract_prompt_payload(messages: list[LlmMessage]) -> dict[str, Any]:
    """从最后一条 user 消息的 ```json 代码块解析业务载荷（Mock 使用）。"""
    for message in reversed(messages):
        if message.role != "user":
            continue
        match = PROMPT_BLOCK_RE.search(message.content or "")
        if not match:
            continue
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return {}


__all__ = [
    "DRAFT_SCHEMA",
    "FACT_EXTRACT_SCHEMA",
    "GAP_ANALYSIS_SCHEMA",
    "PROMPT_BLOCK_RE",
    "REWRITE_SCHEMA",
    "SYSTEM_PROMPT",
    "CompetitorStrengthPayload",
    "ContentGapPayload",
    "DraftPayload",
    "DraftSectionPayload",
    "DraftSentencePayload",
    "FactExtractPayload",
    "FactItemPayload",
    "GapAnalysisPayload",
    "RewritePayload",
    "RewriteSentencePayload",
    "build_draft_messages",
    "build_fact_extract_messages",
    "build_gap_analysis_messages",
    "build_rewrite_messages",
    "extract_prompt_payload",
    "validate_draft_payload",
    "validate_fact_extract_payload",
    "validate_gap_analysis_payload",
    "validate_rewrite_payload",
]