"""托管知识站 API（契约 02 §3A A4-exec：build / GET / export zip）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import HostedSiteOut
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_workbench_access,
)
from ..services.hosted_sites import (
    build_hosted_site,
    export_hosted_site,
    get_hosted_site,
)
from ..services.monitoring import MonitoringError

router = APIRouter(prefix="/api/v1", tags=["hosted-sites"])


@router.post(
    "/hosted-sites/{workbench_id}/build", response_model=HostedSiteOut
)
def build_hosted_site_endpoint(
    workbench_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="hosted_site", object_id=workbench_id)
    ensure_workbench_access(request, db, user, workbench_id, "publish")
    try:
        payload = build_hosted_site(db, workbench_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return HostedSiteOut(**payload)


@router.get("/hosted-sites/{workbench_id}", response_model=HostedSiteOut)
def get_hosted_site_endpoint(
    workbench_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        payload = get_hosted_site(db, workbench_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return HostedSiteOut(**payload)


@router.get("/hosted-sites/{workbench_id}/export", response_class=Response)
def export_hosted_site_endpoint(
    workbench_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(
        request, object_type="hosted_site_export", object_id=workbench_id
    )
    ensure_workbench_access(request, db, user, workbench_id, "publish")
    try:
        content, filename = export_hosted_site(db, workbench_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        },
    )