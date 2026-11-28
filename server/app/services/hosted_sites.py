"""托管知识站静态构建 / 查询 / 导出（任务卡 §8、契约 02 §3A A4-exec）。

约束：
- 只把 `channel=hosted_site` 且 publication/draft 均为 `published` 的发布写入静态页；
  未发布的发布只进入 `missing` 清单并给出真实原因，绝不生成伪页面；
- 全部页面文本经 `html.escape`；JSON-LD 注入前把 `<`/`>`/`&` 转成 JSON Unicode
  转义，避免 `</script>` 破坏 HTML；
- 构建先在临时目录完成，成功后整体替换旧目录（原子替换），旧页面不残留；
  只删除本工作台自己的 `data/hosted_sites/{workbench_id}`，不碰数据库与其它目录；
- 域名统一使用 `https://sandbox.geo.local` 沙箱前缀，不伪装真实站点收录；
- GET 读取构建时落盘的元数据，不重新扫描发布表。
"""

from __future__ import annotations

import html
import io
import json
import os
import re
import shutil
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, models
from .monitoring import MonitoringError, get_self_brand, get_workbench_or_404

HOSTED_SITE_CHANNEL = "hosted_site"
SANDBOX_SITE_BASE = "https://sandbox.geo.local"
SANDBOX_FOOTER = "GEO 托管知识站静态导出页面（内容源自品牌事实库）。"
META_FILENAME = ".build.json"
HOSTED_SITES_DIRNAME = "hosted_sites"

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_SLUG_SAFE_RE = re.compile(r"[^A-Za-z0-9]")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 路径 / slug
# ---------------------------------------------------------------------------


def hosted_sites_root() -> Path:
    """托管站根目录：`config.ROOT / data / hosted_sites`。"""
    return config.ROOT / "data" / HOSTED_SITES_DIRNAME


def site_directory(workbench_id: str) -> Path:
    return hosted_sites_root() / workbench_id


def page_slug(publication_id: str) -> str:
    """纯 ASCII 确定性 slug：`page-{publication_id 前 8 位字母数字}`。"""
    safe = _SLUG_SAFE_RE.sub("", publication_id or "")[:8]
    return f"page-{safe or 'unknown'}"


def page_canonical_url(workbench_id: str, slug: str) -> str:
    return f"{SANDBOX_SITE_BASE}/hosted-sites/{workbench_id}/pages/{slug}.html"


# ---------------------------------------------------------------------------
# 选取发布（只包含真实已发布内容）
# ---------------------------------------------------------------------------


def _selected_publications(
    db: Session, workbench_id: str
) -> tuple[list[tuple[models.Publication, models.Draft]], list[dict[str, Any]]]:
    """返回 (可构建的发布+草稿, missing)。

    missing 覆盖本工作台全部 `channel=hosted_site` 但未纳入的发布，
    原因只写真实状态：publication 未发布 / 草稿缺失 / 草稿未发布 / 内容为空。
    """
    rows = db.execute(
        select(models.Publication, models.Draft)
        .outerjoin(models.Draft, models.Publication.draft_id == models.Draft.id)
        .where(
            models.Publication.workbench_id == workbench_id,
            models.Publication.channel == HOSTED_SITE_CHANNEL,
        )
        .order_by(models.Publication.created_at, models.Publication.id)
    ).all()

    selected: list[tuple[models.Publication, models.Draft]] = []
    missing: list[dict[str, Any]] = []
    for publication, draft in rows:
        reason: str | None = None
        if publication.status != "published":
            reason = "publication not published"
        elif draft is None:
            reason = "draft missing"
        elif draft.status != "published":
            reason = "draft not published"
        elif not (draft.title or "").strip() or not (
            draft.body_markdown or ""
        ).strip():
            reason = "content missing"
        if reason is not None:
            missing.append(
                {
                    "publication_id": publication.id,
                    "draft_id": publication.draft_id,
                    "reason": reason,
                }
            )
            continue
        selected.append((publication, draft))
    return selected, missing


# ---------------------------------------------------------------------------
# 渲染（全部文本 HTML 转义）
# ---------------------------------------------------------------------------


def _escape(value: str) -> str:
    return html.escape(value or "", quote=True)


def markdown_to_html(
    body_markdown: str, *, title: str | None = None
) -> str:
    """极简 Markdown → HTML：标题与段落，所有文本 HTML 转义。

    若正文首行是 `# {title}`，跳过它以免与页面模板的 `<h1>` 重复。
    """
    lines = (body_markdown or "").splitlines()
    if title and lines and lines[0].strip() == f"# {title.strip()}":
        lines = lines[1:]
    parts: list[str] = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            parts.append(
                "<p>" + "<br>\n".join(_escape(line) for line in paragraph) + "</p>"
            )
            paragraph.clear()

    for raw in lines:
        line = raw.strip()
        if not line:
            flush()
            continue
        match = _HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            parts.append(
                f"<h{level}>{_escape(match.group(2).strip())}</h{level}>"
            )
            continue
        paragraph.append(line)
    flush()
    return "\n".join(parts)


def first_paragraph_text(body_markdown: str) -> str:
    """草稿第一段纯文本（跳过标题），用于 FAQPage Answer.text。"""
    paragraph: list[str] = []
    for raw in (body_markdown or "").splitlines():
        line = raw.strip()
        if not line:
            if paragraph:
                break
            continue
        match = _HEADING_RE.match(line)
        if match:
            if paragraph:
                break
            continue
        paragraph.append(line)
    return " ".join(paragraph)


def _json_ld_script(payload: dict[str, Any]) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    # 转义 < > & 为 JSON Unicode 转义：页面里不会出现可执行的 </script>，
    # 同时 json.loads 仍还原原文。
    serialized = (
        serialized.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return f'<script type="application/ld+json">\n{serialized}\n</script>'


def _article_json_ld(
    *,
    draft: models.Draft,
    publication: models.Publication,
    author: str,
) -> dict[str, Any]:
    article: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": draft.title,
        "url": publication.url or "",
    }
    if author:
        article["author"] = {"@type": "Organization", "name": author}
    if publication.published_at is not None:
        article["datePublished"] = publication.published_at.isoformat()
    return article


def _faq_json_ld(
    *,
    draft: models.Draft,
    question_text: str,
    answer_text: str,
) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": question_text,
                "acceptedAnswer": {
                    "@type": "Answer",
                    # 第一段正文；无段落时退化为真实标题，不编造内容。
                    "text": answer_text or draft.title,
                },
            }
        ],
    }


def _render_page(
    *,
    draft: models.Draft,
    publication: models.Publication,
    question_text: str,
    author: str,
    workbench_id: str,
    slug: str,
) -> str:
    title = _escape(draft.title)
    canonical = page_canonical_url(workbench_id, slug)
    body_html = markdown_to_html(draft.body_markdown, title=draft.title)
    article_ld = _json_ld_script(
        _article_json_ld(draft=draft, publication=publication, author=author)
    )
    faq_ld = _json_ld_script(
        _faq_json_ld(
            draft=draft,
            question_text=question_text,
            answer_text=first_paragraph_text(draft.body_markdown),
        )
    )
    source_url = _escape(publication.url or "")
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{title} - 托管知识站</title>\n"
        f'<link rel="canonical" href="{_escape(canonical)}">\n'
        f"{article_ld}\n"
        f"{faq_ld}\n"
        "</head>\n"
        "<body>\n"
        "<header><p>沙箱托管知识站</p></header>\n"
        "<main>\n"
        f"<h1>{title}</h1>\n"
        "<article>\n"
        f"{body_html}\n"
        "</article>\n"
        f'<p class="source">沙箱发布地址：<a href="{source_url}">'
        f"{source_url}</a></p>\n"
        '<p class="back"><a href="../index.html">返回目录</a></p>\n'
        "</main>\n"
        f"<footer><p>{SANDBOX_FOOTER}</p></footer>\n"
        "</body>\n"
        "</html>\n"
    )


def _render_index(
    *, pages: list[dict[str, Any]], workbench_name: str
) -> str:
    items = "\n".join(
        f'<li><a href="pages/{_escape(page["slug"])}.html">'
        f'{_escape(page["title"])}</a></li>'
        for page in pages
    )
    if not items:
        items = "<li>暂无已发布的托管页面。</li>"
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_escape(workbench_name)} - 托管知识站</title>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{_escape(workbench_name)}</h1>\n"
        "<p>已发布页面清单：</p>\n"
        f"<ul>\n{items}\n</ul>\n"
        f"<footer><p>{SANDBOX_FOOTER}</p></footer>\n"
        "</body>\n"
        "</html>\n"
    )


def _render_sitemap(
    *, workbench_id: str, pages: list[dict[str, Any]]
) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for page in pages:
        loc = _escape(page_canonical_url(workbench_id, page["slug"]))
        lastmod = page.get("published_at")
        if lastmod:
            date_part = lastmod.split("T", 1)[0]
            lines.append(
                f"  <url><loc>{loc}</loc><lastmod>{date_part}</lastmod></url>"
            )
        else:
            lines.append(f"  <url><loc>{loc}</loc></url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def _render_robots(workbench_id: str) -> str:
    sitemap_url = (
        f"{SANDBOX_SITE_BASE}/hosted-sites/{workbench_id}/sitemap.xml"
    )
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "\n"
        f"Sitemap: {sitemap_url}\n"
    )


# ---------------------------------------------------------------------------
# 构建（临时目录 → 原子替换）
# ---------------------------------------------------------------------------


def _write_build(
    directory: Path,
    *,
    files: list[tuple[str, str]],
    meta: dict[str, Any],
) -> None:
    (directory / "pages").mkdir(parents=True, exist_ok=True)
    for relative, content in files:
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    (directory / META_FILENAME).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def build_hosted_site(db: Session, workbench_id: str) -> dict[str, Any]:
    """构建静态站并返回响应体（与 GET 相同形状）。"""
    workbench = get_workbench_or_404(db, workbench_id)
    brand = get_self_brand(db, workbench.id)
    author = brand.name if brand is not None else ""

    selected, missing = _selected_publications(db, workbench.id)
    question_ids = {draft.question_id for _publication, draft in selected}
    question_texts: dict[str, str] = {}
    if question_ids:
        question_texts = {
            question.id: question.text
            for question in db.scalars(
                select(models.Question).where(
                    models.Question.id.in_(question_ids)
                )
            ).all()
        }

    built_at = _now()
    pages: list[dict[str, Any]] = []
    rendered_pages: list[tuple[str, str]] = []
    for publication, draft in selected:
        slug = page_slug(publication.id)
        question_text = question_texts.get(draft.question_id, "")
        relative = f"pages/{slug}.html"
        rendered_pages.append(
            (
                relative,
                _render_page(
                    draft=draft,
                    publication=publication,
                    question_text=question_text,
                    author=author,
                    workbench_id=workbench.id,
                    slug=slug,
                ),
            )
        )
        pages.append(
            {
                "publication_id": publication.id,
                "draft_id": draft.id,
                "title": draft.title,
                "slug": slug,
                "url": publication.url,
                "published_at": (
                    publication.published_at.isoformat()
                    if publication.published_at is not None
                    else None
                ),
            }
        )

    files = (
        ["index.html"]
        + [f"pages/{page['slug']}.html" for page in pages]
        + ["sitemap.xml", "robots.txt"]
    )
    meta = {
        "workbench_id": workbench.id,
        "built_at": built_at.isoformat(),
        "page_count": len(pages),
        "files": files,
        "pages": pages,
        "missing": missing,
    }
    render_files: list[tuple[str, str]] = list(rendered_pages)
    render_files.append(
        (
            "index.html",
            _render_index(pages=pages, workbench_name=workbench.name),
        )
    )
    render_files.append(
        ("sitemap.xml", _render_sitemap(workbench_id=workbench.id, pages=pages))
    )
    render_files.append(("robots.txt", _render_robots(workbench.id)))

    root = hosted_sites_root()
    root.mkdir(parents=True, exist_ok=True)
    target = site_directory(workbench.id)
    temporary = root / f".{workbench.id}.tmp-{uuid.uuid4().hex[:8]}"
    try:
        _write_build(temporary, files=render_files, meta=meta)
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
        os.replace(temporary, target)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

    return _payload_from_meta(meta)


# ---------------------------------------------------------------------------
# 查询 / 导出（读构建元数据，不重新扫描发布）
# ---------------------------------------------------------------------------


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _payload_from_meta(meta: dict[str, Any]) -> dict[str, Any]:
    pages: list[dict[str, Any]] = []
    for page in meta.get("pages") or []:
        pages.append(
            {
                "publication_id": page.get("publication_id", ""),
                "draft_id": page.get("draft_id", ""),
                "title": page.get("title", ""),
                "slug": page.get("slug", ""),
                "url": page.get("url"),
                "published_at": _parse_datetime(page.get("published_at")),
            }
        )
    missing = [
        {
            "publication_id": item.get("publication_id", ""),
            "draft_id": item.get("draft_id"),
            "reason": item.get("reason", ""),
        }
        for item in meta.get("missing") or []
    ]
    return {
        "workbench_id": meta.get("workbench_id", ""),
        "built_at": _parse_datetime(meta.get("built_at")),
        "page_count": int(meta.get("page_count") or 0),
        "files": list(meta.get("files") or []),
        "pages": pages,
        "missing": missing,
    }


def empty_payload(workbench_id: str) -> dict[str, Any]:
    return {
        "workbench_id": workbench_id,
        "built_at": None,
        "page_count": 0,
        "files": [],
        "pages": [],
        "missing": [],
    }


def _load_meta(directory: Path) -> dict[str, Any] | None:
    meta_path = directory / META_FILENAME
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def get_hosted_site(db: Session, workbench_id: str) -> dict[str, Any]:
    workbench = get_workbench_or_404(db, workbench_id)
    meta = _load_meta(site_directory(workbench.id))
    if meta is None:
        return empty_payload(workbench.id)
    return _payload_from_meta(meta)


def export_hosted_site(db: Session, workbench_id: str) -> tuple[bytes, str]:
    """打包已构建静态站；未构建 404。zip 只含构建产物，不含元数据/密钥。"""
    workbench = get_workbench_or_404(db, workbench_id)
    directory = site_directory(workbench.id)
    meta = _load_meta(directory)
    if meta is None:
        raise MonitoringError(404, "hosted site not built")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative in meta.get("files") or []:
            path = directory / relative
            if path.is_file():
                archive.write(path, arcname=relative)
    timestamp = _now().strftime("%Y%m%d%H%M%S")
    filename = f"hosted-site-{workbench.id}-{timestamp}.zip"
    return buffer.getvalue(), filename


__all__ = [
    "HOSTED_SITE_CHANNEL",
    "META_FILENAME",
    "SANDBOX_FOOTER",
    "SANDBOX_SITE_BASE",
    "build_hosted_site",
    "empty_payload",
    "export_hosted_site",
    "first_paragraph_text",
    "get_hosted_site",
    "hosted_sites_root",
    "markdown_to_html",
    "page_canonical_url",
    "page_slug",
    "site_directory",
]