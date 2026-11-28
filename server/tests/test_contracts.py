"""契约测试：快照 Schema / 规范化子表 / KPI 可重算 / 404 / 引用一致性。

对应 docs/tasks/A6-qa.md §4.2，锚点：
- 契约 01 §3（不变量）、契约 02 §2（A0 端点）、契约 03（03-snapshot.schema.json）。
- 设计文档 14.3 A4「看板上任一数字可点到对应快照；人工按快照重算，结果与看板一致」。

所有断言只读生产代码，测试数据一律新建（唯一 workbench/run 名），不删除、不改 A0 baseline。
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.main import app
from app.services.metrics import compute_run_metrics

from geo_qa import (
    METRIC_NAMES,
    api_snapshot_payloads,
    assert_api_matches_structured,
    assert_snapshot_consistency,
    create_qa_fixture,
    create_run,
    load_snapshot_schema,
    recompute_run_metrics,
    unique_tag,
    validate_snapshot,
)


def _skeleton_run(client: TestClient) -> dict:
    response = client.post("/api/v1/skeleton/run")
    assert response.status_code == 200, response.text
    return response.json()


def _skeleton_snapshot_ids(db, run_id: str) -> list[str]:
    return list(
        db.scalars(
            select(models.Snapshot.id).where(models.Snapshot.run_id == run_id)
        )
    )


# ---------------------------------------------------------------------------
# 契约 03：快照 JSON Schema
# ---------------------------------------------------------------------------


def test_snapshot_structured_output_matches_json_schema():
    """A2/A4 · 契约 03：structured_output 是快照事实源，必须逐字段通过 Schema。"""
    with TestClient(app) as client:
        run = _skeleton_run(client)

    with SessionLocal() as db:
        snapshot = db.get(models.Snapshot, run["snapshot_id"])
        assert snapshot is not None
        validate_snapshot(snapshot.structured_output)
        structured = snapshot.structured_output

        assert structured["snapshot_id"] == snapshot.id
        assert structured["run_id"] == snapshot.run_id
        assert structured["engine"] == snapshot.engine
        assert structured["terminal"] == snapshot.terminal
        assert structured["sample_index"] == snapshot.sample_index
        assert structured["answer"] == snapshot.answer

        question = db.get(models.Question, snapshot.question_id)
        assert question is not None
        assert structured["question"] == question.text


def test_normalized_children_match_structured_output():
    """契约 01 §3.1：recommendations/citations/retrieval_traces 是 structured_output 的投影。"""
    with TestClient(app) as client:
        run = _skeleton_run(client)

    with SessionLocal() as db:
        snapshot = db.get(models.Snapshot, run["snapshot_id"])
        structured = snapshot.structured_output

        recommendations = db.scalars(
            select(models.Recommendation)
            .where(models.Recommendation.snapshot_id == snapshot.id)
            .order_by(models.Recommendation.rank)
        ).all()
        assert [
            (item.brand_name, item.rank, item.cited, item.sentiment)
            for item in recommendations
        ] == [
            (item["brand"], item["rank"], item["cited"], item["sentiment"])
            for item in structured["recommendations"]
        ], "recommendations 子表与 structured_output 不一致"

        citations = db.scalars(
            select(models.Citation).where(
                models.Citation.snapshot_id == snapshot.id
            )
        ).all()
        assert sorted(
            (item.document_id, item.chunk_id, item.quote) for item in citations
        ) == sorted(
            (item["document_id"], item["chunk_id"], item["quote"])
            for item in structured["citations"]
        ), "citations 子表与 structured_output 不一致"

        traces = db.scalars(
            select(models.RetrievalTrace).where(
                models.RetrievalTrace.snapshot_id == snapshot.id
            )
        ).all()
        assert sorted(item.chunk_id for item in traces) == sorted(
            item["chunk_id"] for item in structured["trace"]
        ), "retrieval_traces 子表与 structured_output 不一致"

        trace_by_chunk = {item.chunk_id: item for item in traces}
        for item in structured["trace"]:
            row = trace_by_chunk[item["chunk_id"]]
            assert (
                row.relevance,
                row.authority,
                row.freshness,
                row.structure,
            ) == (
                item["relevance"],
                item["authority"],
                item["freshness"],
                item["structure"],
            ), f"trace 分数不一致：{item['chunk_id']}"
            assert (row.selected, row.cited) == (
                item["selected"],
                item["cited"],
            ), f"trace 标记不一致：{item['chunk_id']}"


# ---------------------------------------------------------------------------
# 契约 02 §2：GET /snapshots/{id} 投影
# ---------------------------------------------------------------------------


def test_api_snapshot_detail_projects_structured_output():
    """A4 · 契约 01 §3.1 / 契约 02 §2：API 视角不得新增、丢弃或改写事实。"""
    with TestClient(app) as client:
        run = _skeleton_run(client)
        response = client.get(f"/api/v1/snapshots/{run['snapshot_id']}")
        assert response.status_code == 200, response.text
        payload = response.json()

    with SessionLocal() as db:
        snapshot = db.get(models.Snapshot, run["snapshot_id"])
        assert_api_matches_structured(payload, snapshot.structured_output)
        assert payload["citations"], "A0 快照必须至少有一条引用"
        assert payload["trace"], "A0 快照必须保留检索轨迹"


def test_api_snapshot_detail_matches_snapshot_schema():
    """A4 · 契约 02 §2：GET /snapshots/{id} 的原始响应直接通过契约 03。"""
    with TestClient(app) as client:
        run = _skeleton_run(client)
        response = client.get(f"/api/v1/snapshots/{run['snapshot_id']}")
        assert response.status_code == 200, response.text
        payload = response.json()

    validate_snapshot(payload)


def test_snapshot_detail_uses_contract_field_names():
    """DRIFT-01 回归：快照详情必须用 snapshot_id/schema_version，不暴露内部 id。"""
    with TestClient(app) as client:
        run = _skeleton_run(client)
        payload = client.get(f"/api/v1/snapshots/{run['snapshot_id']}").json()

    schema = load_snapshot_schema()
    assert payload["snapshot_id"] == run["snapshot_id"]
    assert payload["schema_version"] == "snapshot.v1"
    assert "id" not in payload
    assert not (set(schema["required"]) - set(payload))
    assert set(payload) <= set(schema["properties"])


# ---------------------------------------------------------------------------
# 契约 01 §3.4：引用 / 轨迹一致性
# ---------------------------------------------------------------------------


def test_citation_chunks_are_cited_in_trace():
    with TestClient(app) as client:
        run = _skeleton_run(client)
        payload = client.get(
            f"/api/v1/snapshots/{run['snapshot_id']}"
        ).json()

    assert_snapshot_consistency(payload)

    with SessionLocal() as db:
        snapshot = db.get(models.Snapshot, run["snapshot_id"])
        citation_rows = db.scalars(
            select(models.Citation).where(
                models.Citation.snapshot_id == snapshot.id
            )
        ).all()
        trace_cited = set(
            db.scalars(
                select(models.RetrievalTrace.chunk_id).where(
                    models.RetrievalTrace.snapshot_id == snapshot.id,
                    models.RetrievalTrace.cited.is_(True),
                )
            )
        )
        assert {row.chunk_id for row in citation_rows} == trace_cited

        # 引用的 document_id 必须真的是该 chunk 所属文档
        for row in citation_rows:
            chunk = db.get(models.Chunk, row.chunk_id)
            assert chunk is not None
            assert chunk.document_id == row.document_id


# ---------------------------------------------------------------------------
# A4：KPI 可由快照重算，且与 API 一致
# ---------------------------------------------------------------------------

# 设计 5.1 的四档：rank1+cited=1.0；rank1 未引用=0.6；rank2=0.6；rank4=0.3；未提及=0
# top1_rate 口径 = 品牌在首位（与是否被引用无关，见契约 02 §2 A0 示例）；
# top3_rate = 品牌在前三。故样本 0/1 都计首位 ⇒ 2/5 = 40.0。
KPI_MATRIX = {
    "expected": {
        "visibility_score": 50.0,
        "mention_rate": 80.0,
        "top1_rate": 40.0,
        "top3_rate": 60.0,
        "sample_count": 5,
    },
    "specs": [
        # 1.0：第一位且被引用
        {"sample_index": 0, "recommendations": [("SELF", 1, True, "positive")]},
        # 0.6：第一位但未被引用
        {"sample_index": 1, "recommendations": [("SELF", 1, False, "neutral")]},
        # 0.6：第二位
        {
            "sample_index": 2,
            "recommendations": [
                ("COMP", 1, True, "neutral"),
                ("SELF", 2, False, "neutral"),
            ],
        },
        # 0.3：第四位
        {
            "sample_index": 3,
            "recommendations": [
                ("COMP", 1, True, "neutral"),
                ("SELF", 4, False, "neutral"),
            ],
        },
        # 0：未提及
        {"sample_index": 4, "recommendations": [("COMP", 1, True, "neutral")]},
    ],
}


def _materialize(specs: list[dict], fixture) -> list[dict]:
    resolved = []
    for spec in specs:
        resolved.append(
            {
                **spec,
                "recommendations": [
                    (
                        fixture.self_brand if brand == "SELF" else fixture.competitor_brand,
                        rank,
                        cited,
                        sentiment,
                    )
                    for brand, rank, cited, sentiment in spec["recommendations"]
                ],
            }
        )
    return resolved


def test_kpi_is_recomputable_from_snapshot_payloads():
    """A4 · 设计 5.1 + 契约 01 §3.2：看板数字 == 按快照人工重算。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA契约KPI")
        run, _ = create_run(db, fixture, _materialize(KPI_MATRIX["specs"], fixture))
        stored = compute_run_metrics(db, run.id, fixture.self_brand)
        db.commit()

        response = client.get(f"/api/v1/runs/{run.id}/metrics")
        assert response.status_code == 200, response.text
        api_metrics = response.json()
        assert api_metrics["brand_name"] == fixture.self_brand

        payloads = api_snapshot_payloads(client, db, run.id)

    recomputed = recompute_run_metrics(payloads, fixture.self_brand)
    expected = KPI_MATRIX["expected"]

    assert recomputed == expected, "独立重算结果不符合设计 5.1 的四档规则"
    assert len(payloads) == expected["sample_count"]

    for name in METRIC_NAMES:
        assert api_metrics["metrics"][name]["value"] == expected[name], (
            f"{name}：看板 {api_metrics['metrics'][name]['value']} != 重算 {expected[name]}"
        )
        assert api_metrics["metrics"][name]["sample_count"] == expected["sample_count"]
        assert stored[name].value == expected[name]


def test_skeleton_run_kpi_matches_run_endpoint():
    """A4 · 契约 02 §2：POST /skeleton/run 与 GET /runs/{id}/metrics 必须同源同值。"""
    with TestClient(app) as client:
        run = _skeleton_run(client)
        metrics_response = client.get(f"/api/v1/runs/{run['run_id']}/metrics")
        assert metrics_response.status_code == 200, metrics_response.text
        metrics_payload = metrics_response.json()

    assert metrics_payload["metrics"] == run["metrics"]

    with SessionLocal() as db:
        rows = db.scalars(
            select(models.MetricResult).where(
                models.MetricResult.run_id == run["run_id"]
            )
        ).all()
        assert len(rows) == 4, "每个 run 应落 4 条 metric_results"
        for row in rows:
            # 契约 01 §2：dimension=all；A0 单样本 ci 等于 value
            assert row.dimension == "all"
            assert row.brand_name == "协研台"
            assert row.sample_count == 1
            assert row.ci_low == row.value == row.ci_high
            assert (
                row.value
                == metrics_payload["metrics"][row.metric_name]["value"]
            )

        monitoring_run = db.get(models.MonitoringRun, run["run_id"])
        snapshot_rows = _skeleton_snapshot_ids(db, run["run_id"])
        assert monitoring_run.status == "succeeded"
        assert monitoring_run.total_samples == 1
        assert monitoring_run.completed_samples == 1 == len(snapshot_rows)
        assert monitoring_run.finished_at is not None


def test_skeleton_snapshot_ids_belong_to_reported_run():
    """契约 01 §2 唯一约束：一次 skeleton 调用只产生 1 条快照，且挂在返回的 run 上。"""
    with TestClient(app) as client:
        run = _skeleton_run(client)

    with SessionLocal() as db:
        snapshot_ids = _skeleton_snapshot_ids(db, run["run_id"])
        assert run["snapshot_id"] in snapshot_ids
        assert len(snapshot_ids) == 1

        total = db.scalar(
            select(func.count())
            .select_from(models.Snapshot)
            .where(models.Snapshot.run_id == run["run_id"])
        )
        assert total == 1


# ---------------------------------------------------------------------------
# 契约 02 §2：404 与空 run
# ---------------------------------------------------------------------------


def test_snapshot_detail_404_for_unknown_id():
    with TestClient(app) as client:
        response = client.get(f"/api/v1/snapshots/missing-{unique_tag()}")
    assert response.status_code == 404
    assert response.json().get("detail")


def test_run_metrics_404_for_unknown_run_id():
    with TestClient(app) as client:
        response = client.get(f"/api/v1/runs/missing-{unique_tag()}/metrics")
    assert response.status_code == 404
    assert response.json().get("detail")


def test_empty_run_metrics_are_zero_and_do_not_raise():
    """A3/A4 · 空 run：sample_count=0、数值 0.0，不得 500（任务卡 4.2）。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA空run")
        run, snapshots = create_run(
            db,
            fixture,
            [],
            status="running",
            total_samples=3,
            finished=False,
        )
        assert snapshots == []
        compute_run_metrics(db, run.id, fixture.self_brand)
        db.commit()

        response = client.get(f"/api/v1/runs/{run.id}/metrics")
        assert response.status_code == 200, response.text
        payload = response.json()

        assert set(payload["metrics"]) == set(METRIC_NAMES)
        for name in METRIC_NAMES:
            metric = payload["metrics"][name]
            assert metric["value"] == 0.0
            assert metric["sample_count"] == 0
            assert metric["metric_name"] == name

        assert api_snapshot_payloads(client, db, run.id) == []
        assert recompute_run_metrics([], fixture.self_brand)["sample_count"] == 0


def test_run_metrics_endpoint_filters_by_self_brand():
    """契约 02 §2：GET /runs/{id}/metrics 只返回本品指标，不混入竞品行。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA本品过滤")
        run, _ = create_run(
            db,
            fixture,
            _materialize(KPI_MATRIX["specs"][:2], fixture),
        )
        compute_run_metrics(db, run.id, fixture.self_brand)
        # 手工塞一条竞品指标行（值故意不同），验证端点不会把它当成本品返回
        db.add(
            models.MetricResult(
                run_id=run.id,
                brand_name=fixture.competitor_brand,
                dimension="all",
                metric_name="visibility_score",
                value=100.0,
                ci_low=100.0,
                ci_high=100.0,
                sample_count=2,
            )
        )
        db.commit()

        payload = client.get(f"/api/v1/runs/{run.id}/metrics").json()

    assert payload["brand_name"] == fixture.self_brand
    assert len(payload["metrics"]) == 4
    # 前两条样本：rank1+cited=1.0、rank1 未引用=0.6 ⇒ 80.0（不是竞品的 100.0）
    assert payload["metrics"]["visibility_score"]["value"] == 80.0


def test_existing_per_dimension_rows_are_not_overwritten_as_all_dimension():
    """BUG-A0-01 回归：分维度指标不得被 all 维度的重算覆盖。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA分维度")
        run, _ = create_run(
            db,
            fixture,
            [
                {
                    "sample_index": 0,
                    "recommendations": [(fixture.self_brand, 1, True, "positive")],
                }
            ],
        )
        db.add(
            models.MetricResult(
                run_id=run.id,
                brand_name=fixture.self_brand,
                dimension="engine:engine_a",
                metric_name="visibility_score",
                value=1.0,
                ci_low=1.0,
                ci_high=1.0,
                sample_count=1,
            )
        )
        db.commit()

        compute_run_metrics(db, run.id, fixture.self_brand)
        db.commit()

        rows = db.scalars(
            select(models.MetricResult).where(
                models.MetricResult.run_id == run.id
            )
        ).all()
        api_metrics = client.get(f"/api/v1/runs/{run.id}/metrics").json()[
            "metrics"
        ]

    engine_rows = [row for row in rows if row.dimension == "engine:engine_a"]
    all_rows = [row for row in rows if row.dimension == "all"]

    assert len(engine_rows) == 1
    assert engine_rows[0].value == 1.0, "分维度行被当成 all 行覆盖"
    assert sorted(row.metric_name for row in all_rows) == sorted(METRIC_NAMES)
    assert api_metrics["visibility_score"]["value"] == 100.0


def test_metric_results_do_not_duplicate_rows_per_run():
    """契约 01 §2 唯一约束 (run_id, brand_name, dimension, metric_name)：重复计算只更新不新增。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA指标唯一")
        run, _ = create_run(
            db,
            fixture,
            [
                {
                    "sample_index": 0,
                    "recommendations": [(fixture.self_brand, 1, True, "positive")],
                }
            ],
        )
        compute_run_metrics(db, run.id, fixture.self_brand)
        db.commit()
        compute_run_metrics(db, run.id, fixture.self_brand)
        db.commit()

        rows = db.scalars(
            select(models.MetricResult).where(
                models.MetricResult.run_id == run.id
            )
        ).all()
        keys = {(row.brand_name, row.dimension, row.metric_name) for row in rows}
        assert len(rows) == len(keys) == 4