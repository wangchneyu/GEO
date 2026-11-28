"""V2 智能分析与持续监测 API（契约 02 §3E）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import (
    BenchmarkRunOut,
    BenchmarkRunRequest,
    CitationGapReportOut,
    CitationGapRequest,
    DriftCheckListOut,
    DriftCheckOut,
    DriftCheckRequest,
    DriftScheduleOut,
    DriftScheduleUpdate,
    EffectLibraryOut,
    HallucinationAlertOut,
    HallucinationCorrectionOut,
    HallucinationCorrectionRequest,
    HallucinationListOut,
    HallucinationPublishCorrectionOut,
    HallucinationPublishCorrectionRequest,
    HallucinationScanOut,
    HallucinationScanRequest,
    HallucinationStatusUpdate,
    SourceProfileOut,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_resource_access,
    ensure_workbench_access,
)
from ..services.intelligence import (
    analyze_citation_gaps,
    build_effect_library,
    build_source_profile,
    create_correction_draft_for_alert,
    get_drift_schedule,
    get_hallucination_or_404,
    list_drift_checks,
    list_hallucinations,
    publish_correction_to_trusted_channels,
    run_benchmark_and_check_drift,
    run_drift_check,
    scan_hallucinations,
    update_hallucination_status,
    upsert_drift_schedule,
)
from ..services.monitoring import MonitoringError

router = APIRouter(prefix="/api/v1", tags=["intelligence"])


@router.get("/intelligence/source-profile", response_model=SourceProfileOut)
def get_source_profile_endpoint(
    workbench_id: str,
    request: Request,
    run_id: str | None = None,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        payload = build_source_profile(
            db, workbench_id=workbench_id, run_id=run_id
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return SourceProfileOut(**payload)


@router.post("/intelligence/citation-gaps", response_model=CitationGapReportOut)
def analyze_citation_gaps_endpoint(
    body: CitationGapRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="citation_gap")
    ensure_workbench_access(request, db, user, body.workbench_id, "diagnosis_read")
    try:
        payload = analyze_citation_gaps(
            db,
            workbench_id=body.workbench_id,
            run_id=body.run_id,
            question_id=body.question_id,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(request, object_type="citation_gap", object_id=payload["run_id"])
    return CitationGapReportOut(**payload)


@router.post("/intelligence/hallucinations/scan", response_model=HallucinationScanOut)
def scan_hallucinations_endpoint(
    body: HallucinationScanRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="hallucination_alert")
    ensure_workbench_access(request, db, user, body.workbench_id, "diagnosis_write")
    try:
        payload = scan_hallucinations(
            db, workbench_id=body.workbench_id, run_id=body.run_id
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(
        request, object_type="hallucination_alert", object_id=payload["run_id"]
    )
    return HallucinationScanOut(**payload)


@router.get("/intelligence/hallucinations", response_model=HallucinationListOut)
def list_hallucinations_endpoint(
    workbench_id: str,
    request: Request,
    status: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        total, items = list_hallucinations(
            db,
            workbench_id=workbench_id,
            status=status,
            limit=limit,
            offset=offset,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return HallucinationListOut(
        total=total, items=[HallucinationAlertOut(**item) for item in items]
    )


@router.patch(
    "/intelligence/hallucinations/{alert_id}",
    response_model=HallucinationAlertOut,
)
def update_hallucination_endpoint(
    alert_id: str,
    body: HallucinationStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        alert = get_hallucination_or_404(db, alert_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, alert.workbench_id, "diagnosis_write")
    annotate_audit(request, object_type="hallucination_alert", object_id=alert.id)
    try:
        payload = update_hallucination_status(
            db, alert_id=alert_id, status=body.status
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return HallucinationAlertOut(**payload)


@router.post(
    "/intelligence/hallucinations/{alert_id}/correct-draft",
    response_model=HallucinationCorrectionOut,
    status_code=201,
)
def correct_hallucination_endpoint(
    alert_id: str,
    body: HallucinationCorrectionRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        alert = get_hallucination_or_404(db, alert_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, alert.workbench_id, "draft_write")
    annotate_audit(request, object_type="hallucination_alert", object_id=alert.id)
    try:
        alert_out, draft_out = create_correction_draft_for_alert(
            db, alert_id=alert_id, channel=body.channel
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return HallucinationCorrectionOut(alert=alert_out, draft=draft_out)


@router.post(
    "/intelligence/drift/check",
    response_model=DriftCheckOut,
    status_code=201,
)
def run_drift_check_endpoint(
    body: DriftCheckRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="drift_check")
    ensure_workbench_access(request, db, user, body.workbench_id, "monitor_write")
    try:
        payload = run_drift_check(
            db,
            workbench_id=body.workbench_id,
            baseline_run_id=body.baseline_run_id,
            current_run_id=body.current_run_id,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(request, object_type="drift_check", object_id=payload["check_id"])
    return DriftCheckOut(**payload)


@router.get("/intelligence/drift", response_model=DriftCheckListOut)
def list_drift_checks_endpoint(
    workbench_id: str,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        total, items = list_drift_checks(
            db, workbench_id=workbench_id, limit=limit, offset=offset
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DriftCheckListOut(
        total=total, items=[DriftCheckOut(**item) for item in items]
    )


@router.get("/intelligence/effect-library", response_model=EffectLibraryOut)
def effect_library_endpoint(
    workbench_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        payload = build_effect_library(db, workbench_id=workbench_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return EffectLibraryOut(**payload)


@router.post(
    "/intelligence/hallucinations/{alert_id}/publish-correction",
    response_model=HallucinationPublishCorrectionOut,
    status_code=201,
)
def publish_hallucination_correction_endpoint(
    alert_id: str,
    body: HallucinationPublishCorrectionRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        alert = get_hallucination_or_404(db, alert_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, alert.workbench_id, "publish")
    annotate_audit(
        request, object_type="hallucination_alert", object_id=alert.id
    )
    try:
        payload = publish_correction_to_trusted_channels(
            db,
            alert_id=alert_id,
            channels=body.channels,
            top_n=body.top_n,
            regenerate=body.regenerate,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return HallucinationPublishCorrectionOut(**payload)


@router.get("/intelligence/drift/schedule", response_model=DriftScheduleOut)
def get_drift_schedule_endpoint(
    workbench_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        payload = get_drift_schedule(db, workbench_id=workbench_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DriftScheduleOut(**payload)


@router.put("/intelligence/drift/schedule", response_model=DriftScheduleOut)
def update_drift_schedule_endpoint(
    body: DriftScheduleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, body.workbench_id, "monitor_write")
    annotate_audit(
        request, object_type="benchmark_schedule", object_id=body.workbench_id
    )
    try:
        payload = upsert_drift_schedule(
            db,
            workbench_id=body.workbench_id,
            enabled=body.enabled,
            interval_hours=body.interval_hours,
            engines=body.engines,
            terminals=body.terminals,
            samples=body.samples,
            probe_mode=body.probe_mode,
            search_provider=body.search_provider,
            max_results=body.max_results,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DriftScheduleOut(**payload)


@router.post(
    "/intelligence/drift/benchmark-run",
    response_model=BenchmarkRunOut,
    status_code=201,
)
def run_benchmark_drift_endpoint(
    body: BenchmarkRunRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, body.workbench_id, "monitor_write")
    annotate_audit(
        request, object_type="benchmark_run", object_id=body.workbench_id
    )
    try:
        payload = run_benchmark_and_check_drift(
            db,
            workbench_id=body.workbench_id,
            engines=body.engines,
            terminals=body.terminals,
            samples=body.samples,
            probe_mode=body.probe_mode,
            search_provider=body.search_provider,
            max_results=body.max_results,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return BenchmarkRunOut(**payload)
