"""发布 / 复测 / 对比 API（契约 02 §3A）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import (
    ComparisonOut,
    PublicationCreateRequest,
    PublicationListOut,
    PublicationOut,
    RetestOut,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_resource_access,
    ensure_workbench_access,
)
from ..services.jobs import submit_job
from ..services.monitoring import MonitoringError
from ..services.publications import (
    build_comparison,
    create_publication,
    get_publication_or_404,
    list_publications,
    publication_payload,
    retest_publication,
)

router = APIRouter(prefix="/api/v1", tags=["publications"])


@router.post("/publications", response_model=PublicationOut, status_code=201)
def create_publication_endpoint(
    body: PublicationCreateRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    annotate_audit(request, object_type="publication")
    ensure_workbench_access(request, db, user, body.workbench_id, "publish")
    try:
        publication, created = create_publication(
            db,
            workbench_id=body.workbench_id,
            draft_id=body.draft_id,
            channel=body.channel,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    annotate_audit(
        request, object_type="publication", object_id=publication.id
    )
    response.status_code = 201 if created else 200
    return PublicationOut(**publication_payload(publication))


@router.get("/publications", response_model=PublicationListOut)
def list_publications_endpoint(
    workbench_id: str,
    request: Request,
    draft_id: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(request, db, user, workbench_id, "read")
    try:
        result = list_publications(
            db,
            workbench_id=workbench_id,
            draft_id=draft_id,
            limit=limit,
            offset=offset,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return PublicationListOut(
        total=result["total"],
        items=[PublicationOut(**item) for item in result["items"]],
    )


@router.get("/publications/{publication_id}", response_model=PublicationOut)
def get_publication_endpoint(
    publication_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        publication = get_publication_or_404(db, publication_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, publication.workbench_id, "read")
    return PublicationOut(**publication_payload(publication))


@router.post("/publications/{publication_id}/retest", response_model=RetestOut)
def retest_publication_endpoint(
    publication_id: str,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        publication = get_publication_or_404(db, publication_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, publication.workbench_id, "publish")
    annotate_audit(request, object_type="publication", object_id=publication_id)
    try:
        run, job, created = retest_publication(db, publication_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if created:
        submit_job(job.id)
    response.status_code = 202 if created else 200
    return RetestOut(
        job_id=job.id,
        run_id=run.id,
        corpus_version_id=run.corpus_version_id,
    )


@router.get(
    "/publications/{publication_id}/comparison", response_model=ComparisonOut
)
def get_comparison_endpoint(
    publication_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    try:
        publication = get_publication_or_404(db, publication_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    ensure_resource_access(request, user, publication.workbench_id, "read")
    try:
        return build_comparison(db, publication_id)
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc