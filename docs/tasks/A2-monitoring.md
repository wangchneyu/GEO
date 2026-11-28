# A2 任务卡：监测 / Job 状态机 / 指标区间

## 0. 你的角色

你负责把 A0 的同步教学闭环升级成真实的一轮监测：问题集 API、`POST /runs`、job 状态机、进度/取消/重试、多引擎 × 多终端 × 多采样落库、快照列表、指标维度与置信区间。
你不做前端、不做诊断/写稿/发稿、不做登录权限、不改 A1 的语料与引擎内部。

## 1. 先读

1. `GEO平台系统设计文档.md`：5.1/5.5（指标与显著性）、6.2（中立监测）、9.3（监测数据模型）、14.1（第一版范围）、14.3 A2/A3/A4/A10。
2. `docs/contracts/01-db-schema.md`、`02-openapi.md`、`03-snapshot.schema.json`、`04-engine-adapter.md`、`06-job-state-machine.md`。
3. `server/app/models.py`、`server/app/schemas.py`、`server/app/db.py`、`server/app/main.py`、`server/app/api/skeleton.py`、`server/app/services/skeleton.py`、`server/app/services/metrics.py`。
4. `server/app/services/corpus/__init__.py`（`load_chunks`、`ensure_demo_seed`）、`server/app/services/engine/mock_engine.py`、`server/scripts/seed/ingest_demo_site.py`。
5. 本卡。

## 2. 当前状态（不要弄坏）

- A0：`POST /api/v1/skeleton/run` 1 问题 × engine_a × web × 1 采样，协研台第 2、`visibility_score=60.0`。
- A1：`demo-v2` 22 篇文档 / 35 片段 / 30 问题；A/B/C/V 四引擎与 web/app 终端；引用口径已冻结（契约 04 §3）。
- A6：**76 passed / 23 skipped / 0 failed**。A6 独立测试（`server/tests/test_*.py`，除 `test_corpus_engine.py`）归 A6，不要为了让测试变绿而改断言。
- 环境：Windows；Python `D:/homework3/.venv/Scripts/python`；Postgres 5434；不要用裸 `python`。
- 现有库有历史 QA 数据：`recommendations` 中存在历史重复品牌与 46 条 `rank<1` 行（读路径已过滤）。**不要为了加数据库约束删除/改写历史快照**；ORM 拦截保留。新增表/列必须走 Alembic。

## 3. 文件所有权

你可以改/建：
- `docs/contracts/01-db-schema.md`、`02-openapi.md`、`06-job-state-machine.md`（先改契约，再改代码；契约 03/04 若无需变更不要动）
- `server/app/models.py`、`schemas.py`、`db.py`、`main.py`
- `server/app/api/**`（新增 `runs.py`、`jobs.py`、`questions.py`；可小改 `skeleton.py` 兼容新字段）
- `server/app/services/monitoring.py`、`jobs.py`、`metrics.py`（新增函数；保留 `compute_run_metrics(db, run_id, brand_name)` 现有签名语义）
- `server/app/services/engine/` 仅在需要暴露公开别名匹配函数时小改；不得改引擎排序/引用口径
- `server/alembic.ini`、`server/migrations/**`
- `server/tests/test_monitoring.py`（新建，A2 自测）
- `server/scripts/run_monitoring.py`（新建，演示/冒烟用）
- `README.md`（只更新启动/迁移/下一波相关段落）
- `requirements.txt`（加 `alembic`）

不要改：
- `server/app/services/corpus/**`、`server/app/services/engine/mock_engine.py` 的排序/引用逻辑
- `server/app/services/skeleton.py`（保持 A0 行为）
- `server/tests/test_skeleton.py`、`test_contracts.py`、`test_metrics_rules.py`、`test_adversarial.py`、`test_pending_features.py`、`test_corpus_engine.py`、`geo_qa.py`
- `server/scripts/acceptance/**`、`docs/tasks/**`
- `geo-prototype/**`、`data/demo_site/**`、`.env`
- 不提交 git、不删库表、不清理 QA 数据

## 4. 交付物

### 4.1 先冻结契约

按“先改契约，再改代码”更新：

- **契约 01**：新增 `jobs`、`job_events`；说明 `monitoring_runs` 与 job 的关系（见 4.3）；记录旧库 `recommendations` 约束暂不迁移的原因。
- **契约 02**：把 4.4 的端点、请求/响应字段、状态码、分页、幂等规则写清楚；`GET /metrics` 增加 `dimension` 查询参数；新增漏斗端点。
- **契约 06**：明确本波实现范围：monitor_run 用 `POST /runs` 创建；`GET /jobs/{id}`、`POST /jobs/{id}/cancel`、`POST /jobs/{id}/retry` 落地；其他 job 类型只保留字段，不实现执行器。状态迁移、进度口径、STALE 口径写死。
- 契约 03/04 不改；快照结构继续走 `03-snapshot.schema.json`。

### 4.2 Alembic 基线

- `alembic` 已在 venv 中（1.18.4），把 `alembic>=1.13,<2` 加入 `requirements.txt`。
- 建 `server/alembic.ini`、`server/migrations/env.py`、`script.py.mako`、`versions/`：
  - env.py 用 `app.config.DATABASE_URL`，`target_metadata=Base.metadata`，把 `server/` 加入 `sys.path`。
  - `0001_a0_a1_baseline`：显式创建当前 A0/A1 的 9 张表（workbenches、brands、corpus_versions、documents、chunks、questions、monitoring_runs、snapshots、recommendations、citations、retrieval_traces、metric_results），包含现有唯一约束/索引；**不要包含 jobs**。
  - `0002_a2_jobs`：新增 `jobs`、`job_events`；给 `questions` 加 `(workbench_id, text)` 唯一索引（已核对现有库无重复）。
  - 旧库执行：`alembic stamp 0001_a0_a1_baseline` 后 `alembic upgrade head`；新库执行 `alembic upgrade head`。
  - `server/app/db.py` 的 `init_db` 改为只验证数据库连通性（schema 由 Alembic 管理），README 写清两种初始化路径。
- **不要**给 `recommendations` 补历史唯一/CHECK 约束：现有 168 条重复品牌与 46 条 `rank<1` 历史行会让迁移失败；继续由 `models.py` 的 ORM guard 与读路径过滤保证新数据。契约 01 §4 写清这个已知偏差。
- 迁移必须可重复执行：`alembic current` 与 `alembic upgrade head` 各跑一次；旧库升级后 A0/A6 测试仍全绿。

### 4.3 Job 模型与状态机

新增 `Job`、`JobEvent`（字段按契约 06 §2）：

- `Job`：`id`、`type`（默认 `monitor_run`）、`workbench_id`、`status`、`progress`、`total`、`completed`、`failed`、`attempts`、`max_attempts`、`idempotency_key`、`error_code`、`error_message`、`created_at`、`started_at`、`finished_at`、`heartbeat_at`、`payload(JSON)`。
- 唯一约束：`(workbench_id, idempotency_key)`；`idempotency_key` 可为 NULL（NULL 不冲突）。
- `JobEvent`：`id`、`job_id`、`from_status`、`to_status`、`message`、`created_at`。
- 状态：`pending / running / succeeded / failed / cancelled`；合法迁移严格按契约 06 §1。
- 服务函数（可测试、不要只藏在线程里）：
  - `create_monitor_job(db, ...) -> (job, run)`：校验参数、创建 job + `MonitoringRun`；**令 `run.id == job.id`**，这样 `/runs/{id}` 与 `/jobs/{id}` 同 id，不新增 `monitoring_runs.job_id` 列。
  - `transition_job(db, job, to_status, *, message=None)`：非法迁移抛业务异常（API 转 409），每次迁移写 `JobEvent`。
  - `cancel_job(db, job_id)`、`retry_job(db, job_id)`、`mark_stale_if_needed(db, job)`。
- 进度：`processed = completed + failed`；`progress = floor(processed / total * 100)`（`total>0`），succeeded/failed 终态强制 100，cancelled 保留实际 processed 百分比。契约 06 同步改口径。
- 失败样本：`failed += 1`，不写 snapshot，不增加 completed；最终 `succeeded` 仅当 `completed == total`；否则 `failed`，`error_message` 含 `completed/total`。
- 心跳：每个样本开始时更新 `heartbeat_at`；`running` 且超过 300 秒无心跳，在 `GET /jobs/{id}`/`GET /runs/{id}` 时标记 `failed`（`error_code=STALE`），可重试。阈值可用 `JOB_STALE_SECONDS` 配置，默认 300。
- 重试：仅 `failed`；`attempts >= max_attempts` 返回 409；重置 `failed=0`、`completed=已存在快照数`、清空错误、`finished_at=None`，保留成功快照，补跑缺失采样格。重试不重写 `snapshot.id`。
- 取消：幂等；终态返回当前状态；running 协作式取消（4.5 的 worker 每个样本边界检查）；取消后不再新增快照。

### 4.4 API（冻结字段）

所有端点前缀 `/api/v1`；错误体 `{"detail": "..."}`；分页 `limit` 默认 20、最大 100，返回 `total`。A5 之前匿名可访问，但必须服务端按 `workbench_id` 过滤；A5 再接登录与 401/403。

#### 问题集

- `GET /questions?workbench_id=&intent=&limit=&offset=`
  - 200：`{"total": n, "items": [{"question_id","text","intent","created_at"}]}`
  - 未知 workbench 404。
- `POST /questions`
  - body：`{"workbench_id","text","intent"}`；intent 属于 `场景词/对比词/品牌词/通用词`。
  - 201：`{"question_id","text","intent","created_at"}`；同工作台重复 text 返回 409。
- `POST /questions/import`
  - body：`{"workbench_id","questions":[{"text","intent"}]}`
  - 200：`{"created","skipped","total"}`；按 `(workbench_id,text)` 跳过重复，事务一次提交。

#### 发起监测

- `POST /runs`
  - 可带 `Idempotency-Key` 头，body 也可带 `idempotency_key`；头优先。同一 `(workbench_id, key)` 只创建一个 job/run；重复提交返回 **200** + 原对象（首次 202）。并发冲突用唯一约束兜底后回查。
  - body：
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
  - 规则：`corpus_version_id` 省略取该工作台最新版本；`question_ids` 省略取该工作台全部问题；engines 子集 `engine_a/b/c/v`，默认 a/b/c；terminals 子集 web/app，默认两者；`samples` 1–10，默认 5（演示可显式传 1）；`max_attempts` 1–5，默认 3。未知 workbench/version/question、跨工作台引用、空问题集、无 self brand、无 chunks → 4xx 明确报错，不创建 job。
  - 202：`{"job_id","run_id","status","total_samples","completed_samples","failed_samples","progress"}`。
  - 创建后异步执行（见 4.5），响应不等待 900 个样本跑完。

- `GET /runs?workbench_id=&status=&limit=&offset=`
  - 200：`{"total","items":[RunSummary]}`，按 `created_at desc, id desc`。
- `GET /runs/{run_id}`
  - 200：`{"run_id","job_id","workbench_id","corpus_version_id","status","progress","total_samples","completed_samples","failed_samples","attempts","max_attempts","error_code","error_message","created_at","started_at","finished_at","heartbeat_at","engines","terminals","samples","question_ids"}`。
  - A0 skeleton run 无 job：`job_id=null`，`status/progress` 由 `monitoring_runs` 推导；404 仅当 run 不存在。
- `POST /runs/{run_id}/cancel`
  - 200：同 RunDetail；幂等；不存在 404。
- `GET /runs/{run_id}/snapshots?engine=&terminal=&question_id=&limit=&offset=`
  - 200：`{"total","items":[{"snapshot_id","question_id","question","engine","terminal","sample_index","answer_excerpt","self_brand_rank","self_brand_cited","created_at"}]}`。
  - 按 `engine, terminal, question_id, sample_index, created_at` 稳定排序；`answer_excerpt` 最多 200 字；`self_brand_rank/cited` 取本品最好 rank，未提及为 null/false。
- `GET /runs/{run_id}/metrics?dimension=all|engine:engine_a|terminal:web`
  - 保留 A0 响应结构 `{"run_id","brand_name","metrics":{...}}`；默认 `all`；维度非法 422；维度无数据返回空 `metrics`（不要 500）。
  - 四项指标：`visibility_score / mention_rate / top1_rate / top3_rate`；值 0–100，`ci_low/ci_high` 为 95% bootstrap 区间，`sample_count=该维度成功快照数`。
- `GET /runs/{run_id}/funnel`
  - 200：`{"run_id","brand_name","sample_count","candidate_samples","cited_candidate_samples","metrics":{"recall_rate":MetricOut,"citation_conversion_rate":MetricOut}}`。
  - 口径（设计 5.2，本品别名匹配）：候选 = 该快照有 `selected=true` 且文本命中本品任一别名的 trace；引用 = 该快照有 citation 的 chunk 文本命中本品别名（或本品 recommendation `cited=true`）。`recall_rate = 候选快照数/成功快照数*100`；`citation_conversion_rate = 引用快照数/候选快照数*100`（分母 0 时为 0）。区间用 bootstrap（见 4.6）。
  - 只读计算，不写 `metric_results`；A4/A6 可独立重算。

#### Job 读/取消/重试

- `GET /jobs/{job_id}`：`{"job_id","type","workbench_id","status","progress","total","completed","failed","attempts","max_attempts","error_code","error_message","created_at","started_at","finished_at","heartbeat_at","run_id"}`；`run_id` 仅 monitor_run 有值（同 job id）。404 未知。
- `POST /jobs/{job_id}/cancel`：同 GET 响应；幂等。
- `POST /jobs/{job_id}/retry`：仅 failed；409 其他状态/次数耗尽；返回 job；重新进入 pending 并异步执行。
- 不实现 `POST /jobs`（monitor_run 统一走 `POST /runs`）；契约 06 同步说明，避免重复入口。

### 4.5 执行器

- 新建 `server/app/services/jobs.py`（或 `monitoring_runner.py`）：
  - 用 `ThreadPoolExecutor` 异步跑，`max_workers` 默认 2（`JOB_WORKERS` 可配）；提交后立即返回。不要用 FastAPI `BackgroundTasks`（TestClient 会等它跑完，进度不可见）。
  - worker 每次用独立 `SessionLocal`；单样本事务：snapshot + recommendations + citations + retrieval_traces + 计数/心跳一次 commit；失败回滚后单独记 failed。
  - 采样格 `(run_id, question_id, engine, terminal, sample_index)` 已存在则跳过（重试不重写）。
  - 从 `job.payload` 读取 questions/engines/terminals/samples/corpus_version_id；重试沿用同一 payload。
  - 每个样本前检查 job.status；cancelled 立即停止，不写新快照。
  - 引擎失败：不写快照，`failed += 1`，继续下一个样本；最终 `failed` 状态，`error_message` 写 `completed X/total, failed Y`，保留成功快照。
  - 结束时调用指标计算（4.6），更新 run/job 状态、finished_at、progress。
  - 服务关闭时不强杀数据库连接；在 `main.py` lifespan 里对 executor `shutdown(wait=False, cancel_futures=False)`。
  - 这是单进程演示执行器，不是生产队列；报告里写清限制（重启丢 pending/running、需换 Celery/RQ）。
- 复用骨架服务的快照映射逻辑，但不要改 `skeleton.py`；可以在 monitoring 服务里实现并让两者保持字段一致（A6 会比对）。

### 4.6 指标与区间

- 保留 `compute_run_metrics(db, run_id, brand_name)` 的现有行为：默认只算 `dimension="all"` 的四项指标，返回 dict，供 A0/skeleton 与既有测试使用。
- 增加 `dimension` 参数（默认 `"all"`）与 `compute_all_dimensions(db, run_id, brand_name, engines, terminals)`：至少写 `all`、`engine:<id>`、`terminal:<web|app>` 三类行；唯一键 `(run_id, brand_name, dimension, metric_name)`；重复调用更新不重复插入。
- 置信区间：95% percentile bootstrap，1000 次重采样，种子由 `run_id+brand+dimension+metric` 的 SHA-256 派生，保证可复现；`n<=1` 时 `ci_low=ci_high=value`；`ci_low<=value<=ci_high`；值四舍五入 1 位。不要引入 numpy/scipy。
- 失败样本不写快照，因此不进入分母；`sample_count` = 成功快照数。
- 新维度行不能让既有 A6 测试的 `dimension="all"` 行数变化；A0 的 60.0 与 4 条 all 指标必须保持。
- 漏斗区间：对成功快照重采样，recall 用 0/1；citation_conversion 用 (candidate, cited) 成对重采样后算比值（分母 0 记 0）；同样固定种子、1000 次。

### 4.7 演示脚本

`server/scripts/run_monitoring.py`：
- 用 demo 工作台、`demo-v2`、A0 基线问题、engine_a/b/c、web/app、samples=1 发起一轮（3×2=6 个样本），轮询 job 直到终态，打印 run_id、job_id、进度、每引擎/终端指标、漏斗、快照列表数量。
- 输出必须是真实 API/DB 结果，不硬编码；不依赖网络。

### 4.8 自测（`server/tests/test_monitoring.py`）

至少覆盖：

1. 问题集：列表 ≥30（demo 工作台）、创建、重复 409、import 跳过重复；未知 workbench 404。
2. 一轮 1 问题 × 3 引擎 × 2 终端 × 2 采样：job 成功、progress=100、12 条快照、每条快照通过契约 03、`GET /runs/{id}/snapshots` 分页/过滤正确。
3. 指标：`all`/`engine:engine_a`/`terminal:web` 均有四项；`sample_count` 等于该维度快照数；API 值与用快照重算一致；A0 baseline 60.0 不变。
4. 幂等：同 `Idempotency-Key` 两次提交返回同一 job/run，job/run/snapshot 不翻倍。
5. 取消：用 monkeypatch 让引擎在样本间等待/抛错构造可取消窗口；cancel 后不再新增快照、状态 cancelled；重复 cancel 幂等。
6. 重试：注入一次引擎失败，job failed；恢复后 retry，成功快照 id 集合不变、缺失格补齐；次数耗尽 409。
7. 非法迁移：`transition_job` 对 succeeded→running、cancelled→running、failed→succeeded 抛错；合法迁移写 JobEvent。
8. STALE：手工把 running job 的 heartbeat_at 改到 6 分钟前，GET 后变 failed/STALE，可 retry。
9. 部分成功：构造 2 个样本 1 失败，状态 failed、error_message 含 `1/2`、metrics.sample_count=1。
10. 区间：对 [0,1] 或构造的不同快照调用 bootstrap，`ci_low < value < ci_high`；N=1 时区间等于点估计。
11. 漏斗：构造一个“候选且引用”、一个“未候选”的快照，recall=50、conversion=100；分母 0 时为 0。

测试使用唯一 workbench（可用 `geo_qa.create_qa_fixture`），不清理数据；不得改 A6 断言。

## 5. 验收（DoD）

- [ ] 契约 01/02/06 已先更新，字段与实现一致。
- [ ] Alembic：旧库 stamp+upgrade 成功，`alembic current` 为 head；新库 `upgrade head` 可建全表；`init_db` 不再 create_all。
- [ ] `D:/homework3/.venv/Scripts/python -m pytest D:/homework3/server/tests -q` 全绿：A6 原 76 passed / 23 skipped 仍成立，加上 A2 新测试；不得通过改 A6 测试来变绿。
- [ ] A0 baseline 仍为协研台第 2、`visibility_score=60.0`；A1 engine_b/c 仍首位且 cited。
- [ ] 一轮 3 引擎 × 2 终端 × 2 采样真实跑通，进度可查，快照可列，指标可按维度读取。
- [ ] 幂等/取消/重试/STALE/部分成功均有真实断言。
- [ ] 指标可由快照重算，区间可复现；失败样本不进分母。
- [ ] 不修改 A1 语料/引擎排序/引用口径，不删除历史 QA 数据，不提交 git，不使用网络/真实 Key。
- [ ] README 更新迁移命令与 A2 已验证结果。

## 6. 最终报告格式

1. 改了哪些文件（按目录），契约改了哪几条。
2. Alembic 版本与旧库/新库两条初始化路径的实测命令与输出。
3. API 实测：发起 run 的 job_id/run_id、总样本、终态、快照数、各维度指标与漏斗数值。
4. 状态机实测：幂等、取消、重试、STALE、部分成功各自结果。
5. 测试统计：passed/skipped/failed；A6 原有用例是否保持。
6. 已知限制（执行器单进程、重启丢失、A5 鉴权未接、A4 归因未做）与下一波依赖。
7. 契约冲突/未决问题；不要用“基本没问题”这类结论，只报可复现事实。