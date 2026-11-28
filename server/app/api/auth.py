"""A5 认证 API：登录 / 登出 / 当前用户（契约 02 §3B）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..schemas import LoginOut, LoginRequest, OkOut
from ..services.auth import (
    SESSION_COOKIE,
    SESSION_TTL,
    create_session,
    current_user,
    load_auth_user,
    revoke_session,
    user_payload,
    verify_dummy,
    verify_password,
)

router = APIRouter(prefix="/api/v1", tags=["auth"])


@router.post("/auth/login", response_model=LoginOut)
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    email = body.email.strip().lower()

    user = db.scalar(select(models.User).where(models.User.email == email))
    if user is None:
        verify_dummy(body.password)
        raise HTTPException(status_code=401, detail="invalid email or password")
    if user.id:
        request.state.audit_actor_user_id = user.id
    if not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="invalid email or password")

    token = create_session(db, user)
    auth_user = load_auth_user(db, token)
    if auth_user is None:
        raise HTTPException(status_code=401, detail="invalid email or password")

    request.state.audit_actor_user_id = user.id
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=int(SESSION_TTL.total_seconds()),
        httponly=True,
        samesite="lax",
        path="/",
        secure=False,
    )
    return LoginOut(user=user_payload(auth_user))


@router.post("/auth/logout", response_model=OkOut)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    auth_user = getattr(request.state, "auth_user", None)
    if auth_user is not None:
        request.state.audit_actor_user_id = auth_user.user_id
    revoke_session(db, request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(key=SESSION_COOKIE, path="/")
    return OkOut(ok=True)


@router.get("/me", response_model=LoginOut)
def me(user=Depends(current_user)):
    return LoginOut(user=user_payload(user))