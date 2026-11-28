"""问题集 API（契约 02 §3）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import (
    QuestionBenchmarkUpdate,
    QuestionCreate,
    QuestionImportOut,
    QuestionImportRequest,
    QuestionListOut,
    QuestionOut,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_resource_access,
    ensure_workbench_access,
)
from ..services.monitoring import (
    MonitoringError,
    create_question,
    get_question_or_404,
    import_questions,
    list_questions,
    question_payload,
    set_question_benchmark,
)

router = APIRouter(prefix="/api/v1", tags=["questions"])


@router.get("/questions", response_model=QuestionListOut)
def list_questions_endpoint(
    workbench_id: str,
    request: Request,
    intent: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    total, items = list_questions(
        db,
        workbench_id=workbench_id,
        intent=intent,
        limit=limit,
        offset=offset,
    )
    return QuestionListOut(
        total=total,
        items=[QuestionOut(**question_payload(question)) for question in items],
    )


@router.post("/questions", response_model=QuestionOut, status_code=201)
def create_question_endpoint(
    body: QuestionCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="question")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "questions_write"
    )
    question = create_question(
        db,
        workbench_id=body.workbench_id,
        text=body.text,
        intent=body.intent,
    )
    annotate_audit(request, object_type="question", object_id=question.id)
    return QuestionOut(**question_payload(question))


@router.post("/questions/import", response_model=QuestionImportOut)
def import_questions_endpoint(
    body: QuestionImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="question_import")
    ensure_workbench_access(
        request, db, user, body.workbench_id, "questions_write"
    )
    result = import_questions(
        db,
        workbench_id=body.workbench_id,
        items=[item.model_dump() for item in body.questions],
    )
    annotate_audit(request, object_type="question")
    return QuestionImportOut(**result)


@router.patch("/questions/{question_id}/benchmark", response_model=QuestionOut)
def update_question_benchmark_endpoint(
    question_id: str,
    body: QuestionBenchmarkUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        question = get_question_or_404(db, question_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, question.workbench_id, "questions_write")
    annotate_audit(request, object_type="question", object_id=question.id)
    updated = set_question_benchmark(
        db, question_id=question_id, is_benchmark=body.is_benchmark
    )
    return QuestionOut(**question_payload(updated))