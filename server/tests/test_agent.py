"""A7 Agent 验收：规划/确认门/权限/隔离/回放/审计（契约 02 §3C）。

- 真实服务：监测指标准备、诊断、草稿、发布、复测均走既有实现；LLM 默认 mock。
- QA 数据只追加不清理；每个用例使用唯一工作台。
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.main import app
from app.services.auth import hash_password
from app.services.facts import import_facts
from geo_qa import create_qa_fixture, create_run

FACT_TEXT = "青禾助手支持课题任务分配与进度跟踪，服务 12 个学院。"
QUESTION_TEXT = "如何选择课题进度管理工具"
DEMO_EMAIL = "demo@geo.local"
DEMO_PASSWORD = "Demo-demo-2026"


def _setup(*, with_run: bool = True, with_facts: bool = True):
    with SessionLocal() as db:
        fixture = create_qa_fixture(
            db,
            prefix="A7Agent",
            brand_specs=[
                ("青禾助手{tag}", ["青禾助手{tag}"], True),
                ("星图竞品{tag}", ["星图竞品{tag}"], False),
            ],
            question_text=QUESTION_TEXT,
            chunk_texts=[
                FACT_TEXT,
                "星图竞品支持文档协作与里程碑管理。",
            ],
        )
        if with_run:
            create_run(
                db,
                fixture,
                [
                    {
                        "recommendations": [
                            (fixture.self_brand, 1, True, "positive"),
                            (fixture.competitor_brand, 2, False, "neutral"),
                        ],
                        "engine": "engine_a",
                        "terminal": "web",
                    }
                ],
            )
        if with_facts:
            import_facts(
                db,
                workbench_id=fixture.workbench_id,
                source="owned_documents",
            )
        return fixture


def _session_body(fixture, **overrides) -> dict:
    body = {
        "workbench_id": fixture.workbench_id,
        "goal": "诊断并优化本周内容",
        "intent": "full",
        "channel": "hosted_site",
    }
    body.update(overrides)
    return body


def test_full_session_publish_and_retest_confirmation():
    fixture = _setup()
    client = TestClient(app)
    response = client.post(
        "/api/v1/agent/sessions", json=_session_body(fixture)
    )
    assert response.status_code == 201, response.text
    data = response.json()
    session_id = data["session_id"]

    assert data["intent"] == "full"
    assert data["status"] == "waiting_confirmation"
    waiting = [step for step in data["steps"] if step["status"] == "waiting_confirmation"]
    assert len(waiting) == 1
    assert waiting[0]["tool"] == "publish_draft"
    assert waiting[0]["requires_confirmation"] is True
    assert data["pending_step_id"] == waiting[0]["step_id"]
    by_tool = {step["tool"]: step for step in data["steps"]}
    for tool in (
        "load_memory",
        "observe_monitoring",
        "run_diagnosis",
        "query_effect_library",
        "retrieve_brand_facts",
        "create_draft",
        "recommend_channels",
    ):
        assert by_tool[tool]["status"] == "success", tool
    observe = by_tool["observe_monitoring"]["output"]
    assert observe["available"] is True
    assert observe["metrics"]["visibility_score"]["sample_count"] == 1
    assert by_tool["create_draft"]["output"]["status"] in {"verified", "rejected"}

    # 回放
    replay = client.get(f"/api/v1/agent/sessions/{session_id}")
    assert replay.status_code == 200
    assert len(replay.json()["steps"]) == len(data["steps"])

    # 通过发布确认
    approved = client.post(
        f"/api/v1/agent/sessions/{session_id}/messages",
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    data2 = approved.json()
    assert data2["status"] == "waiting_confirmation"
    waiting2 = [
        step for step in data2["steps"] if step["status"] == "waiting_confirmation"
    ]
    assert waiting2[0]["tool"] == "start_retest"
    publish_step = next(
        step
        for step in data2["steps"]
        if step["tool"] == "publish_draft" and step["status"] == "success"
    )
    publication_id = publish_step["output"]["publication_id"]
    with SessionLocal() as db:
        publication = db.get(models.Publication, publication_id)
        assert publication is not None
        assert publication.status == "published"
        assert publication.channel == "hosted_site"

    # 通过复测确认
    finished = client.post(
        f"/api/v1/agent/sessions/{session_id}/messages",
        json={"decision": "approve"},
    )
    assert finished.status_code == 200, finished.text
    data3 = finished.json()
    assert data3["status"] == "completed"
    assert data3["pending_step_id"] is None
    assert data3["completed_at"] is not None
    by_tool3 = {step["tool"]: step for step in data3["steps"]}
    assert by_tool3["start_retest"]["status"] == "success"
    assert by_tool3["compare_retest"]["status"] == "success"
    assert "复测" in (data3["summary"] or "")

    with SessionLocal() as db:
        publication = db.get(models.Publication, publication_id)
        assert publication.retest_run_id is not None
        actions = set(
            db.scalars(
                select(models.AuditLog.action).where(
                    models.AuditLog.object_id == session_id
                )
            )
        )
        assert "agent.tool.load_memory" in actions
        assert "agent.tool.publish_draft" in actions
        assert "agent.tool.start_retest" in actions


def test_reject_publish_leaves_no_publication():
    fixture = _setup()
    client = TestClient(app)
    created = client.post(
        "/api/v1/agent/sessions", json=_session_body(fixture)
    ).json()
    session_id = created["session_id"]
    draft_id = next(
        step["output"]["draft_id"]
        for step in created["steps"]
        if step["tool"] == "create_draft" and step["status"] == "success"
    )
    with SessionLocal() as db:
        before = int(
            db.scalar(
                select(func.count())
                .select_from(models.Publication)
                .where(models.Publication.draft_id == draft_id)
            )
            or 0
        )
    rejected = client.post(
        f"/api/v1/agent/sessions/{session_id}/messages",
        json={"decision": "reject"},
    )
    assert rejected.status_code == 200
    data = rejected.json()
    assert data["status"] == "cancelled"
    assert "拒绝" in (data["summary"] or "")
    with SessionLocal() as db:
        after = int(
            db.scalar(
                select(func.count())
                .select_from(models.Publication)
                .where(models.Publication.draft_id == draft_id)
            )
            or 0
        )
    assert after == before


def test_no_run_inserts_monitor_confirmation_and_can_reject():
    fixture = _setup(with_run=False, with_facts=False)
    client = TestClient(app)
    response = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(fixture, goal="诊断并写稿"),
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["status"] == "waiting_confirmation"
    plan_tools = [item["tool"] for item in data["plan"]]
    assert "start_monitor_run" in plan_tools
    waiting = [
        step for step in data["steps"] if step["status"] == "waiting_confirmation"
    ]
    assert waiting[0]["tool"] == "start_monitor_run"
    skipped = [step for step in data["steps"] if step["status"] == "skipped"]
    assert skipped
    assert any(step["tool"] == "create_draft" for step in skipped)

    rejected = client.post(
        f"/api/v1/agent/sessions/{data['session_id']}/messages",
        json={"decision": "reject"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "cancelled"
    with SessionLocal() as db:
        jobs = int(
            db.scalar(
                select(func.count())
                .select_from(models.Job)
                .where(models.Job.workbench_id == fixture.workbench_id)
            )
            or 0
        )
    assert jobs == 0


def test_approve_monitor_submits_job_and_completes():
    fixture = _setup(with_run=False, with_facts=False)
    client = TestClient(app)
    created = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(fixture, goal="先跑一次监测"),
    ).json()
    assert created["intent"] == "full"
    approved = client.post(
        f"/api/v1/agent/sessions/{created['session_id']}/messages",
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    data = approved.json()
    assert data["status"] == "completed"
    assert "监测任务" in (data["summary"] or "")
    with SessionLocal() as db:
        job = db.scalar(
            select(models.Job).where(
                models.Job.workbench_id == fixture.workbench_id
            )
        )
        assert job is not None
        assert job.total == 6


def test_editor_tool_permission_denied():
    fixture = _setup()
    editor_email = f"a7-editor-{uuid4().hex[:12]}@qa.local"
    editor_password = "A7-editor-demo-2026"
    with SessionLocal() as db:
        editor = models.User(
            email=editor_email,
            password_hash=hash_password(editor_password),
            display_name="A7 权限测试编辑",
            is_system_admin=False,
            is_active=True,
            created_at=datetime.now(timezone.utc),
        )
        db.add(editor)
        db.flush()
        db.add(
            models.WorkbenchMember(
                workbench_id=fixture.workbench_id,
                user_id=editor.id,
                role="editor",
            )
        )
        db.commit()
    client = TestClient(app, auto_login=False)
    client.login(editor_email, editor_password)
    response = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(
            fixture, goal="诊断问题", intent="diagnose"
        ),
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["status"] == "failed"
    denied = [step for step in data["steps"] if step["status"] == "denied"]
    assert len(denied) == 1
    assert denied[0]["tool"] == "run_diagnosis"
    assert "diagnosis_write" in (denied[0]["observation"] or "")
    with SessionLocal() as db:
        diagnoses = int(
            db.scalar(
                select(func.count())
                .select_from(models.Diagnosis)
                .where(models.Diagnosis.workbench_id == fixture.workbench_id)
            )
            or 0
        )
    assert diagnoses == 0


def test_unauthenticated_and_cross_workbench_isolation():
    fixture = _setup()
    anonymous = TestClient(app, auto_login=False)
    assert (
        anonymous.post(
            "/api/v1/agent/sessions", json=_session_body(fixture)
        ).status_code
        == 401
    )
    assert (
        anonymous.get(
            f"/api/v1/agent/sessions?workbench_id={fixture.workbench_id}"
        ).status_code
        == 401
    )

    owner = TestClient(app)
    created = owner.post(
        "/api/v1/agent/sessions", json=_session_body(fixture)
    ).json()
    session_id = created["session_id"]

    demo = TestClient(app, auto_login=False)
    demo.login(DEMO_EMAIL, DEMO_PASSWORD)
    assert demo.get(f"/api/v1/agent/sessions/{session_id}").status_code == 404
    assert (
        demo.post(
            f"/api/v1/agent/sessions/{session_id}/messages",
            json={"decision": "approve"},
        ).status_code
        == 404
    )
    assert (
        demo.post(
            "/api/v1/agent/sessions", json=_session_body(fixture)
        ).status_code
        == 403
    )
    assert owner.get(f"/api/v1/agent/sessions/{session_id}").status_code == 200


def test_session_list_filters_and_invalid_status():
    fixture = _setup()
    client = TestClient(app)
    created = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(fixture, goal="诊断问题", intent="diagnose"),
    ).json()
    listing = client.get(
        "/api/v1/agent/sessions",
        params={"workbench_id": fixture.workbench_id, "status": "completed"},
    )
    assert listing.status_code == 200
    data = listing.json()
    assert data["total"] >= 1
    assert any(
        item["session_id"] == created["session_id"] for item in data["items"]
    )
    invalid = client.get(
        "/api/v1/agent/sessions",
        params={"workbench_id": fixture.workbench_id, "status": "bogus"},
    )
    assert invalid.status_code == 422


def test_retest_requires_publication_and_unknown_refs():
    fixture = _setup()
    client = TestClient(app)
    before = 0
    with SessionLocal() as db:
        before = int(
            db.scalar(
                select(func.count())
                .select_from(models.AgentSession)
                .where(
                    models.AgentSession.workbench_id
                    == fixture.workbench_id
                )
            )
            or 0
        )
    missing = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(fixture, goal="复测对比", intent="retest"),
    )
    assert missing.status_code == 422
    other = _setup(with_run=False, with_facts=False)
    cross = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(fixture, question_id=_question_id(other)),
    )
    assert cross.status_code == 404
    unknown = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(fixture, workbench_id="not-a-workbench"),
    )
    assert unknown.status_code == 404
    with SessionLocal() as db:
        after = int(
            db.scalar(
                select(func.count())
                .select_from(models.AgentSession)
                .where(
                    models.AgentSession.workbench_id
                    == fixture.workbench_id
                )
            )
            or 0
        )
    assert after == before


def test_message_conflict_when_not_waiting():
    fixture = _setup()
    client = TestClient(app)
    created = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(fixture, goal="诊断问题", intent="diagnose"),
    ).json()
    assert created["status"] == "completed"
    response = client.post(
        f"/api/v1/agent/sessions/{created['session_id']}/messages",
        json={"decision": "approve"},
    )
    assert response.status_code == 409


def test_memory_written_after_completion():
    fixture = _setup()
    client = TestClient(app)
    created = client.post(
        "/api/v1/agent/sessions",
        json=_session_body(fixture, goal="诊断问题", intent="diagnose"),
    ).json()
    with SessionLocal() as db:
        memory_types = set(
            db.scalars(
                select(models.AgentMemory.memory_type).where(
                    models.AgentMemory.workbench_id == fixture.workbench_id,
                    models.AgentMemory.source_session_id
                    == created["session_id"],
                )
            )
        )
    assert "operations" in memory_types


def _question_id(fixture) -> str:
    with SessionLocal() as db:
        question = db.scalar(
            select(models.Question).where(
                models.Question.workbench_id == fixture.workbench_id
            )
        )
        assert question is not None
        return question.id