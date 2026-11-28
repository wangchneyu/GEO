"""归因 API（契约 02 §3A：GET /attribution?run_id=）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..schemas import AttributionOut
from ..services.auth import AuthUser, current_user, ensure_resource_access
from ..services.monitoring import MonitoringError
from ..services.publications import build_attribution

router = APIRouter(prefix="/api/v1", tags=["attribution"])


@router.get("/attribution", response_model=AttributionOut)
def get_attribution_endpoint(
    run_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    run = db.get(models.MonitoringRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    ensure_resource_access(request, user, run.workbench_id, "read")
    try:
        return build_attribution(db, run_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc