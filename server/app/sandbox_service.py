"""Private HTTP service for the containerized sandbox engine (contract 04 §7)."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import config  # noqa: F401 - 支持直启时自动加载根目录 .env
from .schemas import EngineRequest, EngineResult
from .services.engine.adapter import EngineError
from .services.engine.mock_engine import MockEngineAdapter
from .services.engine.ollama_answer import OllamaAnswerGenerator
from .services.engine.openai_answer import OpenAIAnswerGenerator

logger = logging.getLogger("geo.sandbox_engine")

_STATUS_BY_CODE = {
    "INPUT_INVALID": 422,
    "TIMEOUT": 504,
    "UPSTREAM": 502,
    "FORMAT": 502,
    "CONFIG_MISSING": 500,
}

AnswerGenerator = Callable[..., str]


def create_app(
    *,
    llm_enabled: bool | None = None,
    llm_provider: str | None = None,
    model: str | None = None,
    ollama_base_url: str | None = None,
    llm_base_url: str | None = None,
    llm_api_key: str | None = None,
    generator_factory: Callable[[str], AnswerGenerator | None] | None = None,
) -> FastAPI:
    enabled = (
        os.getenv("SANDBOX_LLM_ENABLED", "0").strip() == "1"
        if llm_enabled is None
        else llm_enabled
    )
    provider = (
        llm_provider or os.getenv("SANDBOX_LLM_PROVIDER", "ollama")
    ).strip().lower()
    default_model = "deepseek-chat" if provider == "openai_compatible" else "qwen2.5:3b"
    llm_model = (model or os.getenv("SANDBOX_LLM_MODEL", "")).strip() or default_model
    ollama_url = (
        ollama_base_url
        or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    ).rstrip("/")
    openai_url = (
        llm_base_url
        or os.getenv("SANDBOX_LLM_BASE_URL", "")
        or os.getenv("LLM_BASE_URL", "")
        or "https://api.deepseek.com/v1"
    ).rstrip("/")
    openai_key = (
        llm_api_key
        if llm_api_key is not None
        else (
            os.getenv("SANDBOX_LLM_API_KEY", "")
            or os.getenv("LLM_API_KEY", "")
        )
    ).strip()
    timeout = float(os.getenv("SANDBOX_LLM_TIMEOUT_SECONDS", "75"))

    app = FastAPI(
        title="GEO Sandbox Engine (internal)",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def build_generator(engine_id: str) -> AnswerGenerator | None:
        if generator_factory is not None:
            return generator_factory(engine_id)
        if not enabled:
            return None
        if provider == "openai_compatible":
            return OpenAIAnswerGenerator(
                openai_url, openai_key, llm_model, timeout=timeout
            )
        if provider == "ollama":
            return OllamaAnswerGenerator(ollama_url, llm_model, timeout=timeout)
        raise EngineError(
            "INPUT_INVALID",
            f"unsupported SANDBOX_LLM_PROVIDER={provider!r}",
            retryable=False,
        )

    def build_adapter(engine_id: str) -> MockEngineAdapter:
        builder = build_generator(engine_id)
        if builder is not None:
            custom_label = getattr(builder, "model_label", None)
            model_label = (
                f"sandbox-{engine_id}-{custom_label}"
                if custom_label
                else f"sandbox-{engine_id}-ollama-{llm_model}"
            )
        else:
            model_label = f"sandbox-{engine_id}-v2"
        return MockEngineAdapter(
            engine_id,
            answer_builder=builder,
            engine_model=model_label,
        )

    @app.exception_handler(EngineError)
    async def _engine_error(_request: Request, exc: EngineError) -> JSONResponse:
        return JSONResponse(
            status_code=_STATUS_BY_CODE.get(exc.code, 500),
            content={
                "detail": {
                    "code": exc.code,
                    "message": exc.message,
                    "retryable": exc.retryable,
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "INPUT_INVALID",
                    "message": f"invalid EngineRequest ({len(exc.errors())} issue(s))",
                    "retryable": False,
                }
            },
        )

    @app.exception_handler(Exception)
    async def _unexpected(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("sandbox engine failure")
        return JSONResponse(
            status_code=500,
            content={
                "detail": {
                    "code": "UPSTREAM",
                    "message": "sandbox engine internal error",
                    "retryable": True,
                }
            },
        )

    @app.get("/internal/health")
    def health() -> dict:
        reachable: bool | None = None
        if enabled and provider == "ollama":
            try:
                with httpx.Client(timeout=2.0, trust_env=False) as client:
                    reachable = (
                        client.get(f"{ollama_url}/api/tags").status_code == 200
                    )
            except httpx.RequestError:
                reachable = False
            status = "ok" if reachable else "degraded"
        elif enabled and provider == "openai_compatible":
            status = "ok" if bool(openai_key and openai_url) else "degraded"
        elif enabled:
            status = "degraded"
        else:
            status = "ok"
        return {
            "status": status,
            "generation_mode": "llm" if enabled else "deterministic",
            "model": llm_model if enabled else None,
            "ollama_reachable": reachable,
        }

    @app.post("/internal/generate", response_model=EngineResult)
    def generate(request: EngineRequest) -> EngineResult:
        try:
            return build_adapter(request.engine_id).generate(request)
        except ValueError as exc:
            raise EngineError("INPUT_INVALID", str(exc)) from exc

    return app


app = create_app()

__all__ = ["app", "create_app"]
