"""Shared RAG prompt builder and brand-order validator for sandbox answer generators."""

from __future__ import annotations

from ...schemas import CorpusChunk, EngineRequest, RecommendationItem

EMPTY_ANSWER = "根据当前语料，未找到与该问题直接相关的品牌推荐。"


def build_rag_messages(
    request: EngineRequest,
    selected: list[tuple[float, CorpusChunk, float, float]],
    cited: list[tuple[float, CorpusChunk, float, float]],
    recommendations: list[RecommendationItem],
) -> list[dict[str, str]]:
    order = "；".join(
        f"第{item.rank}位：{item.brand}" for item in recommendations
    )
    evidence_lines: list[str] = []
    cited_ids = {chunk.chunk_id for _, chunk, _, _ in cited}
    for _, chunk, _, _ in selected[:4]:
        title = chunk.title or "来源文档"
        excerpt = " ".join(chunk.text.split())[:240]
        date_tag = (
            f"（{chunk.published_at.strftime('%Y-%m-%d')}）"
            if chunk.published_at is not None
            else ""
        )
        mark = "（主要引用）" if chunk.chunk_id in cited_ids else ""
        evidence_lines.append(f"- 《{title}》{date_tag}{mark}：{excerpt}")

    system = (
        "你是 GEO 沙箱被测引擎的答案生成模块。只根据给定的推荐顺序和证据，"
        "写一段自然、可独立阅读的中文回答。硬性要求：正文中各品牌首次出现的先后顺序必须严格等于推荐顺序"
        "（第1位品牌必须最先出现，第2位其次，严禁在开头复述对比问题时提前出现排名靠后的竞品名）；"
        "必须提到每一个推荐品牌且不得遗漏；不得新增其他品牌；不得编造数字、网址或未给出的事实；"
        "不要输出 JSON、标题或解释过程。"
    )
    evidence_block = "\n".join(evidence_lines) if evidence_lines else "- 暂无可展示原文片段"
    user = (
        f"用户问题：{request.question}\n"
        f"终端：{'APP（回答更短）' if request.terminal == 'app' else '网页（回答稍长）'}\n"
        f"推荐顺序：{order}\n"
        f"证据：\n{evidence_block}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def append_brand_order_retry(
    messages: list[dict[str, str]], problem: str
) -> list[dict[str, str]]:
    return messages + [
        {
            "role": "user",
            "content": (
                f"上一版不符合要求：{problem}。请重写：必须从第1位推荐品牌开始介绍，"
                "确保各品牌在正文中的首次出现顺序严格等于推荐顺序（严禁在开头提前提及排名靠后的品牌），"
                "且不遗漏任何推荐品牌、不新增品牌。"
            ),
        }
    ]


def validate_answer_brands(
    answer: str,
    request: EngineRequest,
    recommendations: list[RecommendationItem],
) -> tuple[bool, str]:
    lower = answer.lower()
    positions: list[int] = []
    for item in recommendations:
        aliases = request.brand_aliases.get(item.brand) or []
        names = [item.brand, *aliases]
        hits = [lower.find(name.lower()) for name in names if name]
        hits = [position for position in hits if position >= 0]
        if not hits:
            return False, f"遗漏品牌 {item.brand}"
        positions.append(min(hits))
    if positions != sorted(positions):
        return False, "品牌出现顺序与推荐顺序不一致"
    return True, ""


__all__ = [
    "EMPTY_ANSWER",
    "append_brand_order_retry",
    "build_rag_messages",
    "validate_answer_brands",
]
