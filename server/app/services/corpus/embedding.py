"""Deterministic local embedding（local-hash-v1）。

为什么不用真实 embedding：
- 本机/离线演示不依赖网络，也不允许调用真实厂商 API；
- 需要完全可复现：同一文本在任何机器、任何进程都应得到同一向量；
- 需要把 1024 维向量写进 `chunks.embedding`（JSON list[float]），当前没有 pgvector。

实现方式：哈希词袋 + 符号哈希（signed hashing trick）。
- 中文按字符二元组（bigram）切分；英文/数字按词切分；
- 每个 token 用 blake2b 哈希到固定维度并随机取正负号，词频按 1 + ln(tf) 加权；
- 向量做 L2 归一化。

局限（必须如实标注）：这是**词法哈希向量**，不是语义 embedding。它只能捕捉
字面重叠，同义改写、跨语言表述无法匹配；后续应替换为真实 embedding，
替换时保持 `embed_text(text) -> list[float]` 与 `EMBEDDING_MODEL` 常量。
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from functools import lru_cache

EMBEDDING_DIM = 1024
EMBEDDING_MODEL = "local-hash-v1"

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_WORD_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """把文本切成用于哈希的词法单元。

    中文：连续汉字串切为字符 bigram（单字串保留单字）；
    英文/数字：按连续字母数字串保留为词，避免 "2026" 之类数字丢失。
    """
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    tokens: list[str] = []
    for run in _CJK_RE.findall(normalized):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    tokens.extend(_WORD_RE.findall(normalized))
    return tokens


def _bucket(token: str) -> tuple[int, float]:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    index = value % EMBEDDING_DIM
    sign = 1.0 if (value >> 63) & 1 else -1.0
    return index, sign


@lru_cache(maxsize=4096)
def _embed_cached(text: str) -> tuple[float, ...]:
    tokens = tokenize(text)
    if not tokens:
        return tuple(0.0 for _ in range(EMBEDDING_DIM))

    counts: dict[str, int] = {}
    for token in tokens:
        counts[token] = counts.get(token, 0) + 1

    vector = [0.0] * EMBEDDING_DIM
    for token, count in counts.items():
        index, sign = _bucket(token)
        weight = 1.0 + math.log(count)
        vector[index] += sign * weight

    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        return tuple(0.0 for _ in range(EMBEDDING_DIM))
    return tuple(value / norm for value in vector)


def embed_text(text: str) -> list[float]:
    """返回 1024 维、L2 归一化的确定性向量；空文本返回全零向量。"""
    return list(_embed_cached(text or ""))


def embed_texts(texts: list[str]) -> list[list[float]]:
    return [embed_text(text) for text in texts]


def is_valid_embedding(vector: list[float] | None) -> bool:
    """向量可用于余弦相似度的判定：长度正确且非全零。"""
    if not vector or len(vector) != EMBEDDING_DIM:
        return False
    return any(value != 0.0 for value in vector)


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / math.sqrt(left_norm * right_norm)