"""A4a 地基自测：迁移（A7 后 head=0005）/ 品牌事实 / 诊断规则与 trace 隔离。

覆盖（docs/tasks/A4-optimization.md §5、契约 01 §2/§3、契约 02 §3A）：
1. 迁移链建出 A4 7 表、A5 4 表与 A7 3 表后 head 为 0005；
2. brand-facts 从 owned chunks 抽取，幂等且计数正确；
3. 诊断对构造 run 生成 weakest_stage + 建议，每条证据有 snapshot/chunk/quote；
4. 诊断输入不含 retrieval_traces（静态检查 + funnel 复用 + 证据只来自 citation）；
5. 无证据问题不生成建议，expected_gain 为 null；
6. PATCH suggestion 状态校验（200/404/409/422）；
7. 未知 workbench/run 返回 404/422 且不落库。

独立性：每个用例用唯一 workbench 名称，只追加、不清理；不调用网络与真实 LLM。
"""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, inspect as sa_inspect, select, text

from app import models
from app.db import SessionLocal, engine
from app.main import app
from app.services import diagnosis as diagnosis_service

from geo_qa import create_qa_fixture, create_run, unique_tag

SERVER_DIR = Path(__file__).resolve().parents[1]

A4_TABLES = {
    "brand_facts",
    "diagnoses",
    "diagnosis_suggestions",
    "suggestion_evidence",
    "drafts",
    "draft_claims",
    "publications",
}

A5_TABLES = {
    "users",
    "auth_sessions",
    "workbench_members",
    "audit_logs",
}

A7_TABLES = {
    "agent_sessions",
    "agent_steps",
    "agent_memories",
}

V2_TABLES = {
    "hallucination_alerts",
    "drift_checks",
    "benchmark_schedules",
}


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _diagnosis_body(workbench_id: str, run_id: str | None = None, baseline=None) -> dict:
    body: dict = {"workbench_id": workbench_id}
    if run_id is not None:
        body["current_run_id"] = run_id
    if baseline is not None:
        body["baseline_run_id"] = baseline
    return body


def _citation_chunk_ids(db, run_id: str) -> set[str]:
    return set(
        db.scalars(
            select(models.Citation.chunk_id)
            .join(
                models.Snapshot,
                models.Citation.snapshot_id == models.Snapshot.id,
            )
            .where(models.Snapshot.run_id == run_id)
        )
    )


def _diagnosis_count(db, workbench_id: str) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(models.Diagnosis)
            .where(models.Diagnosis.workbench_id == workbench_id)
        )
        or 0
    )


def _evidence_rows(db, diagnosis_id: str) -> list[models.SuggestionEvidence]:
    return list(
        db.scalars(
            select(models.SuggestionEvidence)
            .join(
                models.DiagnosisSuggestion,
                models.SuggestionEvidence.suggestion_id
                == models.DiagnosisSuggestion.id,
            )
            .where(models.DiagnosisSuggestion.diagnosis_id == diagnosis_id)
        )
    )


def _add_owned_document(db, fixture, text_value: str) -> tuple[str, str]:
    document = models.Document(
        version_id=fixture.version_id,
        url=f"https://qa.local/{fixture.tag}/extra-owned",
        title=f"QA 补充自有文档（{fixture.tag}）",
        source_type="owned",
        authority=0.8,
        published_at=datetime.now(timezone.utc) - timedelta(days=3),
        content=text_value,
    )
    db.add(document)
    db.flush()
    chunk = models.Chunk(
        document_id=document.id,
        text=text_value,
        position=0,
        structure=0.7,
    )
    db.add(chunk)
    db.commit()
    return document.id, chunk.id


# ---------------------------------------------------------------------------
# 1. 迁移 0003
# ---------------------------------------------------------------------------


def test_migrations_reach_current_head_with_a4_a5_a7_tables():
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(SERVER_DIR),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr

    inspector = sa_inspect(engine)
    tables = set(inspector.get_table_names())
    missing = A4_TABLES - tables
    assert not missing, f"迁移后缺少 A4 表：{sorted(missing)}"
    missing_a5 = A5_TABLES - tables
    assert not missing_a5, f"迁移后缺少 A5 表：{sorted(missing_a5)}"
    missing_a7 = A7_TABLES - tables
    assert not missing_a7, f"迁移后缺少 A7 表：{sorted(missing_a7)}"
    missing_v2 = V2_TABLES - tables
    assert not missing_v2, f"迁移后缺少 V2 表：{sorted(missing_v2)}"
    assert "alembic_version" in tables

    with engine.connect() as connection:
        version = connection.execute(
            text("select version_num from alembic_version")
        ).scalar()
    assert version == "0008_live_schedule_probe_mode"

    user_uniques = {
        tuple(item["column_names"])
        for item in inspector.get_unique_constraints("users")
    }
    assert ("email",) in user_uniques
    member_uniques = {
        tuple(item["column_names"])
        for item in inspector.get_unique_constraints("workbench_members")
    }
    assert ("workbench_id", "user_id") in member_uniques
    session_uniques = {
        tuple(item["column_names"])
        for item in inspector.get_unique_constraints("auth_sessions")
    }
    assert ("token_hash",) in session_uniques

    agent_step_uniques = {
        tuple(item["column_names"])
        for item in inspector.get_unique_constraints("agent_steps")
    }
    assert ("session_id", "seq") in agent_step_uniques

    fact_uniques = {
        tuple(item["column_names"])
        for item in inspector.get_unique_constraints("brand_facts")
    }
    assert ("workbench_id", "source_chunk_id", "text") in fact_uniques
    fact_indexes = {
        tuple(item["column_names"]) for item in inspector.get_indexes("brand_facts")
    }
    assert ("workbench_id", "status") in fact_indexes

    publication_uniques = {
        tuple(item["column_names"])
        for item in inspector.get_unique_constraints("publications")
    }
    assert ("draft_id", "channel") in publication_uniques
    publication_columns = {
        item["name"] for item in inspector.get_columns("publications")
    }
    assert {"retest_run_id", "retest_job_id"} <= publication_columns

    diagnosis_indexes = {
        tuple(item["column_names"])
        for item in inspector.get_indexes("diagnoses")
    }
    assert ("workbench_id", "created_at") in diagnosis_indexes


# ---------------------------------------------------------------------------
# 2. brand-facts：owned chunks 抽取与幂等
# ---------------------------------------------------------------------------


def test_brand_facts_import_owned_documents_is_idempotent():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a事实")
        extra_document_id, extra_chunk_id = _add_owned_document(
            db, fixture, "A4a 价格说明：基础版免费，团队版收费 199 元/年。"
        )
        owned_chunk_ids = {fixture.chunk_ids[0], extra_chunk_id}

    with TestClient(app) as client:
        first = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "source": "owned_documents",
            },
        )
        assert first.status_code == 200, first.text
        first_payload = first.json()
        assert first_payload["created"] == 2, first_payload
        assert first_payload["skipped"] == 0
        assert first_payload["total"] == 2

        second = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "source": "owned_documents",
            },
        )
        assert second.status_code == 200, second.text
        second_payload = second.json()
        assert second_payload == {"created": 0, "skipped": 2, "total": 2}

        listed = client.get(
            "/api/v1/brand-facts",
            params={"workbench_id": fixture.workbench_id, "limit": 100},
        )
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["total"] == 2
        assert len(body["items"]) == 2
        assert {
            item["source_chunk_id"] for item in body["items"]
        } == owned_chunk_ids, "每个 owned chunk 至少应生成 1 条事实"
        created_at = [item["created_at"] for item in body["items"]]
        assert created_at == sorted(created_at), "GET /brand-facts 必须 created_at asc"
        for item in body["items"]:
            assert item["fact_type"] in {"product", "price", "case", "faq", "policy"}
            assert item["text"].strip()
            assert item["source_document_id"] is not None
        price_items = [
            item for item in body["items"] if item["source_chunk_id"] == extra_chunk_id
        ]
        assert price_items and price_items[0]["fact_type"] == "price"

        archived = client.get(
            "/api/v1/brand-facts",
            params={"workbench_id": fixture.workbench_id, "status": "archived"},
        )
        assert archived.status_code == 200
        assert archived.json()["total"] == 0

        invalid_status = client.get(
            "/api/v1/brand-facts",
            params={"workbench_id": fixture.workbench_id, "status": "unknown"},
        )
        assert invalid_status.status_code == 422


def test_brand_facts_manual_import_dedupes_and_validates():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a手工事实")
        chunk_id = fixture.chunk_ids[0]
        document_id = fixture.document_ids[0]

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "items": [
                    {"text": "A4a 手工事实：支持私有化部署与数据导出。", "fact_type": "product"},
                    {
                        "text": "A4a 手工事实引用片段：课题组使用案例已上线。",
                        "fact_type": "case",
                        "source_chunk_id": chunk_id,
                    },
                ],
            },
        )
        assert created.status_code == 200, created.text
        assert created.json() == {"created": 2, "skipped": 0, "total": 2}

        repeated = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "items": [
                    {"text": "A4a 手工事实：支持私有化部署与数据导出。", "fact_type": "product"}
                ],
            },
        )
        assert repeated.status_code == 200
        assert repeated.json() == {"created": 0, "skipped": 1, "total": 1}

        listed = client.get(
            "/api/v1/brand-facts",
            params={"workbench_id": fixture.workbench_id, "limit": 100},
        )
        manual = [
            item
            for item in listed.json()["items"]
            if item["source_chunk_id"] == chunk_id
        ]
        assert manual and manual[0]["source_document_id"] == document_id

        invalid_type = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "items": [{"text": "A4a 非法类型", "fact_type": "other"}],
            },
        )
        assert invalid_type.status_code == 422

        empty_text = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "items": [{"text": "", "fact_type": "product"}],
            },
        )
        assert empty_text.status_code == 422

        both_forms = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "source": "owned_documents",
                "items": [{"text": "A4a 双形态", "fact_type": "product"}],
            },
        )
        assert both_forms.status_code == 422

        neither_form = client.post(
            "/api/v1/brand-facts/import",
            json={"workbench_id": fixture.workbench_id},
        )
        assert neither_form.status_code == 422

        empty_items = client.post(
            "/api/v1/brand-facts/import",
            json={"workbench_id": fixture.workbench_id, "items": []},
        )
        assert empty_items.status_code == 422

        unknown_chunk = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "items": [
                    {
                        "text": "A4a 未知片段",
                        "fact_type": "product",
                        "source_chunk_id": "00000000-0000-0000-0000-000000000000",
                    }
                ],
            },
        )
        assert unknown_chunk.status_code == 422

        too_long = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": fixture.workbench_id,
                "items": [{"text": "长" * 801, "fact_type": "product"}],
            },
        )
        assert too_long.status_code == 422

        unknown_workbench = client.post(
            "/api/v1/brand-facts/import",
            json={
                "workbench_id": "00000000-0000-0000-0000-000000000000",
                "source": "owned_documents",
            },
        )
        assert unknown_workbench.status_code == 404

        unknown_list = client.get(
            "/api/v1/brand-facts",
            params={"workbench_id": "00000000-0000-0000-0000-000000000000"},
        )
        assert unknown_list.status_code == 404


def test_brand_facts_import_without_owned_chunks_returns_422():
    with SessionLocal() as db:
        workbench = models.Workbench(name=f"A4a无自有语料工作台-{unique_tag()}")
        db.add(workbench)
        db.flush()
        version = models.CorpusVersion(
            workbench_id=workbench.id, name="competitor-only", reason="A4a 测试"
        )
        db.add(version)
        db.flush()
        document = models.Document(
            version_id=version.id,
            url="https://qa.local/a4a-competitor-only",
            title="仅竞品文档",
            source_type="competitor",
            authority=0.9,
            content="竞品片段，不含自有内容。",
        )
        db.add(document)
        db.flush()
        db.add(
            models.Chunk(document_id=document.id, text="竞品片段，不含自有内容。")
        )
        db.commit()
        workbench_id = workbench.id

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/brand-facts/import",
            json={"workbench_id": workbench_id, "source": "owned_documents"},
        )
        assert response.status_code == 422, response.text

    with SessionLocal() as db:
        count = db.scalar(
            select(func.count())
            .select_from(models.BrandFact)
            .where(models.BrandFact.workbench_id == workbench_id)
        )
        assert int(count or 0) == 0


# ---------------------------------------------------------------------------
# 3/4/5. 诊断：weakest_stage、建议证据、trace 隔离、无证据不出建议
# ---------------------------------------------------------------------------


def test_diagnosis_creates_suggestion_with_citation_evidence_only(monkeypatch):
    module_source = Path(diagnosis_service.__file__).read_text(encoding="utf-8")
    assert "RetrievalTrace" not in module_source, "诊断服务不得导入/使用 RetrievalTrace"
    assert "retrieval_traces" not in module_source, "诊断服务不得查询 retrieval_traces"

    calls = {"count": 0}
    original_funnel = diagnosis_service.compute_run_funnel

    def spy(*args, **kwargs):
        calls["count"] += 1
        return original_funnel(*args, **kwargs)

    monkeypatch.setattr(diagnosis_service, "compute_run_funnel", spy)

    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a诊断")
        run, snapshots = create_run(
            db,
            fixture,
            [
                {
                    "recommendations": [
                        (fixture.competitor_brand, 1, True, "neutral")
                    ],
                    "engine": "engine_a",
                    "terminal": "web",
                    "sample_index": 0,
                }
            ],
        )
        # 干扰项：trace 有候选片段（selected），但从未成为 citation。
        extra_document, extra_chunk = _add_owned_document(
            db, fixture, "A4a 干扰片段：仅出现在检索轨迹，不应进入证据。"
        )
        db.add(
            models.RetrievalTrace(
                snapshot_id=snapshots[0].id,
                chunk_id=extra_chunk,
                relevance=0.99,
                authority=0.9,
                freshness=1.0,
                structure=0.9,
                selected=True,
                cited=False,
            )
        )
        db.commit()
        citation_chunks = _citation_chunk_ids(db, run.id)
        run_id = run.id

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/diagnoses", json=_diagnosis_body(fixture.workbench_id, run_id)
        )
        assert response.status_code == 201, response.text
        payload = response.json()

        assert payload["current_run_id"] == run_id
        assert payload["baseline_run_id"] is None
        assert payload["weakest_stage"] == "conversion"
        assert payload["status"] == "open"
        assert payload["conclusion"]
        assert calls["count"] >= 1, "诊断必须复用 A2 compute_run_funnel 的程序聚合"

        assert len(payload["suggestions"]) == 1
        suggestion = payload["suggestions"][0]
        assert suggestion["gap_type"] == "content_missing"
        assert suggestion["execution_mode"] == "platform"
        assert suggestion["expected_gain"] is None
        assert "暂无历史效果数据" in suggestion["rationale"]
        assert suggestion["question_id"] == fixture.question_id

        assert suggestion["evidence"], "每条建议至少 1 条证据"
        for evidence in suggestion["evidence"]:
            assert evidence["snapshot_id"] in {item.id for item in snapshots}
            assert evidence["chunk_id"] in citation_chunks, (
                "证据 chunk_id 必须来自 citation，不得用 trace 候选凑数"
            )
            assert evidence["quote"]
            assert evidence["evidence_type"] == "self_absent"
            assert evidence["brand_name"] == fixture.competitor_brand
            assert evidence["rank"] == 1
            assert evidence["chunk_id"] != extra_chunk

        detail = client.get(f"/api/v1/diagnoses/{payload['diagnosis_id']}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["suggestions"] == payload["suggestions"]

        listed = client.get(
            "/api/v1/diagnoses",
            params={"workbench_id": fixture.workbench_id, "limit": 100},
        )
        assert listed.status_code == 200
        summaries = listed.json()["items"]
        assert any(
            item["diagnosis_id"] == payload["diagnosis_id"] for item in summaries
        )
        assert {"diagnosis_id", "weakest_stage", "current_run_id", "created_at"} <= set(
            summaries[0]
        )

    with SessionLocal() as db:
        evidence_rows = _evidence_rows(db, payload["diagnosis_id"])
        assert evidence_rows
        assert {row.chunk_id for row in evidence_rows} <= citation_chunks
        stored = db.get(models.Diagnosis, payload["diagnosis_id"])
        assert stored is not None and stored.current_run_id == run_id


def test_diagnosis_gap_types_and_weakest_stage_rules():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a规则")
        self_brand = fixture.self_brand
        competitor = fixture.competitor_brand

        run_pressure, _ = create_run(
            db,
            fixture,
            [
                {
                    "recommendations": [
                        (competitor, 1, True, "neutral"),
                        (self_brand, 2, False, "neutral"),
                    ]
                }
            ],
        )
        run_source, _ = create_run(
            db,
            fixture,
            [
                {
                    "recommendations": [
                        (self_brand, 1, False, "neutral"),
                        (competitor, 2, True, "neutral"),
                    ]
                }
            ],
        )
        rank_specs = [
            {"recommendations": [(self_brand, 1, True, "neutral")], "sample_index": 0},
            {
                "recommendations": [
                    (competitor, 1, False, "neutral"),
                    (self_brand, 3, True, "neutral"),
                ],
                "sample_index": 1,
            },
            {
                "recommendations": [
                    (competitor, 1, False, "neutral"),
                    (self_brand, 3, True, "neutral"),
                ],
                "sample_index": 2,
            },
        ]
        run_rank, _ = create_run(db, fixture, rank_specs)
        engine_specs = [
            {
                "recommendations": [(self_brand, 1, True, "neutral")],
                "engine": "engine_a",
            },
            {
                "recommendations": [(self_brand, 4, True, "neutral")],
                "engine": "engine_c",
            },
        ]
        run_engine, _ = create_run(db, fixture, engine_specs)

    with TestClient(app) as client:
        pressure = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(fixture.workbench_id, run_pressure.id),
        )
        assert pressure.status_code == 201, pressure.text
        pressure_payload = pressure.json()
        assert pressure_payload["weakest_stage"] == "conversion"
        pressure_suggestion = pressure_payload["suggestions"][0]
        assert pressure_suggestion["gap_type"] == "competitor_pressure"
        assert pressure_suggestion["execution_mode"] == "platform"
        assert pressure_suggestion["evidence"][0]["evidence_type"] == "rank_gap"
        assert pressure_suggestion["evidence"][0]["rank"] == 1
        assert pressure_suggestion["evidence"][0]["brand_name"] == competitor

        source = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(fixture.workbench_id, run_source.id),
        )
        assert source.status_code == 201, source.text
        source_payload = source.json()
        assert source_payload["weakest_stage"] == "conversion"
        source_suggestion = source_payload["suggestions"][0]
        assert source_suggestion["gap_type"] == "source_gap"
        assert source_suggestion["evidence"][0]["evidence_type"] == (
            "self_recalled_not_cited"
        )
        assert source_suggestion["expected_gain"] is None

        rank = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(fixture.workbench_id, run_rank.id),
        )
        assert rank.status_code == 201, rank.text
        assert rank.json()["weakest_stage"] == "rank"

        engine = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(fixture.workbench_id, run_engine.id),
        )
        assert engine.status_code == 201, engine.text
        assert engine.json()["weakest_stage"] == "engine"


def test_diagnosis_engine_gap_suggestion_uses_baseline_decline():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a引擎差")
        self_brand = fixture.self_brand
        competitor = fixture.competitor_brand
        baseline, _ = create_run(
            db,
            fixture,
            [
                {"recommendations": [(self_brand, 1, True, "neutral")], "engine": "engine_a"},
                {"recommendations": [(self_brand, 1, True, "neutral")], "engine": "engine_c"},
            ],
        )
        current, snapshots = create_run(
            db,
            fixture,
            [
                {
                    "recommendations": [
                        (competitor, 1, False, "neutral"),
                        (self_brand, 4, True, "neutral"),
                    ],
                    "engine": "engine_a",
                },
                {"recommendations": [(self_brand, 1, True, "neutral")], "engine": "engine_c"},
            ],
        )
        competitor_document_id, competitor_chunk_id = fixture.documents[1]
        competitor_chunk = db.get(models.Chunk, competitor_chunk_id)
        db.add(
            models.Citation(
                snapshot_id=snapshots[0].id,
                document_id=competitor_document_id,
                chunk_id=competitor_chunk_id,
                quote=competitor_chunk.text[:120],
            )
        )
        db.commit()
        baseline_id, current_id = baseline.id, current.id

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(fixture.workbench_id, current_id),
        )
        assert response.status_code == 201, response.text
        payload = response.json()
        assert payload["baseline_run_id"] == baseline_id, "baseline 缺省取 current 之前最近的 succeeded run"
        assert payload["weakest_stage"] == "engine"
        suggestion = payload["suggestions"][0]
        assert suggestion["gap_type"] == "engine_gap"
        assert suggestion["execution_mode"] == "need_info"
        assert suggestion["evidence"], "引擎差异建议同样必须有 citation 证据"
        assert all(
            item["evidence_type"] == "competitor_cited"
            for item in suggestion["evidence"]
        )
        assert any(
            item["chunk_id"] == competitor_chunk_id
            and item["brand_name"] == competitor
            for item in suggestion["evidence"]
        )


def test_diagnosis_without_any_citation_creates_no_suggestions():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a无证据")
        run, _ = create_run(
            db,
            fixture,
            [{"recommendations": [], "sample_index": 0}],
        )
        run_id = run.id

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(fixture.workbench_id, run_id),
        )
        assert response.status_code == 201, response.text
        payload = response.json()
        assert payload["suggestions"] == [], "无 citation 证据时不得生成建议"
        assert payload["weakest_stage"] == "conversion"

    with SessionLocal() as db:
        count = db.scalar(
            select(func.count())
            .select_from(models.DiagnosisSuggestion)
            .where(
                models.DiagnosisSuggestion.diagnosis_id == payload["diagnosis_id"]
            )
        )
        assert int(count or 0) == 0


# ---------------------------------------------------------------------------
# 6. PATCH suggestion 状态
# ---------------------------------------------------------------------------


def test_patch_suggestion_status_validation():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a建议状态")
        run, _ = create_run(
            db,
            fixture,
            [
                {
                    "recommendations": [
                        (fixture.competitor_brand, 1, True, "neutral")
                    ]
                }
            ],
        )
        other_fixture = create_qa_fixture(db, prefix="A4a建议状态B")
        other_run, _ = create_run(
            db,
            other_fixture,
            [
                {
                    "recommendations": [
                        (other_fixture.competitor_brand, 1, True, "neutral")
                    ]
                }
            ],
        )

    with TestClient(app) as client:
        diagnosis = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(fixture.workbench_id, run.id),
        ).json()
        other_diagnosis = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(other_fixture.workbench_id, other_run.id),
        ).json()
        suggestion_id = diagnosis["suggestions"][0]["suggestion_id"]
        other_suggestion_id = other_diagnosis["suggestions"][0]["suggestion_id"]
        url = f"/api/v1/diagnoses/{diagnosis['diagnosis_id']}/suggestions/{suggestion_id}"

        adopted = client.patch(url, json={"status": "adopted"})
        assert adopted.status_code == 200, adopted.text
        assert adopted.json()["status"] == "adopted"
        assert adopted.json()["suggestion_id"] == suggestion_id
        assert adopted.json()["evidence"], "PATCH 只改状态，证据仍在"

        invalid = client.patch(url, json={"status": "closed"})
        assert invalid.status_code == 422

        unknown = client.patch(
            f"/api/v1/diagnoses/{diagnosis['diagnosis_id']}/suggestions/"
            "00000000-0000-0000-0000-000000000000",
            json={"status": "done"},
        )
        assert unknown.status_code == 404

        wrong_diagnosis = client.patch(
            f"/api/v1/diagnoses/{diagnosis['diagnosis_id']}/suggestions/"
            f"{other_suggestion_id}",
            json={"status": "done"},
        )
        assert wrong_diagnosis.status_code == 404

        unknown_diagnosis = client.patch(
            "/api/v1/diagnoses/00000000-0000-0000-0000-000000000000/suggestions/"
            f"{suggestion_id}",
            json={"status": "done"},
        )
        assert unknown_diagnosis.status_code == 404

    with SessionLocal() as db:
        stored = db.get(models.Diagnosis, diagnosis["diagnosis_id"])
        stored.status = "archived"
        db.commit()

    with TestClient(app) as client:
        archived = client.patch(url, json={"status": "done"})
        assert archived.status_code == 409, archived.text


# ---------------------------------------------------------------------------
# 7. 未知 workbench / run：404 / 422 且不落库
# ---------------------------------------------------------------------------


def test_diagnosis_unknown_workbench_and_run_do_not_persist():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a校验")
        succeeded, _ = create_run(
            db, fixture, [{"recommendations": []}], status="succeeded"
        )
        failed, _ = create_run(
            db, fixture, [{"recommendations": []}], status="failed"
        )
        other = create_qa_fixture(db, prefix="A4a跨工作台")
        other_run, _ = create_run(db, other, [{"recommendations": []}])
        empty_workbench = create_qa_fixture(db, prefix="A4a空run")
        workbench_id = fixture.workbench_id
        baseline_before = _diagnosis_count(db, workbench_id)

    with TestClient(app) as client:
        unknown_workbench = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body("00000000-0000-0000-0000-000000000000"),
        )
        assert unknown_workbench.status_code == 404

        unknown_run = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(
                workbench_id, "00000000-0000-0000-0000-000000000000"
            ),
        )
        assert unknown_run.status_code == 404

        cross_workbench = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(workbench_id, other_run.id),
        )
        assert cross_workbench.status_code == 404

        failed_run = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(workbench_id, failed.id),
        )
        assert failed_run.status_code == 422

        cross_baseline = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(workbench_id, succeeded.id, baseline=other_run.id),
        )
        assert cross_baseline.status_code == 404

        same_baseline = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(workbench_id, succeeded.id, baseline=succeeded.id),
        )
        assert same_baseline.status_code == 422

        failed_baseline = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(workbench_id, succeeded.id, baseline=failed.id),
        )
        assert failed_baseline.status_code == 422

        no_succeeded_run = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(empty_workbench.workbench_id),
        )
        assert no_succeeded_run.status_code == 404

        unknown_diagnosis = client.get(
            "/api/v1/diagnoses/00000000-0000-0000-0000-000000000000"
        )
        assert unknown_diagnosis.status_code == 404

    with SessionLocal() as db:
        assert _diagnosis_count(db, workbench_id) == baseline_before, (
            "校验失败的请求不得落诊断"
        )
        assert _diagnosis_count(db, empty_workbench.workbench_id) == 0
        assert _diagnosis_count(db, other.workbench_id) == 0


# ---------------------------------------------------------------------------
# 默认 run 解析 + 同一 run 多次诊断不覆盖
# ---------------------------------------------------------------------------


def test_diagnosis_default_runs_and_multiple_diagnoses_are_kept():
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="A4a默认run")
        baseline, _ = create_run(
            db,
            fixture,
            [{"recommendations": [(fixture.self_brand, 1, True, "neutral")]}],
        )
        current, _ = create_run(
            db,
            fixture,
            [{"recommendations": [(fixture.competitor_brand, 1, True, "neutral")]}],
        )
        baseline_id, current_id = baseline.id, current.id

    with TestClient(app) as client:
        first = client.post(
            "/api/v1/diagnoses", json=_diagnosis_body(fixture.workbench_id)
        )
        assert first.status_code == 201, first.text
        first_payload = first.json()
        assert first_payload["current_run_id"] == current_id
        assert first_payload["baseline_run_id"] == baseline_id
        assert first_payload["weakest_stage"] == "conversion"
        assert first_payload["suggestions"][0]["gap_type"] == "content_missing"

        second = client.post(
            "/api/v1/diagnoses",
            json=_diagnosis_body(fixture.workbench_id, current_id),
        )
        assert second.status_code == 201, second.text
        second_payload = second.json()
        assert second_payload["diagnosis_id"] != first_payload["diagnosis_id"]
        assert second_payload["baseline_run_id"] == baseline_id

        listed = client.get(
            "/api/v1/diagnoses",
            params={"workbench_id": fixture.workbench_id, "limit": 100},
        )
        assert listed.status_code == 200
        ids = {item["diagnosis_id"] for item in listed.json()["items"]}
        assert {
            first_payload["diagnosis_id"],
            second_payload["diagnosis_id"],
        } <= ids, "同一 run 可生成多个诊断，不覆盖旧诊断"

    with SessionLocal() as db:
        rows = db.scalars(
            select(models.Diagnosis).where(
                models.Diagnosis.workbench_id == fixture.workbench_id
            )
        ).all()
        assert len(rows) == 2
        assert all(row.current_run_id == current_id for row in rows)