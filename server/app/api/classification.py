"""A1 自动归类与 A1-1 类目排行榜 API（契约 02 §3D）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import (
    CategoryLeaderboardOut,
    CorpusUrlIngestOut,
    CorpusUrlIngestRequest,
    SiteClassificationOut,
    SiteClassificationRequest,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_workbench_access,
)
from ..services.classification import (
    _resolve_demo_or_given_workbench,
    build_category_leaderboard,
    classify_site,
)
from ..services.corpus.web_ingest import ingest_corpus_items
from ..services.monitoring import MonitoringError

router = APIRouter(prefix="/api/v1", tags=["classification"])


@router.post("/corpus/classify", response_model=SiteClassificationOut)
def classify_site_endpoint(
    body: SiteClassificationRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    wb = _resolve_demo_or_given_workbench(db, body.workbench_id)
    ensure_workbench_access(request, db, user, wb.id, "read")
    annotate_audit(request, workbench_id=wb.id, object_type="classification")
    overrides = (
        body.overrides.model_dump(exclude_none=True)
        if body.overrides is not None
        else None
    )
    payload = classify_site(
        db,
        url=body.url,
        workbench_id=wb.id,
        overrides=overrides,
    )
    return SiteClassificationOut(**payload)


@router.get("/categories/leaderboard", response_model=CategoryLeaderboardOut)
def category_leaderboard_endpoint(
    request: Request,
    category: str | None = None,
    workbench_id: str | None = None,
    run_id: str | None = None,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    wb = _resolve_demo_or_given_workbench(db, workbench_id)
    ensure_workbench_access(request, db, user, wb.id, "read")
    payload = build_category_leaderboard(
        db,
        category=category,
        workbench_id=wb.id,
        run_id=run_id,
    )
    return CategoryLeaderboardOut(**payload)


@router.post(
    "/corpus/ingest-urls",
    response_model=CorpusUrlIngestOut,
    status_code=201,
)
def ingest_corpus_urls_endpoint(
    body: CorpusUrlIngestRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    ensure_workbench_access(
        request, db, user, body.workbench_id, "diagnosis_write"
    )
    annotate_audit(
        request,
        workbench_id=body.workbench_id,
        object_type="corpus_version",
    )
    try:
        result = ingest_corpus_items(
            db,
            workbench_id=body.workbench_id,
            items=[item.model_dump() for item in body.items],
            version_name=body.version_name,
            reason=body.reason,
        )
    except MonitoringError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return CorpusUrlIngestOut(**result)
