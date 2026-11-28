import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal, init_db
from app.services.skeleton import run_walking_skeleton


def main() -> None:
    init_db()
    with SessionLocal() as db:
        out = run_walking_skeleton(db)
        metrics = {
            name: metric.model_dump() for name, metric in out["metrics"].items()
        }
        print(
            json.dumps(
                {
                    "run_id": out["run_id"],
                    "snapshot_id": out["snapshot_id"],
                    "metrics": metrics,
                },
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()