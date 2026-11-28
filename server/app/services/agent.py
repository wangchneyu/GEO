"""A7 GEO Agent：确定性规划器 + 既有服务工具 + 确认门 + 记忆（契约 02 §3C）。

设计约束（设计文档 §8）：
- 规划-执行-观察-反思：计划先落库，观察结果决定是否插入监测/跳过后续步骤。
- 工具使用发起人的身份与权限，工具层再次校验；不越权。
- 发布、复测、发起监测必须显式确认；拒绝不产生业务写入。
- 所有数字来自工具真实返回；工具失败如实报告；每步写审计。
- 本版不使用 LLM 决定工具调用（避免不可控编排）；稿件内容仍由 A4 LLM 工具生成。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models
from ..schemas import AGENT_SESSION_STATUSES, CHANNELS
from .audit import write_audit
from .auth import AuthUser
from .diagnosis import create_diagnosis
from .drafts import (
    create_draft as create_draft_service,
    get_draft_or_404,
    verify_draft,
)
from .facts import list_facts
from .jobs import submit_job
from .metrics import compute_run_funnel, compute_run_metrics
from .monitoring import (
    MonitoringError,
    create_monitor_job,
    get_brand_aliases,
    get_self_brand,
    get_workbench_or_404,
)
from .publications import (
    build_comparison,
    create_publication,
    get_publication_or_404,
    retest_publication,
)

logger = logging.getLogger("geo.agent")

DEFAULT_CHANNEL = "hosted_site"

TOOL_SPECS: dict[str, dict[str, Any]] = {
    "load_memory": {
        "title": "读取工作台记忆",
        "permission": "read",
        "confirm": False,
    },
    "observe_monitoring": {
        "title": "查询监测数据",
        "permission": "read",
        "confirm": False,
    },
    "start_monitor_run": {
        "title": "发起监测",
        "permission": "monitor_write",
        "confirm": True,
    },
    "run_diagnosis": {
        "title": "运行诊断",
        "permission": "diagnosis_write",
        "confirm": False,
    },
    "retrieve_brand_facts": {
        "title": "检索品牌资料",
        "permission": "read",
        "confirm": False,
    },
    "create_draft": {
        "title": "生成稿件",
        "permission": "draft_write",
        "confirm": False,
    },
    "verify_draft": {
        "title": "事实核验",
        "permission": "draft_write",
        "confirm": False,
    },
    "recommend_channels": {
        "title": "推荐渠道",
        "permission": "read",
        "confirm": False,
    },
    "publish_draft": {
        "title": "发布到渠道",
        "permission": "publish",
        "confirm": True,
    },
    "start_retest": {
        "title": "发起复测",
        "permission": "publish",
        "confirm": True,
    },
    "compare_retest": {
        "title": "查询复测对比",
        "permission": "read",
        "confirm": False,
    },
    "query_effect_library": {
        "title": "查询建议效果库",
        "permission": "read",
        "confirm": False,
    },
}

_INTENT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("retest", ("复测", "对比", "实验")),
    ("publish", ("发布", "发稿")),
    ("write", ("写", "稿", "内容", "页面")),
    ("diagnose", ("诊断", "问题", "原因")),
)

_QUESTION_CHANNELS: dict[str, tuple[str, ...]] = {
    "品牌词": ("hosted_site", "zhihu"),
    "场景词": ("hosted_site", "36kr"),
    "对比词": ("hosted_site", "sspai"),
}
_DEFAULT_CHANNELS: tuple[str, ...] = ("hosted_site", "campus_bbs")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def parse_intent(goal: str) -> str:
    text = goal or ""
    for intent, keywords in _INTENT_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return intent
    return "full"


def _build_plan(
    intent: str, *, has_draft: bool, has_publication: bool
) -> list[dict[str, Any]]:
    tools = ["load_memory"]
    if intent == "diagnose":
        tools += ["observe_monitoring", "run_diagnosis"]
    elif intent == "write":
        tools += [
            "observe_monitoring",
            "run_diagnosis",
            "query_effect_library",
            "retrieve_brand_facts",
            "create_draft",
            "recommend_channels",
        ]
    elif intent == "publish":
        if has_draft:
            tools += ["verify_draft"]
        else:
            tools += [
                "observe_monitoring",
                "run_diagnosis",
                "retrieve_brand_facts",
                "create_draft",
            ]
        tools += ["recommend_channels", "publish_draft"]
    elif intent == "retest":
        if not has_publication:
            raise MonitoringError(
                422, "publication_id is required for retest intent"
            )
        tools += ["start_retest", "compare_retest"]
    else:
        tools += [
            "observe_monitoring",
            "run_diagnosis",
            "query_effect_library",
            "retrieve_brand_facts",
            "create_draft",
            "recommend_channels",
            "publish_draft",
            "start_retest",
            "compare_retest",
        ]
    return [
        {"seq": index + 1, "tool": tool}
        for index, tool in enumerate(tools)
    ]


def _validate_refs(
    db: Session,
    *,
    workbench_id: str,
    question_id: str | None,
    draft_id: str | None,
    publication_id: str | None,
) -> None:
    if question_id is not None:
        question = db.get(models.Question, question_id)
        if question is None or question.workbench_id != workbench_id:
            raise MonitoringError(404, "question not found")
    if draft_id is not None:
        draft = get_draft_or_404(db, draft_id)
        if draft.workbench_id != workbench_id:
            raise MonitoringError(404, "draft not found")
    if publication_id is not None:
        publication = get_publication_or_404(db, publication_id)
        if publication.workbench_id != workbench_id:
            raise MonitoringError(404, "publication not found")


def create_agent_session(
    db: Session,
    *,
    user: AuthUser,
    workbench_id: str,
    goal: str,
    intent: str = "auto",
    question_id: str | None = None,
    draft_id: str | None = None,
    publication_id: str | None = None,
    channel: str | None = None,
) -> models.AgentSession:
    get_workbench_or_404(db, workbench_id)
    resolved_intent = parse_intent(goal) if intent == "auto" else intent
    if resolved_intent not in {"full", "diagnose", "write", "publish", "retest"}:
        raise MonitoringError(422, "invalid agent intent")
    channel_explicit = channel is not None
    resolved_channel = channel or DEFAULT_CHANNEL
    if resolved_channel not in CHANNELS:
        raise MonitoringError(422, "invalid channel")
    _validate_refs(
        db,
        workbench_id=workbench_id,
        question_id=question_id,
        draft_id=draft_id,
        publication_id=publication_id,
    )
    plan = _build_plan(
        resolved_intent,
        has_draft=draft_id is not None,
        has_publication=publication_id is not None,
    )
    session = models.AgentSession(
        workbench_id=workbench_id,
        user_id=user.user_id,
        goal=goal,
        intent=resolved_intent,
        plan=plan,
        status="running",
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(session)
    db.commit()
    context = {
        "goal": goal,
        "intent": resolved_intent,
        "channel": resolved_channel,
        "channel_explicit": channel_explicit,
        "question_id": question_id,
        "draft_id": draft_id,
        "publication_id": publication_id,
    }
    _execute(db, session, user, context, start_seq=1)
    db.refresh(session)
    return session


def continue_agent_session(
    db: Session,
    *,
    user: AuthUser,
    session_id: str,
    decision: str,
    note: str | None = None,
) -> models.AgentSession:
    session = get_session_for_user(db, session_id, user)
    if session.status != "waiting_confirmation":
        raise MonitoringError(409, "session is not waiting for confirmation")
    step = (
        db.get(models.AgentStep, session.pending_step_id)
        if session.pending_step_id
        else None
    )
    if step is None:
        raise MonitoringError(409, "pending step not found")

    if decision == "reject":
        step.status = "cancelled"
        step.observation = "用户拒绝执行，未产生业务写入。"
        step.decision = note or "尊重用户决定，停止该写操作。"
        step.finished_at = _now()
        _skip_plan_after(db, session, step.seq, "上一步被拒绝，未执行。")
        session.status = "cancelled"
        session.pending_step_id = None
        session.completed_at = _now()
        session.updated_at = _now()
        session.summary = (
            f"用户拒绝执行「{step.title}」，会话已取消；"
            "未写入发布、语料版本或监测任务。"
        )
        db.commit()
        return session

    spec = TOOL_SPECS[step.tool]
    if not user.can(session.workbench_id, spec["permission"]):
        return _fail_step(
            db,
            session,
            user,
            step,
            observation=f"当前角色缺少 {spec['permission']} 权限，操作未执行。",
            status="denied",
        )

    context = _context(db, session)
    try:
        result = _dispatch(db, session, user, step.tool, context)
    except MonitoringError as exc:
        return _fail_step(
            db,
            session,
            user,
            step,
            observation=f"工具失败（HTTP {exc.status_code}）：{exc.detail}",
            status="error",
            output={"status_code": exc.status_code},
        )
    except Exception:  # noqa: BLE001 - 工具内部错误如实上报
        logger.exception(
            "agent tool crashed session=%s tool=%s", session.id, step.tool
        )
        return _fail_step(
            db,
            session,
            user,
            step,
            observation="工具内部错误，未完成操作。",
            status="error",
        )

    _apply_step_result(step, result)
    _audit_tool(session, user, step.tool, "success")
    session.pending_step_id = None
    session.updated_at = _now()
    db.commit()
    _execute(db, session, user, context, start_seq=step.seq + 1)
    db.refresh(session)
    return session


# ---------------------------------------------------------------------------
# 执行引擎
# ---------------------------------------------------------------------------


def _execute(
    db: Session,
    session: models.AgentSession,
    user: AuthUser,
    context: dict[str, Any],
    *,
    start_seq: int,
) -> None:
    plan = sorted(list(session.plan or []), key=lambda item: item["seq"])
    for entry in plan:
        seq = int(entry["seq"])
        tool = str(entry["tool"])
        if seq < start_seq:
            continue
        existing = db.scalar(
            select(models.AgentStep).where(
                models.AgentStep.session_id == session.id,
                models.AgentStep.seq == seq,
            )
        )
        if existing is not None:
            continue
        spec = TOOL_SPECS[tool]
        preview = _preview_input(db, session, tool, context)
        if not user.can(session.workbench_id, spec["permission"]):
            step = _new_step(
                db,
                session,
                seq,
                tool,
                status="denied",
                input_data=preview,
                observation=f"当前角色缺少 {spec['permission']} 权限，操作未执行。",
                decision="权限不足，停止执行后续步骤。",
                finished=True,
            )
            _audit_tool(session, user, tool, "denied")
            _finalize_failed(db, session, step)
            return
        if spec["confirm"]:
            step = _new_step(
                db,
                session,
                seq,
                tool,
                status="waiting_confirmation",
                input_data=preview,
                observation="等待用户确认后执行。",
                decision="该操作会写入业务数据或消耗采样资源，需显式确认。",
                finished=False,
            )
            session.status = "waiting_confirmation"
            session.pending_step_id = step.id
            session.updated_at = _now()
            db.commit()
            return
        try:
            result = _dispatch(db, session, user, tool, context)
        except MonitoringError as exc:
            step = _new_step(
                db,
                session,
                seq,
                tool,
                status="error",
                input_data=preview,
                output={"status_code": exc.status_code},
                observation=f"工具失败（HTTP {exc.status_code}）：{exc.detail}",
                decision="如实报告失败，停止后续步骤。",
                finished=True,
            )
            _audit_tool(session, user, tool, "error")
            _finalize_failed(db, session, step)
            return
        except Exception:  # noqa: BLE001 - 工具内部错误如实上报
            logger.exception(
                "agent tool crashed session=%s tool=%s", session.id, tool
            )
            step = _new_step(
                db,
                session,
                seq,
                tool,
                status="error",
                input_data=preview,
                observation="工具内部错误，未完成操作。",
                decision="如实报告失败，停止后续步骤。",
                finished=True,
            )
            _audit_tool(session, user, tool, "error")
            _finalize_failed(db, session, step)
            return

        step = _new_step(
            db,
            session,
            seq,
            tool,
            status="success",
            input_data=result["input"],
            output=result["output"],
            observation=result["observation"],
            decision=result["decision"],
            finished=True,
        )
        _audit_tool(session, user, tool, "success")
        db.commit()

        if tool == "observe_monitoring" and not result["output"].get(
            "available", True
        ):
            already_requested = db.scalar(
                select(func.count())
                .select_from(models.AgentStep)
                .where(
                    models.AgentStep.session_id == session.id,
                    models.AgentStep.tool == "start_monitor_run",
                )
            )
            if not already_requested:
                monitor_seq = _insert_plan_after(session, seq, "start_monitor_run")
                db.flush()
                _skip_plan_after(
                    db,
                    session,
                    monitor_seq,
                    "监测尚未完成，后续步骤留待下个会话。",
                )
                session.updated_at = _now()
                db.commit()
                _execute(
                    db,
                    session,
                    user,
                    context,
                    start_seq=seq + 1,
                )
                return
            _finalize_completed(db, session)
            return

    _finalize_completed(db, session)


def _insert_plan_after(
    session: models.AgentSession, after_seq: int, tool: str
) -> int:
    plan = [dict(item) for item in (session.plan or [])]
    position = next(
        (index for index, item in enumerate(plan) if item["seq"] == after_seq),
        len(plan) - 1,
    )
    plan.insert(position + 1, {"seq": 0, "tool": tool})
    for index, item in enumerate(plan, start=1):
        item["seq"] = index
    session.plan = plan
    return after_seq + 1


def _skip_plan_after(
    db: Session, session: models.AgentSession, after_seq: int, reason: str
) -> None:
    for entry in sorted(list(session.plan or []), key=lambda item: item["seq"]):
        if int(entry["seq"]) <= after_seq:
            continue
        existing = db.scalar(
            select(models.AgentStep.id).where(
                models.AgentStep.session_id == session.id,
                models.AgentStep.seq == int(entry["seq"]),
            )
        )
        if existing is not None:
            continue
        _new_step(
            db,
            session,
            int(entry["seq"]),
            str(entry["tool"]),
            status="skipped",
            observation=reason,
            decision="计划调整：跳过该步骤。",
            finished=True,
        )


# ---------------------------------------------------------------------------
# 工具分发
# ---------------------------------------------------------------------------


def _dispatch(
    db: Session,
    session: models.AgentSession,
    user: AuthUser,
    tool: str,
    context: dict[str, Any],
) -> dict[str, Any]:
    handler = _HANDLERS.get(tool)
    if handler is None:
        raise MonitoringError(422, f"unknown agent tool: {tool}")
    return handler(db, session, user, context)


def _tool_load_memory(db, session, user, context):
    counts: dict[str, int] = {}
    memories: dict[str, list[dict]] = {}
    for memory_type in ("brand", "operations", "experience"):
        rows = db.scalars(
            select(models.AgentMemory)
            .where(
                models.AgentMemory.workbench_id == session.workbench_id,
                models.AgentMemory.memory_type == memory_type,
            )
            .order_by(
                models.AgentMemory.created_at.desc(),
                models.AgentMemory.id.desc(),
            )
            .limit(5)
        ).all()
        counts[memory_type] = len(rows)
        memories[memory_type] = [dict(row.content or {}) for row in rows]
    total = sum(counts.values())
    observation = (
        f"读取记忆：品牌 {counts['brand']} 条、运营 {counts['operations']} 条、"
        f"经验 {counts['experience']} 条。"
        if total
        else "暂无历史记忆；本次会话结束后会写入运营与品牌记忆。"
    )
    return {
        "input": dict(context),
        "output": {"counts": counts, **memories},
        "observation": observation,
        "decision": "已加载会话上下文与历史记忆，按计划继续。",
    }


def _tool_observe_monitoring(db, session, user, context):
    run = db.scalar(
        select(models.MonitoringRun)
        .where(
            models.MonitoringRun.workbench_id == session.workbench_id,
            models.MonitoringRun.status == "succeeded",
        )
        .order_by(
            models.MonitoringRun.created_at.desc(),
            models.MonitoringRun.id.desc(),
        )
    )
    input_data = {"workbench_id": session.workbench_id}
    if run is None:
        return {
            "input": input_data,
            "output": {"available": False, "reason": "no succeeded run"},
            "observation": "当前工作台没有 succeeded 监测 run，无法给出任何指标。",
            "decision": "计划调整：先发起一次监测，完成后再继续诊断与写作。",
        }
    brand = get_self_brand(db, session.workbench_id)
    if brand is None:
        raise MonitoringError(422, "workbench has no self brand")
    metrics = compute_run_metrics(db, run.id, brand.name, "all")
    aliases = get_brand_aliases(db, session.workbench_id).get(brand.name)
    funnel = compute_run_funnel(db, run.id, brand.name, aliases)
    funnel_metrics = funnel["metrics"]
    output = {
        "available": True,
        "run_id": run.id,
        "status": run.status,
        "metrics": {
            name: {
                "value": metric.value,
                "ci_low": metric.ci_low,
                "ci_high": metric.ci_high,
                "sample_count": metric.sample_count,
            }
            for name, metric in metrics.items()
        },
        "funnel": {
            "sample_count": funnel["sample_count"],
            "candidate_samples": funnel["candidate_samples"],
            "cited_candidate_samples": funnel["cited_candidate_samples"],
            "recall_rate": {
                "value": funnel_metrics["recall_rate"].value,
                "ci_low": funnel_metrics["recall_rate"].ci_low,
                "ci_high": funnel_metrics["recall_rate"].ci_high,
                "sample_count": funnel_metrics["recall_rate"].sample_count,
            },
            "citation_conversion_rate": {
                "value": funnel_metrics["citation_conversion_rate"].value,
                "ci_low": funnel_metrics["citation_conversion_rate"].ci_low,
                "ci_high": funnel_metrics["citation_conversion_rate"].ci_high,
                "sample_count": funnel_metrics[
                    "citation_conversion_rate"
                ].sample_count,
            },
        },
    }
    visibility = metrics.get("visibility_score")
    mention = metrics.get("mention_rate")
    top1 = metrics.get("top1_rate")
    observation = (
        f"最新 succeeded run {run.id}：visibility_score "
        f"{visibility.value:.1f}（样本 {visibility.sample_count}）；"
        f"提及率 {mention.value:.1f}%、首位率 {top1.value:.1f}%；"
        f"召回率 {funnel_metrics['recall_rate'].value:.1f}%、"
        f"引用转化率 {funnel_metrics['citation_conversion_rate'].value:.1f}%。"
    )
    return {
        "input": input_data,
        "output": output,
        "observation": observation,
        "decision": "监测数据可用，继续诊断最弱关卡。",
    }


def _tool_start_monitor_run(db, session, user, context):
    question_id = context.get("question_id")
    question = None
    if question_id:
        question = db.get(models.Question, question_id)
        if question is None or question.workbench_id != session.workbench_id:
            raise MonitoringError(404, "question not found")
    else:
        question = db.scalar(
            select(models.Question)
            .where(models.Question.workbench_id == session.workbench_id)
            .order_by(models.Question.created_at.asc(), models.Question.id.asc())
        )
    if question is None:
        raise MonitoringError(422, "workbench has no questions")
    job, run, created = create_monitor_job(
        db,
        workbench_id=session.workbench_id,
        question_ids=[question.id],
        samples=1,
        max_attempts=3,
        idempotency_key=f"agent-{session.id}",
    )
    if created:
        submit_job(job.id)
    input_data = {
        "question_ids": [question.id],
        "samples": 1,
        "max_attempts": 3,
    }
    output = {
        "job_id": job.id,
        "run_id": run.id,
        "status": job.status,
        "total_samples": job.total,
        "completed_samples": job.completed,
        "created": created,
    }
    observation = (
        f"监测任务已提交：job {job.id}，状态 {job.status}，"
        f"共 {job.total} 个采样。"
    )
    return {
        "input": input_data,
        "output": output,
        "observation": observation,
        "decision": "任务异步执行；本次会话到此结束，完成后重新发起可继续诊断。",
    }


def _tool_run_diagnosis(db, session, user, context):
    observation_output = _last_output(db, session, "observe_monitoring")
    run_id = observation_output.get("run_id")
    if not run_id:
        raise MonitoringError(422, "no monitoring run available for diagnosis")
    payload = create_diagnosis(
        db,
        workbench_id=session.workbench_id,
        current_run_id=run_id,
    )
    suggestions = payload.get("suggestions") or []
    first = suggestions[0] if suggestions else None
    output = {
        "diagnosis_id": payload["diagnosis_id"],
        "current_run_id": payload["current_run_id"],
        "baseline_run_id": payload["baseline_run_id"],
        "weakest_stage": payload["weakest_stage"],
        "conclusion": payload["conclusion"],
        "suggestion_count": len(suggestions),
        "suggestions": [
            {
                "question_id": item["question_id"],
                "gap_type": item["gap_type"],
                "action": item["action"],
            }
            for item in suggestions[:3]
        ],
        "first_suggestion_question_id": first["question_id"] if first else None,
    }
    observation = (
        f"诊断 {payload['diagnosis_id']}：最弱关卡 "
        f"{payload['weakest_stage']}，生成 {len(suggestions)} 条建议。"
    )
    decision = (
        f"采用首条建议的问题 {first['question_id']} 继续写作。"
        if first
        else "无建议；使用该工作台最早问题继续写作。"
    )
    return {
        "input": {"workbench_id": session.workbench_id, "current_run_id": run_id},
        "output": output,
        "observation": observation,
        "decision": decision,
    }


def _tool_retrieve_brand_facts(db, session, user, context):
    total, items = list_facts(
        db,
        workbench_id=session.workbench_id,
        status="active",
        limit=10,
    )
    output = {
        "fact_count": total,
        "items": [
            {
                "fact_id": item["fact_id"],
                "fact_type": item["fact_type"],
                "text": (item["text"] or "")[:200],
            }
            for item in items
        ],
    }
    observation = f"读取到 {total} 条 active 品牌事实。"
    if total == 0:
        observation += "生成稿件会失败，需要先在品牌事实页导入资料。"
    return {
        "input": {"status": "active", "limit": 10},
        "output": output,
        "observation": observation,
        "decision": (
            "继续生成稿件。"
            if total
            else "如实尝试；若失败将报告原因，不自动造事实。"
        ),
    }


def _mirror_intelligence_for_agent(
    db: Session,
    *,
    workbench_id: str,
    question_id: str,
) -> dict[str, Any]:
    """拉取当前工作台最近监测的平台认知镜像与引用缺口建议（无监测数据时返回空结构）。"""
    result: dict[str, Any] = {
        "mirror_channels": [],
        "gap_channels": [],
        "gap_dimensions": [],
        "preferred_format": None,
        "top_engine": None,
    }
    try:
        from .intelligence import analyze_citation_gaps, build_source_profile

        profile = build_source_profile(db, workbench_id=workbench_id)
        engines = sorted(
            profile.get("engines") or [],
            key=lambda item: (
                int(item.get("citation_count") or 0),
                float(item.get("avg_authority") or 0.0),
            ),
            reverse=True,
        )
        seen_ch: set[str] = set()
        for eng in engines:
            ch = str(eng.get("recommended_channel") or "")
            if ch in CHANNELS and ch not in seen_ch:
                seen_ch.add(ch)
                result["mirror_channels"].append(
                    {
                        "channel": ch,
                        "engine": eng.get("engine"),
                        "engine_role": eng.get("engine_role"),
                        "citation_count": eng.get("citation_count", 0),
                        "preferred_format": eng.get("preferred_format"),
                    }
                )
        if engines:
            result["top_engine"] = engines[0].get("engine")
            result["preferred_format"] = engines[0].get("preferred_format")

        gap_report = analyze_citation_gaps(
            db,
            workbench_id=workbench_id,
            question_id=question_id,
            max_questions=1,
        )
        seen_dims: set[str] = set()
        seen_gap_ch: set[str] = set()
        for item in gap_report.get("items") or []:
            for gap in item.get("content_gaps") or []:
                dim = str(gap.get("gap_dimension") or "").strip()
                if dim and dim not in seen_dims:
                    seen_dims.add(dim)
                    result["gap_dimensions"].append(dim)
                g_ch = str(gap.get("recommended_channel") or "")
                if g_ch in CHANNELS and g_ch not in seen_gap_ch:
                    seen_gap_ch.add(g_ch)
                    result["gap_channels"].append(g_ch)
    except MonitoringError:
        pass
    return result


def _resolve_target_channel(
    db: Session,
    session: models.AgentSession,
    context: dict[str, Any],
    *,
    question_id: str | None = None,
) -> str:
    if context.get("channel_explicit") and context.get("channel") in CHANNELS:
        return str(context["channel"])
    rec_output = _last_output(db, session, "recommend_channels")
    rec_default = rec_output.get("default_channel")
    if rec_default in CHANNELS:
        return str(rec_default)
    qid = question_id
    if qid is None:
        try:
            qid = _resolve_question_id(db, session, context)
        except MonitoringError:
            qid = None
    if qid is not None:
        intel = _mirror_intelligence_for_agent(
            db, workbench_id=session.workbench_id, question_id=qid
        )
        if intel["mirror_channels"]:
            return str(intel["mirror_channels"][0]["channel"])
        if intel["gap_channels"]:
            return str(intel["gap_channels"][0])
    return str(context.get("channel") or DEFAULT_CHANNEL)


def _tool_create_draft(db, session, user, context):
    question_id = _resolve_question_id(db, session, context)
    diagnosis_id = _last_output(db, session, "run_diagnosis").get("diagnosis_id")
    intel = _mirror_intelligence_for_agent(
        db, workbench_id=session.workbench_id, question_id=question_id
    )
    channel = _resolve_target_channel(
        db, session, context, question_id=question_id
    )
    draft_type = (
        "hosted_page" if channel == "hosted_site" else "third_party_article"
    )
    payload = create_draft_service(
        db,
        workbench_id=session.workbench_id,
        question_id=question_id,
        diagnosis_id=diagnosis_id,
        draft_type=draft_type,
        preferred_format=intel["preferred_format"],
        gap_dimensions=intel["gap_dimensions"] or None,
    )
    claims = payload.get("claims") or []
    bad = sum(1 for claim in claims if claim["verdict"] != "supported")
    output = {
        "draft_id": payload["draft_id"],
        "question_id": payload["question_id"],
        "diagnosis_id": payload["diagnosis_id"],
        "draft_type": payload["draft_type"],
        "target_channel": channel,
        "preferred_format": intel["preferred_format"],
        "gap_dimensions": intel["gap_dimensions"],
        "title": payload["title"],
        "status": payload["status"],
        "model": payload["model"],
        "claim_count": len(claims),
        "unsupported_count": bad,
    }
    hint_note = ""
    if intel["preferred_format"] or intel["gap_dimensions"]:
        hint_note = (
            f"（已注入镜像偏好「{intel['preferred_format'] or '默认结构'}」"
            f"与缺口维度 {', '.join(intel['gap_dimensions'][:2]) or '无'}）"
        )
    observation = (
        f"生成草稿《{payload['title']}》{hint_note}，核验状态 {payload['status']}，"
        f"共 {len(claims)} 句，其中未支持/禁用 {bad} 句。"
    )
    decision = (
        "草稿已通过核验，可进入渠道推荐与发布确认。"
        if payload["status"] == "verified"
        else "草稿未通过核验；发布会被服务端拒绝，需先修订。"
    )
    return {
        "input": {
            "question_id": question_id,
            "diagnosis_id": diagnosis_id,
            "draft_type": draft_type,
        },
        "output": output,
        "observation": observation,
        "decision": decision,
    }


def _tool_verify_draft(db, session, user, context):
    draft_id = _resolve_draft_id(db, session, context)
    draft = get_draft_or_404(db, draft_id)
    if draft.workbench_id != session.workbench_id:
        raise MonitoringError(404, "draft not found")
    payload = verify_draft(db, draft_id)
    claims = payload.get("claims") or []
    bad = sum(1 for claim in claims if claim["verdict"] != "supported")
    output = {
        "draft_id": payload["draft_id"],
        "title": payload["title"],
        "status": payload["status"],
        "claim_count": len(claims),
        "unsupported_count": bad,
    }
    observation = (
        f"重新核验草稿《{payload['title']}》：状态 {payload['status']}，"
        f"共 {len(claims)} 句，其中未支持/禁用 {bad} 句。"
    )
    decision = (
        "核验通过，可进入发布确认。"
        if payload["status"] == "verified"
        else "核验未通过；发布会被拒绝。"
    )
    return {
        "input": {"draft_id": draft_id},
        "output": output,
        "observation": observation,
        "decision": decision,
    }


def _tool_recommend_channels(db, session, user, context):
    question_id = _resolve_question_id(db, session, context)
    question = db.get(models.Question, question_id)
    static_channels = list(
        _QUESTION_CHANNELS.get(
            question.intent if question else "", _DEFAULT_CHANNELS
        )
    )
    intel = _mirror_intelligence_for_agent(
        db, workbench_id=session.workbench_id, question_id=question_id
    )
    reasons = {
        "hosted_site": "自有托管知识页，可进入语料库并复测",
        "zhihu": "问答社区高权重信源，适合品牌词与实测解答",
        "36kr": "权威科技媒体信源，适合场景词与官方定调",
        "sspai": "深度评测对比渠道，适合对比词与参数拆解",
        "campus_bbs": "通用讨论社区，适合长尾口碑覆盖",
    }

    ranked: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in intel["mirror_channels"]:
        ch = item["channel"]
        if ch not in seen:
            seen.add(ch)
            role = item.get("engine_role") or item.get("engine") or "AI引擎"
            cnt = item.get("citation_count", 0)
            ranked.append(
                {
                    "channel": ch,
                    "reason": f"认知镜像优先：{role} 近期高频引用来源（{cnt} 次引用），适配 {item.get('preferred_format') or '结构化事实'}",
                    "source": "source_profile",
                }
            )
    for ch in intel["gap_channels"]:
        if ch not in seen:
            seen.add(ch)
            ranked.append(
                {
                    "channel": ch,
                    "reason": f"引用缺口补齐：{reasons.get(ch, ch)}",
                    "source": "citation_gap",
                }
            )
    for ch in static_channels:
        if ch not in seen:
            seen.add(ch)
            ranked.append(
                {
                    "channel": ch,
                    "reason": reasons.get(ch, ch),
                    "source": "intent_rule",
                }
            )

    explicit_channel = (
        context.get("channel")
        if context.get("channel_explicit") and context.get("channel") in CHANNELS
        else None
    )
    default_channel = explicit_channel or ranked[0]["channel"]
    channels_list = [item["channel"] for item in ranked]
    recommendation_source = (
        "mirror_and_gap"
        if (intel["mirror_channels"] or intel["gap_channels"])
        else "intent_rule"
    )
    output = {
        "channels": ranked,
        "default_channel": default_channel,
        "source": recommendation_source,
        "preferred_format": intel["preferred_format"],
        "gap_dimensions": intel["gap_dimensions"],
        "note": "渠道推荐结合真实监测引用镜像与问题规则排序，不含流量或排名预测。",
    }
    observation = (
        f"推荐渠道（{recommendation_source}）：{'、'.join(channels_list)}，"
        f"默认主渠道 {default_channel}。"
    )
    return {
        "input": {"question_id": question_id},
        "output": output,
        "observation": observation,
        "decision": "发布需要用户确认后执行。",
    }


def _tool_publish_draft(db, session, user, context):
    draft_id = _resolve_draft_id(db, session, context)
    draft = get_draft_or_404(db, draft_id)
    if draft.workbench_id != session.workbench_id:
        raise MonitoringError(404, "draft not found")
    channel = _resolve_target_channel(db, session, context)
    publication, created = create_publication(
        db,
        workbench_id=session.workbench_id,
        draft_id=draft_id,
        channel=channel,
    )
    output = {
        "publication_id": publication.id,
        "channel": publication.channel,
        "status": publication.status,
        "corpus_version_id": publication.corpus_version_id,
        "document_id": publication.document_id,
        "url": publication.url,
        "created": created,
    }
    observation = (
        f"已发布草稿到 {publication.channel}：publication "
        f"{publication.id}，语料版本 {publication.corpus_version_id}，"
        f"沙箱链接 {publication.url}。"
        if created
        else f"该渠道已有发布记录（publication {publication.id}），未重复写入。"
    )
    return {
        "input": {"draft_id": draft_id, "channel": channel},
        "output": output,
        "observation": observation,
        "decision": "发布已写入语料库；发起复测需要用户确认。",
    }


def _tool_start_retest(db, session, user, context):
    publication_id = _resolve_publication_id(db, session, context)
    publication = get_publication_or_404(db, publication_id)
    if publication.workbench_id != session.workbench_id:
        raise MonitoringError(404, "publication not found")
    run, job, created = retest_publication(db, publication_id)
    if created:
        submit_job(job.id)
    output = {
        "publication_id": publication_id,
        "job_id": job.id,
        "run_id": run.id,
        "status": job.status,
        "created": created,
    }
    observation = f"复测任务已提交：run {run.id}，状态 {job.status}。"
    return {
        "input": {"publication_id": publication_id},
        "output": output,
        "observation": observation,
        "decision": "复测异步执行；完成前无法给出对比数字。",
    }


def _tool_compare_retest(db, session, user, context):
    publication_id = _resolve_publication_id(db, session, context)
    try:
        comparison = build_comparison(db, publication_id)
    except MonitoringError as exc:
        if exc.status_code == 409:
            return {
                "input": {"publication_id": publication_id},
                "output": {
                    "available": False,
                    "reason": exc.detail,
                    "publication_id": publication_id,
                },
                "observation": f"复测尚未完成（{exc.detail}），暂无对比数字。",
                "decision": "稍后重新发起会话查询对比。",
            }
        raise
    data = comparison.model_dump()
    visibility = data["delta"]["visibility_score"]
    before = data["before"]["visibility_score"]
    after = data["after"]["visibility_score"]
    observation = (
        f"复测对比：visibility_score 由 {before['value']:.1f} 变为 "
        f"{after['value']:.1f}，delta {visibility['value']:+.1f}"
        f"（{'显著' if visibility['significant'] else '不显著'}，"
        f"样本 {data['sample_count_before']}→{data['sample_count_after']}）。"
    )
    return {
        "input": {"publication_id": publication_id},
        "output": {"available": True, **data},
        "observation": observation,
        "decision": "可将真实 delta 写入经验记忆。",
    }


def _tool_query_effect_library(db, session, user, context):
    rows = db.scalars(
        select(models.AgentMemory)
        .where(
            models.AgentMemory.workbench_id == session.workbench_id,
            models.AgentMemory.memory_type == "experience",
        )
        .order_by(
            models.AgentMemory.created_at.desc(),
            models.AgentMemory.id.desc(),
        )
        .limit(5)
    ).all()
    output = {
        "count": len(rows),
        "entries": [dict(row.content or {}) for row in rows],
    }
    observation = (
        f"建议效果库有 {len(rows)} 条经验记忆。"
        if rows
        else "建议效果库暂无记录；不给出收益预估。"
    )
    return {
        "input": {"limit": 5},
        "output": output,
        "observation": observation,
        "decision": "有数据仅作参考；无数据不编造收益。",
    }


_HANDLERS = {
    "load_memory": _tool_load_memory,
    "observe_monitoring": _tool_observe_monitoring,
    "start_monitor_run": _tool_start_monitor_run,
    "run_diagnosis": _tool_run_diagnosis,
    "retrieve_brand_facts": _tool_retrieve_brand_facts,
    "create_draft": _tool_create_draft,
    "verify_draft": _tool_verify_draft,
    "recommend_channels": _tool_recommend_channels,
    "publish_draft": _tool_publish_draft,
    "start_retest": _tool_start_retest,
    "compare_retest": _tool_compare_retest,
    "query_effect_library": _tool_query_effect_library,
}


# ---------------------------------------------------------------------------
# 上下文 / 步骤 / 总结
# ---------------------------------------------------------------------------


def _context(db: Session, session: models.AgentSession) -> dict[str, Any]:
    step = db.scalar(
        select(models.AgentStep)
        .where(
            models.AgentStep.session_id == session.id,
            models.AgentStep.tool == "load_memory",
        )
        .order_by(models.AgentStep.seq.asc())
    )
    return dict(step.input or {}) if step is not None else {}


def _last_output(
    db: Session, session: models.AgentSession, tool: str
) -> dict[str, Any]:
    step = db.scalar(
        select(models.AgentStep)
        .where(
            models.AgentStep.session_id == session.id,
            models.AgentStep.tool == tool,
            models.AgentStep.status == "success",
        )
        .order_by(models.AgentStep.seq.desc())
    )
    return dict(step.output or {}) if step is not None else {}


def _resolve_question_id(
    db: Session, session: models.AgentSession, context: dict[str, Any]
) -> str:
    question_id = context.get("question_id")
    if question_id:
        return str(question_id)
    diagnosis_output = _last_output(db, session, "run_diagnosis")
    suggested = diagnosis_output.get("first_suggestion_question_id")
    if suggested:
        return str(suggested)
    question = db.scalar(
        select(models.Question)
        .where(models.Question.workbench_id == session.workbench_id)
        .order_by(models.Question.created_at.asc(), models.Question.id.asc())
    )
    if question is None:
        raise MonitoringError(422, "workbench has no questions")
    return question.id


def _resolve_draft_id(
    db: Session, session: models.AgentSession, context: dict[str, Any]
) -> str:
    draft_id = context.get("draft_id")
    if draft_id:
        return str(draft_id)
    for tool in ("create_draft", "verify_draft"):
        output = _last_output(db, session, tool)
        if output.get("draft_id"):
            return str(output["draft_id"])
    raise MonitoringError(422, "draft_id is required for this tool")


def _resolve_publication_id(
    db: Session, session: models.AgentSession, context: dict[str, Any]
) -> str:
    publication_id = context.get("publication_id")
    if publication_id:
        return str(publication_id)
    output = _last_output(db, session, "publish_draft")
    if output.get("publication_id"):
        return str(output["publication_id"])
    raise MonitoringError(422, "publication_id is required for this tool")


def _preview_input(
    db: Session,
    session: models.AgentSession,
    tool: str,
    context: dict[str, Any],
) -> dict[str, Any]:
    try:
        if tool == "load_memory":
            return dict(context)
        if tool == "start_monitor_run":
            question_id = _resolve_question_id(db, session, context)
            return {"question_ids": [question_id], "samples": 1}
        if tool == "run_diagnosis":
            return {
                "current_run_id": _last_output(
                    db, session, "observe_monitoring"
                ).get("run_id")
            }
        if tool == "create_draft":
            target_ch = _resolve_target_channel(db, session, context)
            return {
                "question_id": _resolve_question_id(db, session, context),
                "draft_type": (
                    "hosted_page"
                    if target_ch == "hosted_site"
                    else "third_party_article"
                ),
            }
        if tool == "verify_draft":
            return {"draft_id": _resolve_draft_id(db, session, context)}
        if tool == "publish_draft":
            return {
                "draft_id": _resolve_draft_id(db, session, context),
                "channel": _resolve_target_channel(db, session, context),
            }
        if tool == "start_retest":
            return {
                "publication_id": _resolve_publication_id(db, session, context)
            }
        if tool == "compare_retest":
            return {
                "publication_id": _resolve_publication_id(db, session, context)
            }
        if tool == "recommend_channels":
            return {"question_id": _resolve_question_id(db, session, context)}
        if tool == "retrieve_brand_facts":
            return {"status": "active", "limit": 10}
    except MonitoringError:
        return {}
    return {}


def _new_step(
    db: Session,
    session: models.AgentSession,
    seq: int,
    tool: str,
    *,
    status: str,
    input_data: dict | None = None,
    output: dict | None = None,
    observation: str | None = None,
    decision: str | None = None,
    finished: bool,
) -> models.AgentStep:
    spec = TOOL_SPECS[tool]
    step = models.AgentStep(
        session_id=session.id,
        seq=seq,
        tool=tool,
        title=spec["title"],
        status=status,
        requires_confirmation=bool(spec["confirm"]),
        input=input_data,
        output=output,
        observation=observation,
        decision=decision,
        created_at=_now(),
        finished_at=_now() if finished else None,
    )
    db.add(step)
    db.flush()
    return step


def _apply_step_result(step: models.AgentStep, result: dict[str, Any]) -> None:
    step.status = "success"
    step.input = result["input"]
    step.output = result["output"]
    step.observation = result["observation"]
    step.decision = result["decision"]
    step.finished_at = _now()


def _fail_step(
    db: Session,
    session: models.AgentSession,
    user: AuthUser,
    step: models.AgentStep,
    *,
    observation: str,
    status: str,
    output: dict | None = None,
) -> models.AgentSession:
    step.status = status
    step.output = output
    step.observation = observation
    step.decision = "如实报告失败，停止后续步骤。"
    step.finished_at = _now()
    _audit_tool(session, user, step.tool, "denied" if status == "denied" else "error")
    _finalize_failed(db, session, step)
    return session


def _audit_tool(
    session: models.AgentSession, user: AuthUser, tool: str, result: str
) -> None:
    write_audit(
        action=f"agent.tool.{tool}",
        result=result,
        actor_user_id=user.user_id,
        workbench_id=session.workbench_id,
        object_type="agent_session",
        object_id=session.id,
    )


def _format_metric(value: float) -> str:
    return f"{value:.1f}"


def _finalize_completed(db: Session, session: models.AgentSession) -> None:
    if session.status in {"completed", "failed", "cancelled"}:
        return
    steps = db.scalars(
        select(models.AgentStep)
        .where(models.AgentStep.session_id == session.id)
        .order_by(models.AgentStep.seq.asc())
    ).all()
    outputs: dict[str, dict] = {}
    for step in steps:
        if step.status == "success" and step.output:
            outputs[step.tool] = dict(step.output)
    parts: list[str] = []

    observed = outputs.get("observe_monitoring") or {}
    if observed.get("available"):
        metrics = observed.get("metrics") or {}
        visibility = metrics.get("visibility_score")
        if visibility:
            parts.append(
                f"监测 run {observed.get('run_id')} 的 visibility_score 为 "
                f"{_format_metric(float(visibility['value']))}"
                f"（样本 {visibility.get('sample_count')}）"
            )
    monitor = outputs.get("start_monitor_run") or {}
    if monitor:
        parts.append(
            f"监测任务 {monitor.get('job_id')} 已提交"
            f"（{monitor.get('status')}，共 {monitor.get('total_samples')} 个采样）"
        )
    diagnosis = outputs.get("run_diagnosis") or {}
    if diagnosis:
        parts.append(
            f"诊断 {diagnosis.get('diagnosis_id')} 最弱关卡为 "
            f"{diagnosis.get('weakest_stage')}，建议 "
            f"{diagnosis.get('suggestion_count')} 条"
        )
    effect = outputs.get("query_effect_library") or {}
    if effect.get("count"):
        parts.append(f"建议效果库有 {effect['count']} 条记录")
    facts = outputs.get("retrieve_brand_facts") or {}
    if "fact_count" in facts:
        parts.append(f"品牌事实 {facts['fact_count']} 条")
    draft = outputs.get("create_draft") or {}
    if draft:
        parts.append(
            f"草稿 {draft.get('draft_id')}《{draft.get('title')}》"
            f"状态为 {draft.get('status')}"
        )
    verified = outputs.get("verify_draft") or {}
    if verified and not draft:
        parts.append(
            f"草稿 {verified.get('draft_id')} 核验状态为 {verified.get('status')}"
        )
    channels = outputs.get("recommend_channels") or {}
    if channels.get("channels"):
        parts.append(
            "推荐渠道 "
            + "、".join(
                item["channel"] for item in channels["channels"]
            )
        )
    published = outputs.get("publish_draft") or {}
    if published:
        parts.append(
            f"已发布到 {published.get('channel')}"
            f"（publication {published.get('publication_id')}）"
        )
    retest = outputs.get("start_retest") or {}
    if retest:
        parts.append(
            f"复测 run {retest.get('run_id')} 已提交"
            f"（{retest.get('status')}）"
        )
    comparison = outputs.get("compare_retest") or {}
    if comparison.get("available"):
        delta = comparison["delta"]["visibility_score"]
        before = comparison["before"]["visibility_score"]
        after = comparison["after"]["visibility_score"]
        parts.append(
            f"复测对比 visibility_score "
            f"{_format_metric(float(before['value']))}→"
            f"{_format_metric(float(after['value']))}，delta "
            f"{delta['value']:+.1f}"
            f"（{'显著' if delta['significant'] else '不显著'}）"
        )
    elif comparison:
        parts.append(f"复测未完成（{comparison.get('reason')}），暂无对比数字")

    skipped = sum(1 for step in steps if step.status == "skipped")
    if skipped:
        parts.append(f"{skipped} 个后续步骤已跳过")

    session.status = "completed"
    session.pending_step_id = None
    session.updated_at = _now()
    session.completed_at = _now()
    session.summary = (
        "；".join(parts) + "。" if parts else "会话结束，未产生可报告的结果。"
    )
    _write_memories(db, session, outputs)
    db.commit()


def _finalize_failed(
    db: Session, session: models.AgentSession, step: models.AgentStep
) -> None:
    _skip_plan_after(
        db, session, step.seq, f"第 {step.seq} 步失败，后续步骤未执行。"
    )
    session.status = "failed"
    session.pending_step_id = None
    session.updated_at = _now()
    session.completed_at = _now()
    session.summary = (
        f"第 {step.seq} 步「{step.title}」未完成："
        f"{step.observation or '工具失败'}。"
    )
    db.commit()


def _write_memories(
    db: Session, session: models.AgentSession, outputs: dict[str, dict]
) -> None:
    observed = outputs.get("observe_monitoring") or {}
    diagnosis = outputs.get("run_diagnosis") or {}
    if observed.get("available") or diagnosis:
        content: dict[str, Any] = {}
        if observed.get("available"):
            content["run_id"] = observed.get("run_id")
            metrics = observed.get("metrics") or {}
            content["metrics"] = {
                name: {
                    "value": metric["value"],
                    "sample_count": metric["sample_count"],
                }
                for name, metric in metrics.items()
            }
        if diagnosis:
            content["diagnosis_id"] = diagnosis.get("diagnosis_id")
            content["weakest_stage"] = diagnosis.get("weakest_stage")
        db.add(
            models.AgentMemory(
                workbench_id=session.workbench_id,
                memory_type="operations",
                content=content,
                source_session_id=session.id,
            )
        )
    facts = outputs.get("retrieve_brand_facts") or {}
    if "fact_count" in facts:
        db.add(
            models.AgentMemory(
                workbench_id=session.workbench_id,
                memory_type="brand",
                content={"fact_count": facts["fact_count"]},
                source_session_id=session.id,
            )
        )
    comparison = outputs.get("compare_retest") or {}
    if comparison.get("available"):
        db.add(
            models.AgentMemory(
                workbench_id=session.workbench_id,
                memory_type="experience",
                content={
                    "publication_id": comparison.get("publication_id")
                    or (outputs.get("publish_draft") or {}).get("publication_id"),
                    "baseline_run_id": comparison.get("baseline_run_id"),
                    "retest_run_id": comparison.get("retest_run_id"),
                    "delta": comparison.get("delta"),
                    "sample_count_before": comparison.get("sample_count_before"),
                    "sample_count_after": comparison.get("sample_count_after"),
                },
                source_session_id=session.id,
            )
        )


# ---------------------------------------------------------------------------
# 读取 / 查询
# ---------------------------------------------------------------------------


def get_session_for_user(
    db: Session, session_id: str, user: AuthUser
) -> models.AgentSession:
    session = db.get(models.AgentSession, session_id)
    if session is None:
        raise MonitoringError(404, "agent session not found")
    if user.is_system_admin:
        return session
    if session.user_id != user.user_id:
        raise MonitoringError(404, "agent session not found")
    if user.membership(session.workbench_id) is None:
        raise MonitoringError(404, "agent session not found")
    return session


def list_agent_sessions(
    db: Session,
    *,
    user: AuthUser,
    workbench_id: str,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    get_workbench_or_404(db, workbench_id)
    if status is not None and status not in AGENT_SESSION_STATUSES:
        raise MonitoringError(422, "invalid session status")
    filters = [models.AgentSession.workbench_id == workbench_id]
    if not user.is_system_admin:
        filters.append(models.AgentSession.user_id == user.user_id)
    if status is not None:
        filters.append(models.AgentSession.status == status)
    total = int(
        db.scalar(
            select(func.count())
            .select_from(models.AgentSession)
            .where(*filters)
        )
        or 0
    )
    rows = db.scalars(
        select(models.AgentSession)
        .where(*filters)
        .order_by(
            models.AgentSession.created_at.desc(),
            models.AgentSession.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return total, [session_summary_payload(row) for row in rows]


def session_summary_payload(session: models.AgentSession) -> dict[str, Any]:
    return {
        "session_id": session.id,
        "workbench_id": session.workbench_id,
        "goal": session.goal,
        "intent": session.intent,
        "status": session.status,
        "summary": session.summary,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def session_payload(db: Session, session: models.AgentSession) -> dict[str, Any]:
    steps = db.scalars(
        select(models.AgentStep)
        .where(models.AgentStep.session_id == session.id)
        .order_by(models.AgentStep.seq.asc())
    ).all()
    plan = [
        {
            "seq": int(item["seq"]),
            "tool": str(item["tool"]),
            "title": TOOL_SPECS[str(item["tool"])]["title"],
            "requires_confirmation": bool(
                TOOL_SPECS[str(item["tool"])]["confirm"]
            ),
        }
        for item in sorted(
            list(session.plan or []), key=lambda entry: entry["seq"]
        )
    ]
    return {
        "session_id": session.id,
        "workbench_id": session.workbench_id,
        "goal": session.goal,
        "intent": session.intent,
        "status": session.status,
        "summary": session.summary,
        "pending_step_id": session.pending_step_id,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "completed_at": session.completed_at,
        "plan": plan,
        "steps": [
            {
                "step_id": step.id,
                "seq": step.seq,
                "tool": step.tool,
                "title": step.title,
                "status": step.status,
                "requires_confirmation": step.requires_confirmation,
                "input": dict(step.input) if step.input else None,
                "output": dict(step.output) if step.output else None,
                "observation": step.observation,
                "decision": step.decision,
                "created_at": step.created_at,
                "finished_at": step.finished_at,
            }
            for step in steps
        ],
    }