import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .api import (
    admin,
    agent,
    attribution,
    auth,
    brand_facts,
    classification,
    diagnoses,
    drafts,
    health,
    hosted_sites,
    intelligence,
    jobs,
    publications,
    questions,
    runs,
    skeleton,
    workbenches,
)
from .db import init_db
from .middleware import AuthGateMiddleware
from .services.intelligence import (
    start_benchmark_scheduler,
    stop_benchmark_scheduler,
)
from .services.jobs import shutdown_executor
from .services.monitoring import JobTransitionError, MonitoringError

logger = logging.getLogger("geo.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A2 起 schema 由 Alembic 管理；init_db 只验证连通性。
    init_db()
    start_benchmark_scheduler()
    yield
    stop_benchmark_scheduler()
    # 不等待/不强杀在跑的样本线程；进程退出时由 Python 回收。
    shutdown_executor()


app = FastAPI(
    title="GEO 透镜平台 API",
    version="0.5.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(AuthGateMiddleware)
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(skeleton.router)
app.include_router(workbenches.router)
app.include_router(questions.router)
app.include_router(runs.router)
app.include_router(jobs.router)
app.include_router(brand_facts.router)
app.include_router(diagnoses.router)
app.include_router(drafts.router)
app.include_router(publications.router)
app.include_router(attribution.router)
app.include_router(hosted_sites.router)
app.include_router(agent.router)
app.include_router(classification.router)
app.include_router(intelligence.router)


@app.exception_handler(MonitoringError)
async def monitoring_error_handler(
    request: Request, exc: MonitoringError
) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(JobTransitionError)
async def job_transition_error_handler(
    request: Request, exc: JobTransitionError
) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "internal server error"})


@app.get("/")
def root():
    return RedirectResponse(url="/app/", status_code=307)


@app.get("/demo")
@app.get("/demo/{_rest:path}")
def legacy_demo_redirect(_rest: str = ""):
    return RedirectResponse(url="/app/", status_code=307)


# 实战前端挂载在同源 /app 下，自动使用同源 /api/v1。
_APP_DIR = Path(__file__).resolve().parents[2] / "geo-prototype"
app.mount("/app", StaticFiles(directory=str(_APP_DIR), html=True), name="app")