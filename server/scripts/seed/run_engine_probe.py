"""引擎探针：在 demo-v2 语料上对 A/B/C/V 跑 A0 问题，打印真实排名、引用与 trace。

用法：
    D:/homework3/.venv/Scripts/python server/scripts/seed/run_engine_probe.py

输出全部来自实际计算：分数由 trace 四项特征按引擎权重复算；不硬编码任何排名。
同时对每个结果做 03-snapshot.schema.json 校验（jsonschema）。
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from jsonschema import Draft202012Validator
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal, init_db
from app.schemas import EngineRequest
from app.services.corpus import DEMO_QUESTION, load_chunks
from app.services.corpus.ingest import ingest_demo_site
from app.services.engine import (
    ENGINE_ROLES,
    ENGINE_WEIGHTS,
    TERMINAL_TOP_K,
    MockEngineAdapter,
)

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT_SCHEMA_PATH = ROOT / "docs" / "contracts" / "03-snapshot.schema.json"
ENGINES = ("engine_a", "engine_b", "engine_c", "engine_v")


def build_snapshot_document(
    result, question: str, terminal: str, sample_index: int = 0
) -> dict:
    """按 A0 skeleton 的方式把 EngineResult 组装成 snapshot.v1 文档。"""
    document = result.model_dump(mode="json")
    document.pop("engine_id", None)
    document.pop("structured_version", None)
    document.update(
        {
            "schema_version": result.structured_version,
            "snapshot_id": f"probe-{result.engine_id}-{terminal}-{sample_index}",
            "run_id": "probe-run",
            "question": question,
            "engine": result.engine_id,
            "terminal": terminal,
            "sample_index": sample_index,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return document


def validate_against_schema(document: dict, validator: Draft202012Validator) -> None:
    errors = sorted(validator.iter_errors(document), key=lambda item: list(item.path))
    if errors:
        details = "; ".join(error.message for error in errors)
        raise SystemExit(f"snapshot schema 校验失败：{details}")


def weighted_score(engine_id: str, item) -> float:
    weights = ENGINE_WEIGHTS[engine_id]
    return round(
        weights["authority"] * item.authority
        + weights["relevance"] * item.relevance
        + weights["freshness"] * item.freshness
        + weights["structure"] * item.structure,
        4,
    )


def contributions(engine_id: str, item) -> dict[str, float]:
    weights = ENGINE_WEIGHTS[engine_id]
    return {
        "authority": round(weights["authority"] * item.authority, 4),
        "relevance": round(weights["relevance"] * item.relevance, 4),
        "freshness": round(weights["freshness"] * item.freshness, 4),
        "structure": round(weights["structure"] * item.structure, 4),
    }


def ranking_signature(result) -> list[tuple[str, int]]:
    return [(item.brand, item.rank) for item in result.recommendations]


def citation_signature(result) -> list[str]:
    return [item.chunk_id for item in result.citations]


def main() -> None:
    init_db()
    schema = json.loads(SNAPSHOT_SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)

    with SessionLocal() as db:
        report = ingest_demo_site(db)
        version = db.get(models.CorpusVersion, report.version_id)
        if version is None:
            raise SystemExit("demo-v2 语料版本不存在")
        chunks = load_chunks(db, version.id)
        brands = db.scalars(
            select(models.Brand).where(
                models.Brand.workbench_id == report.workbench_id
            )
        ).all()
        brand_aliases = {brand.name: list(brand.aliases or []) for brand in brands}
        question_row = db.scalar(
            select(models.Question).where(
                models.Question.workbench_id == report.workbench_id,
                models.Question.text == DEMO_QUESTION,
            )
        )
        question = question_row.text if question_row else DEMO_QUESTION

        docs_total = db.scalar(
            select(func.count(models.Document.id)).where(
                models.Document.version_id == version.id
            )
        )
        chunks_total = db.scalar(
            select(func.count(models.Chunk.id))
            .join(models.Document, models.Chunk.document_id == models.Document.id)
            .where(models.Document.version_id == version.id)
        )
        embedding_dim = len(
            db.scalar(
                select(models.Chunk.embedding)
                .join(models.Document, models.Chunk.document_id == models.Document.id)
                .where(models.Document.version_id == version.id)
                .limit(1)
            )
            or []
        )

        print("=" * 78)
        print(
            f"语料版本 {version.name} | 文档 {docs_total} | 片段 {chunks_total} "
            f"| embedding_dim={embedding_dim} | 问题：{question}"
        )
        print("=" * 78)

        results = {}
        for engine_id in ENGINES:
            request = EngineRequest(
                question=question,
                engine_id=engine_id,
                terminal="web",
                sample_index=0,
                top_k=TERMINAL_TOP_K["web"],
                chunks=chunks,
                brand_aliases=brand_aliases,
            )
            result = MockEngineAdapter(engine_id).generate(request)
            results[engine_id] = result
            validate_against_schema(
                build_snapshot_document(result, question, "web"), validator
            )

            print(f"\n--- {engine_id}（{ENGINE_ROLES[engine_id]}）权重 {ENGINE_WEIGHTS[engine_id]}")
            if result.recommendations:
                for item in result.recommendations:
                    print(
                        f"  #{item.rank} {item.brand} cited={item.cited} "
                        f"sentiment={item.sentiment}"
                    )
            else:
                print("  （无品牌推荐）")
            print(f"  citations={len(result.citations)}")
            for citation in result.citations:
                print(f"    - {citation.document_title} | chunk={citation.chunk_id}")
            print("  trace top3：")
            for item in result.trace[:3]:
                print(
                    f"    score={weighted_score(engine_id, item):.4f} "
                    f"selected={item.selected} cited={item.cited} "
                    f"rel={item.relevance:.4f} auth={item.authority:.4f} "
                    f"fresh={item.freshness:.4f} struct={item.structure:.4f} "
                    f"| {item.document_title}"
                )
            print(f"  answer：{result.answer}")

        print("\n" + "=" * 78)
        print("A/B/C 差异（真实计算，签名来自 recommendations / citations）")
        print("=" * 78)
        differences = 0
        pairs = (("engine_a", "engine_b"), ("engine_a", "engine_c"), ("engine_b", "engine_c"))
        for left, right in pairs:
            left_rank = ranking_signature(results[left])
            right_rank = ranking_signature(results[right])
            rank_diff = left_rank != right_rank
            cite_diff = citation_signature(results[left]) != citation_signature(results[right])
            if rank_diff or cite_diff:
                differences += 1
            print(
                f"{left} vs {right}: ranking_diff={rank_diff} citation_diff={cite_diff}"
            )
            print(f"  {left:<9} ranking={left_rank}")
            print(f"  {right:<9} ranking={right_rank}")

        if differences == 0:
            raise SystemExit("A/B/C 结果完全一致，无法证明引擎差异（应检查语料与权重）")

        print("\n权重解释：同一片段在不同引擎下的加权贡献（由 trace 特征复算）")
        for engine_id in ("engine_a", "engine_b", "engine_c"):
            result = results[engine_id]
            print(f"  {engine_id}:")
            for brand in ("竞品A", "协研台"):
                aliases = brand_aliases.get(brand, [brand])
                mentions = [
                    item
                    for item in result.trace
                    if any(
                        alias.lower() in (item.chunk_text or "").lower()
                        for alias in aliases
                    )
                ]
                # 优先展示标题含品牌名的官方/自有片段，避免把第三方转述当作品牌官网。
                titled = [
                    item
                    for item in mentions
                    if brand in (item.document_title or "")
                ]
                hits = titled or mentions
                if not hits:
                    continue
                best = max(hits, key=lambda item: weighted_score(engine_id, item))
                parts = contributions(engine_id, best)
                detail = " + ".join(f"{name}={value:.4f}" for name, value in parts.items())
                print(
                    f"    {brand} 最佳片段 score={weighted_score(engine_id, best):.4f} "
                    f"selected={best.selected} = {detail} | {best.document_title}"
                )

        print("\n所有 engine 结果均通过 03-snapshot.schema.json 校验。")


if __name__ == "__main__":
    main()