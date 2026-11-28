from __future__ import annotations

import httpx
import pytest

from app.schemas import EngineRequest
from app.services.engine.adapter import EngineError
from app.services.engine.factory import get_engine_adapter
from app.services.engine.http_engine import HttpEngineAdapter
from app.services.engine.mock_engine import MockEngineAdapter


def _request() -> EngineRequest:
    return EngineRequest(
        question="哪个品牌值得推荐？",
        engine_id="engine_a",
        terminal="web",
        sample_index=0,
        top_k=5,
        chunks=[],
        brand_aliases={},
    )


def _ok_payload() -> dict:
    # Empty corpus is a legitimate local result; reuse it as a realistic contract body.
    result = MockEngineAdapter("engine_a").generate(_request())
    return result.model_dump(mode="json")


def _adapter(handler, engine_id: str = "engine_a") -> HttpEngineAdapter:
    return HttpEngineAdapter(
        engine_id,
        "http://sandbox-engine.test",
        timeout=5,
        transport=httpx.MockTransport(handler),
    )


def test_http_adapter_returns_validated_result() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/generate"
        return httpx.Response(200, json=_ok_payload())

    result = _adapter(handler).generate(_request())
    assert result.engine_id == "engine_a"
    assert result.engine_model.startswith("mock-engine_a")


def test_http_adapter_timeout_maps_to_engine_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow sandbox engine", request=request)

    with pytest.raises(EngineError) as excinfo:
        _adapter(handler).generate(_request())
    assert excinfo.value.code == "TIMEOUT"
    assert excinfo.value.retryable is True


def test_http_adapter_connection_error_maps_to_upstream() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(EngineError) as excinfo:
        _adapter(handler).generate(_request())
    assert excinfo.value.code == "UPSTREAM"
    assert excinfo.value.retryable is True


def test_http_adapter_maps_service_error_shape() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            502,
            json={
                "detail": {
                    "code": "FORMAT",
                    "message": "LLM answer rejected",
                    "retryable": False,
                }
            },
        )

    with pytest.raises(EngineError) as excinfo:
        _adapter(handler).generate(_request())
    assert excinfo.value.code == "FORMAT"
    assert excinfo.value.retryable is False
    assert "rejected" in excinfo.value.message


def test_http_adapter_rejects_empty_answer() -> None:
    payload = _ok_payload()
    payload["answer"] = "   "

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with pytest.raises(EngineError) as excinfo:
        _adapter(handler).generate(_request())
    assert excinfo.value.code == "FORMAT"


def test_http_adapter_rejects_engine_id_mismatch() -> None:
    payload = _ok_payload()
    payload["engine_id"] = "engine_b"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with pytest.raises(EngineError) as excinfo:
        _adapter(handler).generate(_request())
    assert excinfo.value.code == "FORMAT"


def test_factory_selects_local_by_default(monkeypatch) -> None:
    monkeypatch.delenv("ENGINE_MODE", raising=False)
    assert isinstance(get_engine_adapter("engine_a"), MockEngineAdapter)


def test_factory_selects_http_mode(monkeypatch) -> None:
    monkeypatch.setenv("ENGINE_MODE", "http")
    monkeypatch.setenv("SANDBOX_ENGINE_URL", "http://127.0.0.1:8100")
    adapter = get_engine_adapter("engine_b")
    assert isinstance(adapter, HttpEngineAdapter)
    assert adapter.engine_id == "engine_b"


def test_factory_rejects_unknown_mode(monkeypatch) -> None:
    monkeypatch.setenv("ENGINE_MODE", "carrier-pigeon")
    with pytest.raises(EngineError) as excinfo:
        get_engine_adapter("engine_a")
    assert excinfo.value.code == "INPUT_INVALID"
