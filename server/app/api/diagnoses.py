"""诊断 API（契约 02 §3A：POST/GET /diagnoses、PATCH suggestion 状态）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import (
    DiagnosisCreateRequest,
    DiagnosisListOut,
    DiagnosisOut,
    DiagnosisSummary,
    DiagnosisSuggestionOut,
    SuggestionStatusUpdate,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_resource_access,
    ensure_workbench_access,
)
from ..services.diagnosis import (
    create_diagnosis,
    diagnosis_payload,
    get_diagnosis_or_404,
    list_diagnoses,
    update_suggestion_status,
)
from ..services.monitoring import MonitoringError
from ..services.retrofit import build_retrofit_package

router = APIRouter(prefix="/api/v1", tags=["diagnoses"])


@router.post("/diagnoses", response_model=DiagnosisOut, status_code=201)
def create_diagnosis_endpoint(
    body: DiagnosisCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="diagnosis")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "diagnosis_write"
    )
    try:
        payload = create_diagnosis(
            db,
            workbench_id=body.workbench_id,
            baseline_run_id=body.baseline_run_id,
            current_run_id=body.current_run_id,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(request, object_type="diagnosis", object_id=payload["diagnosis_id"])
    return DiagnosisOut(**payload)


@router.get("/diagnoses", response_model=DiagnosisListOut)
def list_diagnoses_endpoint(
    workbench_id: str,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        total, items = list_diagnoses(
            db, workbench_id=workbench_id, limit=limit, offset=offset
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DiagnosisListOut(
        total=total, items=[DiagnosisSummary(**item) for item in items]
    )


@router.get("/diagnoses/{diagnosis_id}", response_model=DiagnosisOut)
def get_diagnosis_endpoint(
    diagnosis_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        diagnosis = get_diagnosis_or_404(db, diagnosis_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, diagnosis.workbench_id, "read")
    return DiagnosisOut(**diagnosis_payload(db, diagnosis))


@router.patch(
    "/diagnoses/{diagnosis_id}/suggestions/{suggestion_id}",
    response_model=DiagnosisSuggestionOut,
)
def update_suggestion_endpoint(
    diagnosis_id: str,
    suggestion_id: str,
    body: SuggestionStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        diagnosis = get_diagnosis_or_404(db, diagnosis_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(
        request, user, diagnosis.workbench_id, "diagnosis_write"
    )
    annotate_audit(
        request, object_type="diagnosis_suggestion", object_id=suggestion_id
    )
    try:
        payload = update_suggestion_status(
            db,
            diagnosis_id=diagnosis_id,
            suggestion_id=suggestion_id,
            status=body.status,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DiagnosisSuggestionOut(**payload)


@router.get(
    "/diagnoses/{diagnosis_id}/retrofit-package", response_class=Response
)
def retrofit_package_endpoint(
    diagnosis_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        diagnosis = get_diagnosis_or_404(db, diagnosis_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, diagnosis.workbench_id, "publish")
    annotate_audit(
        request, object_type="retrofit_package", object_id=diagnosis_id
    )
    try:
        content, filename = build_retrofit_package(db, diagnosis_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        },
    )