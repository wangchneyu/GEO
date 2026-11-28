"""草稿 API（契约 02 §3A：/drafts 生成、查询、编辑、核验、重写）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import (
    DraftCreateRequest,
    DraftListOut,
    DraftOut,
    DraftPatchRequest,
    DraftRewriteRequest,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_resource_access,
    ensure_workbench_access,
)
from ..services.drafts import (
    create_draft,
    draft_payload,
    get_draft_or_404,
    list_drafts,
    rewrite_draft,
    update_draft,
    verify_draft,
)
from ..services.monitoring import MonitoringError

router = APIRouter(prefix="/api/v1", tags=["drafts"])


@router.post("/drafts", response_model=DraftOut, status_code=201)
def create_draft_endpoint(
    body: DraftCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="draft")
    ensure_workbench_access(request, db, user, body.workbench_id, "draft_write")
    try:
        payload = create_draft(
            db,
            workbench_id=body.workbench_id,
            question_id=body.question_id,
            diagnosis_id=body.diagnosis_id,
            draft_type=body.draft_type,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(request, object_type="draft", object_id=payload["draft_id"])
    return DraftOut(**payload)


@router.get("/drafts", response_model=DraftListOut)
def list_drafts_endpoint(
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
        total, items = list_drafts(
            db,
            workbench_id=workbench_id,
            status=status,
            limit=limit,
            offset=offset,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DraftListOut(total=total, items=[DraftOut(**item) for item in items])


@router.get("/drafts/{draft_id}", response_model=DraftOut)
def get_draft_endpoint(
    draft_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        draft = get_draft_or_404(db, draft_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, draft.workbench_id, "read")
    return DraftOut(**draft_payload(db, draft))


@router.patch("/drafts/{draft_id}", response_model=DraftOut)
def patch_draft_endpoint(
    draft_id: str,
    body: DraftPatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        draft = get_draft_or_404(db, draft_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, draft.workbench_id, "draft_write")
    annotate_audit(request, object_type="draft", object_id=draft_id)
    try:
        payload = update_draft(
            db,
            draft_id=draft_id,
            title=body.title,
            body_markdown=body.body_markdown,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DraftOut(**payload)


@router.post("/drafts/{draft_id}/verify", response_model=DraftOut)
def verify_draft_endpoint(
    draft_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        draft = get_draft_or_404(db, draft_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, draft.workbench_id, "draft_write")
    annotate_audit(request, object_type="draft", object_id=draft_id)
    try:
        payload = verify_draft(db, draft_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DraftOut(**payload)


@router.post("/drafts/{draft_id}/rewrite", response_model=DraftOut)
def rewrite_draft_endpoint(
    draft_id: str,
    body: DraftRewriteRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        draft = get_draft_or_404(db, draft_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, draft.workbench_id, "draft_write")
    annotate_audit(request, object_type="draft", object_id=draft_id)
    try:
        payload = rewrite_draft(
            db, draft_id=draft_id, instruction=body.instruction
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DraftOut(**payload)