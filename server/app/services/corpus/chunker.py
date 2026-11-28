"""文档分块与结构分计算。

输入是解析后的块序列（标题/段落/列表/表格），输出 200–500 字、带结构分的片段。
分块规则：
1. 先按标题切段，标题作为片段首行（帮助检索命中主题词）；
2. 段内按段落/列表项顺序合并，单片段不超过 500 字；
3. 不足 200 字的尾片段与相邻片段合并；合并会超长时从相邻片段搬句子；
4. 结构分由标题、列表、数字、表格、多段落、结论词六个信号累加，范围 0–1。

所有阈值都是显式常量，便于测试与后续替换。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MIN_CHUNK_CHARS = 200
MAX_CHUNK_CHARS = 500
TARGET_CHUNK_CHARS = 320

_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_LIST_RE = re.compile(r"^\s*(?:[-*•·]|\d+[.、)）]|\(\d+\))\s*")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")
_CONCLUSION_WORDS = ("结论", "总结", "推荐", "建议", "一句话", "适合", "因此", "总之")


@dataclass
class Block:
    kind: str  # heading / paragraph / list / table
    text: str
    level: int = 0


@dataclass
class ChunkDraft:
    text: str
    position: int
    structure: float
    heading: str | None = None


def _split_sentences(text: str) -> list[str]:
    parts = [part.strip() for part in _SENTENCE_RE.findall(text)]
    return [part for part in parts if part]


_SENTENCE_TOKEN_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?|\n")


def _sentence_tokens(text: str) -> list[str]:
    """保留原始分隔符的句子/换行 token，join 后可还原原文。"""
    return [match.group(0) for match in _SENTENCE_TOKEN_RE.finditer(text)]


def _split_long_text(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """把超长文本按句子边界切成不超过 max_chars 的片段。"""
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    current = ""
    for sentence in _split_sentences(text):
        if len(sentence) > max_chars:
            # 极端情况：单句超长，硬切（优先在标点处，找不到就按长度切）。
            if current:
                pieces.append(current)
                current = ""
            pieces.extend(
                sentence[i : i + max_chars] for i in range(0, len(sentence), max_chars)
            )
            continue
        candidate = f"{current}{sentence}"
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    return pieces


def _looks_like_list(line: str) -> bool:
    return bool(_LIST_RE.match(line))


def score_structure(text: str, heading: str | None = None) -> float:
    """结构清晰度 0–1，由可解释信号累加（每项权重固定）。"""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return 0.0

    score = 0.0
    first_line = lines[0]
    if heading and first_line == heading.strip():
        score += 0.30
    elif len(first_line) <= 32 and len(lines) > 1:
        # 没有显式标题时，首行短句同样视为小标题。
        score += 0.20

    body_lines = lines[1:] if first_line == (heading or "").strip() else lines
    list_lines = sum(1 for line in body_lines if _looks_like_list(line))
    if list_lines >= 2:
        score += 0.20
    elif list_lines == 1:
        score += 0.10

    numbers = _NUMBER_RE.findall(text)
    if len(numbers) >= 2:
        score += 0.15
    elif len(numbers) == 1:
        score += 0.07

    if any("|" in line for line in lines):
        score += 0.15

    if len([line for line in body_lines if not _looks_like_list(line)]) >= 2:
        score += 0.10

    if any(word in text for word in _CONCLUSION_WORDS):
        score += 0.10

    return round(min(1.0, score), 4)


def _group_sections(
    title: str, blocks: list[Block]
) -> list[tuple[str | None, list[Block]]]:
    """按标题切段；标题前的正文归到文档标题段。"""
    sections: list[tuple[str | None, list[Block]]] = []
    current_heading: str | None = None
    current_blocks: list[Block] = []

    for block in blocks:
        if block.kind == "heading":
            if current_blocks or current_heading is not None:
                sections.append((current_heading, current_blocks))
            current_heading = block.text
            current_blocks = []
        else:
            current_blocks.append(block)
    sections.append((current_heading, current_blocks))

    if not sections or (sections[0][0] is None and not sections[0][1]):
        sections = [(title, [])]
    return sections


def _section_units(heading: str | None, blocks: list[Block]) -> list[str]:
    units: list[str] = []
    if heading:
        units.append(heading.strip())
    for block in blocks:
        text = block.text.strip()
        if not text:
            continue
        if block.kind == "list":
            text = f"- {text}"
        units.append(text)
    return units


def _pack_units(units: list[str]) -> list[str]:
    chunks: list[str] = []
    current = ""
    for unit in units:
        candidate = unit if not current else f"{current}\n{unit}"
        if len(candidate) <= MAX_CHUNK_CHARS:
            current = candidate
            continue
        if current:
            chunks.append(current)
        if len(unit) <= MAX_CHUNK_CHARS:
            current = unit
        else:
            parts = _split_long_text(unit)
            chunks.extend(parts[:-1])
            current = parts[-1]
    if current:
        chunks.append(current)
    return chunks


def _move_tail(source: str, target: str, min_source: int) -> tuple[str, str]:
    """从句尾搬句子：保证 source 不低于 min_source，尽量补足 target。

    保留 source 原有换行，避免合并后丢失标题行（标题行影响结构分与可读性）。
    """
    tokens = _sentence_tokens(source)
    while True:
        index = len(tokens) - 1
        while index >= 0 and not tokens[index].strip():
            index -= 1
        if index <= 0:
            break
        head = "".join(tokens[:index]).rstrip()
        tail = "".join(tokens[index:]).strip()
        if not tail or len(head) < min_source:
            break
        candidate = f"{tail}\n{target}"
        if len(candidate) > MAX_CHUNK_CHARS:
            break
        source, target = head, candidate
        tokens = _sentence_tokens(source)
    return source, target


def _fix_min_length(chunks: list[str]) -> list[str]:
    """保证每个片段不少于 MIN_CHUNK_CHARS，同时不超过 MAX_CHUNK_CHARS。"""
    result = list(chunks)
    index = 0
    while index < len(result):
        if len(result[index]) >= MIN_CHUNK_CHARS:
            index += 1
            continue
        if index > 0 and len(result[index - 1]) + 1 + len(result[index]) <= MAX_CHUNK_CHARS:
            result[index - 1] = f"{result[index - 1]}\n{result[index]}"
            del result[index]
            continue
        if (
            index + 1 < len(result)
            and len(result[index]) + 1 + len(result[index + 1]) <= MAX_CHUNK_CHARS
        ):
            result[index] = f"{result[index]}\n{result[index + 1]}"
            del result[index + 1]
            continue
        if index > 0:
            source, target = _move_tail(
                result[index - 1], result[index], MIN_CHUNK_CHARS
            )
            if target != result[index]:
                result[index - 1] = source
                result[index] = target
                if len(result[index]) >= MIN_CHUNK_CHARS:
                    index += 1
                continue
        # 单片段文档且不足下限：保留原文，由调用方按数据问题处理。
        index += 1
    return result


def chunk_blocks(title: str, blocks: list[Block]) -> list[ChunkDraft]:
    """把解析后的块序列切成分块草稿（position 从 0 递增）。

    先按标题切段生成候选文本，再在整篇文档范围内做长度修正，最后计算结构分。
    """
    sections = _group_sections(title, blocks)
    headings = {
        heading.strip()
        for heading, _ in sections
        if heading and heading.strip()
    }
    texts: list[str] = []
    for heading, section_blocks in sections:
        units = _section_units(heading, section_blocks)
        if not units:
            continue
        texts.extend(_pack_units(units))
    texts = _fix_min_length(texts)

    drafts: list[ChunkDraft] = []
    for text in texts:
        first_line = text.splitlines()[0].strip()
        heading = first_line if first_line in headings else None
        drafts.append(
            ChunkDraft(
                text=text,
                position=len(drafts),
                structure=score_structure(text, heading),
                heading=heading,
            )
        )
    if not drafts and title:
        drafts.append(
            ChunkDraft(
                text=title,
                position=0,
                structure=score_structure(title, title),
                heading=title,
            )
        )
    return drafts