"""构建 demo-v2 演示语料（幂等）。

用法：
    D:/homework3/.venv/Scripts/python server/scripts/seed/ingest_demo_site.py

重复运行不会重复插入文档/片段；仅当 data/demo_site 下源文件内容或元数据变化时，
重建对应文档的片段。baseline 语料与 A0 走查不受影响。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.db import SessionLocal, init_db
from app.services.corpus.ingest import ingest_demo_site


def main() -> None:
    init_db()
    with SessionLocal() as db:
        report = ingest_demo_site(db)
        payload = report.to_dict()
        documents = payload.pop("documents")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print("\n文档清单：")
        for doc in documents:
            print(
                f"- [{doc['source_type']:<11}] authority={doc['authority']:<4} "
                f"published={doc['published_at']}  {doc['title']}"
            )
        print(
            f"\n合计 documents={report.documents_total} chunks={report.chunks_total} "
            f"embedding_dim={report.embedding_dim} model={report.embedding_model}"
        )


if __name__ == "__main__":
    main()