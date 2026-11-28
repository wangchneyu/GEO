import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jsonschema
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.main import app


def main() -> None:
    with TestClient(app) as client:
        run_response = client.post("/api/v1/skeleton/run")
        run_response.raise_for_status()
        run_data = run_response.json()
        snapshot_response = client.get(
            f"/api/v1/snapshots/{run_data['snapshot_id']}"
        )
        snapshot_response.raise_for_status()
        detail = snapshot_response.json()

    schema_path = (
        Path(__file__).resolve().parents[2]
        / "docs"
        / "contracts"
        / "03-snapshot.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    with SessionLocal() as db:
        row = db.get(models.Snapshot, run_data["snapshot_id"])
        raw = row.structured_output
        recommendations = db.scalars(
            select(models.Recommendation)
            .where(models.Recommendation.snapshot_id == row.id)
            .order_by(models.Recommendation.rank)
        ).all()
        citations = db.scalars(
            select(models.Citation).where(models.Citation.snapshot_id == row.id)
        ).all()
        traces = db.scalars(
            select(models.RetrievalTrace).where(
                models.RetrievalTrace.snapshot_id == row.id
            )
        ).all()

    jsonschema.validate(raw, schema)
    print("SNAPSHOT_SCHEMA_OK")

    assert [
        (item["brand"], item["rank"], item["cited"])
        for item in raw["recommendations"]
    ] == [(item.brand_name, item.rank, item.cited) for item in recommendations]
    assert sorted(item["chunk_id"] for item in raw["citations"]) == sorted(
        item.chunk_id for item in citations
    )
    assert sorted(item["chunk_id"] for item in raw["trace"]) == sorted(
        item.chunk_id for item in traces
    )
    assert raw["snapshot_id"] == row.id
    assert raw["run_id"] == row.run_id
    assert detail["id"] == row.id
    assert len(detail["citations"]) == len(citations)
    assert len(detail["trace"]) == len(traces)
    print("NORMALIZED_MATCH_OK")
    print(
        json.dumps(
            {
                "run_id": row.run_id,
                "snapshot_id": row.id,
                "recommendations": raw["recommendations"],
                "citation_count": len(citations),
                "trace_count": len(traces),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()