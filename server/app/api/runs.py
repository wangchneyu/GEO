"""监测 run API：创建/列表/详情/取消/快照列表/指标/漏斗（契约 02 §2/§3）。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..schemas import (
    JOB_STATUSES,
    LiveProbeBatchRequest,
    LiveProbeOut,
    LiveProbeRequest,
    LiveProbeStatusOut,
    ManualImportOut,
    ManualImportRequest,
    MetricOut,
    RunCreateOut,
    RunCreateRequest,
    RunDetailOut,
    RunFunnelOut,
    RunListOut,
    RunMetricsOut,
    RunSummary,
    RunTrendOut,
    SnapshotListItem,
    SnapshotListOut,
    WebSearchResultOut,
)
from ..services.corpus import load_chunks
from ..services.engine.adapter import EngineError
from ..services.engine.real_engine import ManualImportEngineAdapter
from ..services.engine.web_probe import DeepSeekWebProbeAdapter, live_probe_status
from ..services.jobs import submit_job
from ..services.metrics import compute_all_dimensions, compute_run_funnel, parse_dimension
from ..services.auth import (
    AuthUser,
    accessible_workbench_ids,
    annotate_audit,
    current_user,
    ensure_resource_access,
    ensure_workbench_access,
)
from ..services.monitoring import (
    _resolve_version,
    build_run_detail,
    build_run_summary,
    build_run_trend,
    cancel_job,
    create_monitor_job,
    get_brand_aliases,
    get_run_or_404,
    get_self_brand,
    list_run_snapshots,
    mark_stale_if_needed,
    persist_engine_result,
)

router = APIRouter(prefix="/api/v1", tags=["runs"])


def _safe_mark_stale(db: Session, run: models.MonitoringRun) -> models.Job | None:
    job = db.get(models.Job, run.id)
    if job is not None:
        mark_stale_if_needed(db, job)
    return job


@router.post("/runs", response_model=RunCreateOut, status_code=202)
def create_run(
    body: RunCreateRequest,
    request: Request,
    response: Response,
    idempotency_header: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="run")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "monitor_write"
    )
    # 头优先于 body（契约 02 §3）。
    idempotency_key = idempotency_header or body.idempotency_key
    job, _run, created = create_monitor_job(
        db,
        workbench_id=body.workbench_id,
        corpus_version_id=body.corpus_version_id,
        question_ids=body.question_ids,
        engines=list(body.engines) if body.engines is not None else None,
        terminals=list(body.terminals) if body.terminals is not None else None,
        samples=body.samples,
        max_attempts=body.max_attempts,
        idempotency_key=idempotency_key,
    )
    if created:
        submit_job(job.id)
    else:
        # 重复幂等提交返回 200 + 原对象（首次 202）。
        response.status_code = 200
    annotate_audit(request, object_type="run", object_id=job.id)
    return RunCreateOut(
        job_id=job.id,
        run_id=job.id,
        status=job.status,
        total_samples=job.total,
        completed_samples=job.completed,
        failed_samples=job.failed,
        progress=job.progress,
    )


@router.get("/runs", response_model=RunListOut)
def list_runs(
    request: Request,
    workbench_id: str | None = None,
    status: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    if status is not None and status not in JOB_STATUSES:
        raise HTTPException(status_code=422, detail="invalid status filter")
    filters = []
    if workbench_id is not None:
        ensure_workbench_access(request, db, user, workbench_id, "read")
        filters.append(models.MonitoringRun.workbench_id == workbench_id)
    else:
        allowed = accessible_workbench_ids(user)
        if allowed is not None:
            filters.append(models.MonitoringRun.workbench_id.in_(allowed))
    if status is not None:
        filters.append(models.MonitoringRun.status == status)
    total = int(
        db.scalar(
            select(func.count())
            .select_from(models.MonitoringRun)
            .where(*filters)
        )
        or 0
    )
    runs = db.scalars(
        select(models.MonitoringRun)
        .where(*filters)
        .order_by(
            models.MonitoringRun.created_at.desc(), models.MonitoringRun.id.desc()
        )
        .limit(limit)
        .offset(offset)
    ).all()
    items = [RunSummary(**build_run_summary(db, run)) for run in runs]
    return RunListOut(total=total, items=items)


@router.get("/runs/trend", response_model=RunTrendOut)
def get_run_trend(
    workbench_id: str,
    request: Request,
    dimension: str = "all",
    days: int = Query(default=30, ge=1, le=365),
    probe_mode: str = Query(default="all"),
    limit: int = Query(default=30, ge=2, le=100),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    payload = build_run_trend(
        db,
        workbench_id=workbench_id,
        dimension=dimension,
        days=days,
        probe_mode=probe_mode,
        limit=limit,
    )
    return RunTrendOut(**payload)


@router.get("/runs/live-probe/status", response_model=LiveProbeStatusOut)
def get_live_probe_status(user: AuthUser = Depends(current_user)):
    return LiveProbeStatusOut(**live_probe_status())


@router.post("/runs/live-probe", response_model=LiveProbeOut, status_code=201)
def create_live_probe_run(
    body: LiveProbeRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="run")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "monitor_write"
    )

    question = db.get(models.Question, body.question_id)
    if question is None or question.workbench_id != body.workbench_id:
        raise HTTPException(status_code=404, detail="question not found in workbench")

    self_brand = get_self_brand(db, body.workbench_id)
    if self_brand is None:
        raise HTTPException(status_code=422, detail="workbench has no self brand")

    version = _resolve_version(db, body.workbench_id, None)
    chunks = load_chunks(db, version.id)
    brand_aliases = get_brand_aliases(db, body.workbench_id)

    from ..schemas import EngineRequest

    try:
        adapter = DeepSeekWebProbeAdapter(
            body.engine,
            search_provider=body.search_provider,
        )
        used_provider = adapter._search_client.provider
        engine_result, snippets = adapter.probe(
            EngineRequest(
                question=question.text,
                engine_id=body.engine,
                terminal=body.terminal,
                sample_index=0,
                top_k=body.max_results,
                chunks=chunks,
                brand_aliases=brand_aliases,
            ),
            max_results=body.max_results,
        )
    except EngineError as exc:
        if exc.code == "CONFIG_MISSING":
            raise HTTPException(status_code=400, detail=exc.message) from exc
        if exc.code in ("INPUT_INVALID", "FORMAT"):
            raise HTTPException(status_code=422, detail=exc.message) from exc
        raise HTTPException(status_code=502, detail=exc.message) from exc

    now = datetime.now(timezone.utc)
    run = models.MonitoringRun(
        workbench_id=body.workbench_id,
        corpus_version_id=version.id,
        status="succeeded",
        total_samples=1,
        completed_samples=1,
        created_at=now,
        started_at=now,
        finished_at=now,
    )
    db.add(run)
    db.flush()

    snapshot = persist_engine_result(
        db,
        run_id=run.id,
        question_id=question.id,
        question_text=question.text,
        engine=body.engine,
        terminal=body.terminal,
        sample_index=0,
        result=engine_result,
        created_at=now,
    )
    compute_all_dimensions(
        db, run.id, self_brand.name, [body.engine], [body.terminal]
    )
    db.commit()

    rows = db.scalars(
        select(models.MetricResult).where(
            models.MetricResult.run_id == run.id,
            models.MetricResult.brand_name == self_brand.name,
            models.MetricResult.dimension == "all",
        )
    ).all()
    metrics = {
        row.metric_name: MetricOut(
            metric_name=row.metric_name,
            value=row.value,
            ci_low=row.ci_low,
            ci_high=row.ci_high,
            sample_count=row.sample_count,
        )
        for row in rows
    }
    annotate_audit(request, object_type="run", object_id=run.id)
    return LiveProbeOut(
        run_id=run.id,
        snapshot_id=snapshot.id,
        engine=body.engine,
        terminal=body.terminal,
        engine_model=engine_result.engine_model,
        search_provider=used_provider,
        answer=engine_result.answer,
        web_results=[
            WebSearchResultOut(
                title=item.title,
                url=item.url,
                domain=item.domain,
                snippet=item.snippet,
                site_name=item.site_name,
                published_at=item.published_at,
            )
            for item in snippets
        ],
        recommendations=engine_result.recommendations,
        citations=engine_result.citations,
        metrics=metrics,
    )


@router.post("/runs/live-probe/batch", response_model=RunCreateOut, status_code=202)
def create_live_probe_batch_run(
    body: LiveProbeBatchRequest,
    request: Request,
    response: Response,
    idempotency_header: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="run")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "monitor_write"
    )
    try:
        adapter = DeepSeekWebProbeAdapter(
            body.engine,
            search_provider=body.search_provider,
        )
    except EngineError as exc:
        if exc.code == "CONFIG_MISSING":
            raise HTTPException(status_code=400, detail=exc.message) from exc
        if exc.code in ("INPUT_INVALID", "FORMAT"):
            raise HTTPException(status_code=422, detail=exc.message) from exc
        raise HTTPException(status_code=502, detail=exc.message) from exc

    if not adapter._llm_api_key:
        raise HTTPException(status_code=400, detail="LLM_API_KEY is not configured")
    if not adapter._search_client._api_key:
        raise HTTPException(
            status_code=400,
            detail="WEB_SEARCH_API_KEY is not configured; refusing to fabricate public web search results",
        )

    idempotency_key = idempotency_header or body.idempotency_key
    job, _run, created = create_monitor_job(
        db,
        workbench_id=body.workbench_id,
        question_ids=body.question_ids,
        engines=[body.engine],
        terminals=list(body.terminals),
        samples=body.samples,
        max_attempts=2,
        idempotency_key=idempotency_key,
        extra_payload={
            "probe_mode": "live_web",
            "search_provider": adapter._search_client.provider,
            "max_results": body.max_results,
        },
    )
    if created:
        submit_job(job.id)
    else:
        response.status_code = 200
    annotate_audit(request, object_type="run", object_id=job.id)
    return RunCreateOut(
        job_id=job.id,
        run_id=job.id,
        status=job.status,
        total_samples=job.total,
        completed_samples=job.completed,
        failed_samples=job.failed,
        progress=job.progress,
    )


@router.get("/runs/{run_id}", response_model=RunDetailOut)
def get_run(
    run_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    run = get_run_or_404(db, run_id)
    ensure_resource_access(request, user, run.workbench_id, "read")
    _safe_mark_stale(db, run)
    return RunDetailOut(**build_run_detail(db, run))


@router.post("/runs/{run_id}/cancel", response_model=RunDetailOut)
def cancel_run(
    run_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    run = get_run_or_404(db, run_id)
    ensure_resource_access(request, user, run.workbench_id, "monitor_write")
    annotate_audit(request, object_type="run", object_id=run.id)
    job = _safe_mark_stale(db, run)
    if job is not None:
        cancel_job(db, job.id)
    elif run.status not in ("succeeded", "failed", "cancelled"):
        run.status = "cancelled"
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
    db.refresh(run)
    return RunDetailOut(**build_run_detail(db, run))


@router.get("/runs/{run_id}/snapshots", response_model=SnapshotListOut)
def get_run_snapshots(
    run_id: str,
    request: Request,
    engine: str | None = None,
    terminal: str | None = None,
    question_id: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    run = get_run_or_404(db, run_id)
    ensure_resource_access(request, user, run.workbench_id, "read")
    total, items = list_run_snapshots(
        db,
        run,
        engine=engine,
        terminal=terminal,
        question_id=question_id,
        limit=limit,
        offset=offset,
    )
    return SnapshotListOut(
        total=total,
        items=[SnapshotListItem(**item) for item in items],
    )


@router.get("/runs/{run_id}/metrics", response_model=RunMetricsOut)
def get_run_metrics(
    run_id: str,
    request: Request,
    dimension: str = "all",
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    run = get_run_or_404(db, run_id)
    ensure_resource_access(request, user, run.workbench_id, "read")
    try:
        parse_dimension(dimension)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    self_brand = get_self_brand(db, run.workbench_id)
    if self_brand is None:
        raise HTTPException(status_code=404, detail="self brand not found")

    rows = db.scalars(
        select(models.MetricResult).where(
            models.MetricResult.run_id == run.id,
            models.MetricResult.brand_name == self_brand.name,
            models.MetricResult.dimension == dimension,
        )
    ).all()
    metrics = {
        row.metric_name: MetricOut(
            metric_name=row.metric_name,
            value=row.value,
            ci_low=row.ci_low,
            ci_high=row.ci_high,
            sample_count=row.sample_count,
        )
        for row in rows
    }
    return RunMetricsOut(
        run_id=run.id,
        brand_name=self_brand.name,
        metrics=metrics,
    )


@router.get("/runs/{run_id}/funnel", response_model=RunFunnelOut)
def get_run_funnel(
    run_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    run = get_run_or_404(db, run_id)
    ensure_resource_access(request, user, run.workbench_id, "read")
    self_brand = get_self_brand(db, run.workbench_id)
    if self_brand is None:
        raise HTTPException(status_code=404, detail="self brand not found")
    aliases = list(self_brand.aliases or [])
    payload = compute_run_funnel(db, run.id, self_brand.name, aliases)
    return RunFunnelOut(**payload)


@router.post("/runs/manual-import", response_model=ManualImportOut, status_code=201)
def manual_import_run(
    body: ManualImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="run")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "monitor_write"
    )
    clean_answer = (body.answer or "").strip()
    if not clean_answer:
        raise HTTPException(status_code=422, detail="answer must not be empty")

    question = db.get(models.Question, body.question_id)
    if question is None or question.workbench_id != body.workbench_id:
        raise HTTPException(status_code=404, detail="question not found in workbench")

    self_brand = get_self_brand(db, body.workbench_id)
    if self_brand is None:
        raise HTTPException(status_code=422, detail="workbench has no self brand")

    version = _resolve_version(db, body.workbench_id, None)
    chunks = load_chunks(db, version.id)
    brand_aliases = get_brand_aliases(db, body.workbench_id)

    from ..schemas import EngineRequest

    adapter = ManualImportEngineAdapter(
        body.engine,
        raw_answer=clean_answer,
        provider_name=body.provider_name,
        raw_citations=[c.model_dump(exclude_none=True) for c in body.citations],
    )
    engine_result = adapter.generate(
        EngineRequest(
            question=question.text,
            engine_id=body.engine,
            terminal=body.terminal,
            sample_index=0,
            top_k=5,
            chunks=chunks,
            brand_aliases=brand_aliases,
        )
    )

    now = datetime.now(timezone.utc)
    run = models.MonitoringRun(
        workbench_id=body.workbench_id,
        corpus_version_id=version.id,
        status="succeeded",
        total_samples=1,
        completed_samples=1,
        created_at=now,
        started_at=now,
        finished_at=now,
    )
    db.add(run)
    db.flush()

    snapshot = persist_engine_result(
        db,
        run_id=run.id,
        question_id=question.id,
        question_text=question.text,
        engine=body.engine,
        terminal=body.terminal,
        sample_index=0,
        result=engine_result,
        created_at=now,
    )
    compute_all_dimensions(
        db, run.id, self_brand.name, [body.engine], [body.terminal]
    )
    db.commit()

    rows = db.scalars(
        select(models.MetricResult).where(
            models.MetricResult.run_id == run.id,
            models.MetricResult.brand_name == self_brand.name,
            models.MetricResult.dimension == "all",
        )
    ).all()
    metrics = {
        row.metric_name: MetricOut(
            metric_name=row.metric_name,
            value=row.value,
            ci_low=row.ci_low,
            ci_high=row.ci_high,
            sample_count=row.sample_count,
        )
        for row in rows
    }
    annotate_audit(request, object_type="run", object_id=run.id)
    return ManualImportOut(
        run_id=run.id,
        snapshot_id=snapshot.id,
        engine=body.engine,
        terminal=body.terminal,
        engine_model=engine_result.engine_model,
        recommendations=engine_result.recommendations,
        metrics=metrics,
    )