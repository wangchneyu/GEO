# GEO 透镜平台

生成式引擎优化（GEO）平台：监测品牌在 AI 答案中的可见度、诊断问题、循证写作、精准发稿，并用独立验证引擎复核效果。

当前状态：**实战模式已全面启用（`http://127.0.0.1:8015/app/`）；支持新建真实品牌工作台、SSRF 安全网页抓取、DeepSeek 事实提炼与 RAG+DeepSeek 全链路优化闭环；189 passed / 0 skipped**。
- A0：1 问题 × 1 引擎 × 1 终端 × 1 采样 → 检索 → mock 生成 → 快照落库 → KPI；快照通过 `03-snapshot.schema.json`。
- A1：22 篇虚构演示文档、35 个片段、30 个问题；A/B/C/V 四引擎与 web/app 终端；引用可解释。
- A2：问题集 CRUD/import、`POST /runs`（异步 + 幂等）、job 状态机/进度/取消/重试/STALE、多引擎×终端×采样快照、维度指标与 95% bootstrap 区间、漏斗；Alembic 接管 schema。
- A3：前端零构建页面全部接真实 API：工作台/问题/监测进度/取消/失败原因、四项指标+区间、漏斗、快照列表/详情、AI 视角三视图、竞品聚合；无效深链 run 显示 404，不静默回退。
- A4：品牌事实（270 条，带 chunk/document 出处）→ 诊断（最弱一关 + citation 证据 + expected_gain=null）→ 循证草稿（逐句 claims、mock-geo-1 可识别）→ 发布新语料版本 → 复测前后对比与显著性 → 归因 → 托管知识站/改造包 zip；已发布草稿不可变（409）。
- A5：HttpOnly 会话登录/登出/me、五类工作台角色、成员范围工作台列表、服务端 401/403/跨工作台 404、全写操作审计；前端登录页、用户区、审计页（系统管理员可查全系统、工作台 admin 仅本工作台）。
- A7：GEO Agent 控制台（`/agent/sessions`）：服务端确定性计划、读取监测/诊断/事实/草稿工具、发布与复测确认门、权限逐项校验、每步审计、运营/品牌/经验记忆、历史回放；摘要只由工具输出组成，异步复测未完成时如实返回无 delta。
- A8：容器化沙箱引擎（`sandbox-engine`）：`ENGINE_MODE=local|http` 工厂切换，内部 `POST /internal/generate` 与 `GET /internal/health` 仅绑定回环/私网（`127.0.0.1:8100`），保留契约 04 确定性检索/重排/引用/trace，可选启用容器侧本地 Ollama LLM 生成 answer 正文；停容器时样本如实失败、不写快照、不静默回退。
- A6：A6 原用例保持；累计 8 个契约/数据缺陷已修复（详见验收矩阵 §4，含 BUG-A4-01/02）。最终波次已独立复验 A4/A5/A7/A8：全量 pytest、401/403/404 矩阵、Agent 确认门与 DOM 回放、容器化沙箱引擎联调。
- A0 基线仍是竞品A第 1、协研台第 2，AI 可见度 60.0；engine_b/c 中协研台第 1 且被引用。
- 完整测试：**189 passed / 0 skipped / 0 failed**（含实战模式与真实网页入库单测 `test_production_mode.py` 4 条；DeepSeek RAG 沙箱与推理/JSON 兼容单测 `test_deepseek_rag.py` 4 条；V2 智能分析与深度闭环 9 条；A8 新增 22 条；原 5 条 skip 已全部落地为真实断言）。

## 目录

```text
docs/
  contracts/            六份冻结契约（DB / OpenAPI / Snapshot / Engine / LLM / Job）
  tasks/                多智能体任务卡
server/
  app/
    api/                FastAPI 路由
    services/
      corpus/           语料版本、文档、片段、demo seed
      engine/           EngineAdapter 与 mock 引擎
      llm/              LLMProvider 协议、mock 与 OpenAI-compatible、提示词/校验
      metrics.py        从快照计算 KPI
      skeleton.py       A0 闭环编排
      drafts.py         草稿生成/逐句核验/重写
      hosted_sites.py   托管站构建/导出
      retrofit.py       改造包 zip
      agent.py          A7 Agent 计划/工具/确认门/记忆/回放
    models.py           SQLAlchemy 表
    schemas.py          Pydantic 契约对象
  scripts/seed/         语料入库与四引擎抽查
  scripts/acceptance/   A6 验收矩阵
  tests/                pytest（最近完整 189 passed / 0 skipped）
data/
  demo_site/            协研台 + 竞品 + 第三方虚构演示语料（22 篇 / 30 问）
geo-prototype/          高保真前端（零构建，A3 接入真实 API）
GEO平台系统设计文档.md    V0.5 设计文档
```

## 快速启动

```bash
# 1. Postgres（本机 5434，避免占用现有 5432/5433）
docker compose -f D:/homework3/docker-compose.yml up -d

# 2. Python 环境（已创建 .venv，使用系统包 + pgvector）
cp D:/homework3/.env.example D:/homework3/.env
D:/homework3/.venv/Scripts/python -m pip install -r D:/homework3/requirements.txt --index-url https://pypi.org/simple

# 3. 数据库 schema（Alembic 管理，init_db 只做连通性检查）
#    新库：直接建全表
#      D:/homework3/.venv/Scripts/python -m alembic upgrade head
#    旧 A0/A1 库首次接入（已有表、无 alembic_version）：
#      D:/homework3/.venv/Scripts/python -m alembic stamp 0001_a0_a1_baseline
#      D:/homework3/.venv/Scripts/python -m alembic upgrade head
#    已接入的库（含本仓库现有库）：重复执行 upgrade head 即可（已在 head 时为空操作）
cd D:/homework3/server
D:/homework3/.venv/Scripts/python -m alembic upgrade head
D:/homework3/.venv/Scripts/python -m alembic current

# 3.5 A5 演示账号（幂等；需先有「协研台演示工作台」）
D:/homework3/.venv/Scripts/python D:/homework3/server/scripts/seed/seed_users.py
# 输出 accounts=5 created_users=... created_memberships=...

# 4. 跑闭环
D:/homework3/.venv/Scripts/python D:/homework3/server/scripts/run_skeleton.py

# 5. 跑测试（pytest.ini 已含 -q，勿重复加 -q）
D:/homework3/.venv/Scripts/python -m pytest D:/homework3/server/tests

# 6. 启 API（选空闲端口；本机 8002/8003/8005/8011 可能被旧进程占用，示例用 8012）
D:/homework3/.venv/Scripts/python -m uvicorn app.main:app --app-dir D:/homework3/server --host 127.0.0.1 --port 8012
# http://127.0.0.1:8012/docs ；实战控制台 http://127.0.0.1:8012/app/ （访问 / 自动跳转）
```

### DeepSeek 方案 A 快速切换（RAG 检索重排 + DeepSeek 双端真实生成）

在根目录 `.env` 中填入你的 DeepSeek API Key，即可让平台大脑（缺口分析/循证写稿/辟谣澄清）与容器沙箱被测引擎（RAG 重排召回 + DeepSeek 回答）同时接入真实 DeepSeek：

```env
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
LLM_API_KEY=sk-你的DeepSeek密钥
LLM_TIMEOUT_SECONDS=60

ENGINE_MODE=http
SANDBOX_LLM_ENABLED=1
SANDBOX_LLM_PROVIDER=openai_compatible
SANDBOX_LLM_BASE_URL=https://api.deepseek.com/v1
SANDBOX_LLM_MODEL=deepseek-chat
SANDBOX_LLM_API_KEY=sk-你的DeepSeek密钥
```

写入 `.env` 后重建沙箱并重启后端即可生效：

```bash
docker compose -f D:/homework3/docker-compose.yml up -d --build sandbox-engine
```

## A0 已验证命令与结果

```text
run_skeleton.py
  visibility_score 60.0（第 2 位，0.6 权重）
  mention_rate 100.0
  top1_rate 0.0
  top3_rate 100.0
  sample_count 1

pytest
  3 passed
  - health
  - walking skeleton 快照可回溯、KPI 可由快照重算
  - snapshot 404

verify_snapshot.py
  SNAPSHOT_SCHEMA_OK
  NORMALIZED_MATCH_OK
  recommendations: 竞品A 第 1（cited）→ 协研台 第 2（未 cited）
  citation_count 1, trace_count 2
```

## A1 / A6 已验证命令与结果

```text
server/scripts/seed/ingest_demo_site.py
  demo-v2：22 篇文档 / 35 片段 / 30 问题
  连续运行幂等；内容变化会新建 demo-v2-<hash>，旧版本不可写

server/scripts/seed/run_engine_probe.py
  engine_a：竞品A #1（cited）、协研台 #2
  engine_b：协研台 #1（cited）、竞品B #2
  engine_c：协研台 #1（cited）、竞品A #2、竞品B #3、竞品D #4
  engine_v：协研台 #1（cited）、竞品A #2
  四引擎结果全部通过 03-snapshot.schema.json

pytest server/tests
  76 passed, 23 skipped（A6 原用例；A2 后总计 87 passed）
```

A6 缺陷修复：快照详情字段、JSON 错误体、指标维度过滤/幂等、rank/重复推荐约束、空片段引用、语料版本不可变、`cited` 口径。

## A2 已验证命令与结果

```text
# 迁移（cwd = server/）
python -m alembic current
  0002_a2_jobs (head)
旧库：alembic stamp 0001_a0_a1_baseline → alembic upgrade head
新库（临时库 geo_a2_migration_check）：alembic upgrade head
  0001_a0_a1_baseline → 0002_a2_jobs，15 张表（12 张 A0/A1 + jobs + job_events + alembic_version）
init_db() 只执行 SELECT 1，不再 create_all

server/scripts/run_monitoring.py
  demo 工作台 / demo-v2 / A0 基线问题 / engine_a,b,c × web,app × samples=1
  run_id = job_id = 491fb6bb-abeb-4909-b645-f96a1e2afda4
  job succeeded, progress 100, completed 6/6, failed 0；快照 6 条
  all：visibility 76.7 [43.3, 100]（n=6）、mention 83.3、top1 66.7、top3 83.3
  engine_a 30.0（n=2）；engine_b / engine_c 100.0（n=2）
  terminal:web 86.7（n=3）；terminal:app 66.7（n=3）
  funnel：recall 83.3（5/6）[50, 100]；conversion 80.0（4/5）[40, 100]

pytest D:/homework3/server/tests
  103 passed, 14 skipped（A2 当时；A3 前端联调未改变 pytest 统计）
```

A2 实测状态机：重复 `Idempotency-Key` 返回同一 job/run（200，不翻倍）；取消后不再新增快照且重复取消幂等；重试保留已成功快照 id 并补缺失格，次数耗尽 409；running 心跳 6 分钟前 → STALE/可重试；部分成功 failed、`error_message=completed 1/2, failed 1`、指标 `sample_count=1`。

## A4 已验证命令与结果（2026-11-18，主控）

```text
# 迁移（cwd = server/）
python -m alembic current
  0003_a4_optimization (head)；诊断/草稿/发布/归因等 7 张表 + 约束

pytest server/tests
  126 passed, 8 skipped（A4 新增 23 条：foundation 11 + delivery 7 + exec 5）

# 浏览器联调（http://127.0.0.1:8011/demo/，真实 API，无 mock KPI）
诊断        e46670d8-88ae-41da-8acd-a5b34df39c45
            最弱一关=引用转化；建议 evidence 带 snapshot/chunk/quote；expected_gain=null
草稿        b912a794-aabb-40f8-8525-75dc226a3f70
            model=mock-geo-1；12 句 supported；已发布后 PATCH/verify/rewrite 均 409
发布        7c87e492-013e-4650-88b6-446395671b80（hosted_site）
            新语料版本 cff5fd0c…；document a45ea430…；重复渠道 200 原记录
复测 run    99bca235-96b7-40ea-9da3-fae91462d9e4 vs 1fef6d9e-943b-4bf2-a823-8159238930b0
            n=1/n=1：visibility 60→100（+40 significant）、top1 0→100（+100 significant）
            mention/top3 0（不显著）；页面固定显示小样本警告
归因        run 629ac129…：total 1 / attributed 1，quote 来自真实托管发布文档
托管站      重建 5 页 / 8 文件 / missing 0；导出 hosted-site-…zip 7.9 KB
改造包      retrofit-e46670d8-20261118063158.zip 2.4 KB（work-order + suggestions + 证据）
品牌事实    270 条 active，均带 source_chunk_id/source_document_id
渠道        5 个固定沙箱渠道；6 条真实发布（hosted_site 5 + zhihu 1）
```

A4 数字口径：所有 KPI 均由程序从快照计算；LLM 只写草稿正文，逐句核验后才允许发布；发布事务复制旧版本 docs/chunks 生成新语料版本，不改旧版本；改造包与托管站只使用真实诊断/发布数据，不伪造收益或页面。

## A5 已验证命令与结果（2026-11-18，主控）

```text
# 迁移（cwd = server/）
python -m alembic current
  0004_a5_auth (head)：users / auth_sessions / workbench_members / audit_logs

# 演示账号（幂等；密码只出现在本节与 seed_users.py）
python D:/homework3/server/scripts/seed/seed_users.py
  accounts=5 created_users=5 created_memberships=5

pytest server/tests
  135 passed, 5 skipped（A5 当时；A7 后为 145 passed / 5 skipped）

# curl 实测（新代码服务 127.0.0.1:8012）
demo@geo.local 登录 → workbenches total=1，role=admin
editor POST /runs        → 403 forbidden: role lacks monitor_write
viewer POST /runs        → 403 forbidden: role lacks monitor_write
editor GET /admin/audit  → 403 forbidden: workbench admin only
登出 → GET /me 401；未登录 GET /me 401 + WWW-Authenticate: Cookie
```

| 账号 | 密码 | 角色 |
|---|---|---|
| `admin@geo.local` | `Admin-demo-2026` | 系统管理员（可查全系统审计） |
| `demo@geo.local` | `Demo-demo-2026` | 演示工作台 admin |
| `editor@geo.local` | `Editor-demo-2026` | 内容编辑（只读 + 草稿写） |
| `viewer@geo.local` | `Viewer-demo-2026` | 管理层（只读） |
| `agency@geo.local` | `Agency-demo-2026` | 代理商（演示 + 第二工作台） |

浏览器联调（`http://127.0.0.1:8012/demo/`，DOM 断言）：
- 未登录只显示登录页（顶栏/侧栏隐藏）；`demo` 登录后工作台下拉仅「协研台演示工作台」，看板 4 个真实 KPI。
- 审计页：demo 20 行/页、共 68 条，含真实 `POST /api/v1/skeleton/run` 成功与 403 denied；editor 显示「无审计访问权限」且无表格。
- 系统管理员审计可切「全部（系统）」、按 `auth.login` 精确过滤（297 条）并翻页；含匿名 401 denied 与登录成功事件。
- 会话过期后任意页 API 401 → 自动回登录页 + toast「登录已过期，请重新登录」，redirect 保留原 hash；退出登录后 `/me` 401、工作台清空。

鉴权口径：
- 未登录受保护端点 → **401** `authentication required`（`/health` 公开）。
- 显式传非成员 `workbench_id` → **403** `forbidden: not a workbench member`；成员权限不足 → **403** `role lacks <permission>`。
- 按资源 id 跨工作台读取 → **404**（不泄露资源存在性）：run / run snapshots / run metrics / snapshot / draft / publication / attribution。
- 审计覆盖所有非 GET 请求与 `auth.login` / `auth.logout`；401/403 记 `denied`；详情只含状态码与对象标识，不含密码、Token、Cookie。
- 会话 Cookie 为同源 HttpOnly，必须通过服务同源 `/demo/` 打开；token 仅以 SHA-256 hash 落库，密码 PBKDF2-HMAC-SHA256（310k）。

## A7 已验证命令与结果（2026-11-18，主控）

```text
# 迁移（cwd = server/）
python -m alembic current
  0005_a7_agent (head)：agent_sessions / agent_steps / agent_memories
  临时空库从 0001 全链路升级到 0005：29 张表，A7 三表与 agent_steps(session_id,seq) 唯一约束齐全

pytest server/tests
  145 passed, 5 skipped（A7 新增 test_agent.py 10 条；A5 成员范围断言改为按 DB 成员关系，兼容追加式 QA 数据）

# curl 实测（新代码服务 127.0.0.1:8012）
POST /agent/sessions  intent=full
  → 201 waiting_confirmation；计划 10 步；前 7 步 success；暂停于 publish_draft
approve 发布
  → publication 005f9aab-3833-4b6b-9274-8940eb4dcd6c（hosted_site，新语料版本 69777b26…）
  → 会话再次 waiting_confirmation（start_retest）
approve 复测
  → retest run 0436976f-b14b-445f-8cf5-fc2c9a8c91e5（pending）；会话 completed
  → compare_retest available=false：如实说明“复测尚未完成，暂无对比数字”，不伪造 delta
reject 路径（会话 acef157b…）
  → publish_draft 步骤 cancelled、会话 cancelled；publications total 拒绝前后均为 13，无发布/语料/监测写入
```

浏览器联调（`http://127.0.0.1:8012/demo/#/agent`，DOM 断言）：
- 计划条 10 项状态从 success→waiting_confirmation→pending 递进；步骤卡展示真实观察与反思，输入/输出 JSON 可按需展开。
- 确认卡显示 pending 工具与入参；通过后服务端二次校验权限并执行，拒绝后明确 cancelled 且无写入。两次 approve 后摘要只引用工具 output（visibility 60.0、诊断 conversion、270 条事实、publication/retest id）。
- 历史会话回放（同一工作台、本人）2 条：completed 全流程与 cancelled 发布测试；快捷目标（全流程/仅诊断/写稿/复测）可填入表单；console 无错误。
- 未登录打开 `#/agent` 只显示登录页（侧栏/顶栏 display:none），登录后恢复；会话详情按发起人隔离（他人会话 404）。

A7 验收命令补充（curl 401/403/404/409/422）：
- 未登录 `GET /agent/sessions` → 401；非成员工作台显式 `workbench_id` → 403 `not a workbench member`；他人会话 → 404；非等待态 `messages` → 409；`retest` 缺 `publication_id` → 422。
- 审计逐工具落 `agent.tool.<tool>`（object_type=agent_session，成功 session id 可回溯）；401/422 创建请求记 denied/error，详情不含密码/Cookie/Token。

A6 最终复验（2026-11-18，同一波次）：
- 全量 pytest 145 passed / 5 skipped；§3.2 剩余 skip 仍为 A1 自动归类、A1-1 类目入口、A11 真实引擎与两条 UI 自动断言占位，未被 A7 改变。
- A4/A5 端点抽查：品牌事实 270、发布 15、诊断 5 均可读；未登录 401、editor `POST /runs` 403、outsider 读 demo run 404、outsider 读 demo Agent 列表 403；DRIFT-04/05 已按契约 02 现行措辞确认（无本品 funnel 404、A0 终态取消 no-op）。

## A8 已验证命令与结果（2026-11-23）

```text
# 1. 构建并启动容器化沙箱引擎（仅绑定 127.0.0.1:8100）
docker compose -f D:/homework3/docker-compose.yml build sandbox-engine
docker compose -f D:/homework3/docker-compose.yml up -d sandbox-engine
curl -s http://127.0.0.1:8100/internal/health
  {"status":"ok","generation_mode":"deterministic","model":null,"ollama_reachable":null}

# 2. 全量 pytest（默认 ENGINE_MODE=local，不依赖容器/网络）
D:/homework3/.venv/Scripts/python -m pytest D:/homework3/server/tests
  167 passed, 5 skipped（A8 新增 22 条：test_engine_service.py 7 + test_http_engine.py 9 + test_ollama_answer.py 6）

# 3. ENGINE_MODE=http 真实监测 run 联调
ENGINE_MODE=http SANDBOX_ENGINE_URL=http://127.0.0.1:8100
  基线语料 d79e35ec-febf-48a0-9519-ce414b723b86：
    run_id = e8a3c2d8-1f3a-4e26-a4d3-f8d336fd7bf3（succeeded, completed 1/1）
    snapshot_id = 5a31ebf0-2c7b-4224-b301-09eb71d514d5
    engine_model = sandbox-engine_a-v2；竞品A #1（cited）、协研台 #2；trace_count = 2；visibility_score = 60.0
  最新托管语料：
    run_id = 4e8219cd-7d22-4d03-ad6f-2720c7bc820d（succeeded, completed 1/1）
    snapshot_id = 2422eb02-0de1-4201-a253-f27fe5d98937
    engine_model = sandbox-engine_a-v2；协研台 #1（cited）；visibility_score = 100.0
  主应用 GET /internal/health 与 GET /api/v1/internal/health 均为 404（内部端点不暴露）

# 4. 停容器故障验证（禁止静默回退）
docker compose -f D:/homework3/docker-compose.yml stop sandbox-engine
  ENGINE_MODE=http 下 POST /api/v1/runs：
    run_id = 11253a1b-7c1b-441a-940d-1c359cfafe0d
    status = failed, completed_samples = 0, failed_samples = 1
    error_code = SAMPLES_FAILED, error_message = "completed 0/1, failed 1", snapshot_total = 0
docker compose -f D:/homework3/docker-compose.yml start sandbox-engine
```

## 六份契约

1. [DB Schema](docs/contracts/01-db-schema.md)
2. [OpenAPI](docs/contracts/02-openapi.md)
3. [Snapshot JSON Schema](docs/contracts/03-snapshot.schema.json)
4. [Engine Adapter](docs/contracts/04-engine-adapter.md)
5. [LLM Provider](docs/contracts/05-llm-provider.md)
6. [Job 状态机](docs/contracts/06-job-state-machine.md)

规则：先改契约，再改代码；任何返回给用户的 KPI 必须能追溯到 `run_id` / `snapshot_id`。

## 环境偏差（已显式记录）

- Docker Hub 在当前网络不可达，`pgvector/pgvector` 镜像拉不下来；本机使用 `postgres:16`。
- `chunks.embedding`、`brands.aliases`、`snapshots.structured_output` 在 A0/A1 实际用 PostgreSQL `json`（非 `jsonb`）存；Engine/Snapshot 契约不依赖列类型。A2 在拿到 pgvector 扩展后迁移到 `vector(1024)`/`jsonb`。迁移前不得声称已使用 pgvector。
- `psycopg3` 下载超时，A0 使用已安装的 `psycopg2-binary`，驱动 URL 为 `postgresql+psycopg2://`。
- 默认 pip 源缺 `pgvector`；从官方 PyPI 安装时加 `--index-url https://pypi.org/simple`。

## 多智能体协作规则

- 文件所有权边界见 `docs/tasks/`；不要跨目录改别人的文件。
- 禁止在真实链路里写假数字；mock 只允许出现在 `MockEngineAdapter` / `MockLLMProvider` 且必须可识别。
- 敏感看板必须服务端校验工作台与角色；前端隐藏不算权限，越权返回 401/403。
- 不提交 `.env`、密钥、运行时数据。
- 每个波次结束必须：测试通过 + 快照可回溯 + 契约未破坏。

## 下一波

- **A2（已完成）**：`POST /runs`、jobs 状态机、进度/取消/重试/STALE、多采样置信区间、`GET /runs/{id}/snapshots`、漏斗、Alembic 基线。
- **A3（已完成）**：高保真前端接真实 API，监测看板、AI 视角、竞品对比。
- **A4（已完成）**：诊断、循证写作、发稿与复测、归因、托管站/改造包；A4 前端全页面真实 API 联调。
- **A5（已完成）**：登录/登出/me、五类工作台角色、服务端 401/403/跨工作台 404、审计查询与前端登录门/用户区/审计页。
- **A6（最终复验已完成）**：A4/A5/A7 端点独立抽查、401/403/404 矩阵、Agent 确认门与回放 DOM 断言；剩余 skip 与契约措辞见验收矩阵。
- **A7（已完成）**：GEO Agent 编排（计划-执行-观察-反思、确认门、记忆、审计、前端控制台）。
- **A8（已完成）**：容器化沙箱引擎（`ENGINE_MODE=local|http`、内部 `/internal/generate` + `/internal/health`、确定性重排/引用/trace、可选本地 Ollama answer 生成、停容器失败不静默回退）。
- A1/A2/A3/A4/A5/A7/A8 已完成；后续波次不得破坏 A0 基线 60.0 与既有契约。
## 前端演示（A3/A4/A5/A7）

```bash
# 项目根执行；选空闲端口（示例 8012；8002/8003/8005/8011 可能被旧进程占用）
.venv/Scripts/python -m uvicorn app.main:app --app-dir server --host 127.0.0.1 --port 8012
```

- 打开 <http://127.0.0.1:8012/demo/>：`main.py` 在 `/demo` 挂载 `geo-prototype/`（零构建，无需 npm）。
- 通过 `/demo/` 打开时前端同源请求 `/api/v1`；直接双击或起静态服务器时默认请求
  `http://127.0.0.1:8002/api/v1`，可用 `localStorage.geo_api_base` 或 `?api=http://host:port/api/v1` 覆盖。
- 页面数据全部来自真实 API：工作台、问题、run、job 进度、置信区间、漏斗、快照、AI 视角、诊断、品牌事实、草稿、发布/复测/对比/归因、托管站、改造包、渠道计划、Agent 会话/步骤/确认/记忆。
- A4/A5/A7 页面已全部可交互；仅聚合类与管理类页面（排行榜、话题、用户/钱包/引擎配置/API 密钥等）仍为导航占位，不渲染 mock KPI。
- 登录门：未登录访问任何页面都会回到登录页；演示账号见「A5 已验证命令与结果」。顶栏用户区可查看当前角色/工作台并退出登录。
- 顶栏可切换工作台（默认「协研台演示工作台」，可搜索；系统管理员会过滤 QA 历史工作台）与引擎/终端筛选；普通成员只看到自己有权限的工作台。
