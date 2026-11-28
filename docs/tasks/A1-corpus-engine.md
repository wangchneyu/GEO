# A1 任务卡：语料库 + 被测引擎

## 0. 你的角色

你负责“被测世界”的可信度：协研台虚构官网、竞品/第三方语料、入库与分块、embedding、A/B/C/V 四个引擎适配器、检索轨迹。
你不做前端、不做监测 API、不做诊断/写作/发稿、不做权限。

## 1. 先读

1. `GEO平台系统设计文档.md`：4（沙箱引擎）、5（指标）、6.2/6.3（监测与 AI 视角）、15.1（三类别演示数据）。
2. `docs/contracts/01-db-schema.md`、`03-snapshot.schema.json`、`04-engine-adapter.md`、`05-llm-provider.md`。
3. `server/app/services/corpus/__init__.py`、`server/app/services/engine/`、`server/scripts/run_skeleton.py`。
4. 本卡。

## 2. 当前 A0 状态（不要弄坏）

- 已跑通：1 问题 × engine_a × web × 1 采样 → 快照 → KPI。
- 已验证：协研台第 2 位，`visibility_score=60.0`，`mention_rate=100.0`，`top3_rate=100.0`。
- A0 测试：`server/tests/test_skeleton.py` 3 passed。
- DB：Postgres 5434；虚拟环境：`D:/homework3/.venv/Scripts/python`。
- 基线 seed 是 `baseline` 语料版本；**不要修改基线 seed，也不要改 A0 测试的 60.0 期望**。新语料另建 `demo-v2` 版本。

## 3. 文件所有权

你可以改/建：
- `data/demo_site/**`
- `server/app/services/corpus/**`（保留 `ensure_demo_seed(db) -> DemoContext` 与 `load_chunks(db, version_id) -> list[CorpusChunk]` 的签名与语义）
- `server/app/services/engine/**`（保留 `EngineAdapter`、`EngineRequest`、`EngineResult`、`MockEngineAdapter(engine_id)` 兼容）
- `server/scripts/seed/**`
- `server/tests/test_corpus_engine.py`

不要改：
- `server/app/models.py`、`server/app/schemas.py`、`server/app/api/**`、`server/app/main.py`
- `server/app/services/skeleton.py`、`server/app/services/metrics.py`
- `server/tests/test_skeleton.py`、`server/tests/conftest.py`
- `geo-prototype/**`、`docs/contracts/**`、`.env`
- 需要 schema 变更时停下来，在最终报告里写“需要 A0 改 schema”，不要自己改。

## 4. 交付物

### 4.1 协研台虚构站（7 页）

`data/demo_site/` 下建 7 个页面（HTML 或 Markdown，推荐 HTML）：
1. 首页：一句话定位 + 目标用户 + 核心能力。
2. 产品功能：任务、文档、进度、里程碑、统计。
3. 高校课题场景：开题、分工、周会、结题材料。
4. 定价：免费版/团队版/学院版。
5. 客户案例：2–3 个虚构高校课题组案例。
6. 帮助中心 / FAQ：10 个常见问题。
7. 关于我们：团队、理念、联系方式。

要求：
- 品牌统一为「协研台」，别名「协研」「XYT 协作」。
- 内容真实可信，不抄真实品牌；数字要标注“演示数据”。
- 每页 300–800 字；有清晰标题、列表、数字、结论前置，便于结构分。

### 4.2 竞品与第三方语料（至少 14 篇）

- 4 个竞品：竞品A/B/C/D，每个 2 页（官网介绍 + 场景页），`source_type=competitor`。
- 第三方：知乎问答、36氪、芥末堆、少数派、高校BBS、行业报告，至少 6 篇，`source_type=third_party` 或 `qa`/`media`。
- 每篇有 `url`（`https://demo.local/...` 即可）、`title`、`published_at`（不同新鲜度）、`authority`（0–1，人工规则）。
- 竞品A 的权威度/新鲜度要能构造出“竞品A 在 engine_a 领先、协研台在 engine_b 反超”的差异；为 A/B/C 权重差异提供可解释样例。

### 4.3 问题集

`data/demo_site/questions.json`：30 个问题，覆盖场景词/对比词/品牌词/通用词；至少包含 A0 的
`大学生做课题用什么工具管理进度`。只做数据文件与 seed 脚本，不做监测 API。

### 4.4 入库、分块、embedding

- `server/app/services/corpus/ingest.py`：读取 `data/demo_site/`，解析标题/正文/元数据，写 `documents` 与 `chunks`。
- `server/app/services/corpus/chunker.py`：按标题/段落分块；每块 200–500 字；计算 `structure`（标题、列表、数字、表格等信号，0–1）。
- `server/app/services/corpus/embedding.py`：**本地确定性 1024 维 hash embedding**（L2 归一化），标签 `local-hash-v1`；不依赖网络。
  - 允许后续替换为真实 embedding；当前不得声称“语义 embedding 已达到生产质量”。
- `server/scripts/seed/ingest_demo_site.py`：幂等；在现有 demo workbench 下创建/复用 `demo-v2` 语料版本；重复运行不产生重复文档/片段。
- embedding 存入 `chunks.embedding`（JSON list[float]）；不引入 pgvector，不声称已用 pgvector。

### 4.5 引擎

- 保留 `EngineAdapter` 接口与 `EngineResult` 字段；A/B/C/V 由 `MockEngineAdapter(engine_id)` 统一支持（已有权重表）。
- `relevance` 优先用 embedding 余弦；若 embedding 为空，退回现有 bigram 重叠；两种都要把数值写进 trace。
- 终端差异：`web` top_k=5，`app` top_k=3；答案长度不同。
- 品牌排名：按 selected 片段的最高分；同分按 authority、chunk_id 稳定排序。
- V 引擎独立：权重不参与 A/B/C 日常排名；V 只用于验证。
- 所有结果必须能通过 `03-snapshot.schema.json`。

### 4.6 探针脚本

`server/scripts/seed/run_engine_probe.py`：
- 对 A0 问题分别跑 engine_a/b/c/v（web），打印每个引擎的 recommendations、citations 数量、trace 前 3 条特征分数。
- 证明至少一个问题上 A/B/C 的排名或引用不同。
- 输出必须是真实计算结果，不得硬编码。

## 5. 验收（DoD）

- [ ] `D:/homework3/.venv/Scripts/python -m pytest D:/homework3/server/tests -q` 全绿（A0 3 条 + 你新增的测试）。
- [ ] `ingest_demo_site.py` 连续跑两次，文档/片段数量不翻倍。
- [ ] `demo_site` 至少 21 篇文档（7 自有 + 8 竞品 + 6 第三方）。
- [ ] 每个 chunk 有 1024 维 embedding、structure、position。
- [ ] A/B/C/V 四引擎输出均通过 snapshot schema；trace 四项分数可复算排名。
- [ ] A/B/C 至少一个问题结果不同，且差异能由权重解释。
- [ ] A0 的 baseline seed 与 60.0 测试不受影响。
- [ ] 不修改 A0 所有权文件；不提交 git；不使用网络/真实 API Key。

## 6. 最终报告格式

1. 改了哪些文件（按目录）。
2. 语料统计：文档数、片段数、来源类型分布、embedding 维度。
3. 探针输出摘要：A/B/C/V 的排名差异与原因。
4. 测试命令与结果（pass 数、skip 数）。
5. 已知限制/需要 A0 或后续波次处理的事。
6. 如果发现契约冲突，写清文件与行号，不要擅自改契约。