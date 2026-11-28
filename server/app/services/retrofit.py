"""诊断改造包导出（任务卡 §8、契约 02 §3A A4-exec）。

zip 内容：
- `work-order.md`：按建议列出问题、gap_type、execution_mode、action、rationale、
  真实证据（snapshot_id/chunk_id/brand_name/rank/quote/evidence_type）与预期收益；
  `expected_gain` 为空时写“暂无历史效果数据”，不编造数字；
- `suggestions.json`：诊断/工作台/最弱一关/结论 + 每条建议及其真实证据；
- `draft-{draft_id[:8]}.md`：该诊断关联且 status in (verified, approved, published)
  的草稿（标题、正文、model、claims 摘要），文件名纯 ASCII。

无建议且无可用草稿 → 404 `no retrofit content`。包内不含任何密钥/环境变量。
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from .diagnosis import get_diagnosis_or_404
from .monitoring import MonitoringError

PACKAGE_DRAFT_STATUSES: tuple[str, ...] = ("verified", "approved", "published")
NO_HISTORY_NOTE = "暂无历史效果数据"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _evidence_payload(evidence: models.SuggestionEvidence) -> dict[str, Any]:
    return {
        "snapshot_id": evidence.snapshot_id,
        "chunk_id": evidence.chunk_id,
        "brand_name": evidence.brand_name,
        "rank": evidence.rank,
        "quote": evidence.quote,
        "evidence_type": evidence.evidence_type,
    }


def _load_suggestions(
    db: Session, diagnosis_id: str
) -> list[dict[str, Any]]:
    suggestions = db.scalars(
        select(models.DiagnosisSuggestion)
        .where(models.DiagnosisSuggestion.diagnosis_id == diagnosis_id)
        .order_by(
            models.DiagnosisSuggestion.created_at,
            models.DiagnosisSuggestion.id,
        )
    ).all()
    if not suggestions:
        return []

    question_ids = {suggestion.question_id for suggestion in suggestions}
    questions = {
        question.id: question.text
        for question in db.scalars(
            select(models.Question).where(models.Question.id.in_(question_ids))
        ).all()
    }
    evidence_rows = db.scalars(
        select(models.SuggestionEvidence)
        .where(
            models.SuggestionEvidence.suggestion_id.in_(
                [suggestion.id for suggestion in suggestions]
            )
        )
        .order_by(
            models.SuggestionEvidence.snapshot_id,
            models.SuggestionEvidence.id,
        )
    ).all()
    evidence_by_suggestion: dict[str, list[models.SuggestionEvidence]] = {}
    for row in evidence_rows:
        evidence_by_suggestion.setdefault(row.suggestion_id, []).append(row)

    payloads: list[dict[str, Any]] = []
    for suggestion in suggestions:
        payloads.append(
            {
                "suggestion_id": suggestion.id,
                "question_id": suggestion.question_id,
                "question": questions.get(suggestion.question_id, ""),
                "gap_type": suggestion.gap_type,
                "execution_mode": suggestion.execution_mode,
                "action": suggestion.action,
                "rationale": suggestion.rationale,
                "expected_gain": suggestion.expected_gain,
                "status": suggestion.status,
                "evidence": [
                    _evidence_payload(row)
                    for row in evidence_by_suggestion.get(suggestion.id, [])
                ],
            }
        )
    return payloads


def _load_drafts(
    db: Session, diagnosis_id: str
) -> list[tuple[models.Draft, list[models.DraftClaim]]]:
    drafts = db.scalars(
        select(models.Draft)
        .where(
            models.Draft.diagnosis_id == diagnosis_id,
            models.Draft.status.in_(PACKAGE_DRAFT_STATUSES),
        )
        .order_by(models.Draft.created_at, models.Draft.id)
    ).all()
    result: list[tuple[models.Draft, list[models.DraftClaim]]] = []
    for draft in drafts:
        claims = list(
            db.scalars(
                select(models.DraftClaim)
                .where(models.DraftClaim.draft_id == draft.id)
                .order_by(models.DraftClaim.position, models.DraftClaim.id)
            ).all()
        )
        result.append((draft, claims))
    return result


def _expected_gain_line(expected_gain: float | None) -> str:
    if expected_gain is None:
        return f"预期收益：{NO_HISTORY_NOTE}（expected_gain=null，不做收益承诺）"
    return f"预期收益：{expected_gain}"


def _render_work_order(
    *,
    diagnosis: models.Diagnosis,
    suggestions: list[dict[str, Any]],
    draft_files: list[tuple[models.Draft, str]],
    generated_at: datetime,
) -> str:
    lines = [
        "# GEO 改造工单",
        "",
        f"- 诊断 ID：{diagnosis.id}",
        f"- 工作台 ID：{diagnosis.workbench_id}",
        f"- 当前 Run：{diagnosis.current_run_id}",
        f"- 基线 Run：{diagnosis.baseline_run_id or '无'}",
        f"- 最弱一关：{diagnosis.weakest_stage}",
        f"- 结论：{diagnosis.conclusion}",
        f"- 生成时间（UTC）：{generated_at.isoformat()}",
        "- 说明：本工单由程序按诊断建议与数据库证据生成；"
        f"没有历史效果库时写“{NO_HISTORY_NOTE}”，不编造数字。",
        "",
    ]
    if not suggestions:
        lines.extend(["## 建议", "", "该诊断暂无建议（无已落库证据）。", ""])
    for index, suggestion in enumerate(suggestions, start=1):
        lines.extend(
            [
                f"## 建议 {index}",
                "",
                f"- suggestion_id：{suggestion['suggestion_id']}",
                f"- 问题：{suggestion['question']}",
                f"- gap_type：{suggestion['gap_type']}",
                f"- execution_mode：{suggestion['execution_mode']}",
                f"- 状态：{suggestion['status']}",
                f"- action：{suggestion['action']}",
                f"- rationale：{suggestion['rationale']}",
                f"- {_expected_gain_line(suggestion['expected_gain'])}",
                "- 证据：",
            ]
        )
        if not suggestion["evidence"]:
            lines.append("  - 无")
        for evidence in suggestion["evidence"]:
            lines.append(
                "  - "
                f"snapshot_id={evidence['snapshot_id']}；"
                f"chunk_id={evidence['chunk_id']}；"
                f"brand_name={evidence['brand_name']}；"
                f"rank={evidence['rank']}；"
                f"evidence_type={evidence['evidence_type']}"
            )
            lines.append(f"    quote：{evidence['quote']}")
        lines.append("")
    if draft_files:
        lines.extend(["## 关联草稿", ""])
        for draft, filename in draft_files:
            lines.append(
                f"- {filename}：{draft.title}（状态 {draft.status}，"
                f"model {draft.model or '未记录'}）"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _render_draft(
    draft: models.Draft, claims: list[models.DraftClaim]
) -> str:
    verdict_counts = {"supported": 0, "unsupported": 0, "forbidden": 0}
    for claim in claims:
        if claim.verdict in verdict_counts:
            verdict_counts[claim.verdict] += 1
    lines = [
        f"# {draft.title}",
        "",
        f"- draft_id：{draft.id}",
        f"- workbench_id：{draft.workbench_id}",
        f"- question_id：{draft.question_id}",
        f"- diagnosis_id：{draft.diagnosis_id or '无'}",
        f"- draft_type：{draft.draft_type}",
        f"- status：{draft.status}",
        f"- model：{draft.model or '未记录'}",
        f"- created_at：{_iso(draft.created_at) or ''}",
        f"- updated_at：{_iso(draft.updated_at) or ''}",
        "",
        "## Claims 摘要",
        "",
        f"- 总句数：{len(claims)}；supported {verdict_counts['supported']} / "
        f"unsupported {verdict_counts['unsupported']} / "
        f"forbidden {verdict_counts['forbidden']}",
        "",
    ]
    for claim in claims:
        note = f"；note：{claim.note}" if claim.note else ""
        fact = f"；fact_id={claim.fact_id}" if claim.fact_id else ""
        lines.append(
            f"- [{claim.verdict}] {claim.sentence}{fact}{note}"
        )
    lines.extend(["", "## 正文", "", draft.body_markdown.rstrip(), ""])
    return "\n".join(lines).rstrip() + "\n"


def build_retrofit_package(
    db: Session, diagnosis_id: str
) -> tuple[bytes, str]:
    """生成改造包 zip；返回 (zip bytes, 建议文件名)。"""
    diagnosis = get_diagnosis_or_404(db, diagnosis_id)
    suggestions = _load_suggestions(db, diagnosis.id)
    drafts = _load_drafts(db, diagnosis.id)
    if not suggestions and not drafts:
        raise MonitoringError(404, "no retrofit content")

    generated_at = _now()
    draft_files: list[tuple[models.Draft, str]] = [
        (draft, f"draft-{draft.id[:8]}.md") for draft, _claims in drafts
    ]
    work_order = _render_work_order(
        diagnosis=diagnosis,
        suggestions=suggestions,
        draft_files=draft_files,
        generated_at=generated_at,
    )
    suggestions_doc = {
        "diagnosis_id": diagnosis.id,
        "workbench_id": diagnosis.workbench_id,
        "baseline_run_id": diagnosis.baseline_run_id,
        "current_run_id": diagnosis.current_run_id,
        "weakest_stage": diagnosis.weakest_stage,
        "conclusion": diagnosis.conclusion,
        "status": diagnosis.status,
        "created_at": _iso(diagnosis.created_at),
        "generated_at": generated_at.isoformat(),
        "expected_gain_note": (
            f"{NO_HISTORY_NOTE}：expected_gain 为 null 表示没有历史效果库，"
            "不承诺收益。"
        ),
        "suggestions": suggestions,
        "drafts": [
            {
                "draft_id": draft.id,
                "file": filename,
                "title": draft.title,
                "status": draft.status,
                "model": draft.model,
            }
            for draft, filename in draft_files
        ],
    }

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("work-order.md", work_order)
        archive.writestr(
            "suggestions.json",
            json.dumps(suggestions_doc, ensure_ascii=False, indent=2),
        )
        for draft, claims in drafts:
            archive.writestr(
                f"draft-{draft.id[:8]}.md", _render_draft(draft, claims)
            )
    filename = (
        f"retrofit-{diagnosis.id[:8]}-{generated_at.strftime('%Y%m%d%H%M%S')}.zip"
    )
    return buffer.getvalue(), filename


__all__ = [
    "NO_HISTORY_NOTE",
    "PACKAGE_DRAFT_STATUSES",
    "build_retrofit_package",
]