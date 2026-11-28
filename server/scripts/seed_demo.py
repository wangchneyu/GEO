import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal, init_db
from app.services.corpus import ensure_demo_seed


def main() -> None:
    init_db()
    with SessionLocal() as db:
        ctx = ensure_demo_seed(db)
        print(f"workbench_id={ctx.workbench_id}")
        print(f"version_id={ctx.version_id}")
        print(f"question_id={ctx.question_id}")
        print(f"question={ctx.question_text}")
        print(f"self_brand={ctx.self_brand_name}")
        print(f"brand_aliases={ctx.brand_aliases}")


if __name__ == "__main__":
    main()