"""A2 演示/冒烟：真实跑一轮 1 问题 × 3 引擎 × 2 终端 × 1 采样（共 6 样本）。

使用 monorepo 内 FastAPI 应用与本地 DB（TestClient，不联网）：
- demo 工作台「协研台演示工作台」、语料版本 demo-v2、A0 基线问题；
- 引擎 engine_a/b/c，终端 web/app，samples=1；
- 轮询 GET /jobs/{id} 到终态，再读 run/维度指标/漏斗/快照列表；
- 所有输出均来自 API/DB，无硬编码。

运行（Git Bash）：
    cd D:/homework3/server
    D:/homework3/.venv/Scripts/python scripts/run_monitoring.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.main import app
from app.services.corpus import DEMO_QUESTION, DEMO_WORKBENCH

VERSION_NAME = "demo-v2"
ENGINES = ["engine_a", "engine_b", "engine_c"]
TERMINALS = ["web", "app"]
SAMPLES = 1
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


def _resolve_demo_ids() -> tuple[str, str, str]:
    with SessionLocal() as db:
        workbench = db.scalar(
            select(models.Workbench).where(models.Workbench.name == DEMO_WORKBENCH)
        )
        if workbench is None:
            raise SystemExit(f"未找到 demo 工作台：{DEMO_WORKBENCH}")
        version = db.scalar(
            select(models.CorpusVersion).where(
                models.CorpusVersion.workbench_id == workbench.id,
                models.CorpusVersion.name == VERSION_NAME,
            )
        )
        if version is None:
            raise SystemExit(f"未找到语料版本：{VERSION_NAME}")
        question = db.scalar(
            select(models.Question).where(
                models.Question.workbench_id == workbench.id,
                models.Question.text == DEMO_QUESTION,
            )
        )
        if question is None:
            raise SystemExit(f"未找到基线问题：{DEMO_QUESTION}")
        return workbench.id, version.id, question.id


def _wait_job(client: TestClient, job_id: str, timeout: float = 120.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        response.raise_for_status()
        job = response.json()
        if job["status"] in TERMINAL_STATUSES:
            return job
        time.sleep(0.05)
    raise SystemExit(f"job {job_id} 在 {timeout}s 内未进入终态")


def main() -> None:
    workbench_id, version_id, question_id = _resolve_demo_ids()

    with TestClient(app) as client:
        created_response = client.post(
            "/api/v1/runs",
            json={
                "workbench_id": workbench_id,
                "corpus_version_id": version_id,
                "question_ids": [question_id],
                "engines": ENGINES,
                "terminals": TERMINALS,
                "samples": SAMPLES,
                "max_attempts": 3,
            },
        )
        if created_response.status_code != 202:
            raise SystemExit(
                f"POST /runs 失败：{created_response.status_code} {created_response.text}"
            )
        created = created_response.json()
        job_id = created["job_id"]
        run_id = created["run_id"]

        job = _wait_job(client, job_id)
        run = client.get(f"/api/v1/runs/{run_id}").json()

        dimensions = ["all"]
        dimensions += [f"engine:{engine}" for engine in ENGINES]
        dimensions += [f"terminal:{terminal}" for terminal in TERMINALS]
        metrics = {}
        for dimension in dimensions:
            response = client.get(
                f"/api/v1/runs/{run_id}/metrics", params={"dimension": dimension}
            )
            response.raise_for_status()
            metrics[dimension] = response.json()["metrics"]

        funnel_response = client.get(f"/api/v1/runs/{run_id}/funnel")
        funnel_response.raise_for_status()

        snapshots_response = client.get(
            f"/api/v1/runs/{run_id}/snapshots", params={"limit": 100}
        )
        snapshots_response.raise_for_status()
        snapshots = snapshots_response.json()

    output = {
        "workbench_id": workbench_id,
        "corpus_version_id": version_id,
        "question_id": question_id,
        "run_id": run_id,
        "job_id": job_id,
        "job": {
            "status": job["status"],
            "progress": job["progress"],
            "total": job["total"],
            "completed": job["completed"],
            "failed": job["failed"],
            "error_code": job["error_code"],
            "error_message": job["error_message"],
        },
        "run": {
            "status": run["status"],
            "progress": run["progress"],
            "total_samples": run["total_samples"],
            "completed_samples": run["completed_samples"],
            "failed_samples": run["failed_samples"],
        },
        "snapshot_count": snapshots["total"],
        "snapshots": [
            {
                "snapshot_id": item["snapshot_id"],
                "engine": item["engine"],
                "terminal": item["terminal"],
                "sample_index": item["sample_index"],
                "self_brand_rank": item["self_brand_rank"],
                "self_brand_cited": item["self_brand_cited"],
            }
            for item in snapshots["items"]
        ],
        "metrics": metrics,
        "funnel": funnel_response.json(),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()