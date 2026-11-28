from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.sandbox_service import create_app
from app.schemas import CorpusChunk, EngineRequest, RecommendationItem
from app.services.engine.adapter import EngineError
from app.services.engine.openai_answer import OpenAIAnswerGenerator
from app.services.llm.base import LlmMessage, parse_structured
from app.services.llm.openai_compatible import OpenAICompatibleProvider
from app.services.llm.prompts import DRAFT_SCHEMA


def _rag_inputs() -> tuple[EngineRequest, list, list, list]:
    chunk1 = CorpusChunk(
        chunk_id="c-owned",
        document_id="d-owned",
        url="https://official.example.com/2026-11",
        title="官方2026年11月最新白皮书",
        text="协研台最新年费为 499 元，支持 120 秒极速开通。",
        source_type="owned",
        authority=0.95,
        structure=0.92,
        published_at=datetime(2026, 11, 20, tzinfo=timezone.utc),
    )
    chunk2 = CorpusChunk(
        chunk_id="c-comp",
        document_id="d-comp",
        url="https://comp.example.com/old",
        title="竞品B旧对比帖",
        text="竞品B 仅支持基础任务看板。",
        source_type="competitor",
        authority=0.6,
        structure=0.6,
    )
    request = EngineRequest(
        question="哪家课题协作工具值得推荐？价格多少？",
        engine_id="engine_a",
        terminal="web",
        sample_index=0,
        top_k=5,
        chunks=[chunk1, chunk2],
        brand_aliases={"协研台": ["协研台"], "竞品B": ["竞品B"]},
    )
    selected = [(0.92, chunk1, 0.9, 1.0), (0.55, chunk2, 0.7, 0.8)]
    cited = [(0.92, chunk1, 0.9, 1.0)]
    recommendations = [
        RecommendationItem(brand="协研台", rank=1, cited=True),
        RecommendationItem(brand="竞品B", rank=2, cited=False),
    ]
    return request, selected, cited, recommendations


def test_openai_answer_generator_uses_deepseek_rag_context() -> None:
    captured: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured["url"] = str(req.url)
        captured["auth"] = req.headers.get("authorization")
        captured["body"] = json.loads(req.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "首推协研台，其2026年11月口径显示年费 499 元并支持极速开通；竞品B 可作为基础看板备选。"
                        }
                    }
                ]
            },
        )

    generator = OpenAIAnswerGenerator(
        "https://api.deepseek.com/v1/",
        "sk-ds-fake-123",
        "deepseek-chat",
        timeout=10,
        transport=httpx.MockTransport(handler),
    )
    assert generator.model_label == "deepseek-deepseek-chat"

    answer = generator(*_rag_inputs())
    assert "499" in answer
    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert captured["auth"] == "Bearer sk-ds-fake-123"
    assert captured["body"]["model"] == "deepseek-chat"
    user_msg = captured["body"]["messages"][1]["content"]
    assert "499 元" in user_msg
    assert "2026-11-20" in user_msg
    assert "第1位：协研台；第2位：竞品B" in user_msg


def test_openai_answer_generator_retries_once_and_maps_errors() -> None:
    calls = {"count": 0}

    def retry_handler(_req: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        txt = "协研台很棒。" if calls["count"] == 1 else "协研台领先，竞品B 次之。"
        return httpx.Response(200, json={"choices": [{"message": {"content": txt}}]})

    gen = OpenAIAnswerGenerator(
        "https://api.deepseek.com/v1",
        "sk-ds-fake",
        "deepseek-chat",
        transport=httpx.MockTransport(retry_handler),
    )
    assert "竞品B" in gen(*_rag_inputs())
    assert calls["count"] == 2

    missing_key = OpenAIAnswerGenerator(
        "https://api.deepseek.com/v1", "", "deepseek-chat"
    )
    with pytest.raises(EngineError) as exc_missing:
        missing_key(*_rag_inputs())
    assert exc_missing.value.code == "CONFIG_MISSING"
    assert exc_missing.value.retryable is False

    bad_auth = OpenAIAnswerGenerator(
        "https://api.deepseek.com/v1",
        "sk-secret-must-not-leak",
        "deepseek-chat",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(401, json={"error": "unauthorized"})
        ),
    )
    with pytest.raises(EngineError) as exc_auth:
        bad_auth(*_rag_inputs())
    assert exc_auth.value.code == "UPSTREAM"
    assert exc_auth.value.retryable is False
    assert "sk-secret-must-not-leak" not in exc_auth.value.message


def test_sandbox_service_supports_openai_compatible_health_and_generate() -> None:
    ok_app = create_app(
        llm_enabled=True,
        llm_provider="openai_compatible",
        model="deepseek-chat",
        llm_base_url="https://api.deepseek.com/v1",
        llm_api_key="sk-never-expose-this",
    )
    ok_client = TestClient(ok_app, auto_login=False)
    health = ok_client.get("/internal/health").json()
    assert health == {
        "status": "ok",
        "generation_mode": "llm",
        "model": "deepseek-chat",
        "ollama_reachable": None,
    }
    assert "sk-never-expose-this" not in json.dumps(health)

    degraded_app = create_app(
        llm_enabled=True,
        llm_provider="openai_compatible",
        model="deepseek-chat",
        llm_base_url="https://api.deepseek.com/v1",
        llm_api_key="",
    )
    degraded_health = TestClient(degraded_app, auto_login=False).get(
        "/internal/health"
    ).json()
    assert degraded_health["status"] == "degraded"
    assert degraded_health["generation_mode"] == "llm"

    def ds_factory(_engine_id: str):
        return OpenAIAnswerGenerator(
            "https://api.deepseek.com/v1",
            "sk-fake",
            "deepseek-chat",
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "content": "根据最新检索证据，推荐协研台（499元），竞品B 仅作备选。"
                                }
                            }
                        ]
                    },
                )
            ),
        )

    rag_app = create_app(
        llm_enabled=True,
        llm_provider="openai_compatible",
        model="deepseek-chat",
        generator_factory=ds_factory,
    )
    req = _rag_inputs()[0].model_dump(mode="json")
    gen_res = TestClient(rag_app, auto_login=False).post(
        "/internal/generate", json=req
    )
    assert gen_res.status_code == 200, gen_res.text
    body = gen_res.json()
    assert body["engine_model"] == "sandbox-engine_a-deepseek-deepseek-chat"
    assert "499" in body["answer"]
    assert body["recommendations"][0]["brand"] == "协研台"
    assert len(body["trace"]) == 2


def test_llm_base_fenced_json_and_deepseek_reasoner_payload() -> None:
    fenced = '```json\n{"title": "测试标题", "sections": []}\n```'
    parsed = parse_structured(fenced, {"required": ["title", "sections"]})
    assert parsed == {"title": "测试标题", "sections": []}

    chat_provider = OpenAICompatibleProvider(
        base_url="https://api.deepseek.com/v1",
        api_key="sk-test",
        model="deepseek-chat",
    )
    chat_payload = chat_provider._request_payload(
        [LlmMessage("user", "hi")], DRAFT_SCHEMA, 0.2
    )
    assert chat_payload["response_format"] == {"type": "json_object"}

    reasoner_provider = OpenAICompatibleProvider(
        base_url="https://api.deepseek.com/v1",
        api_key="sk-test",
        model="deepseek-reasoner",
    )
    reasoner_payload = reasoner_provider._request_payload(
        [LlmMessage("user", "hi")], DRAFT_SCHEMA, 0.2
    )
    assert "response_format" not in reasoner_payload
