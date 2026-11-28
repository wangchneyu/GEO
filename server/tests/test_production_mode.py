"""实战模式验收：生产禁绝 mock 回退、新建真实工作台、SSRF 校验与真实网页抓取入库、LLM 抽事实、/app 入口去演示化。"""

from __future__ import annotations

import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import config, models
from app.db import SessionLocal
from app.main import app
from app.services.corpus.web_ingest import ingest_corpus_items
from app.services.engine.adapter import EngineError
from app.services.engine.factory import get_engine_adapter
from app.services.llm import LLMConfigError, get_llm_provider

ROOT = Path(__file__).resolve().parents[2]


def test_production_mode_blocks_mock_fallbacks(monkeypatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(config, "ALLOW_MOCK_FALLBACK", False)
    monkeypatch.setenv("ALLOW_MOCK_FALLBACK", "0")

    with pytest.raises(LLMConfigError, match="disabled in production mode"):
        get_llm_provider("mock")

    monkeypatch.delenv("ENGINE_MODE", raising=False)
    monkeypatch.setenv("ENGINE_MODE", "local")
    with pytest.raises(EngineError) as exc_local:
        get_engine_adapter("engine_a")
    assert exc_local.value.code == "CONFIG_MISSING"
    assert "disabled in production mode" in exc_local.value.message


def test_create_real_workbench_and_enforce_rbac() -> None:
    anon = TestClient(app, auto_login=False)
    assert (
        anon.post(
            "/api/v1/workbenches",
            json={"name": "未授权项目", "self_brand": "测试品牌"},
        ).status_code
        == 401
    )

    editor = TestClient(app, auto_login=False)
    editor.login("editor@geo.local", "Editor-demo-2026")
    assert (
        editor.post(
            "/api/v1/workbenches",
            json={"name": "越权项目", "self_brand": "测试品牌"},
        ).status_code
        == 403
    )

    client = TestClient(app)
    tag = uuid.uuid4().hex[:8]
    wb_name = f"QA实战项目-{tag}"
    res = client.post(
        "/api/v1/workbenches",
        json={
            "name": wb_name,
            "self_brand": "智答云",
            "self_aliases": ["智答", "ZhiDa"],
            "competitors": [{"name": "竞品Alpha", "aliases": ["Alpha"]}],
            "site_content": (
                "# 智答云产品介绍\n"
                "智答云面向企业研发与客服团队提供多渠道智能知识库与问答系统。\n"
                "智答云标准版年费 3600 元，支持 50 人并发协作与私有化部署。"
            ),
            "auto_bootstrap": True,
        },
    )
    assert res.status_code == 201, res.text
    wb = res.json()
    wb_id = wb["workbench_id"]
    assert wb["name"] == wb_name
    assert wb["self_brand_name"] == "智答云"
    assert wb["question_count"] == 4
    assert wb["latest_corpus_version_id"]

    # 同名创建应 409
    dup = client.post(
        "/api/v1/workbenches",
        json={"name": wb_name, "self_brand": "智答云"},
    )
    assert dup.status_code == 409

    # 校验初始基准问题与自动抽取事实均落库
    qs = client.get("/api/v1/questions", params={"workbench_id": wb_id}).json()
    assert qs["total"] == 4
    assert all(item["is_benchmark"] is True for item in qs["items"])

    facts = client.get("/api/v1/brand-facts", params={"workbench_id": wb_id}).json()
    assert facts["total"] >= 1
    assert any("智答云" in f["text"] for f in facts["items"])


def test_ingest_corpus_urls_ssrf_and_html_fetch(monkeypatch) -> None:
    client = TestClient(app)
    tag = uuid.uuid4().hex[:8]
    wb = client.post(
        "/api/v1/workbenches",
        json={"name": f"QA抓取项目-{tag}", "self_brand": "星帆协作"},
    ).json()
    wb_id = wb["workbench_id"]
    old_version = wb["latest_corpus_version_id"]

    # SSRF：必须拦截回环与云元数据/内网 IP
    for bad_url in (
        "http://127.0.0.1:8100/internal/health",
        "http://169.254.169.254/latest/meta-data",
        "http://192.168.1.10/secret",
        "ftp://example.com/file",
    ):
        resp = client.post(
            "/api/v1/corpus/ingest-urls",
            json={
                "workbench_id": wb_id,
                "items": [{"url": bad_url, "source_type": "owned"}],
            },
        )
        assert resp.status_code == 422, (bad_url, resp.text)

    # 通过 MockTransport 验证真实 HTML 解析、切块与向量入库
    html_doc = (
        "<html><head><title>星帆协作官方说明书</title></head>"
        "<body><script>var ignored = 1;</script>"
        "<h1>星帆协作定价与功能</h1>"
        "<p>星帆协作提供企业项目看板与自动化工单能力，支持 200 名成员同时在线协作。</p>"
        "<ul><li>企业标准版年费 4800 元</li><li>支持私有云与审计导出</li></ul>"
        "</body></html>"
    )
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200,
            content=html_doc.encode("utf-8"),
            headers={"content-type": "text/html; charset=utf-8"},
        )
    )
    with SessionLocal() as db:
        ingested = ingest_corpus_items(
            db,
            workbench_id=wb_id,
            items=[{"url": "https://example.com/xingfan", "source_type": "owned"}],
            transport=transport,
        )
    assert ingested["version_id"] != old_version
    assert ingested["documents_added"] == 1
    assert ingested["chunks_created"] >= 1
    assert ingested["documents"][0]["title"] == "星帆协作官方说明书"

    with SessionLocal() as db:
        docs_old = db.scalars(
            select(models.Document).where(models.Document.version_id == old_version)
        ).all()
        assert len(docs_old) == 0  # 旧版本不可变且不被污染

    # 再验证 POST /corpus/ingest-urls 直填正文 + LLM 事实提炼
    paste_res = client.post(
        "/api/v1/corpus/ingest-urls",
        json={
            "workbench_id": wb_id,
            "items": [
                {
                    "url": "https://media.example.com/review-2026",
                    "source_type": "media",
                    "title": "行业评测：星帆协作对比",
                    "content": "媒体实测星帆协作任务流转响应仅 120 毫秒，高于同类工具。",
                }
            ],
        },
    )
    assert paste_res.status_code == 201, paste_res.text

    extract_1 = client.post(
        "/api/v1/brand-facts/extract-llm",
        json={"workbench_id": wb_id, "max_chunks": 5},
    )
    assert extract_1.status_code == 200, extract_1.text
    assert extract_1.json()["created"] >= 1

    # 幂等去重
    extract_2 = client.post(
        "/api/v1/brand-facts/extract-llm",
        json={"workbench_id": wb_id, "max_chunks": 5},
    )
    assert extract_2.status_code == 200
    assert extract_2.json()["created"] == 0

    # 真实站点 URL 自动归类应基于抓取文本返回真实依据，不含演示文案
    from app.services import classification as cls_service
    from app.services.corpus.chunker import Block

    monkeypatch.setattr(
        cls_service,
        "fetch_url_content",
        lambda url: (
            "星帆企业项目协作官网",
            [Block(kind="paragraph", text="星帆协作提供研发项目管理、任务看板与自动化工单。")],
            "星帆协作提供研发项目管理、任务看板与自动化工单。",
        ),
    )
    cls_res = client.post(
        "/api/v1/corpus/classify",
        json={"url": "https://xingfan.example.com/", "workbench_id": wb_id},
    )
    assert cls_res.status_code == 200, cls_res.text
    cls_body = cls_res.json()
    assert cls_body["profile"]["brand_name"] == "星帆协作"
    assert "演示数据" not in str(cls_body)
    assert cls_body["category"]["evidence"][0]["document_url"] == "https://xingfan.example.com/"


def test_app_entry_and_removed_demo_ui() -> None:
    anon = TestClient(app, auto_login=False)
    root_res = anon.get("/", follow_redirects=False)
    assert root_res.status_code == 307
    assert root_res.headers["location"] == "/app/"

    demo_res = anon.get("/demo", follow_redirects=False)
    assert demo_res.status_code == 307
    assert demo_res.headers["location"] == "/app/"

    html_res = anon.get("/app/")
    assert html_res.status_code == 200
    assert "实战版" in html_res.text
    assert "演示版" not in html_res.text

    login_js = anon.get("/app/js/views-login.js")
    assert login_js.status_code == 200
    assert "DEMO_ACCOUNTS" not in login_js.text
    assert "data-demo-email" not in login_js.text

    assert not (ROOT / "geo-prototype" / "js" / "legacy").exists()
