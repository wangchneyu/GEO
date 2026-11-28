"""Job 读/取消/重试 API（契约 02 §3、契约 06 §6）。

不提供 `POST /jobs`：monitor_run 统一走 `POST /runs`，避免重复入口。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import JobOut
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_resource_access,
)
from ..services.jobs import submit_job
from ..services.monitoring import (
    build_job_detail,
    cancel_job,
    get_job_or_404,
    mark_stale_if_needed,
    retry_job,
)

router = APIRouter(prefix="/api/v1", tags=["jobs"])


def _job_response(db: Session, job) -> JobOut:
    return JobOut(**build_job_detail(db, job))


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    job = get_job_or_404(db, job_id)
    ensure_resource_access(request, user, job.workbench_id, "read")
    mark_stale_if_needed(db, job)
    return _job_response(db, job)


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job_endpoint(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    job = get_job_or_404(db, job_id)
    ensure_resource_access(request, user, job.workbench_id, "monitor_write")
    annotate_audit(request, object_type="job", object_id=job.id)
    mark_stale_if_needed(db, job)
    job = cancel_job(db, job.id)
    return _job_response(db, job)


@router.post("/jobs/{job_id}/retry", response_model=JobOut)
def retry_job_endpoint(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    job = get_job_or_404(db, job_id)
    ensure_resource_access(request, user, job.workbench_id, "monitor_write")
    annotate_audit(request, object_type="job", object_id=job.id)
    mark_stale_if_needed(db, job)
    job = retry_job(db, job.id)
    submit_job(job.id)
    return _job_response(db, job)