"""A5 审计写入（契约 02 §3B）。

- 写审计使用独立 Session；失败只记录日志，不影响业务事务。
- detail 只允许必要字段（如 status_code）；禁止密码/token/cookie/密钥。
"""

from __future__ import annotations

import logging
from typing import Any

from .. import models
from ..db import SessionLocal

logger = logging.getLogger("geo.audit")

_ALLOWED_DETAIL_KEYS = {"status_code"}


def sanitize_detail(detail: dict[str, Any] | None) -> dict[str, Any] | None:
    if not detail:
        return None
    cleaned = {
        key: value
        for key, value in detail.items()
        if key in _ALLOWED_DETAIL_KEYS
    }
    return cleaned or None


def write_audit(
    *,
    action: str,
    result: str,
    actor_user_id: str | None = None,
    workbench_id: str | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
    detail: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    try:
        with SessionLocal() as db:
            db.add(
                models.AuditLog(
                    workbench_id=workbench_id,
                    actor_user_id=actor_user_id,
                    action=action[:160],
                    object_type=(object_type or None),
                    object_id=(str(object_id)[:36] if object_id else None),
                    result=result,
                    detail=sanitize_detail(detail),
                    ip=(ip or None),
                )
            )
            db.commit()
    except Exception:  # noqa: BLE001 - 审计失败不得影响业务
        logger.exception("failed to write audit log action=%s result=%s", action, result)