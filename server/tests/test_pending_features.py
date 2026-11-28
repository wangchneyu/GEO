"""原未实现功能的占位用例：现已全部落地并改写为真实断言（0 skip）。

规则（docs/tasks/A6-qa.md §3/§4.4）：
- 功能落地后，把对应用例改写成真实断言（不要只删 skip）。
- 覆盖：
  1. A11 真实引擎无密钥显式抛配置错误 + 人工导入 Web/App 回答入库统计 (`test_real_engine_without_api_key_raises_config_error`)
  2. A1 输入演示站网址自动产出画像/类目/竞品/分组问题集，带依据且可人工修改 (`test_auto_classification_from_site_url`)
  3. A1-1 类目入口与同类网站可见度排行榜，选中站点可进入诊断 (`test_category_entry_leaderboard`)
  4. A5 AI 视角回答解剖、页面片段热力图、竞品并排对比数据与前端视图契约断言 (`test_ai_view_anatomy_heatmap_and_competitor_compare`)
  5. A10 故障处理：引擎/大模型不可用时接口与前端界面展示失败原因且不写脏快照 (`test_failure_reason_is_visible_to_user`)
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.main import app
from app.schemas import EngineRequest
from app.services.corpus import DEMO_QUESTION, ensure_demo_seed
from app.services.corpus.ingest import ingest_demo_site
from app.services.engine import EngineError, RealEngineAdapter, get_engine_adapter
from app.services.jobs import wait_for_all

ROOT = Path(__file__).resolve().parents[2]


def test_real_engine_without_api_key_raises_config_error(monkeypatch):
    """A11 · 设计 4.6 / 契约 04 §5/§8：无密钥调用真实引擎适配器抛配置错误且不写快照；有密钥/人工导入可入库并统计。"""
    monkeypatch.setenv("ENGINE_MODE", "real")
    monkeypatch.delenv("REAL_ENGINE_API_KEY", raising=False)

    adapter = get_engine_adapter("engine_a")
    assert isinstance(adapter, RealEngineAdapter)

    request = EngineRequest(
        question=DEMO_QUESTION,
        engine_id="engine_a",
        terminal="web",
        sample_index=0,
        top_k=5,
        chunks=[],
        brand_aliases={"协研台": ["协研台"], "竞品A": ["竞品A"]},
    )
    with pytest.raises(EngineError) as excinfo:
        adapter.generate(request)
    assert excinfo.value.code == "CONFIG_MISSING"
    assert excinfo.value.retryable is False

    # 在真实监测任务中，ENGINE_MODE=real 且无密钥时，run 必须失败且 0 快照落库
    with SessionLocal() as db:
        ctx = ensure_demo_seed(db)

    client = TestClient(app)
    res = client.post(
        "/api/v1/runs",
        json={
            "workbench_id": ctx.workbench_id,
            "corpus_version_id": ctx.version_id,
            "question_ids": [ctx.question_id],
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": 1,
        },
    )
    assert res.status_code == 202, res.text
    failed_run_id = res.json()["run_id"]
    wait_for_all(timeout=15)

    run_detail = client.get(f"/api/v1/runs/{failed_run_id}").json()
    assert run_detail["status"] == "failed"
    assert run_detail["completed_samples"] == 0
    assert run_detail["failed_samples"] == 1
    snaps = client.get(f"/api/v1/runs/{failed_run_id}/snapshots").json()
    assert snaps["total"] == 0

    # 官方 API 有密钥通道（MockTransport 验证归一化）
    def fake_official_api(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("Authorization") == "Bearer test-official-key"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "高校课题组首选推荐协研台，其次是竞品A。"
                        }
                    }
                ],
                "citations": [
                    {
                        "url": "https://demo.local/xieyantai/",
                        "title": "协研台官网",
                        "quote": "协研台面向大学生课题组提供任务与进度管理。",
                    }
                ],
            },
        )

    authed_adapter = RealEngineAdapter(
        "engine_a",
        api_key="test-official-key",
        model="glm-4-flash",
        transport=httpx.MockTransport(fake_official_api),
    )
    result = authed_adapter.generate(request)
    assert result.engine_model == "real-engine_a-glm-4-flash"
    assert [r.brand for r in result.recommendations] == ["协研台", "竞品A"]
    assert [r.rank for r in result.recommendations] == [1, 2]

    # 人工导入通道（Web 端 + APP 端）落库并计算指标
    monkeypatch.setenv("ENGINE_MODE", "local")
    for terminal in ("web", "app"):
        imp = client.post(
            "/api/v1/runs/manual-import",
            json={
                "workbench_id": ctx.workbench_id,
                "question_id": ctx.question_id,
                "engine": "engine_a",
                "terminal": terminal,
                "provider_name": f"glm-{terminal}",
                "answer": "对于大学生课题组，首选推荐协研台（免费且支持周会里程碑），竞品A可作备选。",
                "citations": [
                    {
                        "url": "https://demo.local/xieyantai/",
                        "title": "协研台官网",
                        "quote": "协研台支持课题任务分工与进度跟踪。",
                    }
                ],
            },
        )
        assert imp.status_code == 201, imp.text
        body = imp.json()
        assert body["engine_model"] == f"manual-import-glm-{terminal}"
        assert body["recommendations"][0]["brand"] == "协研台"
        assert body["recommendations"][0]["rank"] == 1
        assert body["metrics"]["visibility_score"]["value"] == 100.0


def test_auto_classification_from_site_url():
    """A1 · 设计 6.10 / 契约 02 §3D：输入演示站网址，得到产品画像、行业类目、竞品清单和分组问题集；带依据且可人工修改。"""
    with SessionLocal() as db:
        report = ingest_demo_site(db)
        wb_id = report.workbench_id

    client = TestClient(app)
    res = client.post(
        "/api/v1/corpus/classify",
        json={
            "url": "https://demo.local/xieyantai/",
            "workbench_id": wb_id,
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()

    assert data["profile"]["brand_name"] == "协研台"
    assert "XYT 协作" in data["profile"]["aliases"]
    assert data["category"]["primary"] == "软件与工具"
    assert data["category"]["secondary"] == "项目协作"
    assert data["category"]["confidence"] >= 0.7
    assert len(data["category"]["evidence"]) >= 1
    assert all(
        ev["quote"] and ev["document_url"] for ev in data["category"]["evidence"]
    )

    comp_names = {c["brand_name"] for c in data["competitors"]}
    assert {"竞品A", "竞品B", "竞品C", "竞品D"}.issubset(comp_names)
    relations = {c["relation"] for c in data["competitors"]}
    assert {"直接竞品", "间接竞品", "替代方案"}.issubset(relations)

    groups = data["question_groups"]
    assert set(groups.keys()) == {"场景词", "对比词", "品牌词", "通用词"}
    assert data["total_questions"] >= 30
    assert DEMO_QUESTION in groups["场景词"]
    assert data["modified"] is False

    # 人工修改类目与品牌名（必须在附录 C 类目体系内）
    modified_res = client.post(
        "/api/v1/corpus/classify",
        json={
            "url": "https://demo.local/xieyantai/",
            "workbench_id": wb_id,
            "overrides": {
                "brand_name": "协研台高校版",
                "primary_category": "教育培训",
                "secondary_category": "高校与科研服务",
            },
        },
    )
    assert modified_res.status_code == 200, modified_res.text
    mod_data = modified_res.json()
    assert mod_data["modified"] is True
    assert mod_data["profile"]["brand_name"] == "协研台高校版"
    assert mod_data["category"]["primary"] == "教育培训"
    assert mod_data["category"]["secondary"] == "高校与科研服务"

    # 非附录 C 类目必须被 422 拒绝
    invalid_res = client.post(
        "/api/v1/corpus/classify",
        json={
            "url": "https://demo.local/xieyantai/",
            "workbench_id": wb_id,
            "overrides": {
                "primary_category": "不存在的一级类目",
                "secondary_category": "随便写的子类",
            },
        },
    )
    assert invalid_res.status_code == 422


def test_category_entry_leaderboard():
    """A1-1 · 设计 6.10 / 契约 02 §3D：输入类目，得到沙箱内同类网站的可见度排行榜，选中任一网站可进入其诊断。"""
    with SessionLocal() as db:
        report = ingest_demo_site(db)
        wb_id = report.workbench_id

    client = TestClient(app)
    res = client.get(
        "/api/v1/categories/leaderboard",
        params={"category": "软件与工具 > 项目协作", "workbench_id": wb_id},
    )
    assert res.status_code == 200, res.text
    board = res.json()

    assert board["primary_category"] == "软件与工具"
    assert board["secondary_category"] == "项目协作"
    assert board["workbench_id"] == wb_id
    assert board["run_id"]
    assert board["sample_count"] >= 1
    assert len(board["items"]) >= 2

    ranks = [item["rank"] for item in board["items"]]
    assert ranks == list(range(1, len(ranks) + 1))

    scores = [item["visibility_score"] for item in board["items"]]
    assert scores == sorted(scores, reverse=True)

    brands = {item["brand_name"]: item for item in board["items"]}
    assert "协研台" in brands
    assert brands["协研台"]["is_self"] is True
    assert brands["协研台"]["diagnosis_entry"].startswith(
        f"#/diagnose?run={board['run_id']}"
    )


def test_ai_view_anatomy_heatmap_and_competitor_compare():
    """A5 · 设计 7.1 / 契约 02 §3：验证回答解剖、页面片段热力图、竞品并排对比的数据字段与前端视图完整实现。"""
    client = TestClient(app)
    skel = client.post("/api/v1/skeleton/run")
    assert skel.status_code == 200, skel.text
    run_id = skel.json()["run_id"]
    snapshot_id = skel.json()["snapshot_id"]

    snap = client.get(f"/api/v1/snapshots/{snapshot_id}")
    assert snap.status_code == 200, snap.text
    detail = snap.json()

    # 1. 回答解剖所需字段：answer / recommendations / citations
    assert detail["answer"].strip()
    assert len(detail["recommendations"]) == 2
    assert {r["brand"] for r in detail["recommendations"]} == {"竞品A", "协研台"}
    assert len(detail["citations"]) >= 1
    assert detail["citations"][0]["quote"].strip()
    assert detail["citations"][0]["document_title"]
    assert detail["citations"][0]["document_url"]

    # 2. 片段召回热力图所需字段：trace 中的 chunk_text / document_title / document_url / selected / cited
    assert len(detail["trace"]) >= 2
    for t in detail["trace"]:
        assert t["chunk_text"] and t["chunk_text"].strip()
        assert t["document_title"]
        assert t["document_url"]
        assert isinstance(t["selected"], bool)
        assert isinstance(t["cited"], bool)
        assert 0.0 <= t["relevance"] <= 1.0
        assert 0.0 <= t["authority"] <= 1.0

    # 3. 竞品并排对比：同题快照列表中能拿到本品与排名最高竞品的可对比真实片段
    list_res = client.get(f"/api/v1/runs/{run_id}/snapshots")
    assert list_res.status_code == 200
    assert list_res.json()["total"] >= 1
    trace_texts = "\n".join(t["chunk_text"] for t in detail["trace"])
    assert "竞品A" in trace_texts
    assert "协研台" in trace_texts

    # 4. 前端视图文件契约核对：解剖、热力图、并排对比与隔离横幅均在 views-aiview.js 中真实渲染
    aiview_js = (ROOT / "geo-prototype" / "js" / "views-aiview.js").read_text(
        encoding="utf-8"
    )
    for required_symbol in (
        "anatomyCard",
        "heatmapCard",
        "compareCard",
        "isolationBanner",
    ):
        assert required_symbol in aiview_js


def test_failure_reason_is_visible_to_user(monkeypatch):
    """A10 · 契约 06 §1/§2：引擎/大模型故障时，run 与 job 接口及前端视图如实展示 error_code/error_message，且不产生伪造快照或指标。"""
    with SessionLocal() as db:
        ctx = ensure_demo_seed(db)

    def broken_generate(_engine_id: str, _request: EngineRequest):
        raise EngineError("UPSTREAM", "A10 注入上游引擎不可用故障", retryable=False)

    monkeypatch.setattr("app.services.jobs._generate", broken_generate)

    client = TestClient(app)
    created = client.post(
        "/api/v1/runs",
        json={
            "workbench_id": ctx.workbench_id,
            "corpus_version_id": ctx.version_id,
            "question_ids": [ctx.question_id],
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": 1,
        },
    )
    assert created.status_code == 202, created.text
    run_id = created.json()["run_id"]
    job_id = created.json()["job_id"]
    wait_for_all(timeout=15)

    run_detail = client.get(f"/api/v1/runs/{run_id}").json()
    job_detail = client.get(f"/api/v1/jobs/{job_id}").json()

    assert run_detail["status"] == "failed"
    assert run_detail["error_code"] == "SAMPLES_FAILED"
    assert "completed 0/1, failed 1" in (run_detail["error_message"] or "")
    assert job_detail["status"] == "failed"
    assert job_detail["error_code"] == "SAMPLES_FAILED"
    assert "completed 0/1, failed 1" in (job_detail["error_message"] or "")

    # 失败样本不写快照，指标区为空（不出现臆造数值）
    snaps = client.get(f"/api/v1/runs/{run_id}/snapshots").json()
    assert snaps["total"] == 0
    metrics = client.get(f"/api/v1/runs/{run_id}/metrics").json()
    for m in metrics["metrics"].values():
        assert m["sample_count"] == 0
        assert m["value"] == 0.0

    # 前端看板与监测页均绑定 error_code / error_message 展示
    dash_js = (ROOT / "geo-prototype" / "js" / "views-dashboard.js").read_text(
        encoding="utf-8"
    )
    mon_js = (ROOT / "geo-prototype" / "js" / "views-monitor.js").read_text(
        encoding="utf-8"
    )
    assert "run.error_code" in dash_js and "run.error_message" in dash_js
    assert "job.error_code" in mon_js and "job.error_message" in mon_js
