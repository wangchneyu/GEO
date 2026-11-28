"""A6 独立验收：A2 监测 / Job 状态机 / 指标区间 / 快照列表 / 漏斗 / 问题集 / 工作台。

独立性约定（docs/tasks/A6-qa.md）：
- 断言只走 HTTP API（TestClient）与数据库只读事实（job_events、jobs 心跳、快照 id），
  不调用 A2 的 create_monitor_job / transition_job / retry_job 等实现函数；
- 指标值用 geo_qa.recompute_run_metrics 从 GET /snapshots/{id} 的响应独立重算；
- 只追加唯一名称数据，不清理、不改 A0 基线；引擎只走本地 MockEngineAdapter，
  故障/延迟用 monkeypatch 注入，不访问网络。
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.main import app
from app.services import jobs as jobs_service

from geo_qa import (
    create_qa_fixture,
    recompute_run_metrics,
    unique_tag,
    validate_snapshot,
)

TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}

# 契约 06 §1：唯一允许的状态迁移边。
ALLOWED_EDGES = {
    ("pending", "running"),
    ("pending", "cancelled"),
    ("running", "succeeded"),
    ("running", "failed"),
    ("running", "cancelled"),
    ("failed", "pending"),
}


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


def _install_engine(
    monkeypatch,
    *,
    fail_calls=(),
    fail_all: bool = False,
    delay: float = 0.0,
    transform=None,
) -> dict:
    """替换 jobs._generate：可注入失败/延迟/改写结果，其余仍调用真实 mock 引擎。"""
    original = jobs_service._generate
    state = {"count": 0, "original": original}

    def wrapper(engine_id, request):
        state["count"] += 1
        if delay:
            time.sleep(delay)
        if fail_all or state["count"] in fail_calls:
            raise RuntimeError("A6 注入引擎故障")
        result = original(engine_id, request)
        if transform is not None:
            result = transform(engine_id, request, result)
        return result

    monkeypatch.setattr(jobs_service, "_generate", wrapper)
    return state


def _install_failing_persist(monkeypatch) -> dict:
    """在快照 flush 之后抛错，验证单样本事务整体回滚（契约 06 §5）。"""
    original = jobs_service.persist_engine_result
    state = {"count": 0, "original": original}

    def wrapper(*args, **kwargs):
        state["count"] += 1
        original(*args, **kwargs)
        raise RuntimeError("A6 注入落库失败")

    monkeypatch.setattr(jobs_service, "persist_engine_result", wrapper)
    return state


def _job_count(db, workbench_id: str) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(models.Job)
            .where(models.Job.workbench_id == workbench_id)
        )
        or 0
    )


def _snapshot_ids(db, run_id: str) -> set[str]:
    return set(
        db.scalars(
            select(models.Snapshot.id).where(models.Snapshot.run_id == run_id)
        )
    )


def _job_events(db, job_id: str) -> list[models.JobEvent]:
    return list(
        db.scalars(
            select(models.JobEvent)
            .where(models.JobEvent.job_id == job_id)
            .order_by(models.JobEvent.created_at, models.JobEvent.id)
        )
    )


def _api_snapshot_payloads(client: TestClient, run_id: str) -> list[dict]:
    """只通过 API 取快照：列表拿 id，逐条取详情。"""
    listing = client.get(
        f"/api/v1/runs/{run_id}/snapshots", params={"limit": 100}
    )
    assert listing.status_code == 200, listing.text
    page = listing.json()
    assert page["total"] == len(page["items"])
    payloads = []
    for item in page["items"]:
        detail = client.get(f"/api/v1/snapshots/{item['snapshot_id']}")
        assert detail.status_code == 200, detail.text
        payloads.append(detail.json())
    return payloads


def _best_self_recommendation(payload: dict, self_brand: str):
    candidates = [
        item
        for item in payload.get("recommendations", [])
        if item["brand"] == self_brand and item["rank"] >= 1
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda item: item["rank"])


def _hits_alias(text: str, aliases: list[str]) -> bool:
    lower = (text or "").lower()
    return any(alias and alias.lower() in lower for alias in aliases)


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _manual_job(
    db,
    fixture,
    *,
    status: str,
    total: int = 1,
    completed: int = 0,
    failed: int = 0,
    attempts: int = 1,
    max_attempts: int = 3,
    heartbeat_at: datetime | None = None,
    started_at: datetime | None = None,
    progress: int = 0,
):
    """构造 job + run（同 id），用于 STALE / 终态 409 等无法靠 API 造出的前置状态。"""
    now = datetime.now(timezone.utc)
    job_id = str(uuid.uuid4())
    job = models.Job(
        id=job_id,
        type="monitor_run",
        workbench_id=fixture.workbench_id,
        status=status,
        progress=progress,
        total=total,
        completed=completed,
        failed=failed,
        attempts=attempts,
        max_attempts=max_attempts,
        created_at=now,
        started_at=started_at,
        heartbeat_at=heartbeat_at,
        payload={
            "question_ids": [fixture.question_id],
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": total,
            "corpus_version_id": fixture.version_id,
        },
    )
    run = models.MonitoringRun(
        id=job_id,
        workbench_id=fixture.workbench_id,
        corpus_version_id=fixture.version_id,
        status=status,
        total_samples=total,
        completed_samples=completed,
        created_at=now,
        started_at=started_at,
    )
    db.add_all([job, run])
    db.commit()
    return job, run


def _add_manual_run(
    db,
    fixture,
    *,
    total_samples: int,
    snapshots: list[dict],
) -> models.MonitoringRun:
    """构造一条非 job run 及若干快照，用于漏斗口径的确定性数据。"""
    now = datetime.now(timezone.utc)
    run = models.MonitoringRun(
        workbench_id=fixture.workbench_id,
        corpus_version_id=fixture.version_id,
        status="succeeded",
        total_samples=total_samples,
        completed_samples=len(snapshots),
        created_at=now,
        started_at=now,
        finished_at=now,
    )
    db.add(run)
    db.flush()
    for sample_index, spec in enumerate(snapshots):
        _add_funnel_snapshot(db, fixture, run.id, sample_index, **spec)
    db.commit()
    return run


def _add_funnel_snapshot(
    db,
    fixture,
    run_id: str,
    sample_index: int,
    *,
    selected: set[int],
    cited: set[int],
    citation_index: int | None,
    recommendations: list[tuple[str, int, bool]],
) -> models.Snapshot:
    snapshot = models.Snapshot(
        run_id=run_id,
        question_id=fixture.question_id,
        engine="engine_a",
        terminal="web",
        sample_index=sample_index,
        answer=f"A6 漏斗构造快照 #{sample_index}",
        structured_output={},
    )
    db.add(snapshot)
    db.flush()
    for index, (document_id, chunk_id) in enumerate(fixture.documents):
        db.add(
            models.RetrievalTrace(
                snapshot_id=snapshot.id,
                chunk_id=chunk_id,
                relevance=0.5,
                authority=0.8,
                freshness=1.0,
                structure=0.7,
                selected=index in selected,
                cited=index in cited,
            )
        )
    if citation_index is not None:
        document_id, chunk_id = fixture.documents[citation_index]
        db.add(
            models.Citation(
                snapshot_id=snapshot.id,
                document_id=document_id,
                chunk_id=chunk_id,
                quote="A6 漏斗引用",
            )
        )
    for brand, rank, is_cited in recommendations:
        db.add(
            models.Recommendation(
                snapshot_id=snapshot.id,
                brand_name=brand,
                rank=rank,
                cited=is_cited,
                sentiment="neutral",
            )
        )
    db.flush()
    return snapshot


# ---------------------------------------------------------------------------
# 1. POST /runs：202、默认解析、去重保序、非法输入不建 job
# ---------------------------------------------------------------------------


def test_run_create_202_response_and_invalid_inputs_create_no_job():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收创建")
        other = create_qa_fixture(db, prefix="QA验收他工作台")
        no_self = create_qa_fixture(
            db,
            prefix="QA验收无本品",
            brand_specs=[("QA竞品-{tag}", ["QA竞品-{tag}"], False)],
        )
        empty_version = models.CorpusVersion(
            workbench_id=other.workbench_id,
            name=f"qa-empty-corpus-{unique_tag()}",
            reason="A6 验收：无 chunks 的语料版本",
        )
        db.add(empty_version)
        db.commit()
        empty_version_id = empty_version.id
        assert no_self.self_brand is None

    with TestClient(app) as client:
        # 省略 corpus_version_id / question_ids：取最新语料与全部问题；重复引擎/终端去重保序。
        body = {
            "workbench_id": fixture.workbench_id,
            "engines": ["engine_b", "engine_a", "engine_b"],
            "terminals": ["app", "web", "app"],
            "samples": 1,
            "max_attempts": 2,
        }
        created_response = client.post("/api/v1/runs", json=body)
        assert created_response.status_code == 202, created_response.text
        created = created_response.json()
        assert set(created) == {
            "job_id",
            "run_id",
            "status",
            "total_samples",
            "completed_samples",
            "failed_samples",
            "progress",
        }
        assert created["run_id"] == created["job_id"]
        assert created["status"] == "pending"
        assert created["total_samples"] == 4  # 1 问题 × 2 引擎 × 2 终端 × 1 采样
        assert created["completed_samples"] == 0
        assert created["failed_samples"] == 0
        assert created["progress"] == 0
        job_id = created["job_id"]

        job = client.get(f"/api/v1/jobs/{job_id}")
        assert job.status_code == 200, job.text
        run = client.get(f"/api/v1/runs/{created['run_id']}")
        assert run.status_code == 200, run.text
        run_payload = run.json()
        assert run_payload["job_id"] == job_id
        assert run_payload["corpus_version_id"] == fixture.version_id
        assert run_payload["engines"] == ["engine_b", "engine_a"]
        assert run_payload["terminals"] == ["app", "web"]
        assert run_payload["samples"] == 1
        assert run_payload["question_ids"] == [fixture.question_id]
        assert run_payload["total_samples"] == 4
        assert run_payload["attempts"] == 1
        assert run_payload["max_attempts"] == 2

        listed = client.get(
            "/api/v1/runs", params={"workbench_id": fixture.workbench_id}
        )
        assert listed.status_code == 200, listed.text
        listing = listed.json()
        assert listing["total"] == 1
        summary = listing["items"][0]
        assert summary["run_id"] == job_id
        assert set(summary) == {
            "run_id",
            "job_id",
            "workbench_id",
            "corpus_version_id",
            "status",
            "progress",
            "total_samples",
            "completed_samples",
            "failed_samples",
            "created_at",
            "started_at",
            "finished_at",
        }
        assert client.get(
            "/api/v1/runs", params={"status": "bogus"}
        ).status_code == 422

        terminal = _wait_job(client, job_id)
        assert terminal["status"] == "succeeded", terminal
        assert terminal["completed"] == 4

        with SessionLocal() as db:
            before = _job_count(db, fixture.workbench_id)

        invalid_cases = [
            (
                "未知工作台",
                _run_body(fixture, workbench_id=f"missing-{unique_tag()}"),
                404,
            ),
            (
                "未知问题",
                _run_body(fixture, question_ids=[str(uuid.uuid4())]),
                404,
            ),
            ("空问题集", _run_body(fixture, question_ids=[]), 422),
            (
                "跨工作台问题",
                _run_body(fixture, question_ids=[other.question_id]),
                404,
            ),
            (
                "跨工作台语料版本",
                _run_body(fixture, corpus_version_id=other.version_id),
                404,
            ),
            (
                "未知语料版本",
                _run_body(fixture, corpus_version_id=str(uuid.uuid4())),
                404,
            ),
            (
                "无 chunks",
                _run_body(other, corpus_version_id=empty_version_id),
                422,
            ),
            ("无本品", _run_body(no_self), 422),
            ("空引擎集", _run_body(fixture, engines=[]), 422),
            (
                "非法引擎",
                _run_body(fixture, engines=["engine_x"]),
                422,
            ),
            ("空终端集", _run_body(fixture, terminals=[]), 422),
            (
                "非法终端",
                _run_body(fixture, terminals=["mobile"]),
                422,
            ),
            ("samples=0", _run_body(fixture, samples=0), 422),
            ("samples=11", _run_body(fixture, samples=11), 422),
            ("max_attempts=0", _run_body(fixture, max_attempts=0), 422),
            ("max_attempts=6", _run_body(fixture, max_attempts=6), 422),
        ]
        for label, invalid_body, expected in invalid_cases:
            response = client.post("/api/v1/runs", json=invalid_body)
            assert response.status_code == expected, (label, response.text)
            assert response.json().get("detail"), label
            with SessionLocal() as db:
                assert _job_count(db, fixture.workbench_id) == before, (
                    f"{label} 不应创建 job"
                )

        # 非法请求失败后，同一 Idempotency-Key 仍可正常创建（key 不被烧掉）。
        retry_key = f"a6-key-{unique_tag()}"
        bad = client.post(
            "/api/v1/runs",
            json=_run_body(fixture, question_ids=[str(uuid.uuid4())]),
            headers={"Idempotency-Key": retry_key},
        )
        assert bad.status_code == 404, bad.text
        good = client.post(
            "/api/v1/runs",
            json=_run_body(fixture),
            headers={"Idempotency-Key": retry_key},
        )
        assert good.status_code == 202, good.text
        assert _wait_job(client, good.json()["job_id"])["status"] == "succeeded"


# ---------------------------------------------------------------------------
# 2. 幂等：头优先、body key、顺序重复回查、快照不翻倍
# ---------------------------------------------------------------------------


def test_idempotency_key_header_priority_and_duplicate_requery():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收幂等")

    key = f"a6-idem-{unique_tag()}"
    body = _run_body(fixture, samples=1)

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
        assert job["total"] == 1 and job["completed"] == 1
        with SessionLocal() as db:
            assert len(_snapshot_ids(db, job_id)) == 1, "重复提交不得让快照翻倍"

        # body idempotency_key 生效。
        body_key = f"a6-body-{unique_tag()}"
        body_with_key = _run_body(fixture, idempotency_key=body_key)
        body_first = client.post("/api/v1/runs", json=body_with_key)
        assert body_first.status_code == 202, body_first.text
        body_second = client.post("/api/v1/runs", json=body_with_key)
        assert body_second.status_code == 200, body_second.text
        assert body_first.json()["job_id"] == body_second.json()["job_id"]
        _wait_job(client, body_first.json()["job_id"])

        # 头优先：同一头 + 不同 body key 仍命中同一个 job。
        header_key = f"a6-header-{unique_tag()}"
        header_first = client.post(
            "/api/v1/runs",
            json=_run_body(fixture, idempotency_key=f"ignored-{unique_tag()}"),
            headers={"Idempotency-Key": header_key},
        )
        assert header_first.status_code == 202, header_first.text
        header_second = client.post(
            "/api/v1/runs",
            json=_run_body(fixture, idempotency_key=f"other-{unique_tag()}"),
            headers={"Idempotency-Key": header_key},
        )
        assert header_second.status_code == 200, header_second.text
        assert header_first.json()["job_id"] == header_second.json()["job_id"]

        # 头优先时被忽略的 body key 不占用；单独用它提交应创建新 job。
        ignored_key = f"a6-ignored-{unique_tag()}"
        ignored_first = client.post(
            "/api/v1/runs",
            json=_run_body(fixture, idempotency_key=ignored_key),
            headers={"Idempotency-Key": f"a6-takeover-{unique_tag()}"},
        )
        assert ignored_first.status_code == 202, ignored_first.text
        ignored_second = client.post(
            "/api/v1/runs", json=_run_body(fixture, idempotency_key=ignored_key)
        )
        assert ignored_second.status_code == 202, ignored_second.text
        assert ignored_first.json()["job_id"] != ignored_second.json()["job_id"]

        for job in (
            header_first.json()["job_id"],
            ignored_first.json()["job_id"],
            ignored_second.json()["job_id"],
        ):
            assert _wait_job(client, job)["status"] == "succeeded"


# ---------------------------------------------------------------------------
# 3. Job 状态机：终态 retry 409、取消幂等、事件边合法
# ---------------------------------------------------------------------------


def test_job_state_machine_terminal_retry_409_and_cancel_idempotent():
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收状态机")

    with TestClient(app) as client:
        created = _submit(client, fixture)
        job_id = created["job_id"]
        succeeded = _wait_job(client, job_id)
        assert succeeded["status"] == "succeeded"

        with SessionLocal() as db:
            events_before = _job_events(db, job_id)

        # 终态 retry：succeeded 必须 409，且不得写事件/改 attempts。
        retry = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retry.status_code == 409, retry.text
        assert retry.json().get("detail")
        with SessionLocal() as db:
            job = db.get(models.Job, job_id)
            assert job.status == "succeeded"
            assert job.attempts == 1
            assert len(_job_events(db, job_id)) == len(events_before)

        # 取消终态：幂等返回当前状态，不产生 cancelled 事件。
        for _ in range(2):
            cancelled = client.post(f"/api/v1/runs/{created['run_id']}/cancel")
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["status"] == "succeeded"
        assert client.post(f"/api/v1/jobs/{job_id}/cancel").json()["status"] == (
            "succeeded"
        )
        with SessionLocal() as db:
            assert all(
                event.to_status != "cancelled" for event in _job_events(db, job_id)
            )

        # 成功 job 的迁移事件必须是 pending→running→succeeded。
        with SessionLocal() as db:
            events = _job_events(db, job_id)
            pairs = [(event.from_status, event.to_status) for event in events]
            assert pairs == [("pending", "running"), ("running", "succeeded")]
            assert events[-1].message and "completed 1/1" in events[-1].message
            assert all(pair in ALLOWED_EDGES for pair in pairs)

        # cancelled / pending 的 retry 同样 409；pending 可取消且只写一次事件。
        with SessionLocal() as db:
            cancelled_job, _ = _manual_job(db, fixture, status="cancelled", progress=0)
            pending_job, _ = _manual_job(db, fixture, status="pending", progress=0)
        assert client.post(f"/api/v1/jobs/{cancelled_job.id}/retry").status_code == 409
        assert client.post(f"/api/v1/jobs/{pending_job.id}/retry").status_code == 409

        cancel_pending = client.post(f"/api/v1/jobs/{pending_job.id}/cancel")
        assert cancel_pending.status_code == 200, cancel_pending.text
        assert cancel_pending.json()["status"] == "cancelled"
        cancel_again = client.post(f"/api/v1/jobs/{pending_job.id}/cancel")
        assert cancel_again.status_code == 200
        assert cancel_again.json()["status"] == "cancelled"
        with SessionLocal() as db:
            pairs = [
                (event.from_status, event.to_status)
                for event in _job_events(db, pending_job.id)
            ]
            assert pairs == [("pending", "cancelled")]
        assert client.post(f"/api/v1/jobs/{pending_job.id}/retry").status_code == 409


# ---------------------------------------------------------------------------
# 4. 取消：不再新增快照、进度保留实际百分比
# ---------------------------------------------------------------------------


def test_cancel_stops_new_snapshots_and_keeps_progress(monkeypatch):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收取消")
    _install_engine(monkeypatch, delay=0.2)

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=6)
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
        time.sleep(0.3)
        with SessionLocal() as db:
            second_ids = _snapshot_ids(db, job_id)
        assert first_ids == second_ids, "取消后仍新增了快照"
        completed = len(second_ids)
        assert 1 <= completed < 6

        job = client.get(f"/api/v1/jobs/{job_id}").json()
        assert job["status"] == "cancelled"
        assert job["completed"] == completed
        assert job["progress"] == int(completed / 6 * 100), "cancelled 保留实际百分比"

        run = client.get(f"/api/v1/runs/{created['run_id']}").json()
        assert run["status"] == "cancelled"
        assert run["completed_samples"] == completed

        again = client.post(f"/api/v1/jobs/{job_id}/cancel")
        assert again.status_code == 200
        assert again.json()["status"] == "cancelled"
        with SessionLocal() as db:
            cancelled_events = [
                event
                for event in _job_events(db, job_id)
                if event.to_status == "cancelled"
            ]
            assert len(cancelled_events) == 1, "重复 cancel 不得重复写事件"


# ---------------------------------------------------------------------------
# 5. 重试：保留已成功 snapshot.id、补缺失格
# ---------------------------------------------------------------------------


def test_retry_preserves_succeeded_snapshots_and_backfills_missing_slots(
    monkeypatch,
):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收重试")
    calls = _install_engine(monkeypatch, fail_calls=(2,))

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=2)
        job_id = created["job_id"]
        failed = _wait_job(client, job_id)
        assert failed["status"] == "failed"
        assert (failed["completed"], failed["failed"], failed["total"]) == (1, 1, 2)
        assert calls["count"] == 2
        with SessionLocal() as db:
            original_ids = _snapshot_ids(db, job_id)
            events_before = len(_job_events(db, job_id))
        assert len(original_ids) == 1

        monkeypatch.setattr(jobs_service, "_generate", calls["original"])
        retried = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "pending"
        assert retried.json()["attempts"] == 2
        assert retried.json()["completed"] == 1
        assert retried.json()["failed"] == 0
        assert retried.json()["error_code"] is None
        assert retried.json()["error_message"] is None

        succeeded = _wait_job(client, job_id)
        assert succeeded["status"] == "succeeded", succeeded
        assert succeeded["completed"] == 2 and succeeded["failed"] == 0
        assert succeeded["progress"] == 100
        with SessionLocal() as db:
            final_ids = _snapshot_ids(db, job_id)
            events = _job_events(db, job_id)
        assert len(final_ids) == 2
        assert original_ids <= final_ids, "重试重写了已成功快照"
        assert all(event.to_status != "cancelled" for event in events)
        pairs = [(event.from_status, event.to_status) for event in events]
        assert len(events) > events_before
        assert ("failed", "pending") in pairs
        assert pairs[-1] == ("running", "succeeded")
        assert all(pair in ALLOWED_EDGES for pair in pairs)

        run = client.get(f"/api/v1/runs/{job_id}").json()
        assert run["status"] == "succeeded"
        assert run["completed_samples"] == 2
        assert run["failed_samples"] == 0


# ---------------------------------------------------------------------------
# 6. attempts 上限 409
# ---------------------------------------------------------------------------


def test_retry_409_after_attempts_exhausted(monkeypatch):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收尝试上限")
    _install_engine(monkeypatch, fail_all=True)

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=1, max_attempts=2)
        job_id = created["job_id"]
        first = _wait_job(client, job_id)
        assert first["status"] == "failed"
        assert first["attempts"] == 1

        retry = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retry.status_code == 200, retry.text
        assert retry.json()["attempts"] == 2
        second = _wait_job(client, job_id)
        assert second["status"] == "failed"
        assert second["attempts"] == 2
        assert second["error_message"] and "completed 0/1, failed 1" in (
            second["error_message"]
        )

        exhausted = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert exhausted.status_code == 409, exhausted.text
        assert exhausted.json().get("detail")
        with SessionLocal() as db:
            job = db.get(models.Job, job_id)
            assert job.attempts == 2
            assert _snapshot_ids(db, job_id) == set()


# ---------------------------------------------------------------------------
# 7. STALE：心跳超时 → failed/STALE，可 retry 回 pending/succeeded
# ---------------------------------------------------------------------------


def test_stale_job_is_failed_on_read_and_retry_succeeds():
    stale_at = datetime.now(timezone.utc) - timedelta(minutes=6)
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收STALE")
        job, run = _manual_job(
            db,
            fixture,
            status="running",
            heartbeat_at=stale_at,
            started_at=stale_at,
        )
        job_id = job.id

    with TestClient(app) as client:
        job_payload = client.get(f"/api/v1/jobs/{job_id}")
        assert job_payload.status_code == 200, job_payload.text
        job_data = job_payload.json()
        assert job_data["status"] == "failed"
        assert job_data["error_code"] == "STALE"
        assert "completed 0/1" in (job_data["error_message"] or "")
        assert job_data["progress"] == 100
        assert job_data["finished_at"] is not None

        run_payload = client.get(f"/api/v1/runs/{run.id}")
        assert run_payload.status_code == 200, run_payload.text
        run_data = run_payload.json()
        assert run_data["status"] == "failed"
        assert run_data["error_code"] == "STALE"
        assert run_data["error_message"] == job_data["error_message"]

        with SessionLocal() as db:
            pairs = [
                (event.from_status, event.to_status)
                for event in _job_events(db, job_id)
            ]
            assert pairs == [("running", "failed")]
            assert all(pair in ALLOWED_EDGES for pair in pairs)

        retried = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "pending"
        assert retried.json()["attempts"] == 2
        succeeded = _wait_job(client, job_id)
        assert succeeded["status"] == "succeeded", succeeded
        assert succeeded["completed"] == 1
        with SessionLocal() as db:
            assert len(_snapshot_ids(db, job_id)) == 1

        # cancel 路径同样要识别 STALE：先失败标记，再按终态幂等返回。
        with SessionLocal() as db:
            stale_job, _ = _manual_job(
                db,
                fixture,
                status="running",
                heartbeat_at=stale_at,
                started_at=stale_at,
            )
        stale_cancel = client.post(f"/api/v1/jobs/{stale_job.id}/cancel")
        assert stale_cancel.status_code == 200, stale_cancel.text
        assert stale_cancel.json()["status"] == "failed"
        assert stale_cancel.json()["error_code"] == "STALE"


# ---------------------------------------------------------------------------
# 8. 部分成功：job 失败、计数说明、指标 sample_count=成功快照数
# ---------------------------------------------------------------------------


def test_partial_success_reports_counts_and_sample_count(monkeypatch):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收部分成功")
    _install_engine(monkeypatch, fail_calls=(2,))

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=2)
        job_id = created["job_id"]
        job = _wait_job(client, job_id)
        assert job["status"] == "failed"
        assert (job["completed"], job["failed"], job["total"]) == (1, 1, 2)
        assert job["progress"] == 100
        assert "completed 1/2, failed 1" in (job["error_message"] or "")

        run = client.get(f"/api/v1/runs/{created['run_id']}").json()
        assert run["status"] == "failed"
        assert run["completed_samples"] == 1
        assert run["failed_samples"] == 1
        assert "completed 1/2, failed 1" in (run["error_message"] or "")

        metrics = client.get(
            f"/api/v1/runs/{created['run_id']}/metrics",
            params={"dimension": "all"},
        )
        assert metrics.status_code == 200, metrics.text
        payload = metrics.json()
        assert payload["brand_name"] == fixture.self_brand
        assert set(payload["metrics"]) == {
            "visibility_score",
            "mention_rate",
            "top1_rate",
            "top3_rate",
        }
        assert all(
            item["sample_count"] == 1 for item in payload["metrics"].values()
        )

        with SessionLocal() as db:
            snapshots = db.scalars(
                select(models.Snapshot).where(models.Snapshot.run_id == job_id)
            ).all()
            assert len(snapshots) == 1, "失败样本不得写快照"
        assert snapshots[0].sample_index == 0

        # 指标可由唯一成功快照独立重算。
        snapshot_payloads = _api_snapshot_payloads(client, created["run_id"])
        expected = recompute_run_metrics(snapshot_payloads, fixture.self_brand)
        for name, metric in payload["metrics"].items():
            assert metric["value"] == expected[name], name
            assert metric["sample_count"] == expected["sample_count"] == 1

        with SessionLocal() as db:
            last = _job_events(db, job_id)[-1]
            assert (last.from_status, last.to_status) == ("running", "failed")
            assert "completed 1/2, failed 1" in (last.message or "")


# ---------------------------------------------------------------------------
# 8b. 单样本落库失败必须整体回滚（不允许半快照）
# ---------------------------------------------------------------------------


def test_failed_snapshot_write_rolls_back_atomically(monkeypatch):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收原子性")
    state = _install_failing_persist(monkeypatch)

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=1)
        job = _wait_job(client, created["job_id"])
        assert job["status"] == "failed"
        assert (job["completed"], job["failed"]) == (0, 1)
        assert state["count"] == 1
        with SessionLocal() as db:
            assert _snapshot_ids(db, created["run_id"]) == set()
            child_counts = {
                "recommendations": db.scalar(
                    select(func.count())
                    .select_from(models.Recommendation)
                    .join(
                        models.Snapshot,
                        models.Recommendation.snapshot_id == models.Snapshot.id,
                    )
                    .where(models.Snapshot.run_id == created["run_id"])
                ),
                "citations": db.scalar(
                    select(func.count())
                    .select_from(models.Citation)
                    .join(
                        models.Snapshot,
                        models.Citation.snapshot_id == models.Snapshot.id,
                    )
                    .where(models.Snapshot.run_id == created["run_id"])
                ),
                "retrieval_traces": db.scalar(
                    select(func.count())
                    .select_from(models.RetrievalTrace)
                    .join(
                        models.Snapshot,
                        models.RetrievalTrace.snapshot_id == models.Snapshot.id,
                    )
                    .where(models.Snapshot.run_id == created["run_id"])
                ),
            }
        assert child_counts == {
            "recommendations": 0,
            "citations": 0,
            "retrieval_traces": 0,
        }


# ---------------------------------------------------------------------------
# 9. 指标：维度、422、空维度、CI 口径、独立重算
# ---------------------------------------------------------------------------


def test_metrics_dimensions_ci_and_snapshot_recompute():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收指标")

    with TestClient(app) as client:
        created = _submit(
            client,
            fixture,
            engines=["engine_a", "engine_b"],
            terminals=["web"],
            samples=1,
        )
        job = _wait_job(client, created["job_id"])
        assert job["status"] == "succeeded", job
        run_id = created["run_id"]

        expected_counts = {
            "all": 2,
            "engine:engine_a": 1,
            "engine:engine_b": 1,
            "terminal:web": 2,
        }
        metrics_by_dimension: dict[str, dict] = {}
        for dimension, count in expected_counts.items():
            response = client.get(
                f"/api/v1/runs/{run_id}/metrics", params={"dimension": dimension}
            )
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["run_id"] == run_id
            assert payload["brand_name"] == fixture.self_brand
            metrics = payload["metrics"]
            assert set(metrics) == {
                "visibility_score",
                "mention_rate",
                "top1_rate",
                "top3_rate",
            }, dimension
            for name, metric in metrics.items():
                assert metric["metric_name"] == name
                assert metric["sample_count"] == count, (dimension, name)
                assert 0.0 <= metric["value"] <= 100.0
                assert 0.0 <= metric["ci_low"] <= metric["value"] <= metric[
                    "ci_high"
                ] <= 100.0
                assert round(metric["value"], 1) == metric["value"]
                if count <= 1:
                    assert metric["ci_low"] == metric["ci_high"] == metric[
                        "value"
                    ], f"{dimension}/{name} n<=1 区间必须等于点估计"
            metrics_by_dimension[dimension] = metrics

            twice = client.get(
                f"/api/v1/runs/{run_id}/metrics", params={"dimension": dimension}
            )
            assert twice.json()["metrics"] == metrics, "同一数据两次读取必须一致"

        assert client.get(
            f"/api/v1/runs/{run_id}/metrics",
            params={"dimension": "engine:engine_v"},
        ).json()["metrics"] == {}
        assert client.get(
            f"/api/v1/runs/{run_id}/metrics",
            params={"dimension": "terminal:app"},
        ).json()["metrics"] == {}
        for dimension in ("engine:engine_x", "terminal:mobile", "ALL", "all "):
            invalid = client.get(
                f"/api/v1/runs/{run_id}/metrics",
                params={"dimension": dimension},
            )
            assert invalid.status_code == 422, (dimension, invalid.text)

        # 独立重算：只用快照详情 + A6 自带计分规则。
        payloads = _api_snapshot_payloads(client, run_id)
        assert len(payloads) == 2
        subsets = {
            "all": payloads,
            "engine:engine_a": [
                item for item in payloads if item["engine"] == "engine_a"
            ],
            "engine:engine_b": [
                item for item in payloads if item["engine"] == "engine_b"
            ],
            "terminal:web": [
                item for item in payloads if item["terminal"] == "web"
            ],
        }
        for dimension, subset in subsets.items():
            expected = recompute_run_metrics(subset, fixture.self_brand)
            for name, metric in metrics_by_dimension[dimension].items():
                assert metric["value"] == expected[name], (dimension, name)
                assert metric["sample_count"] == expected["sample_count"]

        # sample_count 与快照列表过滤后的 total 一致。
        engine_a_list = client.get(
            f"/api/v1/runs/{run_id}/snapshots",
            params={"engine": "engine_a"},
        ).json()
        assert engine_a_list["total"] == 1


# ---------------------------------------------------------------------------
# 10. 多采样：bootstrap CI 落在 0..100、可复现、混合样本区间跨过点估计
# ---------------------------------------------------------------------------


def test_multi_sample_bootstrap_ci_is_reproducible(monkeypatch):
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收区间")
    self_brand = fixture.self_brand

    def drop_self_on_second_sample(_engine_id, request, result):
        if request.sample_index != 1:
            return result
        keep = [item for item in result.recommendations if item.brand != self_brand]
        return result.model_copy(update={"recommendations": keep})

    _install_engine(monkeypatch, transform=drop_self_on_second_sample)

    with TestClient(app) as client:
        created = _submit(client, fixture, samples=2)
        job = _wait_job(client, created["job_id"])
        assert job["status"] == "succeeded", job
        run_id = created["run_id"]

        payloads = _api_snapshot_payloads(client, run_id)
        assert len(payloads) == 2
        per_snapshot = [
            recompute_run_metrics([payload], self_brand)["visibility_score"]
            for payload in payloads
        ]
        assert per_snapshot[0] != per_snapshot[1], (
            f"注入的混合样本未产生不同得分：{per_snapshot}"
        )

        first = client.get(
            f"/api/v1/runs/{run_id}/metrics", params={"dimension": "all"}
        )
        assert first.status_code == 200, first.text
        metrics = first.json()["metrics"]
        expected = recompute_run_metrics(payloads, self_brand)
        for name, metric in metrics.items():
            assert metric["sample_count"] == 2
            assert metric["value"] == expected[name], name
            assert 0.0 <= metric["ci_low"] <= metric["value"] <= metric[
                "ci_high"
            ] <= 100.0
            assert metric["ci_low"] < metric["value"] < metric["ci_high"], (
                f"{name} 多采样区间未跨过点估计：{metric}"
            )

        second = client.get(
            f"/api/v1/runs/{run_id}/metrics", params={"dimension": "all"}
        )
        assert second.json()["metrics"] == metrics, "固定种子必须复现同一区间"


# ---------------------------------------------------------------------------
# 11. 快照列表：分页、过滤、排序、self rank/cited 与详情一致、404
# ---------------------------------------------------------------------------


def test_run_snapshots_pagination_filters_order_and_detail_consistency():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收快照列表")

    with TestClient(app) as client:
        second_text = f"A6 第二问题-{unique_tag()}"
        second_question = client.post(
            "/api/v1/questions",
            json={
                "workbench_id": fixture.workbench_id,
                "text": second_text,
                "intent": "对比词",
            },
        )
        assert second_question.status_code == 201, second_question.text
        second_question_id = second_question.json()["question_id"]

        created = _submit(
            client,
            fixture,
            question_ids=[fixture.question_id, second_question_id],
            engines=["engine_a", "engine_b", "engine_c"],
            terminals=["web", "app"],
            samples=1,
        )
        job = _wait_job(client, created["job_id"])
        assert job["status"] == "succeeded", job
        assert job["total"] == 12
        assert job["progress"] == 100
        assert job["completed"] == 12 and job["failed"] == 0
        run_id = created["run_id"]

        full = client.get(
            f"/api/v1/runs/{run_id}/snapshots", params={"limit": 100}
        )
        assert full.status_code == 200, full.text
        page = full.json()
        assert page["total"] == 12 and len(page["items"]) == 12
        items = page["items"]
        expected_fields = {
            "snapshot_id",
            "question_id",
            "question",
            "engine",
            "terminal",
            "sample_index",
            "answer_excerpt",
            "self_brand_rank",
            "self_brand_cited",
            "created_at",
        }
        for item in items:
            assert set(item) == expected_fields
            assert len(item["answer_excerpt"]) <= 200
            assert item["question"] in (fixture.question_text, second_text)
        assert any(item["self_brand_rank"] is not None for item in items)

        order_keys = [
            (
                item["engine"],
                item["terminal"],
                item["question_id"],
                item["sample_index"],
            )
            for item in items
        ]
        assert order_keys == sorted(order_keys), "快照列表排序不符合契约 02 §3"
        assert len({item["snapshot_id"] for item in items}) == 12

        # self_brand_rank/cited 与快照详情一致。
        for item in items:
            detail = client.get(f"/api/v1/snapshots/{item['snapshot_id']}")
            assert detail.status_code == 200, detail.text
            payload = detail.json()
            assert payload["run_id"] == run_id
            assert payload["question"] == item["question"]
            assert payload["engine"] == item["engine"]
            assert payload["terminal"] == item["terminal"]
            assert payload["sample_index"] == item["sample_index"]
            assert item["answer_excerpt"] == payload["answer"][:200]
            best = _best_self_recommendation(payload, fixture.self_brand)
            if best is None:
                assert item["self_brand_rank"] is None
                assert item["self_brand_cited"] is False
            else:
                assert item["self_brand_rank"] == best["rank"]
                assert item["self_brand_cited"] == best["cited"]
        validate_snapshot(
            client.get(f"/api/v1/snapshots/{items[0]['snapshot_id']}").json()
        )

        # 过滤。
        for params, expected_total in (
            ({"engine": "engine_b"}, 4),
            ({"terminal": "app"}, 6),
            ({"question_id": second_question_id}, 6),
            (
                {
                    "engine": "engine_b",
                    "terminal": "app",
                    "question_id": second_question_id,
                },
                1,
            ),
            ({"engine": "engine_v"}, 0),
        ):
            filtered = client.get(
                f"/api/v1/runs/{run_id}/snapshots", params=params
            )
            assert filtered.status_code == 200, filtered.text
            assert filtered.json()["total"] == expected_total, params

        # 分页拼接等于完整列表。
        pages = []
        for offset in (0, 4, 8):
            page_response = client.get(
                f"/api/v1/runs/{run_id}/snapshots",
                params={"limit": 4, "offset": offset},
            )
            assert page_response.status_code == 200
            payload = page_response.json()
            assert payload["total"] == 12
            pages.extend(payload["items"])
        assert [item["snapshot_id"] for item in pages] == [
            item["snapshot_id"] for item in items
        ]

        for params in (
            {"limit": 0},
            {"limit": 101},
            {"offset": -1},
        ):
            invalid = client.get(
                f"/api/v1/runs/{run_id}/snapshots", params=params
            )
            assert invalid.status_code == 422, (params, invalid.text)

        assert client.get(
            f"/api/v1/runs/{uuid.uuid4()}/snapshots"
        ).status_code == 404


# ---------------------------------------------------------------------------
# 12. 漏斗：候选/引用口径与快照证据一致、分母 0、404
# ---------------------------------------------------------------------------


def test_funnel_matches_snapshot_evidence_and_zero_denominator():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收漏斗")
        self_brand = fixture.self_brand
        competitor = fixture.competitor_brand
        run = _add_manual_run(
            db,
            fixture,
            total_samples=3,
            snapshots=[
                # 候选 + 引用（citation 命中本品别名）
                {
                    "selected": {0, 1},
                    "cited": {0},
                    "citation_index": 0,
                    "recommendations": [(self_brand, 1, True)],
                },
                # 候选但未引用（citation 是竞品片段）
                {
                    "selected": {0, 1},
                    "cited": set(),
                    "citation_index": 1,
                    "recommendations": [(competitor, 1, True)],
                },
                # 非候选，但本品 recommendation 标记 cited=true
                {
                    "selected": {1},
                    "cited": set(),
                    "citation_index": 1,
                    "recommendations": [(self_brand, 2, True)],
                },
            ],
        )
        zero_run = _add_manual_run(
            db,
            fixture,
            total_samples=1,
            snapshots=[
                {
                    "selected": {1},
                    "cited": set(),
                    "citation_index": 1,
                    "recommendations": [(competitor, 1, True)],
                }
            ],
        )
        run_id = run.id
        zero_run_id = zero_run.id

    with TestClient(app) as client:
        response = client.get(f"/api/v1/runs/{run_id}/funnel")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["run_id"] == run_id
        assert payload["brand_name"] == self_brand
        assert payload["sample_count"] == 3
        assert payload["candidate_samples"] == 2
        assert payload["cited_candidate_samples"] == 1
        assert payload["metrics"]["recall_rate"]["value"] == 66.7
        assert payload["metrics"]["citation_conversion_rate"]["value"] == 50.0
        assert payload["metrics"]["recall_rate"]["sample_count"] == 3
        for metric in payload["metrics"].values():
            assert 0.0 <= metric["ci_low"] <= metric["value"] <= metric[
                "ci_high"
            ] <= 100.0
        again = client.get(f"/api/v1/runs/{run_id}/funnel")
        assert again.json()["metrics"] == payload["metrics"]

        # 用快照详情独立核对候选/引用口径（设计 5.2 / 契约 02 §3）。
        aliases = [self_brand]
        candidate_samples = 0
        cited_candidate_samples = 0
        for snapshot_payload in _api_snapshot_payloads(client, run_id):
            chunk_text = {
                item["chunk_id"]: item.get("chunk_text") or ""
                for item in snapshot_payload["trace"]
            }
            candidate = any(
                item["selected"]
                and _hits_alias(item.get("chunk_text") or "", aliases)
                for item in snapshot_payload["trace"]
            )
            cited = any(
                _hits_alias(chunk_text.get(item["chunk_id"], ""), aliases)
                for item in snapshot_payload["citations"]
            ) or any(
                item["brand"] == self_brand and item["cited"]
                for item in snapshot_payload["recommendations"]
            )
            candidate_samples += 1 if candidate else 0
            cited_candidate_samples += 1 if (candidate and cited) else 0
        assert candidate_samples == payload["candidate_samples"]
        assert cited_candidate_samples == payload["cited_candidate_samples"]

        zero = client.get(f"/api/v1/runs/{zero_run_id}/funnel")
        assert zero.status_code == 200, zero.text
        zero_payload = zero.json()
        assert zero_payload["sample_count"] == 1
        assert zero_payload["candidate_samples"] == 0
        assert zero_payload["cited_candidate_samples"] == 0
        assert zero_payload["metrics"]["recall_rate"]["value"] == 0.0
        assert zero_payload["metrics"]["citation_conversion_rate"]["value"] == 0.0
        assert (
            zero_payload["metrics"]["citation_conversion_rate"]["sample_count"] == 0
        )

        # 漏斗只读：两次计算都不应写 metric_results（契约 02 §3）。
        with SessionLocal() as db:
            funnel_rows = db.scalar(
                select(func.count())
                .select_from(models.MetricResult)
                .where(models.MetricResult.run_id.in_([run_id, zero_run_id]))
            )
        assert funnel_rows == 0, "GET /funnel 不应落 metric_results"

        assert client.get(
            f"/api/v1/runs/{uuid.uuid4()}/funnel"
        ).status_code == 404


# ---------------------------------------------------------------------------
# 13. 问题集：409/import 跳过/非法 intent/单事务/分页
# ---------------------------------------------------------------------------


def test_questions_crud_import_transaction_and_pagination():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收问题集")

    with TestClient(app) as client:
        created_texts = [f"A6 问题-{unique_tag()}" for _ in range(3)]
        intents = ["场景词", "对比词", "品牌词"]
        for text, intent in zip(created_texts, intents):
            response = client.post(
                "/api/v1/questions",
                json={
                    "workbench_id": fixture.workbench_id,
                    "text": text,
                    "intent": intent,
                },
            )
            assert response.status_code == 201, response.text
            assert response.json()["text"] == text
            assert response.json()["intent"] == intent

        duplicate = client.post(
            "/api/v1/questions",
            json={
                "workbench_id": fixture.workbench_id,
                "text": created_texts[0],
                "intent": "通用词",
            },
        )
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json().get("detail")

        for bad_body in (
            {
                "workbench_id": fixture.workbench_id,
                "text": "   ",
                "intent": "场景词",
            },
            {
                "workbench_id": fixture.workbench_id,
                "text": f"A6 bad intent {unique_tag()}",
                "intent": "其它词",
            },
            {
                "workbench_id": f"missing-{unique_tag()}",
                "text": f"A6 missing wb {unique_tag()}",
                "intent": "场景词",
            },
        ):
            response = client.post("/api/v1/questions", json=bad_body)
            assert response.status_code == 422 or response.status_code == 404
            assert response.json().get("detail")
        assert client.get(
            "/api/v1/questions", params={"workbench_id": f"missing-{unique_tag()}"}
        ).status_code == 404
        assert (
            client.get(
                "/api/v1/questions",
                params={"workbench_id": fixture.workbench_id, "intent": "其它词"},
            ).status_code
            == 422
        )

        imported_texts = [f"A6 导入-{unique_tag()}", f"A6 导入-{unique_tag()}"]
        imported = client.post(
            "/api/v1/questions/import",
            json={
                "workbench_id": fixture.workbench_id,
                "questions": [
                    {"text": fixture.question_text, "intent": "通用词"},
                    {"text": imported_texts[0], "intent": "对比词"},
                    {"text": imported_texts[0], "intent": "品牌词"},
                    {"text": imported_texts[1], "intent": "场景词"},
                ],
            },
        )
        assert imported.status_code == 200, imported.text
        assert imported.json() == {"created": 2, "skipped": 2, "total": 4}

        # 单事务：第二条空白 text 触发 422 时，第一条合法问题也不得落库。
        transient_text = f"A6 事务-{unique_tag()}"
        failed_import = client.post(
            "/api/v1/questions/import",
            json={
                "workbench_id": fixture.workbench_id,
                "questions": [
                    {"text": transient_text, "intent": "场景词"},
                    {"text": "   ", "intent": "场景词"},
                ],
            },
        )
        assert failed_import.status_code == 422, failed_import.text
        all_questions = client.get(
            "/api/v1/questions",
            params={"workbench_id": fixture.workbench_id, "limit": 100},
        ).json()
        assert transient_text not in {item["text"] for item in all_questions["items"]}
        assert all_questions["total"] == 6  # 1 初始 + 3 创建 + 2 导入
        assert client.post(
            "/api/v1/questions/import",
            json={
                "workbench_id": f"missing-{unique_tag()}",
                "questions": [{"text": "A6", "intent": "通用词"}],
            },
        ).status_code == 404

        # 分页与稳定排序。
        full = client.get(
            "/api/v1/questions",
            params={"workbench_id": fixture.workbench_id, "limit": 100},
        ).json()
        assert [item["text"] for item in full["items"]][0] == fixture.question_text
        collected = []
        for offset in (0, 2, 4):
            page = client.get(
                "/api/v1/questions",
                params={
                    "workbench_id": fixture.workbench_id,
                    "limit": 2,
                    "offset": offset,
                },
            ).json()
            assert page["total"] == 6
            collected.extend(page["items"])
        assert [item["question_id"] for item in collected] == [
            item["question_id"] for item in full["items"]
        ]

        filtered = client.get(
            "/api/v1/questions",
            params={
                "workbench_id": fixture.workbench_id,
                "intent": "对比词",
                "limit": 100,
            },
        ).json()
        assert filtered["total"] == 2
        assert all(item["intent"] == "对比词" for item in filtered["items"])


# ---------------------------------------------------------------------------
# 14. 工作台：字段、分页、空本品/0 问题
# ---------------------------------------------------------------------------


def _find_workbench_entries(client: TestClient, ids: set[str]) -> dict[str, dict]:
    first = client.get(
        "/api/v1/workbenches", params={"limit": 100, "offset": 0}
    )
    assert first.status_code == 200, first.text
    total = first.json()["total"]
    found: dict[str, dict] = {}
    offset = max(total - 100, 0)
    while True:
        page = client.get(
            "/api/v1/workbenches", params={"limit": 100, "offset": offset}
        )
        assert page.status_code == 200, page.text
        for item in page.json()["items"]:
            if item["workbench_id"] in ids:
                found[item["workbench_id"]] = item
        if len(found) == len(ids) or offset == 0:
            break
        offset = max(offset - 100, 0)
    return found


def test_workbenches_fields_pagination_and_empty_workbench():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA验收工作台")
        no_self = create_qa_fixture(
            db,
            prefix="QA验收工作台无本品",
            brand_specs=[("QA竞品-{tag}", ["QA竞品-{tag}"], False)],
        )
        bare = models.Workbench(name=f"QA验收空工作台-{unique_tag()}")
        db.add(bare)
        db.commit()
        fixture_name = db.get(models.Workbench, fixture.workbench_id).name
        no_self_name = db.get(models.Workbench, no_self.workbench_id).name
        bare_id = bare.id
        bare_name = bare.name
        assert no_self.self_brand is None

    with TestClient(app) as client:
        first = client.get("/api/v1/workbenches")
        assert first.status_code == 200, first.text
        payload = first.json()
        assert payload["total"] >= 3
        assert len(payload["items"]) == min(20, payload["total"])
        for item in payload["items"]:
            assert set(item) == {
                "workbench_id",
                "name",
                "self_brand_name",
                "question_count",
                "latest_corpus_version_id",
                "created_at",
                "role",
            }
            assert item["role"] == "system_admin"
            _parse_ts(item["created_at"])

        # 排序 created_at asc, id asc。
        page = client.get(
            "/api/v1/workbenches", params={"limit": 100, "offset": 0}
        ).json()
        keys = [(_parse_ts(item["created_at"]), item["workbench_id"]) for item in page["items"]]
        assert keys == sorted(keys), "工作台列表排序不符合契约 02 §3"

        # 分页拼接。
        p1 = client.get(
            "/api/v1/workbenches", params={"limit": 3, "offset": 0}
        ).json()
        p2 = client.get(
            "/api/v1/workbenches", params={"limit": 3, "offset": 3}
        ).json()
        p6 = client.get(
            "/api/v1/workbenches", params={"limit": 6, "offset": 0}
        ).json()
        assert [item["workbench_id"] for item in p1["items"] + p2["items"]] == [
            item["workbench_id"] for item in p6["items"]
        ]
        for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
            assert client.get("/api/v1/workbenches", params=params).status_code == 422

        entries = _find_workbench_entries(
            client, {fixture.workbench_id, no_self.workbench_id, bare_id}
        )
        assert set(entries) == {fixture.workbench_id, no_self.workbench_id, bare_id}

        own = entries[fixture.workbench_id]
        assert own["name"] == fixture_name
        assert own["self_brand_name"] == fixture.self_brand
        assert own["question_count"] == 1
        assert own["latest_corpus_version_id"] == fixture.version_id

        missing_self = entries[no_self.workbench_id]
        assert missing_self["name"] == no_self_name
        assert missing_self["self_brand_name"] is None
        assert missing_self["question_count"] == 1
        assert missing_self["latest_corpus_version_id"] == no_self.version_id

        empty = entries[bare_id]
        assert empty["name"] == bare_name
        assert empty["self_brand_name"] is None
        assert empty["question_count"] == 0
        assert empty["latest_corpus_version_id"] is None


# ---------------------------------------------------------------------------
# 15. 未知资源统一 404（列表端点无 404 语义，见矩阵 §2）
# ---------------------------------------------------------------------------


def test_unknown_resources_return_404():
    missing = str(uuid.uuid4())
    with TestClient(app) as client:
        requests = [
            ("GET", f"/api/v1/runs/{missing}", None),
            ("GET", f"/api/v1/runs/{missing}/metrics", None),
            ("GET", f"/api/v1/runs/{missing}/snapshots", None),
            ("GET", f"/api/v1/runs/{missing}/funnel", None),
            ("POST", f"/api/v1/runs/{missing}/cancel", None),
            ("GET", f"/api/v1/jobs/{missing}", None),
            ("POST", f"/api/v1/jobs/{missing}/cancel", None),
            ("POST", f"/api/v1/jobs/{missing}/retry", None),
            ("GET", f"/api/v1/snapshots/{missing}", None),
        ]
        for method, url, body in requests:
            response = client.request(method, url, json=body)
            assert response.status_code == 404, (method, url, response.text)
            assert response.json().get("detail"), (method, url)

        # 404 优先于参数校验：未知 run 的 metrics 即使 dimension 非法也先 404。
        assert client.get(
            f"/api/v1/runs/{missing}/metrics", params={"dimension": "bad"}
        ).status_code == 404