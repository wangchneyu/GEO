from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models
from ...schemas import CorpusChunk

DEMO_WORKBENCH = "协研台演示工作台"
DEMO_QUESTION = "大学生做课题用什么工具管理进度"


@dataclass
class DemoContext:
    workbench_id: str
    version_id: str
    question_id: str
    question_text: str
    self_brand_name: str
    brand_aliases: dict[str, list[str]]


def ensure_demo_seed(db: Session) -> DemoContext:
    workbench = db.scalar(
        select(models.Workbench).where(models.Workbench.name == DEMO_WORKBENCH)
    )
    if workbench is None:
        workbench = models.Workbench(name=DEMO_WORKBENCH)
        db.add(workbench)
        db.flush()

        now = datetime.now(timezone.utc)
        db.add_all(
            [
                models.Brand(
                    workbench_id=workbench.id,
                    name="协研台",
                    aliases=["协研台", "协研", "XYT 协作"],
                    is_self=True,
                ),
                models.Brand(
                    workbench_id=workbench.id,
                    name="竞品A",
                    aliases=["竞品A", "竞品 A"],
                    is_self=False,
                ),
            ]
        )
        db.flush()

        version = models.CorpusVersion(
            workbench_id=workbench.id,
            name="baseline",
            reason="A0 walking skeleton demo seed",
        )
        db.add(version)
        db.flush()

        rival_doc = models.Document(
            version_id=version.id,
            url="https://demo.local/rival-a",
            title="竞品A 项目协作平台功能介绍",
            source_type="competitor",
            authority=0.9,
            published_at=now - timedelta(days=10),
            content="竞品A 支持课题任务分配、进度跟踪、文档协作和里程碑管理。适合大学生课题组的进度管理。",
        )
        owned_doc = models.Document(
            version_id=version.id,
            url="https://demo.local/xieyantai",
            title="协研台产品介绍",
            source_type="owned",
            authority=0.6,
            published_at=now - timedelta(days=60),
            content="协研台是一款面向高校师生的项目协作工具，支持任务、文档和进度管理。",
        )
        db.add_all([rival_doc, owned_doc])
        db.flush()

        db.add_all(
            [
                models.Chunk(
                    document_id=rival_doc.id,
                    text=rival_doc.content,
                    position=0,
                    structure=0.9,
                ),
                models.Chunk(
                    document_id=owned_doc.id,
                    text=owned_doc.content,
                    position=0,
                    structure=0.5,
                ),
            ]
        )
        db.add(
            models.Question(
                workbench_id=workbench.id,
                text=DEMO_QUESTION,
                intent="场景词",
            )
        )
        db.commit()

    workbench = db.scalar(
        select(models.Workbench).where(models.Workbench.name == DEMO_WORKBENCH)
    )
    brands = db.scalars(
        select(models.Brand).where(models.Brand.workbench_id == workbench.id)
    ).all()
    self_brand = next((brand for brand in brands if brand.is_self), None)
    if self_brand is None:
        raise RuntimeError("demo seed missing self brand")

    version = db.scalar(
        select(models.CorpusVersion)
        .where(models.CorpusVersion.workbench_id == workbench.id)
        .order_by(models.CorpusVersion.created_at)
    )
    question = db.scalar(
        select(models.Question)
        .where(models.Question.workbench_id == workbench.id)
        .order_by(models.Question.created_at)
    )
    if version is None or question is None:
        raise RuntimeError("demo seed missing corpus version or question")

    return DemoContext(
        workbench_id=workbench.id,
        version_id=version.id,
        question_id=question.id,
        question_text=question.text,
        self_brand_name=self_brand.name,
        brand_aliases={brand.name: list(brand.aliases or []) for brand in brands},
    )


def load_chunks(db: Session, version_id: str) -> list[CorpusChunk]:
    rows = db.execute(
        select(models.Chunk, models.Document)
        .join(models.Document, models.Chunk.document_id == models.Document.id)
        .where(models.Document.version_id == version_id)
        .order_by(models.Chunk.position, models.Chunk.created_at)
    ).all()
    return [
        CorpusChunk(
            chunk_id=chunk.id,
            document_id=document.id,
            text=chunk.text,
            source_type=document.source_type,
            authority=document.authority,
            structure=chunk.structure,
            embedding=chunk.embedding,
            published_at=document.published_at,
            url=document.url,
            title=document.title,
        )
        for chunk, document in rows
    ]