"""A5 演示账号种子（幂等）。

用法（在 server/ 下）：
    D:/homework3/.venv/Scripts/python -m scripts.seed.seed_users

- 已存在的用户不重建、不重置密码，只补齐缺失的成员关系。
- 演示账号密码只写在本脚本与 README；不写日志。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.services.auth import hash_password
from app.services.corpus import DEMO_WORKBENCH

SECOND_WORKBENCH = "协研台第二工作台（跨工作台测试）"

ACCOUNTS = [
    {
        "email": "admin@geo.local",
        "password": "Admin-demo-2026",
        "display_name": "系统管理员",
        "is_system_admin": True,
        "memberships": [],
    },
    {
        "email": "demo@geo.local",
        "password": "Demo-demo-2026",
        "display_name": "演示运营管理员",
        "is_system_admin": False,
        "memberships": [(DEMO_WORKBENCH, "admin")],
    },
    {
        "email": "editor@geo.local",
        "password": "Editor-demo-2026",
        "display_name": "演示内容编辑",
        "is_system_admin": False,
        "memberships": [(DEMO_WORKBENCH, "editor")],
    },
    {
        "email": "viewer@geo.local",
        "password": "Viewer-demo-2026",
        "display_name": "演示管理层",
        "is_system_admin": False,
        "memberships": [(DEMO_WORKBENCH, "executive")],
    },
    {
        "email": "agency@geo.local",
        "password": "Agency-demo-2026",
        "display_name": "演示代理商",
        "is_system_admin": False,
        "memberships": [(DEMO_WORKBENCH, "agency"), (SECOND_WORKBENCH, "agency")],
    },
]


def _ensure_workbench(db, name: str) -> models.Workbench:
    workbench = db.scalar(
        select(models.Workbench).where(models.Workbench.name == name)
    )
    if workbench is not None:
        return workbench
    workbench = models.Workbench(
        name=name,
        created_at=datetime.now(timezone.utc),
    )
    db.add(workbench)
    db.flush()
    return workbench


def seed_users() -> dict:
    created_users = 0
    created_memberships = 0
    with SessionLocal() as db:
        demo = db.scalar(
            select(models.Workbench).where(models.Workbench.name == DEMO_WORKBENCH)
        )
        if demo is None:
            raise SystemExit(
                f"演示工作台 `{DEMO_WORKBENCH}` 不存在，请先跑 A0/A2 种子。"
            )
        for spec in ACCOUNTS:
            user = db.scalar(
                select(models.User).where(models.User.email == spec["email"])
            )
            if user is None:
                user = models.User(
                    email=spec["email"],
                    password_hash=hash_password(spec["password"]),
                    display_name=spec["display_name"],
                    is_system_admin=spec["is_system_admin"],
                    is_active=True,
                    created_at=datetime.now(timezone.utc),
                )
                db.add(user)
                db.flush()
                created_users += 1
            for workbench_name, role in spec["memberships"]:
                workbench = _ensure_workbench(db, workbench_name)
                existing = db.scalar(
                    select(models.WorkbenchMember).where(
                        models.WorkbenchMember.workbench_id == workbench.id,
                        models.WorkbenchMember.user_id == user.id,
                    )
                )
                if existing is None:
                    db.add(
                        models.WorkbenchMember(
                            workbench_id=workbench.id,
                            user_id=user.id,
                            role=role,
                            created_at=datetime.now(timezone.utc),
                        )
                    )
                    created_memberships += 1
        db.commit()
    return {
        "created_users": created_users,
        "created_memberships": created_memberships,
        "accounts": len(ACCOUNTS),
    }


if __name__ == "__main__":
    result = seed_users()
    print(
        "seed_users: accounts={accounts} created_users={created_users} "
        "created_memberships={created_memberships}".format(**result)
    )