"""A5 认证门与审计中间件（契约 02 §3B）。

- `/api/v1/**` 除 health / auth/login / auth/logout 外，无有效会话一律 401。
- 所有非 GET 请求写 audit_logs；401/403 result=denied，其他错误 result=error。
- 审计不含密码/token/cookie；action 中的 UUID 段归一化为 `{id}` 便于精确过滤。
"""

from __future__ import annotations

import re

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .db import SessionLocal
from .services.audit import write_audit
from .services.auth import SESSION_COOKIE, AuthUser, load_auth_user

PUBLIC_API_PATHS = frozenset(
    {
        "/api/v1/health",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
    }
)

_UUID_SEGMENT = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def normalize_action(method: str, path: str) -> str:
    if path == "/api/v1/auth/login":
        return "auth.login"
    if path == "/api/v1/auth/logout":
        return "auth.logout"
    return f"{method} {_UUID_SEGMENT.sub('{id}', path)}"


def client_ip(request: Request) -> str | None:
    if request.client is None:
        return None
    return request.client.host


def audit_result(status_code: int) -> str:
    if status_code in (401, 403):
        return "denied"
    if status_code >= 400:
        return "error"
    return "success"


class AuthGateMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api/v1") or request.method == "OPTIONS":
            return await call_next(request)

        token = request.cookies.get(SESSION_COOKIE)
        user: AuthUser | None = None
        if token:
            with SessionLocal() as db:
                user = load_auth_user(db, token)
        request.state.auth_user = user

        if path not in PUBLIC_API_PATHS and user is None:
            write_audit(
                action=normalize_action(request.method, path),
                result="denied",
                detail={"status_code": 401},
                ip=client_ip(request),
            )
            return JSONResponse(
                status_code=401,
                content={"detail": "authentication required"},
                headers={"WWW-Authenticate": "Cookie"},
            )

        response = await call_next(request)

        if request.method != "GET":
            actor = getattr(request.state, "audit_actor_user_id", None)
            if actor is None and user is not None:
                actor = user.user_id
            workbench_id = getattr(request.state, "audit_workbench_id", None)
            if workbench_id is None:
                workbench_id = request.query_params.get("workbench_id")
            write_audit(
                action=normalize_action(request.method, path),
                result=audit_result(response.status_code),
                actor_user_id=actor,
                workbench_id=workbench_id or None,
                object_type=getattr(request.state, "audit_object_type", None),
                object_id=getattr(request.state, "audit_object_id", None),
                detail={"status_code": response.status_code},
                ip=client_ip(request),
            )
        return response