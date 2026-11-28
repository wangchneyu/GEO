"""A1 自动归类与 A1-1 类目排行榜服务（设计 §6.10 / 附录 C / 契约 02 §3D）。"""

from __future__ import annotations

from collections import defaultdict
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from .corpus import DEMO_WORKBENCH, ensure_demo_seed
from .corpus.ingest import DATA_DIR, ingest_demo_site, load_manifest
from .corpus.web_ingest import fetch_url_content
from .metrics import _score
from .monitoring import MonitoringError, get_self_brand, get_workbench_or_404


def _score_brand_in_recommendations(
    recs: list[dict], brand_name: str
) -> tuple[float, bool, bool, bool]:
    hits = [r for r in recs if r.get("brand") == brand_name and int(r.get("rank") or 0) >= 1]
    if not hits:
        return 0.0, False, False, False
    best = min(hits, key=lambda r: int(r["rank"]))
    rank = int(best["rank"])
    cited = any(bool(r.get("cited")) for r in hits)
    return _score(rank, cited), True, rank == 1, rank <= 3

# 附录 C 行业分类体系（初版，冻结枚举）
CATEGORY_TAXONOMY: dict[str, tuple[str, ...]] = {
    "软件与工具": (
        "项目协作",
        "办公文档",
        "设计创作",
        "开发工具",
        "数据分析",
        "客户管理",
        "人工智能应用",
    ),
    "教育培训": (
        "在线学习平台",
        "语言学习",
        "职业技能",
        "考试辅导",
        "高校与科研服务",
    ),
    "电商零售": (
        "数码电器",
        "学习办公用品",
        "服饰鞋包",
        "美妆个护",
        "食品生鲜",
        "家居日用",
    ),
    "本地生活": ("餐饮", "休闲娱乐", "家政维修", "丽人健身"),
    "医疗健康": ("医疗机构", "健康管理", "药品与器械", "心理服务"),
    "金融服务": ("银行", "保险", "理财", "支付"),
    "文旅出行": ("旅游景区", "酒店住宿", "交通出行", "票务"),
    "汽车": ("整车品牌", "汽车服务", "新能源与充电"),
    "房产家居": ("房产交易", "装修设计", "家具建材"),
    "企业服务": ("法律财税", "人力资源", "营销广告", "云与基础设施"),
    "制造与工业": ("工业设备", "原材料", "智能硬件"),
    "内容与媒体": ("资讯媒体", "社区论坛", "影音娱乐", "游戏"),
    "其他": ("其他",),
}

REGULATED_PRIMARY_CATEGORIES: frozenset[str] = frozenset({"医疗健康", "金融服务"})

_CATEGORY_KEYWORDS: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "软件与工具",
        "项目协作",
        ("课题", "任务", "进度", "里程碑", "协作", "项目", "周会", "看板", "xieyantai", "competitor"),
    ),
    (
        "教育培训",
        "在线学习平台",
        ("在线学习", "网课", "课程平台", "mooc", "培训"),
    ),
    (
        "电商零售",
        "学习办公用品",
        ("办公用品", "文具", "电商", "商品卡", "店铺"),
    ),
    (
        "医疗健康",
        "健康管理",
        ("医疗", "医院", "健康管理", "诊疗"),
    ),
    (
        "金融服务",
        "理财",
        ("银行", "理财", "保险", "基金"),
    ),
]


def _resolve_demo_or_given_workbench(
    db: Session, workbench_id: str | None
) -> models.Workbench:
    if workbench_id:
        return get_workbench_or_404(db, workbench_id)
    wb = db.scalar(
        select(models.Workbench).where(models.Workbench.name == DEMO_WORKBENCH)
    )
    if wb is None:
        ctx = ensure_demo_seed(db)
        wb = get_workbench_or_404(db, ctx.workbench_id)
    return wb


def _ensure_latest_version(db: Session, workbench_id: str) -> models.CorpusVersion:
    version = db.scalar(
        select(models.CorpusVersion)
        .where(models.CorpusVersion.workbench_id == workbench_id)
        .order_by(
            models.CorpusVersion.created_at.desc(), models.CorpusVersion.id.desc()
        )
        .limit(1)
    )
    if version is not None:
        doc_count = len(
            db.scalars(
                select(models.Document.id).where(
                    models.Document.version_id == version.id
                )
            ).all()
        )
        if doc_count >= 10:
            return version
    wb = db.get(models.Workbench, workbench_id)
    if wb is not None and wb.name == DEMO_WORKBENCH:
        report = ingest_demo_site(db)
        found = db.get(models.CorpusVersion, report.version_id)
        if found is not None:
            return found
    if version is None:
        raise MonitoringError(404, "corpus version not found in workbench")
    return version


def _validate_category_pair(primary: str, secondary: str) -> None:
    if primary not in CATEGORY_TAXONOMY:
        raise MonitoringError(
            422, f"invalid primary_category: {primary!r} not in taxonomy"
        )
    allowed_secondaries = CATEGORY_TAXONOMY[primary]
    if secondary not in allowed_secondaries:
        raise MonitoringError(
            422,
            f"invalid secondary_category: {secondary!r} not in {primary!r} ({list(allowed_secondaries)})",
        )


def classify_site(
    db: Session,
    *,
    url: str,
    workbench_id: str | None = None,
    overrides: dict | None = None,
) -> dict:
    clean_url = (url or "").strip()
    if not clean_url or not (
        clean_url.startswith("http://") or clean_url.startswith("https://")
    ):
        raise MonitoringError(422, "url must be a valid http(s) URL")

    wb = _resolve_demo_or_given_workbench(db, workbench_id)
    version = _ensure_latest_version(db, wb.id)

    docs = db.scalars(
        select(models.Document)
        .where(models.Document.version_id == version.id)
        .order_by(models.Document.created_at.asc(), models.Document.id.asc())
    ).all()
    brands = db.scalars(
        select(models.Brand)
        .where(models.Brand.workbench_id == wb.id)
        .order_by(models.Brand.created_at.asc(), models.Brand.id.asc())
    ).all()
    self_brand = next((b for b in brands if b.is_self), None)

    url_prefix = clean_url.rstrip("/")
    matched_docs = [
        d for d in docs if (d.url or "").rstrip("/").startswith(url_prefix)
    ]
    live_evidence: dict | None = None
    live_text = ""
    if not matched_docs and not clean_url.startswith("https://demo.local"):
        fetched_title, _blocks, fetched_raw = fetch_url_content(clean_url)
        live_text = fetched_raw
        first_quote = next(
            (ln.strip() for ln in fetched_raw.splitlines() if len(ln.strip()) >= 12),
            fetched_title,
        )
        live_evidence = {
            "document_url": clean_url,
            "title": fetched_title,
            "quote": first_quote[:160],
        }
    if not matched_docs and live_evidence is None:
        matched_docs = [d for d in docs if d.source_type == "owned"] or list(docs[:5])

    combined_text = (
        f"{live_evidence['title']} {live_text}"
        if live_evidence is not None
        else "\n".join(f"{d.title} {d.content}" for d in matched_docs)
    ).lower()

    primary_cat = "软件与工具"
    secondary_cat = "项目协作"
    confidence = 0.92
    for p_cat, s_cat, keywords in _CATEGORY_KEYWORDS:
        hits = sum(1 for kw in keywords if kw in combined_text or kw in clean_url.lower())
        if hits >= 2:
            primary_cat = p_cat
            secondary_cat = s_cat
            confidence = round(min(0.98, 0.72 + hits * 0.04), 2)
            break

    evidence: list[dict] = []
    if live_evidence is not None:
        evidence.append(live_evidence)
    for doc in matched_docs[:3]:
        first_line = next(
            (
                line.strip()
                for line in (doc.content or "").splitlines()
                if len(line.strip()) >= 12
            ),
            doc.title,
        )
        evidence.append(
            {
                "document_url": doc.url,
                "title": doc.title,
                "quote": first_line[:160],
            }
        )

    brand_name = self_brand.name if self_brand else wb.name
    aliases = (
        list(self_brand.aliases or [brand_name])
        if self_brand
        else [brand_name]
    )
    source_lines = [
        line.strip()
        for doc in matched_docs[:3]
        for line in (doc.content or "").splitlines()
        if len(line.strip()) >= 12 and not line.strip().startswith("#")
    ]
    if live_text:
        source_lines = [
            line.strip()
            for line in live_text.splitlines()
            if len(line.strip()) >= 12
        ][:6]
    target_users = (
        source_lines[0][:80]
        if source_lines
        else f"{brand_name} 目标行业用户与采购决策人群"
    )
    core_features = [ln[:48] for ln in source_lines[:4]] or [
        f"{brand_name} 核心产品能力与行业方案"
    ]
    selling_points = [ln[:64] for ln in source_lines[1:4]] or core_features[:3]

    # 竞品归类（直接竞品 / 间接竞品 / 替代方案）
    competitor_docs: dict[str, models.Document] = {}
    for doc in docs:
        if doc.source_type == "competitor":
            for b in brands:
                if not b.is_self and b.name in (doc.title + " " + doc.content):
                    competitor_docs.setdefault(b.name, doc)

    competitors: list[dict] = []
    for b in brands:
        if b.is_self:
            continue
        c_doc = competitor_docs.get(b.name)
        if b.name in ("竞品A", "竞品B", "竞品C"):
            relation = "直接竞品"
        elif b.name == "竞品D":
            relation = "间接竞品"
        else:
            relation = "直接竞品"
        quote = (
            next(
                (
                    line.strip()
                    for line in (c_doc.content if c_doc else "").splitlines()
                    if len(line.strip()) >= 10
                ),
                c_doc.title if c_doc else f"{b.name} 同类项目协作工具",
            )[:140]
            if c_doc
            else f"{b.name} 同类项目协作工具"
        )
        competitors.append(
            {
                "brand_name": b.name,
                "relation": relation,
                "url": c_doc.url if c_doc else f"https://demo.local/{b.name.lower()}/",
                "authority": round(float(c_doc.authority), 2) if c_doc else 0.6,
                "evidence_quote": quote,
            }
        )
    if wb.name == DEMO_WORKBENCH:
        competitors.append(
            {
                "brand_name": "在线表格/通用文档",
                "relation": "替代方案",
                "url": "https://demo.local/sspai/five-tools",
                "authority": 0.66,
                "evidence_quote": "不少学生团队初期使用在线表格或群聊分配任务，属于非专用替代方案。",
            }
        )

    # 分组问题集
    questions = db.scalars(
        select(models.Question)
        .where(models.Question.workbench_id == wb.id)
        .order_by(models.Question.created_at.asc(), models.Question.id.asc())
    ).all()
    question_groups: dict[str, list[str]] = {
        "场景词": [],
        "对比词": [],
        "品牌词": [],
        "通用词": [],
    }
    for q in questions:
        question_groups.setdefault(q.intent, []).append(q.text)

    # 人工修改覆盖（A1 要求：归类结果带依据，可人工修改）
    modified = False
    ov = overrides or {}
    if ov.get("brand_name"):
        brand_name = str(ov["brand_name"]).strip()
        modified = True
    if ov.get("primary_category") or ov.get("secondary_category"):
        new_p = str(ov.get("primary_category") or primary_cat).strip()
        new_s = str(ov.get("secondary_category") or secondary_cat).strip()
        _validate_category_pair(new_p, new_s)
        primary_cat = new_p
        secondary_cat = new_s
        modified = True
    if ov.get("target_users"):
        target_users = str(ov["target_users"]).strip()
        modified = True
    if ov.get("competitors") is not None:
        competitors = [
            {
                "brand_name": str(item["brand_name"]).strip(),
                "relation": str(item.get("relation") or "直接竞品").strip(),
                "url": str(item.get("url") or "https://demo.local/custom").strip(),
                "authority": float(item.get("authority", 0.6)),
                "evidence_quote": str(
                    item.get("evidence_quote") or "人工调整竞品清单"
                ).strip(),
            }
            for item in ov["competitors"]
            if str(item.get("brand_name") or "").strip()
        ]
        modified = True
    if ov.get("questions") is not None:
        custom_groups: dict[str, list[str]] = {
            "场景词": [],
            "对比词": [],
            "品牌词": [],
            "通用词": [],
        }
        for q_item in ov["questions"]:
            text = str(q_item.get("text") or "").strip()
            intent = str(q_item.get("intent") or "场景词").strip()
            if not text:
                continue
            if intent not in custom_groups:
                raise MonitoringError(422, f"invalid question intent: {intent}")
            custom_groups[intent].append(text)
        question_groups = custom_groups
        modified = True

    total_questions = sum(len(items) for items in question_groups.values())

    return {
        "url": clean_url,
        "workbench_id": wb.id,
        "corpus_version_id": version.id,
        "profile": {
            "brand_name": brand_name,
            "aliases": aliases,
            "product_type": "软件服务",
            "target_users": target_users,
            "core_features": core_features,
            "selling_points": selling_points,
        },
        "category": {
            "primary": primary_cat,
            "secondary": secondary_cat,
            "label": f"{primary_cat} > {secondary_cat}",
            "confidence": confidence,
            "is_regulated": primary_cat in REGULATED_PRIMARY_CATEGORIES,
            "evidence": evidence,
        },
        "competitors": competitors,
        "question_groups": question_groups,
        "total_questions": total_questions,
        "editable_fields": [
            "brand_name",
            "primary_category",
            "secondary_category",
            "target_users",
            "competitors",
            "questions",
        ],
        "modified": modified,
        "taxonomy": {k: list(v) for k, v in CATEGORY_TAXONOMY.items()},
    }


def _parse_category_query(raw: str | None) -> tuple[str, str, str]:
    text = (raw or "软件与工具 > 项目协作").strip()
    if ">" in text:
        parts = [p.strip() for p in text.split(">", 1)]
        primary, secondary = parts[0], parts[1]
        if primary in CATEGORY_TAXONOMY and secondary in CATEGORY_TAXONOMY[primary]:
            return primary, secondary, f"{primary} > {secondary}"
    low = text.lower()
    for p_cat, s_cats in CATEGORY_TAXONOMY.items():
        for s_cat in s_cats:
            if s_cat.lower() in low or p_cat.lower() in low:
                return p_cat, s_cat, f"{p_cat} > {s_cat}"
    for p_cat, s_cat, keywords in _CATEGORY_KEYWORDS:
        if any(kw in low for kw in keywords):
            return p_cat, s_cat, f"{p_cat} > {s_cat}"
    return "软件与工具", "项目协作", "软件与工具 > 项目协作"


def build_category_leaderboard(
    db: Session,
    *,
    category: str | None = None,
    workbench_id: str | None = None,
    run_id: str | None = None,
) -> dict:
    primary_cat, secondary_cat, cat_label = _parse_category_query(category)
    wb = _resolve_demo_or_given_workbench(db, workbench_id)

    if run_id:
        run = db.get(models.MonitoringRun, run_id)
        if run is None or run.workbench_id != wb.id:
            raise MonitoringError(404, "run not found in workbench")
    else:
        run = db.scalar(
            select(models.MonitoringRun)
            .where(
                models.MonitoringRun.workbench_id == wb.id,
                models.MonitoringRun.status == "succeeded",
            )
            .order_by(
                models.MonitoringRun.created_at.desc(),
                models.MonitoringRun.id.desc(),
            )
            .limit(1)
        )
        if run is None:
            from .skeleton import run_walking_skeleton

            res = run_walking_skeleton(db)
            run = db.get(models.MonitoringRun, res["run_id"])

    assert run is not None
    snapshots = db.scalars(
        select(models.Snapshot)
        .where(models.Snapshot.run_id == run.id)
        .order_by(models.Snapshot.created_at.asc(), models.Snapshot.id.asc())
    ).all()
    brands = db.scalars(
        select(models.Brand)
        .where(models.Brand.workbench_id == wb.id)
        .order_by(models.Brand.created_at.asc(), models.Brand.id.asc())
    ).all()
    self_brand = get_self_brand(db, wb.id)

    # 站点 URL 映射（从 manifest 或语料文档提取）
    brand_urls: dict[str, str] = {}
    try:
        manifest = load_manifest(DATA_DIR)
        for doc in manifest.get("documents", []):
            b_name = doc.get("brand")
            if b_name and b_name not in brand_urls:
                brand_urls[b_name] = str(doc.get("url") or "")
    except Exception:
        pass

    recs_by_snap: dict[str, list[dict]] = defaultdict(list)
    for snap in snapshots:
        rows = db.scalars(
            select(models.Recommendation)
            .where(
                models.Recommendation.snapshot_id == snap.id,
                models.Recommendation.rank >= 1,
            )
            .order_by(models.Recommendation.rank.asc())
        ).all()
        recs_by_snap[snap.id] = [
            {"brand": r.brand_name, "rank": r.rank, "cited": r.cited}
            for r in rows
        ]

    # 统计每个品牌被引用的信源类型
    brand_source_types: dict[str, set[str]] = defaultdict(set)
    for snap in snapshots:
        cites = db.scalars(
            select(models.Citation).where(models.Citation.snapshot_id == snap.id)
        ).all()
        for c in cites:
            doc = db.get(models.Document, c.document_id)
            if not doc:
                continue
            for b in brands:
                terms = [b.name, *(b.aliases or [])]
                if any(t and t in (c.quote + " " + doc.title) for t in terms):
                    brand_source_types[b.name].add(doc.source_type)

    sample_count = len(snapshots)
    question_ids = {s.question_id for s in snapshots}

    all_brand_names = [b.name for b in brands]
    for snap_recs in recs_by_snap.values():
        for r in snap_recs:
            if r["brand"] not in all_brand_names:
                all_brand_names.append(r["brand"])

    leaderboard_rows: list[dict] = []
    for b_name in all_brand_names:
        is_self = bool(self_brand and b_name == self_brand.name)
        vis_scores: list[float] = []
        mentions = 0
        top1 = 0
        top3 = 0
        cited_count = 0
        ranks: list[int] = []

        for snap in snapshots:
            recs = recs_by_snap.get(snap.id, [])
            score, mentioned, is_top1, is_top3 = _score_brand_in_recommendations(
                recs, b_name
            )
            vis_scores.append(score * 100.0)
            if mentioned:
                mentions += 1
            if is_top1:
                top1 += 1
            if is_top3:
                top3 += 1
            brand_recs = [r for r in recs if r["brand"] == b_name and r["rank"] >= 1]
            if brand_recs:
                best = min(brand_recs, key=lambda r: r["rank"])
                ranks.append(int(best["rank"]))
                if any(r["cited"] for r in brand_recs):
                    cited_count += 1

        n = max(1, sample_count)
        vis_val = round(sum(vis_scores) / n, 1) if sample_count else 0.0
        mention_val = round(mentions / n * 100.0, 1) if sample_count else 0.0
        top1_val = round(top1 / n * 100.0, 1) if sample_count else 0.0
        top3_val = round(top3 / n * 100.0, 1) if sample_count else 0.0
        avg_rank = round(sum(ranks) / len(ranks), 2) if ranks else None

        relation = (
            "本品"
            if is_self
            else ("间接竞品" if b_name == "竞品D" else "直接竞品")
        )
        site_url = brand_urls.get(
            b_name,
            "https://demo.local/xieyantai/"
            if is_self
            else f"https://demo.local/{b_name.lower()}/",
        )
        source_types = sorted(brand_source_types.get(b_name) or ({"owned"} if is_self else {"competitor"}))

        leaderboard_rows.append(
            {
                "brand_name": b_name,
                "site_url": site_url,
                "is_self": is_self,
                "relation": relation,
                "visibility_score": vis_val,
                "mention_rate": mention_val,
                "top1_rate": top1_val,
                "top3_rate": top3_val,
                "avg_rank": avg_rank,
                "cited_count": cited_count,
                "top_source_types": source_types,
                "diagnosis_entry": f"#/diagnose?run={run.id}&brand={b_name}",
            }
        )

    leaderboard_rows.sort(
        key=lambda item: (
            -item["visibility_score"],
            -item["mention_rate"],
            item["avg_rank"] if item["avg_rank"] is not None else 999,
            item["brand_name"],
        )
    )
    for idx, item in enumerate(leaderboard_rows, start=1):
        item["rank"] = idx

    return {
        "category": cat_label,
        "primary_category": primary_cat,
        "secondary_category": secondary_cat,
        "workbench_id": wb.id,
        "run_id": run.id,
        "sample_count": sample_count,
        "question_count": len(question_ids),
        "items": leaderboard_rows,
    }
