"""A6 验收/契约测试的共享工具（非生产代码，不会被 pytest 收集）。

内容分三类：
1. 契约 03 的 JSON Schema 校验器。
2. 设计文档 5.1 + 契约 01 §3 的**独立**指标重算（不读 metric_results）。
3. 可重复、不删除数据的测试数据构造器（唯一 workbench / run 名称）。

约束（见 docs/tasks/A6-qa.md §3）：
- 只追加测试数据，不清理数据库，不改 A0 baseline。
- 不调用网络；引擎/模型全部走本地 mock。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jsonschema
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models

REPO_ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_SCHEMA_PATH = (
    REPO_ROOT / "docs" / "contracts" / "03-snapshot.schema.json"
)

SELF_PREFIX = "QA本品"
COMPETITOR_PREFIX = "QA竞品"

METRIC_NAMES = ("visibility_score", "mention_rate", "top1_rate", "top3_rate")


# ---------------------------------------------------------------------------
# 1. 契约 03：快照 Schema
# ---------------------------------------------------------------------------


def load_snapshot_schema() -> dict:
    return json.loads(SNAPSHOT_SCHEMA_PATH.read_text(encoding="utf-8"))


def snapshot_validator() -> jsonschema.Draft202012Validator:
    schema = load_snapshot_schema()
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(
        schema, format_checker=jsonschema.FormatChecker()
    )


def validate_snapshot(document: dict) -> None:
    """校验失败时给出可定位到字段的断言信息。"""
    errors = sorted(
        snapshot_validator().iter_errors(document),
        key=lambda error: list(error.absolute_path),
    )
    assert not errors, (
        "快照不符合 docs/contracts/03-snapshot.schema.json：\n"
        + "\n".join(
            f"- {'/'.join(str(p) for p in error.absolute_path) or '<root>'}: "
            f"{error.message}"
            for error in errors
        )
    )


# ---------------------------------------------------------------------------
# 2. 独立指标重算（设计 5.1 / 契约 01 §2 metric_results）
# ---------------------------------------------------------------------------


def score_rank(rank: int, cited: bool) -> float:
    """设计文档 5.1：排第一且带引用 1.0；前三 0.6；第四及以后 0.3。

    rank<1 是非法数据，按未提及处理，避免静默落进 0.6 档。
    """
    if rank < 1:
        return 0.0
    if rank == 1 and cited:
        return 1.0
    if rank <= 3:
        return 0.6
    return 0.3


def best_self_recommendation(recommendations: list[dict], brand_name: str):
    """同一快照内同品牌多条记录时取最好（最小）rank（A6 指标规则）。"""
    mine = [
        item
        for item in recommendations
        if item["brand"] == brand_name and item["rank"] >= 1
    ]
    if not mine:
        return None
    return min(mine, key=lambda item: item["rank"])


def recompute_run_metrics(
    snapshot_payloads: list[dict], brand_name: str
) -> dict[str, float]:
    """只用快照 payload（GET /snapshots/{id} 的响应）重算，不看 metric_results。

    返回值为 0–100 的点估计，sample_count 为参与计算的快照数。
    """
    scores: list[float] = []
    mentions: list[float] = []
    top1: list[float] = []
    top3: list[float] = []

    for payload in snapshot_payloads:
        best = best_self_recommendation(
            payload.get("recommendations", []), brand_name
        )
        if best is None:
            scores.append(0.0)
            mentions.append(0.0)
            top1.append(0.0)
            top3.append(0.0)
            continue
        scores.append(score_rank(best["rank"], best["cited"]))
        mentions.append(1.0)
        top1.append(1.0 if best["rank"] == 1 else 0.0)
        top3.append(1.0 if best["rank"] <= 3 else 0.0)

    count = len(snapshot_payloads)

    def aggregate(values: list[float]) -> float:
        if not count:
            return 0.0
        return round(sum(values) / count * 100, 1)

    return {
        "visibility_score": aggregate(scores),
        "mention_rate": aggregate(mentions),
        "top1_rate": aggregate(top1),
        "top3_rate": aggregate(top3),
        "sample_count": count,
    }


# ---------------------------------------------------------------------------
# 3. 快照一致性断言（契约 01 §3.1 / §3.4）
# ---------------------------------------------------------------------------


def assert_snapshot_consistency(payload: dict) -> None:
    """引用/轨迹一致性 + 推荐唯一性，只用 API 返回的字段。"""
    trace = payload.get("trace", [])
    citations = payload.get("citations", [])
    recommendations = payload.get("recommendations", [])

    trace_cited = {item["chunk_id"] for item in trace if item["cited"]}
    citation_ids = {item["chunk_id"] for item in citations}

    # 契约 01 §3.4：citations[].chunk_id 必须出现在 trace 中且 cited=true
    assert citation_ids <= trace_cited, (
        "存在 citations 中的 chunk 未在 trace 标记 cited=true："
        f"{sorted(citation_ids - trace_cited)}"
    )
    # 契约 01 §3.4 反向：trace 中 cited=true 的 chunk 必须出现在 citations
    assert trace_cited <= citation_ids, (
        "存在 trace 标记 cited=true 的 chunk 未写入 citations："
        f"{sorted(trace_cited - citation_ids)}"
    )

    # 契约 01 §3.3：同快照内品牌唯一、rank 唯一且 >= 1
    ranks = [item["rank"] for item in recommendations]
    assert ranks == sorted(ranks), "recommendations 未按 rank 升序返回"
    assert all(rank >= 1 for rank in ranks), f"非法 rank：{ranks}"
    assert len(ranks) == len(set(ranks)), f"rank 重复：{ranks}"
    brands = [item["brand"] for item in recommendations]
    assert len(brands) == len(set(brands)), f"同快照品牌重复：{brands}"

    # trace 的评分字段必须在 0–1
    for item in trace:
        for field in ("relevance", "authority", "freshness", "structure"):
            assert 0.0 <= item[field] <= 1.0, f"trace.{field} 越界：{item}"


def assert_api_matches_structured(payload: dict, structured: dict) -> None:
    """契约 01 §3.1：API 投影必须与 structured_output 完全一致，不得新增/丢失事实。"""
    assert payload["snapshot_id"] == structured["snapshot_id"]
    for field in (
        "run_id",
        "question",
        "engine",
        "terminal",
        "sample_index",
        "answer",
        "engine_model",
    ):
        assert payload[field] == structured[field], f"字段不一致：{field}"

    assert payload["recommendations"] == structured["recommendations"]

    def citation_key(item: dict) -> tuple:
        return (item["document_id"], item["chunk_id"], item["quote"])

    assert sorted(map(citation_key, payload["citations"])) == sorted(
        map(citation_key, structured["citations"])
    )

    def trace_key(item: dict) -> tuple:
        return (
            item["chunk_id"],
            item["relevance"],
            item["authority"],
            item["freshness"],
            item["structure"],
            item["selected"],
            item["cited"],
        )

    assert sorted(map(trace_key, payload["trace"])) == sorted(
        map(trace_key, structured["trace"])
    )


# ---------------------------------------------------------------------------
# 4. 测试数据构造（唯一名称；只追加）
# ---------------------------------------------------------------------------


def unique_tag() -> str:
    return f"{datetime.now(timezone.utc):%m%d%H%M%S}-{uuid.uuid4().hex[:8]}"


@dataclass(frozen=True)
class QaFixture:
    tag: str
    workbench_id: str
    version_id: str
    question_id: str
    question_text: str
    self_brand: str | None
    competitor_brand: str
    brands: tuple[tuple[str, tuple[str, ...]], ...]
    # 按构造顺序排列的 (document_id, chunk_id)
    documents: tuple[tuple[str, str], ...]

    @property
    def chunk_ids(self) -> list[str]:
        return [chunk_id for _, chunk_id in self.documents]

    @property
    def document_ids(self) -> list[str]:
        return [document_id for document_id, _ in self.documents]


def create_qa_fixture(
    db: Session,
    *,
    prefix: str = "QA数据",
    brand_specs: list[tuple[str, list[str], bool]] | None = None,
    question_text: str | None = None,
    chunk_texts: list[str] | None = None,
    authority: float = 0.8,
    structure: float = 0.7,
    published_at: datetime | None = None,
) -> QaFixture:
    """建一个独立工作台：品牌 + 语料版本 + 文档/片段 + 问题。

    名称带唯一 tag，重复运行不会撞唯一约束；测试结束后数据保留。
    """
    tag = unique_tag()
    workbench = models.Workbench(name=f"{prefix}工作台-{tag}")
    db.add(workbench)
    db.flush()

    if brand_specs is None:
        self_name = f"{SELF_PREFIX}-{tag}"
        competitor_name = f"{COMPETITOR_PREFIX}-{tag}"
        brand_specs = [
            (self_name, [self_name], True),
            (competitor_name, [competitor_name], False),
        ]

    resolved_brands: list[tuple[str, tuple[str, ...], bool]] = []
    for name, aliases, is_self in brand_specs:
        resolved_name = name.format(tag=tag)
        resolved_aliases = [alias.format(tag=tag) for alias in aliases]
        db.add(
            models.Brand(
                workbench_id=workbench.id,
                name=resolved_name,
                aliases=resolved_aliases,
                is_self=is_self,
            )
        )
        resolved_brands.append((resolved_name, tuple(resolved_aliases), is_self))
    db.flush()

    self_brand = next(
        (name for name, _, is_self in resolved_brands if is_self), None
    )
    competitor_brand = next(
        (name for name, _, is_self in resolved_brands if not is_self),
        resolved_brands[-1][0],
    )

    version = models.CorpusVersion(
        workbench_id=workbench.id,
        name=f"qa-corpus-{tag}",
        reason="A6 契约/指标/对抗测试数据：只追加，不清理",
    )
    db.add(version)
    db.flush()

    if chunk_texts is None:
        chunk_texts = [
            f"{self_brand or SELF_PREFIX}：QA 构造的自家产品片段，支持课题任务分配与进度跟踪。",
            f"{competitor_brand}：QA 构造的竞品片段，支持文档协作与里程碑管理。",
        ]

    published = published_at or (datetime.now(timezone.utc) - timedelta(days=15))
    documents: list[tuple[str, str]] = []
    for index, text in enumerate(chunk_texts):
        document = models.Document(
            version_id=version.id,
            url=f"https://qa.local/{tag}/doc-{index}",
            title=f"QA 文档 {index}（{tag}）",
            source_type="owned" if index == 0 else "competitor",
            authority=authority,
            published_at=published,
            content=text,
        )
        db.add(document)
        db.flush()
        chunk = models.Chunk(
            document_id=document.id,
            text=text,
            position=0,
            structure=structure,
        )
        db.add(chunk)
        db.flush()
        documents.append((document.id, chunk.id))

    final_question = question_text or f"QA 问题（{tag}）：用什么工具管理课题组进度"
    question = models.Question(
        workbench_id=workbench.id,
        text=final_question,
        intent="场景词",
    )
    db.add(question)
    db.commit()

    return QaFixture(
        tag=tag,
        workbench_id=workbench.id,
        version_id=version.id,
        question_id=question.id,
        question_text=final_question,
        self_brand=self_brand,
        competitor_brand=competitor_brand,
        brands=tuple(
            (name, aliases) for name, aliases, _ in resolved_brands
        ),
        documents=tuple(documents),
    )


def create_snapshot(
    db: Session,
    fixture: QaFixture,
    *,
    run_id: str,
    recommendations: list[tuple[str, int, bool, str]],
    engine: str = "engine_a",
    terminal: str = "web",
    sample_index: int = 0,
    answer: str | None = None,
    engine_model: str = "mock-engine_a-v1",
    created_at: datetime | None = None,
) -> models.Snapshot:
    """写入一条完整、自洽的快照（snapshot + structured_output + 三张子表）。

    引用规则：被标记 cited 的品牌从自身片段取引用；没有任何 cited 品牌时
    citations 为空且 trace 全部 cited=false（契约 01 §3.4 允许空引用）。
    """
    created = created_at or datetime.now(timezone.utc)
    self_brand = fixture.self_brand
    cited_brands = [brand for brand, _, cited, _ in recommendations if cited]

    cite_index: int | None = None
    if cited_brands:
        if self_brand is not None and self_brand in cited_brands:
            cite_index = 0
        else:
            cite_index = 1 if len(fixture.documents) > 1 else 0

    if answer is None:
        if recommendations:
            order = "、".join(
                f"{brand}（第{rank}位）" for brand, rank, _, _ in recommendations
            )
            answer = f"QA 构造快照：推荐顺序为 {order}。"
        else:
            answer = "QA 构造快照：未推荐任何品牌。"

    snapshot = models.Snapshot(
        run_id=run_id,
        question_id=fixture.question_id,
        engine=engine,
        terminal=terminal,
        sample_index=sample_index,
        answer=answer,
        structured_output={},
        created_at=created,
    )
    db.add(snapshot)
    db.flush()

    citation_items = []
    if cite_index is not None:
        document_id, chunk_id = fixture.documents[cite_index]
        text = _chunk_text(db, chunk_id)
        citation_items.append(
            {
                "document_id": document_id,
                "chunk_id": chunk_id,
                "quote": text[:120],
                "document_title": f"QA 文档 {cite_index}（{fixture.tag}）",
                "document_url": f"https://qa.local/{fixture.tag}/doc-{cite_index}",
            }
        )
        db.add(
            models.Citation(
                snapshot_id=snapshot.id,
                document_id=document_id,
                chunk_id=chunk_id,
                quote=text[:120],
            )
        )

    trace_items = []
    for index, (document_id, chunk_id) in enumerate(fixture.documents):
        text = _chunk_text(db, chunk_id)
        is_cited = cite_index is not None and index == cite_index
        item = {
            "chunk_id": chunk_id,
            "relevance": round(0.6 - 0.1 * index, 4),
            "authority": 0.8,
            "freshness": 1.0,
            "structure": 0.7,
            "selected": True,
            "cited": is_cited,
            "chunk_text": text,
            "document_title": f"QA 文档 {index}（{fixture.tag}）",
            "document_url": f"https://qa.local/{fixture.tag}/doc-{index}",
        }
        trace_items.append(item)
        db.add(
            models.RetrievalTrace(
                snapshot_id=snapshot.id,
                chunk_id=chunk_id,
                relevance=item["relevance"],
                authority=item["authority"],
                freshness=item["freshness"],
                structure=item["structure"],
                selected=item["selected"],
                cited=item["cited"],
            )
        )

    recommendation_items = [
        {"brand": brand, "rank": rank, "cited": cited, "sentiment": sentiment}
        for brand, rank, cited, sentiment in recommendations
    ]
    for item in recommendation_items:
        db.add(
            models.Recommendation(
                snapshot_id=snapshot.id,
                brand_name=item["brand"],
                rank=item["rank"],
                cited=item["cited"],
                sentiment=item["sentiment"],
            )
        )

    snapshot.structured_output = {
        "schema_version": "snapshot.v1",
        "snapshot_id": snapshot.id,
        "run_id": run_id,
        "question": fixture.question_text,
        "engine": engine,
        "terminal": terminal,
        "sample_index": sample_index,
        "answer": answer,
        "recommendations": recommendation_items,
        "citations": citation_items,
        "trace": trace_items,
        "engine_model": engine_model,
        "created_at": created.isoformat(),
    }
    db.flush()
    return snapshot


def _chunk_text(db: Session, chunk_id: str) -> str:
    chunk = db.get(models.Chunk, chunk_id)
    assert chunk is not None, f"测试数据缺失 chunk：{chunk_id}"
    return chunk.text


def create_run(
    db: Session,
    fixture: QaFixture,
    snapshot_specs: list[dict],
    *,
    status: str = "succeeded",
    total_samples: int | None = None,
    finished: bool | None = None,
) -> tuple[models.MonitoringRun, list[models.Snapshot]]:
    """建一条 run 及若干快照。失败样本不写快照（契约 01 §3.5）。"""
    now = datetime.now(timezone.utc)
    run = models.MonitoringRun(
        workbench_id=fixture.workbench_id,
        corpus_version_id=fixture.version_id,
        status=status,
        total_samples=(
            len(snapshot_specs) if total_samples is None else total_samples
        ),
        completed_samples=len(snapshot_specs),
        created_at=now,
        started_at=now,
        finished_at=(
            now
            if (finished if finished is not None else status != "running")
            else None
        ),
    )
    db.add(run)
    db.flush()

    snapshots = [
        create_snapshot(db, fixture, run_id=run.id, **spec)
        for spec in snapshot_specs
    ]
    db.commit()
    return run, snapshots


def snapshot_ids_for_run(db: Session, run_id: str) -> list[str]:
    return list(
        db.scalars(
            select(models.Snapshot.id)
            .where(models.Snapshot.run_id == run_id)
            .order_by(
                models.Snapshot.engine,
                models.Snapshot.terminal,
                models.Snapshot.sample_index,
            )
        )
    )


def api_snapshot_payloads(client, db: Session, run_id: str) -> list[dict]:
    """DB 只用来取 run 下的快照 id；内容一律走 API（A4 可回溯：数字要能点到快照）。"""
    payloads = []
    for snapshot_id in snapshot_ids_for_run(db, run_id):
        response = client.get(f"/api/v1/snapshots/{snapshot_id}")
        assert response.status_code == 200, response.text
        payloads.append(response.json())
    return payloads


def engine_result_to_snapshot_document(
    result,
    *,
    question: str,
    terminal: str = "web",
    run_id: str = "qa-run",
    snapshot_id: str = "qa-snapshot",
    sample_index: int = 0,
    created_at: datetime | None = None,
) -> dict:
    """把 EngineResult 映射成契约 03 的快照文档（与 skeleton 服务的映射保持一致）。

    只用于校验引擎输出能否通过 Schema；不写库。
    """
    document = result.model_dump(mode="json")
    document.pop("engine_id", None)
    document.pop("structured_version", None)
    document.update(
        {
            "schema_version": "snapshot.v1",
            "snapshot_id": snapshot_id,
            "run_id": run_id,
            "question": question,
            "engine": result.engine_id,
            "terminal": terminal,
            "sample_index": sample_index,
            "created_at": (created_at or datetime.now(timezone.utc)).isoformat(),
        }
    )
    return document