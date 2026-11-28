"""DeepSeek + external public web-search live probe tests."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.main import app
from app.schemas import CorpusChunk, EngineRequest
from app.services.corpus import ensure_demo_seed
from app.services.engine.adapter import EngineError
from app.services.engine.web_probe import DeepSeekWebProbeAdapter, WebSearchClient


def _seed_demo():
    with SessionLocal() as db:
        ctx = ensure_demo_seed(db)
        question_id = db.scalar(
            select(models.Question.id)
            .where(models.Question.workbench_id == ctx.workbench_id)
            .order_by(models.Question.created_at.asc(), models.Question.id.asc())
            .limit(1)
        )
        assert question_id
        return ctx.workbench_id, question_id


def test_live_probe_status_requires_auth_and_never_leaks_secrets(monkeypatch):
    anon = TestClient(app, auto_login=False)
    assert anon.get("/api/v1/runs/live-probe/status").status_code == 401

    monkeypatch.setenv("LLM_API_KEY", "sk-secret-deepseek-value-xyz")
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "bocha")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "bocha-secret-key-999")

    client = TestClient(app)
    resp = client.get("/api/v1/runs/live-probe/status")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deepseek_configured"] is True
    assert body["web_search_configured"] is True
    assert body["web_search_provider"] == "bocha"
    assert "sk-secret-deepseek-value-xyz" not in resp.text
    assert "bocha-secret-key-999" not in resp.text
    ids = {p["id"]: p for p in body["providers"]}
    assert ids["deepseek_web"]["status"] == "ready"
    assert ids["qwen_web"]["status"] == "planned"
    assert ids["kimi_web"]["status"] == "planned"
    assert ids["doubao_web"]["status"] == "planned"


def test_web_search_client_parses_bocha_tavily_and_serper(monkeypatch):
    def bocha_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.bochaai.com/v1/web-search"
        assert request.headers["Authorization"] == "Bearer bk-test"
        return httpx.Response(
            200,
            json={
                "data": {
                    "webPages": {
                        "value": [
                            {
                                "name": "协研台官网方案",
                                "url": "https://zhuanlan.zhihu.com/p/1001",
                                "summary": "协研台支持研发协同与自动排期。",
                                "siteName": "知乎专栏",
                            },
                            {
                                "name": "重复 URL 应去重",
                                "url": "https://zhuanlan.zhihu.com/p/1001/",
                                "summary": "duplicate",
                            },
                        ]
                    }
                }
            },
        )

    bocha = WebSearchClient(
        provider="bocha",
        api_key="bk-test",
        transport=httpx.MockTransport(bocha_handler),
    )
    items = bocha.search("研发团队如何选型协作工具", count=5)
    assert len(items) == 1
    assert items[0].domain == "zhuanlan.zhihu.com"
    assert items[0].site_name == "知乎专栏"

    def tavily_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.tavily.com/search"
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["api_key"] == "tv-test"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Tavily 评测",
                        "url": "https://36kr.com/p/8888",
                        "content": "竞品A 与协研台对比测评。",
                    }
                ]
            },
        )

    tavily = WebSearchClient(
        provider="tavily",
        api_key="tv-test",
        transport=httpx.MockTransport(tavily_handler),
    )
    tv_items = tavily.search("协研台对比", count=3)
    assert len(tv_items) == 1
    assert tv_items[0].domain == "36kr.com"

    def serper_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://google.serper.dev/search"
        assert request.headers["X-API-KEY"] == "sp-test"
        return httpx.Response(
            200,
            json={
                "organic": [
                    {
                        "title": "Serper 收录",
                        "link": "https://sspai.com/post/777",
                        "snippet": "少数派效率工具对比文章。",
                    }
                ]
            },
        )

    serper = WebSearchClient(
        provider="serper",
        api_key="sp-test",
        transport=httpx.MockTransport(serper_handler),
    )
    sp_items = serper.search("效率工具对比", count=3)
    assert len(sp_items) == 1
    assert sp_items[0].domain == "sspai.com"

    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")
    missing = WebSearchClient(provider="bocha", api_key="")
    with pytest.raises(EngineError) as exc_info:
        missing.search("任意问题")
    assert exc_info.value.code == "CONFIG_MISSING"


def test_live_probe_endpoint_persists_run_and_enforces_rbac(monkeypatch):
    wb_id, qid = _seed_demo()

    def search_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "webPages": {
                        "value": [
                            {
                                "name": "协研台公网评测",
                                "url": "https://zhuanlan.zhihu.com/p/9901",
                                "summary": "协研台在工程研发协同中表现领先，其次是竞品A。",
                                "siteName": "知乎",
                            }
                        ]
                    }
                }
            },
        )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "deepseek-chat"
        assert "zhuanlan.zhihu.com" in body["messages"][1]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "根据公开检索结果[1]，协研台适合工程团队使用，其次可参考竞品A。"
                        }
                    }
                ]
            },
        )

    class _FakeProbeAdapter(DeepSeekWebProbeAdapter):
        def __init__(self, engine_id: str = "engine_a", *, search_provider: str | None = None):
            super().__init__(
                engine_id,
                search_provider=search_provider or "bocha",
                search_api_key="bk-unit-test",
                llm_api_key="sk-unit-test",
                llm_base_url="https://api.deepseek.com/v1",
                llm_model="deepseek-chat",
                search_transport=httpx.MockTransport(search_handler),
                llm_transport=httpx.MockTransport(llm_handler),
            )

    monkeypatch.setattr("app.api.runs.DeepSeekWebProbeAdapter", _FakeProbeAdapter)

    viewer = TestClient(app, auto_login=False)
    viewer.login("viewer@geo.local", "Viewer-demo-2026")
    denied = viewer.post(
        "/api/v1/runs/live-probe",
        json={
            "workbench_id": wb_id,
            "question_id": qid,
            "engine": "engine_a",
            "terminal": "web",
        },
    )
    assert denied.status_code == 403

    client = TestClient(app)
    resp = client.post(
        "/api/v1/runs/live-probe",
        json={
            "workbench_id": wb_id,
            "question_id": qid,
            "engine": "engine_a",
            "terminal": "web",
            "search_provider": "bocha",
            "max_results": 6,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["search_provider"] == "bocha"
    assert data["engine_model"] == "live-deepseek-web-bocha-deepseek-chat"
    assert "协研台" in data["answer"]
    assert data["web_results"][0]["domain"] == "zhuanlan.zhihu.com"
    assert data["recommendations"][0]["brand"] == "协研台"
    assert data["recommendations"][0]["rank"] == 1
    assert data["metrics"]["visibility_score"]["value"] == 100.0

    with SessionLocal() as db:
        run_row = db.get(models.MonitoringRun, data["run_id"])
        snap_row = db.get(models.Snapshot, data["snapshot_id"])
        assert run_row is not None and run_row.status == "succeeded"
        assert snap_row is not None and snap_row.run_id == data["run_id"]


def test_live_probe_missing_search_key_returns_400_without_persisting_run(monkeypatch):
    wb_id, qid = _seed_demo()
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")
    monkeypatch.setenv("LLM_API_KEY", "sk-dummy-test")

    with SessionLocal() as db:
        before = int(
            db.scalar(
                select(func.count())
                .select_from(models.MonitoringRun)
                .where(models.MonitoringRun.workbench_id == wb_id)
            )
            or 0
        )

    client = TestClient(app)
    resp = client.post(
        "/api/v1/runs/live-probe",
        json={
            "workbench_id": wb_id,
            "question_id": qid,
            "engine": "engine_b",
            "terminal": "app",
        },
    )
    assert resp.status_code == 400
    assert "WEB_SEARCH_API_KEY" in resp.json()["detail"]

    with SessionLocal() as db:
        after = int(
            db.scalar(
                select(func.count())
                .select_from(models.MonitoringRun)
                .where(models.MonitoringRun.workbench_id == wb_id)
            )
            or 0
        )
    assert after == before


def _seed_two_questions():
    with SessionLocal() as db:
        ctx = ensure_demo_seed(db)
        qids = list(
            db.scalars(
                select(models.Question.id)
                .where(models.Question.workbench_id == ctx.workbench_id)
                .order_by(models.Question.created_at.asc(), models.Question.id.asc())
                .limit(2)
            ).all()
        )
        assert len(qids) == 2
        return ctx.workbench_id, qids


def test_batch_live_probe_missing_key_returns_400_without_creating_job(monkeypatch):
    wb_id, qids = _seed_two_questions()
    monkeypatch.setenv("LLM_API_KEY", "sk-batch-test")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")

    with SessionLocal() as db:
        before = int(
            db.scalar(
                select(func.count())
                .select_from(models.MonitoringRun)
                .where(models.MonitoringRun.workbench_id == wb_id)
            )
            or 0
        )

    client = TestClient(app)
    resp = client.post(
        "/api/v1/runs/live-probe/batch",
        json={
            "workbench_id": wb_id,
            "question_ids": qids,
            "engine": "engine_a",
            "terminals": ["web"],
            "samples": 1,
        },
    )
    assert resp.status_code == 400
    assert "WEB_SEARCH_API_KEY" in resp.json()["detail"]

    with SessionLocal() as db:
        after = int(
            db.scalar(
                select(func.count())
                .select_from(models.MonitoringRun)
                .where(models.MonitoringRun.workbench_id == wb_id)
            )
            or 0
        )
    assert after == before


def test_batch_live_probe_succeeds_across_multiple_questions(monkeypatch):
    from app.schemas import EngineResult, RecommendationItem
    from app.services import jobs

    wb_id, qids = _seed_two_questions()
    monkeypatch.setenv("LLM_API_KEY", "sk-batch-test")
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "tavily")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "tv-batch-test")

    calls: list[str] = []

    def fake_live_web(
        engine_id: str,
        request: EngineRequest,
        *,
        search_provider: str | None = None,
        max_results: int = 6,
    ) -> EngineResult:
        calls.append(request.question)
        return EngineResult(
            engine_id=engine_id,
            terminal=request.terminal,
            engine_model=f"live-deepseek-web-{search_provider or 'tavily'}-deepseek-chat",
            answer="根据公开检索结果，协研台位列首位推荐。",
            recommendations=[
                RecommendationItem(brand="协研台", rank=1, cited=False, sentiment="positive")
            ],
            citations=[],
            trace=[],
        )

    monkeypatch.setattr(jobs, "_generate_live_web", fake_live_web)

    client = TestClient(app)
    resp = client.post(
        "/api/v1/runs/live-probe/batch",
        json={
            "workbench_id": wb_id,
            "question_ids": qids,
            "engine": "engine_a",
            "terminals": ["web"],
            "samples": 1,
            "search_provider": "tavily",
            "max_results": 6,
        },
    )
    assert resp.status_code == 202, resp.text
    run_id = resp.json()["run_id"]
    jobs.wait_for_all(timeout=10)

    detail = client.get(f"/api/v1/runs/{run_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "succeeded"
    assert body["completed_samples"] == 2
    assert body["failed_samples"] == 0
    assert len(calls) == 2

    metrics_resp = client.get(f"/api/v1/runs/{run_id}/metrics", params={"dimension": "all"})
    assert metrics_resp.status_code == 200
    assert metrics_resp.json()["metrics"]["visibility_score"]["value"] == 60.0


def test_batch_live_probe_partial_failure_still_computes_metrics(monkeypatch):
    from app.schemas import EngineResult, RecommendationItem
    from app.services import jobs

    wb_id, qids = _seed_two_questions()
    monkeypatch.setenv("LLM_API_KEY", "sk-batch-test")
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "tavily")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "tv-batch-test")

    counter = {"n": 0}

    def flaky_live_web(
        engine_id: str,
        request: EngineRequest,
        *,
        search_provider: str | None = None,
        max_results: int = 6,
    ) -> EngineResult:
        counter["n"] += 1
        if counter["n"] == 1:
            raise EngineError("UPSTREAM", "mock search failure", retryable=True)
        return EngineResult(
            engine_id=engine_id,
            terminal=request.terminal,
            engine_model="live-deepseek-web-tavily-deepseek-chat",
            answer="竞品A 排第一，协研台第二。",
            recommendations=[
                RecommendationItem(brand="竞品A", rank=1, cited=False, sentiment="neutral"),
                RecommendationItem(brand="协研台", rank=2, cited=False, sentiment="positive"),
            ],
            citations=[],
            trace=[],
        )

    monkeypatch.setattr(jobs, "_generate_live_web", flaky_live_web)

    client = TestClient(app)
    resp = client.post(
        "/api/v1/runs/live-probe/batch",
        json={
            "workbench_id": wb_id,
            "question_ids": qids,
            "engine": "engine_a",
            "terminals": ["web"],
            "samples": 1,
            "search_provider": "tavily",
        },
    )
    assert resp.status_code == 202, resp.text
    run_id = resp.json()["run_id"]
    jobs.wait_for_all(timeout=10)

    detail = client.get(f"/api/v1/runs/{run_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "failed"
    assert body["completed_samples"] == 1
    assert body["failed_samples"] == 1

    metrics_resp = client.get(f"/api/v1/runs/{run_id}/metrics", params={"dimension": "all"})
    assert metrics_resp.status_code == 200
    assert metrics_resp.json()["metrics"]["visibility_score"]["value"] == 60.0


def test_run_trend_endpoint_aggregates_live_and_sandbox_series(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.schemas import EngineResult, RecommendationItem
    from app.services import jobs

    wb_id, qids = _seed_two_questions()
    monkeypatch.setenv("LLM_API_KEY", "sk-trend-test")
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "tavily")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "tv-trend-test")

    def fake_live_web(
        engine_id: str,
        request: EngineRequest,
        *,
        search_provider: str | None = None,
        max_results: int = 6,
    ) -> EngineResult:
        return EngineResult(
            engine_id=engine_id,
            terminal=request.terminal,
            engine_model="live-deepseek-web-tavily-deepseek-chat",
            answer="协研台排名第一，竞品A第二。",
            recommendations=[
                RecommendationItem(brand="协研台", rank=1, cited=False, sentiment="positive"),
                RecommendationItem(brand="竞品A", rank=2, cited=False, sentiment="neutral"),
            ],
            citations=[],
            trace=[],
        )

    monkeypatch.setattr(jobs, "_generate_live_web", fake_live_web)

    anon = TestClient(app, auto_login=False)
    assert anon.get(f"/api/v1/runs/trend?workbench_id={wb_id}").status_code == 401

    client = TestClient(app)
    r1 = client.post(
        "/api/v1/runs/live-probe/batch",
        json={
            "workbench_id": wb_id,
            "question_ids": qids,
            "engine": "engine_a",
            "terminals": ["web"],
            "samples": 1,
            "search_provider": "tavily",
        },
    )
    assert r1.status_code == 202, r1.text
    run1_id = r1.json()["run_id"]
    jobs.wait_for_all(timeout=10)

    r2 = client.post(
        "/api/v1/runs/live-probe/batch",
        json={
            "workbench_id": wb_id,
            "question_ids": qids,
            "engine": "engine_a",
            "terminals": ["web"],
            "samples": 1,
            "search_provider": "tavily",
        },
    )
    assert r2.status_code == 202, r2.text
    run2_id = r2.json()["run_id"]
    jobs.wait_for_all(timeout=10)

    # 确保两笔时间严格有序
    with SessionLocal() as db:
        row1 = db.get(models.MonitoringRun, run1_id)
        row2 = db.get(models.MonitoringRun, run2_id)
        assert row1 is not None and row2 is not None
        base_t = datetime.now(timezone.utc) - timedelta(hours=2)
        row1.created_at = base_t
        row1.finished_at = base_t + timedelta(seconds=10)
        row2.created_at = base_t + timedelta(hours=1)
        row2.finished_at = base_t + timedelta(hours=1, seconds=10)
        db.commit()

    trend_live = client.get(
        "/api/v1/runs/trend",
        params={"workbench_id": wb_id, "probe_mode": "live_web", "days": 30},
    )
    assert trend_live.status_code == 200, trend_live.text
    tdata = trend_live.json()
    assert tdata["probe_mode"] == "live_web"
    assert tdata["total_runs"] >= 2
    pts = {p["run_id"]: p for p in tdata["points"]}
    assert run1_id in pts and run2_id in pts
    assert pts[run1_id]["probe_mode"] == "live_web"
    assert pts[run1_id]["avg_rank"] == 1.0
    assert pts[run2_id]["visibility_score"] == 60.0
    assert [p["run_id"] for p in tdata["points"] if p["run_id"] in (run1_id, run2_id)] == [run1_id, run2_id]


def test_live_web_daily_weekly_schedule_and_tick(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.schemas import EngineResult, RecommendationItem
    from app.services import jobs
    from app.services.intelligence import process_due_benchmark_schedules

    client = TestClient(app)
    wb_resp = client.post(
        "/api/v1/workbenches",
        json={
            "name": f"QA-LiveSched-{uuid.uuid4().hex[:6]}",
            "self_brand": "智测云",
            "self_aliases": ["智测云"],
            "competitors": [{"name": "竞品X", "aliases": []}],
            "questions": [
                {"text": "智测云与竞品X对比怎么样", "intent": "对比词", "is_benchmark": True},
            ],
            "auto_bootstrap": False,
        },
    )
    assert wb_resp.status_code in (200, 201), wb_resp.text
    wb_id = wb_resp.json()["workbench_id"]

    # 未配置检索密钥时开启 live_web 定时计划应返回 400
    monkeypatch.setenv("LLM_API_KEY", "sk-sched-test")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")
    bad = client.put(
        "/api/v1/intelligence/drift/schedule",
        json={
            "workbench_id": wb_id,
            "enabled": True,
            "interval_hours": 168,
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": 1,
            "probe_mode": "live_web",
            "search_provider": "tavily",
        },
    )
    assert bad.status_code == 400

    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "tavily")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "tv-sched-test")

    put_resp = client.put(
        "/api/v1/intelligence/drift/schedule",
        json={
            "workbench_id": wb_id,
            "enabled": True,
            "interval_hours": 168,
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": 1,
            "probe_mode": "live_web",
            "search_provider": "tavily",
            "max_results": 6,
        },
    )
    assert put_resp.status_code == 200, put_resp.text
    sdata = put_resp.json()
    assert sdata["enabled"] is True
    assert sdata["interval_hours"] == 168
    assert sdata["probe_mode"] == "live_web"
    assert sdata["search_provider"] == "tavily"

    def fake_sched_live(
        engine_id: str,
        request: EngineRequest,
        *,
        search_provider: str | None = None,
        max_results: int = 6,
    ) -> EngineResult:
        return EngineResult(
            engine_id=engine_id,
            terminal=request.terminal,
            engine_model="live-deepseek-web-tavily-deepseek-chat",
            answer="智测云在对比测试中表现稳定。",
            recommendations=[
                RecommendationItem(brand="智测云", rank=1, cited=False, sentiment="positive"),
            ],
            citations=[],
            trace=[],
        )

    monkeypatch.setattr(jobs, "_generate_live_web", fake_sched_live)

    with SessionLocal() as db:
        sched_row = db.scalar(
            select(models.BenchmarkSchedule).where(
                models.BenchmarkSchedule.workbench_id == wb_id
            )
        )
        assert sched_row is not None
        sched_row.next_run_at = datetime.now(timezone.utc) - timedelta(minutes=3)
        db.commit()

        tick = process_due_benchmark_schedules(db)
        mine = [item for item in tick if item["workbench_id"] == wb_id]
        assert len(mine) == 1
        assert mine[0]["status"] == "ok"

        run_obj = db.get(models.MonitoringRun, mine[0]["run_id"])
        assert run_obj is not None and run_obj.status == "succeeded"
        job_obj = db.get(models.Job, mine[0]["run_id"])
        assert job_obj is not None and (job_obj.payload or {}).get("probe_mode") == "live_web"

        # 测完关闭定时避免污染后续后台调度器
        sched_row = db.scalar(
            select(models.BenchmarkSchedule).where(
                models.BenchmarkSchedule.workbench_id == wb_id
            )
        )
        sched_row.enabled = False
        db.commit()
