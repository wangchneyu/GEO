"""指标规则测试：设计文档 5.1 的四档计分 + 契约 01 §2/§3 的分母与唯一性。

覆盖（docs/tasks/A6-qa.md §4.3）：
- rank1+cited=1.0；rank1 未引用=0.6；rank2/3=0.6；rank4=0.3；未提及=0。
- 同品牌多条记录取最好 rank。
- 失败样本不写快照，不进分母；sample_count = 成功快照数。

所有数据用唯一 workbench 构造，跑完保留，不触碰 A0 baseline（协研台演示工作台）。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.main import app
from app.services.metrics import _score, compute_run_metrics

from geo_qa import (
    METRIC_NAMES,
    create_qa_fixture,
    create_run,
    recompute_run_metrics,
    score_rank,
)


@pytest.mark.parametrize(
    ("rank", "cited", "expected"),
    [
        (1, True, 1.0),  # 排第一且带引用
        (1, False, 0.6),  # 排第一但无引用 → 前三档
        (2, True, 0.6),  # 第二位
        (2, False, 0.6),
        (3, True, 0.6),
        (3, False, 0.6),
        (4, False, 0.3),  # 第四位起
        (4, True, 0.3),  # 引用不改变第三名之后的档位
        (10, False, 0.3),
    ],
)
def test_visibility_score_table(rank: int, cited: bool, expected: float):
    """设计 5.1 计分表：生产实现与 A6 独立实现必须一致。"""
    assert _score(rank, cited) == expected
    assert score_rank(rank, cited) == expected


def test_rank_brackets_end_to_end():
    """A4 · 一次 run 覆盖四档 + 未提及，验证四项指标与 sample_count。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA指标四档")
        self_brand = fixture.self_brand
        competitor = fixture.competitor_brand
        specs = [
            {"sample_index": 0, "recommendations": [(self_brand, 1, True, "positive")]},
            {"sample_index": 1, "recommendations": [(self_brand, 1, False, "neutral")]},
            {
                "sample_index": 2,
                "recommendations": [
                    (competitor, 1, True, "neutral"),
                    (self_brand, 2, False, "neutral"),
                ],
            },
            {
                "sample_index": 3,
                "recommendations": [
                    (competitor, 1, True, "neutral"),
                    (self_brand, 4, False, "neutral"),
                ],
            },
            {"sample_index": 4, "recommendations": [(competitor, 1, True, "neutral")]},
        ]
        run, _ = create_run(db, fixture, specs)
        metrics = compute_run_metrics(db, run.id, self_brand)
        db.commit()

        expected = {
            "visibility_score": 50.0,  # (1.0+0.6+0.6+0.3+0)/5
            "mention_rate": 80.0,  # 4/5
            "top1_rate": 40.0,  # 2/5（首位与是否被引用无关）
            "top3_rate": 60.0,  # 3/5
        }
        for name, value in expected.items():
            assert metrics[name].value == value, f"{name} 期望 {value}"
            assert metrics[name].sample_count == 5

        api_metrics = client.get(f"/api/v1/runs/{run.id}/metrics").json()["metrics"]
        for name, value in expected.items():
            assert api_metrics[name]["value"] == value
            assert api_metrics[name]["sample_count"] == 5


def test_absent_self_brand_scores_all_zero():
    """未提及 → 四项指标全 0，且不计为提及（不误报）。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA未提及")
        competitor = fixture.competitor_brand
        run, _ = create_run(
            db,
            fixture,
            [
                {"sample_index": i, "recommendations": [(competitor, 1, True, "neutral")]}
                for i in range(3)
            ],
        )
        metrics = compute_run_metrics(db, run.id, fixture.self_brand)
        db.commit()

        for name in METRIC_NAMES:
            assert metrics[name].value == 0.0, f"{name} 应为 0"
            assert metrics[name].sample_count == 3

        api_metrics = client.get(f"/api/v1/runs/{run.id}/metrics").json()["metrics"]
        assert api_metrics["mention_rate"]["value"] == 0.0
        assert api_metrics["visibility_score"]["value"] == 0.0


def test_duplicate_brand_rows_in_payload_take_best_rank():
    """历史脏数据兜底：指标重算遇到同品牌多条时仍取最好 rank。"""
    self_brand = "协研台"
    payloads = [
        {
            "recommendations": [
                {"brand": self_brand, "rank": 3, "cited": False},
                {"brand": self_brand, "rank": 1, "cited": True},
            ]
        },
        {
            "recommendations": [
                {"brand": self_brand, "rank": 4, "cited": False},
                {"brand": self_brand, "rank": 2, "cited": False},
            ]
        },
    ]

    metrics = recompute_run_metrics(payloads, self_brand)

    assert metrics["visibility_score"] == 80.0  # (1.0 + 0.6) / 2
    assert metrics["mention_rate"] == 100.0
    assert metrics["top1_rate"] == 50.0
    assert metrics["top3_rate"] == 100.0
    assert metrics["sample_count"] == 2


def test_duplicate_recommendations_are_rejected_on_insert():
    """GAP-01 回归：同快照同品牌/同 rank 的推荐不得落库。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA重复品牌")
        self_brand = fixture.self_brand
        with pytest.raises(ValueError, match="duplicate recommendation"):
            create_run(
                db,
                fixture,
                [
                    {
                        "sample_index": 0,
                        "recommendations": [
                            (self_brand, 3, False, "neutral"),
                            (self_brand, 1, True, "positive"),
                        ],
                    }
                ],
            )
        db.rollback()


def test_sample_count_uses_only_successful_snapshots():
    """契约 01 §3.5 / 契约 06 §4：失败样本不写快照，不进分母。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA部分成功")
        self_brand = fixture.self_brand
        competitor = fixture.competitor_brand
        run, _ = create_run(
            db,
            fixture,
            [
                {"sample_index": 0, "recommendations": [(self_brand, 1, True, "positive")]},
                {"sample_index": 1, "recommendations": [(self_brand, 2, False, "neutral")]},
                {"sample_index": 2, "recommendations": [(competitor, 1, True, "neutral")]},
            ],
            status="failed",  # 计划 5 个样本，只成功 3 个
            total_samples=5,
        )
        metrics = compute_run_metrics(db, run.id, self_brand)
        db.commit()

        assert run.total_samples == 5
        assert run.completed_samples == 3
        assert run.status == "failed"

        assert metrics["visibility_score"].sample_count == 3
        assert metrics["visibility_score"].value == 53.3  # (1.0+0.6+0)/3
        assert metrics["mention_rate"].value == 66.7  # 2/3
        assert metrics["top1_rate"].value == 33.3  # 1/3
        assert metrics["top3_rate"].value == 66.7  # 2/3

        api_metrics = client.get(f"/api/v1/runs/{run.id}/metrics").json()["metrics"]
        assert api_metrics["visibility_score"]["sample_count"] == 3
        assert api_metrics["visibility_score"]["value"] == 53.3


def test_metrics_are_recomputable_from_payloads_after_mixed_samples():
    """A4：失败 run 的指标同样必须能由成功快照重算（契约 01 §3.2）。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA重算失败run")
        self_brand = fixture.self_brand
        run, _ = create_run(
            db,
            fixture,
            [
                {"sample_index": 0, "recommendations": [(self_brand, 1, False, "neutral")]},
                {"sample_index": 1, "recommendations": [(self_brand, 5, False, "neutral")]},
            ],
            status="cancelled",
            total_samples=4,
        )
        metrics = compute_run_metrics(db, run.id, self_brand)
        db.commit()

        payloads = []
        for snapshot_id in (
            db.scalars(
                select(models.Snapshot.id).where(models.Snapshot.run_id == run.id)
            )
        ):
            response = client.get(f"/api/v1/snapshots/{snapshot_id}")
            assert response.status_code == 200, response.text
            payloads.append(response.json())

    recomputed = recompute_run_metrics(payloads, self_brand)
    assert recomputed["visibility_score"] == metrics["visibility_score"].value == 45.0
    assert recomputed["sample_count"] == metrics["visibility_score"].sample_count == 2
    assert recomputed["mention_rate"] == metrics["mention_rate"].value == 100.0


def test_compute_run_metrics_is_idempotent():
    """契约 01 §2 唯一约束：(run_id, brand_name, dimension, metric_name)。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA指标幂等")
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
        assert len(rows) == 4
        assert {row.metric_name for row in rows} == set(METRIC_NAMES)
        assert {row.dimension for row in rows} == {"all"}
        assert {row.brand_name for row in rows} == {fixture.self_brand}


def test_compute_run_metrics_twice_in_one_transaction_is_idempotent():
    """BUG-A0-02 回归：同一事务内重复调用不得重复 INSERT。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA指标事务幂等")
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
        compute_run_metrics(db, run.id, fixture.self_brand)
        db.commit()

        rows = db.scalars(
            select(models.MetricResult).where(
                models.MetricResult.run_id == run.id
            )
        ).all()
        assert len(rows) == 4
        assert {row.metric_name for row in rows} == set(METRIC_NAMES)


def test_single_sample_ci_equals_value():
    """契约 01 §2：A0 单样本时 ci_low == ci_high == value。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA单样本CI")
        run, _ = create_run(
            db,
            fixture,
            [
                {
                    "sample_index": 0,
                    "recommendations": [(fixture.self_brand, 2, False, "neutral")],
                }
            ],
        )
        compute_run_metrics(db, run.id, fixture.self_brand)
        db.commit()

        rows = db.scalars(
            select(models.MetricResult).where(
                models.MetricResult.run_id == run.id
            )
        ).all()
        assert len(rows) == 4
        for row in rows:
            assert row.sample_count == 1
            assert row.ci_low == row.value == row.ci_high, row.metric_name
            assert 0.0 <= row.value <= 100.0