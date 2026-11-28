"""监测编排：问题集、一次 run 的创建/读取、job 状态机、快照映射（A2）。

边界（docs/tasks/A2-monitoring.md §3）：
- 不修改骨架服务 `services/skeleton.py`；本模块按同一字段口径落库，A6 会比对。
- 不修改 A1 引擎排序/引用口径；只调用 `MockEngineAdapter.generate`。
- job 与 run 同 id（`monitoring_runs.id == jobs.id`），不给 monitoring_runs 加列。
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models
from ..schemas import EngineResult
from .corpus import load_chunks

DEFAULT_ENGINES: tuple[str, ...] = ("engine_a", "engine_b", "engine_c")
VALID_ENGINES: tuple[str, ...] = (
    "engine_a",
    "engine_b",
    "engine_c",
    "engine_v",
)
DEFAULT_TERMINALS: tuple[str, ...] = ("web", "app")
VALID_TERMINALS: tuple[str, ...] = ("web", "app")
TERMINAL_STATUSES = ("succeeded", "failed", "cancelled")
VALID_INTENTS = ("场景词", "对比词", "品牌词", "通用词")

# 契约 06 §1：只允许这些边；任何其他迁移（含同状态）都拒绝。
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"running", "cancelled"},
    "running": {"succeeded", "failed", "cancelled"},
    "failed": {"pending"},
    "succeeded": set(),
    "cancelled": set(),
}


class MonitoringError(Exception):
    """业务错误：API 层映射为 HTTPException(status_code, detail)。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class JobTransitionError(Exception):
    """非法 job 状态迁移（契约 06 §1），API 转 409。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stale_seconds() -> int:
    # 不新增 config 依赖：契约允许用 JOB_STALE_SECONDS 配置，默认 300。
    return int(os.getenv("JOB_STALE_SECONDS", "300"))


def recompute_progress(job: models.Job, *, terminal: str | None = None) -> None:
    """progress 只由计数派生（契约 06 §4）；终态 succeeded/failed 强制 100。"""
    target = terminal or job.status
    if target in ("succeeded", "failed"):
        job.progress = 100
        return
    if job.total > 0:
        job.progress = int((job.completed + job.failed) / job.total * 100)
    else:
        job.progress = 0


# ---------------------------------------------------------------------------
# 基础读取
# ---------------------------------------------------------------------------


def get_workbench_or_404(db: Session, workbench_id: str) -> models.Workbench:
    workbench = db.get(models.Workbench, workbench_id)
    if workbench is None:
        raise MonitoringError(404, "workbench not found")
    return workbench


def get_self_brand(db: Session, workbench_id: str) -> models.Brand | None:
    return db.scalar(
        select(models.Brand)
        .where(
            models.Brand.workbench_id == workbench_id,
            models.Brand.is_self.is_(True),
        )
        .order_by(models.Brand.created_at, models.Brand.id)
    )


def get_brand_aliases(db: Session, workbench_id: str) -> dict[str, list[str]]:
    brands = db.scalars(
        select(models.Brand).where(models.Brand.workbench_id == workbench_id)
    ).all()
    return {brand.name: list(brand.aliases or []) for brand in brands}


def get_run_or_404(db: Session, run_id: str) -> models.MonitoringRun:
    run = db.get(models.MonitoringRun, run_id)
    if run is None:
        raise MonitoringError(404, "run not found")
    return run


def get_job_or_404(db: Session, job_id: str) -> models.Job:
    job = db.get(models.Job, job_id)
    if job is None:
        raise MonitoringError(404, "job not found")
    return job


# ---------------------------------------------------------------------------
# 问题集
# ---------------------------------------------------------------------------


def question_payload(question: models.Question) -> dict:
    return {
        "question_id": question.id,
        "text": question.text,
        "intent": question.intent,
        "is_benchmark": bool(question.is_benchmark),
        "created_at": question.created_at,
    }


def get_question_or_404(db: Session, question_id: str) -> models.Question:
    question = db.get(models.Question, question_id)
    if question is None:
        raise MonitoringError(404, "question not found")
    return question


def set_question_benchmark(
    db: Session, *, question_id: str, is_benchmark: bool
) -> models.Question:
    question = get_question_or_404(db, question_id)
    question.is_benchmark = bool(is_benchmark)
    db.commit()
    db.refresh(question)
    return question


def list_questions(
    db: Session,
    *,
    workbench_id: str,
    intent: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[models.Question]]:
    get_workbench_or_404(db, workbench_id)
    if intent is not None and intent not in VALID_INTENTS:
        raise MonitoringError(422, "intent must be one of 场景词/对比词/品牌词/通用词")
    filters = [models.Question.workbench_id == workbench_id]
    if intent is not None:
        filters.append(models.Question.intent == intent)
    total = db.scalar(
        select(func.count()).select_from(models.Question).where(*filters)
    )
    items = db.scalars(
        select(models.Question)
        .where(*filters)
        .order_by(models.Question.created_at, models.Question.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return int(total or 0), list(items)


def create_question(
    db: Session, *, workbench_id: str, text: str, intent: str
) -> models.Question:
    get_workbench_or_404(db, workbench_id)
    clean_text = (text or "").strip()
    if not clean_text:
        raise MonitoringError(422, "question text must not be empty")
    if intent not in VALID_INTENTS:
        raise MonitoringError(422, "invalid intent")
    existing = db.scalar(
        select(models.Question).where(
            models.Question.workbench_id == workbench_id,
            models.Question.text == clean_text,
        )
    )
    if existing is not None:
        raise MonitoringError(409, "question text already exists in workbench")
    question = models.Question(
        workbench_id=workbench_id, text=clean_text, intent=intent
    )
    db.add(question)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise MonitoringError(409, "question text already exists in workbench") from exc
    db.refresh(question)
    return question


def import_questions(
    db: Session, *, workbench_id: str, items: Sequence[dict]
) -> dict[str, int]:
    get_workbench_or_404(db, workbench_id)
    existing_texts = set(
        db.scalars(
            select(models.Question.text).where(
                models.Question.workbench_id == workbench_id
            )
        )
    )
    created = 0
    skipped = 0
    seen: set[str] = set()
    for item in items:
        text = (item.get("text") or "").strip()
        intent = item.get("intent")
        if not text:
            raise MonitoringError(422, "question text must not be empty")
        if intent not in VALID_INTENTS:
            raise MonitoringError(422, "invalid intent")
        if text in existing_texts or text in seen:
            skipped += 1
            continue
        seen.add(text)
        db.add(models.Question(workbench_id=workbench_id, text=text, intent=intent))
        created += 1
    try:
        db.commit()
    except IntegrityError as exc:  # 并发兜底：整批回滚，由调用方重试
        db.rollback()
        raise MonitoringError(409, "duplicate question text in import batch") from exc
    return {"created": created, "skipped": skipped, "total": len(items)}


# ---------------------------------------------------------------------------
# 创建 run / job
# ---------------------------------------------------------------------------


def _resolve_questions(
    db: Session, workbench_id: str, question_ids: list[str] | None
) -> list[models.Question]:
    if question_ids is None:
        questions = db.scalars(
            select(models.Question)
            .where(models.Question.workbench_id == workbench_id)
            .order_by(models.Question.created_at, models.Question.id)
        ).all()
    else:
        ordered_ids = list(dict.fromkeys(question_ids))
        rows = db.scalars(
            select(models.Question).where(
                models.Question.id.in_(ordered_ids),
                models.Question.workbench_id == workbench_id,
            )
        ).all()
        by_id = {question.id: question for question in rows}
        missing = [qid for qid in ordered_ids if qid not in by_id]
        if missing:
            raise MonitoringError(
                404, f"question not found in workbench: {missing[0]}"
            )
        questions = [by_id[qid] for qid in ordered_ids]
    if not questions:
        raise MonitoringError(422, "question set is empty")
    return list(questions)


def _resolve_version(
    db: Session, workbench_id: str, corpus_version_id: str | None
) -> models.CorpusVersion:
    if corpus_version_id is not None:
        version = db.get(models.CorpusVersion, corpus_version_id)
        if version is None or version.workbench_id != workbench_id:
            raise MonitoringError(404, "corpus version not found in workbench")
        return version
    version = db.scalar(
        select(models.CorpusVersion)
        .where(models.CorpusVersion.workbench_id == workbench_id)
        .order_by(models.CorpusVersion.created_at.desc(), models.CorpusVersion.id.desc())
        .limit(1)
    )
    if version is None:
        raise MonitoringError(404, "corpus version not found in workbench")
    return version


def create_monitor_job(
    db: Session,
    *,
    workbench_id: str,
    corpus_version_id: str | None = None,
    question_ids: list[str] | None = None,
    engines: list[str] | None = None,
    terminals: list[str] | None = None,
    samples: int = 5,
    max_attempts: int = 3,
    idempotency_key: str | None = None,
    extra_payload: dict | None = None,
) -> tuple[models.Job, models.MonitoringRun, bool]:
    """创建 monitor_run 的 job + run（同 id）。

    返回 (job, run, created)；重复幂等键返回 (已有 job, 已有 run, False)。
    """
    get_workbench_or_404(db, workbench_id)
    key = (idempotency_key or "").strip() or None
    if key is not None:
        existing = db.scalar(
            select(models.Job).where(
                models.Job.workbench_id == workbench_id,
                models.Job.idempotency_key == key,
            )
        )
        if existing is not None:
            run = db.get(models.MonitoringRun, existing.id)
            if run is not None:
                return existing, run, False

    if not 1 <= int(samples) <= 10:
        raise MonitoringError(422, "samples must be between 1 and 10")
    if not 1 <= int(max_attempts) <= 5:
        raise MonitoringError(422, "max_attempts must be between 1 and 5")

    resolved_engines = list(
        dict.fromkeys(DEFAULT_ENGINES if engines is None else engines)
    )
    resolved_terminals = list(
        dict.fromkeys(DEFAULT_TERMINALS if terminals is None else terminals)
    )
    if not resolved_engines:
        raise MonitoringError(422, "engines must not be empty")
    if any(engine not in VALID_ENGINES for engine in resolved_engines):
        raise MonitoringError(422, "engine must be one of engine_a/b/c/v")
    if not resolved_terminals:
        raise MonitoringError(422, "terminals must not be empty")
    if any(terminal not in VALID_TERMINALS for terminal in resolved_terminals):
        raise MonitoringError(422, "terminal must be web or app")

    version = _resolve_version(db, workbench_id, corpus_version_id)
    questions = _resolve_questions(db, workbench_id, question_ids)

    self_brand = get_self_brand(db, workbench_id)
    if self_brand is None:
        raise MonitoringError(422, "workbench has no self brand")
    is_live_web = bool(extra_payload and extra_payload.get("probe_mode") == "live_web")
    if not is_live_web:
        chunk_count = db.scalar(
            select(func.count())
            .select_from(models.Chunk)
            .join(models.Document, models.Chunk.document_id == models.Document.id)
            .where(models.Document.version_id == version.id)
        )
        if not chunk_count:
            raise MonitoringError(422, "corpus version has no chunks")

    total = len(questions) * len(resolved_engines) * len(resolved_terminals) * int(
        samples
    )
    payload = {
        "question_ids": [question.id for question in questions],
        "engines": resolved_engines,
        "terminals": resolved_terminals,
        "samples": int(samples),
        "corpus_version_id": version.id,
    }
    if extra_payload:
        payload.update(extra_payload)
    now = _now()
    job_id = str(uuid.uuid4())
    job = models.Job(
        id=job_id,
        type="monitor_run",
        workbench_id=workbench_id,
        status="pending",
        progress=0,
        total=total,
        completed=0,
        failed=0,
        attempts=1,
        max_attempts=int(max_attempts),
        idempotency_key=key,
        created_at=now,
        payload=payload,
    )
    run = models.MonitoringRun(
        id=job_id,
        workbench_id=workbench_id,
        corpus_version_id=version.id,
        status="pending",
        total_samples=total,
        completed_samples=0,
        created_at=now,
    )
    db.add_all([job, run])
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # 并发同 key：唯一约束兜底后回查（契约 02 §3）。
        if key is not None:
            existing = db.scalar(
                select(models.Job).where(
                    models.Job.workbench_id == workbench_id,
                    models.Job.idempotency_key == key,
                )
            )
            if existing is not None:
                existing_run = db.get(models.MonitoringRun, existing.id)
                if existing_run is not None:
                    return existing, existing_run, False
        raise MonitoringError(409, "failed to create monitor job") from exc
    db.refresh(job)
    db.refresh(run)
    return job, run, True


# ---------------------------------------------------------------------------
# Job 状态机
# ---------------------------------------------------------------------------


def transition_job(
    db: Session,
    job: models.Job,
    to_status: str,
    *,
    message: str | None = None,
    error_code: str | None = None,
) -> models.Job:
    from_status = job.status
    if to_status not in ALLOWED_TRANSITIONS.get(from_status, set()):
        raise JobTransitionError(
            f"illegal transition: {from_status} -> {to_status}"
        )
    now = _now()
    job.status = to_status
    if to_status == "running":
        if job.started_at is None:
            job.started_at = now
        job.heartbeat_at = now
    elif to_status in ("succeeded", "failed"):
        job.finished_at = now
        recompute_progress(job, terminal=to_status)
    elif to_status == "cancelled":
        job.finished_at = now
        recompute_progress(job)
    elif to_status == "pending":
        job.finished_at = None
        job.heartbeat_at = None
        recompute_progress(job)
    if error_code is not None:
        job.error_code = error_code
    db.add(
        models.JobEvent(
            job_id=job.id,
            from_status=from_status,
            to_status=to_status,
            message=message,
            created_at=now,
        )
    )
    db.flush()
    return job


def cancel_job(db: Session, job_id: str) -> models.Job:
    job = get_job_or_404(db, job_id)
    if job.status in TERMINAL_STATUSES:
        return job
    transition_job(db, job, "cancelled", message="cancelled by user")
    run = db.get(models.MonitoringRun, job.id)
    if run is not None:
        run.status = "cancelled"
        run.finished_at = job.finished_at
        run.completed_samples = job.completed
    db.commit()
    db.refresh(job)
    return job


def retry_job(db: Session, job_id: str) -> models.Job:
    job = get_job_or_404(db, job_id)
    if job.status != "failed":
        raise MonitoringError(409, "only failed jobs can be retried")
    if job.attempts >= job.max_attempts:
        raise MonitoringError(409, "max attempts reached")
    snapshot_count = int(
        db.scalar(
            select(func.count())
            .select_from(models.Snapshot)
            .where(models.Snapshot.run_id == job.id)
        )
        or 0
    )
    job.attempts += 1
    job.failed = 0
    job.completed = snapshot_count
    job.error_code = None
    job.error_message = None
    transition_job(db, job, "pending", message=f"retry attempt {job.attempts}")
    run = db.get(models.MonitoringRun, job.id)
    if run is not None:
        run.status = "pending"
        run.completed_samples = snapshot_count
        run.finished_at = None
        run.error = None
    db.commit()
    db.refresh(job)
    return job


def mark_stale_if_needed(
    db: Session, job: models.Job, *, stale_seconds: int | None = None
) -> bool:
    if job.status != "running":
        return False
    threshold = stale_seconds if stale_seconds is not None else _stale_seconds()
    heartbeat = job.heartbeat_at or job.started_at or job.created_at
    if heartbeat is None:
        return False
    if heartbeat.tzinfo is None:
        heartbeat = heartbeat.replace(tzinfo=timezone.utc)
    if _now() - heartbeat <= timedelta(seconds=threshold):
        return False
    message = (
        f"STALE: no heartbeat for more than {threshold}s "
        f"(completed {job.completed}/{job.total}, failed {job.failed})"
    )
    job.error_message = message
    transition_job(db, job, "failed", message=message, error_code="STALE")
    run = db.get(models.MonitoringRun, job.id)
    if run is not None:
        run.status = "failed"
        run.error = message
        run.finished_at = job.finished_at
    db.commit()
    db.refresh(job)
    return True


# ---------------------------------------------------------------------------
# 快照落库（与 services/skeleton.py 字段口径一致，不改 skeleton）
# ---------------------------------------------------------------------------


def slot_has_snapshot(
    db: Session,
    run_id: str,
    question_id: str,
    engine: str,
    terminal: str,
    sample_index: int,
) -> bool:
    found = db.scalar(
        select(models.Snapshot.id).where(
            models.Snapshot.run_id == run_id,
            models.Snapshot.question_id == question_id,
            models.Snapshot.engine == engine,
            models.Snapshot.terminal == terminal,
            models.Snapshot.sample_index == sample_index,
        )
    )
    return found is not None


def persist_engine_result(
    db: Session,
    *,
    run_id: str,
    question_id: str,
    question_text: str,
    engine: str,
    terminal: str,
    sample_index: int,
    result: EngineResult,
    created_at: datetime | None = None,
) -> models.Snapshot:
    """单样本事务内容：snapshot + structured_output + 三张子表（调用方 commit）。"""
    created = created_at or _now()
    snapshot = models.Snapshot(
        run_id=run_id,
        question_id=question_id,
        engine=engine,
        terminal=terminal,
        sample_index=sample_index,
        answer=result.answer,
        structured_output={},
        created_at=created,
    )
    db.add(snapshot)
    db.flush()

    structured = result.model_dump(mode="json")
    structured.update(
        {
            "schema_version": result.structured_version,
            "snapshot_id": snapshot.id,
            "run_id": run_id,
            "question": question_text,
            "engine": result.engine_id,
            "terminal": terminal,
            "sample_index": sample_index,
            "created_at": created.isoformat(),
        }
    )
    structured.pop("engine_id", None)
    structured.pop("structured_version", None)
    snapshot.structured_output = structured

    for rec in result.recommendations:
        db.add(
            models.Recommendation(
                snapshot_id=snapshot.id,
                brand_name=rec.brand,
                rank=rec.rank,
                cited=rec.cited,
                sentiment=rec.sentiment,
            )
        )
    for citation in result.citations:
        db.add(
            models.Citation(
                snapshot_id=snapshot.id,
                document_id=citation.document_id,
                chunk_id=citation.chunk_id,
                quote=citation.quote,
            )
        )
    for item in result.trace:
        db.add(
            models.RetrievalTrace(
                snapshot_id=snapshot.id,
                chunk_id=item.chunk_id,
                relevance=item.relevance,
                authority=item.authority,
                freshness=item.freshness,
                structure=item.structure,
                selected=item.selected,
                cited=item.cited,
            )
        )
    db.flush()
    return snapshot


# ---------------------------------------------------------------------------
# 序列化：run / job / snapshot 列表
# ---------------------------------------------------------------------------


def _run_slots(
    db: Session, run_id: str
) -> tuple[list[str], list[str], list[str], int]:
    rows = db.execute(
        select(
            models.Snapshot.question_id,
            models.Snapshot.engine,
            models.Snapshot.terminal,
            models.Snapshot.sample_index,
        ).where(models.Snapshot.run_id == run_id)
    ).all()
    question_ids = list(dict.fromkeys(row[0] for row in rows))
    engines = list(dict.fromkeys(row[1] for row in rows))
    terminals = list(dict.fromkeys(row[2] for row in rows))
    samples = max((row[3] for row in rows), default=-1) + 1
    return question_ids, engines, terminals, samples


def _run_progress_from_run(run: models.MonitoringRun) -> int:
    if run.status == "succeeded":
        return 100
    if run.total_samples > 0:
        return int(run.completed_samples / run.total_samples * 100)
    return 0


def build_run_detail(db: Session, run: models.MonitoringRun) -> dict:
    job = db.get(models.Job, run.id)
    if job is not None:
        payload = dict(job.payload or {})
        question_ids = list(payload.get("question_ids") or [])
        engines = list(payload.get("engines") or [])
        terminals = list(payload.get("terminals") or [])
        samples = int(payload.get("samples") or 0)
        status = job.status
        progress = job.progress
        failed_samples = job.failed
        attempts = job.attempts
        max_attempts = job.max_attempts
        error_code = job.error_code
        error_message = job.error_message
        started_at = job.started_at
        finished_at = job.finished_at
        heartbeat_at = job.heartbeat_at
    else:
        question_ids, engines, terminals, samples = _run_slots(db, run.id)
        status = run.status
        progress = _run_progress_from_run(run)
        failed_samples = (
            max(run.total_samples - run.completed_samples, 0)
            if run.status in ("failed", "cancelled")
            else 0
        )
        attempts = 0
        max_attempts = 0
        error_code = None
        error_message = run.error
        started_at = run.started_at
        finished_at = run.finished_at
        heartbeat_at = None

    return {
        "run_id": run.id,
        "job_id": job.id if job is not None else None,
        "workbench_id": run.workbench_id,
        "corpus_version_id": run.corpus_version_id,
        "status": status,
        "progress": progress,
        "total_samples": run.total_samples,
        "completed_samples": run.completed_samples,
        "failed_samples": failed_samples,
        "attempts": attempts,
        "max_attempts": max_attempts,
        "error_code": error_code,
        "error_message": error_message,
        "created_at": run.created_at,
        "started_at": started_at,
        "finished_at": finished_at,
        "heartbeat_at": heartbeat_at,
        "engines": engines,
        "terminals": terminals,
        "samples": samples,
        "question_ids": question_ids,
    }


def build_run_summary(db: Session, run: models.MonitoringRun) -> dict:
    detail = build_run_detail(db, run)
    return {
        key: detail[key]
        for key in (
            "run_id",
            "job_id",
            "workbench_id",
            "corpus_version_id",
            "status",
            "progress",
            "total_samples",
            "completed_samples",
            "failed_samples",
            "created_at",
            "started_at",
            "finished_at",
        )
    }


def build_job_detail(db: Session, job: models.Job) -> dict:
    run = db.get(models.MonitoringRun, job.id) if job.type == "monitor_run" else None
    return {
        "job_id": job.id,
        "type": job.type,
        "workbench_id": job.workbench_id,
        "status": job.status,
        "progress": job.progress,
        "total": job.total,
        "completed": job.completed,
        "failed": job.failed,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "heartbeat_at": job.heartbeat_at,
        "run_id": run.id if run is not None else None,
    }


def list_run_snapshots(
    db: Session,
    run: models.MonitoringRun,
    *,
    engine: str | None = None,
    terminal: str | None = None,
    question_id: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    filters = [models.Snapshot.run_id == run.id]
    if engine is not None:
        filters.append(models.Snapshot.engine == engine)
    if terminal is not None:
        filters.append(models.Snapshot.terminal == terminal)
    if question_id is not None:
        filters.append(models.Snapshot.question_id == question_id)
    total = int(
        db.scalar(
            select(func.count()).select_from(models.Snapshot).where(*filters)
        )
        or 0
    )
    snapshots = db.scalars(
        select(models.Snapshot)
        .where(*filters)
        .order_by(
            models.Snapshot.engine,
            models.Snapshot.terminal,
            models.Snapshot.question_id,
            models.Snapshot.sample_index,
            models.Snapshot.created_at,
            models.Snapshot.id,
        )
        .limit(limit)
        .offset(offset)
    ).all()
    if not snapshots:
        return total, []

    snapshot_ids = [snapshot.id for snapshot in snapshots]
    question_ids = {snapshot.question_id for snapshot in snapshots}
    questions = {
        question.id: question.text
        for question in db.scalars(
            select(models.Question).where(models.Question.id.in_(question_ids))
        ).all()
    }
    self_brand = get_self_brand(db, run.workbench_id)
    self_name = self_brand.name if self_brand is not None else None
    recommendations = db.scalars(
        select(models.Recommendation).where(
            models.Recommendation.snapshot_id.in_(snapshot_ids),
            models.Recommendation.brand_name == self_name,
            models.Recommendation.rank >= 1,
        )
    ).all()
    best_by_snapshot: dict[str, models.Recommendation] = {}
    for item in recommendations:
        current = best_by_snapshot.get(item.snapshot_id)
        if current is None or item.rank < current.rank:
            best_by_snapshot[item.snapshot_id] = item

    items = []
    for snapshot in snapshots:
        best = best_by_snapshot.get(snapshot.id)
        items.append(
            {
                "snapshot_id": snapshot.id,
                "question_id": snapshot.question_id,
                "question": questions.get(snapshot.question_id, ""),
                "engine": snapshot.engine,
                "terminal": snapshot.terminal,
                "sample_index": snapshot.sample_index,
                "answer_excerpt": (snapshot.answer or "")[:200],
                "self_brand_rank": best.rank if best is not None else None,
                "self_brand_cited": bool(best.cited) if best is not None else False,
                "created_at": snapshot.created_at,
            }
        )
    return total, items


def load_run_engine_inputs(
    db: Session, run: models.MonitoringRun
) -> tuple[list, dict[str, list[str]]]:
    """执行器用：语料片段 + 品牌别名（只读）。"""
    chunks = load_chunks(db, run.corpus_version_id)
    return chunks, get_brand_aliases(db, run.workbench_id)


def build_run_trend(
    db: Session,
    *,
    workbench_id: str,
    dimension: str = "all",
    days: int = 30,
    probe_mode: str = "all",
    limit: int = 30,
) -> dict:
    """按时间顺序汇总工作台历次监测的排名与可见度趋势。"""
    from .metrics import parse_dimension

    get_workbench_or_404(db, workbench_id)
    self_brand = get_self_brand(db, workbench_id)
    if self_brand is None:
        raise MonitoringError(404, "self brand not found")
    try:
        dim_type, dim_value = parse_dimension(dimension)
    except ValueError as exc:
        raise MonitoringError(422, str(exc)) from exc
    if probe_mode not in ("all", "sandbox", "live_web"):
        raise MonitoringError(422, "probe_mode must be all, sandbox, or live_web")

    cutoff = _now() - timedelta(days=int(days))
    candidate_runs = list(
        db.scalars(
            select(models.MonitoringRun)
            .where(
                models.MonitoringRun.workbench_id == workbench_id,
                models.MonitoringRun.completed_samples > 0,
                models.MonitoringRun.created_at >= cutoff,
            )
            .order_by(
                models.MonitoringRun.created_at.desc(),
                models.MonitoringRun.id.desc(),
            )
            .limit(max(limit * 3, 60))
        ).all()
    )
    if not candidate_runs:
        return {
            "workbench_id": workbench_id,
            "brand_name": self_brand.name,
            "dimension": dimension,
            "days": int(days),
            "probe_mode": probe_mode,
            "total_runs": 0,
            "latest_visibility": None,
            "visibility_delta": None,
            "latest_mention_rate": None,
            "latest_avg_rank": None,
            "points": [],
        }

    run_ids = [r.id for r in candidate_runs]
    jobs_by_id = {
        j.id: j
        for j in db.scalars(
            select(models.Job).where(models.Job.id.in_(run_ids))
        ).all()
    }

    # 无 Job 记录的 run（如单题同步实时探测）通过首条快照 engine_model 识别 live_web。
    no_job_ids = [rid for rid in run_ids if rid not in jobs_by_id]
    live_no_job_ids: set[str] = set()
    if no_job_ids:
        for snap in db.scalars(
            select(models.Snapshot).where(models.Snapshot.run_id.in_(no_job_ids))
        ).all():
            em = str((snap.structured_output or {}).get("engine_model") or "")
            if em.startswith("live-deepseek-web-"):
                live_no_job_ids.add(snap.run_id)

    filtered_runs: list[tuple[models.MonitoringRun, str]] = []
    for run in candidate_runs:
        job = jobs_by_id.get(run.id)
        if job is not None and (job.payload or {}).get("probe_mode") == "live_web":
            mode = "live_web"
        elif run.id in live_no_job_ids:
            mode = "live_web"
        else:
            mode = "sandbox"
        if probe_mode != "all" and mode != probe_mode:
            continue
        filtered_runs.append((run, mode))
        if len(filtered_runs) >= limit:
            break

    # 按时间升序排列用于绘制折线图
    filtered_runs.reverse()
    sel_ids = [r.id for r, _ in filtered_runs]
    if not sel_ids:
        return {
            "workbench_id": workbench_id,
            "brand_name": self_brand.name,
            "dimension": dimension,
            "days": int(days),
            "probe_mode": probe_mode,
            "total_runs": 0,
            "latest_visibility": None,
            "visibility_delta": None,
            "latest_mention_rate": None,
            "latest_avg_rank": None,
            "points": [],
        }

    metric_rows = db.scalars(
        select(models.MetricResult).where(
            models.MetricResult.run_id.in_(sel_ids),
            models.MetricResult.brand_name == self_brand.name,
            models.MetricResult.dimension == dimension,
        )
    ).all()
    metrics_by_run: dict[str, dict[str, models.MetricResult]] = {}
    for mr in metric_rows:
        metrics_by_run.setdefault(mr.run_id, {})[mr.metric_name] = mr

    rank_stmt = (
        select(models.Snapshot.run_id, models.Recommendation.rank)
        .join(
            models.Recommendation,
            models.Recommendation.snapshot_id == models.Snapshot.id,
        )
        .where(
            models.Snapshot.run_id.in_(sel_ids),
            models.Recommendation.brand_name == self_brand.name,
        )
    )
    if dim_type == "engine" and dim_value:
        rank_stmt = rank_stmt.where(models.Snapshot.engine == dim_value)
    elif dim_type == "terminal" and dim_value:
        rank_stmt = rank_stmt.where(models.Snapshot.terminal == dim_value)

    ranks_by_run: dict[str, list[int]] = {}
    for r_id, rk in db.execute(rank_stmt).all():
        ranks_by_run.setdefault(r_id, []).append(int(rk))

    points: list[dict] = []
    for run, mode in filtered_runs:
        m_map = metrics_by_run.get(run.id, {})
        if not m_map and dimension != "all":
            # 该维度（如切换了单引擎）在当前 run 未采样，跳过避免空点扭曲折线
            continue
        ts = run.finished_at or run.created_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        ranks = ranks_by_run.get(run.id, [])
        avg_rank = round(sum(ranks) / len(ranks), 2) if ranks else None
        best_rank = min(ranks) if ranks else None
        vis = m_map.get("visibility_score")
        men = m_map.get("mention_rate")
        top1 = m_map.get("top1_rate")
        top3 = m_map.get("top3_rate")
        sample_count = vis.sample_count if vis is not None else run.completed_samples
        points.append(
            {
                "run_id": run.id,
                "created_at": ts,
                "label": ts.astimezone().strftime("%m-%d %H:%M"),
                "probe_mode": mode,
                "sample_count": int(sample_count),
                "visibility_score": round(vis.value, 1) if vis is not None else None,
                "mention_rate": round(men.value, 1) if men is not None else None,
                "top1_rate": round(top1.value, 1) if top1 is not None else None,
                "top3_rate": round(top3.value, 1) if top3 is not None else None,
                "avg_rank": avg_rank,
                "best_rank": best_rank,
            }
        )

    latest = points[-1] if points else None
    prev = points[-2] if len(points) >= 2 else None
    vis_delta = (
        round(latest["visibility_score"] - prev["visibility_score"], 1)
        if (
            latest
            and prev
            and latest["visibility_score"] is not None
            and prev["visibility_score"] is not None
        )
        else None
    )
    return {
        "workbench_id": workbench_id,
        "brand_name": self_brand.name,
        "dimension": dimension,
        "days": int(days),
        "probe_mode": probe_mode,
        "total_runs": len(points),
        "latest_visibility": latest["visibility_score"] if latest else None,
        "visibility_delta": vis_delta,
        "latest_mention_rate": latest["mention_rate"] if latest else None,
        "latest_avg_rank": latest["avg_rank"] if latest else None,
        "points": points,
    }


__all__ = [
    "ALLOWED_TRANSITIONS",
    "DEFAULT_ENGINES",
    "DEFAULT_TERMINALS",
    "JobTransitionError",
    "MonitoringError",
    "VALID_ENGINES",
    "VALID_INTENTS",
    "VALID_TERMINALS",
    "build_job_detail",
    "build_run_detail",
    "build_run_summary",
    "build_run_trend",
    "cancel_job",
    "create_monitor_job",
    "create_question",
    "get_brand_aliases",
    "get_job_or_404",
    "get_run_or_404",
    "get_self_brand",
    "get_workbench_or_404",
    "import_questions",
    "list_questions",
    "list_run_snapshots",
    "slot_has_snapshot",
    "load_run_engine_inputs",
    "mark_stale_if_needed",
    "persist_engine_result",
    "question_payload",
    "recompute_progress",
    "retry_job",
    "transition_job",
]