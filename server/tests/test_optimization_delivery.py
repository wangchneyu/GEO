"""A4b 交付自测：LLM Provider → 草稿核验 → 发布 → 复测对比 → 归因。

覆盖 docs/tasks/A4-optimization.md §4/§6/§7 与契约 01/02/05/06：
1. Mock 确定性、6–10 句、不编造数字；无密钥 OpenAI 调用显式报配置错误且不落草稿；
2. 无 facts 422；逐句 claims；手工插入无依据/禁用词句子被核验拒绝，发布 409 且不写语料；
3. rewrite 只改有问题句；无问题 409；
4. 发布事务新建语料版本/文档/片段，旧版本行与内容不变；重复发布 200 且不新增版本；
5. 复测首次 202、重复 200 同一 run；等待成功后 comparison 指标/CI/显著性与快照重算一致；
6. 归因只统计命中发布稿 document_id 的引用；无命中为空；未知 run 404；
7. 写作输入隔离：生成草稿期间不查询 retrieval_traces。

独立性：每个用例使用唯一 workbench/run，只追加不清理；Mock LLM，不访问网络。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config as config_module
from app import models
from app.db import SessionLocal
from app.main import app
from app.services import drafts as drafts_service
from app.services import jobs as jobs_service
from app.services import llm as llm_service
from app.services.drafts import split_sentences
from geo_qa import (
    api_snapshot_payloads,
    create_qa_fixture,
    create_run,
    recompute_run_metrics,
)

FACT_TEXT = "青禾助手支持课题任务分配与进度跟踪，服务 12 个学院。"
QUESTION_TEXT = "如何选择课题进度管理工具"
SELF_BRAND = "青禾助手"
COMPETITOR_BRAND = "星图竞品"
METRICS = ("visibility_score", "mention_rate", "top1_rate", "top3_rate")
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _setup(db: Session, prefix: str):
    fixture = create_qa_fixture(
        db,
        prefix=prefix,
        brand_specs=[
            (SELF_BRAND, [SELF_BRAND], True),
            (COMPETITOR_BRAND, [COMPETITOR_BRAND], False),
        ],
        question_text=QUESTION_TEXT,
        chunk_texts=[
            FACT_TEXT,
            f"{COMPETITOR_BRAND}支持文档协作与里程碑管理。",
        ],
    )
    return fixture


def _import_fact(client: TestClient, workbench_id: str, text: str = FACT_TEXT) -> None:
    response = client.post(
        "/api/v1/brand-facts/import",
        json={
            "workbench_id": workbench_id,
            "items": [{"text": text, "fact_type": "product"}],
        },
    )
    assert response.status_code == 200, response.text


def _create_draft(
    client: TestClient,
    fixture,
    *,
    diagnosis_id: str | None = None,
    draft_type: str = "hosted_page",
) -> dict:
    body = {
        "workbench_id": fixture.workbench_id,
        "question_id": fixture.question_id,
        "draft_type": draft_type,
    }
    if diagnosis_id is not None:
        body["diagnosis_id"] = diagnosis_id
    response = client.post("/api/v1/drafts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _publish(client: TestClient, fixture, draft_id: str, channel: str = "hosted_site"):
    return client.post(
        "/api/v1/publications",
        json={
            "workbench_id": fixture.workbench_id,
            "draft_id": draft_id,
            "channel": channel,
        },
    )


def _workbench_count(db: Session, model, workbench_id: str) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(model)
            .where(model.workbench_id == workbench_id)
        )
        or 0
    )


def _body_sentences(body: str) -> list[str]:
    sentences: list[str] = []
    for line in body.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        sentences.extend(split_sentences(line))
    return sentences


# ---------------------------------------------------------------------------
# 1. LLM Provider：确定性、可解释 usage、无密钥显式失败
# ---------------------------------------------------------------------------


def test_mock_deterministic_sentences_and_missing_key(monkeypatch):
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4b Mock 工作台")
        _import_fact(client, fixture.workbench_id)

        first = _create_draft(client, fixture)
        second = _create_draft(client, fixture)

        assert first["title"] == second["title"]
        assert first["body_markdown"] == second["body_markdown"]
        assert first["model"] == "mock-geo-1"

        sentences = _body_sentences(first["body_markdown"])
        assert 6 <= len(sentences) <= 10, sentences
        assert SELF_BRAND in first["title"]
        assert "如何选择课题进度管理工具" in first["body_markdown"]

        fact_numbers = set(NUMBER_RE.findall(FACT_TEXT))
        body_numbers = set(NUMBER_RE.findall(first["body_markdown"]))
        assert body_numbers <= fact_numbers, (body_numbers, fact_numbers)
        assert "999" not in first["body_markdown"]

        usage = first["usage"]
        for key in (
            "provider",
            "model",
            "prompt_tokens",
            "completion_tokens",
            "latency_ms",
            "call_site",
            "estimated",
        ):
            assert key in usage, usage
        assert usage["call_site"] == "draft_generate"
        assert usage["estimated"] is True
        assert first["status"] == "verified"
        assert first["claims"]

        # 坏 JSON / 超时注入：重试后 502，且不落半成品草稿。
        before = _workbench_count(db, models.Draft, fixture.workbench_id)
        for injected in ("not-json", TimeoutError("mock timeout")):
            provider = llm_service.MockLLMProvider(responses=[injected])
            monkeypatch.setattr(
                drafts_service, "get_llm_provider", lambda p=provider: p
            )
            response = client.post(
                "/api/v1/drafts",
                json={
                    "workbench_id": fixture.workbench_id,
                    "question_id": fixture.question_id,
                    "draft_type": "hosted_page",
                },
            )
            assert response.status_code == 502, response.text
        db.expire_all()
        assert (
            _workbench_count(db, models.Draft, fixture.workbench_id) == before
        )
        monkeypatch.undo()

        # 无密钥：工厂创建不报错，首次调用显式 LLMConfigError；API 502 且不落草稿。
        monkeypatch.setattr(config_module, "LLM_PROVIDER", "openai_compatible")
        monkeypatch.setattr(config_module, "LLM_API_KEY", "")
        parent = llm_service.get_llm_provider()  # 不应抛错
        with pytest.raises(llm_service.LLMConfigError):
            parent.chat([llm_service.LlmMessage("user", "ping")])

        before = _workbench_count(db, models.Draft, fixture.workbench_id)
        response = client.post(
            "/api/v1/drafts",
            json={
                "workbench_id": fixture.workbench_id,
                "question_id": fixture.question_id,
                "draft_type": "hosted_page",
            },
        )
        assert response.status_code == 502, response.text
        assert "LLM_API_KEY" in response.text
        db.expire_all()
        assert (
            _workbench_count(db, models.Draft, fixture.workbench_id) == before
        )


# ---------------------------------------------------------------------------
# 2. 无 facts / claims / 无依据与禁用词阻止发布
# ---------------------------------------------------------------------------


def test_verification_blocks_publish_without_new_corpus_rows():
    with TestClient(app) as client, SessionLocal() as db:
        no_facts = _setup(db, "A4b 无事实工作台")
        response = client.post(
            "/api/v1/drafts",
            json={
                "workbench_id": no_facts.workbench_id,
                "question_id": no_facts.question_id,
                "draft_type": "hosted_page",
            },
        )
        assert response.status_code == 422, response.text
        assert "facts" in response.text

        fixture = _setup(db, "A4b 核验工作台")
        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(client, fixture)
        assert draft["status"] == "verified"
        assert draft["claims"]
        assert {claim["verdict"] for claim in draft["claims"]} == {"supported"}
        assert any(claim["fact_id"] for claim in draft["claims"])

        # 手工插入无依据事实句 → unsupported → rejected。
        bad_sentence = "青禾助手覆盖 999 个学院。"
        body = draft["body_markdown"].rstrip() + "\n" + bad_sentence
        response = client.patch(
            f"/api/v1/drafts/{draft['draft_id']}", json={"body_markdown": body}
        )
        assert response.status_code == 200, response.text
        rejected = response.json()
        assert rejected["status"] == "rejected"
        unsupported = [
            claim for claim in rejected["claims"] if claim["verdict"] == "unsupported"
        ]
        assert unsupported and bad_sentence in unsupported[0]["sentence"]

        verified_again = client.post(f"/api/v1/drafts/{draft['draft_id']}/verify")
        assert verified_again.status_code == 200, verified_again.text
        assert verified_again.json()["status"] == "rejected"

        # 无数字但无事实依据的句子同样必须 unsupported（不能按“最相近事实”放行）。
        no_number_bad = "青禾助手提供量子计算服务。"
        response = client.patch(
            f"/api/v1/drafts/{draft['draft_id']}",
            json={"body_markdown": draft["body_markdown"] + no_number_bad},
        )
        assert response.status_code == 200, response.text
        no_number_claims = response.json()["claims"]
        assert any(
            claim["verdict"] == "unsupported"
            and no_number_bad in claim["sentence"]
            for claim in no_number_claims
        )

        versions_before = _workbench_count(
            db, models.CorpusVersion, fixture.workbench_id
        )
        publications_before = _workbench_count(
            db, models.Publication, fixture.workbench_id
        )
        response = _publish(client, fixture, draft["draft_id"])
        assert response.status_code == 409, response.text
        db.expire_all()
        assert (
            _workbench_count(db, models.CorpusVersion, fixture.workbench_id)
            == versions_before
        )
        assert (
            _workbench_count(db, models.Publication, fixture.workbench_id)
            == publications_before
        )

        # 禁用词 → forbidden → rejected；发布仍 409，语料版本不增加。
        forbidden_body = rejected["body_markdown"] + "\n本产品绝对保证效果。"
        response = client.patch(
            f"/api/v1/drafts/{draft['draft_id']}",
            json={"body_markdown": forbidden_body},
        )
        assert response.status_code == 200, response.text
        forbidden = response.json()
        assert forbidden["status"] == "rejected"
        assert any(
            claim["verdict"] == "forbidden" for claim in forbidden["claims"]
        )
        response = _publish(client, fixture, draft["draft_id"])
        assert response.status_code == 409, response.text
        db.expire_all()
        assert (
            _workbench_count(db, models.CorpusVersion, fixture.workbench_id)
            == versions_before
        )


# ---------------------------------------------------------------------------
# 3. rewrite：只重写 unsupported/forbidden 句；无问题 409
# ---------------------------------------------------------------------------


def test_rewrite_only_problem_sentences_and_conflict_when_clean(monkeypatch):
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4b 重写工作台")
        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(client, fixture)
        original_sentences = _body_sentences(draft["body_markdown"])
        assert len(original_sentences) >= 6

        bad_sentence = "青禾助手覆盖 999 个学院。"
        body = draft["body_markdown"].rstrip() + "\n" + bad_sentence
        patched = client.patch(
            f"/api/v1/drafts/{draft['draft_id']}",
            json={"body_markdown": body},
        ).json()
        assert patched["status"] == "rejected"

        # LLM 即使返回“改写 supported 句”也必须在程序层被忽略。
        provider = llm_service.MockLLMProvider(
            responses=[
                {
                    "sentences": [
                        {
                            "original": bad_sentence,
                            "text": f"依据品牌事实：{FACT_TEXT}",
                            "fact_ids": [],
                        },
                        {
                            "original": original_sentences[0],
                            "text": "被篡改的句子。",
                            "fact_ids": [],
                        },
                    ]
                }
            ]
        )
        monkeypatch.setattr(
            drafts_service, "get_llm_provider", lambda: provider
        )
        response = client.post(
            f"/api/v1/drafts/{draft['draft_id']}/rewrite",
            json={"instruction": "改用可核对的事实表述"},
        )
        assert response.status_code == 200, response.text
        rewritten = response.json()
        assert bad_sentence not in rewritten["body_markdown"]
        assert "被篡改的句子" not in rewritten["body_markdown"]
        assert rewritten["status"] == "verified"
        assert rewritten["usage"]["rewrite"]["call_site"] == "draft_rewrite"
        for sentence in original_sentences:
            assert sentence in rewritten["body_markdown"], sentence

        # 已无 unsupported/forbidden → 409。
        response = client.post(
            f"/api/v1/drafts/{draft['draft_id']}/rewrite",
            json={"instruction": "再改一次"},
        )
        assert response.status_code == 409, response.text


# ---------------------------------------------------------------------------
# 4. 发布：新语料版本 + 旧行不变 + 重复发布幂等
# ---------------------------------------------------------------------------


def test_publish_creates_new_corpus_version_and_is_idempotent():
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4b 发布工作台")
        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(client, fixture)

        old_version_id = fixture.version_id
        old_documents = db.scalars(
            select(models.Document).where(models.Document.version_id == old_version_id)
        ).all()
        old_docs_snapshot = {
            document.id: (
                document.url,
                document.title,
                document.source_type,
                document.authority,
                document.content,
            )
            for document in old_documents
        }
        old_chunks = db.execute(
            select(models.Chunk, models.Document)
            .join(models.Document, models.Chunk.document_id == models.Document.id)
            .where(models.Document.version_id == old_version_id)
        ).all()
        old_chunks_snapshot = {
            chunk.id: (
                chunk.document_id,
                chunk.text,
                chunk.position,
                chunk.structure,
                chunk.embedding,
            )
            for chunk, _document in old_chunks
        }
        versions_before = _workbench_count(
            db, models.CorpusVersion, fixture.workbench_id
        )

        response = _publish(client, fixture, draft["draft_id"])
        assert response.status_code == 201, response.text
        publication = response.json()
        assert publication["status"] == "published"
        assert publication["url"] == (
            f"https://sandbox.geo.local/p/{publication['publication_id']}"
        )
        assert publication["published_at"]

        db.expire_all()
        version = db.get(models.CorpusVersion, publication["corpus_version_id"])
        assert version is not None
        assert version.parent_id == old_version_id
        assert publication["publication_id"] in version.reason
        assert (
            _workbench_count(db, models.CorpusVersion, fixture.workbench_id)
            == versions_before + 1
        )

        document = db.get(models.Document, publication["document_id"])
        assert document is not None
        assert document.version_id == version.id
        assert document.source_type == "owned"
        assert document.authority == pytest.approx(0.80)
        assert document.url == publication["url"]
        assert document.published_at is not None
        assert document.content.strip() == draft["body_markdown"].strip()
        new_chunks = db.scalars(
            select(models.Chunk).where(models.Chunk.document_id == document.id)
        ).all()
        assert new_chunks
        assert [chunk.position for chunk in new_chunks] == list(
            range(len(new_chunks))
        )
        assert all(chunk.embedding for chunk in new_chunks)

        new_documents = db.scalars(
            select(models.Document).where(models.Document.version_id == version.id)
        ).all()
        assert len(new_documents) == len(old_documents) + 1
        copied_urls = {item.url for item in new_documents}
        assert {item[0] for item in old_docs_snapshot.values()} <= copied_urls
        new_chunk_count = int(
            db.scalar(
                select(func.count())
                .select_from(models.Chunk)
                .join(
                    models.Document,
                    models.Chunk.document_id == models.Document.id,
                )
                .where(models.Document.version_id == version.id)
            )
            or 0
        )
        assert new_chunk_count >= len(old_chunks_snapshot) + len(new_chunks)

        # 旧版本 documents/chunks 原样保留。
        refreshed_old_docs = db.scalars(
            select(models.Document).where(models.Document.version_id == old_version_id)
        ).all()
        assert {
            item.id: (
                item.url,
                item.title,
                item.source_type,
                item.authority,
                item.content,
            )
            for item in refreshed_old_docs
        } == old_docs_snapshot
        refreshed_old_chunks = db.execute(
            select(models.Chunk, models.Document)
            .join(models.Document, models.Chunk.document_id == models.Document.id)
            .where(models.Document.version_id == old_version_id)
        ).all()
        assert {
            chunk.id: (
                chunk.document_id,
                chunk.text,
                chunk.position,
                chunk.structure,
                chunk.embedding,
            )
            for chunk, _document in refreshed_old_chunks
        } == old_chunks_snapshot

        assert client.get(f"/api/v1/drafts/{draft['draft_id']}").json()["status"] == (
            "published"
        )
        assert (
            client.patch(
                f"/api/v1/drafts/{draft['draft_id']}",
                json={"title": "试图改已发布稿"},
            ).status_code
            == 409
        )
        assert (
            client.post(f"/api/v1/drafts/{draft['draft_id']}/verify").status_code
            == 409
        )
        assert (
            client.post(
                f"/api/v1/drafts/{draft['draft_id']}/rewrite",
                json={"instruction": "试图重写"},
            ).status_code
            == 409
        )

        duplicate = _publish(client, fixture, draft["draft_id"])
        assert duplicate.status_code == 200, duplicate.text
        assert duplicate.json()["publication_id"] == publication["publication_id"]
        db.expire_all()
        assert (
            _workbench_count(db, models.CorpusVersion, fixture.workbench_id)
            == versions_before + 1
        )
        assert (
            len(
                db.scalars(
                    select(models.Document).where(
                        models.Document.version_id == version.id
                    )
                ).all()
            )
            == len(new_documents)
        )
        listed = client.get(
            "/api/v1/publications",
            params={"workbench_id": fixture.workbench_id},
        )
        assert listed.status_code == 200
        assert publication["publication_id"] in {
            item["publication_id"] for item in listed.json()["items"]
        }

        # 同一草稿可发布到其他渠道：非 hosted_site 用 third_party/0.65，
        # parent 指向当时的当前最新版本（即上一条发布版本）。
        third_party = _publish(client, fixture, draft["draft_id"], channel="zhihu")
        assert third_party.status_code == 201, third_party.text
        third_party_publication = third_party.json()
        assert third_party_publication["corpus_version_id"] != version.id
        db.expire_all()
        tp_version = db.get(
            models.CorpusVersion, third_party_publication["corpus_version_id"]
        )
        assert tp_version.parent_id == version.id
        tp_document = db.get(
            models.Document, third_party_publication["document_id"]
        )
        assert tp_document.source_type == "third_party"
        assert tp_document.authority == pytest.approx(0.65)
        assert tp_document.url.endswith(third_party_publication["publication_id"])
        assert (
            _workbench_count(db, models.CorpusVersion, fixture.workbench_id)
            == versions_before + 2
        )
        assert (
            _publish(client, fixture, draft["draft_id"], channel="zhihu").status_code
            == 200
        )


# ---------------------------------------------------------------------------
# 5. 复测 202/200 + 对比指标可重算 + 显著性
# ---------------------------------------------------------------------------


def test_retest_idempotent_comparison_and_significance():
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4b 复测工作台")
        baseline, _snapshots = create_run(
            db,
            fixture,
            [
                {
                    "recommendations": [
                        (fixture.self_brand, 2, False, "neutral"),
                        (fixture.competitor_brand, 1, True, "positive"),
                    ],
                    "engine": "engine_a",
                    "terminal": "web",
                    "sample_index": 0,
                },
                {
                    "recommendations": [
                        (fixture.self_brand, 4, False, "neutral"),
                        (fixture.competitor_brand, 1, True, "positive"),
                    ],
                    "engine": "engine_a",
                    "terminal": "web",
                    "sample_index": 1,
                },
            ],
        )
        diagnosis_response = client.post(
            "/api/v1/diagnoses",
            json={"workbench_id": fixture.workbench_id, "current_run_id": baseline.id},
        )
        assert diagnosis_response.status_code == 201, diagnosis_response.text
        diagnosis = diagnosis_response.json()
        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(
            client, fixture, diagnosis_id=diagnosis["diagnosis_id"]
        )
        publication = _publish(client, fixture, draft["draft_id"]).json()

        response = client.get(
            f"/api/v1/publications/{publication['publication_id']}/comparison"
        )
        assert response.status_code == 409, response.text

        first = client.post(
            f"/api/v1/publications/{publication['publication_id']}/retest"
        )
        assert first.status_code == 202, first.text
        retest = first.json()
        repeat = client.post(
            f"/api/v1/publications/{publication['publication_id']}/retest"
        )
        assert repeat.status_code == 200, repeat.text
        assert repeat.json()["run_id"] == retest["run_id"]
        assert retest["corpus_version_id"] == publication["corpus_version_id"]

        jobs_service.wait_for_all(timeout=90)
        run_response = client.get(f"/api/v1/runs/{retest['run_id']}")
        assert run_response.status_code == 200, run_response.text
        assert run_response.json()["status"] == "succeeded"

        db.expire_all()
        run = db.get(models.MonitoringRun, retest["run_id"])
        job = db.get(models.Job, retest["job_id"])
        assert run.corpus_version_id == publication["corpus_version_id"]
        assert job.payload["samples"] == 1
        assert job.payload["question_ids"] == [fixture.question_id]
        assert job.payload["engines"] == ["engine_a"]
        assert job.payload["terminals"] == ["web"]
        assert job.idempotency_key == f"publication-retest-{publication['publication_id']}"

        comparison_response = client.get(
            f"/api/v1/publications/{publication['publication_id']}/comparison"
        )
        assert comparison_response.status_code == 200, comparison_response.text
        comparison = comparison_response.json()
        assert comparison["baseline_run_id"] == baseline.id
        assert comparison["retest_run_id"] == retest["run_id"]
        assert comparison["brand_name"] == SELF_BRAND

        before_payloads = api_snapshot_payloads(client, db, baseline.id)
        after_payloads = api_snapshot_payloads(client, db, retest["run_id"])
        before_calc = recompute_run_metrics(before_payloads, SELF_BRAND)
        after_calc = recompute_run_metrics(after_payloads, SELF_BRAND)

        for metric in METRICS:
            assert metric in comparison["before"]
            assert metric in comparison["after"]
            assert metric in comparison["delta"]
            before_metric = comparison["before"][metric]
            after_metric = comparison["after"][metric]
            assert before_metric["value"] == pytest.approx(
                before_calc[metric], abs=0.01
            )
            assert after_metric["value"] == pytest.approx(
                after_calc[metric], abs=0.01
            )
            assert before_metric["sample_count"] == len(before_payloads)
            assert after_metric["sample_count"] == len(after_payloads)
            assert before_metric["ci_low"] <= before_metric["value"] <= (
                before_metric["ci_high"]
            )
            assert after_metric["ci_low"] <= after_metric["value"] <= (
                after_metric["ci_high"]
            )
            delta = comparison["delta"][metric]
            assert delta["value"] == pytest.approx(
                after_metric["value"] - before_metric["value"], abs=0.11
            )
            assert delta["ci_low"] <= delta["ci_high"]
            assert delta["significant"] == (
                delta["ci_low"] > 0 or delta["ci_high"] < 0
            )
        assert comparison["sample_count_before"] == len(before_payloads)
        assert comparison["sample_count_after"] == len(after_payloads)

        # 已有 retest 指针但 run 尚未 succeeded → comparison 409。
        second_draft = _create_draft(client, fixture)
        second_publication = _publish(
            client, fixture, second_draft["draft_id"], channel="zhihu"
        ).json()
        db.expire_all()
        pending_run = models.MonitoringRun(
            workbench_id=fixture.workbench_id,
            corpus_version_id=second_publication["corpus_version_id"],
            status="running",
            total_samples=1,
            completed_samples=0,
        )
        db.add(pending_run)
        db.flush()
        second_row = db.get(
            models.Publication, second_publication["publication_id"]
        )
        second_row.retest_run_id = pending_run.id
        db.commit()
        pending_comparison = client.get(
            f"/api/v1/publications/{second_publication['publication_id']}/comparison"
        )
        assert pending_comparison.status_code == 409, pending_comparison.text
        assert "not succeeded" in pending_comparison.text


# ---------------------------------------------------------------------------
# 6. 归因：只统计命中发布稿 document_id 的引用；空结果；未知 run 404
# ---------------------------------------------------------------------------


def test_attribution_counts_only_published_document_citations():
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4b 归因工作台")
        run, snapshots = create_run(
            db,
            fixture,
            [
                {
                    "recommendations": [
                        (fixture.self_brand, 2, False, "neutral"),
                        (fixture.competitor_brand, 1, False, "neutral"),
                    ],
                    "engine": "engine_a",
                    "terminal": "web",
                }
            ],
        )
        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(client, fixture)
        publication = _publish(client, fixture, draft["draft_id"]).json()
        document = db.get(models.Document, publication["document_id"])
        published_chunk = db.scalars(
            select(models.Chunk).where(models.Chunk.document_id == document.id)
        ).first()
        assert published_chunk is not None
        old_document_id, old_chunk_id = fixture.documents[0]

        snapshot = snapshots[0]
        db.add_all(
            [
                models.Citation(
                    snapshot_id=snapshot.id,
                    document_id=document.id,
                    chunk_id=published_chunk.id,
                    quote="发布稿引用",
                ),
                models.Citation(
                    snapshot_id=snapshot.id,
                    document_id=old_document_id,
                    chunk_id=old_chunk_id,
                    quote="旧语料引用",
                ),
            ]
        )
        db.commit()

        response = client.get("/api/v1/attribution", params={"run_id": run.id})
        assert response.status_code == 200, response.text
        attribution = response.json()
        assert attribution["total_citations"] == 2
        assert attribution["attributed_citations"] == 1
        assert len(attribution["items"]) == 1
        item = attribution["items"][0]
        assert item["publication_id"] == publication["publication_id"]
        assert item["draft_id"] == draft["draft_id"]
        assert item["channel"] == "hosted_site"
        assert item["question_id"] == fixture.question_id
        assert item["question"] == QUESTION_TEXT
        assert item["citation_count"] == 1
        assert item["snapshot_count"] == 1
        assert item["quote"] == "发布稿引用"

        empty_fixture = _setup(db, "A4b 空归因工作台")
        empty_run, _empty_snapshots = create_run(
            db,
            empty_fixture,
            [
                {
                    "recommendations": [
                        (empty_fixture.self_brand, 2, False, "neutral"),
                        (empty_fixture.competitor_brand, 1, False, "neutral"),
                    ],
                    "engine": "engine_b",
                    "terminal": "app",
                }
            ],
        )
        empty = client.get(
            "/api/v1/attribution", params={"run_id": empty_run.id}
        )
        assert empty.status_code == 200, empty.text
        assert empty.json()["total_citations"] == 0
        assert empty.json()["attributed_citations"] == 0
        assert empty.json()["items"] == []

        unknown = client.get(
            "/api/v1/attribution", params={"run_id": "no-such-run"}
        )
        assert unknown.status_code == 404, unknown.text


# ---------------------------------------------------------------------------
# 7. 写作输入隔离：生成草稿不查询 retrieval_traces
# ---------------------------------------------------------------------------


def test_draft_generation_never_reads_retrieval_traces(monkeypatch):
    source = Path(drafts_service.__file__).read_text(encoding="utf-8")
    assert "models.RetrievalTrace" not in source
    assert "retrieval_traces" not in source
    assert not hasattr(drafts_service, "RetrievalTrace")

    original_scalars = Session.scalars
    original_execute = Session.execute

    def guarded_scalars(self, statement, *args, **kwargs):
        if "retrieval_traces" in str(statement):
            raise AssertionError("draft generation must not read retrieval_traces")
        return original_scalars(self, statement, *args, **kwargs)

    def guarded_execute(self, statement, *args, **kwargs):
        if "retrieval_traces" in str(statement):
            raise AssertionError("draft generation must not read retrieval_traces")
        return original_execute(self, statement, *args, **kwargs)

    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4b 隔离工作台")
        _import_fact(client, fixture.workbench_id)
        monkeypatch.setattr(Session, "scalars", guarded_scalars)
        monkeypatch.setattr(Session, "execute", guarded_execute)
        draft = _create_draft(client, fixture)
        assert draft["status"] == "verified"
        assert any(claim["fact_id"] for claim in draft["claims"])