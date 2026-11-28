from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from .. import models
from ..schemas import EngineRequest
from .corpus import ensure_demo_seed, load_chunks
from .engine.mock_engine import MockEngineAdapter
from .metrics import compute_run_metrics


def run_walking_skeleton(db: Session) -> dict:
    ctx = ensure_demo_seed(db)
    now = datetime.now(timezone.utc)

    run = models.MonitoringRun(
        workbench_id=ctx.workbench_id,
        corpus_version_id=ctx.version_id,
        status="running",
        total_samples=1,
        completed_samples=0,
        created_at=now,
        started_at=now,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    run_id = run.id

    try:
        request = EngineRequest(
            question=ctx.question_text,
            engine_id="engine_a",
            terminal="web",
            sample_index=0,
            top_k=5,
            chunks=load_chunks(db, ctx.version_id),
            brand_aliases=ctx.brand_aliases,
        )
        result = MockEngineAdapter("engine_a").generate(request)

        snapshot = models.Snapshot(
            run_id=run_id,
            question_id=ctx.question_id,
            engine="engine_a",
            terminal="web",
            sample_index=0,
            answer=result.answer,
            structured_output={},
            created_at=now,
        )
        db.add(snapshot)
        db.flush()

        structured = result.model_dump(mode="json")
        structured.update(
            {
                "schema_version": result.structured_version,
                "snapshot_id": snapshot.id,
                "run_id": run_id,
                "question": ctx.question_text,
                "engine": result.engine_id,
                "terminal": request.terminal,
                "sample_index": request.sample_index,
                "created_at": now.isoformat(),
            }
        )
        structured.pop("engine_id", None)
        structured.pop("structured_version", None)
        snapshot.structured_output = structured

        for rec in result.recommendations:
            db.add(
                models.Recommendation(
                    snapshot_id=snapshot.id,
                    brand_name=rec.brand,
                    rank=rec.rank,
                    cited=rec.cited,
                    sentiment=rec.sentiment,
                )
            )
        for citation in result.citations:
            db.add(
                models.Citation(
                    snapshot_id=snapshot.id,
                    document_id=citation.document_id,
                    chunk_id=citation.chunk_id,
                    quote=citation.quote,
                )
            )
        for item in result.trace:
            db.add(
                models.RetrievalTrace(
                    snapshot_id=snapshot.id,
                    chunk_id=item.chunk_id,
                    relevance=item.relevance,
                    authority=item.authority,
                    freshness=item.freshness,
                    structure=item.structure,
                    selected=item.selected,
                    cited=item.cited,
                )
            )

        run = db.get(models.MonitoringRun, run_id)
        run.status = "succeeded"
        run.completed_samples = 1
        run.finished_at = datetime.now(timezone.utc)
        db.commit()

        metrics = compute_run_metrics(db, run_id, ctx.self_brand_name)
        db.commit()

        return {
            "run_id": run_id,
            "snapshot_id": snapshot.id,
            "metrics": metrics,
        }
    except Exception as exc:
        db.rollback()
        failed = db.get(models.MonitoringRun, run_id)
        if failed is not None:
            failed.status = "failed"
            failed.error = str(exc)[:500]
            failed.finished_at = datetime.now(timezone.utc)
            db.commit()
        raise