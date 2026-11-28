"""对抗测试：空语料、无本品、重复/冲突品牌、无引用、非法 rank、超长文本、引擎故障。

对应 docs/tasks/A6-qa.md §4.5，锚点：契约 03（Schema）、契约 01 §3（不变量）、
契约 04 §3/§5（排名/引用规则、错误不写快照）、设计 14.3 A2/A4/A10。

引擎侧用例直接调用 `MockEngineAdapter`（契约 04 冻结的接口）；
落库/接口侧用例用唯一 workbench 构造数据，测试后保留。
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.main import app
from app.schemas import CorpusChunk, EngineRequest
from app.services.engine.mock_engine import MockEngineAdapter

from geo_qa import (
    assert_snapshot_consistency,
    create_qa_fixture,
    create_run,
    engine_result_to_snapshot_document,
    recompute_run_metrics,
    validate_snapshot,
)

QUESTION = "大学生做课题用什么工具管理进度"
SELF_BRAND = "QA本品甲"
COMPETITOR_BRAND = "QA竞品乙"

SPECIAL_TEXT = (
    "长文本压力测试" * 3000
    + ' "双引号" \\反斜杠\t制表符\n换行 😀🧪 <script>alert(1)</script> 结束'
)


def _chunk(index: int, text: str, *, authority: float = 0.8, structure: float = 0.7):
    return CorpusChunk(
        chunk_id=f"qa-chunk-{index}",
        document_id=f"qa-doc-{index}",
        text=text,
        source_type="owned",
        authority=authority,
        structure=structure,
        published_at=None,
        url=f"https://qa.local/qa-doc-{index}",
        title=f"QA 文档 {index}",
    )


def _request(
    chunks: list[CorpusChunk],
    *,
    brand_aliases: dict[str, list[str]],
    engine_id: str = "engine_a",
    terminal: str = "web",
    top_k: int = 5,
    question: str = QUESTION,
) -> EngineRequest:
    return EngineRequest(
        question=question,
        engine_id=engine_id,
        terminal=terminal,
        sample_index=0,
        top_k=top_k,
        chunks=chunks,
        brand_aliases=brand_aliases,
    )


def _generate(request: EngineRequest):
    return MockEngineAdapter(request.engine_id).generate(request)


# ---------------------------------------------------------------------------
# 空语料
# ---------------------------------------------------------------------------


def test_empty_corpus_returns_answer_without_recommendations():
    """契约 04 §5：空语料不得返回"看起来成功"的空答案，且不得崩溃。"""
    result = _generate(
        _request([], brand_aliases={SELF_BRAND: [SELF_BRAND]})
    )

    assert isinstance(result.answer, str) and result.answer.strip()
    assert result.recommendations == []
    assert result.citations == []
    assert result.trace == []


def test_empty_corpus_snapshot_document_passes_schema():
    """A2 · 契约 03：空语料的快照形态仍必须合法（空数组合法，answer 非空）。"""
    result = _generate(
        _request([], brand_aliases={SELF_BRAND: [SELF_BRAND]})
    )
    document = engine_result_to_snapshot_document(result, question=QUESTION)
    validate_snapshot(document)


def test_engine_filters_empty_chunk_text_before_citation():
    """BUG-A1-01 回归：空文本片段不进入候选，不得产生 quote="" 的引用。"""
    empty_only = _generate(
        _request(
            [_chunk(1, "")],
            brand_aliases={SELF_BRAND: [SELF_BRAND]},
        )
    )
    assert empty_only.answer.strip()
    assert empty_only.recommendations == []
    assert empty_only.citations == []
    assert empty_only.trace == []
    validate_snapshot(
        engine_result_to_snapshot_document(empty_only, question=QUESTION)
    )

    mixed = _generate(
        _request(
            [
                _chunk(1, "   "),
                _chunk(2, f"{SELF_BRAND} 支持课题任务与进度管理。"),
            ],
            brand_aliases={SELF_BRAND: [SELF_BRAND]},
        )
    )
    assert [item.chunk_id for item in mixed.trace] == ["qa-chunk-2"]
    assert [item.chunk_id for item in mixed.citations] == ["qa-chunk-2"]
    assert mixed.citations[0].quote.strip()
    validate_snapshot(engine_result_to_snapshot_document(mixed, question=QUESTION))


# ---------------------------------------------------------------------------
# 只有竞品、没有本品
# ---------------------------------------------------------------------------


def test_corpus_with_only_competitor_never_mentions_self_brand():
    """只有竞品时本品 visibility=0，不得误报提及。"""
    result = _generate(
        _request(
            [_chunk(1, f"{COMPETITOR_BRAND} 支持课题任务分配与进度跟踪。")],
            brand_aliases={
                SELF_BRAND: [SELF_BRAND, "本品甲"],
                COMPETITOR_BRAND: [COMPETITOR_BRAND],
            },
        )
    )

    brands = [item.brand for item in result.recommendations]
    assert SELF_BRAND not in brands
    assert brands == [COMPETITOR_BRAND]

    document = engine_result_to_snapshot_document(result, question=QUESTION)
    validate_snapshot(document)
    recomputed = recompute_run_metrics([document], SELF_BRAND)
    assert recomputed == {
        "visibility_score": 0.0,
        "mention_rate": 0.0,
        "top1_rate": 0.0,
        "top3_rate": 0.0,
        "sample_count": 1,
    }


# ---------------------------------------------------------------------------
# 品牌别名冲突 / 缺失
# ---------------------------------------------------------------------------


def test_overlapping_aliases_produce_unique_brands_and_ranks():
    """两个品牌共用别名命中同一片段：不重复排名、不崩溃。"""
    result = _generate(
        _request(
            [_chunk(1, "协作工具支持任务分配、进度跟踪与文档协作。")],
            brand_aliases={
                "QA品牌A": ["协作工具"],
                "QA品牌B": ["协作工具"],
            },
        )
    )

    brands = [item.brand for item in result.recommendations]
    ranks = [item.rank for item in result.recommendations]
    assert sorted(brands) == ["QA品牌A", "QA品牌B"]
    assert len(brands) == len(set(brands))
    assert ranks == [1, 2]
    assert len(ranks) == len(set(ranks))


def test_missing_aliases_fall_back_to_brand_name():
    """别名列表为空时退回标准品牌名匹配；不命中则不出现。"""
    matched = _generate(
        _request(
            [_chunk(1, f"{SELF_BRAND} 提供课题进度看板。")],
            brand_aliases={SELF_BRAND: []},
        )
    )
    assert [item.brand for item in matched.recommendations] == [SELF_BRAND]

    unmatched = _generate(
        _request(
            [_chunk(1, "语料里完全没有品牌名出现的片段。")],
            brand_aliases={SELF_BRAND: []},
        )
    )
    assert unmatched.recommendations == []


# ---------------------------------------------------------------------------
# rank 合法性与终端差异
# ---------------------------------------------------------------------------


def test_engine_ranks_are_unique_contiguous_and_positive():
    """契约 04 §3：rank 从 1 开始、同结果内唯一、连续。"""
    brands = [f"QA品牌{i}" for i in range(1, 5)]
    chunks = [_chunk(i, f"{brand} 的官网介绍与场景说明。") for i, brand in enumerate(brands, start=1)]
    aliases = {brand: [brand] for brand in brands}

    for engine_id in ("engine_a", "engine_b", "engine_c", "engine_v"):
        result = _generate(
            _request(chunks, brand_aliases=aliases, engine_id=engine_id)
        )
        ranks = [item.rank for item in result.recommendations]
        assert ranks == list(range(1, len(ranks) + 1)), (engine_id, ranks)
        assert all(rank >= 1 for rank in ranks)

        validate_snapshot(
            engine_result_to_snapshot_document(result, question=QUESTION)
        )


def test_app_terminal_limits_candidates_and_brands():
    """契约 04 §2：web 取 top_k，app 只取 3 条候选、最多 3 个品牌。"""
    brands = [f"QA品牌{i}" for i in range(1, 6)]
    chunks = [_chunk(i, f"{brand} 的官网介绍与场景说明。") for i, brand in enumerate(brands, start=1)]
    aliases = {brand: [brand] for brand in brands}

    web = _generate(
        _request(chunks, brand_aliases=aliases, terminal="web", top_k=5)
    )
    app_result = _generate(
        _request(chunks, brand_aliases=aliases, terminal="app", top_k=5)
    )

    assert sum(1 for item in web.trace if item.selected) == 5
    assert sum(1 for item in app_result.trace if item.selected) == 3
    assert len(app_result.recommendations) <= 3
    assert len(web.recommendations) == 5


# ---------------------------------------------------------------------------
# 无引用答案
# ---------------------------------------------------------------------------


def test_snapshot_without_citations_does_not_fabricate_cited_trace():
    """契约 01 §3.4：citations 可以为空，但 trace 不得伪造 cited=true。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(db, prefix="QA无引用")
        run, snapshots = create_run(
            db,
            fixture,
            [
                {
                    "sample_index": 0,
                    "recommendations": [
                        (fixture.competitor_brand, 1, False, "neutral"),
                        (fixture.self_brand, 2, False, "neutral"),
                    ],
                }
            ],
        )
        response = client.get(f"/api/v1/snapshots/{snapshots[0].id}")
        assert response.status_code == 200, response.text
        payload = response.json()
        structured = snapshots[0].structured_output

    assert payload["citations"] == []
    assert structured["citations"] == []
    assert all(item["cited"] is False for item in payload["trace"])
    assert_snapshot_consistency(payload)
    validate_snapshot(structured)
    # 没有引用不影响提及/排名计分：第二名 → 0.6
    assert recompute_run_metrics([payload], fixture.self_brand)["visibility_score"] == 60.0


# ---------------------------------------------------------------------------
# 长文本 / 特殊字符
# ---------------------------------------------------------------------------


def test_long_and_special_text_round_trips_through_snapshot():
    """超长 + 特殊字符不得破坏 JSON、快照与 API 回读。"""
    with SessionLocal() as db, TestClient(app) as client:
        fixture = create_qa_fixture(
            db,
            prefix="QA特殊字符",
            chunk_texts=[
                SPECIAL_TEXT,
                f"{COMPETITOR_BRAND} 普通竞品片段。",
            ],
            question_text=SPECIAL_TEXT[:200],
        )
        answer = SPECIAL_TEXT[:500]
        run, snapshots = create_run(
            db,
            fixture,
            [
                {
                    "sample_index": 0,
                    "recommendations": [
                        (fixture.self_brand, 1, True, "positive"),
                        (fixture.competitor_brand, 2, False, "neutral"),
                    ],
                    "answer": answer,
                }
            ],
        )
        snapshot_id = snapshots[0].id
        response = client.get(f"/api/v1/snapshots/{snapshot_id}")
        assert response.status_code == 200, response.text
        payload = response.json()

        structured = db.get(models.Snapshot, snapshot_id).structured_output

    validate_snapshot(structured)
    assert payload["answer"] == answer
    assert payload["question"] == SPECIAL_TEXT[:200]
    assert payload["trace"][0]["chunk_text"] == SPECIAL_TEXT
    assert payload["citations"][0]["quote"] == SPECIAL_TEXT[:120]
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload
    assert_snapshot_consistency(payload)


def test_engine_long_special_text_stays_json_serializable():
    """引擎对超长/特殊字符输入仍输出可序列化、可校验的结果。"""
    result = _generate(
        _request(
            [_chunk(1, SPECIAL_TEXT)],
            brand_aliases={SELF_BRAND: [SELF_BRAND]},
            question=SPECIAL_TEXT[:120],
        )
    )

    dumped = result.model_dump(mode="json")
    assert json.loads(json.dumps(dumped, ensure_ascii=False)) == dumped
    assert result.citations
    assert len(result.citations[0].quote) <= 160
    validate_snapshot(
        engine_result_to_snapshot_document(result, question=SPECIAL_TEXT[:120])
    )


# ---------------------------------------------------------------------------
# 非法 rank（可构造的 DB 脏数据）
# ---------------------------------------------------------------------------


def test_rank_zero_is_rejected_before_insert():
    """GAP-02 回归：rank=0 在 ORM 层被拒绝，不得落库或污染 KPI。"""
    with SessionLocal() as db:
        fixture = create_qa_fixture(db, prefix="QA非法rank")
        with pytest.raises(ValueError, match="rank must be >= 1"):
            create_run(
                db,
                fixture,
                [
                    {
                        "sample_index": 0,
                        "recommendations": [
                            (fixture.self_brand, 0, False, "neutral")
                        ],
                    }
                ],
            )
        db.rollback()

    # 历史 payload 兜底：非法 rank 按未提及计 0，不落进 0.6 档
    assert recompute_run_metrics(
        [
            {
                "recommendations": [
                    {"brand": "协研台", "rank": 0, "cited": False}
                ]
            }
        ],
        "协研台",
    )["visibility_score"] == 0.0


# ---------------------------------------------------------------------------
# 引擎故障（A10 故障处理的数据侧）
# ---------------------------------------------------------------------------


def test_engine_failure_marks_run_failed_without_snapshot(monkeypatch):
    """A10 · 契约 04 §5 / 契约 06 §1：引擎异常时 run 记失败原因，不写臆造快照。"""
    import app.services.skeleton as skeleton_service

    adapter_cls = getattr(skeleton_service, "MockEngineAdapter", None)
    assert adapter_cls is not None, (
        "A10 故障注入点缺失：skeleton 服务未直接持有 MockEngineAdapter，"
        "请 A1/A2 更新本测试的注入方式"
    )

    def _boom(self, request):  # noqa: ANN001 - 与 EngineAdapter.generate 同签名
        raise RuntimeError("A6 注入引擎故障")

    monkeypatch.setattr(adapter_cls, "generate", _boom)

    with SessionLocal() as db:
        before = set(db.scalars(select(models.MonitoringRun.id)))

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/api/v1/skeleton/run")

    assert response.status_code == 500
    # DRIFT-03 回归：错误体必须是契约 02 §1 的 JSON，而不是纯文本。
    assert response.json() == {"detail": "internal server error"}

    with SessionLocal() as db:
        after = set(db.scalars(select(models.MonitoringRun.id)))
        new_ids = after - before
        assert len(new_ids) == 1, "一次失败的 skeleton 调用应只留下一条 run"
        run = db.get(models.MonitoringRun, new_ids.pop())
        assert run.status == "failed"
        assert run.error and "A6 注入引擎故障" in run.error
        assert run.completed_samples == 0
        snapshot_count = db.scalar(
            select(func.count())
            .select_from(models.Snapshot)
            .where(models.Snapshot.run_id == run.id)
        )
        assert snapshot_count == 0, "失败样本不得写快照（契约 04 §5）"