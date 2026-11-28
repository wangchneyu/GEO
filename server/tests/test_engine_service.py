from __future__ import annotations

from fastapi.testclient import TestClient

from app.sandbox_service import create_app
from app.schemas import CorpusChunk, EngineRequest


def _request(engine_id: str = "engine_a") -> dict:
    chunks = [
        CorpusChunk(
            chunk_id="c1",
            document_id="d1",
            text="协研台提供 GEO 监测与诊断服务，被多次推荐。",
            source_type="owned",
            authority=0.9,
            structure=0.8,
            title="协研台介绍",
        ),
        CorpusChunk(
            chunk_id="c2",
            document_id="d2",
            text="竞品B 也提供类似的内容优化工具，但证据较少。",
            source_type="third_party",
            authority=0.6,
            structure=0.5,
            title="行业测评",
        ),
        CorpusChunk(
            chunk_id="c3",
            document_id="d3",
            text="第三方讨论提到协研台与竞品B，信息仅供比较。",
            source_type="third_party",
            authority=0.5,
            structure=0.4,
            title="讨论帖",
        ),
    ]
    payload = EngineRequest(
        question="哪家 GEO 平台值得推荐？",
        engine_id=engine_id,
        terminal="web",
        sample_index=0,
        top_k=5,
        chunks=chunks,
        brand_aliases={"协研台": ["协研台"], "竞品B": ["竞品B"]},
    )
    return payload.model_dump(mode="json")


def test_generate_returns_same_contract_with_sandbox_model() -> None:
    client = TestClient(create_app(llm_enabled=False), auto_login=False)
    response = client.post("/internal/generate", json=_request())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["engine_id"] == "engine_a"
    assert body["engine_model"] == "sandbox-engine_a-v2"
    assert body["structured_version"] == "snapshot.v1"
    assert body["answer"].strip()
    assert {item["brand"] for item in body["recommendations"]} == {"协研台", "竞品B"}
    assert len(body["trace"]) == 3
    assert all("relevance" in item for item in body["trace"])


def test_generate_is_deterministic_in_template_mode() -> None:
    client = TestClient(create_app(llm_enabled=False), auto_login=False)
    first = client.post("/internal/generate", json=_request()).json()
    second = client.post("/internal/generate", json=_request()).json()
    assert first["answer"] == second["answer"]
    assert first["recommendations"] == second["recommendations"]
    assert first["trace"] == second["trace"]


def test_generate_uses_injected_answer_generator() -> None:
    def fake_generator(_engine_id: str):
        def build(*_args, **_kwargs) -> str:
            return "这是本地模型生成的沙箱回答。"

        return build

    client = TestClient(
        create_app(llm_enabled=True, generator_factory=fake_generator),
        auto_login=False,
    )
    body = client.post("/internal/generate", json=_request()).json()
    assert body["answer"] == "这是本地模型生成的沙箱回答。"
    assert body["engine_model"].startswith("sandbox-engine_a-ollama-")


def test_unknown_engine_is_422_with_contract_error_shape() -> None:
    client = TestClient(create_app(llm_enabled=False), auto_login=False)
    response = client.post("/internal/generate", json=_request("engine_x"))
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "INPUT_INVALID"
    assert detail["retryable"] is False


def test_malformed_request_is_422() -> None:
    client = TestClient(create_app(llm_enabled=False), auto_login=False)
    response = client.post("/internal/generate", json={"question": "只有问题"})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INPUT_INVALID"


def test_health_reports_deterministic_mode() -> None:
    client = TestClient(create_app(llm_enabled=False), auto_login=False)
    body = client.get("/internal/health").json()
    assert body == {
        "status": "ok",
        "generation_mode": "deterministic",
        "model": None,
        "ollama_reachable": None,
    }


def test_health_degrades_when_llm_unreachable() -> None:
    client = TestClient(
        create_app(
            llm_enabled=True,
            ollama_base_url="http://127.0.0.1:9",
            generator_factory=lambda _engine_id: None,
        ),
        auto_login=False,
    )
    body = client.get("/internal/health").json()
    assert body["status"] == "degraded"
    assert body["generation_mode"] == "llm"
    assert body["ollama_reachable"] is False
