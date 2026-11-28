"""MockLLMProvider（契约 05 §6.3）。

- 确定性：相同输入产生完全相同的 title/sections 与 usage 估算；
- 6–10 句正文，包含问题关键词与品牌名；
- 只使用 facts 中出现的数字（提示词里的品牌/问题关键词会先去掉数字）；
- `model="mock-geo-1"`，usage 是按字符数估算的可解释小数字；
- 测试可注入 `responses=[dict|str|Exception, ...]` 构造 unsupported、
  forbidden、坏 JSON、空内容与超时；列表耗尽后重复最后一项。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .base import (
    LLMConfigError,
    LLMFormatError,
    LLMProvider,
    LLMResponse,
    LlmMessage,
    normalize_messages,
    parse_structured,
    resolve_call_site,
)
from .prompts import extract_prompt_payload

MOCK_MODEL = "mock-geo-1"
MOCK_PROVIDER_NAME = "mock"
FORMAT_RETRIES = 2
SENTENCE_TARGET = 8
_SENTENCE_END = ("。", "！", "？", "!", "?", "；", ";", ".")
_DIGIT_RE = re.compile(r"\d+(?:\.\d+)?%?")


def _ensure_sentence_end(text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return clean
    if clean.endswith(_SENTENCE_END):
        return clean
    return f"{clean}。"


def _question_keyword(question: str) -> str:
    """提取问题关键词，去掉数字，避免把问题里的数字带进「事实句」。"""
    cleaned = _DIGIT_RE.sub("", question or "")
    cleaned = re.sub(r"[「」『』（）()【】\[\]<>《》\"'“”‘’：:，,。.、；;!?！？\s]+", "", cleaned)
    return cleaned[:18] or "该问题"


def _facts(payload: dict[str, Any]) -> list[dict[str, str]]:
    facts = payload.get("facts") or []
    resolved: list[dict[str, str]] = []
    for item in facts:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        resolved.append({"fact_id": str(item.get("fact_id") or ""), "text": text})
    return resolved


def _generate_draft(payload: dict[str, Any]) -> dict[str, Any]:
    brand = str(payload.get("brand") or "品牌")
    question = str(payload.get("question") or "")
    keyword = _question_keyword(question)
    facts = _facts(payload)
    if not facts:
        facts = [{"fact_id": "", "text": f"{brand}提供可核对的公开信息"}]

    preferred_format = str(payload.get("preferred_format") or "").strip()
    gap_dimensions = [
        str(g).strip() for g in (payload.get("gap_dimensions") or []) if str(g).strip()
    ]
    correction_ctx = payload.get("correction_context") or {}
    ts_label = str(correction_ctx.get("timestamp_label") or "").strip()

    if ts_label:
        prefixes = [
            "最新核对口径：",
            "官方实时信息：",
            "更新后可核对事实：",
            "就「{keyword}」而言，",
            "公开信息显示，",
            "补充核实事实：",
            "关于「{keyword}」，",
            "需要澄清说明的是，",
        ]
    else:
        prefixes = [
            "直接说明：",
            "围绕「{keyword}」，",
            "可核对的信息：",
            "就「{keyword}」而言，",
            "公开信息显示，",
            "补充事实：",
            "关于「{keyword}」，",
            "需要说明的是，",
        ]
    sentences: list[dict[str, Any]] = []
    for index in range(SENTENCE_TARGET):
        fact = facts[index % len(facts)]
        prefix = prefixes[index % len(prefixes)].format(keyword=keyword)
        text = _ensure_sentence_end(f"{prefix}{fact['text']}")
        sentences.append(
            {"text": text, "fact_ids": [fact["fact_id"]] if fact["fact_id"] else []}
        )

    first_heading = (
        f"{ts_label}最新官方澄清：{brand}如何回应「{keyword}」"
        if ts_label
        else f"{brand}如何回应「{keyword}」"
    )
    second_heading = (
        f"重点补齐维度：{gap_dimensions[0]}（可核对事实要点）"
        if gap_dimensions
        else "可核对的事实要点"
    )
    compact_format = (
        preferred_format.split("+")[0].strip()[:24] if preferred_format else ""
    )
    third_heading = (
        f"结构化对比与常见问题（{compact_format}）"
        if compact_format
        else "常见问题"
    )

    sections = [
        {
            "heading": first_heading,
            "sentences": sentences[0:3],
        },
        {
            "heading": second_heading,
            "sentences": sentences[3:6],
        },
        {
            "heading": third_heading,
            "sentences": sentences[6:8],
        },
    ]
    title = (
        f"{brand}：{keyword}官方最新核对说明（{ts_label}更新）"
        if ts_label
        else f"{brand}：{keyword}的循证说明"
    )
    return {
        "title": title,
        "sections": sections,
    }


def _generate_rewrite(payload: dict[str, Any]) -> dict[str, Any]:
    facts = _facts(payload)
    if not facts:
        facts = [{"fact_id": "", "text": "品牌事实暂缺"}]
    problem_sentences = payload.get("problem_sentences") or []
    rewritten: list[dict[str, Any]] = []
    for index, item in enumerate(problem_sentences):
        if not isinstance(item, dict):
            continue
        fact = facts[index % len(facts)]
        text = _ensure_sentence_end(f"依据品牌事实：{fact['text']}")
        rewritten.append(
            {
                "original": str(item.get("text") or ""),
                "text": text,
                "fact_ids": [fact["fact_id"]] if fact["fact_id"] else [],
            }
        )
    if not rewritten:
        fact = facts[0]
        rewritten.append(
            {
                "original": "",
                "text": _ensure_sentence_end(f"依据品牌事实：{fact['text']}"),
                "fact_ids": [fact["fact_id"]] if fact["fact_id"] else [],
            }
        )
    return {"sentences": rewritten}


def _generate_gap_analysis(payload: dict[str, Any]) -> dict[str, Any]:
    brand = str(payload.get("brand") or "本品")
    question = str(payload.get("question") or "")
    citations = payload.get("competitor_citations") or []
    facts = _facts(payload)
    fact_blob = "\n".join(f["text"] for f in facts)
    profiles = payload.get("engine_source_profile") or []
    preferred_channel = "hosted_site"
    if profiles and isinstance(profiles[0], dict):
        preferred_channel = str(
            profiles[0].get("recommended_channel") or "hosted_site"
        )

    strengths: list[dict[str, str]] = []
    for item in citations[:3]:
        if not isinstance(item, dict):
            continue
        quote = str(item.get("quote") or item.get("chunk_text") or "").strip()
        if not quote:
            continue
        comp_brand = str(item.get("brand_name") or "竞品")
        source_type = str(item.get("source_type") or "competitor")
        has_digits = bool(_DIGIT_RE.search(quote))
        dimension = (
            "量化数据与参数指标"
            if has_digits
            else ("第三方媒体/问答背书" if source_type in ("qa", "media", "third_party") else "场景化结构解答")
        )
        strengths.append(
            {
                "dimension": f"{comp_brand} · {dimension}",
                "evidence_quote": quote[:180],
                "why_ai_cited": (
                    f"来源类型={source_type}，包含"
                    + ("具体定量数字且结论前置" if has_digits else "明确场景与直接结论")
                ),
            }
        )
    if not strengths:
        strengths.append(
            {
                "dimension": "直答式结构化说明",
                "evidence_quote": f"针对「{question}」提供了明确推荐与对比结论。",
                "why_ai_cited": "结论前置、段落结构清晰且贴合问题意图。",
            }
        )

    gaps: list[dict[str, str]] = []
    checks = [
        ("pricing_spec", "定价与免费边界说明", ("免费", "收费", "价格", "元", "版"), "pricing_spec"),
        ("quantitative_case", "带口径客户案例数据", ("案例", "课题组", "提升", "效率", "天"), "quantitative_case"),
        ("comparison_table", "与竞品横向差异对比", ("对比", "区别", "竞品", "优势"), "comparison_table"),
        ("faq_direct", "问题直答 FAQ 结构块", ("FAQ", "常见问题", "怎么", "如何"), "faq"),
    ]
    for _key, label, keywords, fmt in checks:
        matched_in_facts = any(kw in fact_blob for kw in keywords)
        if not matched_in_facts:
            gaps.append(
                {
                    "gap_dimension": label,
                    "gap_category": "need_brand_fact",
                    "suggested_format": fmt,
                    "recommended_channel": preferred_channel,
                    "action_item": f"{brand}品牌资料库暂缺「{label}」相关事实，请先在品牌资料库补充真实材料后再生成稿件。",
                }
            )
        else:
            gaps.append(
                {
                    "gap_dimension": label,
                    "gap_category": "actionable_by_platform",
                    "suggested_format": fmt,
                    "recommended_channel": preferred_channel,
                    "action_item": f"事实库已具备「{label}」素材，建议按 {fmt} 格式生成对比/直答页面并投放至 {preferred_channel}。",
                }
            )

    return {
        "competitor_strengths": strengths,
        "content_gaps": gaps[:4],
    }


def _generate_fact_extract(payload: dict[str, Any]) -> dict[str, Any]:
    chunks = list(payload.get("chunks") or [])
    facts: list[dict[str, str]] = []
    for item in chunks:
        chunk_id = str(item.get("chunk_id") or "")
        text = " ".join(str(item.get("text") or "").split()).strip()
        if not chunk_id or not text:
            continue
        sentences = [s.strip() for s in text.replace("；", "。").split("。") if len(s.strip()) >= 8]
        chosen = (sentences[0] + "。") if sentences else text[:200]
        lower = chosen.lower()
        ftype = "product"
        if any(k in lower for k in ("元", "免费", "定价", "价格")):
            ftype = "price"
        elif any(k in lower for k in ("案例", "客户", "用户")):
            ftype = "case"
        elif any(k in lower for k in ("faq", "常见问题", "如何")):
            ftype = "faq"
        elif any(k in lower for k in ("政策", "协议", "隐私")):
            ftype = "policy"
        facts.append(
            {
                "text": chosen[:300],
                "fact_type": ftype,
                "source_chunk_id": chunk_id,
            }
        )
    return {"facts": facts or [{"text": "品牌提供公开产品能力。", "fact_type": "product", "source_chunk_id": str((chunks[0] if chunks else {}).get("chunk_id") or "mock-chunk")}]}


class MockLLMProvider:
    """确定性 mock；`responses` 用于测试注入。"""

    name = MOCK_PROVIDER_NAME
    model = MOCK_MODEL

    def __init__(self, responses: list[Any] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []
        self._index = 0

    # -- 注入与原始响应 -------------------------------------------------
    def _injected(self) -> Any | None:
        if not self.responses:
            return None
        index = min(self._index, len(self.responses) - 1)
        self._index += 1
        return self.responses[index]

    def _default_payload(self, messages: list[LlmMessage]) -> dict[str, Any]:
        payload = extract_prompt_payload(messages)
        task = payload.get("task")
        if task == "draft_rewrite":
            return _generate_rewrite(payload)
        if task == "citation_gap_analysis":
            return _generate_gap_analysis(payload)
        if task == "fact_extract":
            return _generate_fact_extract(payload)
        return _generate_draft(payload)

    def _raw_once(self, messages: list[LlmMessage]) -> str:
        injected = self._injected()
        if injected is None:
            return json.dumps(self._default_payload(messages), ensure_ascii=False)
        if isinstance(injected, BaseException):
            raise injected
        if isinstance(injected, dict):
            return json.dumps(injected, ensure_ascii=False)
        return str(injected)

    # -- 接口 -----------------------------------------------------------
    def chat(
        self,
        messages: list[LlmMessage] | list[dict[str, str]],
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        *,
        call_site: str | None = None,
        validator=None,
    ) -> LLMResponse:
        normalized = normalize_messages(messages)
        site = resolve_call_site(call_site)
        prompt_chars = sum(len(message.content) for message in normalized)
        attempts = 0
        last_error: Exception | None = None
        text = ""
        parsed: dict[str, Any] | None = None
        for attempt in range(FORMAT_RETRIES + 1):
            attempts += 1
            try:
                text = self._raw_once(normalized)
                parsed = parse_structured(text, response_schema, validator)
                last_error = None
                break
            except LLMConfigError:
                raise
            except Exception as exc:  # 注入的超时同样直接抛（业务层 502）
                last_error = exc
                if isinstance(exc, (TimeoutError, ConnectionError)):
                    raise
        if last_error is not None:
            raise LLMFormatError(
                f"mock structured output invalid after {attempts} attempts: {last_error}"
            )
        completion_chars = len(text or "")
        usage = {
            "provider": self.name,
            "model": self.model,
            "prompt_tokens": max(1, (prompt_chars + 3) // 4),
            "completion_tokens": max(1, (completion_chars + 3) // 4),
            "total_tokens": max(1, (prompt_chars + 3) // 4)
            + max(1, (completion_chars + 3) // 4),
            "latency_ms": 1 + (prompt_chars + completion_chars) // 50,
            "call_site": site,
            "estimated": True,
            "attempts": attempts,
        }
        response = LLMResponse(
            text=text,
            parsed=parsed,
            model=self.model,
            usage=usage,
            latency_ms=int(usage["latency_ms"]),
            provider=self.name,
        )
        self.calls.append(
            {
                "call_site": site,
                "model": self.model,
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "latency_ms": usage["latency_ms"],
                "attempts": attempts,
            }
        )
        return response

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256((text or "").encode("utf-8")).digest()
            vectors.append(
                [round((digest[index] / 255.0) - 0.5, 6) for index in range(16)]
            )
        return vectors


__all__ = [
    "FORMAT_RETRIES",
    "MOCK_MODEL",
    "MOCK_PROVIDER_NAME",
    "MockLLMProvider",
    "SENTENCE_TARGET",
]