"""A5 验收：登录/会话/角色矩阵/跨工作台隔离/审计（契约 02 §3B）。

- 默认客户端由 conftest 注入系统管理员；本文件用 auto_login=False 测未登录。
- 资源按真实 API 创建（skeleton / draft），跨工作台用例只读断言 404。
- QA 数据只追加不清理。
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.main import app
from app.services.auth import (
    SESSION_COOKIE,
    hash_password,
    hash_token,
)
from app.services.corpus import DEMO_WORKBENCH

DEMO_EMAIL = "demo@geo.local"
DEMO_PASSWORD = "Demo-demo-2026"
EDITOR_EMAIL = "editor@geo.local"
EDITOR_PASSWORD = "Editor-demo-2026"
VIEWER_EMAIL = "viewer@geo.local"
VIEWER_PASSWORD = "Viewer-demo-2026"
OUTSIDER_EMAIL = "outsider@test.local"
OUTSIDER_PASSWORD = "Outsider-demo-2026"
SECOND_WORKBENCH = "协研台第二工作台（跨工作台测试）"
AUDIT_WORKBENCH = "A5 审计测试工作台"
AUDIT_ADMIN_EMAIL = "audit-admin@test.local"
AUDIT_EDITOR_EMAIL = "audit-editor@test.local"
AUDIT_PASSWORD = "Audit-demo-2026"


def _client(email: str | None = None, password: str | None = None) -> TestClient:
    client = TestClient(app, auto_login=email is None)
    if email:
        client.login(email, password or "")
    return client


def _demo_workbench_id(db) -> str:
    workbench = db.scalar(
        select(models.Workbench).where(models.Workbench.name == DEMO_WORKBENCH)
    )
    assert workbench is not None, "演示工作台缺失，先跑 A0/A2 种子"
    return workbench.id


def _second_workbench_id(db) -> str:
    workbench = db.scalar(
        select(models.Workbench).where(models.Workbench.name == SECOND_WORKBENCH)
    )
    if workbench is None:
        workbench = models.Workbench(
            name=SECOND_WORKBENCH, created_at=datetime.now(timezone.utc)
        )
        db.add(workbench)
        db.commit()
    return workbench.id


def _ensure_outsider(db) -> str:
    """只属于第二工作台的用户：用于跨工作台 404。"""
    user = db.scalar(select(models.User).where(models.User.email == OUTSIDER_EMAIL))
    if user is None:
        user = models.User(
            email=OUTSIDER_EMAIL,
            password_hash=hash_password(OUTSIDER_PASSWORD),
            display_name="跨工作台测试用户",
            is_system_admin=False,
            is_active=True,
            created_at=datetime.now(timezone.utc),
        )
        db.add(user)
        db.flush()
    workbench_id = _second_workbench_id(db)
    member = db.scalar(
        select(models.WorkbenchMember).where(
            models.WorkbenchMember.workbench_id == workbench_id,
            models.WorkbenchMember.user_id == user.id,
        )
    )
    if member is None:
        db.add(
            models.WorkbenchMember(
                workbench_id=workbench_id,
                user_id=user.id,
                role="agency",
                created_at=datetime.now(timezone.utc),
            )
        )
    db.commit()
    return user.id


def _ensure_audit_env(db) -> tuple[str, str]:
    """独立工作台 + 工作台 admin/editor：审计作用域用例不改动演示工作台问题集。"""
    workbench = db.scalar(
        select(models.Workbench).where(models.Workbench.name == AUDIT_WORKBENCH)
    )
    if workbench is None:
        workbench = models.Workbench(
            name=AUDIT_WORKBENCH, created_at=datetime.now(timezone.utc)
        )
        db.add(workbench)
        db.flush()

    def ensure_member(email: str, display_name: str, role: str) -> models.User:
        user = db.scalar(select(models.User).where(models.User.email == email))
        if user is None:
            user = models.User(
                email=email,
                password_hash=hash_password(AUDIT_PASSWORD),
                display_name=display_name,
                is_system_admin=False,
                is_active=True,
                created_at=datetime.now(timezone.utc),
            )
            db.add(user)
            db.flush()
        member = db.scalar(
            select(models.WorkbenchMember).where(
                models.WorkbenchMember.workbench_id == workbench.id,
                models.WorkbenchMember.user_id == user.id,
            )
        )
        if member is None:
            db.add(
                models.WorkbenchMember(
                    workbench_id=workbench.id,
                    user_id=user.id,
                    role=role,
                    created_at=datetime.now(timezone.utc),
                )
            )
        return user

    admin = ensure_member(AUDIT_ADMIN_EMAIL, "审计管理员", "admin")
    ensure_member(AUDIT_EDITOR_EMAIL, "审计编辑", "editor")
    db.commit()
    return workbench.id, admin.id


def _first_question_id(db, workbench_id: str) -> str:
    question_id = db.scalar(
        select(models.Question.id)
        .where(models.Question.workbench_id == workbench_id)
        .order_by(models.Question.created_at.asc(), models.Question.id.asc())
        .limit(1)
    )
    assert question_id, "演示工作台没有问题，先跑 A2 种子"
    return question_id


def test_login_success_cookie_flags_and_no_secrets_at_rest():
    client = _client()
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@geo.local", "password": "Admin-demo-2026"},
    )
    assert response.status_code == 200, response.text
    user = response.json()["user"]
    assert user["email"] == "admin@geo.local"
    assert user["is_system_admin"] is True
    assert isinstance(user["memberships"], list)

    cookie_header = response.headers.get("set-cookie", "")
    assert SESSION_COOKIE in cookie_header
    assert "HttpOnly" in cookie_header
    assert "SameSite=lax" in cookie_header.replace("samesite", "SameSite")
    assert "Path=/" in cookie_header
    assert "Max-Age=604800" in cookie_header
    raw_token = response.cookies.get(SESSION_COOKIE)
    assert raw_token and len(raw_token) >= 32

    me = client.get("/api/v1/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "admin@geo.local"

    with SessionLocal() as db:
        rows = db.scalars(select(models.User)).all()
        assert rows
        for row in rows:
            assert row.password_hash.startswith("pbkdf2_sha256$")
            assert "Admin-demo-2026" not in row.password_hash
        session = db.scalar(
            select(models.AuthSession).where(
                models.AuthSession.token_hash == hash_token(raw_token)
            )
        )
        assert session is not None
        assert session.revoked_at is None
        token_hashes = db.scalars(select(models.AuthSession.token_hash)).all()
        assert all(re.fullmatch(r"[0-9a-f]{64}", item) for item in token_hashes)
        assert raw_token not in token_hashes


def test_login_failures_are_uniform_without_rate_limit():
    client = _client()
    wrong = client.post(
        "/api/v1/auth/login",
        json={"email": EDITOR_EMAIL, "password": "wrong-password"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "invalid email or password"
    unknown = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@geo.local", "password": "whatever"},
    )
    assert unknown.status_code == 401
    assert unknown.json()["detail"] == "invalid email or password"

    # 已按业务要求移除连续失败 5 次 429 限流，第 6 次及以上失败仍统一返回 401。
    probe_email = f"nolimit-{uuid.uuid4().hex[:8]}@geo.local"
    for _ in range(7):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": probe_email, "password": "bad"},
        )
        assert resp.status_code == 401
        assert resp.json()["detail"] == "invalid email or password"

    with SessionLocal() as db:
        denied = db.scalars(
            select(models.AuditLog)
            .where(models.AuditLog.action == "auth.login")
            .order_by(models.AuditLog.created_at.desc())
            .limit(20)
        ).all()
        assert any(row.result == "denied" for row in denied)
        for row in denied:
            serialized = str(row.detail or {})
            assert "password" not in serialized.lower()
            assert "token" not in serialized.lower()


def test_me_requires_session_logout_revokes_and_is_idempotent():
    client = TestClient(app, auto_login=False)
    anonymous = client.get("/api/v1/me")
    assert anonymous.status_code == 401
    assert anonymous.json()["detail"] == "authentication required"
    assert anonymous.headers.get("www-authenticate") == "Cookie"

    client.login(DEMO_EMAIL, DEMO_PASSWORD)
    assert client.get("/api/v1/me").status_code == 200

    out = client.logout()
    assert out.status_code == 200 and out.json() == {"ok": True}
    assert client.get("/api/v1/me").status_code == 401
    again = client.logout()
    assert again.status_code == 200 and again.json() == {"ok": True}


def test_expired_session_is_rejected():
    client = _client()
    login = client.login(DEMO_EMAIL, DEMO_PASSWORD)
    raw_token = login.cookies.get(SESSION_COOKIE)
    assert raw_token
    with SessionLocal() as db:
        session = db.scalar(
            select(models.AuthSession).where(
                models.AuthSession.token_hash == hash_token(raw_token)
            )
        )
        assert session is not None
        session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()
    assert client.get("/api/v1/me").status_code == 401


def test_all_protected_endpoints_require_login():
    client = TestClient(app, auto_login=False)
    protected = [
        ("GET", "/api/v1/workbenches"),
        ("GET", "/api/v1/questions?workbench_id=x"),
        ("GET", "/api/v1/runs"),
        ("GET", f"/api/v1/runs/{uuid.uuid4()}"),
        ("POST", "/api/v1/runs"),
        ("GET", f"/api/v1/jobs/{uuid.uuid4()}"),
        ("GET", f"/api/v1/snapshots/{uuid.uuid4()}"),
        ("GET", "/api/v1/brand-facts?workbench_id=x"),
        ("GET", "/api/v1/diagnoses?workbench_id=x"),
        ("GET", "/api/v1/drafts?workbench_id=x"),
        ("GET", "/api/v1/publications?workbench_id=x"),
        ("GET", f"/api/v1/attribution?run_id={uuid.uuid4()}"),
        ("GET", f"/api/v1/hosted-sites/{uuid.uuid4()}"),
        ("GET", "/api/v1/admin/audit"),
        ("GET", "/api/v1/me"),
    ]
    for method, path in protected:
        response = client.request(method, path)
        assert response.status_code == 401, f"{method} {path} -> {response.status_code}"
        assert response.json()["detail"] == "authentication required"
    assert client.get("/api/v1/health").status_code == 200


def test_workbench_list_is_member_scoped():
    with SessionLocal() as db:
        demo_id = _demo_workbench_id(db)
        second_id = _second_workbench_id(db)
        _ensure_outsider(db)

    demo_client = _client(DEMO_EMAIL, DEMO_PASSWORD)
    demo_list = demo_client.get("/api/v1/workbenches", params={"limit": 100}).json()
    with SessionLocal() as db:
        demo_uid = db.scalar(
            select(models.User.id).where(models.User.email == DEMO_EMAIL)
        )
        expected_demo_wbs = set(
            db.scalars(
                select(models.WorkbenchMember.workbench_id).where(
                    models.WorkbenchMember.user_id == demo_uid
                )
            ).all()
        )
    demo_ids = {item["workbench_id"] for item in demo_list["items"]}
    assert demo_list["total"] == len(expected_demo_wbs)
    assert demo_id in demo_ids
    assert second_id not in demo_ids
    assert demo_ids == expected_demo_wbs
    demo_item = next(
        item for item in demo_list["items"] if item["workbench_id"] == demo_id
    )
    assert demo_item["role"] == "admin"

    editor_client = _client(EDITOR_EMAIL, EDITOR_PASSWORD)
    editor_list = editor_client.get("/api/v1/workbenches").json()
    with SessionLocal() as db:
        editor_id = db.scalar(
            select(models.User.id).where(models.User.email == EDITOR_EMAIL)
        )
        expected_editor_wbs = set(
            db.scalars(
                select(models.WorkbenchMember.workbench_id).where(
                    models.WorkbenchMember.user_id == editor_id
                )
            ).all()
        )
    assert editor_list["total"] == len(expected_editor_wbs)
    assert {
        item["workbench_id"] for item in editor_list["items"]
    } == expected_editor_wbs
    assert all(item["role"] == "editor" for item in editor_list["items"])

    outsider_client = _client(OUTSIDER_EMAIL, OUTSIDER_PASSWORD)
    outsider_list = outsider_client.get("/api/v1/workbenches").json()
    assert [item["workbench_id"] for item in outsider_list["items"]] == [second_id]

    admin = _client()
    admin_list = admin.get(
        "/api/v1/workbenches", params={"limit": 100}
    ).json()
    ids = {item["workbench_id"] for item in admin_list["items"]}
    # 系统管理员看全部（QA 历史工作台很多，首页必含最早的演示工作台）。
    assert admin_list["total"] >= 2
    assert demo_id in ids
    assert all(item["role"] == "system_admin" for item in admin_list["items"])
    assert admin.get(
        "/api/v1/runs", params={"workbench_id": second_id}
    ).status_code == 200


def test_role_permissions_enforced_server_side():
    with SessionLocal() as db:
        demo_id = _demo_workbench_id(db)
        question_id = _first_question_id(db, demo_id)

    editor = _client(EDITOR_EMAIL, EDITOR_PASSWORD)
    assert editor.get(
        "/api/v1/runs", params={"workbench_id": demo_id}
    ).status_code == 200
    assert editor.get(
        "/api/v1/drafts", params={"workbench_id": demo_id}
    ).status_code == 200

    denied_run = editor.post(
        "/api/v1/runs",
        json={
            "workbench_id": demo_id,
            "question_ids": [question_id],
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": 1,
        },
    )
    assert denied_run.status_code == 403
    assert "monitor_write" in denied_run.json()["detail"]

    denied_question = editor.post(
        "/api/v1/questions",
        json={"workbench_id": demo_id, "text": "编辑不该能建问题", "intent": "通用词"},
    )
    assert denied_question.status_code == 403
    assert "questions_write" in denied_question.json()["detail"]

    denied_diagnosis = editor.post(
        "/api/v1/diagnoses", json={"workbench_id": demo_id}
    )
    assert denied_diagnosis.status_code == 403
    assert "diagnosis_write" in denied_diagnosis.json()["detail"]

    denied_publish = editor.post(
        "/api/v1/publications",
        json={
            "workbench_id": demo_id,
            "draft_id": str(uuid.uuid4()),
            "channel": "hosted_site",
        },
    )
    assert denied_publish.status_code == 403
    assert "publish" in denied_publish.json()["detail"]

    viewer = _client(VIEWER_EMAIL, VIEWER_PASSWORD)
    denied_viewer_run = viewer.post(
        "/api/v1/runs",
        json={
            "workbench_id": demo_id,
            "question_ids": [question_id],
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": 1,
        },
    )
    assert denied_viewer_run.status_code == 403
    assert viewer.get(
        "/api/v1/runs", params={"workbench_id": demo_id}
    ).status_code == 200


def test_cross_workbench_resources_return_404():
    with SessionLocal() as db:
        demo_id = _demo_workbench_id(db)
        _ensure_outsider(db)
        question_id = _first_question_id(db, demo_id)

    admin = _client()
    skeleton = admin.post("/api/v1/skeleton/run")
    assert skeleton.status_code == 200, skeleton.text
    run_id = skeleton.json()["run_id"]
    snapshot_id = skeleton.json()["snapshot_id"]

    draft = admin.post(
        "/api/v1/drafts",
        json={
            "workbench_id": demo_id,
            "question_id": question_id,
            "draft_type": "hosted_page",
        },
    )
    assert draft.status_code == 201, draft.text
    draft_id = draft.json()["draft_id"]

    with SessionLocal() as db:
        publication = models.Publication(
            workbench_id=demo_id,
            draft_id=draft_id,
            channel="zhihu",
            status="published",
            created_at=datetime.now(timezone.utc),
            published_at=datetime.now(timezone.utc),
        )
        db.add(publication)
        db.commit()
        publication_id = publication.id

    assert admin.get(f"/api/v1/runs/{run_id}").status_code == 200
    assert admin.get(f"/api/v1/snapshots/{snapshot_id}").status_code == 200
    assert admin.get(f"/api/v1/drafts/{draft_id}").status_code == 200
    assert admin.get(f"/api/v1/publications/{publication_id}").status_code == 200

    outsider = _client(OUTSIDER_EMAIL, OUTSIDER_PASSWORD)
    assert outsider.get(f"/api/v1/runs/{run_id}").status_code == 404
    assert outsider.get(f"/api/v1/runs/{run_id}/snapshots").status_code == 404
    assert outsider.get(f"/api/v1/runs/{run_id}/metrics").status_code == 404
    assert outsider.get(f"/api/v1/snapshots/{snapshot_id}").status_code == 404
    assert outsider.get(f"/api/v1/drafts/{draft_id}").status_code == 404
    assert outsider.get(f"/api/v1/publications/{publication_id}").status_code == 404
    assert outsider.get(
        "/api/v1/attribution", params={"run_id": run_id}
    ).status_code == 404

    explicit = outsider.get("/api/v1/runs", params={"workbench_id": demo_id})
    assert explicit.status_code == 403
    assert explicit.json()["detail"] == "forbidden: not a workbench member"

    member = _client(EDITOR_EMAIL, EDITOR_PASSWORD)
    assert member.get(f"/api/v1/runs/{run_id}").status_code == 200


def test_audit_records_writes_and_denials_without_secrets():
    with SessionLocal() as db:
        workbench_id, _ = _ensure_audit_env(db)
        second_id = _second_workbench_id(db)

    admin = _client()
    question_text = f"A5 审计探针 {uuid.uuid4().hex[:8]}"
    created = admin.post(
        "/api/v1/questions",
        json={
            "workbench_id": workbench_id,
            "text": question_text,
            "intent": "通用词",
        },
    )
    assert created.status_code == 201, created.text
    question_id = created.json()["question_id"]

    editor = _client(AUDIT_EDITOR_EMAIL, AUDIT_PASSWORD)
    denied = editor.post(
        "/api/v1/runs",
        json={
            "workbench_id": workbench_id,
            "question_ids": [question_id],
            "engines": ["engine_a"],
            "terminals": ["web"],
            "samples": 1,
        },
    )
    assert denied.status_code == 403

    audit = admin.get(
        "/api/v1/admin/audit",
        params={"workbench_id": workbench_id, "limit": 100},
    )
    assert audit.status_code == 200, audit.text
    items = audit.json()["items"]
    created_rows = [
        row
        for row in items
        if row["action"] == "POST /api/v1/questions"
        and row["object_id"] == question_id
    ]
    assert created_rows, "问题创建未落审计"
    assert created_rows[0]["result"] == "success"
    assert created_rows[0]["actor_email"] == "admin@geo.local"
    assert created_rows[0]["detail"] == {"status_code": 201}

    denied_rows = [
        row
        for row in items
        if row["action"] == "POST /api/v1/runs"
        and row["result"] == "denied"
        and row["actor_email"] == AUDIT_EDITOR_EMAIL
    ]
    assert denied_rows, "403 未落审计"
    assert denied_rows[0]["object_type"] == "run"
    assert denied_rows[0]["detail"] == {"status_code": 403}

    serialized = str(items).lower()
    assert "admin-demo-2026" not in serialized
    assert "editor-demo-2026" not in serialized
    assert AUDIT_PASSWORD.lower() not in serialized
    assert SESSION_COOKIE not in serialized

    workbench_admin = _client(AUDIT_ADMIN_EMAIL, AUDIT_PASSWORD)
    scoped = workbench_admin.get(
        "/api/v1/admin/audit", params={"workbench_id": workbench_id}
    )
    assert scoped.status_code == 200
    assert scoped.json()["items"]
    assert all(
        row["workbench_id"] == workbench_id for row in scoped.json()["items"]
    )
    missing_scope = workbench_admin.get("/api/v1/admin/audit")
    assert missing_scope.status_code == 403
    assert "workbench_id required" in missing_scope.json()["detail"]

    cross = workbench_admin.get(
        "/api/v1/admin/audit", params={"workbench_id": second_id}
    )
    assert cross.status_code == 403
    assert "not a workbench member" in cross.json()["detail"]

    editor_audit = editor.get(
        "/api/v1/admin/audit", params={"workbench_id": workbench_id}
    )
    assert editor_audit.status_code == 403
    assert "workbench admin only" in editor_audit.json()["detail"]