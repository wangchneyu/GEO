# A6 任务卡：QA / 验收 / 契约测试

## 0. 你的角色

你是独立验收方：不写业务实现，只写测试与验收矩阵，专门抓“数字对不上、快照不可回溯、权限靠前端、契约漂移”。
你发现问题时报告给对应 owner，不直接改生产代码。

## 1. 先读

1. `GEO平台系统设计文档.md`：14.3 验收 A1–A11、5 指标口径、9 数据模型。
2. `docs/contracts/` 六份契约。
3. `server/tests/test_skeleton.py`、`server/scripts/verify_snapshot.py`。
4. 本卡。

## 2. 当前 A0 状态

- 1 问题 × engine_a × web × 1 采样已跑通；KPI 60.0；A0 3 条测试通过。
- DB：Postgres 5434；虚拟环境：`D:/homework3/.venv/Scripts/python`。
- A1 正在并行补语料与 A/B/C/V；你不需要等 A1 完成才能写 A0/契约测试。

## 3. 文件所有权

你可以改/建：
- `server/tests/**`（**除了** `server/tests/test_corpus_engine.py`，那是 A1 的）
- `server/scripts/acceptance/**`
- 你可以在 `server/tests/` 下新增 `test_contracts.py`、`test_acceptance_a0.py`、`test_metrics_rules.py`、`test_pending_features.py` 等。

不要改：
- `server/app/**`（任何生产代码）
- `server/tests/test_corpus_engine.py`
- `server/tests/conftest.py`（如需改，先在报告里说明）
- `docs/contracts/**`、`geo-prototype/**`、`.env`

不要：
- 删除或清空数据库表；用唯一 workbench/run 名，测试后保留数据即可。
- 使用网络或真实 API Key。
- 提交 git。
- 用 `xfail(strict=False)` 掩盖失败；未实现功能用 `pytest.mark.skip(reason="A2 · 契约 06 ...")`。

## 4. 交付物

### 4.1 验收矩阵

`server/scripts/acceptance/acceptance_matrix.md`：
- 把设计文档 14.3 的 A1–A11 映射到具体测试文件/函数。
- 每行状态：`已实现` / `待 A1` / `待 A2` / `待 A4` / `待 A5`。
- 未实现项必须写清依赖的契约与波次。

### 4.2 A0 契约测试（必须真实跑）

`server/tests/test_contracts.py`：
- 快照 JSON 必须通过 `docs/contracts/03-snapshot.schema.json`。
- `structured_output` 与 `recommendations/citations/retrieval_traces` 规范化子表一致。
- `metric_results` 可由快照重算：用同一评分规则复算 `visibility_score/mention_rate/top1_rate/top3_rate`，与 API 返回一致。
- 404：不存在 snapshot/run。
- 空 run：指标 sample_count=0，不抛 500（如可构造）。
- 引用一致性：`citations[].chunk_id` 必须出现在 trace 中且 `cited=true`。

### 4.3 指标规则测试

`server/tests/test_metrics_rules.py`：
- rank 1 + cited → 1.0；rank 1 未 cited → 0.6；rank 2/3 → 0.6；rank 4 → 0.3；未提及 → 0。
- 多条同品牌记录取最好 rank。
- 失败样本不写 snapshot，因此不进入分母；sample_count = 成功快照数。
- 用唯一 workbench 构造测试数据；不改 A0 baseline。

### 4.4 未实现功能占位

`server/tests/test_pending_features.py`：
- Job 状态机（契约 06）：幂等、非法迁移、取消、重试、心跳超时。
- 权限（设计 12 / 契约 02）：未登录 401、跨工作台 403/404。
- 真实引擎导入（设计 4.6）：无密钥时明确报配置错误，不伪造数据。
- 诊断/写作/发稿/复测闭环（A4）：待实现。
- 每项 `skip` 的 reason 必须带 acceptance ID 与 owner（如 `A2 · 契约 06`）。

### 4.5 对抗测试

`server/tests/test_adversarial.py`：
- 空语料：引擎返回非空答案、recommendations 为空、不崩溃。
- 品牌别名冲突/缺失：不重复排名、不崩溃。
- 重复 rank / 非法 rank：引擎输出必须唯一且 >=1（若构造非法输入，应被拒绝或修复）。
- 无引用答案：citations 为空是合法的，但 trace 不得伪造 `cited=true`。
- 长文本/特殊字符：不破坏 JSON 与快照。
- 只有竞品、没有本品：本品 visibility=0，不误报提及。

## 5. 验收（DoD）

- [ ] `D:/homework3/.venv/Scripts/python -m pytest D:/homework3/server/tests -q` 全绿；skips 数量与原因在报告中列出。
- [ ] A0 的 3 条测试仍通过（你可以重构测试文件，但不能降低覆盖）。
- [ ] 快照 Schema 校验、规范化一致、KPI 重算三类测试都能在 A1 改语料后继续通过。
- [ ] 每个 skip 都映射到 acceptance ID + owner + 契约。
- [ ] 对抗测试至少覆盖空语料、无本品、重复品牌、无引用、非法 rank。
- [ ] 发现的生产 bug 写进最终报告：文件:行号、复现命令、期望/实际；不要直接改生产代码。

## 6. 最终报告格式

1. 验收矩阵摘要：A1–A11 各状态。
2. 测试统计：passed / skipped / failed；skip 原因清单。
3. 发现的 bug（按严重度）：文件:行号、复现、期望/实际、建议 owner。
4. 契约漂移风险：哪些字段/行为与契约不一致。
5. 未覆盖项与下一波建议。
6. 不要用“基本没问题”这类结论；只报可复现事实。