"""A5 鉴权：密码哈希、会话 token、角色权限矩阵、工作台访问校验。

契约锚点：docs/contracts/02-openapi.md §3B；docs/contracts/01-db-schema.md §2A。
- 密码：PBKDF2-HMAC-SHA256，随机盐 16B，迭代 310000；库中只存编码串。
- token：32B `secrets.token_urlsafe`；库中只存 SHA-256 hex。
- 服务端权限：系统管理员全通过；非成员 403（显式工作台）/404（资源 id）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models

SESSION_COOKIE = "geo_session"
SESSION_TTL = timedelta(days=7)
PBKDF2_ITERATIONS = 310_000
PBKDF2_PREFIX = "pbkdf2_sha256"

ROLES = ("admin", "operator", "editor", "executive", "agency")

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset(
        {
            "read",
            "monitor_write",
            "questions_write",
            "diagnosis_read",
            "diagnosis_write",
            "draft_write",
            "publish",
        }
    ),
    "operator": frozenset(
        {
            "read",
            "monitor_write",
            "questions_write",
            "diagnosis_read",
            "diagnosis_write",
            "draft_write",
            "publish",
        }
    ),
    "editor": frozenset({"read", "diagnosis_read", "draft_write"}),
    "executive": frozenset({"read", "diagnosis_read"}),
    "agency": frozenset(
        {
            "read",
            "monitor_write",
            "questions_write",
            "diagnosis_read",
            "diagnosis_write",
            "draft_write",
            "publish",
        }
    ),
}

ALL_PERMISSIONS = frozenset(
    {
        "read",
        "monitor_write",
        "questions_write",
        "diagnosis_read",
        "diagnosis_write",
        "draft_write",
        "publish",
        "admin",
    }
)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str, *, iterations: int = PBKDF2_ITERATIONS) -> str:
    if not password:
        raise ValueError("password must not be empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return f"{PBKDF2_PREFIX}${iterations}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        prefix, iterations_raw, salt_raw, digest_raw = encoded.split("$", 3)
        if prefix != PBKDF2_PREFIX:
            return False
        iterations = int(iterations_raw)
        if iterations < 300_000:
            return False
        salt = _unb64(salt_raw)
        expected = _unb64(digest_raw)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return hmac.compare_digest(candidate, expected)


_DUMMY_HASH = hash_password(secrets.token_hex(16))


def verify_dummy(password: str) -> None:
    """邮箱不存在时也执行一次 PBKDF2，避免明显的时序差。"""
    verify_password(password, _DUMMY_HASH)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Membership:
    workbench_id: str
    name: str
    role: str


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    email: str
    display_name: str
    is_system_admin: bool
    memberships: tuple[Membership, ...] = field(default_factory=tuple)

    def membership(self, workbench_id: str) -> Membership | None:
        for item in self.memberships:
            if item.workbench_id == workbench_id:
                return item
        return None

    def permissions_for(self, workbench_id: str) -> frozenset[str]:
        if self.is_system_admin:
            return ALL_PERMISSIONS
        member = self.membership(workbench_id)
        if member is None:
            return frozenset()
        return ROLE_PERMISSIONS.get(member.role, frozenset())

    def can(self, workbench_id: str, permission: str) -> bool:
        return permission in self.permissions_for(workbench_id)


def load_auth_user(db: Session, token: str | None) -> AuthUser | None:
    if not token:
        return None
    session = db.scalar(
        select(models.AuthSession).where(
            models.AuthSession.token_hash == hash_token(token),
            models.AuthSession.revoked_at.is_(None),
            models.AuthSession.expires_at > utcnow(),
        )
    )
    if session is None:
        return None
    user = db.get(models.User, session.user_id)
    if user is None or not user.is_active:
        return None
    rows = db.execute(
        select(models.WorkbenchMember, models.Workbench)
        .join(
            models.Workbench,
            models.Workbench.id == models.WorkbenchMember.workbench_id,
        )
        .where(models.WorkbenchMember.user_id == user.id)
        .order_by(models.Workbench.created_at.asc(), models.Workbench.id.asc())
    ).all()
    memberships = tuple(
        Membership(
            workbench_id=member.workbench_id,
            name=workbench.name,
            role=member.role,
        )
        for member, workbench in rows
    )
    return AuthUser(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_system_admin=bool(user.is_system_admin),
        memberships=memberships,
    )


def user_payload(user: AuthUser) -> dict:
    return {
        "user_id": user.user_id,
        "email": user.email,
        "display_name": user.display_name,
        "is_system_admin": user.is_system_admin,
        "memberships": [
            {
                "workbench_id": item.workbench_id,
                "name": item.name,
                "role": item.role,
            }
            for item in user.memberships
        ],
    }


def create_session(db: Session, user: models.User) -> str:
    token = new_token()
    now = utcnow()
    db.add(
        models.AuthSession(
            user_id=user.id,
            token_hash=hash_token(token),
            created_at=now,
            expires_at=now + SESSION_TTL,
        )
    )
    user.last_login_at = now
    db.commit()
    return token


def revoke_session(db: Session, token: str | None) -> None:
    if not token:
        return
    session = db.scalar(
        select(models.AuthSession).where(
            models.AuthSession.token_hash == hash_token(token),
            models.AuthSession.revoked_at.is_(None),
        )
    )
    if session is not None:
        session.revoked_at = utcnow()
        db.commit()


def optional_auth_from_cookie(db: Session, request: Request) -> AuthUser | None:
    return load_auth_user(db, request.cookies.get(SESSION_COOKIE))


def current_user(request: Request) -> AuthUser:
    user = getattr(request.state, "auth_user", None)
    if not isinstance(user, AuthUser):
        raise HTTPException(status_code=401, detail="authentication required")
    return user


def annotate_audit(
    request: Request,
    *,
    workbench_id: str | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
) -> None:
    if workbench_id:
        request.state.audit_workbench_id = workbench_id
    if object_type:
        request.state.audit_object_type = object_type
    if object_id:
        request.state.audit_object_id = object_id


def accessible_workbench_ids(user: AuthUser) -> list[str] | None:
    """系统管理员返回 None（不过滤）；其他用户返回成员工作台 id。"""
    if user.is_system_admin:
        return None
    return [item.workbench_id for item in user.memberships]


def ensure_workbench_access(
    request: Request,
    db: Session,
    user: AuthUser,
    workbench_id: str,
    permission: str,
) -> models.Workbench:
    workbench = db.get(models.Workbench, workbench_id)
    if workbench is None:
        raise HTTPException(status_code=404, detail="workbench not found")
    annotate_audit(request, workbench_id=workbench_id)
    if user.is_system_admin:
        return workbench
    member = user.membership(workbench_id)
    if member is None:
        raise HTTPException(
            status_code=403, detail="forbidden: not a workbench member"
        )
    if permission not in ROLE_PERMISSIONS.get(member.role, frozenset()):
        raise HTTPException(
            status_code=403, detail=f"forbidden: role lacks {permission}"
        )
    return workbench


def ensure_resource_access(
    request: Request,
    user: AuthUser,
    workbench_id: str,
    permission: str,
) -> None:
    """资源 id 访问：非成员一律 404；成员缺权限 403。"""
    annotate_audit(request, workbench_id=workbench_id)
    if user.is_system_admin:
        return
    member = user.membership(workbench_id)
    if member is None:
        raise HTTPException(status_code=404, detail="resource not found")
    if permission not in ROLE_PERMISSIONS.get(member.role, frozenset()):
        raise HTTPException(
            status_code=403, detail=f"forbidden: role lacks {permission}"
        )


def require_system_admin(user: AuthUser) -> None:
    if not user.is_system_admin:
        raise HTTPException(status_code=403, detail="forbidden: system admin only")


def serialize_memberships(memberships: Iterable[Membership]) -> list[dict]:
    return [
        {"workbench_id": item.workbench_id, "name": item.name, "role": item.role}
        for item in memberships
    ]