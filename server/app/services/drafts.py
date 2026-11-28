"""循证草稿：生成、逐句核验、编辑、重写（契约 02 §3A / 任务卡 §6）。

隔离（契约 01 §3.10、任务卡 §2）：
- 写作输入只读 `brand_facts`、`questions` 与品牌信息；
- **不查询、不导入检索轨迹表**，也不使用引擎内部打分；
- LLM 只负责文字；分句、事实匹配、数字一致与禁用词全部由程序判定。

核验口径：
1. 分句：中英文句号/问号/分号/感叹号；英文句点仅在后接空白或行尾时断句；
2. 事实依据：LLM 返回的 fact_ids 必须存在于该工作台 active facts（无效即忽略，
   继续字面匹配）；事实原文被整句包含，或句子 token 覆盖率 >= 0.55；
3. 数字：句子中的数字必须全部出现在所依据的事实文本中；
4. 禁用词：最好/第一/保证/100%/绝对/永不/包治/国家级 → forbidden；
5. 标题/小标题与 <= 8 字且无数字的过渡句可 supported + note。
`status=verified` 仅当 claims 非空且无 unsupported/forbidden。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import models
from ..schemas import DRAFT_STATUSES
from .corpus.embedding import cosine_similarity, embed_text, tokenize
from .llm import (
    DRAFT_SCHEMA,
    LLMConfigError,
    LLMError,
    LLMFormatError,
    LLMRequestError,
    REWRITE_SCHEMA,
    build_draft_messages,
    build_rewrite_messages,
    get_llm_provider,
    validate_draft_payload,
    validate_rewrite_payload,
)
from .llm.prompts import DraftPayload, RewritePayload
from .monitoring import MonitoringError, get_workbench_or_404

MAX_SELECTED_FACTS = 6
COVERAGE_THRESHOLD = 0.55
TRANSITION_MAX_CHARS = 8
FORBIDDEN_WORDS: tuple[str, ...] = (
    "最好",
    "第一",
    "100%",
    "保证",
    "绝对",
    "永不",
    "包治",
    "国家级",
)
MAX_REWRITE_SENTENCES = 20

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")
_CJK_TERMINATORS = set("。！？!?；;")
_HEADING_PREFIX_RE = re.compile(r"^\s*#{1,6}\s*")
_MARKDOWN_NOISE_RE = re.compile(r"[*_`>~]+")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 分句 / 文本工具
# ---------------------------------------------------------------------------


def _sentence_spans(line: str) -> list[tuple[int, int, str]]:
    """返回句中 (start, end, text) 区间；保留原始分隔符，便于无损重建。

    规则：中文句号/问号/感叹号/分号必断；英文 `.` 仅在后接空白/行尾时断句，
    避免把 3.5、v1.0 之类数字切开。
    """
    spans: list[tuple[int, int, str]] = []
    start: int | None = None
    length = len(line or "")
    for index, char in enumerate(line or ""):
        if start is None:
            if char.isspace():
                continue
            start = index
        if char in _CJK_TERMINATORS:
            end = index + 1
            while end > start and line[end - 1].isspace():
                end -= 1
            spans.append((start, end, line[start:end]))
            start = None
        elif char == ".":
            following = line[index + 1 : index + 2]
            if not following or following.isspace():
                end = index + 1
                spans.append((start, end, line[start:end]))
                start = None
    if start is not None and start < length:
        fragment = line[start:].strip()
        if fragment:
            end = start + len(line[start:].rstrip())
            spans.append((start, end, line[start:end]))
    return spans


def split_sentences(line: str) -> list[str]:
    return [text for _start, _end, text in _sentence_spans(line)]


def _clean(text: str) -> str:
    return " ".join((text or "").replace("\u3000", " ").split())


def _numbers(text: str) -> set[str]:
    return set(_NUMBER_RE.findall(text or ""))


def _has_digits(text: str) -> bool:
    return bool(_NUMBER_RE.search(text or ""))


def _tokens(text: str) -> set[str]:
    return set(tokenize(_MARKDOWN_NOISE_RE.sub("", text or "")))


def _forbidden_hits(text: str) -> list[str]:
    lower = (text or "").lower()
    return [word for word in FORBIDDEN_WORDS if word.lower() in lower]


def _strip_heading(line: str) -> str:
    return _HEADING_PREFIX_RE.sub("", line or "", count=1).strip()


def _is_heading_line(line: str) -> bool:
    return bool(_HEADING_PREFIX_RE.match(line or ""))


# ---------------------------------------------------------------------------
# 事实选择与逐句核验
# ---------------------------------------------------------------------------


def _overlap(sentence_tokens: set[str], fact_tokens: set[str]) -> float:
    if not sentence_tokens:
        return 0.0
    return len(sentence_tokens & fact_tokens) / len(sentence_tokens)


def _active_facts(db: Session, workbench_id: str) -> list[models.BrandFact]:
    return list(
        db.scalars(
            select(models.BrandFact)
            .where(
                models.BrandFact.workbench_id == workbench_id,
                models.BrandFact.status == "active",
            )
            .order_by(models.BrandFact.created_at, models.BrandFact.id)
        ).all()
    )


def _select_relevant_facts(
    question: str, facts: list[models.BrandFact]
) -> list[models.BrandFact]:
    """按 embedding 余弦 + 字面 token 覆盖率排序，最多 6 条（确定性）。"""
    if not facts:
        return []
    question_vector = embed_text(question or "")
    question_tokens = _tokens(question or "")
    scored: list[tuple[float, float, str, str, models.BrandFact]] = []
    for fact in facts:
        similarity = cosine_similarity(question_vector, embed_text(fact.text or ""))
        overlap = _overlap(question_tokens, _tokens(fact.text or ""))
        score = round(0.6 * similarity + 0.4 * overlap, 6)
        created = fact.created_at.isoformat() if fact.created_at else ""
        scored.append((score, overlap, created, fact.id, fact))
    scored.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
    return [item[4] for item in scored[:MAX_SELECTED_FACTS]]


def _match_fact(
    sentence: str,
    facts: list[models.BrandFact],
    hinted_ids: Iterable[str] = (),
) -> tuple[models.BrandFact | None, float, bool, bool]:
    """返回 (最佳事实, 覆盖率, 数字是否全部有依据, 是否原文包含)。"""
    clean_sentence = _clean(sentence)
    sentence_tokens = _tokens(clean_sentence)
    sentence_numbers = _numbers(clean_sentence)
    hinted = set(hinted_ids or ())
    hinted_facts = [fact for fact in facts if fact.id in hinted]
    other_facts = [fact for fact in facts if fact.id not in hinted]

    def evaluate(pool: list[models.BrandFact]):
        best_qualifying: tuple[models.BrandFact, float, bool] | None = None
        best_any: tuple[models.BrandFact | None, float, bool, bool] = (
            None,
            0.0,
            False,
            False,
        )
        for fact in pool:
            fact_clean = _clean(fact.text)
            fact_numbers = _numbers(fact_clean)
            numbers_ok = sentence_numbers <= fact_numbers
            containment = bool(fact_clean) and fact_clean in clean_sentence
            coverage = 1.0 if containment else _overlap(
                sentence_tokens, _tokens(fact_clean)
            )
            if numbers_ok and (containment or coverage >= COVERAGE_THRESHOLD):
                if (
                    best_qualifying is None
                    or containment
                    or (
                        not best_qualifying[2]
                        and coverage > best_qualifying[1]
                    )
                ):
                    best_qualifying = (fact, coverage, containment)
            if coverage > best_any[1]:
                # 未达覆盖率阈值时只保留诊断信息，不把“最相近”当作依据。
                best_any = (None, coverage, numbers_ok, containment)
        if best_qualifying is not None:
            fact, coverage, containment = best_qualifying
            return fact, coverage, True, containment
        return best_any

    if hinted_facts:
        result = evaluate(hinted_facts)
        if result[0] is not None:
            return result
        fallback = evaluate(other_facts)
        if fallback[0] is not None:
            return fallback
        return result if result[1] >= fallback[1] else fallback
    return evaluate(other_facts)


def _claim(
    sentence: str,
    verdict: str,
    fact_id: str | None,
    note: str | None,
) -> dict[str, Any]:
    return {
        "sentence": sentence,
        "fact_id": fact_id,
        "verdict": verdict,
        "note": note,
    }


def _heading_claim(
    heading: str, facts: list[models.BrandFact], note: str
) -> dict[str, Any]:
    """标题/小标题是导航标签，不承担事实断言；仅做禁用词审查。

    正文事实句仍逐句核验，标题不能用于绕过事实/数字一致性检查。
    """
    hits = _forbidden_hits(heading)
    if hits:
        return _claim(heading, "forbidden", None, "禁用词: " + "、".join(hits))
    return _claim(heading, "supported", None, note)


def _sentence_claim(
    sentence: str,
    facts: list[models.BrandFact],
    hints: dict[str, list[str]],
) -> dict[str, Any]:
    clean = _clean(sentence)
    hits = _forbidden_hits(clean)
    if hits:
        return _claim(clean, "forbidden", None, "禁用词: " + "、".join(hits))
    if not clean:
        return _claim(clean, "unsupported", None, "空句")
    if not _has_digits(clean) and len(clean) <= TRANSITION_MAX_CHARS:
        return _claim(clean, "supported", None, "过渡句")
    if not facts:
        return _claim(clean, "unsupported", None, "工作台无 active 事实")
    fact, coverage, numbers_ok, containment = _match_fact(
        clean, facts, hints.get(clean, [])
    )
    if fact is not None and numbers_ok:
        note = "事实原句" if containment else f"事实依据（覆盖率 {coverage:.2f}）"
        return _claim(clean, "supported", fact.id, note)
    if not numbers_ok:
        note = "数字缺少事实依据"
    else:
        note = f"无事实依据（最高覆盖率 {coverage:.2f} < {COVERAGE_THRESHOLD}）"
    return _claim(clean, "unsupported", None, note)


def verify_markdown(
    *,
    title: str,
    body_markdown: str,
    facts: list[models.BrandFact],
    hints: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    """逐句核验 title + body_markdown，返回顺序 claims（position 即下标）。"""
    hints = hints or {}
    claims: list[dict[str, Any]] = []
    body_lines = (body_markdown or "").splitlines()
    heading_texts = {
        _strip_heading(line) for line in body_lines if _is_heading_line(line)
    }
    clean_title = _clean(title)
    if clean_title and clean_title not in heading_texts:
        claims.append(_heading_claim(clean_title, facts, "标题"))
    for line in body_lines:
        if not line.strip():
            continue
        if _is_heading_line(line):
            heading = _clean(_strip_heading(line))
            if heading:
                claims.append(_heading_claim(heading, facts, "标题/小标题"))
            continue
        for sentence in split_sentences(line):
            claims.append(_sentence_claim(sentence, facts, hints))
    for position, claim in enumerate(claims):
        claim["position"] = position
    return claims


def _status_from_claims(claims: list[dict[str, Any]]) -> str:
    if not claims:
        return "rejected"
    if any(claim["verdict"] in ("unsupported", "forbidden") for claim in claims):
        return "rejected"
    return "verified"


# ---------------------------------------------------------------------------
# 渲染 / 持久化
# ---------------------------------------------------------------------------


def render_markdown(payload: DraftPayload) -> str:
    lines: list[str] = [f"# {_clean(payload.title)}", ""]
    for section in payload.sections:
        heading = _clean(section.heading)
        if heading:
            lines.append(f"## {heading}")
        sentence_text = " ".join(
            _clean(sentence.text) for sentence in section.sentences if _clean(sentence.text)
        )
        if sentence_text:
            lines.append(sentence_text)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _hints_from_payload(payload: DraftPayload) -> dict[str, list[str]]:
    hints: dict[str, list[str]] = {}
    for section in payload.sections:
        for sentence in section.sentences:
            clean = _clean(sentence.text)
            if clean:
                hints[clean] = list(dict.fromkeys(sentence.fact_ids or []))
    return hints


def _replace_claims(
    db: Session, draft_id: str, claims: list[dict[str, Any]]
) -> None:
    db.execute(delete(models.DraftClaim).where(models.DraftClaim.draft_id == draft_id))
    for claim in claims:
        db.add(
            models.DraftClaim(
                draft_id=draft_id,
                position=int(claim["position"]),
                sentence=claim["sentence"],
                fact_id=claim["fact_id"],
                verdict=claim["verdict"],
                note=claim["note"],
            )
        )
    db.flush()


def draft_claims(db: Session, draft_id: str) -> list[models.DraftClaim]:
    return list(
        db.scalars(
            select(models.DraftClaim)
            .where(models.DraftClaim.draft_id == draft_id)
            .order_by(models.DraftClaim.position, models.DraftClaim.id)
        ).all()
    )


def draft_payload(db: Session, draft: models.Draft) -> dict[str, Any]:
    return {
        "draft_id": draft.id,
        "workbench_id": draft.workbench_id,
        "question_id": draft.question_id,
        "diagnosis_id": draft.diagnosis_id,
        "draft_type": draft.draft_type,
        "title": draft.title,
        "body_markdown": draft.body_markdown,
        "status": draft.status,
        "model": draft.model,
        "usage": dict(draft.usage or {}),
        "created_at": draft.created_at,
        "updated_at": draft.updated_at,
        "claims": [
            {
                "position": claim.position,
                "sentence": claim.sentence,
                "fact_id": claim.fact_id,
                "verdict": claim.verdict,
                "note": claim.note,
            }
            for claim in draft_claims(db, draft.id)
        ],
    }


def get_draft_or_404(db: Session, draft_id: str) -> models.Draft:
    draft = db.get(models.Draft, draft_id)
    if draft is None:
        raise MonitoringError(404, "draft not found")
    return draft


def _require_question(db: Session, workbench_id: str, question_id: str) -> models.Question:
    question = db.get(models.Question, question_id)
    if question is None or question.workbench_id != workbench_id:
        raise MonitoringError(404, "question not found in workbench")
    return question


def _require_diagnosis(
    db: Session, workbench_id: str, diagnosis_id: str | None
) -> models.Diagnosis | None:
    if diagnosis_id is None:
        return None
    diagnosis = db.get(models.Diagnosis, diagnosis_id)
    if diagnosis is None or diagnosis.workbench_id != workbench_id:
        raise MonitoringError(404, "diagnosis not found in workbench")
    return diagnosis


def _require_self_brand(db: Session, workbench_id: str) -> models.Brand:
    brand = db.scalar(
        select(models.Brand)
        .where(
            models.Brand.workbench_id == workbench_id,
            models.Brand.is_self.is_(True),
        )
        .order_by(models.Brand.created_at, models.Brand.id)
    )
    if brand is None:
        raise MonitoringError(422, "workbench has no self brand")
    return brand


def _apply_verification(
    db: Session,
    draft: models.Draft,
    facts: list[models.BrandFact],
    *,
    hints: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    claims = verify_markdown(
        title=draft.title,
        body_markdown=draft.body_markdown,
        facts=facts,
        hints=hints,
    )
    _replace_claims(db, draft.id, claims)
    draft.status = _status_from_claims(claims)
    draft.updated_at = _now()
    db.flush()
    return claims


def _llm_failure(exc: Exception) -> MonitoringError:
    if isinstance(exc, LLMConfigError):
        return MonitoringError(502, f"llm provider not configured: {exc}")
    if isinstance(exc, LLMFormatError):
        return MonitoringError(502, f"llm structured output failed: {exc}")
    if isinstance(exc, LLMRequestError):
        return MonitoringError(502, f"llm request failed: {exc}")
    return MonitoringError(502, f"llm call failed: {exc}")


# ---------------------------------------------------------------------------
# 对外：生成 / 查询 / 编辑 / 核验 / 重写
# ---------------------------------------------------------------------------


def _auto_mirror_and_gap_hints(
    db: Session,
    *,
    workbench_id: str,
    question_id: str,
    draft_type: str,
) -> tuple[str | None, list[str]]:
    """当工作台已有成功监测数据时，自动抽取平台认知镜像偏好与引用缺口维度（不阻塞无监测数据的生成）。"""
    latest_run = db.scalar(
        select(models.MonitoringRun)
        .where(
            models.MonitoringRun.workbench_id == workbench_id,
            models.MonitoringRun.status == "succeeded",
        )
        .order_by(
            models.MonitoringRun.created_at.desc(),
            models.MonitoringRun.id.desc(),
        )
        .limit(1)
    )
    if latest_run is None:
        return None, []
    preferred_format: str | None = None
    gap_dimensions: list[str] = []
    try:
        from .intelligence import analyze_citation_gaps, build_source_profile

        profile = build_source_profile(
            db, workbench_id=workbench_id, run_id=latest_run.id
        )
        engines = profile.get("engines") or []
        if engines:
            target_engines = [
                e
                for e in engines
                if (draft_type == "hosted_page" and e.get("recommended_channel") == "hosted_site")
                or (draft_type != "hosted_page" and e.get("recommended_channel") != "hosted_site")
            ]
            chosen = max(
                target_engines or engines,
                key=lambda item: int(item.get("citation_count") or 0),
            )
            preferred_format = chosen.get("preferred_format")

        gap_report = analyze_citation_gaps(
            db,
            workbench_id=workbench_id,
            run_id=latest_run.id,
            question_id=question_id,
            max_questions=1,
        )
        seen: set[str] = set()
        for item in gap_report.get("items") or []:
            for gap in item.get("content_gaps") or []:
                dim = str(gap.get("gap_dimension") or "").strip()
                if dim and dim not in seen:
                    seen.add(dim)
                    gap_dimensions.append(dim)
                    if len(gap_dimensions) >= 3:
                        break
    except MonitoringError:
        pass
    return preferred_format, gap_dimensions


def create_draft(
    db: Session,
    *,
    workbench_id: str,
    question_id: str,
    diagnosis_id: str | None = None,
    draft_type: str,
    preferred_format: str | None = None,
    gap_dimensions: list[str] | None = None,
    correction_context: dict[str, Any] | None = None,
    priority_fact_ids: list[str] | None = None,
) -> dict[str, Any]:
    get_workbench_or_404(db, workbench_id)
    question = _require_question(db, workbench_id, question_id)
    _require_diagnosis(db, workbench_id, diagnosis_id)
    brand = _require_self_brand(db, workbench_id)

    facts = _active_facts(db, workbench_id)
    if not facts:
        raise MonitoringError(422, "workbench has no active brand facts")
    selected = _select_relevant_facts(question.text, facts)
    if priority_fact_ids:
        by_id = {f.id: f for f in facts}
        prioritized = [by_id[fid] for fid in priority_fact_ids if fid in by_id]
        if prioritized:
            seen_ids = {f.id for f in prioritized}
            selected = (
                prioritized + [f for f in selected if f.id not in seen_ids]
            )[:MAX_SELECTED_FACTS]
    fact_input = [{"fact_id": fact.id, "text": fact.text} for fact in selected]

    resolved_format = preferred_format
    resolved_gaps = list(gap_dimensions) if gap_dimensions is not None else []
    if preferred_format is None or gap_dimensions is None:
        auto_format, auto_gaps = _auto_mirror_and_gap_hints(
            db,
            workbench_id=workbench_id,
            question_id=question_id,
            draft_type=draft_type,
        )
        if preferred_format is None and auto_format:
            resolved_format = auto_format
        if gap_dimensions is None and auto_gaps:
            resolved_gaps = auto_gaps

    messages = build_draft_messages(
        question=question.text,
        brand=brand.name,
        facts=fact_input,
        draft_type=draft_type,
        preferred_format=resolved_format,
        gap_dimensions=resolved_gaps or None,
        correction_context=correction_context,
    )

    try:
        provider = get_llm_provider()
        response = provider.chat(
            messages,
            response_schema=DRAFT_SCHEMA,
            temperature=0.2,
            call_site="draft_generate",
            validator=validate_draft_payload,
        )
    except Exception as exc:  # noqa: BLE001 - 统一映射并保证不落半成品
        if isinstance(exc, LLMError) or isinstance(
            exc, (TimeoutError, ConnectionError)
        ):
            raise _llm_failure(exc) from exc
        raise

    if not response.parsed:
        raise MonitoringError(502, "llm returned empty draft")
    try:
        payload = DraftPayload.model_validate(response.parsed)
    except Exception as exc:  # noqa: BLE001
        raise MonitoringError(502, f"llm draft schema invalid: {exc}") from exc

    body_markdown = render_markdown(payload)
    usage = dict(response.usage or {})
    usage.setdefault("model", response.model)
    usage.setdefault("latency_ms", response.latency_ms)
    usage.setdefault("call_site", "draft_generate")

    draft = models.Draft(
        workbench_id=workbench_id,
        question_id=question_id,
        diagnosis_id=diagnosis_id,
        draft_type=draft_type,
        title=_clean(payload.title),
        body_markdown=body_markdown,
        status="draft",
        model=response.model,
        usage=usage,
    )
    db.add(draft)
    db.flush()
    _apply_verification(
        db, draft, facts, hints=_hints_from_payload(payload)
    )
    try:
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise MonitoringError(409, "failed to persist draft") from exc
    db.refresh(draft)
    return draft_payload(db, draft)


def list_drafts(
    db: Session,
    *,
    workbench_id: str,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[dict[str, Any]]]:
    get_workbench_or_404(db, workbench_id)
    if status is not None and status not in DRAFT_STATUSES:
        raise MonitoringError(422, "invalid draft status")
    filters = [models.Draft.workbench_id == workbench_id]
    if status is not None:
        filters.append(models.Draft.status == status)
    total = int(
        db.scalar(select(func.count()).select_from(models.Draft).where(*filters)) or 0
    )
    rows = db.scalars(
        select(models.Draft)
        .where(*filters)
        .order_by(models.Draft.created_at.desc(), models.Draft.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return total, [draft_payload(db, draft) for draft in rows]


def update_draft(
    db: Session,
    *,
    draft_id: str,
    title: str | None = None,
    body_markdown: str | None = None,
) -> dict[str, Any]:
    draft = get_draft_or_404(db, draft_id)
    if draft.status == "published":
        raise MonitoringError(409, "published draft is immutable")
    if title is None and body_markdown is None:
        raise MonitoringError(422, "provide at least one of title or body_markdown")
    if title is not None:
        if not title.strip():
            raise MonitoringError(422, "title must not be empty")
        draft.title = title.strip()
    if body_markdown is not None:
        if not body_markdown.strip():
            raise MonitoringError(422, "body_markdown must not be empty")
        draft.body_markdown = body_markdown
    facts = _active_facts(db, draft.workbench_id)
    _apply_verification(db, draft, facts)
    db.commit()
    db.refresh(draft)
    return draft_payload(db, draft)


def verify_draft(db: Session, draft_id: str) -> dict[str, Any]:
    draft = get_draft_or_404(db, draft_id)
    if draft.status == "published":
        raise MonitoringError(409, "published draft is immutable")
    facts = _active_facts(db, draft.workbench_id)
    _apply_verification(db, draft, facts)
    db.commit()
    db.refresh(draft)
    return draft_payload(db, draft)


def _problem_claims(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        claim
        for claim in claims
        if claim["verdict"] in ("unsupported", "forbidden")
    ]


def _apply_rewrites(
    title: str, body_markdown: str, replacements: dict[str, str]
) -> tuple[str, str]:
    def replace_line(line: str) -> str:
        if _is_heading_line(line):
            match = _HEADING_PREFIX_RE.match(line)
            prefix = match.group(0).rstrip() if match else "#"
            heading = _strip_heading(line)
            new_heading = replacements.get(_clean(heading), heading)
            if new_heading == heading:
                return line
            return f"{prefix} {new_heading}"
        pieces: list[str] = []
        cursor = 0
        for start, end, text in _sentence_spans(line):
            pieces.append(line[cursor:start])
            key = _clean(text)
            pieces.append(replacements.get(key, text))
            cursor = end
        pieces.append(line[cursor:])
        return "".join(pieces)

    new_title = replacements.get(_clean(title), title)
    new_body = "\n".join(
        replace_line(line) for line in (body_markdown or "").splitlines()
    )
    return new_title, new_body


def rewrite_draft(
    db: Session,
    *,
    draft_id: str,
    instruction: str,
) -> dict[str, Any]:
    draft = get_draft_or_404(db, draft_id)
    if draft.status == "published":
        raise MonitoringError(409, "published draft is immutable")
    if not (instruction or "").strip():
        raise MonitoringError(422, "instruction must not be empty")

    facts = _active_facts(db, draft.workbench_id)
    claims = verify_markdown(
        title=draft.title,
        body_markdown=draft.body_markdown,
        facts=facts,
    )
    problems = _problem_claims(claims)
    if not problems:
        raise MonitoringError(409, "no unsupported or forbidden sentences to rewrite")
    problems = problems[:MAX_REWRITE_SENTENCES]

    question = db.get(models.Question, draft.question_id)
    question_text = question.text if question is not None else ""
    brand = _require_self_brand(db, draft.workbench_id)
    selected = _select_relevant_facts(question_text, facts) or facts
    seen_ids = {f.id for f in selected}
    fact_pool = list(selected) + [f for f in facts if f.id not in seen_ids]
    fact_pool = fact_pool[: max(MAX_SELECTED_FACTS, 12)]
    messages = build_rewrite_messages(
        question=question_text,
        brand=brand.name,
        facts=[{"fact_id": fact.id, "text": fact.text} for fact in fact_pool],
        problem_sentences=[
            {
                "position": claim["position"],
                "text": claim["sentence"],
                "note": claim.get("note"),
            }
            for claim in problems
        ],
        instruction=instruction.strip(),
    )
    try:
        provider = get_llm_provider()
        response = provider.chat(
            messages,
            response_schema=REWRITE_SCHEMA,
            temperature=0.2,
            call_site="draft_rewrite",
            validator=validate_rewrite_payload,
        )
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, LLMError) or isinstance(
            exc, (TimeoutError, ConnectionError)
        ):
            raise _llm_failure(exc) from exc
        raise
    if not response.parsed:
        raise MonitoringError(502, "llm returned empty rewrite")
    try:
        payload = RewritePayload.model_validate(response.parsed)
    except Exception as exc:  # noqa: BLE001
        raise MonitoringError(502, f"llm rewrite schema invalid: {exc}") from exc

    replacements: dict[str, str] = {}
    problem_texts = {_clean(claim["sentence"]) for claim in problems}
    for sentence in payload.sentences:
        original = _clean(sentence.original)
        rewritten = _clean(sentence.text)
        if (
            original
            and original in problem_texts
            and rewritten
            and original != rewritten
        ):
            replacements[original] = rewritten

    new_title, new_body = _apply_rewrites(
        draft.title, draft.body_markdown, replacements
    )
    draft.title = new_title
    draft.body_markdown = new_body
    # 重写信息同样保留在 usage，便于复核（不覆盖首次生成统计）。
    usage = dict(draft.usage or {})
    usage["rewrite"] = {
        "call_site": "draft_rewrite",
        "model": response.model,
        "prompt_tokens": response.usage.get("prompt_tokens"),
        "completion_tokens": response.usage.get("completion_tokens"),
        "latency_ms": response.latency_ms,
        "rewritten": len(replacements),
    }
    draft.usage = usage

    hints: dict[str, list[str]] = {}
    for sentence in payload.sentences:
        cleaned = _clean(sentence.text)
        if cleaned and sentence.fact_ids:
            hints[cleaned] = list(sentence.fact_ids)
    _apply_verification(db, draft, facts, hints=hints)
    db.commit()
    db.refresh(draft)
    return draft_payload(db, draft)


__all__ = [
    "COVERAGE_THRESHOLD",
    "FORBIDDEN_WORDS",
    "MAX_SELECTED_FACTS",
    "create_draft",
    "draft_claims",
    "draft_payload",
    "get_draft_or_404",
    "list_drafts",
    "render_markdown",
    "rewrite_draft",
    "split_sentences",
    "update_draft",
    "verify_draft",
    "verify_markdown",
]