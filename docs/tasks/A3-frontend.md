# A3 任务卡：高保真前端接真实 API

## 0. 你的角色

你是 A3 前端 owner。目标：把现有 `geo-prototype/`（原生 JS 高保真原型）接到已经跑通的 A0/A1/A2 API，交付一条**可真实演示**的链路：

> 选工作台 → 看问题集 → 发起监测 run → 看 job 进度 → 看本品指标/区间/漏斗 → 点数字进快照 → 看回答解剖、片段热力图、竞品并排对比。

禁止用假数字撑页面。没有后端数据支撑的页面必须隐藏或明确标注“未接入”，不得继续显示原型 mock KPI。

## 1. 先读

1. `GEO平台系统设计文档.md` §7.1（AI 视角）、§11（页面清单）、§14.3（A3/A5 验收）、§12（权限）。
2. `docs/contracts/02-openapi.md`（A2 已实现端点 + A3 新增 `/workbenches`）。
3. `docs/contracts/03-snapshot.schema.json`、`06-job-state-machine.md`。
4. `geo-prototype/index.html`、`js/app.js`、`js/routes.js`、`js/data-monitor.js`、`js/views-monitor.js`、`js/data-snapshot.js`、`js/views-snapshot.js`、`js/data-aiview.js`、`js/views-aiview.js`。
5. `server/app/api/`、`server/app/schemas.py` 的返回字段；`server/scripts/run_monitoring.py` 是真实数据样例。

当前服务：新代码在 `http://127.0.0.1:8002`；旧 8001 可能仍是 A0 版本，不要用它验收。
Postgres 5434；Python `D:/homework3/.venv/Scripts/python`。

## 2. 文件所有权

你可以改/建：
- `geo-prototype/**`（全部）
- `server/app/main.py`：**只允许**新增 `/demo` 静态挂载与必要 import
- `README.md`：**只允许**追加“前端演示”启动说明

不要改：
- `server/app/api/**`、`server/app/services/**`、`server/app/models.py`、`server/app/schemas.py`
- `server/migrations/**`、`server/tests/**`
- `docs/contracts/**`、`.env`、数据库历史数据
- 其他任务卡

发现 API 缺字段/行为不符：不要自己改后端，写进最终报告（文件:行号 + 复现 + 期望/实际），由主控决定。

## 3. 运行方式（必须实现）

在 `server/app/main.py` 末尾挂载：

```python
from pathlib import Path
from fastapi.staticfiles import StaticFiles

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "geo-prototype"
app.mount("/demo", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="demo")
```

验收 URL：`http://127.0.0.1:8002/demo/`（hash 路由可带 `#/monitor-rank`）。
API base 自动判定：
- 页面由 `/demo` 提供时：`/api/v1`（同源，避免 CORS）。
- 直接打开 `file://` 或独立静态服务器时：默认 `http://127.0.0.1:8002/api/v1`；允许 `localStorage.geo_api_base` 与 `?api=` 覆盖。
- 所有请求统一走 `geo-prototype/js/api.js`，禁止各视图散落 `fetch`。
- 错误体 `{"detail": "..."}` 必须显示为页面错误条/Toast，不允许静默失败。

## 4. 必做页面与真实数据映射

### 4.1 工作台选择 / 顶栏
- `GET /api/v1/workbenches?limit=100`：真实工作台列表；默认选中“协研台演示工作台”。测试库会累积 `QA...` 工作台，界面上过滤掉名称以 `QA` 开头的项。
- 当前工作台持久化到 localStorage；切换后刷新所有数据。
- 顶栏品牌下拉改为工作台选择；引擎 A/B/C/V、终端 web/app 映射真实筛选。
- 删除或隐藏假“近 7 日/今日”、假负面预警、假用户“王运营”；改为“演示模式 · 未接鉴权（A5）”。
- 时间筛选没有后端聚合能力前不得显示假趋势，直接隐藏。

### 4.2 首页看板
数据源：
- `GET /api/v1/runs?workbench_id=...&limit=10`：最近 run 列表/状态/进度。
- 选中 run 后 `GET /api/v1/runs/{run_id}`、`GET /api/v1/runs/{run_id}/metrics?dimension=all`、`GET /api/v1/runs/{run_id}/funnel`。
- 没有 run 时显示空状态 + “发起首次监测”，不得回退 mock 数字。
展示：四项指标（visibility/mention/top1/top3）数值 + 95% 区间 + `sample_count`、漏斗 recall/conversion、run 状态与失败原因。每条指标卡必须能跳转对应 run 的快照列表或显示 run_id。

### 4.3 排名监测 / 问题集
- `GET /api/v1/questions?workbench_id=...` 分页 + intent 过滤；真实 30 题。
- `POST /api/v1/questions` 新建；`POST /api/v1/questions/import` 批量导入（textarea：每行“问题|意图”，或 JSON 文件）。
- “发起监测”弹窗：多选问题（默认第一题）、引擎 A/B/C、终端 web/app、采样 1–10；`POST /api/v1/runs` 带 `Idempotency-Key`。
- 提交后跳转 run 详情并轮询 `GET /api/v1/jobs/{job_id}`（1s，终态停止），显示进度条、completed/failed/total、错误码/错误信息，提供取消/重试按钮（`POST /api/v1/jobs/{id}/cancel|retry`）。
- 排名表“本品排名”等列只能来自该 run 的 `GET /runs/{id}/snapshots`，不得用 mock 排名或假波动。

### 4.4 快照中心
- run 选择 + `GET /api/v1/runs/{run_id}/snapshots?engine=&terminal=&question_id=` 分页列表。
- 点击行 `GET /api/v1/snapshots/{snapshot_id}` 展示完整回答、推荐列表、引用（标题/URL/quote）、检索轨迹。
- 不存在的 run/snapshot 进入 404 空状态；加载中显示骨架；不得残留上一条快照数据。
- 导出的 JSON 必须是当前 API 响应原文，不得前端拼假字段。

### 4.5 AI 视角（A5 验收）
基于选中的真实快照：
1. **回答解剖**：answer、recommendations（rank/brand/cited/sentiment）、citations、trace；标注本品与竞品。
2. **片段召回热力图**：用 `trace[]` 的真实 `chunk_text/document_title/document_url/selected/cited` 按文档分组渲染：绿色=最终引用，橙色=召回未引用，灰色=未召回；没有页面全文就不要伪造段落，标题写“片段召回热力图”。
3. **竞品并排对比**：同一问题下，选本品最佳引用片段与排名最高竞品的引用片段并排；片段只能来自 citations/quote 或 trace.chunk_text。找不到就显示“暂无引用片段”，不得写死 mock 文案。
4. 保留隔离提示条：轨迹仅供人工分析，不进入诊断/写作输入。

### 4.6 竞品监测
- 选定 run + 问题，用 `GET /runs/{id}/snapshots` 过滤该问题，再逐条取快照详情；从 recommendations 聚合每个品牌的 mention/rank/cited（最多 100 条快照，显示截断提示）。
- 无数据时空状态；不得用 `data-monitor.js` 的假竞品数字。

### 4.7 未接后端页面
诊断、写作、发稿、归因、Agent、管理、电商等页面：
- 侧栏保留分组可以，但入口置灰并显示“A4/A5/A7 接入后开放”占位页；不得渲染 mock KPI/图表。
- 快照、AI 视角、排名监测、问题集、看板必须 100% 真实 API。
- 删除或隔离 `data-*.js` 中不再使用的 mock 数据；不要全局用 `D.perturb` 造数。

## 5. 技术约束

- 保持零构建的原生 JS + 现有 CSS，不引入 Vue/Vite/图表库重写；可以新增 `js/api.js`、`js/state.js`（或等价）并按需改 `index.html` 脚本顺序。
- 现有视图是同步返回 HTML 字符串；允许把 `app.js` 渲染改为支持 Promise + loading/error，但不要重写路由体系。
- 轮询必须可停止：切换页面/工作台后旧请求结果不得覆盖新页面（用请求序号或 abort）。
- XSS：所有 API 文本必须 `U.esc`；URL 用 `encodeURIComponent`；禁止 `innerHTML` 直接拼未转义答案。
- 视觉：业务页减法，复用现有设计 token；不要加扫光/循环装饰/假指标卡。登录页 A5 再做。
- 无后端字段时用空状态，不猜测。

## 6. 验收（DoD）

- [ ] `http://127.0.0.1:8002/demo/` 可打开，控制台无报错；API base 同源。
- [ ] 工作台切换、问题集加载、发起 run、进度轮询、取消/重试可见且真实。
- [ ] 首页 KPI 与 `run_monitoring.py`/API 返回一致；区间和 sample_count 来自 API。
- [ ] 快照列表 → 详情可点通；AI 视角三块使用真实快照字段。
- [ ] 竞品监测不含 mock 数据；空数据有空状态。
- [ ] 未接页面明确置灰/占位，不展示假数字。
- [ ] 至少用真实浏览器（browser-use 或等价）走一遍：选工作台 → 发起 1 题×engine_b×web×1 → 看进度 → KPI → 快照 → AI 视角；报告里给出 URL、run_id、快照 id、DOM/文本断言。
- [ ] 不修改 A2 测试；不改契约；不提交 git；不清理数据库。
- [ ] 最终报告：改了哪些文件、页面↔端点映射、真实浏览器验证证据、未完成项、发现的 API 问题。

## 7. 交付报告格式

1. 已完成页面清单与对应 API。
2. 真实浏览器验证记录（URL、run_id、snapshot_id、看到的数字）。
3. 改动文件列表。
4. 未接入页面处理方式。
5. 发现的后端缺口（如有）与建议 owner。
6. 不得只写“已接入”，必须给可复现命令/断言。