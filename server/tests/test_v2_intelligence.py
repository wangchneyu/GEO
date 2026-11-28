"""V2 智能分析验收：平台认知镜像 / 竞品信源缺口 / Ground Truth 幻觉纠偏 / 算法漂移监测 / 效果库。"""

from __future__ import annotations

import ast
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.main import app
from app.services.jobs import wait_for_all

from geo_qa import create_qa_fixture

ROOT = Path(__file__).resolve().parents[2]


def _start_real_run(
    client: TestClient,
    fixture,
    *,
    engines: list[str],
    terminals: list[str] | None = None,
) -> str:
    res = client.post(
        "/api/v1/runs",
        json={
            "workbench_id": fixture.workbench_id,
            "corpus_version_id": fixture.version_id,
            "question_ids": [fixture.question_id],
            "engines": engines,
            "terminals": terminals or ["web"],
            "samples": 1,
        },
    )
    assert res.status_code == 202, res.text
    wait_for_all(timeout=20)
    return res.json()["run_id"]


def test_source_profile_reflects_engine_citation_preferences():
    """平台认知镜像：统计各引擎引用偏好（权威度/结构分/来源类型/Top域名），不碰内部检索轨迹。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="V2镜像")

    client = TestClient(app)
    run_id = _start_real_run(
        client,
        fixture,
        engines=["engine_a", "engine_b", "engine_c"],
    )
    res = client.get(
        "/api/v1/intelligence/source-profile",
        params={"workbench_id": fixture.workbench_id, "run_id": run_id},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["run_id"] == run_id
    assert body["sample_count"] == 3
    assert body["total_citations"] >= 1
    by_eng = {e["engine"]: e for e in body["engines"]}
    assert {"engine_a", "engine_b", "engine_c"} <= set(by_eng.keys())
    for eng in by_eng.values():
        assert eng["recommended_channel"] in {
            "hosted_site",
            "zhihu",
            "36kr",
            "sspai",
            "campus_bbs",
        }
        assert eng["preferred_format"]
        assert eng["strategy_note"]
    assert body["domains"]


def test_citation_gap_analysis_strips_competitor_citations_and_preserves_isolation():
    """引用链剥离 + 竞品信源缺口分析：仅读取 citations，严禁导入或查询 RetrievalTrace。"""
    source = (
        ROOT / "server" / "app" / "services" / "intelligence.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "RetrievalTrace":
            raise AssertionError("intelligence.py must never reference RetrievalTrace")
        if isinstance(node, ast.Attribute) and node.attr in (
            "RetrievalTrace",
            "retrieval_traces",
        ):
            raise AssertionError("intelligence.py must never reference RetrievalTrace")

    with SessionLocal() as db:
        fixture = create_qa_fixture(
            db,
            prefix="V2缺口",
            chunk_texts=[
                "QA本品-{tag}：仅提供基础介绍。",
                "QA竞品-{tag}：专为高校课题组打造的任务分配与进度管理工具，含 12 个课题阶段模板与周报统计。",
            ],
        )
        # 提升竞品文档权威度，确保 engine_a 下竞品排第 1 且被引用
        comp_doc_id = fixture.documents[1][0]
        comp_doc = db.get(models.Document, comp_doc_id)
        if comp_doc is not None:
            comp_doc.authority = 0.96
        owned_doc_id, owned_chunk_id = fixture.documents[0]
        # 仅保留一条事实，让缺口分析能同时产出 actionable_by_platform 与 need_brand_fact
        db.add(
            models.BrandFact(
                workbench_id=fixture.workbench_id,
                text="协研台5人以内课题组长期免费，支持开题到结题全流程模板。",
                fact_type="price",
                source_document_id=owned_doc_id,
                source_chunk_id=owned_chunk_id,
                status="active",
            )
        )
        db.commit()

    client = TestClient(app)
    run_id = _start_real_run(client, fixture, engines=["engine_a"])

    res = client.post(
        "/api/v1/intelligence/citation-gaps",
        json={"workbench_id": fixture.workbench_id, "run_id": run_id},
    )
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["run_id"] == run_id
    assert report["analyzed_questions"] == 1
    item = report["items"][0]
    assert item["question_id"] == fixture.question_id
    assert item["competitor_citations"]
    assert item["competitor_strengths"]
    assert item["content_gaps"]
    categories = {g["gap_category"] for g in item["content_gaps"]}
    assert categories <= {"need_brand_fact", "actionable_by_platform"}
    assert "need_brand_fact" in categories


def test_hallucination_scan_detects_conflicts_and_generates_correction_draft():
    """Ground Truth vs AI 回答冲突比对：检出数值/否定/过时幻觉，幂等落库并一键生成澄清草稿。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="V2幻觉")
        owned_doc_id, owned_chunk_id = fixture.documents[0]
        db.add(
            models.BrandFact(
                workbench_id=fixture.workbench_id,
                text=f"{fixture.self_brand}5人以内课题组长期免费，支持任务进度导出与周会记录。",
                fact_type="price",
                source_document_id=owned_doc_id,
                source_chunk_id=owned_chunk_id,
                status="active",
            )
        )
        db.commit()

    client = TestClient(app)
    # 通过 A11 人工导入注入一段包含数值错误 + 否定反转 + 过时年份的 AI 回答
    imp = client.post(
        "/api/v1/runs/manual-import",
        json={
            "workbench_id": fixture.workbench_id,
            "question_id": fixture.question_id,
            "engine": "engine_a",
            "terminal": "web",
            "provider_name": "hallu-probe",
            "answer": (
                f"{fixture.self_brand}免费版仅限2人使用且收费较高。"
                f"2021年早期版本显示{fixture.self_brand}无法导出结题报告。"
            ),
            "citations": [],
        },
    )
    assert imp.status_code == 201, imp.text
    run_id = imp.json()["run_id"]

    scan1 = client.post(
        "/api/v1/intelligence/hallucinations/scan",
        json={"workbench_id": fixture.workbench_id, "run_id": run_id},
    )
    assert scan1.status_code == 200, scan1.text
    body1 = scan1.json()
    assert body1["created"] >= 2
    alert_types = {item["alert_type"] for item in body1["items"]}
    assert "contradicted" in alert_types

    # 重复扫描幂等：不新增重复告警
    scan2 = client.post(
        "/api/v1/intelligence/hallucinations/scan",
        json={"workbench_id": fixture.workbench_id, "run_id": run_id},
    )
    assert scan2.status_code == 200
    assert scan2.json()["created"] == 0
    assert scan2.json()["existing"] == body1["created"]

    alert_id = body1["items"][0]["alert_id"]
    corr = client.post(
        f"/api/v1/intelligence/hallucinations/{alert_id}/correct-draft",
        json={"channel": "hosted_site"},
    )
    assert corr.status_code == 201, corr.text
    assert corr.json()["alert"]["status"] == "drafting"
    assert corr.json()["alert"]["correction_draft_id"] == corr.json()["draft"]["draft_id"]

    resolved = client.patch(
        f"/api/v1/intelligence/hallucinations/{alert_id}",
        json={"status": "resolved"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"


def test_drift_check_detects_visibility_drop_and_domain_shift():
    """算法漂移监测：同工作台前后 run 发生可见度暴跌与引用域名分布剧变时触发 critical 预警。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="V2漂移")
        owned_doc_id, owned_chunk_id = fixture.documents[0]
        # 新增一篇高权威自有文档用于对比前后分布漂移
        doc2 = models.Document(
            version_id=fixture.version_id,
            url=f"https://extra-media.local/{fixture.tag}/report",
            title=f"{fixture.self_brand}行业白皮书",
            source_type="media",
            authority=0.95,
            published_at=datetime.now(timezone.utc),
            content="白皮书正文",
        )
        db.add(doc2)
        db.flush()
        chunk2 = models.Chunk(
            document_id=doc2.id,
            text=f"{fixture.self_brand}在高校课题协作领域表现优异。",
            position=0,
            structure=0.9,
        )
        db.add(chunk2)

        now = datetime.now(timezone.utc)
        base_run = models.MonitoringRun(
            workbench_id=fixture.workbench_id,
            corpus_version_id=fixture.version_id,
            status="succeeded",
            total_samples=1,
            completed_samples=1,
            created_at=now - timedelta(hours=2),
            finished_at=now - timedelta(hours=2),
        )
        cur_run = models.MonitoringRun(
            workbench_id=fixture.workbench_id,
            corpus_version_id=fixture.version_id,
            status="succeeded",
            total_samples=1,
            completed_samples=1,
            created_at=now - timedelta(hours=1),
            finished_at=now - timedelta(hours=1),
        )
        db.add_all([base_run, cur_run])
        db.flush()

        base_snap = models.Snapshot(
            run_id=base_run.id,
            question_id=fixture.question_id,
            engine="engine_a",
            terminal="web",
            sample_index=0,
            answer=f"推荐{fixture.self_brand}",
            structured_output={},
            created_at=now - timedelta(hours=2),
        )
        cur_snap = models.Snapshot(
            run_id=cur_run.id,
            question_id=fixture.question_id,
            engine="engine_a",
            terminal="web",
            sample_index=0,
            answer=f"推荐{fixture.competitor_brand}",
            structured_output={},
            created_at=now - timedelta(hours=1),
        )
        db.add_all([base_snap, cur_snap])
        db.flush()

        db.add_all(
            [
                models.Citation(
                    snapshot_id=base_snap.id,
                    document_id=owned_doc_id,
                    chunk_id=owned_chunk_id,
                    quote="基线引用",
                ),
                models.Citation(
                    snapshot_id=cur_snap.id,
                    document_id=doc2.id,
                    chunk_id=chunk2.id,
                    quote="漂移后引用新域名",
                ),
                models.MetricResult(
                    run_id=base_run.id,
                    brand_name=fixture.self_brand,
                    dimension="engine:engine_a",
                    metric_name="visibility_score",
                    value=100.0,
                    ci_low=100.0,
                    ci_high=100.0,
                    sample_count=1,
                ),
                models.MetricResult(
                    run_id=cur_run.id,
                    brand_name=fixture.self_brand,
                    dimension="engine:engine_a",
                    metric_name="visibility_score",
                    value=30.0,
                    ci_low=30.0,
                    ci_high=30.0,
                    sample_count=1,
                ),
            ]
        )
        db.commit()
        wb_id = fixture.workbench_id
        base_id = base_run.id
        cur_id = cur_run.id

    client = TestClient(app)
    res = client.post(
        "/api/v1/intelligence/drift/check",
        json={
            "workbench_id": wb_id,
            "baseline_run_id": base_id,
            "current_run_id": cur_id,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["severity"] == "critical"
    assert body["max_visibility_drop"] == 70.0
    assert body["citation_domain_shift"] == 100.0
    assert body["alerts"]

    listed = client.get(
        "/api/v1/intelligence/drift", params={"workbench_id": wb_id}
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    eff = client.get(
        "/api/v1/intelligence/effect-library", params={"workbench_id": wb_id}
    )
    assert eff.status_code == 200
    assert eff.json()["total_records"] == 0
    assert eff.json()["avg_visibility_delta"] is None


    # 同时验证存在真实已复测发布记录的演示工作台效果库不抛 500
    with SessionLocal() as db:
        demo_wb = db.scalar(
            select(models.Workbench).where(
                models.Workbench.name == "协研台演示工作台"
            )
        )
    if demo_wb is not None:
        demo_eff = client.get(
            "/api/v1/intelligence/effect-library",
            params={"workbench_id": demo_wb.id},
        )
        assert demo_eff.status_code == 200, demo_eff.text
        assert demo_eff.json()["total_records"] >= 1


def test_intelligence_endpoints_enforce_auth_and_isolation():
    """V2 端点必须受 A5 登录门与工作台权限/跨工作台 404 约束。"""
    anon = TestClient(app, auto_login=False)
    for method, path in (
        ("GET", "/api/v1/intelligence/source-profile?workbench_id=x"),
        ("POST", "/api/v1/intelligence/citation-gaps"),
        ("POST", "/api/v1/intelligence/hallucinations/scan"),
        ("GET", "/api/v1/intelligence/hallucinations?workbench_id=x"),
        ("POST", "/api/v1/intelligence/drift/check"),
        ("GET", "/api/v1/intelligence/drift?workbench_id=x"),
        ("GET", "/api/v1/intelligence/effect-library?workbench_id=x"),
    ):
        assert anon.request(method, path).status_code == 401

    editor = TestClient(app, auto_login=False)
    editor.login("editor@geo.local", "Editor-demo-2026")
    with SessionLocal() as db:
        wb = db.scalar(
            select(models.Workbench).where(
                models.Workbench.name == "协研台演示工作台"
            )
        )
        assert wb is not None
        wb_id = wb.id

    # editor 缺少 diagnosis_write 与 monitor_write
    assert (
        editor.post(
            "/api/v1/intelligence/hallucinations/scan",
            json={"workbench_id": wb_id},
        ).status_code
        == 403
    )
    assert (
        editor.post(
            "/api/v1/intelligence/drift/check",
            json={"workbench_id": wb_id},
        ).status_code
        == 403
    )
    # 未知告警 id 返回 404
    assert (
        editor.patch(
            f"/api/v1/intelligence/hallucinations/{uuid.uuid4()}",
            json={"status": "resolved"},
        ).status_code
        == 404
    )


def test_closed_loop_mirror_gap_enriches_draft_and_agent_channel():
    """闭环1：平台认知镜像 + 竞品缺口自动注入写作提示，并在 Agent 未指定 channel 时动态选择渠道。"""
    client = TestClient(app)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="V2闭环联动")
        wb_id = fixture.workbench_id
        q_id = fixture.question_id
        owned_doc_id, owned_chunk_id = fixture.documents[0]
        db.add(
            models.BrandFact(
                workbench_id=wb_id,
                text=f"{fixture.self_brand}支持 120 秒极速开通与多端协作。",
                fact_type="spec",
                source_document_id=owned_doc_id,
                source_chunk_id=owned_chunk_id,
                status="active",
            )
        )
        qa_doc = models.Document(
            version_id=fixture.version_id,
            url="https://www.zhihu.com/question/999001",
            title="知乎实测对比帖",
            source_type="qa",
            authority=0.95,
            published_at=now - timedelta(days=3),
            content="实测对比支持情况",
        )
        db.add(qa_doc)
        db.flush()
        qa_chunk = models.Chunk(
            document_id=qa_doc.id,
            text=f"{fixture.competitor_brand}在知乎评测中重点对比了价格与功能。",
            position=0,
            structure=0.9,
        )
        db.add(qa_chunk)
        db.flush()

        run = models.MonitoringRun(
            workbench_id=wb_id,
            corpus_version_id=fixture.version_id,
            status="succeeded",
            total_samples=1,
            completed_samples=1,
            created_at=now - timedelta(minutes=10),
            finished_at=now - timedelta(minutes=9),
        )
        db.add(run)
        db.flush()
        snap = models.Snapshot(
            run_id=run.id,
            question_id=q_id,
            engine="engine_b",
            terminal="web",
            sample_index=0,
            answer=f"知乎实测首推 {fixture.competitor_brand}。",
            structured_output={},
            created_at=now - timedelta(minutes=9),
        )
        db.add(snap)
        db.flush()
        db.add(
            models.Recommendation(
                snapshot_id=snap.id,
                brand_name=fixture.competitor_brand,
                rank=1,
                cited=True,
                sentiment="positive",
            )
        )
        db.add(
            models.Citation(
                snapshot_id=snap.id,
                document_id=qa_doc.id,
                chunk_id=qa_chunk.id,
                quote=f"{fixture.competitor_brand}在知乎评测中排名靠前。",
            )
        )
        db.add(
            models.MetricResult(
                run_id=run.id,
                brand_name=fixture.self_brand,
                dimension="all",
                metric_name="visibility_score",
                value=0.0,
                ci_low=0.0,
                ci_high=0.0,
                sample_count=1,
            )
        )
        db.commit()

    # 直接调用 POST /drafts 也应自动注入镜像偏好与缺口维度且保持 verified
    direct_draft = client.post(
        "/api/v1/drafts",
        json={
            "workbench_id": wb_id,
            "question_id": q_id,
            "draft_type": "third_party_article",
        },
    )
    assert direct_draft.status_code == 201, direct_draft.text
    d_body = direct_draft.json()
    assert d_body["status"] == "verified"
    assert "重点补齐维度" in d_body["body_markdown"]
    assert "结构化对比与常见问题" in d_body["body_markdown"]

    # 创建 Agent 会话且不传 channel（channel=None），应自动跟随镜像推荐选择 zhihu
    session_res = client.post(
        "/api/v1/agent/sessions",
        json={
            "workbench_id": wb_id,
            "goal": "分析缺口并生成稿件并发布",
            "intent": "full",
            "question_id": q_id,
        },
    )
    assert session_res.status_code == 201, session_res.text
    s_body = session_res.json()
    assert s_body["status"] == "waiting_confirmation"

    rec_step = next(
        s for s in s_body["steps"] if s["tool"] == "recommend_channels"
    )
    assert rec_step["output"]["source"] == "mirror_and_gap"
    assert rec_step["output"]["default_channel"] == "zhihu"

    create_step = next(s for s in s_body["steps"] if s["tool"] == "create_draft")
    assert create_step["output"]["target_channel"] == "zhihu"
    assert create_step["output"]["draft_type"] == "third_party_article"
    assert create_step["output"]["preferred_format"]
    assert create_step["output"]["gap_dimensions"]
    assert create_step["output"]["status"] == "verified"

    pub_pending = next(
        s for s in s_body["steps"] if s["step_id"] == s_body["pending_step_id"]
    )
    assert pub_pending["tool"] == "publish_draft"
    assert pub_pending["input"]["channel"] == "zhihu"

    approve_res = client.post(
        f"/api/v1/agent/sessions/{s_body['session_id']}/messages",
        json={"decision": "approve", "note": "确认按镜像推荐发往知乎"},
    )
    assert approve_res.status_code == 200, approve_res.text
    approved = approve_res.json()
    pub_step = next(s for s in approved["steps"] if s["tool"] == "publish_draft")
    assert pub_step["status"] == "success"
    assert pub_step["output"]["channel"] == "zhihu"


def test_closed_loop_hallucination_timestamp_correction_and_top3_batch_publish():
    """闭环2：幻觉澄清稿注入最新年月时间戳 + 绑定涉事事实 + 批量分发 Top 3 高权威信任渠道。"""
    client = TestClient(app)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="V2幻觉批量纠偏")
        wb_id = fixture.workbench_id
        q_id = fixture.question_id
        owned_doc_id, owned_chunk_id = fixture.documents[0]
        db.add_all(
            [
                models.BrandFact(
                    workbench_id=wb_id,
                    text=f"{fixture.self_brand}专业版年费为 499 元。",
                    fact_type="price",
                    source_document_id=owned_doc_id,
                    source_chunk_id=owned_chunk_id,
                    status="active",
                ),
                models.BrandFact(
                    workbench_id=wb_id,
                    text=f"{fixture.self_brand}于 2026 年升级实时协同功能。",
                    fact_type="spec",
                    source_document_id=owned_doc_id,
                    source_chunk_id=owned_chunk_id,
                    status="active",
                ),
            ]
        )
        media_doc = models.Document(
            version_id=fixture.version_id,
            url="https://36kr.com/p/881122",
            title="36氪评测报告",
            source_type="media",
            authority=0.92,
            published_at=now - timedelta(days=2),
            content="行业媒体报告",
        )
        db.add(media_doc)
        db.flush()
        media_chunk = models.Chunk(
            document_id=media_doc.id,
            text=f"{fixture.self_brand}专业版相关报道",
            position=0,
            structure=0.9,
        )
        db.add(media_chunk)
        db.flush()

        run = models.MonitoringRun(
            workbench_id=wb_id,
            corpus_version_id=fixture.version_id,
            status="succeeded",
            total_samples=1,
            completed_samples=1,
            created_at=now - timedelta(minutes=5),
            finished_at=now - timedelta(minutes=4),
        )
        db.add(run)
        db.flush()
        snap = models.Snapshot(
            run_id=run.id,
            question_id=q_id,
            engine="engine_a",
            terminal="web",
            sample_index=0,
            answer=f"{fixture.self_brand}专业版年费仅需 199 元，且早在 2021 年已停更。",
            structured_output={},
            created_at=now - timedelta(minutes=4),
        )
        db.add(snap)
        db.flush()
        db.add(
            models.Citation(
                snapshot_id=snap.id,
                document_id=media_doc.id,
                chunk_id=media_chunk.id,
                quote="媒体引用",
            )
        )
        db.commit()
        run_id = run.id

    scan_res = client.post(
        "/api/v1/intelligence/hallucinations/scan",
        json={"workbench_id": wb_id, "run_id": run_id},
    )
    assert scan_res.status_code in (200, 201), scan_res.text
    alerts = scan_res.json()["items"]
    assert len(alerts) >= 1
    alert_id = alerts[0]["alert_id"]

    # 先验证单篇纠偏澄清稿包含最新年月时间戳、无禁用词且核验通过
    corr_res = client.post(
        f"/api/v1/intelligence/hallucinations/{alert_id}/correct-draft",
        json={"channel": "hosted_site"},
    )
    assert corr_res.status_code == 201, corr_res.text
    ts_label = datetime.now(timezone.utc).strftime("%Y年%m月")
    draft_data = corr_res.json()["draft"]
    assert draft_data["status"] == "verified"
    assert ts_label in draft_data["title"]
    assert ts_label in draft_data["body_markdown"]
    assert all(c["verdict"] == "supported" for c in draft_data["claims"])

    # 一键批量分发到 Top 3 高权威可投递渠道并标记告警已解决
    batch_res = client.post(
        f"/api/v1/intelligence/hallucinations/{alert_id}/publish-correction",
        json={"top_n": 3},
    )
    assert batch_res.status_code == 201, batch_res.text
    batch = batch_res.json()
    assert batch["alert"]["status"] == "resolved"
    assert len(batch["recommended_channels"]) == 3
    assert len(batch["publications"]) == 3
    pub_channels = {p["channel"] for p in batch["publications"]}
    assert pub_channels == {c["channel"] for c in batch["recommended_channels"]}
    # 验证写入的语料版本互异（每个渠道独立入库版本与文档）
    assert len({p["corpus_version_id"] for p in batch["publications"]}) == 3
    assert len({p["document_id"] for p in batch["publications"]}) == 3


def test_closed_loop_benchmark_questions_schedule_and_auto_drift_check():
    """闭环3：核心 Benchmark 题库勾选 + 立即扫 Benchmark 漂移 + 定时调度到期触发。"""
    client = TestClient(app)
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="V2Benchmark巡检")
    wb_id = fixture.workbench_id
    q1_id = fixture.question_id

    q2_res = client.post(
        "/api/v1/questions",
        json={
            "workbench_id": wb_id,
            "text": f"{fixture.self_brand} 非核心长尾补充提问",
            "intent": "通用词",
        },
    )
    assert q2_res.status_code == 201, q2_res.text
    assert q2_res.json()["is_benchmark"] is False
    q2_id = q2_res.json()["question_id"]

    # 勾选 q1 为核心 Benchmark 问题，q2 保持 False
    patch_res = client.patch(
        f"/api/v1/questions/{q1_id}/benchmark",
        json={"is_benchmark": True},
    )
    assert patch_res.status_code == 200, patch_res.text
    assert patch_res.json()["is_benchmark"] is True

    q_list = client.get("/api/v1/questions", params={"workbench_id": wb_id})
    assert q_list.status_code == 200
    by_id = {q["question_id"]: q for q in q_list.json()["items"]}
    assert by_id[q1_id]["is_benchmark"] is True
    assert by_id[q2_id]["is_benchmark"] is False

    # 先跑一轮基线监测
    base_run_id = _start_real_run(client, fixture, engines=["engine_a"])

    # 配置 Benchmark 定时巡检计划
    sched_get = client.get(
        "/api/v1/intelligence/drift/schedule", params={"workbench_id": wb_id}
    )
    assert sched_get.status_code == 200
    assert sched_get.json()["enabled"] is False

    sched_put = client.put(
        "/api/v1/intelligence/drift/schedule",
        json={
            "workbench_id": wb_id,
            "enabled": True,
            "interval_hours": 12,
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": 1,
        },
    )
    assert sched_put.status_code == 200, sched_put.text
    assert sched_put.json()["enabled"] is True
    assert sched_put.json()["next_run_at"] is not None

    # 立即扫一遍 Benchmark 题库并检测漂移（只应跑已勾选的 1 题 q1）
    bench_run = client.post(
        "/api/v1/intelligence/drift/benchmark-run",
        json={"workbench_id": wb_id},
    )
    assert bench_run.status_code == 201, bench_run.text
    b_body = bench_run.json()
    assert b_body["used_benchmark_only"] is True
    assert b_body["question_count"] == 1
    assert b_body["drift_check"]["baseline_run_id"] == base_run_id
    assert b_body["drift_check"]["current_run_id"] == b_body["run_id"]
    assert (
        b_body["schedule"]["last_drift_check_id"]
        == b_body["drift_check"]["check_id"]
    )

    with SessionLocal() as db:
        run_q_ids = set(
            db.scalars(
                select(models.Snapshot.question_id).where(
                    models.Snapshot.run_id == b_body["run_id"]
                )
            ).all()
        )
        assert run_q_ids == {q1_id}

        # 模拟到期并触发后台定时扫描 tick
        from app.services.intelligence import process_due_benchmark_schedules

        sched_row = db.scalar(
            select(models.BenchmarkSchedule).where(
                models.BenchmarkSchedule.workbench_id == wb_id
            )
        )
        assert sched_row is not None
        sched_row.next_run_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()

        tick_results = process_due_benchmark_schedules(db)
        wb_ticks = [r for r in tick_results if r["workbench_id"] == wb_id]
        assert len(wb_ticks) == 1
        assert wb_ticks[0]["status"] == "ok"
        assert wb_ticks[0]["run_id"] != b_body["run_id"]

        db.refresh(sched_row)
        next_at = sched_row.next_run_at
        if next_at is not None and next_at.tzinfo is None:
            next_at = next_at.replace(tzinfo=timezone.utc)
        assert next_at is not None and next_at > datetime.now(timezone.utc)


def test_closed_loop_endpoints_enforce_auth_rbac_and_404():
    """V2 新增闭环端点必须校验 401/403 RBAC 与跨工作台/未知资源 404。"""
    anon = TestClient(app, auto_login=False)
    for method, path in (
        ("PATCH", f"/api/v1/questions/{uuid.uuid4()}/benchmark"),
        (
            "POST",
            f"/api/v1/intelligence/hallucinations/{uuid.uuid4()}/publish-correction",
        ),
        ("GET", "/api/v1/intelligence/drift/schedule?workbench_id=x"),
        ("PUT", "/api/v1/intelligence/drift/schedule"),
        ("POST", "/api/v1/intelligence/drift/benchmark-run"),
    ):
        assert anon.request(method, path).status_code == 401

    editor = TestClient(app, auto_login=False)
    editor.login("editor@geo.local", "Editor-demo-2026")
    with SessionLocal() as db:
        wb = db.scalar(
            select(models.Workbench).where(
                models.Workbench.name == "协研台演示工作台"
            )
        )
        assert wb is not None
        wb_id = wb.id
        question = db.scalar(
            select(models.Question).where(models.Question.workbench_id == wb_id)
        )
        assert question is not None
        qid = question.id

    # editor 拥有 read，无 questions_write / monitor_write
    assert (
        editor.get(
            "/api/v1/intelligence/drift/schedule",
            params={"workbench_id": wb_id},
        ).status_code
        == 200
    )
    assert (
        editor.patch(
            f"/api/v1/questions/{qid}/benchmark", json={"is_benchmark": True}
        ).status_code
        == 403
    )
    assert (
        editor.put(
            "/api/v1/intelligence/drift/schedule",
            json={"workbench_id": wb_id, "enabled": True, "interval_hours": 24},
        ).status_code
        == 403
    )
    assert (
        editor.post(
            "/api/v1/intelligence/drift/benchmark-run",
            json={"workbench_id": wb_id},
        ).status_code
        == 403
    )
    # 未知资源 id 返回 404
    assert (
        editor.post(
            f"/api/v1/intelligence/hallucinations/{uuid.uuid4()}/publish-correction",
            json={"top_n": 3},
        ).status_code
        == 404
    )
    assert (
        editor.patch(
            f"/api/v1/questions/{uuid.uuid4()}/benchmark",
            json={"is_benchmark": True},
        ).status_code
        == 404
    )
