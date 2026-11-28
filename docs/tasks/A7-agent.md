# A7 任务卡：GEO Agent 编排 / 确认门 / 记忆 / 回放

## 0. 目标与边界

在 A2 监测与 A4 诊断/写作/发布之上实现 GEO Agent 的“规划-执行-观察-反思”闭环：用户给出目标，Agent 读取工作台记忆与监测数据，按确定性计划调用既有工具；发布、复测、发起监测等写操作暂停等待用户确认；每一步可回放并写审计。Agent 只做编排，不新建指标口径，不手写 KPI，不承诺排名。

## 1. 先读

- 设计 §8（运行模式、工具清单、记忆、约束）、§9.5（Agent 表）、§10（Agent 端点）。
- 契约 01 §2B/§3（不变量 19-22）；契约 02 §3C。
- `server/app/services/{monitoring,diagnosis,drafts,facts,publications,metrics}.py`、`services/auth.py`、`services/audit.py`。

## 2. DB（迁移 0005，只新增）

- `agent_sessions`：user_id、workbench_id、goal、intent、plan、status、pending_step_id、summary、时间戳。
- `agent_steps`：session_id、seq、tool、title、status、requires_confirmation、input/output/observation/decision、时间戳；唯一 `(session_id,seq)`。
- `agent_memories`：workbench_id、memory_type(brand/operations/experience)、content、source_session_id、created_at。
- 不改 A0-A5 表；不填历史数据。

## 3. API

- `POST /api/v1/agent/sessions`：创建并执行到首个确认点；201。
- `GET /api/v1/agent/sessions`：按工作台分页；非系统管理员只看自己发起的会话。
- `GET /api/v1/agent/sessions/{id}`：步骤回放。
- `POST /api/v1/agent/sessions/{id}/messages`：`approve|reject` 确认门；非等待态 409。
- 字段与状态机以契约 02 §3C 为准；会话/步骤状态不得自行增加。

## 4. 工具与权限（逐项服务端校验）

| tool | 权限 | 确认 | 真实来源 |
|---|---|---|---|
| load_memory | read | 否 | agent_memories |
| observe_monitoring | read | 否 | 最新 succeeded run + 指标/漏斗 |
| start_monitor_run | monitor_write | 是 | create_monitor_job + submit_job |
| run_diagnosis | diagnosis_write | 否 | create_diagnosis |
| retrieve_brand_facts | read | 否 | list_facts(active) |
| create_draft | draft_write | 否 | create_draft（生成+核验） |
| verify_draft | draft_write | 否 | verify_draft |
| recommend_channels | read | 否 | 本地规则，不含数字承诺 |
| publish_draft | publish | 是 | create_publication |
| start_retest | publish | 是 | retest_publication |
| compare_retest | read | 否 | build_comparison |
| query_effect_library | read | 否 | agent_memories(experience) |

- 权限不足：步骤 `denied`、会话 `failed`、后续 `skipped`；不得发生该工具的业务写入。
- 确认：先写 `waiting_confirmation` 步骤，不执行业务；`approve` 才执行，`reject` 会话 `cancelled`。
- 每步执行写审计 `agent.tool.<tool>`，`object_type=agent_session`；失败/拒绝同理。
- 会话隔离：显式工作台非成员 403；按会话 id 跨工作台/非发起人 404。

## 5. 规划与观察规则（确定性）

- intent：请求显式值优先；`auto` 按 goal 关键词（复测/对比/实验 → retest；发布/发稿 → publish；写/稿/内容/页面 → write；诊断/问题/原因 → diagnose；否则 full；按此顺序取首个命中）。
- 计划模板见契约 02 §3C；full 为完整闭环，write/diagnose/publish/retest 为子集。
- 无 succeeded run：观察后插入 `start_monitor_run`（确认），其余 `skipped`，会话结束并说明“监测已提交、完成后重新发起”。禁止拿 pending run 算指标。
- 草稿问题：优先诊断首条建议的 question_id，否则取最早问题。
- 无 active 事实：`create_draft` 如实失败并提示导入，不自动造事实。
- 复测异步：`compare_retest` 在未完成时返回 `available=false`，会话 `completed` 并说明稍后再查。
- summary 只能由步骤 output 拼装；无数据时写“无数据”，不补数字。

## 6. 记忆

- 开始时读取品牌/运营/经验各最近 5 条。
- 成功结束写运营记忆（run 指标、诊断最弱关卡）与品牌记忆（事实数/类型）；有真实 delta 才写经验记忆。
- 记忆 content 仅来自工具输出；不写密钥、密码、token。

## 7. 前端（agent 控制台解锁）

- 替换占位页：目标输入 + 快捷目标（全流程/仅诊断/写稿/复测）+ 问题/渠道可选；开始后渲染计划与步骤时间线。
- 等待确认时显示“通过 / 拒绝”卡片；拒绝后明确 cancelled。
- 展示会话历史（当前工作台、本人），点击回放步骤；错误/403/409 明示。
- 不显示 mock KPI；不新增装饰性图表。

## 8. 验收清单

- [x] 迁移 0005 可空库与旧库升级；`alembic heads` 单一 head。
- [x] `test_agent.py`：创建/执行/确认/拒绝/权限不足/未登录/跨工作台/回放/列表/审计（10 passed）。
- [x] 全量 pytest 通过，skip 数与验收矩阵一致（2026-11-18：145 passed / 5 skipped）。
- [x] curl：完整闭环产生真实 publication `005f9aab…`、retest job/run `0436976f…`；summary 与数据库一致。
- [x] 浏览器 DOM 断言：计划时间线、确认门、拒绝、历史回放；401 跳登录仍有（`#/agent` 未登录仅登录页）。
- [x] 文档：README、验收矩阵、契约 01/02 与实现一致；无 mock 数字。

证据（2026-11-18，主控）：
- 迁移 head `0005_a7_agent`；旧库 upgrade 成功；临时空库从 0001 全链路升级到 0005，29 张表，A7 三表与 `agent_steps(session_id,seq)` 唯一约束齐全（临时库已删除）。
- full 会话 `55e6759c…`：前 7 步 success → publish 确认 → approve 发布 → retest 确认 → approve 提交 pending → completed；`compare_retest` 返回 `available=false`。
- reject 会话 `acef157b…`：publish 步骤 cancelled、会话 cancelled；publications total 13→13。
- DOM：计划 10 项、历史 2 条回放、快捷目标 4 个、console 无错误；审计 `agent.tool.*` 逐工具可见且不含密钥。
- 附带修复：A7 权限用例改用专用 QA 编辑用户，避免污染 demo 编辑账号；A5 成员范围断言改为按 DB 成员关系；迁移测试更新为 head 0005 并校验 A7 表。