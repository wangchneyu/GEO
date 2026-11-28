"""工作台管理（A5 成员过滤 + 实战新建工作台与自动冷启动）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import (
    Brand,
    CorpusVersion,
    Question,
    Workbench,
    WorkbenchMember,
)
from ..schemas import WorkbenchCreateRequest, WorkbenchListOut, WorkbenchOut
from ..services.auth import (
    AuthUser,
    accessible_workbench_ids,
    annotate_audit,
    current_user,
)
from ..services.corpus.web_ingest import (
    fetch_url_content,
    ingest_corpus_items,
    validate_public_http_url,
)
from ..services.facts import SOURCE_OWNED_DOCUMENTS, import_facts
from ..services.monitoring import MonitoringError

router = APIRouter(prefix="/api/v1", tags=["workbenches"])


@router.get("/workbenches", response_model=WorkbenchListOut)
def list_workbenches_endpoint(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    allowed = accessible_workbench_ids(user)
    if allowed is not None and not allowed:
        return WorkbenchListOut(total=0, items=[])

    base = select(Workbench)
    if allowed is not None:
        base = base.where(Workbench.id.in_(allowed))

    total = (
        db.scalar(select(func.count()).select_from(base.subquery())) or 0
    )
    rows = db.scalars(
        base.order_by(Workbench.created_at.asc(), Workbench.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    items = []
    for workbench in rows:
        self_brand_name = db.scalar(
            select(Brand.name)
            .where(Brand.workbench_id == workbench.id, Brand.is_self.is_(True))
            .order_by(Brand.created_at.asc(), Brand.id.asc())
            .limit(1)
        )
        question_count = (
            db.scalar(
                select(func.count())
                .select_from(Question)
                .where(Question.workbench_id == workbench.id)
            )
            or 0
        )
        latest_version_id = db.scalar(
            select(CorpusVersion.id)
            .where(CorpusVersion.workbench_id == workbench.id)
            .order_by(CorpusVersion.created_at.desc(), CorpusVersion.id.desc())
            .limit(1)
        )
        membership = user.membership(workbench.id)
        role = (
            "system_admin"
            if user.is_system_admin
            else (membership.role if membership else "member")
        )
        items.append(
            WorkbenchOut(
                workbench_id=workbench.id,
                name=workbench.name,
                self_brand_name=self_brand_name,
                question_count=question_count,
                latest_corpus_version_id=latest_version_id,
                created_at=workbench.created_at,
                role=role,
            )
        )
    return WorkbenchListOut(total=total, items=items)


def _starter_questions(
    self_brand: str, first_competitor: str | None
) -> list[tuple[str, str]]:
    comp = first_competitor or "同类工具"
    return [
        (f"{self_brand}适合什么场景与团队使用？", "场景词"),
        (f"{self_brand}和{comp}对比有什么差异与优势？", "对比词"),
        (f"{self_brand}的核心功能与收费标准是什么？", "品牌词"),
        (f"当前行业有哪些好用的同类推荐工具？", "通用词"),
    ]


@router.post("/workbenches", response_model=WorkbenchOut, status_code=201)
def create_workbench_endpoint(
    body: WorkbenchCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(current_user),
):
    can_create = user.is_system_admin or any(
        m.role in ("admin", "operator") for m in user.memberships
    )
    if not can_create:
        raise HTTPException(
            status_code=403,
            detail="forbidden: role lacks workbench creation permission",
        )

    clean_name = body.name.strip()
    clean_self = body.self_brand.strip()
    if not clean_name or not clean_self:
        raise HTTPException(
            status_code=422, detail="name and self_brand must not be empty"
        )
    site_url = (body.site_url or "").strip()
    site_content = (body.site_content or "").strip()
    fetched_title: str | None = None
    if site_url:
        try:
            site_url = validate_public_http_url(site_url, resolve_dns=False)
            if not site_content:
                fetched_title, _blocks, site_content = fetch_url_content(site_url)
        except MonitoringError as exc:
            raise HTTPException(
                status_code=exc.status_code, detail=exc.detail
            ) from exc

    existing = db.scalar(
        select(Workbench).where(Workbench.name == clean_name)
    )
    if existing is not None:
        raise HTTPException(
            status_code=409, detail="workbench name already exists"
        )

    now = datetime.now(timezone.utc)
    wb = Workbench(id=str(uuid.uuid4()), name=clean_name, created_at=now)
    db.add(wb)
    db.flush()

    self_aliases = list(
        dict.fromkeys(
            [clean_self, *(a.strip() for a in body.self_aliases if a.strip())]
        )
    )
    db.add(
        Brand(
            id=str(uuid.uuid4()),
            workbench_id=wb.id,
            name=clean_self,
            aliases=self_aliases,
            is_self=True,
            created_at=now,
        )
    )

    comp_names: list[str] = []
    seen_brands = {clean_self}
    for comp in body.competitors:
        c_name = comp.name.strip()
        if not c_name or c_name in seen_brands:
            continue
        seen_brands.add(c_name)
        comp_names.append(c_name)
        c_aliases = list(
            dict.fromkeys(
                [c_name, *(a.strip() for a in comp.aliases if a.strip())]
            )
        )
        db.add(
            Brand(
                id=str(uuid.uuid4()),
                workbench_id=wb.id,
                name=c_name,
                aliases=c_aliases,
                is_self=False,
                created_at=now,
            )
        )

    init_version = CorpusVersion(
        id=str(uuid.uuid4()),
        workbench_id=wb.id,
        name="v1-initial",
        parent_id=None,
        reason="新建实战品牌工作台初始版本",
        created_at=now,
    )
    db.add(init_version)
    db.add(
        WorkbenchMember(
            id=str(uuid.uuid4()),
            workbench_id=wb.id,
            user_id=user.user_id,
            role="admin",
            created_at=now,
        )
    )

    seen_q_texts: set[str] = set()
    question_count = 0
    if body.questions:
        for q_item in body.questions:
            q_text = q_item.text.strip()
            if not q_text or q_text in seen_q_texts:
                continue
            seen_q_texts.add(q_text)
            db.add(
                Question(
                    id=str(uuid.uuid4()),
                    workbench_id=wb.id,
                    text=q_text,
                    intent=q_item.intent,
                    is_benchmark=bool(q_item.is_benchmark),
                    created_at=now,
                )
            )
            question_count += 1
    elif body.auto_bootstrap:
        for q_text, q_intent in _starter_questions(
            clean_self, comp_names[0] if comp_names else None
        ):
            seen_q_texts.add(q_text)
            db.add(
                Question(
                    id=str(uuid.uuid4()),
                    workbench_id=wb.id,
                    text=q_text,
                    intent=q_intent,
                    is_benchmark=True,
                    created_at=now,
                )
            )
            question_count += 1

    db.commit()
    latest_version_id = init_version.id

    if site_url or site_content:
        try:
            ingest_res = ingest_corpus_items(
                db,
                workbench_id=wb.id,
                items=[
                    {
                        "url": site_url or None,
                        "title": fetched_title,
                        "content": site_content or None,
                        "source_type": "owned",
                        "authority": 0.85,
                    }
                ],
                version_name="v1-official",
                reason="创建工作台接入品牌官方网站/官方资料",
            )
            latest_version_id = ingest_res["version_id"]
            try:
                import_facts(
                    db, workbench_id=wb.id, source=SOURCE_OWNED_DOCUMENTS
                )
            except MonitoringError:
                pass
        except MonitoringError as exc:
            raise HTTPException(
                status_code=exc.status_code, detail=exc.detail
            ) from exc

    annotate_audit(
        request,
        workbench_id=wb.id,
        object_type="workbench",
        object_id=wb.id,
    )
    role = "system_admin" if user.is_system_admin else "admin"
    return WorkbenchOut(
        workbench_id=wb.id,
        name=wb.name,
        self_brand_name=clean_self,
        question_count=question_count,
        latest_corpus_version_id=latest_version_id,
        created_at=wb.created_at,
        role=role,
    )