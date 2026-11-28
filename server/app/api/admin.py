"""A5 审计查询 API（契约 02 §3B：GET /admin/audit）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..schemas import AuditListOut, AuditLogOut
from ..services.auth import AuthUser, current_user

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


def _authorize(db: Session, user: AuthUser, workbench_id: str | None) -> None:
    if user.is_system_admin:
        if workbench_id is not None and db.get(models.Workbench, workbench_id) is None:
            raise HTTPException(status_code=404, detail="workbench not found")
        return
    if not workbench_id:
        raise HTTPException(
            status_code=403, detail="forbidden: workbench_id required"
        )
    workbench = db.get(models.Workbench, workbench_id)
    if workbench is None:
        raise HTTPException(status_code=404, detail="workbench not found")
    member = user.membership(workbench_id)
    if member is None:
        raise HTTPException(
            status_code=403, detail="forbidden: not a workbench member"
        )
    if member.role != "admin":
        raise HTTPException(
            status_code=403, detail="forbidden: workbench admin only"
        )


@router.get("/audit", response_model=AuditListOut)
def list_audit(
    workbench_id: str | None = None,
    actor_user_id: str | None = None,
    action: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    _authorize(db, user, workbench_id)

    filters = []
    if workbench_id is not None:
        filters.append(models.AuditLog.workbench_id == workbench_id)
    if actor_user_id is not None:
        filters.append(models.AuditLog.actor_user_id == actor_user_id)
    if action is not None:
        filters.append(models.AuditLog.action == action)

    total = int(
        db.scalar(select(func.count()).select_from(models.AuditLog).where(*filters))
        or 0
    )
    rows = db.execute(
        select(models.AuditLog, models.User.email)
        .outerjoin(models.User, models.User.id == models.AuditLog.actor_user_id)
        .where(*filters)
        .order_by(models.AuditLog.created_at.desc(), models.AuditLog.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    items = [
        AuditLogOut(
            audit_id=row.id,
            workbench_id=row.workbench_id,
            actor_user_id=row.actor_user_id,
            actor_email=email,
            action=row.action,
            object_type=row.object_type,
            object_id=row.object_id,
            result=row.result,
            detail=row.detail,
            ip=row.ip,
            created_at=row.created_at,
        )
        for row, email in rows
    ]
    return AuditListOut(total=total, items=items)