# A4 任务卡：诊断 / 循证写作 / 发稿复测 / 归因

> 波次拆分：A4-core（诊断 + 品牌事实 + 写作核验 + 发布复测 + 归因）先做；A4-exec（托管站 / 改造包 / 渠道）紧随其后。两份都必须遵守本卡与六份契约。
> 先改契约再改代码；任何数字必须由程序计算并可回溯到 run/snapshot/chunk。禁止让 LLM 生成 KPI。

## 0. 角色与目标

你是 A4 owner。目标：在 A2 的真实监测数据之上打通：

> 监测 run → 诊断最弱一关（建议带快照/片段证据）→ 用品牌事实写稿 → 逐句核验、无依据阻止发布 → 发布到新语料版本 → 复测 → 前后对比 + 显著性 → 归因到发布稿件。

第一版验收对应设计 §14.3 的 A6/A7/A8/A8-1/A9/A10（界面部分由 A3-followup 接）。

## 1. 先读

1. `GEO平台系统设计文档.md` §6.3–6.6、§6.11、§7.1/7.3/7.4、§9.4、§14.1–14.3。
2. 六份契约，重点 01 DB、02 OpenAPI、05 LLM、06 Job。
3. A2 实现：`server/app/services/monitoring.py`、`metrics.py`、`jobs.py`、`api/runs.py`；A1 语料：`services/corpus/**`。
4. `server/scripts/run_monitoring.py`、`server/tests/test_monitoring.py`。
5. A3 任务卡（前端依赖，不必改前端）。

## 2. 事实与约束（不可违反）

- **隔离**：诊断/写作输入只能读快照的 answer、recommendations、citations 与文档/片段正文；**不得**把 retrieval_traces 或引擎内部权重传入诊断/写作。诊断可以读取 A2 已计算好的漏斗比率（程序聚合结果），但不得自行遍历 trace 行，也不得把候选片段得分写进建议/LLM 输入。AI 视角页面可以展示 trace。
- **证据**：每条建议至少 1 条证据，指向 `snapshot_id` + `chunk_id` + quote；没有证据的建议不输出。
- **事实句**：草稿每个事实句必须有 `brand_facts` 依据；无依据/禁用词 → 核验失败 → 发布 409，不写新语料版本。
- **数字**：最弱关卡、前后对比、显著性、归因计数全部由程序计算；LLM 只写文字/结构化草稿，不产生指标。预估收益没有历史效果库时写 `null`/“暂无历史数据”，不得编造。
- **语料不可变**：发布必须新建 `corpus_versions` 行（parent 指向旧版本），旧文档/快照不改；新版本复制旧文档+片段以保持检索完整，再追加发布文档。
- **Mock 可识别**：无真实 LLM 密钥时用 `MockLLMProvider`，草稿/数据库保存 `model=mock-geo-1`；不得冒充实测模型。
- 不删除历史数据、不清理 QA 数据、不提交 git、不改 `.env`/密钥。
- 跨工作台仍按 A5 前匿名可访问，但所有查询必须带 workbench 过滤；A5 会加 401/403。

## 3. 文件所有权

可改/建：
- `server/app/models.py`、`schemas.py`、`api/**`、`services/**`（新增 A4 模块）
- `server/migrations/versions/0003_a4_optimization.py`
- `server/scripts/seed/seed_brand_facts.py`（演示事实入库，可选）
- `server/scripts/run_optimization.py`（端到端演示脚本）
- `server/tests/test_optimization.py`（A4 自测）
- `README.md` A4 段落
- 主控会先更新 `docs/contracts/01/02/05`；你只读，如发现必须变更先报告，不直接改契约。

不要改：`server/tests/` 下 A6/A2/A1 既有测试、`geo-prototype/**`（A3-followup 做）、迁移 0001/0002。

## 4. 契约增量（主控在派发前落盘；以此为准）

### 4.1 DB（迁移 0003）

- `brand_facts`：id、workbench_id、text、fact_type(product/price/case/faq/policy)、source_document_id、source_chunk_id、status(active/archived)、created_at。
  索引 `(workbench_id, status)`；事实文本必须非空，source_chunk_id 可空但 demo 事实均应指向 owned chunk。
- `diagnoses`：id、workbench_id、baseline_run_id(nullable)、current_run_id、weakest_stage(recall/conversion/rank/engine/unknown)、conclusion、status(open/archived)、created_at。
- `diagnosis_suggestions`：id、diagnosis_id、question_id、gap_type(content_missing/source_gap/competitor_pressure/engine_gap/technical)、execution_mode(platform/need_info/outsource)、action、rationale、expected_gain(double nullable)、status(open/adopted/done/ignored)、created_at。
- `suggestion_evidence`：id、suggestion_id、snapshot_id、chunk_id、brand_name、rank(nullable)、quote、evidence_type(self_absent/self_recalled_not_cited/competitor_cited/rank_gap)。
  每条 suggestion 至少 1 条 evidence（服务层保证）。证据只从 citations/recommendations 取，chunk_id/quote 必须来自 citation；禁止从 retrieval_traces 取证据。
- `drafts`：id、workbench_id、question_id、diagnosis_id(nullable)、draft_type(hosted_page/third_party_article/page_rewrite)、title、body_markdown、status(draft/verified/rejected/approved/published)、model、usage(json)、created_at/updated_at。
- `draft_claims`：id、draft_id、position、sentence、fact_id(nullable)、verdict(supported/unsupported/forbidden)、note。
- `publications`：id、workbench_id、draft_id、channel(hosted_site/zhihu/36kr/sspai/campus_bbs)、status(pending/published/failed)、corpus_version_id、document_id、url、error_message、created_at/published_at。
  唯一约束 `(draft_id, channel)`：同一草稿同一渠道只发布一次；重复发布返回已有发布（幂等）。
- 追加索引/外键；A2 的 12 表结构不改。Alembic 迁移必须能在空库和当前旧库 `upgrade head`。

### 4.2 OpenAPI（前缀 /api/v1）

- `GET /brand-facts?workbench_id=&status=active&limit=&offset=` → `{total, items:[{fact_id,text,fact_type,source_document_id,source_chunk_id,created_at}]}`
- `POST /brand-facts/import`：body `{workbench_id, source:"owned_documents"}`，从该工作台语料版本中 `source_type=owned` 的 chunks 抽取事实（每 chunk 至少 1 条，幂等按 `(workbench_id, source_chunk_id, text)` 跳过）→ `{created, skipped, total}`。也允许 body 传 `{workbench_id, items:[{text,fact_type,source_chunk_id?}]}` 手工补录。
- `POST /diagnoses`：body `{workbench_id, baseline_run_id?, current_run_id?}`。current 缺省取该工作台最新 succeeded run；baseline 缺省取 current 之前最近的 succeeded run（可空）。校验 run 属于工作台且 succeeded；否则 404/422 且不落库。
  响应 201：`{diagnosis_id, baseline_run_id, current_run_id, weakest_stage, conclusion, suggestions:[SuggestionOut]}`。
  `SuggestionOut={suggestion_id,question_id,question,gap_type,execution_mode,action,rationale,expected_gain,evidence:[{snapshot_id,chunk_id,brand_name,rank,quote,evidence_type}]}`。
- `GET /diagnoses/{id}`：同上；404。
- `GET /diagnoses?workbench_id=&limit=&offset=`：摘要列表 `{total, items:[{diagnosis_id,weakest_stage,current_run_id,created_at}]}`。
- `PATCH /diagnoses/{id}/suggestions/{suggestion_id}`：body `{status}`（open/adopted/done/ignored）；404/409；只改状态。
- `POST /drafts`：body `{workbench_id, question_id, diagnosis_id?, draft_type}`；要求 active facts ≥1、问题属于工作台。调用 LLM 生成结构化草稿并逐句核验；响应 201 `DraftOut`（含 claims）。无 facts 422，不落半成品。
- `GET /drafts/{id}`、`GET /drafts?workbench_id=&status=&limit=&offset=`。
- `PATCH /drafts/{id}`：body `{title?, body_markdown?}`；更新后自动重核验，状态重置 draft/verified/rejected。
- `POST /drafts/{id}/verify`：重核验，返回 DraftOut；不通过 status=rejected。
- `POST /drafts/{id}/rewrite`：body `{instruction}`；只允许对 unsupported/forbidden 句子重写，调用 LLM，重核验；不通过仍 rejected。
- `POST /publications`：body `{workbench_id, draft_id, channel}`；草稿必须 verified（无 unsupported/forbidden），否则 409。事务内：新建 corpus_version(parent=current) → 复制旧 documents/chunks → 写发布 document/chunks（source_type: hosted_site=owned，其他=third_party；authority 0.80/0.65；published_at=now）→ publications=published。重复 `(draft,channel)` 返回 200 原记录，不新建版本。
- `GET /publications/{id}`、`GET /publications?workbench_id=&draft_id=&limit=&offset=`。
- `POST /publications/{id}/retest`：仅 published；用发布版本对“诊断/草稿对应问题 + 原 run 的引擎/终端”创建 monitor_run（复用 A2 job 执行器），返回 `{job_id, run_id, corpus_version_id}` 202；重复调用且已有 retest 时返回同一 run 200（用 idempotency key `publication-retest-{id}`）。
- `GET /publications/{id}/comparison`：仅当 retest succeeded；以 baseline=发布前 run、after=retest run 计算本品四指标前后值、delta、95% bootstrap 区间（独立重采样，固定种子）与 `significant`（CI 不含 0）；返回 `{baseline_run_id, retest_run_id, brand_name, before:{MetricOut}, after:{MetricOut}, delta:{metric:{value,ci_low,ci_high,significant}}, sample_count_before, sample_count_after}`。无可比数据 409。
- `GET /attribution?run_id=`：该 run 成功快照的 citations 中，document_id 命中 `publications.document_id` 的聚合：`{run_id, total_citations, attributed_citations, items:[{publication_id,draft_id,channel,question_id,question,citation_count,snapshot_count,quote}]}`；未命中返回空 items，不 500。
- `POST /hosted-sites/{workbench_id}/build`、`GET /hosted-sites/{workbench_id}`、`GET /hosted-sites/{workbench_id}/export`（A4-exec，见 §7）。
- 不提供 `POST /jobs`；不实现 Agent。

## 5. 诊断规则（程序计算）

1. 对 current run 的每个成功快照：
   - `recalled`：使用 A2 `compute_run_funnel` 的程序聚合结果（候选快照口径），诊断层不遍历 trace。
   - `cited`：本品 recommendation.cited=true，或 citation.chunk 文本命中别名。
   - `top1`：本品最好 rank=1。
2. 聚合 `recall_rate、citation_conversion_rate、top1_rate、mention_rate`；样本为成功快照。
   - 证据候选只来自 citations + recommendations；若某问题没有任何 citation，则不生成带 chunk 证据的建议（宁缺毋滥）。
3. `weakest_stage`：
   - `recall_rate < 60` → recall
   - 否则 `citation_conversion_rate < 50` → conversion
   - 否则 `mention_rate >= 50 and top1_rate < 50` → rank
   - 否则 `engine_gap`：同问题不同引擎 visibility 差异 ≥30 分
   - 否则 unknown
4. 建议生成（只针对未提及/未引用/top1 被抢的问题，最多 8 条）：
   - 未召回 → `content_missing` + `platform`，action 指向补一页直接回答该问题的内容。
   - 召回未引用 → `source_gap` + `platform`，action 指向补充可引用的事实/数据/结构。
   - 竞品第 1 且本品未 cited → `competitor_pressure` + `platform`。
   - baseline/current 均有但某引擎下降 ≥20 → `engine_gap` + `need_info`。
   - 每条 evidence 从该问题快照的真实 citations/recommendations 取（chunk_id/quote 来自 citation）；无证据跳过，不得用 trace 凑数。
   - `expected_gain` 当前没有建议效果库 → `null`，rationale 说明“暂无历史效果数据”。
5. 诊断和证据写入后可重复查询；同一 run 可生成多个诊断，不覆盖。

## 6. 写作与核验规则

- 事实来源：`brand_facts`（从 owned chunks 抽取）。`POST /drafts` 选择问题相关 facts（token 重叠/embedding 相似度排序，最多 6 条）。
- LLM Provider：按契约 05 实现 `get_llm_provider()`、`OpenAICompatibleProvider`、`MockLLMProvider`；无密钥时创建不报错、调用报配置错误。业务层只依赖接口。
- 结构化输出 schema：`{title, sections:[{heading,sentences:[{text,fact_ids:[]}]}]}`；解析失败重试 2 次，仍失败 502/422，不落草稿。
- Mock 输出必须确定性、可识别（model=mock-geo-1），从 facts 组装 6–10 句，包含问题关键词与品牌名；不得编造数字（只使用 fact 中出现的数字）。
- 核验：
  1. 分句（中英文句号/问号/分号）。
  2. 每句找事实依据：优先 LLM 返回 fact_ids，必须存在；否则对 facts 做字面/embedding 匹配。
  3. 支持判定：事实 token 覆盖率 ≥0.55 且数字完全一致（句子中的数字必须都在 fact 中出现）；否则 unsupported。
  4. 禁用词：`最好/第一/保证/100%/绝对/永不/包治/国家级` 等合规词表（可配置）→ forbidden。
  5. 标题/非事实句（≤8 字或无数字/实体）可标记 supported+note“标题/过渡句”，但正文不得整段绕过。
- `status=verified` 仅当 claims 非空且无 unsupported/forbidden；否则 rejected。
- 发布门禁：`POST /publications` 重新核验一次，任何未通过 409 `draft verification failed`，不写 publications/corpus。

## 7. 发布、复测、归因

- 语料复制：`Document`/`Chunk` 新 id、新 version_id；保留 url/title/source_type/authority/published_at/content/embedding/position/structure。用 `session.flush()` 分批，避免一次 35 chunk 也简单直接。
- 发布文档：标题=草稿 title，url=`https://sandbox.geo.local/p/{publication_id}`（明确沙箱），content=body_markdown，source_type 按渠道，authority 0.8/0.65，published_at=now；用 A1 chunker/embedding 生成片段。
- 复测 run：questions = 草稿对应问题（A8 整体对比可扩展为原 run 全部问题；第一版用草稿问题 + 原 run 的 engines/terminals/samples=1），corpus_version=新版本，idempotency key 固定。必须等 job succeeded 才计算 comparison。
- comparison：复用 A2 的 bootstrap 逻辑，独立重采样 before/after，delta CI = after-before；`significant = ci_low>0 or ci_high<0`。不能手工填。
- attribution：只统计成功快照；`publications.document_id` 是新版本文档 id，citation 的 document_id 直接匹配；quote 取 citation.quote 首个；分母 0 返回 0/空。

## 8. 托管站 / 改造包（A4-exec）

- `POST /hosted-sites/{workbench_id}/build`：取该工作台所有 `channel=hosted_site` 且 draft.status=published 的发布，生成静态目录 `data/hosted_sites/{workbench_id}/`：`index.html`、每页 `<slug>.html`、`sitemap.xml`、`robots.txt`；每页含 title、正文、JSON-LD（Article/FAQPage，字段来自草稿/事实）；不得伪造未发布页面。
- `GET /hosted-sites/{workbench_id}`：页面清单、构建时间、文件数、缺失项；未构建返回空状态 200。
- `GET /hosted-sites/{workbench_id}/export`：zip 下载（StaticFiles/StreamingResponse），文件名带时间；不含密钥。
- `GET /diagnoses/{id}/retrofit-package`：zip 包含 `work-order.md`（按建议列文件/改动/执行方式）、`suggestions.json`（证据快照/chunk 引用）、`draft-*.md`（若有 adopted 草稿）；无内容 404。
- 渠道库第一版用固定沙箱渠道常量（hosted_site/zhihu/36kr/sspai/campus_bbs），标注“沙箱模拟渠道”，不伪装真实收录。

## 9. 迁移与兼容

- `0003_a4_optimization` 只新增表/索引，不改 A2 表；空库 `alembic upgrade head` 到 0003，旧库直接 upgrade。
- `init_db` 仍只做 SELECT 1。
- A0 基线 60.0、A2 87 passed 不能被破坏；A4 新测试独立 workbench/run，不清理数据。
- 所有新端点 workbench 过滤；跨工作台 404/403 待 A5 全覆盖。

## 10. 验收（DoD）

- [ ] `alembic upgrade head` 新库 0003；旧库当前 head 可升级；15+7 表。
- [ ] `POST /diagnoses` 对真实 A2 run 生成 weakest_stage + ≥1 建议；每条建议有 snapshot_id/chunk_id/quote；没有 trace 进入诊断输入（测试用 monkeypatch 检查）。
- [ ] `POST /drafts` 无 facts 422；有 facts 生成 claims；verify 能标出人为插入的无依据句；存在 unsupported 时 publications 409，且 corpus_versions 不新增。
- [ ] 发布成功创建新 version + 新 document/chunk；旧 version/document 不变；重复发布幂等。
- [ ] 复测 job 完成；comparison 返回 before/after/delta/CI/significant，数字可由快照重算；attribution 能命中发布 document 的 citation，分母 0 不 500。
- [ ] Mock LLM 可识别；无密钥 OpenAI provider 调用明确报配置错误，不写草稿。
- [ ] A4 测试全绿；A0/A1/A2/A6 既有测试不回归；README 记录真实 run_id/数字。
- [ ] A4-exec 静态站真实生成、zip 可下载、改造包可导出；A8-1 真实演示：官网语料不变，仅 hosted_site/third_party 发布后复测 visibility 显著提升（若统计上不显著，如实报告，不伪造显著）。
- [ ] 不提交 git，不清理数据。

## 11. 报告格式

1. 新增表/迁移 head、端点清单与真实 curl 示例。
2. 端到端演示 run_id：监测 → 诊断（weakest_stage/建议证据）→ 草稿（claims 数）→ 发布 version → 复测 run → comparison 数字/显著性 → attribution 计数。
3. 测试统计与新增测试清单。
4. 发现的缺陷/契约漂移（文件:行号、复现、期望/实际）。
5. A4-exec 状态与未完成项。
6. 可复现命令，禁止只写“已完成”。