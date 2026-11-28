"""A4b 端到端演示：诊断 run → 循证草稿 → 核验 → 发布 → 复测 → 对比 → 归因。

使用 demo 工作台「协研台演示工作台」与真实 A2 监测 run（TestClient，不联网）：
- 若 demo 无 succeeded run，则先 POST /runs 跑一轮；否则复用最近成功 run；
- 复用/新建 A4诊断，导入 owned 文档事实，生成草稿并显式 verify；
- 发布到 hosted_site 新语料版本，发起复测并轮询 job 至终态；
- 输出真实 run/draft/publication/version/retest/comparison/attribution 与数字。

运行（Git Bash）：
    cd D:/homework3/server
    D:/homework3/.venv/Scripts/python scripts/run_optimization.py

约束：只追加数据，不清理；发布/复测失败直接报错，不伪造成功。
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
from app.services.facts import SOURCE_OWNED_DOCUMENTS

TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


def _resolve_demo() -> tuple[str, str, str, str | None, str | None]:
    with SessionLocal() as db:
        workbench = db.scalar(
            select(models.Workbench).where(models.Workbench.name == DEMO_WORKBENCH)
        )
        if workbench is None:
            raise SystemExit(f"未找到 demo 工作台：{DEMO_WORKBENCH}")
        question = db.scalar(
            select(models.Question).where(
                models.Question.workbench_id == workbench.id,
                models.Question.text == DEMO_QUESTION,
            )
        )
        if question is None:
            raise SystemExit(f"未找到基线问题：{DEMO_QUESTION}")
        version = db.scalar(
            select(models.CorpusVersion)
            .where(models.CorpusVersion.workbench_id == workbench.id)
            .order_by(
                models.CorpusVersion.created_at.desc(),
                models.CorpusVersion.id.desc(),
            )
            .limit(1)
        )
        if version is None:
            raise SystemExit("demo 工作台没有语料版本")
        baseline = db.scalar(
            select(models.MonitoringRun)
            .where(
                models.MonitoringRun.workbench_id == workbench.id,
                models.MonitoringRun.status == "succeeded",
            )
            .order_by(
                models.MonitoringRun.created_at.desc(),
                models.MonitoringRun.id.desc(),
            )
            .limit(1)
        )
        diagnosis = db.scalar(
            select(models.Diagnosis)
            .where(models.Diagnosis.workbench_id == workbench.id)
            .order_by(
                models.Diagnosis.created_at.desc(), models.Diagnosis.id.desc()
            )
            .limit(1)
        )
        diagnosis_id = diagnosis.id if diagnosis is not None else None
        return (
            workbench.id,
            version.id,
            question.id,
            baseline.id if baseline is not None else None,
            diagnosis_id,
        )


def _wait_job(client: TestClient, job_id: str, timeout: float = 180.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        response.raise_for_status()
        job = response.json()
        if job["status"] in TERMINAL_STATUSES:
            return job
        time.sleep(0.1)
    raise SystemExit(f"job {job_id} 在 {timeout}s 内未进入终态")


def _latest_run(client: TestClient, workbench_id: str, version_id: str, question_id: str) -> str:
    response = client.post(
        "/api/v1/runs",
        json={
            "workbench_id": workbench_id,
            "corpus_version_id": version_id,
            "question_ids": [question_id],
            "engines": ["engine_a", "engine_b", "engine_c"],
            "terminals": ["web", "app"],
            "samples": 1,
            "max_attempts": 3,
        },
    )
    if response.status_code != 202:
        raise SystemExit(f"POST /runs 失败：{response.status_code} {response.text}")
    created = response.json()
    job = _wait_job(client, created["job_id"])
    if job["status"] != "succeeded":
        raise SystemExit(f"基线 run 未成功：{job}")
    return created["run_id"]


def main() -> None:
    workbench_id, version_id, question_id, baseline_id, diagnosis_id = _resolve_demo()

    with TestClient(app) as client:
        if baseline_id is None:
            baseline_id = _latest_run(client, workbench_id, version_id, question_id)

        if diagnosis_id is None:
            response = client.post(
                "/api/v1/diagnoses",
                json={"workbench_id": workbench_id, "current_run_id": baseline_id},
            )
            if response.status_code != 201:
                raise SystemExit(
                    f"POST /diagnoses 失败：{response.status_code} {response.text}"
                )
            diagnosis_id = response.json()["diagnosis_id"]

        import_response = client.post(
            "/api/v1/brand-facts/import",
            json={"workbench_id": workbench_id, "source": SOURCE_OWNED_DOCUMENTS},
        )
        if import_response.status_code != 200:
            raise SystemExit(
                f"品牌事实导入失败：{import_response.status_code} {import_response.text}"
            )
        facts_response = client.get(
            "/api/v1/brand-facts",
            params={"workbench_id": workbench_id, "status": "active", "limit": 100},
        )
        facts = facts_response.json()
        if not facts["items"]:
            raise SystemExit("demo 工作台没有 active 品牌事实，无法生成草稿")

        draft_response = client.post(
            "/api/v1/drafts",
            json={
                "workbench_id": workbench_id,
                "question_id": question_id,
                "diagnosis_id": diagnosis_id,
                "draft_type": "hosted_page",
            },
        )
        if draft_response.status_code != 201:
            raise SystemExit(
                f"POST /drafts 失败：{draft_response.status_code} {draft_response.text}"
            )
        draft = draft_response.json()
        verify_response = client.post(f"/api/v1/drafts/{draft['draft_id']}/verify")
        if verify_response.status_code != 200:
            raise SystemExit(f"核验失败：{verify_response.text}")
        draft = verify_response.json()
        if draft["status"] != "verified":
            raise SystemExit(f"草稿核验未通过，不能发布：{draft['status']}")

        publish_response = client.post(
            "/api/v1/publications",
            json={
                "workbench_id": workbench_id,
                "draft_id": draft["draft_id"],
                "channel": "hosted_site",
            },
        )
        if publish_response.status_code not in (200, 201):
            raise SystemExit(
                f"发布失败：{publish_response.status_code} {publish_response.text}"
            )
        publication = publish_response.json()

        retest_response = client.post(
            f"/api/v1/publications/{publication['publication_id']}/retest"
        )
        if retest_response.status_code not in (200, 202):
            raise SystemExit(
                f"复测发起失败：{retest_response.status_code} {retest_response.text}"
            )
        retest = retest_response.json()
        retest_job = _wait_job(client, retest["job_id"])
        if retest_job["status"] != "succeeded":
            raise SystemExit(f"复测 run 未成功：{retest_job}")

        comparison_response = client.get(
            f"/api/v1/publications/{publication['publication_id']}/comparison"
        )
        if comparison_response.status_code != 200:
            raise SystemExit(
                f"对比失败：{comparison_response.status_code} {comparison_response.text}"
            )
        comparison = comparison_response.json()

        attribution_response = client.get(
            "/api/v1/attribution", params={"run_id": retest["run_id"]}
        )
        if attribution_response.status_code != 200:
            raise SystemExit(
                f"归因失败：{attribution_response.status_code} {attribution_response.text}"
            )
        attribution = attribution_response.json()

        # A4-exec：构建托管静态站并导出 zip（真实产物落盘，不伪造页面）。
        build_response = client.post(
            f"/api/v1/hosted-sites/{workbench_id}/build"
        )
        if build_response.status_code != 200:
            raise SystemExit(
                f"托管站构建失败：{build_response.status_code} "
                f"{build_response.text}"
            )
        hosted_site = build_response.json()
        export_response = client.get(
            f"/api/v1/hosted-sites/{workbench_id}/export"
        )
        if export_response.status_code != 200:
            raise SystemExit(
                f"托管站导出失败：{export_response.status_code} "
                f"{export_response.text}"
            )
        export_bytes = len(export_response.content)
        export_disposition = export_response.headers.get(
            "content-disposition", ""
        )

    output = {
        "workbench_id": workbench_id,
        "baseline_run_id": baseline_id,
        "diagnosis_id": diagnosis_id,
        "fact_count": facts["total"],
        "draft": {
            "draft_id": draft["draft_id"],
            "status": draft["status"],
            "model": draft["model"],
            "claim_count": len(draft["claims"]),
            "usage": draft["usage"],
        },
        "publication": publication,
        "retest": {
            "run_id": retest["run_id"],
            "job_id": retest["job_id"],
            "job": {
                "status": retest_job["status"],
                "total": retest_job["total"],
                "completed": retest_job["completed"],
                "failed": retest_job["failed"],
            },
            "corpus_version_id": retest["corpus_version_id"],
        },
        "comparison": comparison,
        "attribution": attribution,
        "hosted_site": {
            "built_at": hosted_site["built_at"],
            "page_count": hosted_site["page_count"],
            "files": hosted_site["files"],
            "pages": hosted_site["pages"],
            "missing": hosted_site["missing"],
            "export_bytes": export_bytes,
            "export_content_disposition": export_disposition,
        },
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()