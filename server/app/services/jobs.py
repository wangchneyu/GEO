"""单进程演示执行器：ThreadPoolExecutor 跑 monitor_run job（契约 06 §6）。

设计约束（docs/tasks/A2-monitoring.md §4.5）：
- 不用 FastAPI BackgroundTasks（TestClient 会等它跑完，进度不可见）。
- 每个 worker 独立 SessionLocal；单样本一个事务（snapshot + 子表 + 计数 + 心跳）。
- 每个样本边界检查 cancelled；失败样本不写快照、只 failed += 1。
- 采样格已存在则跳过（retry 不重写已成功快照）。
- 这是单进程演示实现：进程重启会丢失 pending/running（可被标记 STALE 后重试），
  生产需替换为 Celery/RQ。
"""

from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone

from sqlalchemy import select

from .. import models
from ..db import SessionLocal
from ..schemas import EngineRequest
from .engine.factory import get_engine_adapter
from .engine.web_probe import DeepSeekWebProbeAdapter
from .metrics import compute_all_dimensions
from .monitoring import (
    get_brand_aliases,
    get_self_brand,
    persist_engine_result,
    recompute_progress,
    slot_has_snapshot,
    transition_job,
)

logger = logging.getLogger("geo.jobs")

_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()
_futures: set[Future] = set()
_futures_lock = threading.Lock()


def _workers() -> int:
    return max(1, int(os.getenv("JOB_WORKERS", "2")))


def get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=_workers(), thread_name_prefix="geo-job"
            )
        return _executor


def submit_job(job_id: str) -> Future:
    future = get_executor().submit(run_job, job_id)
    with _futures_lock:
        _futures.add(future)

    def _discard(done: Future) -> None:
        with _futures_lock:
            _futures.discard(done)

    future.add_done_callback(_discard)
    return future


def wait_for_all(timeout: float | None = None) -> None:
    """等待当前所有 job future 结束（脚本/测试用，不阻塞 API）。"""
    with _futures_lock:
        futures = list(_futures)
    if futures:
        wait(futures, timeout=timeout)


def shutdown_executor() -> None:
    global _executor
    with _executor_lock:
        executor = _executor
        _executor = None
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=False)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _generate(engine_id: str, request: EngineRequest):
    """独立函数便于测试注入失败/等待（monkeypatch app.services.jobs._generate）。"""
    return get_engine_adapter(engine_id).generate(request)


def _generate_live_web(
    engine_id: str,
    request: EngineRequest,
    *,
    search_provider: str | None = None,
    max_results: int = 6,
):
    """独立函数便于实时联网批量探测与测试注入（monkeypatch app.services.jobs._generate_live_web）。"""
    result, _snippets = DeepSeekWebProbeAdapter(
        engine_id, search_provider=search_provider
    ).probe(request, max_results=max_results)
    return result


def _finalize(
    db,
    job: models.Job,
    run: models.MonitoringRun,
    *,
    self_brand_name: str | None,
    engines: list[str],
    terminals: list[str],
) -> None:
    """计算指标并写终态；不覆盖 cancelled。"""
    db.refresh(job)
    if job.status == "cancelled":
        run.status = "cancelled"
        run.completed_samples = job.completed
        run.finished_at = job.finished_at or _now()
        db.commit()
        if self_brand_name and job.completed:
            try:
                compute_all_dimensions(
                    db, job.id, self_brand_name, engines, terminals
                )
                db.commit()
            except Exception:  # 指标失败不影响取消语义；A4 可重算
                logger.exception("metrics failed for cancelled run %s", job.id)
                db.rollback()
        return

    if not self_brand_name:
        message = "self brand not found during execution"
        job.error_message = message
        transition_job(db, job, "failed", message=message, error_code="NO_SELF_BRAND")
        run.status = "failed"
        run.error = message
        run.completed_samples = job.completed
        run.finished_at = job.finished_at
        db.commit()
        return

    try:
        compute_all_dimensions(db, job.id, self_brand_name, engines, terminals)
        db.commit()
    except Exception as exc:
        logger.exception("metrics failed for run %s", job.id)
        db.rollback()
        job = db.get(models.Job, job.id)
        message = f"metrics failed: {exc}"
        job.error_message = message
        transition_job(db, job, "failed", message=message, error_code="METRICS")
        run = db.get(models.MonitoringRun, job.id)
        if run is not None:
            run.status = "failed"
            run.error = message
            run.completed_samples = job.completed
            run.finished_at = job.finished_at
        db.commit()
        return

    db.refresh(job)
    if job.completed == job.total:
        transition_job(
            db, job, "succeeded", message=f"completed {job.completed}/{job.total}"
        )
        run.status = "succeeded"
        run.error = None
    else:
        message = (
            f"completed {job.completed}/{job.total}, failed {job.failed}"
        )
        job.error_message = message
        transition_job(db, job, "failed", message=message, error_code="SAMPLES_FAILED")
        run.status = "failed"
        run.error = message
    run.completed_samples = job.completed
    run.finished_at = job.finished_at
    db.commit()


def run_job(job_id: str) -> None:
    """执行一个 monitor_run job；异常只在 job 上记录，不向线程外冒泡。"""
    with SessionLocal() as db:
        job = db.get(models.Job, job_id)
        if job is None or job.status != "pending":
            return
        run = db.get(models.MonitoringRun, job.id)
        if run is None:
            job.error_message = "monitoring run not found"
            transition_job(
                db, job, "running", message="executor started (run missing)"
            )
            transition_job(
                db, job, "failed", message="monitoring run not found", error_code="RUN_MISSING"
            )
            db.commit()
            return

        try:
            transition_job(db, job, "running", message="executor started")
            run.status = "running"
            run.started_at = job.started_at
            db.commit()
        except Exception:
            logger.exception("failed to start job %s", job_id)
            db.rollback()
            return

        payload = dict(job.payload or {})
        question_ids = list(payload.get("question_ids") or [])
        engines = list(payload.get("engines") or [])
        terminals = list(payload.get("terminals") or [])
        samples = int(payload.get("samples") or 0)
        probe_mode = payload.get("probe_mode")
        search_provider = payload.get("search_provider")
        max_results = int(payload.get("max_results") or 6)

        self_brand = get_self_brand(db, job.workbench_id)
        self_brand_name = self_brand.name if self_brand is not None else None
        brand_aliases = get_brand_aliases(db, job.workbench_id)
        try:
            from .corpus import load_chunks

            chunks = load_chunks(db, run.corpus_version_id)
        except Exception:
            logger.exception("failed to load corpus for job %s", job_id)
            chunks = []
        questions = {
            question.id: question.text
            for question in db.scalars(
                select(models.Question).where(models.Question.id.in_(question_ids))
            ).all()
        }

        slots: list[tuple[str, str, str, int]] = []
        for question_id in question_ids:
            for engine in engines:
                for terminal in terminals:
                    for sample_index in range(samples):
                        slots.append((question_id, engine, terminal, sample_index))

        for question_id, engine, terminal, sample_index in slots:
            db.refresh(job)
            if job.status == "cancelled":
                break
            if slot_has_snapshot(
                db, job.id, question_id, engine, terminal, sample_index
            ):
                continue

            # 心跳：每个样本开始时写一次（契约 06 §4）。
            job.heartbeat_at = _now()
            db.commit()

            question_text = questions.get(question_id)
            if question_text is None:
                question = db.get(models.Question, question_id)
                question_text = question.text if question is not None else ""
            try:
                request = EngineRequest(
                    question=question_text,
                    engine_id=engine,
                    terminal=terminal,
                    sample_index=sample_index,
                    top_k=max_results if probe_mode == "live_web" else 5,
                    chunks=chunks,
                    brand_aliases=brand_aliases,
                )
                if probe_mode == "live_web":
                    result = _generate_live_web(
                        engine,
                        request,
                        search_provider=search_provider,
                        max_results=max_results,
                    )
                else:
                    result = _generate(engine, request)
                persist_engine_result(
                    db,
                    run_id=job.id,
                    question_id=question_id,
                    question_text=question_text,
                    engine=engine,
                    terminal=terminal,
                    sample_index=sample_index,
                    result=result,
                )
                job.completed += 1
                job.heartbeat_at = _now()
                recompute_progress(job)
                run = db.get(models.MonitoringRun, job.id)
                if run is not None:
                    run.completed_samples = job.completed
                db.commit()
            except Exception as exc:
                db.rollback()
                logger.warning(
                    "sample failed job=%s engine=%s terminal=%s sample=%s: %s",
                    job.id,
                    engine,
                    terminal,
                    sample_index,
                    exc,
                )
                job = db.get(models.Job, job.id)
                if job is None:
                    return
                if job.status == "cancelled":
                    break
                job.failed += 1
                recompute_progress(job)
                run = db.get(models.MonitoringRun, job.id)
                if run is not None:
                    run.completed_samples = job.completed
                db.commit()

        run = db.get(models.MonitoringRun, job.id)
        if run is None:
            return
        _finalize(
            db,
            job,
            run,
            self_brand_name=self_brand_name,
            engines=engines,
            terminals=terminals,
        )


__all__ = [
    "get_executor",
    "run_job",
    "shutdown_executor",
    "submit_job",
    "wait_for_all",
]