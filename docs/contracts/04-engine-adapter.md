# 契约 04：Engine Adapter（v0.2 / A8）

> 目的：让“被测引擎”可替换、可解释、可单测；优化器只看到答案与结构化结果，不碰引擎内部实现。
> A0 已实现 `MockEngineAdapter`；A1 补齐 A/B/C/V 与真实引擎适配器；A8 增加容器化沙箱引擎与内部 HTTP 适配器（见 §7）。

## 1. 接口

```python
class EngineAdapter(Protocol):
    engine_id: str

    def generate(self, request: EngineRequest) -> EngineResult:
        ...
```

### EngineRequest

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| question | str | 是 | 监控问题原文 |
| engine_id | str | 是 | engine_a / engine_b / engine_c / engine_v |
| terminal | "web" \| "app" | 是 | 终端；影响候选数与答案长度 |
| sample_index | int | 是 | 同格采样序号，>=0；用于确定性 mock |
| top_k | int | 是 | 候选片段上限；A0 为 5 |
| chunks | list[CorpusChunk] | 是 | 当前语料版本的候选片段 |
| brand_aliases | dict[str, list[str]] | 是 | 标准品牌名 → 别名；用于品牌归一 |

`CorpusChunk`：`chunk_id`、`document_id`、`text`、`source_type`、`authority`、`structure`、`embedding?`、`published_at`、`url`、`title`。`embedding` 只供本地适配器复用入库向量，不进入 HTTP 响应。

### EngineResult

| 字段 | 类型 | 说明 |
|---|---|---|
| answer | str | 生成答案；必须能独立阅读 |
| recommendations | list[RecommendationItem] | 品牌推荐；rank 从 1 开始，同结果内唯一 |
| citations | list[CitationItem] | 答案实际引用的片段；可空 |
| trace | list[TraceItem] | 所有进入候选集的片段及四项特征分数 |
| engine_id | str | 回填请求的 engine_id |
| engine_model | str | 模型/规则版本，如 `mock-engine-a-v1` |
| structured_version | "snapshot.v1" | 契约版本 |

`RecommendationItem`：`brand`、`rank`、`cited`、`sentiment`。
`CitationItem`：`document_id`、`chunk_id`、`quote`、`document_title?`、`document_url?`。
`TraceItem`：`chunk_id`、`relevance`、`authority`、`freshness`、`structure`、`selected`、`cited`、`chunk_text?`、`document_title?`、`document_url?`。

## 2. 引擎配置（权重冻结）

| 引擎 | 定位 | authority | relevance | freshness | structure |
|---|---|---:|---:|---:|---:|
| engine_a | 权威型 | 0.50 | 0.30 | 0.10 | 0.10 |
| engine_b | 时效型 | 0.20 | 0.25 | 0.40 | 0.15 |
| engine_c | 语义型 | 0.20 | 0.55 | 0.10 | 0.15 |
| engine_v | 独立验证型 | 0.30 | 0.30 | 0.20 | 0.20 |

- 分数 = Σ(权重 × 特征)，特征均在 0–1。
- `freshness`：30 天内 1.0；90 天内 0.8；更早 0.6；无日期 0.5。
- `relevance`：问题与片段的相关度；A1 可用 embedding 余弦或词法重叠，但必须在 trace 中留下数值。
- `structure`：标题/列表/表格/数字等结构信号；由语料入库时计算并存入 `chunks.structure`。
- 终端：`web` 取 top_k=5，答案可列 3–5 个品牌；`app` 取 top_k=3，答案更短，最多列 3 个品牌。
- 同分排序：authority 高者优先；再按 `chunk_id` 字典序，保证可复现。

## 3. 品牌排名与引用规则

1. 只看 `selected=true` 的片段；品牌别名命中即视为被提及。
2. 每个品牌取其最高分片段的排名作为品牌排名；按最高分降序，1 为第一。
3. 答案引用优先取排名第 1 品牌的最高分片段（top 1；A1 实现 1 条，契约允许 1–2 条）；该片段不可用时退回 selected 首条。被引用片段命中别名的品牌均 `cited=true`，不要求命中其最高分片段。
4. 空文本片段不得进入候选；引用 `quote` 必须非空（契约 03 `minLength=1`）。
5. 未进入 selected 的品牌不得出现在 recommendations 中。
6. `sentiment` 由规则或 LLM 判定；A0 统一 `neutral`，A1 起可细化，但必须可追溯到答案文本。

## 4. 隔离原则（硬约束）

- 诊断、写作、发稿模块只能读 `answer`、`recommendations`、`citations`；不得直接调用引擎内部打分函数或读取 trace 来“倒推优化”。
- trace 只服务于 AI 视角/可解释性展示，不得用于自动改写引擎权重。
- 验证引擎 V 的权重与 A/B/C 独立；V 不参与日常监测排名。
- 引擎内部实现（检索、rerank、生成）不通过公开 API 暴露；A8 容器化实现只允许在私网/回环地址提供内部端点 `POST /internal/generate`，见 §7。

## 5. 错误

```python
class EngineError(Exception):
    code: str          # INPUT_INVALID / TIMEOUT / UPSTREAM / FORMAT
    message: str
    retryable: bool
```

- 失败样本不写 snapshot；run 记录失败数与错误摘要。
- 任何异常不得返回“看起来成功”的空答案；空答案视为 FORMAT 错误。
- 真实引擎适配器必须把官方 API 的响应归一化为同一 `EngineResult`，不得把供应商原始 JSON 直接塞进 `structured_output`。

## 6. A1 交付清单（DoD）

- [x] A/B/C/V 四个 adapter 均可由同一 `EngineAdapter` 接口调用。
- [x] A0 的 `MockEngineAdapter("engine_a")` 行为保持兼容，skeleton 测试不红。
- [x] 每个结果通过 `03-snapshot.schema.json` 校验。
- [x] trace 的四项分数与最终排名可由测试复算。
- [x] 同分/空语料/缺日期/别名冲突有测试。
- [x] 真实引擎适配器至少有一个“手动导入”实现；无密钥时不得阻塞演示。
- [x] 不修改 `server/app/models.py`、`server/app/api/`、`geo-prototype/`；需要 schema 变更先找 A0。

## 7. 容器化沙箱引擎（A8）

### 7.1 拓扑与边界

```text
FastAPI 主应用（监测 job）
  └─ HttpEngineAdapter（ENGINE_MODE=http）
       └─ 内部 HTTP：POST /internal/generate
            └─ sandbox-engine 容器（Docker，仅私网/回环）
                 ├─ 确定性检索 / 重排 / 品牌排名 / 引用 / trace（契约 04 §2/§3）
                 └─ 可选：容器侧本地 LLM 只生成 answer 正文
```

- 内部端点只允许绑定回环或 Docker 私网；不挂载到主应用 `/api/v1`，不经过公网入口。
- `HttpEngineAdapter` 与本地适配器返回同一个 `EngineResult`；调用方（job/diagnosis 等）无感知。
- 优化、诊断、写作仍只能读 `answer`、`recommendations`、`citations`；trace 仍只供 AI 视角展示。
- 容器服务不持有数据库连接，不写业务表；只做纯函数式生成。

### 7.2 内部协议

`POST /internal/generate`

- 请求体：`EngineRequest`（§1，含 chunks 与 brand_aliases）。
- 成功 200：`EngineResult`（§1）；必须通过 Pydantic 与服务端一致性校验。
- 错误：`{"detail":{"code":"INPUT_INVALID|TIMEOUT|UPSTREAM|FORMAT","message":"...","retryable":true|false}}`，HTTP 状态码 `422/504/502/500`。
- 响应中的 `engine_id` 必须等于请求；`answer` 不得为空；`structured_version` 必须为 `snapshot.v1`。
- `GET /internal/health` 返回 `{status, generation_mode, model, ollama_reachable}`；不得返回任何密钥。

### 7.3 生成模式与可复算性

- 检索、重排权重、候选上限、同分规则、品牌排名、引用规则、trace 四项分数始终由 §2/§3 的确定性逻辑计算，**不交给生成模型**。
- `SANDBOX_LLM_ENABLED=0`（默认）：answer 由确定性模板生成，`engine_model=sandbox-{engine_id}-v2`。
- `SANDBOX_LLM_ENABLED=1`：仅 answer 正文由容器侧 LLM 生成；推荐、引用和 trace 仍来自确定性 RAG 检索/重排结果；`SANDBOX_LLM_PROVIDER` 支持 `ollama`（本地）与 `openai_compatible`（如 DeepSeek API）；`engine_model` 记录实际 provider/model，如 `sandbox-engine_a-ollama-qwen2.5:3b` 或 `sandbox-engine_a-deepseek-deepseek-chat`。
- LLM 答案必须按给定顺序提及全部推荐品牌；不满足则带错误提示重试一次，仍失败抛 `FORMAT`，不得把不完整答案写成成功。
- 模型输出不得改变推荐排名或 trace；KPI 只从结构化推荐与快照计算，不解析 answer 文本。
- 容器不可达、超时、格式错误时样本失败，不写快照，**不得静默回退**到本地 mock 适配器。

### 7.4 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `ENGINE_MODE` | `local` | `local` 用进程内确定性适配器；`http` 走容器化沙箱引擎 |
| `SANDBOX_ENGINE_URL` | `http://127.0.0.1:8100` | 内部服务地址 |
| `SANDBOX_ENGINE_TIMEOUT_SECONDS` | `90` | 单样本生成超时（含本地模型） |
| `SANDBOX_LLM_ENABLED` | `0` | 容器内是否启用 LLM 生成 answer（`0`=模板，`1`=RAG检索+LLM生成） |
| `SANDBOX_LLM_PROVIDER` | `ollama` | `ollama` 或 `openai_compatible`（支持 DeepSeek `https://api.deepseek.com/v1`） |
| `SANDBOX_LLM_MODEL` | `qwen2.5:3b` | 模型名（`openai_compatible` 下默认 `deepseek-chat`） |
| `SANDBOX_LLM_BASE_URL` | 按 provider | `openai_compatible` 读此项或回退 `LLM_BASE_URL` |
| `SANDBOX_LLM_API_KEY` | `""` | `openai_compatible` 密钥（回退 `LLM_API_KEY`，不写入健康检查与日志） |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | `ollama` 默认指向 compose 的 `ollama` 服务 |

测试默认 `ENGINE_MODE=local`、`SANDBOX_LLM_ENABLED=0`，不要求 Docker；容器链路通过单元测试（fake transport）与可选真实容器验收覆盖。

### 7.5 A8 交付清单（DoD）

- [x] `HttpEngineAdapter` 与本地适配器同契约，成功/超时/坏 JSON/空答案均有测试。
- [x] 内部服务对 `EngineRequest` 校验，返回同一 `EngineResult`；健康检查不泄露配置密钥。
- [x] Docker 镜像可从本机已有基础镜像构建；compose 只暴露私网/回环端口。
- [x] 容器模式下真实监测 run 落库快照，`engine_model` 可识别为容器沙箱，trace 分数可复算。
- [x] 停容器后样本失败且无快照，不出现静默回退或伪造结果。
- [x] README、验收矩阵与任务卡记录真实命令与结果。

## 8. 真实引擎适配器与人工导入（A11）

- `RealEngineAdapter(engine_id, *, api_key=None, base_url=None, model=None, transport=None)`：
  - `ENGINE_MODE=real` 时由 `get_engine_adapter(engine_id)` 构造。
  - 无 `REAL_ENGINE_API_KEY`（且未显式传入 `api_key`）时调用 `generate()` 必须立即抛出 `EngineError("CONFIG_MISSING", "REAL_ENGINE_API_KEY is not configured", retryable=False)`，不得静默回退到 mock 或返回伪造回答。
  - 有密钥时调用 OpenAI 兼容 `/chat/completions`，将回答文本按 `request.brand_aliases` 首次出现顺序归一化为 `RecommendationItem`（rank 从 1 递增），引用与候选片段映射为 `CitationItem`（无匹配时不伪造检索 trace，`trace=[]`），返回符合契约 03 的 `EngineResult`。
- `ManualImportEngineAdapter(engine_id)` 与人工导入归一化：
  - 将人工采集的网页端/APP 端原始回答文本与可选引用 URL 归一化为同一 `EngineResult`（`engine_model="manual-import-{engine_id}-v1"`，`trace=[]`），并可落库为真实 `monitoring_runs` + `snapshots` + `metric_results`（见契约 02 §3D）。