# 契约 05：LLM Provider（v0.2 / A4）

> 目的：把“模型调用”关进一个可替换、可计量、可 mock 的适配器；业务代码不直接依赖任何厂商 SDK。
> A0 只交付接口与 mock；A1/A2/A4 通过同一接口调用。

## 1. 接口

```python
class LLMProvider(Protocol):
    def chat(
        self,
        messages: list[Message],
        response_schema: dict | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        ...

    def embed(self, texts: list[str]) -> list[list[float]]:
        ...
```

`Message`：`{"role": "system" | "user" | "assistant", "content": str}`。
`LLMResponse`：`text`、`parsed`（当 `response_schema` 存在时为 dict，否则 None）、`model`、`usage`（prompt_tokens / completion_tokens）、`latency_ms`。

## 2. 适配器

- `OpenAICompatibleProvider`：`base_url`、`api_key`、`model` 全部来自环境变量；兼容 GLM/DeepSeek/OpenAI 等 OpenAI 格式端点。
- `MockLLMProvider`：确定性输出；用于 A0/A1 测试、无密钥演示、离线验收。
- 业务代码只 import `LLMProvider` 与工厂 `get_llm_provider()`；禁止在 service 里直接 `import openai` / `requests` 调厂商。
- 换供应商只改工厂与环境变量，不改业务代码；这是“可替换采集层”的一部分。

## 3. 结构化输出

1. 调用方传 JSON Schema；Provider 负责把 schema 传给模型（若厂商支持 response_format/json_schema），否则在 prompt 中附带 schema。
2. 拿到文本后必须 `json.loads` 并用 `jsonschema` 或 Pydantic 校验；校验失败重试，最多 2 次。
3. 重试仍失败：抛 `LLMFormatError`，不得把半成品当成功结果写入快照。
4. 模型返回的解释性文字不得混入 JSON；解析失败按格式错误处理。
5. 所有 LLM 生成内容进入快照/草稿时，必须保留 `model` 与 `usage`，便于复核与成本统计。

## 4. 错误与重试

| 错误 | 重试 | 说明 |
|---|---|---|
| 超时 / 连接失败 / 429 / 5xx | 是，指数退避，最多 3 次 | 记录每次尝试 |
| 400 / 401 / 403 / 404 | 否 | 配置或权限问题，直接失败 |
| JSON 校验失败 | 是，最多 2 次 | 第二次附带错误位置 |
| 内容为空 | 是，最多 2 次 | 仍空则 `LLMFormatError` |

## 5. 成本与安全

- 每次调用记录：provider、model、prompt_tokens、completion_tokens、latency_ms、调用点（`call_site`）。
- 单次 run 设置 LLM 调用上限与 token 上限；超限中止并报错，不得静默降级。
- API Key 只从环境变量读取，不写入代码、日志、快照、数据库。
- 日志中不得出现完整 prompt 中的用户隐私/密钥；需要排查时用哈希或截断。
- 并发：Provider 自身不假设线程安全；由任务队列控制并发。

## 6. A4 实现约定

### 6.1 工厂与环境变量

`get_llm_provider()` 按 `LLM_PROVIDER` 选择：

| `LLM_PROVIDER` | 实现 | 行为 |
|---|---|---|
| `mock`（默认） | `MockLLMProvider` | 确定性、无网络；`model=mock-geo-1` |
| `openai_compatible` | `OpenAICompatibleProvider` | `base_url/api_key/model` 来自环境变量 |

环境变量：`LLM_PROVIDER`、`LLM_MODEL`、`LLM_BASE_URL`、`LLM_API_KEY`（可选 `LLM_TIMEOUT_SECONDS`、`LLM_MAX_RETRIES`）。无密钥时工厂不得抛错；第一次 `chat/embed` 调用必须抛 `LLMConfigError`（明确提示缺哪个变量），且不得写草稿/快照。API Key 不得写入日志、数据库或响应。

### 6.2 OpenAI 兼容适配器

- `chat`：`POST {base_url}/chat/completions`，OpenAI 消息格式；有 `response_schema` 时优先用 `response_format={"type":"json_object"}` 或 json_schema（端点支持时），否则在 system prompt 附 schema。
- `embed`：`POST {base_url}/embeddings`，返回 `list[list[float]]`；A4 业务默认不依赖该接口（检索仍用 A1 本地 hash 向量）。
- 超时/429/5xx 重试最多 3 次，指数退避；400/401/403/404 直接失败；JSON 校验失败最多 2 次。
- 所有响应记录 `provider/model/prompt_tokens/completion_tokens/latency_ms` 到 `LLMResponse.usage/latency_ms`；业务把 `model/usage` 写入 `drafts`。

### 6.3 MockLLMProvider

- 输入 facts 与问题；输出确定性结构 `{title, sections:[{heading, sentences:[{text, fact_ids:[]}]}]}`。
- 6–10 句，包含问题关键词与品牌名；只使用 facts 中出现的数字，不编造数字；相同输入必须产生相同输出。
- `model="mock-geo-1"`；usage 用可解释的小数字（如按字符数估算），不得写成真实 API 用量。
- 支持被测试直接注入：`MockLLMProvider(responses=[...])` 或等价方式，以便构造 unsupported/forbidden 句、坏 JSON、空内容、超时。

### 6.4 草稿生成与核验的调用边界

- 业务层只 import `LLMProvider`/工厂；不得 in service 直接 `import openai`/`requests` 调厂商。
- 生成失败不得落半成品草稿；核验（分句、事实匹配、数字一致、禁用词）是程序逻辑，不由 LLM 判定。
- `call_site` 固定为 `draft_generate` / `draft_rewrite`，便于成本统计。

## 7. A0/A1 交付清单（DoD）

- [ ] `MockLLMProvider` 可注入，测试不依赖网络。
- [ ] `OpenAICompatibleProvider` 至少支持 `chat` 与 `embed`；无密钥时启动不报错，调用时明确报配置错误。
- [ ] 结构化输出失败路径有测试（坏 JSON、空内容、超时）。
- [ ] 所有调用有 usage/latency 日志；不记录密钥。
- [ ] 业务代码无厂商 SDK 直连。
- [ ] 换 provider 只需改 `.env` 与工厂，不改 service。