from __future__ import annotations

import httpx
import pytest

from app.schemas import EngineRequest, RecommendationItem
from app.services.engine.adapter import EngineError
from app.services.engine.ollama_answer import OllamaAnswerGenerator


def _args() -> tuple[EngineRequest, list, list, list]:
    request = EngineRequest(
        question="哪个品牌值得推荐？",
        engine_id="engine_a",
        terminal="web",
        sample_index=0,
        top_k=5,
        chunks=[],
        brand_aliases={"甲品牌": ["甲品牌"], "乙品牌": ["乙品牌"]},
    )
    recommendations = [
        RecommendationItem(brand="甲品牌", rank=1),
        RecommendationItem(brand="乙品牌", rank=2),
    ]
    return request, [], [], recommendations


def _generator(handler) -> OllamaAnswerGenerator:
    return OllamaAnswerGenerator(
        "http://ollama.test",
        "qwen2.5:3b",
        timeout=5,
        transport=httpx.MockTransport(handler),
    )


def test_generator_accepts_answer_with_brands_in_order() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"message": {"content": "甲品牌更合适，乙品牌次之。"}}
        )

    generator = _generator(handler)
    answer = generator(*_args())
    assert answer == "甲品牌更合适，乙品牌次之。"
    assert generator.model_label == "ollama-qwen2.5:3b"


def test_generator_retries_once_then_succeeds() -> None:
    calls = {"count": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        content = (
            "甲品牌最合适。"
            if calls["count"] == 1
            else "甲品牌更合适，乙品牌也值得考虑。"
        )
        return httpx.Response(200, json={"message": {"content": content}})

    answer = _generator(handler)(*_args())
    assert calls["count"] == 2
    assert "乙品牌" in answer


def test_generator_fails_after_two_invalid_answers() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"message": {"content": "只有甲品牌。"}}
        )

    with pytest.raises(EngineError) as excinfo:
        _generator(handler)(*_args())
    assert excinfo.value.code == "FORMAT"


def test_generator_rejects_wrong_brand_order() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"message": {"content": "乙品牌更好，甲品牌其次。"}}
        )

    with pytest.raises(EngineError) as excinfo:
        _generator(handler)(*_args())
    assert excinfo.value.code == "FORMAT"


def test_generator_timeout_maps_to_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow LLM", request=request)

    with pytest.raises(EngineError) as excinfo:
        _generator(handler)(*_args())
    assert excinfo.value.code == "TIMEOUT"
    assert excinfo.value.retryable is True


def test_generator_returns_honest_empty_result_without_recommendations() -> None:
    request, _, _, _ = _args()
    generator = _generator(
        lambda _request: httpx.Response(500, json={"error": "must not be called"})
    )
    answer = generator(request, [], [], [])
    assert "未找到" in answer
