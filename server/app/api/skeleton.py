from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..schemas import (
    CitationItem,
    RecommendationItem,
    SkeletonRunOut,
    SnapshotDetailOut,
    TraceItem,
)
from ..services.auth import (
    AuthUser,
    annotate_audit,
    current_user,
    ensure_resource_access,
    ensure_workbench_access,
)
from ..services.corpus import DEMO_WORKBENCH
from ..services.skeleton import run_walking_skeleton

router = APIRouter(prefix="/api/v1", tags=["skeleton"])


@router.post("/skeleton/run", response_model=SkeletonRunOut)
def skeleton_run(
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    workbench = db.scalar(
        select(models.Workbench).where(models.Workbench.name == DEMO_WORKBENCH)
    )
    if workbench is None:
        if not user.is_system_admin:
            raise HTTPException(status_code=403, detail="forbidden: demo workbench missing")
    else:
        ensure_workbench_access(
            request, db, user, workbench.id, "monitor_write"
        )
    result = run_walking_skeleton(db)
    annotate_audit(request, object_type="run", object_id=result["run_id"])
    return result


@router.get("/snapshots/{snapshot_id}", response_model=SnapshotDetailOut)
def get_snapshot(
    snapshot_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    snapshot = db.get(models.Snapshot, snapshot_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="snapshot not found")

    question = db.get(models.Question, snapshot.question_id)
    if question is not None:
        ensure_resource_access(request, user, question.workbench_id, "read")
    recommendations = db.scalars(
        select(models.Recommendation)
        .where(
            models.Recommendation.snapshot_id == snapshot.id,
            models.Recommendation.rank >= 1,
        )
        .order_by(models.Recommendation.rank)
    ).all()
    citations = [
        citation
        for citation in db.scalars(
            select(models.Citation).where(
                models.Citation.snapshot_id == snapshot.id
            )
        ).all()
        if (citation.quote or "").strip()
    ]
    traces = db.scalars(
        select(models.RetrievalTrace)
        .where(models.RetrievalTrace.snapshot_id == snapshot.id)
        .order_by(
            models.RetrievalTrace.selected.desc(),
            models.RetrievalTrace.relevance.desc(),
        )
    ).all()

    citation_items = []
    for citation in citations:
        document = db.get(models.Document, citation.document_id)
        citation_items.append(
            CitationItem(
                document_id=citation.document_id,
                chunk_id=citation.chunk_id,
                quote=citation.quote,
                document_title=document.title if document else None,
                document_url=document.url if document else None,
            )
        )

    trace_items = []
    for item in traces:
        chunk = db.get(models.Chunk, item.chunk_id)
        document = db.get(models.Document, chunk.document_id) if chunk else None
        trace_items.append(
            TraceItem(
                chunk_id=item.chunk_id,
                relevance=item.relevance,
                authority=item.authority,
                freshness=item.freshness,
                structure=item.structure,
                selected=item.selected,
                cited=item.cited,
                chunk_text=chunk.text if chunk else None,
                document_title=document.title if document else None,
                document_url=document.url if document else None,
            )
        )

    return SnapshotDetailOut(
        schema_version="snapshot.v1",
        snapshot_id=snapshot.id,
        run_id=snapshot.run_id,
        question=question.text if question else "",
        engine=snapshot.engine,
        terminal=snapshot.terminal,
        sample_index=snapshot.sample_index,
        answer=snapshot.answer,
        recommendations=[
            RecommendationItem(
                brand=item.brand_name,
                rank=item.rank,
                cited=item.cited,
                sentiment=item.sentiment,
            )
            for item in recommendations
        ],
        citations=citation_items,
        trace=trace_items,
        engine_model=(snapshot.structured_output or {}).get(
            "engine_model", "unknown"
        ),
        created_at=snapshot.created_at,
    )
