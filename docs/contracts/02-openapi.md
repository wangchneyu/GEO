# 契约 02：OpenAPI（v0.5 / A5 + A7）

> 可执行事实源：启动服务后的 `GET /openapi.json` 与 `/docs`。
> 本文件只冻结已实现端点与后续端点的分组/规则；新增端点必须先改本文件，再改代码。
> v0.2（A2）新增问题集、监测 run、快照列表、指标维度、漏斗与 job 读/取消/重试端点。
> v0.3（A4）新增品牌事实、诊断、写作核验、发布复测、归因、托管站与改造包端点。
> v0.4（A5）新增登录/登出/me、工作台成员过滤与审计查询，并规定全端点 401/403/404。
> v0.5（A7）新增 Agent 会话、步骤回放与确认/拒绝端点；工具沿用 A0-A5 服务与权限。

## 1. 通用规则

- 前缀：`/api/v1`。
- 时间：ISO 8601，UTC，带时区；例：`2026-11-17T09:20:00Z`。
- 错误：FastAPI 默认 `{"detail": "..."}`；业务错误额外带 `code`，但 A0 不引入自定义错误包。Pydantic 请求校验失败的 422 使用 FastAPI 默认结构（`detail` 为数组），业务 422 的 `detail` 为字符串。
- 权限：所有非公开端点必须服务端校验工作台归属与角色；未登录 401，无权限 403，不存在 404。前端隐藏不是权限。
- 长任务：提交类端点返回 `job_id`，进度用 `GET /api/v1/jobs/{job_id}`；A0 的 skeleton 端点是同步教学用，不是最终形态。
- 分页：`limit`（默认 20，最大 100）、`offset`；响应带 `total`。
- 不返回无出处数字：任何 KPI 响应必须带 `run_id`（或 `snapshot_id`）和 `sample_count`。
- 版本：破坏性变更升 `/api/v2`；A0 内允许增量加字段。

## 2. A0 已实现端点

### GET /api/v1/health
响应：
```json
{"status": "ok", "database": "ok"}
```

### POST /api/v1/skeleton/run
用途：走通 1 问题 × 1 引擎 × 1 终端 × 1 采样 → 快照 → KPI 的教学闭环；首次调用会自动 seed 演示数据。
请求体：无。
响应 200：
```json
{
  "run_id": "b3f1...",
  "snapshot_id": "a91c...",
  "metrics": {
    "visibility_score": {"metric_name": "visibility_score", "value": 60.0, "ci_low": 60.0, "ci_high": 60.0, "sample_count": 1},
    "mention_rate": {"metric_name": "mention_rate", "value": 100.0, "ci_low": 100.0, "ci_high": 100.0, "sample_count": 1},
    "top1_rate": {"metric_name": "top1_rate", "value": 0.0, "ci_low": 0.0, "ci_high": 0.0, "sample_count": 1},
    "top3_rate": {"metric_name": "top3_rate", "value": 100.0, "ci_low": 100.0, "ci_high": 100.0, "sample_count": 1}
  }
}
```

### GET /api/v1/snapshots/{snapshot_id}
用途：回溯单条答案的推荐、引用与检索轨迹。
响应 200：遵循 `03-snapshot.schema.json`；额外 `citations[].document_title/url`、`trace[].chunk_text/document_title/url` 便于 AI 视角展示。
错误：404。

### GET /api/v1/runs/{run_id}/metrics
用途：读取某次 run 的本品指标。
查询参数：`dimension`（可选，默认 `all`）。
- 允许值：`all`、`engine:<engine_a|engine_b|engine_c|engine_v>`、`terminal:<web|app>`；其他值 422。
- 维度无数据（该引擎/终端没有成功快照）返回 `{"metrics": {}}`，不返回 500。
- 指标值 0–100、保留 1 位小数；`ci_low/ci_high` 为 95% percentile bootstrap 区间（1000 次重采样，种子由 `run_id+brand+dimension+metric` 派生，`sample_count<=1` 时等于点估计）；`sample_count` 为该维度成功快照数。
响应 200：
```json
{
  "run_id": "b3f1...",
  "brand_name": "协研台",
  "metrics": {
    "visibility_score": {"metric_name": "visibility_score", "value": 60.0, "ci_low": 60.0, "ci_high": 60.0, "sample_count": 1}
  }
}
```
错误：404（run 或本品不存在）。

## 3. A2 已实现端点（问题集 / 监测 / 快照 / Job）

所有端点前缀 `/api/v1`；错误体 `{"detail": "..."}`；分页 `limit` 默认 20、最大 100，`offset` 默认 0，响应带 `total`。A5 之前匿名可访问，但服务端必须按 `workbench_id` 过滤。

### GET /api/v1/workbenches
用途：前端工作台选择器与演示环境引导（A3 起）；只读。
查询参数：`limit`（默认 20，最大 100）、`offset`（默认 0）。
响应 200：`{"total": n, "items": [{"workbench_id","name","self_brand_name","question_count","latest_corpus_version_id","created_at"}]}`，按 `created_at asc, id asc` 稳定排序。
- `self_brand_name/latest_corpus_version_id` 可为 `null`；`question_count` 为 0 时也可返回。
- A5 接管鉴权后按成员关系过滤；当前匿名可访问。

### GET /api/v1/questions
查询参数：`workbench_id`（必填）、`intent`（可选，`场景词/对比词/品牌词/通用词`）、`limit`、`offset`。
响应 200：`{"total": n, "items": [{"question_id","text","intent","created_at"}]}`；按 `created_at asc, id asc` 稳定排序。
错误：未知 workbench 404；intent 非法 422。

### POST /api/v1/questions
body：`{"workbench_id","text","intent"}`（text 非空，intent 限四类）。
响应 201：`{"question_id","text","intent","created_at"}`。
错误：未知 workbench 404；intent/空 text 422；同工作台重复 text 409。

### POST /api/v1/questions/import
body：`{"workbench_id","questions":[{"text","intent"}]}`。
响应 200：`{"created","skipped","total"}`；按 `(workbench_id, text)` 跳过重复，单事务一次提交。
错误：未知 workbench 404；intent 非法 422。

### POST /api/v1/runs
幂等：可带 `Idempotency-Key` 请求头，也可在 body 带 `idempotency_key`；**头优先**。同一 `(workbench_id, key)` 只创建一个 job/run；首次 202，重复提交 200 + 原对象（不重复执行、不重复写快照）。并发冲突由 `uq_job_workbench_idempotency` 兜底后回查。
body：
```json
{
  "workbench_id": "...",
  "corpus_version_id": null,
  "question_ids": null,
  "engines": ["engine_a", "engine_b", "engine_c"],
  "terminals": ["web", "app"],
  "samples": 1,
  "max_attempts": 3,
  "idempotency_key": null
}
```
规则：
- `corpus_version_id` 省略取该工作台最新语料版本；`question_ids` 省略取该工作台全部问题（按 `created_at asc`）。
- `engines` 子集 `engine_a/b/c/v`，省略时默认 `engine_a/b/c`；`terminals` 子集 `web/app`，省略时默认两者；**显式传空数组 `[]` 视为非法 422，不回落默认值**；`samples` 1–10 默认 5；`max_attempts` 1–5 默认 3；重复元素去重保序。
- 未知 workbench/version/question、跨工作台引用、空问题集、无本品、无 chunks → 4xx（404 或 422）且**不创建 job**。
响应 202（重复提交 200）：
```json
{"job_id": "...", "run_id": "...", "status": "pending", "total_samples": 6,
 "completed_samples": 0, "failed_samples": 0, "progress": 0}
```
创建后由进程内执行器异步执行，响应不等待样本跑完。`run_id == job_id`。

### GET /api/v1/runs
查询参数：`workbench_id`（可选）、`status`（可选，五态之一，非法 422）、`limit`、`offset`。
响应 200：`{"total": n, "items": [RunSummary]}`，按 `created_at desc, id desc`。
RunSummary：`{"run_id","job_id","workbench_id","corpus_version_id","status","progress","total_samples","completed_samples","failed_samples","created_at","started_at","finished_at"}`。

### GET /api/v1/runs/{run_id}
响应 200：
```json
{"run_id","job_id","workbench_id","corpus_version_id","status","progress",
 "total_samples","completed_samples","failed_samples","attempts","max_attempts",
 "error_code","error_message","created_at","started_at","finished_at","heartbeat_at",
 "engines","terminals","samples","question_ids"}
```
- A0 skeleton run 无 job：`job_id=null`，`status/progress` 由 `monitoring_runs` 推导，`engines/terminals/samples/question_ids` 由已有快照回填。
- `running` 且心跳超时的 job 先按 STALE 标记 failed（契约 06 §4）再返回。
- 404 仅当 run 不存在。

### POST /api/v1/runs/{run_id}/cancel
响应 200：同 RunDetail；幂等；不存在 404。有 job 时走 job 协作取消（取消后不再新增快照）；A0 无 job 且非终态的 run 直接置 `cancelled`，已终态（succeeded/failed/cancelled）返回当前对象、不产生迁移。

### GET /api/v1/runs/{run_id}/snapshots
查询参数：`engine`、`terminal`、`question_id`（均可选）、`limit`、`offset`。
响应 200：
```json
{"total": n, "items": [{"snapshot_id","question_id","question","engine","terminal",
 "sample_index","answer_excerpt","self_brand_rank","self_brand_cited","created_at"}]}
```
- 排序：`engine, terminal, question_id, sample_index, created_at, id` 稳定升序。
- `answer_excerpt` 最多 200 字；`self_brand_rank/self_brand_cited` 取本品最好 rank，未提及为 `null/false`。
- 404 仅当 run 不存在。

### GET /api/v1/runs/{run_id}/funnel
响应 200：
```json
{"run_id","brand_name","sample_count","candidate_samples","cited_candidate_samples",
 "metrics":{"recall_rate":MetricOut,"citation_conversion_rate":MetricOut}}
```
口径（设计 5.2，本品别名匹配；别名取 `brands.aliases`，空则退回标准名）：
- 候选快照：该快照有 `selected=true` 且片段文本命中本品别名的 `retrieval_traces`。
- 引用快照：该快照有 citation 的 chunk 文本命中本品别名，或本品 `recommendations.cited=true`。
- `recall_rate = 候选快照数 / 成功快照数 * 100`；`citation_conversion_rate = 候选且引用快照数 / 候选快照数 * 100`（分母 0 记 0）。
- 区间：对成功快照 bootstrap 1000 次；conversion 用 `(candidate, cited)` 成对重采样。
- 只读计算，不写 `metric_results`；404 仅当 run 不存在。正常 `POST /runs` 会拒绝无本品工作台；若历史/手工数据存在无本品 run，本端点返回 404 `self brand not found`。

### GET /api/v1/jobs/{job_id}
响应 200：
```json
{"job_id","type","workbench_id","status","progress","total","completed","failed",
 "attempts","max_attempts","error_code","error_message","created_at","started_at",
 "finished_at","heartbeat_at","run_id"}
```
`run_id` 仅 monitor_run 有值（等于 job id）；404 未知。

### POST /api/v1/jobs/{job_id}/cancel
响应 200：同上；幂等，终态返回当前状态；404 未知。

### POST /api/v1/jobs/{job_id}/retry
仅 `failed` 可重试：重置 `failed=0`、`completed=已存在快照数`、清空错误与 `finished_at`，`attempts += 1`，回到 `pending` 并异步执行；已成功快照不重写，`snapshot.id` 不变。
响应 200：job 对象（`status=pending`）。
错误：404 未知；409 非 failed 或 `attempts >= max_attempts`。

> 不实现 `POST /jobs`：monitor_run 统一走 `POST /runs`，避免重复入口（契约 06 §6 同步说明）。

## 3A. A4 已实现端点（诊断 / 写作 / 发稿 / 复测 / 归因）

所有端点前缀 `/api/v1`；A5 前匿名可访问，但服务端必须按 `workbench_id` 过滤。A4 数字均由程序计算；LLM 不生成 KPI。

### GET /api/v1/brand-facts
查询参数：`workbench_id`（必填）、`status`（可选，默认 `active`）、`limit`、`offset`。
响应 200：`{"total": n, "items": [{"fact_id","text","fact_type","source_document_id","source_chunk_id","created_at"}]}`，按 `created_at asc, id asc`。
错误：未知 workbench 404；非法 status 422。

### POST /api/v1/brand-facts/import
body 两种形态：
1. `{"workbench_id": "...", "source": "owned_documents"}`：取该工作台最新语料版本中 `source_type=owned` 的每个 chunk 至少生成 1 条事实，按 `(workbench_id, source_chunk_id, text)` 幂等跳过。`fact_type` 规则：文本含“收费/价格/定价/免费/元”→ price；含“案例/客户/课题组使用”→ case；含“FAQ/常见问题/怎么/如何”→ faq；含“政策/退款/隐私/条款”→ policy；否则 product。
2. `{"workbench_id": "...", "items": [{"text","fact_type","source_chunk_id": null}]}`：手工补录；text 非空，fact_type 限五类。
响应 200：`{"created","skipped","total"}`；单事务。
错误：未知 workbench 404；无 owned chunks 422；非法 fact_type/空 text 422。

### POST /api/v1/diagnoses
body：`{"workbench_id","baseline_run_id": null,"current_run_id": null}`。
- `current_run_id` 缺省取该工作台最新 succeeded run；`baseline_run_id` 缺省取 current 之前最近的 succeeded run（可空）。
- run 必须属于该工作台且 succeeded，否则 404/422 且不落库。
- 诊断输入只读 `compute_run_funnel` 的程序聚合结果与快照的 answer/recommendations/citations；禁止读取 `retrieval_traces`。
响应 201：
```json
{
  "diagnosis_id": "...",
  "workbench_id": "...",
  "baseline_run_id": "...",
  "current_run_id": "...",
  "weakest_stage": "recall|conversion|rank|engine|unknown",
  "conclusion": "...",
  "status": "open",
  "created_at": "...",
  "suggestions": [{
    "suggestion_id": "...",
    "question_id": "...",
    "question": "...",
    "gap_type": "content_missing|source_gap|competitor_pressure|engine_gap|technical",
    "execution_mode": "platform|need_info|outsource",
    "action": "...",
    "rationale": "...",
    "expected_gain": null,
    "status": "open",
    "evidence": [{
      "snapshot_id": "...", "chunk_id": "...", "brand_name": "...",
      "rank": 1, "quote": "...",
      "evidence_type": "self_absent|self_recalled_not_cited|competitor_cited|rank_gap"
    }]
  }]
}
```
- 每条建议至少 1 条 evidence，且 `chunk_id/quote` 来自该快照 citation；无证据跳过，不生成空证据建议。
- 建议最多 8 条；`expected_gain` 第一版为 `null`，rationale 注明“暂无历史效果数据”。
- `weakest_stage` 规则见任务卡 §5（recall<60 → recall；conversion<50 → conversion；mention≥50 且 top1<50 → rank；跨引擎 visibility 差≥30 → engine；否则 unknown）。

### GET /api/v1/diagnoses/{diagnosis_id}
响应 200：同上；404 未知。

### GET /api/v1/diagnoses
查询参数：`workbench_id`（必填）、`limit`、`offset`。
响应 200：`{"total": n, "items": [{"diagnosis_id","weakest_stage","current_run_id","created_at"}]}`，按 `created_at desc, id desc`。

### PATCH /api/v1/diagnoses/{diagnosis_id}/suggestions/{suggestion_id}
body：`{"status": "open|adopted|done|ignored"}`。
响应 200：SuggestionOut；404 诊断/建议不存在或不属于该诊断；非法 status 422；诊断 archived 时 409。

### POST /api/v1/drafts
body：`{"workbench_id","question_id","diagnosis_id": null,"draft_type": "hosted_page|third_party_article|page_rewrite"}`。
- 要求该工作台至少 1 条 active fact、问题属于该工作台（否则 404/422，且不落库）。
- 调用契约 05 的 `LLMProvider.chat(response_schema=...)`；生成结构 `{title, sections:[{heading, sentences:[{text, fact_ids:[]}]}]}`；解析失败最多重试 2 次，仍失败 502/422，不落半成品。
- 逐句核验后落 `drafts` + `draft_claims`；响应 201 `DraftOut`。
DraftOut：
```json
{"draft_id","workbench_id","question_id","diagnosis_id","draft_type","title",
 "body_markdown","status","model","usage","created_at","updated_at",
 "claims":[{"position","sentence","fact_id","verdict","note"}]}
```
`status=draft|verified|rejected|approved|published`；`model=mock-geo-1` 时为可识别 Mock。

### GET /api/v1/drafts/{draft_id}
响应 200：DraftOut；404。

### GET /api/v1/drafts
查询参数：`workbench_id`（必填）、`status`（可选）、`limit`、`offset`。
响应 200：`{"total", "items":[DraftOut]}`，按 `created_at desc, id desc`。

### PATCH /api/v1/drafts/{draft_id}
body：`{"title": null, "body_markdown": null}`（至少一项）。
更新后自动重核验，状态重置为 `draft/verified/rejected`；响应 200 DraftOut；404；已发布草稿 409 `published draft is immutable`。

### POST /api/v1/drafts/{draft_id}/verify
重新核验；响应 200 DraftOut；claims 全部 supported 时 `status=verified`，否则 `rejected`；404；已发布草稿 409 `published draft is immutable`。

### POST /api/v1/drafts/{draft_id}/rewrite
body：`{"instruction": "..."}`；仅对 unsupported/forbidden 句子调用 LLM 重写，随后重核验；响应 200 DraftOut；404；无问题句时 409；已发布草稿 409 `published draft is immutable`。

### POST /api/v1/publications
body：`{"workbench_id","draft_id","channel":"hosted_site|zhihu|36kr|sspai|campus_bbs"}`。
- 草稿必须 `status ∈ {verified, published}` 且 claims 无 unsupported/forbidden，否则 409 `draft verification failed`，不写 publications/corpus。已发布草稿可继续发布到其他渠道。
- 事务内：新建 `corpus_versions`（parent=当前最新，reason 含 publication id）→ 复制旧版本 documents/chunks（新 id）→ 写发布 document + chunks（`hosted_site` 为 `source_type=owned, authority=0.80`，其他渠道 `third_party, authority=0.65`；`published_at=now`；url=`https://sandbox.geo.local/p/{publication_id}`）→ publication `published`。
- 重复 `(draft_id, channel)` 返回 200 原记录，不新建版本。
响应 201（重复 200）：
```json
{"publication_id","workbench_id","draft_id","channel","status",
 "corpus_version_id","document_id","url","retest_run_id","created_at","published_at"}
```
错误：未知 draft/workbench 404；未核验 409；非法 channel 422。

### GET /api/v1/publications/{publication_id}
响应 200：PublicationOut；404。

### GET /api/v1/publications
查询参数：`workbench_id`（必填）、`draft_id`（可选）、`limit`、`offset`。
响应 200：`{"total","items":[PublicationOut]}`，按 `created_at desc, id desc`。

### POST /api/v1/publications/{publication_id}/retest
仅 `published` 可复测；否则 409。
- 用发布版本对“草稿对应问题 + 原 run 的 engines/terminals + samples=1”创建 monitor run，复用 A2 job 执行器。
- 幂等键固定 `publication-retest-{publication_id}`；已有 retest 返回 200 同一 run，否则 202。
响应 202/200：`{"job_id","run_id","corpus_version_id"}`；404 未知 publication。

### GET /api/v1/publications/{publication_id}/comparison
仅当 retest run 已 succeeded 且 baseline run (publication 草稿引用的原 run，或最近一次发布前 succeeded run) 存在；否则 409。
响应 200：
```json
{"baseline_run_id","retest_run_id","brand_name",
 "before": {"visibility_score": MetricOut, "...": "..."},
 "after": {"visibility_score": MetricOut, "...": "..."},
 "delta": {"visibility_score": {"value","ci_low","ci_high","significant"}, "...": "..."},
 "sample_count_before","sample_count_after"}
```
`delta = after - before`；CI 为独立 bootstrap（固定种子）；`significant = ci_low>0 or ci_high<0`；数字必须能由两次 run 的快照重算。

### GET /api/v1/attribution?run_id=
统计该 run 成功快照的 citations 中，`document_id` 命中 `publications.document_id` 的聚合：
```json
{"run_id","total_citations","attributed_citations",
 "items":[{"publication_id","draft_id","channel","question_id","question",
           "citation_count","snapshot_count","quote"}]}
```
未命中返回空 items 和 0；未知 run 404；不 500。

### POST /api/v1/hosted-sites/{workbench_id}/build
A4-exec：取该工作台 `channel=hosted_site` 且草稿 `status=published` 的发布，生成静态目录 `data/hosted_sites/{workbench_id}/`：`index.html`、每页 `<slug>.html`、`sitemap.xml`、`robots.txt`；每页含 title、正文、JSON-LD（Article/FAQPage，字段来自草稿/事实）；不伪造未发布页面。
响应 200：`{"workbench_id","built_at","page_count","files":[...],"missing":[...]}`。

### GET /api/v1/hosted-sites/{workbench_id}
未构建返回 200 空状态；已构建返回页面清单、构建时间、文件数与缺失项。

### GET /api/v1/hosted-sites/{workbench_id}/export
zip 下载；文件名带时间；不含密钥；未构建 404。

### GET /api/v1/diagnoses/{diagnosis_id}/retrofit-package
zip 包含 `work-order.md`（按建议列文件/改动/执行方式）、`suggestions.json`（证据快照/chunk 引用）、`draft-*.md`（若有 adopted 草稿）；无内容 404。

## 3B. A5 鉴权与审计（服务端强制）

### 通用规则
- 认证方式：HttpOnly cookie `geo_session`。服务端以 cookie 原值的 SHA-256 查 `auth_sessions`，同时校验 `expires_at > now`、`revoked_at IS NULL`、`users.is_active=true`。
- 公开端点仅：`GET /api/v1/health`、`POST /api/v1/auth/login`、`/docs`、`/openapi.json`。其余 `/api/v1/**` 未登录一律 401 `authentication required`。
- 工作台参数/资源与权限：显式 `workbench_id` 属于已知工作台但非成员 → 403；按资源 id 访问不属于可访问工作台的 run/snapshot/draft/publication/diagnosis/fact → 404（不泄露存在性）；成员角色缺少权限 → 403；不存在 → 404。
- 所有非 GET 请求、登录成功/失败、登出写 `audit_logs`；401/403 记 `result=denied`，业务错误记 `error`。审计不含密码/token/cookie/密钥。
- 权限集合与角色矩阵按 A5 任务卡 §4：system_admin 全通过；admin/operator/agency 可读写监测、诊断、草稿与发布；editor 只可读 + 草稿；executive 只读。
- 既有 A0-A4 测试由 `conftest.py` 默认登录系统管理员，仍须保留显式 401 用例。

### POST /api/v1/auth/login
公开。body：`{"email":"...","password":"..."}`。
- 成功 200：`{"user":{"user_id","email","display_name","is_system_admin","memberships":[{"workbench_id","name","role"}]}}`；设置 `Set-Cookie: geo_session=<opaque>; HttpOnly; SameSite=Lax; Path=/; Max-Age=604800`（本地 http 不加 Secure）。更新 `last_login_at`，写审计 `auth.login` success。
- 失败统一 401 `{"detail":"invalid email or password"}`（邮箱不存在、密码错、`is_active=false` 同文案）；写审计 `auth.login` denied，不记录密码。
- 同一 email+IP 1 分钟内连续失败 ≥5 次 → 429 `{"detail":"too many login attempts"}`；成功登录清零计数（内存限流即可）。
- token 32B `secrets.token_urlsafe`，库中仅存 SHA-256 hex；7 天过期。

### POST /api/v1/auth/logout
幂等。撤销当前 `geo_session` 对应会话（若有），清 cookie；无论是否已登录均 200 `{"ok":true}`；写审计 `auth.logout`。

### GET /api/v1/me
未登录/过期/已撤销/停用 → 401 `authentication required`；成功 200 返回与登录响应相同的 `user`。无 cookie 时不查库返回 401。

### GET /api/v1/admin/audit
系统管理员可查全量；工作台 `admin` 只能查本工作台且看不到 `workbench_id IS NULL` 的系统操作。
- 查询：`workbench_id`（非系统管理员必填，否则 403）、`actor_user_id`、`action`（精确匹配）、`limit`（默认 20，最大 100）、`offset`。
- 系统管理员传 `workbench_id` 时按该工作台过滤；不传则全量。
- 200：`{"total":n,"items":[{"audit_id","workbench_id","actor_user_id","actor_email","action","object_type","object_id","result","detail","ip","created_at"}]}`，按 `created_at desc, id desc` 稳定排序。
- 已知工作台非成员 403，未知工作台 404；`actor_email` 可为 null（登录失败未识别用户）。

### GET /api/v1/workbenches（A5 更新）
只返回当前用户成员工作台；系统管理员返回全部。排序与字段不变（`created_at asc, id asc`），额外返回 `role`：成员角色，系统管理员为 `"system_admin"`。未登录 401。

### /admin/roles
A5 不提供角色管理写端点；角色由 `server/scripts/seed/seed_users.py` 幂等维护。后续波次如需增删，必须先补契约。

## 3C. A7 GEO Agent（服务端强制）

设计锚点：设计文档 §8（规划-执行-观察-反思、工具清单、记忆、约束）与 §9.5。
本波不引入新的业务真相源：所有工具都调用 A2/A4 既有服务；Agent 不手写 KPI、不承诺排名、工具失败如实上报。

### 会话与步骤模型
- 会话状态：`running`（执行中）/ `waiting_confirmation`（等待确认）/ `completed` / `failed` / `cancelled`。
- 步骤状态：`success` / `denied` / `error` / `waiting_confirmation` / `skipped` / `cancelled`。
- 会话只对发起用户或系统管理员可见/可继续；其他成员按 id 访问 → 404；显式 `workbench_id` 非成员 → 403。
- 工具逐项校验权限；权限不足的步骤 `denied`，会话 `failed`，后续步骤 `skipped`，不产生该工具的业务写入。
- `requires_confirmation=true` 的工具先落一条 `waiting_confirmation` 步骤并暂停；用户 `approve` 后才真正执行，`reject` 后该步骤 `cancelled`、会话 `cancelled`。
- 每一步执行（含确认后的执行）写审计 `agent.tool.<tool>`，`object_type=agent_session`、`object_id=<session_id>`；失败/拒绝不写业务数据。
- 复测/监测为异步 job：会话不阻塞等待；工具如实返回 `status=pending`，对比步骤在未完成时返回 `available=false`，由用户稍后重开会话查询。

### 工具清单（冻结名称）
| tool | 作用 | 权限 | 确认 | 调用服务 |
|---|---|---|---|---|
| load_memory | 读取工作台记忆 | read | 否 | agent_memories |
| observe_monitoring | 读取最新 succeeded run 指标与漏斗 | read | 否 | metrics |
| start_monitor_run | 发起监测 | monitor_write | 是 | create_monitor_job |
| run_diagnosis | 生成诊断与建议 | diagnosis_write | 否 | diagnosis.create_diagnosis |
| retrieve_brand_facts | 读取 active 品牌事实 | read | 否 | facts.list_facts |
| create_draft | 生成并核验草稿 | draft_write | 否 | drafts.create_draft |
| verify_draft | 重新核验指定草稿 | draft_write | 否 | drafts.verify_draft |
| recommend_channels | 按问题意图给出渠道组合（无数字承诺） | read | 否 | 本地规则 |
| publish_draft | 发布到指定渠道 | publish | 是 | publications.create_publication |
| start_retest | 对发布发起复测 | publish | 是 | publications.retest_publication |
| compare_retest | 读取复测对比 | read | 否 | publications.build_comparison |
| query_effect_library | 读取建议效果库 | read | 否 | agent_memories(experience) |

### 规划规则（确定性，不依赖 LLM）
请求可显式传 `intent`；`auto`（默认）按 goal 关键词解析：`复测/对比/实验` → retest；`发布/发稿` → publish；`写/稿/内容/页面` → write；`诊断/问题/原因` → diagnose；否则 full。
- diagnose：load_memory → observe_monitoring → run_diagnosis
- write：load_memory → observe_monitoring → run_diagnosis → query_effect_library → retrieve_brand_facts → create_draft → recommend_channels
- publish：无 `draft_id` 时先走到 create_draft，再 verify_draft → recommend_channels → publish_draft；有 `draft_id` 时 load_memory → verify_draft → recommend_channels → publish_draft
- retest：需要 `publication_id`；load_memory → start_retest → compare_retest
- full：load_memory → observe_monitoring → run_diagnosis → query_effect_library → retrieve_brand_facts → create_draft → recommend_channels → publish_draft（确认）→ start_retest（确认）→ compare_retest
观察与调整：
- `observe_monitoring` 找不到 succeeded run 时，计划调整为在 observe 后插入 `start_monitor_run`（确认），其余步骤标 `skipped`；用户确认后提交 job 并结束会话，summary 说明“监测已提交、完成后重新发起”。
- `run_diagnosis` 产出建议时，取首条建议的 `question_id` 作为后续草稿问题；否则取该工作台最早问题。
- 无 active 品牌事实时 `create_draft` 如实失败（提示先导入事实），不自动造事实。
- 目标渠道：请求 `channel`，缺省 `hosted_site`；`hosted_site` 用 `draft_type=hosted_page`，其他渠道用 `third_party_article`。

### AgentSessionOut
```json
{"session_id","workbench_id","goal","intent","status","summary","pending_step_id",
 "created_at","updated_at","completed_at",
 "plan":[{"seq","tool","title","requires_confirmation"}],
 "steps":[{"step_id","seq","tool","title","status","requires_confirmation",
           "input","output","observation","decision","created_at","finished_at"}]}
```
`output` 为工具返回的裁剪摘要；`plan` 为实际计划（含调整后的 skipped 步骤），便于回放。

### POST /api/v1/agent/sessions
body：`{"workbench_id","goal","intent":"auto|full|diagnose|write|publish|retest","question_id":null,"draft_id":null,"publication_id":null,"channel":null}`。
- `goal` 1–2000 字；`channel` 限五渠道；`intent` 非法/缺 `publication_id` 的 retest/跨工作台 question/draft/publication → 422/404，且不落库。
- 创建会话后立即执行读步骤与草稿步骤，直到首个确认点或结束；响应 201 返回完整会话（含步骤）。
- 权限不足的显式工作台 → 403；未知工作台 → 404。

### GET /api/v1/agent/sessions
查询：`workbench_id`（必填）、`status`（可选，五态之一，非法 422）、`limit`、`offset`。
响应 200：`{"total","items":[{"session_id","workbench_id","goal","intent","status","summary","created_at","updated_at"}]}`，按 `created_at desc, id desc`；非系统管理员只看自己发起的会话。

### GET /api/v1/agent/sessions/{session_id}
完整回放（同 AgentSessionOut）；404 未知/跨工作台/非发起人且非系统管理员。

### POST /api/v1/agent/sessions/{session_id}/messages
body：`{"decision":"approve|reject","note":null}`。
- 仅 `waiting_confirmation` 可调用，否则 409 `session is not waiting for confirmation`。
- `approve`：执行 pending 步骤并继续后续计划，直到下一个确认点或结束；响应 200 更新后的会话。
- `reject`：pending 步骤 `cancelled`、后续 `skipped`、会话 `cancelled`；不产生业务写入；响应 200。
- 404 未知/跨工作台/非发起人；403 会话所属工作台已无访问权（成员被移除时按 404 处理，显式工作台按 403）。

### 记忆
- 会话开始读取 `load_memory`（品牌/运营/经验各最近 5 条摘要）。
- 会话成功结束时写运营记忆（最近 run 指标、诊断最弱关卡）与品牌记忆（事实数/类型分布）；只有 `compare_retest` 拿到真实 delta 时才写经验记忆。
- 记忆内容只能来自步骤 output；禁止手写数字。

## 3D. A1 / A1-1 / A11 自动归类、类目排行榜与真实引擎采集

设计锚点：设计文档 §4.6（真实引擎双端采集）、§6.10（主动搜索与自动归类、类目排行榜）、§14.3（A1 / A1-1 / A11）与附录 C（行业分类体系）。

### POST /api/v1/corpus/classify
用途：A1 自动归类。输入演示站（或工作台）网址与可选人工修正覆盖项，从站点语料文档抽取产品画像、行业一级/二级类目（严格限定在附录 C 类目树内）、竞品清单（直接竞品/间接竞品/替代方案）与按意图分组的候选问题集；每项归类带原文依据（`evidence`）与置信度，支持人工修改（`overrides`）。
body：
```json
{
  "url": "https://demo.local/xieyantai/",
  "workbench_id": null,
  "overrides": {
    "brand_name": null,
    "primary_category": null,
    "secondary_category": null,
    "target_users": null,
    "competitors": null,
    "questions": null
  }
}
```
响应 200：`SiteClassificationOut`
- `url`、`workbench_id`、`profile`（`brand_name`、`aliases`、`product_type`、`target_users`、`core_features`、`selling_points`）、`category`（`primary`、`secondary`、`confidence`、`is_regulated`、`evidence:[{document_url,title,quote}]`）、`competitors:[{brand_name,relation,url,authority,evidence_quote}]`、`question_groups:{场景词:[...],对比词:[...],品牌词:[...],通用词:[...]}`、`total_questions`、`editable_fields`、`modified`。
- 错误：空 url 或无法识别协议 422；显式 `workbench_id` 非成员 403、未知 404；`overrides` 中一级/二级类目不在附录 C 分类体系内 422。

### GET /api/v1/categories/leaderboard
用途：A1-1 类目入口与同类网站可见度排行榜。输入类目或关键词（缺省 `软件与工具 > 项目协作`），基于该工作台最新 succeeded 监测 run（或指定 `run_id`）的真实快照聚合类目内各站点/品牌的 AI 可见度得分、提及率、首位率、TOP3 率、平均排名、被引用次数与代表引用来源，支持选中任意站点进入诊断。
查询参数：`category`（可选，默认 `软件与工具 > 项目协作`）、`workbench_id`（可选）、`run_id`（可选）。
响应 200：`CategoryLeaderboardOut`
- `category`、`primary_category`、`secondary_category`、`workbench_id`、`run_id`、`sample_count`、`question_count`、`items:[{rank,brand_name,site_url,is_self,relation,visibility_score,mention_rate,top1_rate,top3_rate,avg_rank,cited_count,top_source_types:[...],diagnosis_entry}]`。
- 所有得分按设计 §5.1 公式从 `run_id` 的真实快照计算，绝不硬编码。

### POST /api/v1/runs/manual-import
用途：A11 真实引擎人工导入（网页端与 APP 端）。将人工采集的真实引擎回答文本和引用链接归一化为契约 03 快照并落库（创建 `monitoring_runs` + `snapshots` + `recommendations` + `citations` + `metric_results`），检索轨迹 `trace` 为空（真实引擎不暴露内部检索轨迹）。
body：
```json
{
  "workbench_id": "...",
  "question_id": "...",
  "engine": "engine_a",
  "terminal": "web",
  "provider_name": "zhipu-glm-web",
  "answer": "...",
  "citations": [{"url": "https://demo.local/xieyantai/", "title": "...", "quote": "..."}]
}
```
响应 201：`{"run_id","snapshot_id","engine","terminal","engine_model","recommendations":[...],"metrics":{...}}`。
错误：未知 workbench/question 404；非成员 403；缺 `monitor_write` 权限 403；空 answer 422。

## 3E. V2 平台认知镜像、竞品信源缺口、AI 幻觉纠偏与算法漂移监测

设计约束：严格遵守 P1（指标与统计由程序计算，不手写/不让 LLM 编数字）、P2（每条告警/缺口追溯到真实 `snapshot_id`/`chunk_id`/`fact_id`）、P3（严禁读取 `retrieval_traces`）。

### GET /api/v1/intelligence/source-profile
用途：平台认知镜像与信源权重画像。仅从指定/最新 succeeded run 的 `citations` 与关联 `documents`/`chunks` 统计各引擎（`engine_a/b/c/v`）偏好的信源类型占比、Top 引用域名、平均权威度、平均新鲜度（天）与平均结构分，并推导每个引擎对应的发稿渠道与格式策略。
查询参数：`workbench_id`（必填）、`run_id`（可选，默认最新 succeeded run）。
响应 200：`SourceProfileOut`（`workbench_id`、`run_id`、`sample_count`、`total_citations`、`engines:[...]`、`domains:[...]`）。

### POST /api/v1/intelligence/citation-gaps
用途：引用链剥离 + 竞品信源缺口分析。读取指定 run（不触碰 `retrieval_traces`）中本品未排第 1 的问题，剥离排名前 3 竞品的真实引用正文（`citations` → `chunk.text`），对照本品 `active` `brand_facts`，调用 `LLMProvider.chat(response_schema=...)` 拆解“竞品被引用优势维度”和“我方内容缺口清单（区分 `need_brand_fact` 缺失事实 vs `actionable_by_platform` 平台可补写）”。
body：`{"workbench_id":"...","run_id":null,"question_id":null}`。
响应 200：`CitationGapReportOut`。

### POST /api/v1/intelligence/hallucinations/scan
用途：Brand Facts（Ground Truth）vs AI 回答两阶段幻觉/过时事实扫描。切分 `snapshots.answer` 中提及本品的句子，检测数值冲突、否定/极性反转、过时年份与负面风评，并与最相关 `BrandFact` 核对后落库 `hallucination_alerts`（幂等去重）。
body：`{"workbench_id":"...","run_id":null}`。
响应 200：`HallucinationScanOut`（`run_id`、`scanned_snapshots`、`created`、`existing`、`items:[...]`）。

### GET /api/v1/intelligence/hallucinations
查询参数：`workbench_id`（必填）、`status`（可选 `open|drafting|resolved|dismissed`）、`limit`、`offset`。
响应 200：`HallucinationListOut`。

### PATCH /api/v1/intelligence/hallucinations/{alert_id}
body：`{"status":"open|drafting|resolved|dismissed"}`。
响应 200：`HallucinationAlertOut`；跨工作台 404；缺 `diagnosis_write` 权限 403。

### POST /api/v1/intelligence/hallucinations/{alert_id}/correct-draft
用途：针对指定幻觉告警一键生成“辟谣/事实更新澄清草稿”，关联 `correction_draft_id` 并将告警置为 `drafting`。
body：`{"channel":"hosted_site"}`。
响应 201：`HallucinationCorrectionOut`（`alert` + `draft`）。

### POST /api/v1/intelligence/drift/check
用途：算法漂移自动检测。对比 `baseline_run_id` 与 `current_run_id`（缺省取最近两次 succeeded run）各引擎的 `visibility_score` 波动与引用域名分布 L1 漂移百分比，判定 `normal | warning | critical` 并落库 `drift_checks`。
body：`{"workbench_id":"...","baseline_run_id":null,"current_run_id":null}`。
响应 201：`DriftCheckOut`。

### GET /api/v1/intelligence/drift
查询参数：`workbench_id`（必填）、`limit`、`offset`。
响应 200：`DriftCheckListOut`。

### GET /api/v1/intelligence/effect-library
用途：建议效果库（真实沉淀）。聚合已完成复测对比的 `publications` 与 `agent_memories(experience)`，只返回有真实对照数据的优化效果，不返回无出处数字。
查询参数：`workbench_id`（必填）。
响应 200：`EffectLibraryOut`。

## 3F. V2 深度闭环：信源画像联动 + 批量纠偏发布 + Benchmark 自动漂移巡检

### PATCH /api/v1/questions/{question_id}/benchmark
用途：切换监控问题是否加入“核心 Benchmark 固定巡检题库”。`QuestionOut` 同步新增 `is_benchmark` 布尔字段。
body：`{"is_benchmark": true}`。
响应 200：`QuestionOut`；跨工作台 404；缺 `questions_write` 权限 403；记审计日志 `question.benchmark`。

### POST /api/v1/drafts 与 Agent 闭环联动（行为升级）
- `POST /api/v1/drafts` 与 Agent 工具（`recommend_channels`、`create_draft`、`publish_draft`）在工作台存在最近成功监测数据时，自动结合 `build_source_profile`（主选文本结构特征 `preferred_format` 与高权重渠道）及 `analyze_citation_gaps`（缺失事实维度 `gap_dimensions`）生成针对性草稿；
- 若创建 Agent 会话时未显式指定 `channel`（即 `channel` 为 `null`），`recommend_channels` 与 `publish_draft` 自动采用平台认知镜像推荐的最高权重渠道；若调用方显式指定 `channel`（如 `"hosted_site"`），保持显式渠道不变。

### POST /api/v1/intelligence/hallucinations/{alert_id}/publish-correction
用途：针对幻觉告警生成/复用带最新年月时间戳标题（如 `2026年11月最新官方澄清`）与优先事实绑定的循证澄清稿，并批量发布至该平台高权威可投递 Top 2–3 渠道（基于 `build_source_profile` 排序且剔除竞品官网等非可投递渠道），将告警置为 `resolved`。
body：`{"channels": null, "top_n": 3, "regenerate": false}`（`top_n` 范围 2–3；未传 `channels` 时自动取 Top `top_n` 高权威可投递渠道）。
响应 201：`HallucinationPublishCorrectionOut`（`alert` + `draft` + `recommended_channels` + `publications`）；跨工作台 404；缺 `publish` 权限 403；记审计日志 `hallucination.publish_correction`。

### GET /api/v1/intelligence/drift/schedule
查询参数：`workbench_id`（必填）。
响应 200：`DriftScheduleOut`（未配置过时返回默认未启用的计划配置对象）。需 `read` 权限，跨工作台 403/404。

### PUT /api/v1/intelligence/drift/schedule
用途：创建或更新工作台的 Benchmark 核心题库定时自动漂移巡检计划。
body：`{"workbench_id":"...","enabled":true,"interval_hours":24,"engines":["engine_a","engine_b"],"terminals":["web"],"samples":2}`。
响应 200：`DriftScheduleOut`；需 `monitor_write` 权限；记审计日志 `drift.schedule.update`。

### POST /api/v1/intelligence/drift/benchmark-run
用途：立即按当前工作台 `is_benchmark=true` 核心题库（若尚未勾选则回退最近最多 10 条问题）跑一轮同步/后台监测，并对上一条成功 run 自动执行 `run_drift_check` 落库 `DriftCheck`、更新调度状态。
body：`{"workbench_id":"...","engines":null,"terminals":null,"samples":null}`。
响应 201：`BenchmarkRunOut`（`run_id`, `question_count`, `used_benchmark_only`, `drift_check`, `schedule`）；需 `monitor_write` 权限；记审计日志 `drift.benchmark_run`。

## 3G. 实战工作台创建、真实网页抓取入库与 LLM 事实提炼

### POST /api/v1/workbenches
用途：创建真实品牌优化项目（工作台），写入本品实体、竞品实体与创建者管理员成员关系，并可选基于 `site_url`（真实公网抓取）或 `site_content`（手工粘贴正文）自动完成首批语料入库、品牌事实提取与初始问题集生成。
body：`{"name":"...","self_brand":"...","self_aliases":[],"competitors":[{"name":"...","aliases":[]}],"site_url":null,"site_content":null,"questions":[],"auto_bootstrap":true}`。
响应 201：`WorkbenchOut`；同名工作台 409；缺少工作台管理权限（如 `editor` / `executive`）403；未登录 401；记审计日志 `workbench.create`。

### POST /api/v1/corpus/ingest-urls
用途：抓取指定 HTTP/HTTPS 网页（含 SSRF 校验，拒绝环回与内网私有 IP）或读取用户直填正文 `content`，清洗正文与标题切分片段生成向量并追加创建新的不可变 `CorpusVersion`（继承上一版本已有文档，不修改历史版本）。
body：`{"workbench_id":"...","version_name":null,"reason":null,"items":[{"url":"https://...","source_type":"owned","authority":0.85,"title":null,"content":null}]}`。
响应 201：`CorpusUrlIngestOut`（`workbench_id`, `version_id`, `version_name`, `documents_added`, `chunks_created`, `documents`）；非法或内网 URL 422；需 `questions_write` / `diagnosis_write` 权限（`admin` / `operator` / `agency`）；记审计日志 `corpus.ingest_urls`。

### POST /api/v1/brand-facts/extract-llm
用途：调用已配置的大模型（如 DeepSeek）从当前工作台最新语料版本的 `source_type=owned` 文档片段中精准提炼结构化 `BrandFact` 并按 `(workbench_id, source_chunk_id, text)` 幂等落库（保留真实出处 ID）。
body：`{"workbench_id":"...","max_chunks":8}`。
响应 200：`BrandFactLlmExtractOut`（`created`, `skipped`, `total`, `model`）；缺 `diagnosis_write` 权限 403；记审计日志 `brand_fact.extract_llm`。

## 4. 后续端点分组（冻结命名，不冻结全部字段）

| 分组 | 端点 | 负责波次 |
|---|---|---|
| 认证 | `POST /auth/login`、`POST /auth/logout`、`GET /me`（A5 已实现） | A5 |
| 工作台 | `GET /workbenches`（A5 已实现成员过滤）、`POST /workbenches`、`GET /workbenches/{id}` | A5 |
| 语料 | `GET/POST /corpus/versions`、`POST /corpus/versions/{id}/publish`、`POST /corpus/ingest` | A1 |
| 问题集 | `GET/POST /questions`、`POST /questions/import`（A2 已实现） | A2 |
| 监测 | `POST /runs`、`GET /runs`、`GET /runs/{id}`、`POST /runs/{id}/cancel`、`GET /runs/{id}/funnel`（A2 已实现） | A2 |
| Job | `GET /jobs/{id}`、`POST /jobs/{id}/cancel`、`POST /jobs/{id}/retry`（A2 已实现；不提供 `POST /jobs`） | A2 |
| 快照 / AI 视角 | `GET /snapshots/{id}`、`GET /runs/{id}/snapshots`（A2 已实现） | A2/A3 |
| 诊断 | `POST /diagnoses`、`GET /diagnoses/{id}` | A4 |
| 写作 | `POST /drafts`、`POST /drafts/{id}/verify`、`POST /drafts/{id}/rewrite` | A4 |
| 发稿 | `POST /publications`、`GET /publications/{id}` | A4 |
| 归因 | `GET /attribution?run_id=` | A4（A2 未实现） |
| Agent | `POST /agent/sessions`、`GET /agent/sessions`、`GET /agent/sessions/{id}`、`POST /agent/sessions/{id}/messages`（确认/拒绝）（A7 已实现） | A7 |
| 管理 | `GET /admin/audit`（A5 已实现）、`GET/POST /admin/roles`（后续） | A5 |

## 5. 契约测试要求

- A6 必须对每个已实现端点做：正常路径、404、跨工作台 403、无权限 401。
- A6 必须校验 `03-snapshot.schema.json`；快照的规范化子表与 JSON 不一致即失败。
- 任何新增/修改端点，先更新本文件；未更新视为契约破坏。