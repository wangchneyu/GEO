"""指标与置信区间（契约 01 §2 metric_results、契约 02 §2/§3、设计 5.1/5.2/5.5）。

- 点估计口径保持 A0/A6 已冻结的四档计分（`_score`）。
- 区间：95% percentile bootstrap，1000 次重采样，随机种子由
  `run_id + brand + dimension + metric` 的 SHA-256 派生，保证同一数据可复现。
- `compute_run_metrics(db, run_id, brand_name)` 保留原签名与默认 `dimension="all"`；
  `compute_all_dimensions` 追加 engine/terminal 维度；漏斗只读计算，不写库。
- 不引入 numpy/scipy。
"""

from __future__ import annotations

import hashlib
import random
from collections import defaultdict
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..schemas import MetricOut

BOOTSTRAP_ITERATIONS = 1000
BOOTSTRAP_ALPHA = 0.05
VALID_ENGINES = ("engine_a", "engine_b", "engine_c", "engine_v")
VALID_TERMINALS = ("web", "app")
METRIC_NAMES = ("visibility_score", "mention_rate", "top1_rate", "top3_rate")


def _score(rank: int, cited: bool) -> float:
    if rank == 1 and cited:
        return 1.0
    if rank <= 3:
        return 0.6
    return 0.3


def parse_dimension(dimension: str) -> tuple[str, str | None]:
    """把维度字符串解析为 (kind, value)；非法值抛 ValueError（API 转 422）。"""
    if dimension == "all":
        return "all", None
    kind, _, value = dimension.partition(":")
    if kind == "engine" and value in VALID_ENGINES:
        return "engine", value
    if kind == "terminal" and value in VALID_TERMINALS:
        return "terminal", value
    raise ValueError(f"invalid dimension: {dimension}")


def _seed(seed_key: str) -> int:
    return int(hashlib.sha256(seed_key.encode("utf-8")).hexdigest()[:16], 16)


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    index = int(round((len(sorted_values) - 1) * q))
    return sorted_values[max(0, min(len(sorted_values) - 1, index))]


def _bootstrap_mean_ci(
    values: list[float], seed_key: str
) -> tuple[float, float, float]:
    """返回 (value, ci_low, ci_high)，单位 0–100，保留 1 位小数。

    n<=1 时区间等于点估计；n==0 时全部为 0。
    """
    count = len(values)
    if count == 0:
        return 0.0, 0.0, 0.0
    value = round(sum(values) / count * 100, 1)
    if count <= 1:
        return value, value, value

    rng = random.Random(_seed(seed_key))
    means: list[float] = []
    for _ in range(BOOTSTRAP_ITERATIONS):
        total = 0.0
        for _ in range(count):
            total += values[rng.randrange(count)]
        means.append(total / count)
    means.sort()
    low = round(_percentile(means, BOOTSTRAP_ALPHA / 2) * 100, 1)
    high = round(_percentile(means, 1 - BOOTSTRAP_ALPHA / 2) * 100, 1)
    # 契约 02 §2：ci_low <= value <= ci_high（percentile 区间做单点夹取）。
    return value, min(low, value), max(high, value)


def _bootstrap_ratio_ci(
    pairs: list[tuple[int, int]], seed_key: str
) -> tuple[float, float, float]:
    """成对 (candidate, cited) 重采样的比值区间；分母 0 记 0。"""
    count = len(pairs)
    if count == 0:
        return 0.0, 0.0, 0.0

    def ratio(sample: list[tuple[int, int]]) -> float:
        denominator = sum(candidate for candidate, _ in sample)
        if denominator == 0:
            return 0.0
        numerator = sum(1 for candidate, cited in sample if candidate and cited)
        return numerator / denominator * 100

    value = round(ratio(pairs), 1)
    if count <= 1:
        return value, value, value

    rng = random.Random(_seed(seed_key))
    ratios: list[float] = []
    for _ in range(BOOTSTRAP_ITERATIONS):
        sample = [pairs[rng.randrange(count)] for _ in range(count)]
        ratios.append(ratio(sample))
    ratios.sort()
    low = round(_percentile(ratios, BOOTSTRAP_ALPHA / 2), 1)
    high = round(_percentile(ratios, 1 - BOOTSTRAP_ALPHA / 2), 1)
    return value, min(low, value), max(high, value)


def _snapshot_values(
    db: Session, run_id: str, brand_name: str
) -> list[tuple[models.Snapshot, dict[str, float]]]:
    """一次事务内取 run 的全部快照及本品四项原始值（0/0.3/0.6/1）。"""
    db.flush()
    snapshots = db.scalars(
        select(models.Snapshot)
        .where(models.Snapshot.run_id == run_id)
        .order_by(
            models.Snapshot.created_at,
            models.Snapshot.engine,
            models.Snapshot.terminal,
            models.Snapshot.sample_index,
            models.Snapshot.id,
        )
    ).all()
    recommendations = db.scalars(
        select(models.Recommendation)
        .join(models.Snapshot, models.Recommendation.snapshot_id == models.Snapshot.id)
        .where(models.Snapshot.run_id == run_id)
    ).all()
    by_snapshot: dict[str, list[models.Recommendation]] = defaultdict(list)
    for item in recommendations:
        by_snapshot[item.snapshot_id].append(item)

    result: list[tuple[models.Snapshot, dict[str, float]]] = []
    for snapshot in snapshots:
        mine = [
            item
            for item in by_snapshot.get(snapshot.id, [])
            if item.brand_name == brand_name and item.rank >= 1
        ]
        if not mine:
            values = {
                "visibility_score": 0.0,
                "mention_rate": 0.0,
                "top1_rate": 0.0,
                "top3_rate": 0.0,
            }
        else:
            best = min(mine, key=lambda item: item.rank)
            values = {
                "visibility_score": _score(best.rank, best.cited),
                "mention_rate": 1.0,
                "top1_rate": 1.0 if best.rank == 1 else 0.0,
                "top3_rate": 1.0 if best.rank <= 3 else 0.0,
            }
        result.append((snapshot, values))
    return result


def _upsert_metric(
    db: Session,
    *,
    run_id: str,
    brand_name: str,
    dimension: str,
    metric: MetricOut,
) -> None:
    existing = db.scalar(
        select(models.MetricResult).where(
            models.MetricResult.run_id == run_id,
            models.MetricResult.brand_name == brand_name,
            models.MetricResult.dimension == dimension,
            models.MetricResult.metric_name == metric.metric_name,
        )
    )
    if existing is not None:
        existing.value = metric.value
        existing.ci_low = metric.ci_low
        existing.ci_high = metric.ci_high
        existing.sample_count = metric.sample_count
        return
    db.add(
        models.MetricResult(
            run_id=run_id,
            brand_name=brand_name,
            dimension=dimension,
            metric_name=metric.metric_name,
            value=metric.value,
            ci_low=metric.ci_low,
            ci_high=metric.ci_high,
            sample_count=metric.sample_count,
        )
    )


def compute_run_metrics(
    db: Session, run_id: str, brand_name: str, dimension: str = "all"
) -> dict[str, MetricOut]:
    """计算并落库某维度的四项指标。

    - 默认 `dimension="all"`，保持 A0/skeleton 与既有 A6 测试的行为（4 行）。
    - `engine:<id>` / `terminal:<value>`：该维度**没有成功快照**时返回 `{}` 且不写行，
      对应契约 02 §3「维度无数据返回空 metrics」。
    - 空 run 的 `all` 维度仍写 4 行 0 值（A6 `test_empty_run_metrics_are_zero_and_do_not_raise`）。
    """
    kind, value = parse_dimension(dimension)
    db.flush()
    rows = _snapshot_values(db, run_id, brand_name)

    if kind == "engine":
        rows = [row for row in rows if row[0].engine == value]
    elif kind == "terminal":
        rows = [row for row in rows if row[0].terminal == value]

    if kind != "all" and not rows:
        return {}

    metrics: dict[str, MetricOut] = {}
    for name in METRIC_NAMES:
        values = [row_values[name] for _, row_values in rows]
        point, low, high = _bootstrap_mean_ci(
            values, f"{run_id}|{brand_name}|{dimension}|{name}"
        )
        metrics[name] = MetricOut(
            metric_name=name,
            value=point,
            ci_low=low,
            ci_high=high,
            sample_count=len(values),
        )
        _upsert_metric(
            db,
            run_id=run_id,
            brand_name=brand_name,
            dimension=dimension,
            metric=metrics[name],
        )

    db.flush()
    return metrics


def compute_all_dimensions(
    db: Session,
    run_id: str,
    brand_name: str,
    engines: list[str],
    terminals: list[str],
) -> dict[str, dict[str, MetricOut]]:
    """写入 all + engine:<id> + terminal:<value> 三类维度行（幂等更新）。"""
    result: dict[str, dict[str, MetricOut]] = {
        "all": compute_run_metrics(db, run_id, brand_name, "all")
    }
    for engine in dict.fromkeys(engines):
        dimension = f"engine:{engine}"
        metrics = compute_run_metrics(db, run_id, brand_name, dimension)
        if metrics:
            result[dimension] = metrics
    for terminal in dict.fromkeys(terminals):
        dimension = f"terminal:{terminal}"
        metrics = compute_run_metrics(db, run_id, brand_name, dimension)
        if metrics:
            result[dimension] = metrics
    return result


def _text_hits_alias(text: str, aliases: list[str]) -> bool:
    lower = (text or "").lower()
    return any(alias and alias.lower() in lower for alias in aliases)


def compute_run_funnel(
    db: Session,
    run_id: str,
    brand_name: str,
    aliases: list[str] | None = None,
) -> dict:
    """漏斗（设计 5.2）：候选 = selected trace 命中本品别名；引用 = citation 命中或本品 cited。

    只读计算，不写 `metric_results`。
    """
    alias_list = [alias for alias in (aliases or []) if alias] or [brand_name]
    db.flush()
    snapshots = db.scalars(
        select(models.Snapshot)
        .where(models.Snapshot.run_id == run_id)
        .order_by(
            models.Snapshot.created_at,
            models.Snapshot.engine,
            models.Snapshot.terminal,
            models.Snapshot.sample_index,
            models.Snapshot.id,
        )
    ).all()
    snapshot_ids = [snapshot.id for snapshot in snapshots]

    candidate_ids: set[str] = set()
    if snapshot_ids:
        trace_rows = db.execute(
            select(models.RetrievalTrace.snapshot_id, models.Chunk.text)
            .join(models.Chunk, models.RetrievalTrace.chunk_id == models.Chunk.id)
            .join(
                models.Snapshot,
                models.RetrievalTrace.snapshot_id == models.Snapshot.id,
            )
            .where(
                models.Snapshot.run_id == run_id,
                models.RetrievalTrace.selected.is_(True),
            )
        ).all()
        candidate_ids = {
            snapshot_id
            for snapshot_id, text in trace_rows
            if _text_hits_alias(text, alias_list)
        }

        citation_rows = db.execute(
            select(models.Citation.snapshot_id, models.Chunk.text)
            .join(models.Chunk, models.Citation.chunk_id == models.Chunk.id)
            .join(models.Snapshot, models.Citation.snapshot_id == models.Snapshot.id)
            .where(models.Snapshot.run_id == run_id)
        ).all()
        cited_ids = {
            snapshot_id
            for snapshot_id, text in citation_rows
            if _text_hits_alias(text, alias_list)
        }
        cited_ids.update(
            db.scalars(
                select(models.Recommendation.snapshot_id)
                .join(
                    models.Snapshot,
                    models.Recommendation.snapshot_id == models.Snapshot.id,
                )
                .where(
                    models.Snapshot.run_id == run_id,
                    models.Recommendation.brand_name == brand_name,
                    models.Recommendation.cited.is_(True),
                    models.Recommendation.rank >= 1,
                )
            )
        )
    else:
        cited_ids = set()

    pairs = [
        (
            1 if snapshot_id in candidate_ids else 0,
            1 if snapshot_id in cited_ids else 0,
        )
        for snapshot_id in snapshot_ids
    ]
    sample_count = len(pairs)
    candidate_samples = sum(candidate for candidate, _ in pairs)
    cited_candidate_samples = sum(
        1 for candidate, cited in pairs if candidate and cited
    )

    recall_value, recall_low, recall_high = _bootstrap_mean_ci(
        [float(candidate) for candidate, _ in pairs],
        f"{run_id}|{brand_name}|funnel|recall_rate",
    )
    conversion_value, conversion_low, conversion_high = _bootstrap_ratio_ci(
        pairs, f"{run_id}|{brand_name}|funnel|citation_conversion_rate"
    )

    return {
        "run_id": run_id,
        "brand_name": brand_name,
        "sample_count": sample_count,
        "candidate_samples": candidate_samples,
        "cited_candidate_samples": cited_candidate_samples,
        "metrics": {
            "recall_rate": MetricOut(
                metric_name="recall_rate",
                value=recall_value,
                ci_low=recall_low,
                ci_high=recall_high,
                sample_count=sample_count,
            ),
            "citation_conversion_rate": MetricOut(
                metric_name="citation_conversion_rate",
                value=conversion_value,
                ci_low=conversion_low,
                ci_high=conversion_high,
                sample_count=candidate_samples,
            ),
        },
    }