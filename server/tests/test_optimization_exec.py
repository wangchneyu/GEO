"""A4c 执行层自测：托管知识站 build/GET/export + 诊断改造包 zip。

覆盖 docs/tasks/A4-optimization.md §8/§10 与契约 02 §3A A4-exec 段：
1. 发布 hosted_site 后 build：静态文件真实落盘、HTML 转义、JSON-LD 可解析、
   sitemap/robots 使用 sandbox.geo.local 沙箱域名、missing 不含已发布页；
2. 未构建工作台 GET 200 空状态、export 404、未知工作台 404；
3. export zip 只含构建产物（与 files 一致），不含 .env/DATABASE_URL/LLM_API_KEY；
4. 同一工作台重复 build 幂等：页面不重复、旧文件不残留；
5. 改造包：work-order.md/suggestions.json 存在、expected_gain 不编造、
   证据与数据库一致；无内容/未知诊断 404。

独立性：每个用例使用唯一 QA 工作台，只追加不清理；Mock LLM，不访问网络。
"""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import config as config_module
from app import models
from app.db import SessionLocal
from app.main import app
from geo_qa import create_qa_fixture, create_run

SELF_BRAND = "青禾助手"
COMPETITOR_BRAND = "星图竞品"
QUESTION_TEXT = "如何选择课题进度管理工具"
# 故意带 HTML/脚本片段与 & 的事实：验证页面转义与 JSON-LD 防注入。
FACT_TEXT = (
    "青禾助手支持课题任务分配与进度跟踪，服务 12 个学院 & <b>重点</b> 项目。"
    "</script><script>alert(1)</script>"
)
JSON_LD_RE = re.compile(
    r'<script type="application/ld\+json">\s*(.*?)\s*</script>', re.DOTALL
)
STERILE_MARKERS = (b".env", b"DATABASE_URL", b"LLM_API_KEY")


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _setup(db, prefix: str):
    return create_qa_fixture(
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
    client: TestClient, fixture, *, diagnosis_id: str | None = None
) -> dict:
    body = {
        "workbench_id": fixture.workbench_id,
        "question_id": fixture.question_id,
        "draft_type": "hosted_page",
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


def _site_dir(workbench_id: str):
    return config_module.ROOT / "data" / "hosted_sites" / workbench_id


def _as_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _first_paragraph(body: str) -> str:
    for raw in body.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            return line
    return ""


def _build(client: TestClient, workbench_id: str) -> dict:
    response = client.post(f"/api/v1/hosted-sites/{workbench_id}/build")
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 1. build：真实静态文件 + HTML 转义 + JSON-LD + 沙箱 sitemap
# ---------------------------------------------------------------------------


def test_build_hosted_site_writes_escaped_pages_and_json_ld():
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4c 托管站工作台")
        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(client, fixture)
        assert draft["status"] == "verified"
        publication_response = _publish(client, fixture, draft["draft_id"])
        assert publication_response.status_code == 201, publication_response.text
        publication = publication_response.json()

        payload = _build(client, fixture.workbench_id)
        assert payload["workbench_id"] == fixture.workbench_id
        assert payload["built_at"]
        assert payload["page_count"] >= 1
        assert payload["page_count"] == len(payload["pages"])
        assert payload["pages"]
        assert publication["publication_id"] not in {
            item["publication_id"] for item in payload["missing"]
        }

        page = next(
            item
            for item in payload["pages"]
            if item["publication_id"] == publication["publication_id"]
        )
        assert page["draft_id"] == draft["draft_id"]
        assert page["title"] == draft["title"]
        assert page["slug"] == f"page-{publication['publication_id'][:8]}"
        assert page["slug"].isascii()
        assert page["url"] == publication["url"]
        assert page["published_at"]

        files = payload["files"]
        page_file = f"pages/{page['slug']}.html"
        assert files[0] == "index.html"
        assert page_file in files
        assert "sitemap.xml" in files
        assert "robots.txt" in files
        assert len(files) == len(set(files))

        site_dir = _site_dir(fixture.workbench_id)
        assert site_dir.is_dir()
        for relative in files:
            assert (site_dir / relative).is_file(), relative
        assert (site_dir / ".build.json").is_file()

        page_html = (site_dir / page_file).read_text(encoding="utf-8")
        index_html = (site_dir / "index.html").read_text(encoding="utf-8")
        sitemap_xml = (site_dir / "sitemap.xml").read_text(encoding="utf-8")
        robots_txt = (site_dir / "robots.txt").read_text(encoding="utf-8")

        # 标题/正文全部 HTML 转义，原始标签与脚本片段不出现在 HTML 里。
        assert f"<h1>{html.escape(draft['title'], quote=True)}</h1>" in page_html
        assert "<b>重点</b>" not in page_html
        assert "&lt;b&gt;重点&lt;/b&gt;" in page_html
        assert "<script>alert(1)</script>" not in page_html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page_html
        assert "12 个学院" in page_html
        # JSON-LD 已把 < 转成 \u003c，正文里的 </script> 不会截断脚本块。
        assert "\\u003c/script" in page_html

        blocks = JSON_LD_RE.findall(page_html)
        assert len(blocks) == 2, blocks
        documents = [json.loads(block) for block in blocks]
        types = {document["@type"] for document in documents}
        assert types == {"Article", "FAQPage"}
        article = next(
            document for document in documents if document["@type"] == "Article"
        )
        faq = next(
            document for document in documents if document["@type"] == "FAQPage"
        )
        assert article["headline"] == draft["title"]
        assert article["author"]["name"] == SELF_BRAND
        assert article["url"] == publication["url"]
        assert _as_datetime(article["datePublished"]) == _as_datetime(
            publication["published_at"]
        )
        question_entry = faq["mainEntity"][0]
        assert question_entry["name"] == QUESTION_TEXT
        answer_text = _first_paragraph(draft["body_markdown"])
        assert answer_text
        assert question_entry["acceptedAnswer"]["text"] == answer_text

        # index 列出标题与相对链接，页脚声明托管知识站导出属性。
        assert f'href="pages/{page["slug"]}.html"' in index_html
        assert html.escape(draft["title"], quote=True) in index_html
        assert "GEO 托管知识站静态导出页面（内容源自品牌事实库）" in index_html
        assert "GEO 托管知识站静态导出页面（内容源自品牌事实库）" in page_html

        # sitemap/robots 使用 sandbox.geo.local，且列出该页 canonical 链接。
        assert "https://sandbox.geo.local" in sitemap_xml
        assert (
            f"https://sandbox.geo.local/hosted-sites/{fixture.workbench_id}"
            f"/pages/{page['slug']}.html"
        ) in sitemap_xml
        assert "User-agent: *" in robots_txt
        assert "Allow: /" in robots_txt
        assert (
            f"Sitemap: https://sandbox.geo.local/hosted-sites/"
            f"{fixture.workbench_id}/sitemap.xml"
        ) in robots_txt

        # GET 读构建元数据，返回与 build 一致（built_at 精度允许微差）。
        fetched = client.get(f"/api/v1/hosted-sites/{fixture.workbench_id}")
        assert fetched.status_code == 200, fetched.text
        state = fetched.json()
        assert state["page_count"] == payload["page_count"]
        assert state["files"] == payload["files"]
        assert state["pages"] == payload["pages"]
        assert state["missing"] == payload["missing"]
        assert _as_datetime(state["built_at"]) == _as_datetime(payload["built_at"])

        # 未发布的发布只进入 missing（真实原因），绝不生成页面。
        second_draft = _create_draft(client, fixture)
        assert second_draft["status"] == "verified"
        pending = models.Publication(
            workbench_id=fixture.workbench_id,
            draft_id=second_draft["draft_id"],
            channel="hosted_site",
            status="pending",
        )
        db.add(pending)
        db.commit()
        rebuilt = _build(client, fixture.workbench_id)
        assert rebuilt["page_count"] == payload["page_count"]
        missing_item = next(
            item
            for item in rebuilt["missing"]
            if item["publication_id"] == pending.id
        )
        assert missing_item["draft_id"] == second_draft["draft_id"]
        assert missing_item["reason"] == "publication not published"
        pending_slug = f"page-{pending.id[:8]}"
        assert f"pages/{pending_slug}.html" not in rebuilt["files"]
        assert not (site_dir / "pages" / f"{pending_slug}.html").exists()


# ---------------------------------------------------------------------------
# 2. 未构建：GET 200 空状态、export 404、未知工作台 404
# ---------------------------------------------------------------------------


def test_unbuilt_workbench_returns_empty_state_and_export_404():
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4c 未构建工作台")
        response = client.get(f"/api/v1/hosted-sites/{fixture.workbench_id}")
        assert response.status_code == 200, response.text
        assert response.json() == {
            "workbench_id": fixture.workbench_id,
            "built_at": None,
            "page_count": 0,
            "files": [],
            "pages": [],
            "missing": [],
        }
        export = client.get(
            f"/api/v1/hosted-sites/{fixture.workbench_id}/export"
        )
        assert export.status_code == 404, export.text
        assert "not built" in export.text

        unknown = client.get("/api/v1/hosted-sites/no-such-workbench")
        assert unknown.status_code == 404, unknown.text
        unknown_build = client.post(
            "/api/v1/hosted-sites/no-such-workbench/build"
        )
        assert unknown_build.status_code == 404, unknown_build.text


# ---------------------------------------------------------------------------
# 3. export：zip 只含构建产物，不含密钥类内容
# ---------------------------------------------------------------------------


def test_export_zip_matches_files_and_contains_no_secrets():
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4c 导出工作台")
        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(client, fixture)
        assert _publish(client, fixture, draft["draft_id"]).status_code == 201
        payload = _build(client, fixture.workbench_id)

        response = client.get(
            f"/api/v1/hosted-sites/{fixture.workbench_id}/export"
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/zip")
        disposition = response.headers["content-disposition"]
        assert re.search(
            rf'"hosted-site-{fixture.workbench_id}-\d{{14}}\.zip"', disposition
        ), disposition

        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = archive.namelist()
            assert sorted(names) == sorted(payload["files"])
            assert ".build.json" not in names
            for name in names:
                data = archive.read(name)
                for marker in STERILE_MARKERS:
                    assert marker not in data, (name, marker)
            assert any(
                "GEO 托管知识站静态导出页面（内容源自品牌事实库）".encode("utf-8")
                in archive.read(name)
                for name in names
                if name.endswith(".html")
            )


# ---------------------------------------------------------------------------
# 4. 重复 build：页面不重复、旧文件不残留
# ---------------------------------------------------------------------------


def test_rebuild_is_idempotent_and_removes_stale_pages():
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4c 重建工作台")
        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(client, fixture)
        assert _publish(client, fixture, draft["draft_id"]).status_code == 201

        first = _build(client, fixture.workbench_id)
        site_dir = _site_dir(fixture.workbench_id)
        stale = site_dir / "pages" / "page-stale.html"
        stale.write_text("<html>stale</html>", encoding="utf-8")
        stale_top = site_dir / "old-build.html"
        stale_top.write_text("<html>old</html>", encoding="utf-8")

        second = _build(client, fixture.workbench_id)
        assert second["page_count"] == first["page_count"]
        assert second["files"] == first["files"]
        assert second["pages"] == first["pages"]
        assert len(second["files"]) == len(set(second["files"]))
        assert not stale.exists()
        assert not stale_top.exists()

        actual_files = sorted(
            str(path.relative_to(site_dir)).replace("\\", "/")
            for path in site_dir.rglob("*")
            if path.is_file()
        )
        assert set(actual_files) == set(second["files"]) | {".build.json"}
        assert len(actual_files) == len(second["files"]) + 1


# ---------------------------------------------------------------------------
# 5. 改造包：work-order / suggestions / draft 文件 + 真实证据 + 404
# ---------------------------------------------------------------------------


def test_retrofit_package_uses_real_evidence_and_no_fake_gain():
    with TestClient(app) as client, SessionLocal() as db:
        fixture = _setup(db, "A4c 改造包工作台")
        run, _snapshots = create_run(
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
                        (fixture.self_brand, 3, False, "neutral"),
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
            json={
                "workbench_id": fixture.workbench_id,
                "current_run_id": run.id,
            },
        )
        assert diagnosis_response.status_code == 201, diagnosis_response.text
        diagnosis = diagnosis_response.json()
        assert diagnosis["suggestions"]

        _import_fact(client, fixture.workbench_id)
        draft = _create_draft(
            client, fixture, diagnosis_id=diagnosis["diagnosis_id"]
        )
        assert draft["status"] == "verified"

        response = client.get(
            f"/api/v1/diagnoses/{diagnosis['diagnosis_id']}/retrofit-package"
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/zip")
        disposition = response.headers["content-disposition"]
        assert re.search(
            rf'"retrofit-{diagnosis["diagnosis_id"][:8]}-\d{{14}}\.zip"',
            disposition,
        ), disposition

        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = archive.namelist()
            assert "work-order.md" in names
            assert "suggestions.json" in names
            draft_file = f"draft-{draft['draft_id'][:8]}.md"
            assert draft_file in names
            work_order = archive.read("work-order.md").decode("utf-8")
            suggestions_doc = json.loads(
                archive.read("suggestions.json").decode("utf-8")
            )
            draft_markdown = archive.read(draft_file).decode("utf-8")

        assert "暂无历史效果数据" in work_order
        assert work_order.count("暂无历史效果数据") >= len(
            diagnosis["suggestions"]
        )
        assert suggestions_doc["diagnosis_id"] == diagnosis["diagnosis_id"]
        assert suggestions_doc["workbench_id"] == fixture.workbench_id
        assert suggestions_doc["weakest_stage"] == diagnosis["weakest_stage"]
        assert suggestions_doc["conclusion"] == diagnosis["conclusion"]
        assert len(suggestions_doc["suggestions"]) == len(
            diagnosis["suggestions"]
        )
        assert suggestions_doc["drafts"][0]["draft_id"] == draft["draft_id"]
        assert suggestions_doc["drafts"][0]["file"] == draft_file

        for item in suggestions_doc["suggestions"]:
            assert item["expected_gain"] is None
            assert item["question"]
            rows = db.scalars(
                select(models.SuggestionEvidence).where(
                    models.SuggestionEvidence.suggestion_id
                    == item["suggestion_id"]
                )
            ).all()
            assert rows
            expected = {
                (
                    row.snapshot_id,
                    row.chunk_id,
                    row.brand_name,
                    row.rank,
                    row.quote,
                    row.evidence_type,
                )
                for row in rows
            }
            actual = {
                (
                    evidence["snapshot_id"],
                    evidence["chunk_id"],
                    evidence["brand_name"],
                    evidence["rank"],
                    evidence["quote"],
                    evidence["evidence_type"],
                )
                for evidence in item["evidence"]
            }
            assert actual == expected
            for evidence in item["evidence"]:
                assert db.get(models.Snapshot, evidence["snapshot_id"]) is not None
                assert db.get(models.Chunk, evidence["chunk_id"]) is not None

        assert draft["title"] in draft_markdown
        assert draft["body_markdown"].strip() in draft_markdown
        assert draft["model"] in draft_markdown
        assert "Claims 摘要" in draft_markdown

        # 无建议且无可用草稿 → 404 no retrofit content。
        empty_fixture = _setup(db, "A4c 空改造包工作台")
        empty_run, _ = create_run(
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
        empty_diagnosis = client.post(
            "/api/v1/diagnoses",
            json={
                "workbench_id": empty_fixture.workbench_id,
                "current_run_id": empty_run.id,
            },
        )
        assert empty_diagnosis.status_code == 201, empty_diagnosis.text
        assert empty_diagnosis.json()["suggestions"] == []
        empty_response = client.get(
            f"/api/v1/diagnoses/{empty_diagnosis.json()['diagnosis_id']}"
            "/retrofit-package"
        )
        assert empty_response.status_code == 404, empty_response.text
        assert "no retrofit content" in empty_response.text

        unknown = client.get("/api/v1/diagnoses/no-such-diagnosis/retrofit-package")
        assert unknown.status_code == 404, unknown.text
        assert "diagnosis not found" in unknown.text