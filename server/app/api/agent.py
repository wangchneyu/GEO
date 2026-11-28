"""GEO Agent API：会话创建 / 列表 / 回放 / 确认（契约 02 §3C）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import (
    AgentMessageRequest,
    AgentSessionCreateRequest,
    AgentSessionListOut,
    AgentSessionOut,
    AgentSessionSummary,
)
from ..services.agent import (
    continue_agent_session,
    create_agent_session,
    get_session_for_user,
    list_agent_sessions,
    session_payload,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_workbench_access,
)
from ..services.monitoring import MonitoringError

router = APIRouter(prefix="/api/v1", tags=["agent"])


@router.post("/agent/sessions", response_model=AgentSessionOut, status_code=201)
def create_agent_session_endpoint(
    body: AgentSessionCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="agent_session")
    ensure_workbench_access(request, db, user, body.workbench_id, "read")
    try:
        session = create_agent_session(
            db,
            user=user,
            workbench_id=body.workbench_id,
            goal=body.goal,
            intent=body.intent,
            question_id=body.question_id,
            draft_id=body.draft_id,
            publication_id=body.publication_id,
            channel=body.channel,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(
        request, object_type="agent_session", object_id=session.id
    )
    return AgentSessionOut(**session_payload(db, session))


@router.get("/agent/sessions", response_model=AgentSessionListOut)
def list_agent_sessions_endpoint(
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
        total, items = list_agent_sessions(
            db,
            user=user,
            workbench_id=workbench_id,
            status=status,
            limit=limit,
            offset=offset,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return AgentSessionListOut(
        total=total,
        items=[AgentSessionSummary(**item) for item in items],
    )


@router.get("/agent/sessions/{session_id}", response_model=AgentSessionOut)
def get_agent_session_endpoint(
    session_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        session = get_session_for_user(db, session_id, user)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(
        request,
        workbench_id=session.workbench_id,
        object_type="agent_session",
        object_id=session.id,
    )
    return AgentSessionOut(**session_payload(db, session))


@router.post("/agent/sessions/{session_id}/messages", response_model=AgentSessionOut)
def agent_session_message_endpoint(
    session_id: str,
    body: AgentMessageRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        session = get_session_for_user(db, session_id, user)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(
        request,
        workbench_id=session.workbench_id,
        object_type="agent_session",
        object_id=session.id,
    )
    try:
        session = continue_agent_session(
            db,
            user=user,
            session_id=session_id,
            decision=body.decision,
            note=body.note,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return AgentSessionOut(**session_payload(db, session))