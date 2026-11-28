"""品牌事实 API（契约 02 §3A：GET /brand-facts、POST /brand-facts/import）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import (
    BrandFactImportOut,
    BrandFactImportRequest,
    BrandFactListOut,
    BrandFactLlmExtractOut,
    BrandFactLlmExtractRequest,
    BrandFactOut,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_workbench_access,
)
from ..services.facts import extract_facts_with_llm, import_facts, list_facts
from ..services.monitoring import MonitoringError

router = APIRouter(prefix="/api/v1", tags=["brand-facts"])


@router.get("/brand-facts", response_model=BrandFactListOut)
def list_brand_facts(
    workbench_id: str,
    request: Request,
    status: str = "active",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        total, items = list_facts(
            db,
            workbench_id=workbench_id,
            status=status,
            limit=limit,
            offset=offset,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return BrandFactListOut(
        total=total, items=[BrandFactOut(**item) for item in items]
    )


@router.post("/brand-facts/import", response_model=BrandFactImportOut)
def import_brand_facts(
    body: BrandFactImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="brand_fact_import")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "diagnosis_write"
    )
    items = [item.model_dump() for item in body.items] if body.items else None
    try:
        result = import_facts(
            db,
            workbench_id=body.workbench_id,
            source=body.source,
            items=items,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return BrandFactImportOut(**result)


@router.post("/brand-facts/extract-llm", response_model=BrandFactLlmExtractOut)
def extract_brand_facts_llm(
    body: BrandFactLlmExtractRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="brand_fact_extract")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "diagnosis_write"
    )
    try:
        result = extract_facts_with_llm(
            db,
            workbench_id=body.workbench_id,
            max_chunks=body.max_chunks,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return BrandFactLlmExtractOut(**result)