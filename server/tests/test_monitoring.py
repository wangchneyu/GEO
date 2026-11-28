"""A2 自测：监测 / Job 状态机 / 指标区间（docs/tasks/A2-monitoring.md §4.8）。

覆盖 11 类：
1. 问题集 CRUD/import；2. 3×2×2 一轮监测与快照列表；3. 指标维度；4. 幂等；
5. 取消；6. 重试；7. 非法迁移；8. STALE；9. 部分成功；10. 区间；11. 漏斗。

约束：使用唯一 workbench（geo_qa.create_qa_fixture），只追加数据、不清理；
不改 A6 测试文件；不改 A1 语料/引擎排序/引用口径。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.main import app
from app.services import jobs as jobs_service
from app.services.corpus import ensure_demo_seed
from app.services.metrics import compute_run_metrics
from app.services.monitoring import (
    JobTransitionError,
    create_monitor_job,
    transition_job,
)

from geo_qa import (
    api_snapshot_payloads,
    create_qa_fixture,
    create_run,
    recompute_run_metrics,
    unique_tag,
    validate_snapshot,
)

TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _wait_job(client: TestClient, job_id: str, timeout: float = 90.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in TERMINAL_STATUSES:
            return last
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} 未在 {timeout}s 内进入终态：{last}")


def _run_body(fixture, **overrides) -> dict:
    body = {
        "workbench_id": fixture.workbench_id,
        "corpus_version_id": fixture.version_id,
        "question_ids": [fixture.question_id],
        "engines": ["engine_a"],
        "terminals": ["web"],
        "samples": 1,
        "max_attempts": 3,
    }
    body.update(overrides)
    return body


def _submit(client: TestClient, fixture, **overrides) -> dict:
    response = client.post("/api/v1/runs", json=_run_body(fixture, **overrides))
    assert response.status_code == 202, response.text
    return response.json()


def _install_engine(monkeypatch, *, fail_calls=(), delay: float = 0.0) -> dict:
    """替换 jobs._generate：可注入失败/延迟，其余调用真实 mock 引擎。"""
    original = jobs_service._generate
    calls = {"count": 0}

    def wrapper(engine_id, request):
        calls["count"] += 1
        if delay:
            time.sleep(delay)
        if calls["count"] in fail_calls:
            raise RuntimeError("A2 注入引擎故障")
        return original(engine_id, request)

    monkeypatch.setattr(jobs_service, "_generate", wrapper)
    calls["original"] = original
    return calls


def _snapshot_ids(db, run_id: str) -> set[str]:
    return set(
        db.scalars(
            select(models.Snapshot.id).where(models.Snapshot.run_id == run_id)
        )
    )


def _create_funnel_snapshot(
    db,
    fixture,
    run_id: str,
    sample_index: int,
    *,
    candidate: bool,
    cited: bool,
) -> models.Snapshot:
    """构造漏斗样本：只有索引 0 的片段含本品别名（create_qa_fixture 约定）。"""
    snapshot = models.Snapshot(
        run_id=run_id,
        question_id=fixture.question_id,
        engine="engine_a",
        terminal="web",
        sample_index=sample_index,
        answer=f"A2 漏斗构造快照 #{sample_index}",
        structured_output={},
    )
    db.add(snapshot)
    db.flush()
    for index, (document_id, chunk_id) in enumerate(fixture.documents):
        chunk = db.get(models.Chunk, chunk_id)
        assert chunk is not None
        is_self_chunk = index == 0
        selected = candidate if is_self_chunk else True
        is_cited = cited and is_self_chunk
        db.add(
            models.RetrievalTrace(
                snapshot_id=snapshot.id,
                chunk_id=chunk_id,
                relevance=0.5,
                authority=0.8,
                freshness=1.0,
                structure=0.7,
                selected=selected,
                cited=is_cited,
            )
        )
        if is_cited:
            db.add(
                models.Citation(
                    snapshot_id=snapshot.id,
                    document_id=document_id,
                    chunk_id=chunk_id,
                    quote=chunk.text[:120],
                )
            )
    db.commit()
    return snapshot


# ---------------------------------------------------------------------------
# 1. 问题集
# ---------------------------------------------------------------------------


def test_questions_list_create_duplicate_import_and_unknown_workbench():
    with SessionLocal() as db:
        demo = ensure_demo_seed(db)
        fixture = create_qa_fixture(db, prefix="QA问题集")

    with TestClient(app) as client:
        listed = client.get(
            "/api/v1/questions",
            params={"workbench_id": demo.workbench_id, "limit": 100},
        )
        assert listed.status_code == 200, listed.text
        payload = listed.json()
        assert payload["total"] >= 30, "demo 工作台应至少有 A1 的 30 个问题"
        assert len(payload["items"]) >= 30
        assert {"question_id", "text", "intent", "created_at"} <= set(
            payload["items"][0]
        )

        text = f"A2 问题-{unique_tag()}"
        created = client.post(
            "/api/v1/questions",
            json={"workbench_id": fixture.workbench_id, "text": text, "intent": "场景词"},
        )
        assert created.status_code == 201, created.text
        assert created.json()["text"] == text

        duplicate = client.post(
            "/api/v1/questions",
            json={"workbench_id": fixture.workbench_id, "text": text, "intent": "通用词"},
        )
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json().get("detail")

        imported_text = f"A2 导入-{unique_tag()}"
        imported = client.post(
            "/api/v1/questions/import",
            json={
                "workbench_id": fixture.workbench_id,
                "questions": [
                    {"text": text, "intent": "通用词"},
                    {"text": imported_text, "intent": "对比词"},
                ],
            },
        )
        assert imported.status_code == 200, imported.text
        assert imported.json() == {"created": 1, "skipped": 1, "total": 2}

        after = client.get(
            "/api/v1/questions",
            params={"workbench_id": fixture.workbench_id, "limit": 100},
        ).json()
        texts = {item["text"] for item in after["items"]}
        assert {text, imported_text} <= texts

        unknown = client.get(
            "/api/v1/questions",
            params={"workbench_id": f"missing-{unique_tag()}"},
        )
        assert unknown.status_code == 404
        assert unknown.json().get("detail")


# ---------------------------------------------------------------------------
# 2. 一轮 3 引擎 × 2 终端 × 2 采样
# ---------------------------------------------------------------------------


def test_monitor_run_three_engines_two_terminals_two_samples():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA一轮监测")

    with TestClient(app) as client:
        created = _submit(
            client,
            fixture,
            engines=["engine_a", "engine_b", "engine_c"],
            terminals=["web", "app"],
            samples=2,
        )
        assert created["total_samples"] == 12
        job = _wait_job(client, created["job_id"])
        assert job["status"] == "succeeded", job
        assert job["progress"] == 100
        assert (job["completed"], job["failed"]) == (12, 0)

        run_id = created["run_id"]
        run = client.get(f"/api/v1/runs/{run_id}").json()
        assert run["status"] == "succeeded"
        assert run["completed_samples"] == 12
        assert run["engines"] == ["engine_a", "engine_b", "engine_c"]
        assert run["terminals"] == ["web", "app"]
        assert run["samples"] == 2

        with SessionLocal() as db:
            snapshots = db.scalars(
                select(models.Snapshot).where(models.Snapshot.run_id == run_id)
            ).all()
            assert len(snapshots) == 12
            for snapshot in snapshots:
                validate_snapshot(snapshot.structured_output)
                assert snapshot.structured_output["run_id"] == run_id

        page = client.get(
            f"/api/v1/runs/{run_id}/snapshots", params={"limit": 20}
        ).json()
        assert page["total"] == 12
        assert len(page["items"]) == 12

        filtered = client.get(
            f"/api/v1/runs/{run_id}/snapshots",
            params={"engine": "engine_b", "terminal": "app"},
        ).json()
        assert filtered["total"] == 2
        assert {(item["engine"], item["terminal"]) for item in filtered["items"]} == {
            ("engine_b", "app")
        }
        assert all(item["question"] == fixture.question_text for item in filtered["items"])

        paged = client.get(
            f"/api/v1/runs/{run_id}/snapshots", params={"limit": 5, "offset": 10}
        ).json()
        assert paged["total"] == 12
        assert len(paged["items"]) == 2


# ---------------------------------------------------------------------------
# 3. 指标维度 + 可由快照重算 + A0 baseline 60.0
# ---------------------------------------------------------------------------


def test_metrics_dimensions_are_recomputable_and_a0_baseline_is_stable():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA指标维度")

    with TestClient(app) as client:
        created = _submit(
            client,
            fixture,
            engines=["engine_a", "engine_b", "engine_c"],
            terminals=["web", "app"],
            samples=1,
        )
        job = _wait_job(client, created["job_id"])
        assert job["status"] == "succeeded", job
        run_id = created["run_id"]

        expected_counts = {
            "all": 6,
            "engine:engine_a": 2,
            "terminal:web": 3,
        }
        api_metrics: dict[str, dict] = {}
        for dimension, count in expected_counts.items():
            response = client.get(
                f"/api/v1/runs/{run_id}/metrics", params={"dimension": dimension}
            )
            assert response.status_code == 200, response.text
            metrics = response.json()["metrics"]
            assert set(metrics) == {
                "visibility_score",
                "mention_rate",
                "top1_rate",
                "top3_rate",
            }, dimension
            for metric in metrics.values():
                assert metric["sample_count"] == count
                assert 0.0 <= metric["value"] <= 100.0
                assert metric["ci_low"] <= metric["value"] <= metric["ci_high"]
            api_metrics[dimension] = metrics

        no_data = client.get(
            f"/api/v1/runs/{run_id}/metrics",
            params={"dimension": "engine:engine_v"},
        )
        assert no_data.status_code == 200
        assert no_data.json()["metrics"] == {}

        invalid = client.get(
            f"/api/v1/runs/{run_id}/metrics", params={"dimension": "bad:value"}
        )
        assert invalid.status_code == 422

        with SessionLocal() as db:
            payloads = api_snapshot_payloads(client, db, run_id)
            self_brand = fixture.self_brand
            assert self_brand is not None

        def assert_matches(payloads_subset: list[dict], dimension: str) -> None:
            recomputed = recompute_run_metrics(payloads_subset, self_brand)
            for name in (
                "visibility_score",
                "mention_rate",
                "top1_rate",
                "top3_rate",
            ):
                assert api_metrics[dimension][name]["value"] == recomputed[name], (
                    f"{dimension}/{name} 与快照重算不一致"
                )
                assert (
                    api_metrics[dimension][name]["sample_count"]
                    == recomputed["sample_count"]
                    == expected_counts[dimension]
                )

        assert_matches(payloads, "all")
        assert_matches(
            [item for item in payloads if item["engine"] == "engine_a"],
            "engine:engine_a",
        )
        assert_matches(
            [item for item in payloads if item["terminal"] == "web"],
            "terminal:web",
        )

        skeleton = client.post("/api/v1/skeleton/run")
        assert skeleton.status_code == 200, skeleton.text
        assert skeleton.json()["metrics"]["visibility_score"]["value"] == 60.0
        baseline = client.get(
            f"/api/v1/runs/{skeleton.json()['run_id']}/metrics"
        ).json()["metrics"]
        assert baseline["visibility_score"]["value"] == 60.0


# ---------------------------------------------------------------------------
# 4. 幂等
# ---------------------------------------------------------------------------


def test_idempotency_key_returns_same_job_and_run():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA幂等")

    key = f"a2-idem-{unique_tag()}"
    body = _run_body(fixture, samples=2)
    with TestClient(app) as client:
        first = client.post(
            "/api/v1/runs", json=body, headers={"Idempotency-Key": key}
        )
        assert first.status_code == 202, first.text
        second = client.post(
            "/api/v1/runs", json=body, headers={"Idempotency-Key": key}
        )
        assert second.status_code == 200, second.text
        assert first.json()["job_id"] == second.json()["job_id"]
        assert first.json()["run_id"] == second.json()["run_id"]
        job_id = first.json()["job_id"]

        job = _wait_job(client, job_id)
        assert job["status"] == "succeeded"
        assert job["total"] == 2 and job["completed"] == 2

        with SessionLocal() as db:
            job_rows = db.scalars(
                select(models.Job).where(models.Job.idempotency_key == key)
            ).all()
            assert len(job_rows) == 1
            assert job_rows[0].id == job_id
            snapshots = db.scalar(
                select(func.count())
                .select_from(models.Snapshot)
                .where(models.Snapshot.run_id == job_id)
            )
            assert snapshots == 2, "重复提交不得让快照翻倍"


# ---------------------------------------------------------------------------
# 5. 取消
# ---------------------------------------------------------------------------


def test_cancel_stops_new_snapshots_and_is_idempotent(monkeypatch):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA取消")
    _install_engine(monkeypatch, delay=0.15)

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=4)
        job_id = created["job_id"]
        deadline = time.time() + 30
        while time.time() < deadline:
            current = client.get(f"/api/v1/jobs/{job_id}").json()
            if current["completed"] >= 1:
                break
            time.sleep(0.01)
        else:
            raise AssertionError("取消窗口未出现：没有任何样本完成")

        cancelled = client.post(f"/api/v1/runs/{created['run_id']}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"

        jobs_service.wait_for_all(timeout=30)
        with SessionLocal() as db:
            first_ids = _snapshot_ids(db, job_id)
        time.sleep(0.2)
        with SessionLocal() as db:
            second_ids = _snapshot_ids(db, job_id)
        assert first_ids == second_ids, "取消后仍新增了快照"
        assert 1 <= len(second_ids) < 4

        again = client.post(f"/api/v1/runs/{created['run_id']}/cancel")
        assert again.status_code == 200
        assert again.json()["status"] == "cancelled"
        assert client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "cancelled"


# ---------------------------------------------------------------------------
# 6. 重试
# ---------------------------------------------------------------------------


def test_retry_keeps_succeeded_snapshots_and_reports_exhaustion(monkeypatch):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA重试")
    calls = _install_engine(monkeypatch, fail_calls=(2,))

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=2)
        job_id = created["job_id"]
        failed = _wait_job(client, job_id)
        assert failed["status"] == "failed"
        assert (failed["completed"], failed["failed"]) == (1, 1)
        with SessionLocal() as db:
            original_ids = _snapshot_ids(db, job_id)
        assert len(original_ids) == 1
        assert calls["count"] == 2

        # 恢复引擎后重试：只补缺失格，已成功快照 id 不变。
        monkeypatch.setattr(jobs_service, "_generate", calls["original"])

        retried = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "pending"
        assert retried.json()["attempts"] == 2

        succeeded = _wait_job(client, job_id)
        assert succeeded["status"] == "succeeded", succeeded
        assert (succeeded["completed"], succeeded["failed"]) == (2, 0)
        assert succeeded["progress"] == 100
        with SessionLocal() as db:
            final_ids = _snapshot_ids(db, job_id)
        assert len(final_ids) == 2
        assert original_ids <= final_ids, "重试重写了已成功快照"

        # 次数耗尽：max_attempts=1 的 job 失败后 retry 必须 409。
        _install_engine(monkeypatch, fail_calls=(1,))
        exhausted = _submit(client, fixture, samples=1, max_attempts=1)
        exhausted_job = _wait_job(client, exhausted["job_id"])
        assert exhausted_job["status"] == "failed"
        retry_response = client.post(
            f"/api/v1/jobs/{exhausted['job_id']}/retry"
        )
        assert retry_response.status_code == 409, retry_response.text


# ---------------------------------------------------------------------------
# 7. 非法迁移
# ---------------------------------------------------------------------------


def test_illegal_job_transitions_are_rejected_and_legal_ones_are_logged():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA状态机")
        succeeded = models.Job(
            workbench_id=fixture.workbench_id,
            status="succeeded",
            progress=100,
            total=1,
            completed=1,
            attempts=1,
        )
        cancelled = models.Job(
            workbench_id=fixture.workbench_id,
            status="cancelled",
            total=1,
            attempts=1,
        )
        failed = models.Job(
            workbench_id=fixture.workbench_id,
            status="failed",
            progress=100,
            total=1,
            attempts=1,
        )
        pending = models.Job(
            workbench_id=fixture.workbench_id,
            status="pending",
            total=1,
            attempts=1,
        )
        db.add_all([succeeded, cancelled, failed, pending])
        db.commit()

        for job, target in (
            (succeeded, "running"),
            (cancelled, "running"),
            (failed, "succeeded"),
        ):
            with pytest.raises(JobTransitionError):
                transition_job(db, job, target)
        db.rollback()

        transition_job(db, pending, "running", message="A2 合法迁移")
        db.commit()
        events = db.scalars(
            select(models.JobEvent)
            .where(models.JobEvent.job_id == pending.id)
            .order_by(models.JobEvent.created_at)
        ).all()
        assert [(event.from_status, event.to_status) for event in events] == [
            ("pending", "running")
        ]
        assert events[0].message == "A2 合法迁移"


# ---------------------------------------------------------------------------
# 8. STALE
# ---------------------------------------------------------------------------


def test_stale_heartbeat_marks_failed_and_can_retry():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QASTALE")
        job, run, created = create_monitor_job(
            db,
            workbench_id=fixture.workbench_id,
            corpus_version_id=fixture.version_id,
            question_ids=[fixture.question_id],
            engines=["engine_a"],
            terminals=["web"],
            samples=1,
        )
        assert created is True
        stale_at = datetime.now(timezone.utc) - timedelta(minutes=6)
        job.status = "running"
        job.started_at = stale_at
        job.heartbeat_at = stale_at
        run.status = "running"
        run.started_at = stale_at
        db.commit()
        job_id = job.id

    with TestClient(app) as client:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "failed"
        assert payload["error_code"] == "STALE"
        assert "completed 0/1" in payload["error_message"]
        assert payload["progress"] == 100

        run_payload = client.get(f"/api/v1/runs/{job_id}").json()
        assert run_payload["status"] == "failed"
        assert run_payload["error_code"] == "STALE"

        retried = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "pending"
        assert retried.json()["attempts"] == 2

        succeeded = _wait_job(client, job_id)
        assert succeeded["status"] == "succeeded", succeeded
        assert succeeded["completed"] == 1


# ---------------------------------------------------------------------------
# 9. 部分成功
# ---------------------------------------------------------------------------


def test_partial_success_reports_counts_and_sample_count(monkeypatch):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA部分成功A2")
    _install_engine(monkeypatch, fail_calls=(2,))

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=2)
        job = _wait_job(client, created["job_id"])
        assert job["status"] == "failed"
        assert (job["completed"], job["failed"], job["total"]) == (1, 1, 2)
        assert job["progress"] == 100
        assert "1/2" in (job["error_message"] or "")

        run = client.get(f"/api/v1/runs/{created['run_id']}").json()
        assert run["status"] == "failed"
        assert run["completed_samples"] == 1
        assert run["failed_samples"] == 1

        metrics = client.get(
            f"/api/v1/runs/{created['run_id']}/metrics",
            params={"dimension": "all"},
        ).json()["metrics"]
        assert set(metrics) == {
            "visibility_score",
            "mention_rate",
            "top1_rate",
            "top3_rate",
        }
        assert all(item["sample_count"] == 1 for item in metrics.values())

        with SessionLocal() as db:
            count = db.scalar(
                select(func.count())
                .select_from(models.Snapshot)
                .where(models.Snapshot.run_id == created["run_id"])
            )
        assert count == 1, "失败样本不得写快照"


# ---------------------------------------------------------------------------
# 10. 区间
# ---------------------------------------------------------------------------


def test_bootstrap_ci_is_reproducible_and_single_sample_is_point():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA区间")
        self_brand = fixture.self_brand
        competitor = fixture.competitor_brand
        run, _ = create_run(
            db,
            fixture,
            [
                {
                    "sample_index": 0,
                    "recommendations": [(self_brand, 1, True, "positive")],
                },
                {
                    "sample_index": 1,
                    "recommendations": [(competitor, 1, True, "neutral")],
                },
            ],
        )
        first = compute_run_metrics(db, run.id, self_brand)
        db.commit()
        second = compute_run_metrics(db, run.id, self_brand)
        db.commit()

        for name, metric in first.items():
            assert metric.value == 50.0, name
            assert metric.ci_low < metric.value < metric.ci_high, (
                f"{name} 区间未跨过点估计：{metric}"
            )
            assert (metric.ci_low, metric.ci_high) == (
                second[name].ci_low,
                second[name].ci_high,
            ), "同数据同种子必须复现同一区间"

        single, _ = create_run(
            db,
            fixture,
            [
                {
                    "sample_index": 0,
                    "recommendations": [(self_brand, 2, False, "neutral")],
                }
            ],
        )
        single_metrics = compute_run_metrics(db, single.id, self_brand)
        db.commit()
        for metric in single_metrics.values():
            assert metric.ci_low == metric.ci_high == metric.value, "n=1 区间必须等于点估计"
        assert single_metrics["visibility_score"].value == 60.0
        assert single_metrics["top1_rate"].value == 0.0
        assert single_metrics["top3_rate"].value == 100.0
        assert single_metrics["mention_rate"].value == 100.0


# ---------------------------------------------------------------------------
# 11. 漏斗
# ---------------------------------------------------------------------------


def test_funnel_recall_and_conversion_with_zero_denominator():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA漏斗")
        now = datetime.now(timezone.utc)
        run = models.MonitoringRun(
            workbench_id=fixture.workbench_id,
            corpus_version_id=fixture.version_id,
            status="succeeded",
            total_samples=2,
            completed_samples=2,
            created_at=now,
            started_at=now,
            finished_at=now,
        )
        db.add(run)
        db.flush()
        _create_funnel_snapshot(
            db, fixture, run.id, 0, candidate=True, cited=True
        )
        _create_funnel_snapshot(
            db, fixture, run.id, 1, candidate=False, cited=False
        )
        empty_run = models.MonitoringRun(
            workbench_id=fixture.workbench_id,
            corpus_version_id=fixture.version_id,
            status="succeeded",
            total_samples=1,
            completed_samples=1,
            created_at=now,
            started_at=now,
            finished_at=now,
        )
        db.add(empty_run)
        db.flush()
        _create_funnel_snapshot(
            db, fixture, empty_run.id, 0, candidate=False, cited=False
        )
        run_id, empty_run_id = run.id, empty_run.id

    with TestClient(app) as client:
        funnel = client.get(f"/api/v1/runs/{run_id}/funnel")
        assert funnel.status_code == 200, funnel.text
        payload = funnel.json()
        assert payload["sample_count"] == 2
        assert payload["candidate_samples"] == 1
        assert payload["cited_candidate_samples"] == 1
        assert payload["metrics"]["recall_rate"]["value"] == 50.0
        assert payload["metrics"]["citation_conversion_rate"]["value"] == 100.0
        for metric in payload["metrics"].values():
            assert metric["ci_low"] <= metric["value"] <= metric["ci_high"]

        zero = client.get(f"/api/v1/runs/{empty_run_id}/funnel")
        assert zero.status_code == 200, zero.text
        zero_payload = zero.json()
        assert zero_payload["candidate_samples"] == 0
        assert zero_payload["metrics"]["recall_rate"]["value"] == 0.0
        assert (
            zero_payload["metrics"]["citation_conversion_rate"]["value"] == 0.0
        )
        assert (
            zero_payload["metrics"]["citation_conversion_rate"]["sample_count"] == 0
        )