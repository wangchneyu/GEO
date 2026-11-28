# 契约 01：数据库 Schema（v0.4 / A4 + A5）

> 可执行事实源：`server/app/models.py`（SQLAlchemy 2.0）。
> 本文件解释表、不变量与迁移边界；若两者冲突，以 `models.py` 为准并在同一 PR 修正本文档。
> A2 起 schema 由 Alembic 管理（`server/migrations/`），`init_db` 只做连通性检查，不再 `create_all`。

## 1. 全局约定

- 主键：`String(36)`，UUID4 字符串；由应用生成，不依赖数据库扩展。
- 时间：全部 UTC，`TIMESTAMP WITH TIME ZONE`。
- 命名：表名 snake_case 复数；字段 snake_case。
- 品牌隔离：除全局配置外，所有业务数据必须能追溯到 `workbench_id`；跨工作台读取必须返回 404/403，不能靠前端隐藏。
- 快照只追加：`snapshots` 及其子表不允许原地改答案；重跑生成新 run / 新 snapshot。
- 指标可重算：`metric_results` 必须能由 `snapshots` 重新计算；禁止手工写入或前端伪造。
- 语料版本不可变：发布新语料生成新的 `corpus_versions` 行，旧版本保留。

## 2. 表

### workbenches
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| name | varchar(200) unique | 工作台名称 |
| created_at | timestamptz | |

### brands
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK → workbenches.id | |
| name | varchar(120) | 标准实体名 |
| aliases | jsonb（A0/A1 实际为 json） | `["协研台","协研"]` |
| is_self | boolean | 本品 / 竞品 |
| created_at | timestamptz | |

索引：`(workbench_id, name)` 唯一。

### corpus_versions
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK | |
| name | varchar(120) | 如 `baseline`、`v2-补充第三方信源` |
| parent_id | varchar(36) FK → corpus_versions.id，nullable | 版本谱系 |
| reason | text | 变更原因；发布时必填 |
| created_at | timestamptz | |

### documents
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| version_id | varchar(36) FK → corpus_versions.id | |
| url | text | 原始网页 URL |
| title | text | |
| source_type | varchar(32) | owned / competitor / third_party / qa / media |
| authority | double | 0–1，建库时人工或规则赋值 |
| published_at | timestamptz，nullable | 用于新鲜度 |
| content | text | 原始正文 |
| created_at | timestamptz | |

### chunks
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| document_id | varchar(36) FK → documents.id | |
| text | text | 可检索片段 |
| position | integer | 文档内顺序 |
| structure | double | 0–1，结构清晰度 |
| embedding | jsonb，nullable（A0/A1 实际为 json） | `list[float]`；目标 `vector(1024)`，见 §4 |
| created_at | timestamptz | |

索引：`(document_id, position)`。

### questions
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK | |
| text | text | 监控问题 |
| intent | varchar(32) | 场景词 / 对比词 / 品牌词 / 通用词 |
| is_benchmark | boolean | 是否为核心 Benchmark 固定巡检题（默认 false） |
| created_at | timestamptz | |

索引：`(workbench_id)`；A2 增加唯一约束 `uq_question_workbench_text (workbench_id, text)`（迁移 0002，迁移前已核对 0 重复）。

### monitoring_runs
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK | |
| corpus_version_id | varchar(36) FK | 本次测量使用的语料版本 |
| status | varchar(20) | pending / running / succeeded / failed / cancelled |
| total_samples | integer | 计划样本数 |
| completed_samples | integer | 成功样本数 |
| created_at / started_at / finished_at | timestamptz | |
| error | text，nullable | 失败摘要 |

索引：`(workbench_id, created_at)`、`status`。

> A2 起 `POST /runs` 创建的 run 与 `jobs` 一一对应，**`monitoring_runs.id == jobs.id`**；不新增 `monitoring_runs.job_id` 列。A0 skeleton 产生的 run 没有 job（API 返回 `job_id=null`）。`monitoring_runs.completed_samples` 只统计成功快照，失败样本数记录在 `jobs.failed`。

### snapshots
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| run_id | varchar(36) FK → monitoring_runs.id | |
| question_id | varchar(36) FK → questions.id | |
| engine | varchar(32) | engine_a / engine_b / engine_c / engine_v |
| terminal | varchar(8) | web / app |
| sample_index | integer | 同格多次采样序号；从 0 开始 |
| answer | text | 引擎原始答案 |
| structured_output | jsonb（A0/A1 实际为 json） | 完整结构化结果，遵循 `03-snapshot.schema.json` |
| created_at | timestamptz | |

唯一约束：`(run_id, question_id, engine, terminal, sample_index)`。
索引：`run_id`、`(question_id, engine, terminal)`。

### recommendations
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| snapshot_id | varchar(36) FK → snapshots.id | |
| brand_name | varchar(120) | 归一后的标准实体名 |
| rank | integer | 1 = 首位；同快照内唯一 |
| cited | boolean | 该品牌相关片段是否被答案引用 |
| sentiment | varchar(16) | positive / neutral / negative |

索引：`(snapshot_id, rank)`。

### citations
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| snapshot_id | varchar(36) FK | |
| document_id | varchar(36) FK → documents.id | |
| chunk_id | varchar(36) FK → chunks.id | |
| quote | text | 答案中引用/依据的原句 |

### retrieval_traces
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| snapshot_id | varchar(36) FK | |
| chunk_id | varchar(36) FK → chunks.id | |
| relevance | double | 0–1 |
| authority | double | 0–1 |
| freshness | double | 0–1 |
| structure | double | 0–1 |
| selected | boolean | 是否进入候选集 |
| cited | boolean | 是否被最终答案引用 |

索引：`(snapshot_id, selected)`。

### metric_results
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| run_id | varchar(36) FK | |
| brand_name | varchar(120) | |
| dimension | varchar(40) | all / engine:engine_a / terminal:web |
| metric_name | varchar(60) | visibility_score / mention_rate / top1_rate / top3_rate |
| value | double | 0–100 |
| ci_low / ci_high | double | 置信区间；A0 单样本时等于 value |
| sample_count | integer | 参与计算的**成功**快照数 |
| created_at | timestamptz | |

唯一约束：`(run_id, brand_name, dimension, metric_name)`。

### jobs
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | 与 `monitoring_runs.id` 相同（monitor_run） |
| type | varchar(32) | `monitor_run`（A2 唯一实现类型；其他类型只保留字段） |
| workbench_id | varchar(36) FK → workbenches.id | 服务端权限过滤 |
| status | varchar(20) | pending / running / succeeded / failed / cancelled |
| progress | integer | 0–100，由 completed/failed/total 计算，不手工填 |
| total | integer | 计划样本数 |
| completed | integer | 成功样本数 |
| failed | integer | 失败样本数 |
| attempts | integer | 当前 attempt 序号，创建为 1，每次 retry +1 |
| max_attempts | integer | 默认 3，范围 1–5 |
| idempotency_key | varchar(200)，nullable | 同工作台内唯一；NULL 不冲突 |
| error_code / error_message | varchar(64) / text，nullable | 失败摘要；STALE 时 code=STALE |
| created_at / started_at / finished_at / heartbeat_at | timestamptz，nullable（created 非空） | 心跳口径见契约 06 §4 |
| payload | jsonb（A2 实际为 json） | 任务参数快照：question_ids/engines/terminals/samples/corpus_version_id；不含密钥 |

唯一约束：`uq_job_workbench_idempotency (workbench_id, idempotency_key)`。
索引：`workbench_id`、`status`。

### job_events
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| job_id | varchar(36) FK → jobs.id | |
| from_status | varchar(20)，nullable | 首次创建可为 NULL |
| to_status | varchar(20) | |
| message | text，nullable | 例：`completed 1/2, failed 1`、`STALE` |
| created_at | timestamptz | |

索引：`job_id`。

### A4 增量表（迁移 `0003_a4_optimization`）

> 以下 7 表由 A4 新增；只新增表/索引，不改 A2 的 12 张表。所有业务表带 `workbench_id` 或可经父表追溯。

### brand_facts
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK → workbenches.id，index | |
| text | text | 事实原文，非空 |
| fact_type | varchar(24) | product / price / case / faq / policy |
| source_document_id | varchar(36) FK → documents.id，nullable | |
| source_chunk_id | varchar(36) FK → chunks.id，nullable | |
| status | varchar(16) | active / archived，默认 active |
| created_at | timestamptz | |

索引：`(workbench_id, status)`；唯一约束 `(workbench_id, source_chunk_id, text)`（`source_chunk_id` 为 NULL 时按 PostgreSQL 语义不冲突；手工事实靠服务层查重）。

### diagnoses
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK，index | |
| baseline_run_id | varchar(36) FK → monitoring_runs.id，nullable | |
| current_run_id | varchar(36) FK → monitoring_runs.id | 必须是 succeeded |
| weakest_stage | varchar(24) | recall / conversion / rank / engine / unknown |
| conclusion | text | 程序规则生成的结论文本 |
| status | varchar(16) | open / archived，默认 open |
| created_at | timestamptz | |

索引：`(workbench_id, created_at desc)`。

### diagnosis_suggestions
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| diagnosis_id | varchar(36) FK → diagnoses.id，index | |
| question_id | varchar(36) FK → questions.id | |
| gap_type | varchar(32) | content_missing / source_gap / competitor_pressure / engine_gap / technical |
| execution_mode | varchar(16) | platform / need_info / outsource |
| action | text | 可执行动作 |
| rationale | text | 依据文字，含“暂无历史效果数据” |
| expected_gain | double，nullable | 无效果库时为 NULL |
| status | varchar(16) | open / adopted / done / ignored，默认 open |
| created_at | timestamptz | |

### suggestion_evidence
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| suggestion_id | varchar(36) FK → diagnosis_suggestions.id，index | |
| snapshot_id | varchar(36) FK → snapshots.id | |
| chunk_id | varchar(36) FK → chunks.id | 仅来自 citation |
| brand_name | varchar(120) | 引用的竞品/本品 |
| rank | integer，nullable | 来自 recommendations |
| quote | text | citation.quote 原文 |
| evidence_type | varchar(32) | self_absent / self_recalled_not_cited / competitor_cited / rank_gap |

服务层不变量：每条 suggestion 至少 1 条 evidence，否则不落库；证据的 `chunk_id/quote` 必须来自该快照的 citations，不得来自 retrieval_traces。

### drafts
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK，index | |
| question_id | varchar(36) FK → questions.id | |
| diagnosis_id | varchar(36) FK → diagnoses.id，nullable | |
| draft_type | varchar(24) | hosted_page / third_party_article / page_rewrite |
| title | text | |
| body_markdown | text | |
| status | varchar(16) | draft / verified / rejected / approved / published |
| model | varchar(120) | 如 mock-geo-1 |
| usage | json | prompt_tokens/completion_tokens/latency_ms/call_site |
| created_at / updated_at | timestamptz | |

### draft_claims
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| draft_id | varchar(36) FK → drafts.id，index | |
| position | integer | 句子顺序 |
| sentence | text | 被核验句 |
| fact_id | varchar(36) FK → brand_facts.id，nullable | |
| verdict | varchar(16) | supported / unsupported / forbidden |
| note | text，nullable | 例：标题/过渡句、缺数字依据、禁用词 |

### publications
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK，index | |
| draft_id | varchar(36) FK → drafts.id | |
| channel | varchar(24) | hosted_site / zhihu / 36kr / sspai / campus_bbs |
| status | varchar(16) | pending / published / failed |
| corpus_version_id | varchar(36) FK → corpus_versions.id，nullable | |
| document_id | varchar(36) FK → documents.id，nullable | |
| url | text，nullable | 沙箱 URL |
| error_message | text，nullable | |
| retest_run_id | varchar(36) FK → monitoring_runs.id，nullable | A4 复测 run；用于幂等与 comparison |
| retest_job_id | varchar(36) FK → jobs.id，nullable | 与 retest_run_id 相同（run_id==job_id） |
| created_at / published_at | timestamptz | |

唯一约束：`(draft_id, channel)`；重复发布返回已有记录，不新建语料版本。

## 2A. A5 表（迁移 0004，只新增）

### users
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| email | varchar(255) unique，not null | 应用层小写规范化；不区分大小写登录 |
| password_hash | text，not null | 仅 PBKDF2-HMAC-SHA256 编码串，含算法/迭代/salt |
| display_name | varchar(128)，not null | |
| is_system_admin | boolean，默认 false | 全局越权，仅通过种子/后台授予 |
| is_active | boolean，默认 true | false 时拒绝登录并撤销现有会话 |
| created_at | timestamptz | |
| last_login_at | timestamptz，nullable | |

### auth_sessions
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| user_id | varchar(36) FK → users.id，index | |
| token_hash | varchar(64) unique，not null | 浏览器 token 的 SHA-256 hex；不存明文 token |
| created_at | timestamptz | |
| expires_at | timestamptz，index | 登录后 7 天 |
| revoked_at | timestamptz，nullable | 登出/停用时写入 |
| last_seen_at | timestamptz，nullable | 可选，滑动过期不改变 expires_at |

### workbench_members
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK → workbenches.id，index | |
| user_id | varchar(36) FK → users.id，index | |
| role | varchar(16)，not null | admin / operator / editor / executive / agency |
| created_at | timestamptz | |

唯一约束：`(workbench_id, user_id)`。加入/改角色必须写 `audit_logs`（A5 暂无管理端点时由种子脚本写审计或明确不写）。

### audit_logs
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK → workbenches.id，nullable，index | 系统级操作可为空 |
| actor_user_id | varchar(36) FK → users.id，nullable，index | 登录失败时可为空或已识别用户 |
| action | varchar(160)，not null | `METHOD path` 或 `auth.login` 等稳定标识 |
| object_type | varchar(64)，nullable | run/snapshot/draft/publication/... |
| object_id | varchar(36)，nullable | |
| result | varchar(16)，not null | success / denied / error |
| detail | json，nullable | 只放必要字段；禁止密码、token、cookie、密钥 |
| ip | varchar(64)，nullable | 请求来源 IP |
| created_at | timestamptz | |

索引：`(workbench_id, created_at)`、`actor_user_id`、`(action, created_at)`。

## 2B. A7 表（迁移 0005，只新增）

### agent_sessions
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK → workbenches.id，index | 数据隔离边界 |
| user_id | varchar(36) FK → users.id，index | 发起会话的用户；工具按该用户权限校验 |
| goal | text，not null | 用户目标原文 |
| intent | varchar(24) | full / diagnose / write / publish / retest；由目标关键词确定性解析 |
| plan | json，not null | 规划工具序列 `[{"seq","tool"}]`；执行中可调整，调整写入步骤 decision |
| status | varchar(24) | running / waiting_confirmation / completed / failed / cancelled |
| pending_step_id | varchar(36)，nullable | 等待确认的步骤；无等待为 NULL |
| summary | text，nullable | 程序根据步骤输出拼装的总结；不得手写指标 |
| created_at / updated_at | timestamptz | |
| completed_at | timestamptz，nullable | |

索引：`(workbench_id, created_at)`、`(user_id, created_at)`。

### agent_steps
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| session_id | varchar(36) FK → agent_sessions.id，index | |
| seq | integer | 会话内从 1 递增 |
| tool | varchar(64) | 工具名（见契约 02 §3C 工具表） |
| title | varchar(200) | 展示用标题 |
| status | varchar(24) | success / denied / error / waiting_confirmation / skipped / cancelled |
| requires_confirmation | boolean，默认 false | 发布/实验/发起监测为 true |
| input | json，nullable | 工具入参快照；不含密码/token/cookie/密钥 |
| output | json，nullable | 工具返回的裁剪摘要；数字必须来自工具真实返回 |
| observation | text，nullable | 观察：对 output 的事实性描述 |
| decision | text，nullable | 反思：下一步或调整原因 |
| created_at / finished_at | timestamptz | finished_at 对 waiting 步骤可为 NULL |

唯一约束：`(session_id, seq)`。

### agent_memories
| 字段 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | |
| workbench_id | varchar(36) FK → workbenches.id，index | |
| memory_type | varchar(24) | brand / operations / experience |
| content | json，not null | 记忆内容；数字必须来自历史工具输出/落库数据 |
| source_session_id | varchar(36) FK → agent_sessions.id，nullable | 由哪个会话写入 |
| created_at | timestamptz | |

索引：`(workbench_id, memory_type, created_at)`。会话记忆（当前对话与计划状态）由 `agent_sessions` + `agent_steps` 承担，不单表。

## 2C. V2 智能分析与持续监测表（`0006_v2_intelligence`）

### hallucination_alerts（AI 回答幻觉 / 过时事实告警）

| 列 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | UUID 字符串 |
| workbench_id | varchar(36) FK → workbenches.id | 隔离边界 |
| run_id | varchar(36) FK → monitoring_runs.id | 来源监测 run |
| snapshot_id | varchar(36) FK → snapshots.id | 来源回答快照 |
| question_id | varchar(36) FK → questions.id | 触发问题 |
| fact_id | varchar(36) FK → brand_facts.id，nullable | 冲突的品牌事实（Ground Truth） |
| engine | varchar(32) | 引擎标识 |
| terminal | varchar(8) | `web \| app` |
| alert_type | varchar(32) | `contradicted \| outdated \| negative_claim` |
| severity | varchar(16) | `high \| medium \| low` |
| sentence_hash | varchar(64) | `answer_sentence` 的 SHA-256 hex，用于幂等去重 |
| answer_sentence | text | AI 回答中出现幻觉/过时的原始句子 |
| expected_fact | text，nullable | 对应的最新品牌事实原文 |
| reason | text | 冲突原因（数字冲突 / 极性反转 / 过时年份 / 负面风评） |
| status | varchar(16) | `open \| drafting \| resolved \| dismissed` |
| correction_draft_id | varchar(36) FK → drafts.id，nullable | 关联的一键纠偏澄清草稿 |
| created_at | timestamptz | |
| updated_at | timestamptz | |

唯一约束：`(snapshot_id, sentence_hash, alert_type)`；索引：`(workbench_id, status, created_at)`。

### drift_checks（算法漂移与 Benchmark 巡检记录）

| 列 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | UUID 字符串 |
| workbench_id | varchar(36) FK → workbenches.id | 隔离边界 |
| baseline_run_id | varchar(36) FK → monitoring_runs.id，nullable | 对照基线 run |
| current_run_id | varchar(36) FK → monitoring_runs.id | 当前巡检 run |
| severity | varchar(16) | `normal \| warning \| critical` |
| max_visibility_drop | float | 各引擎中最大可见度下跌幅度（正数表示下跌） |
| citation_domain_shift | float | 引用域名/来源分布 L1 漂移百分比（0–100） |
| engine_deltas | json | 按引擎拆分的可见度变化与引用分布变化 |
| alerts | json | 触发的漂移告警列表 |
| summary | text | 程序计算的巡检摘要 |
| created_at | timestamptz | |

索引：`(workbench_id, created_at)`。

### benchmark_schedules
| 列 | 类型 | 说明 |
|---|---|---|
| id | varchar(36) PK | UUID 字符串 |
| workbench_id | varchar(36) FK → workbenches.id | 唯一约束（每工作台一条定时巡检计划） |
| enabled | boolean | 是否启用自动定时巡检 |
| interval_hours | integer | 巡检周期（小时，1–720，默认 24） |
| engines | json | 参与定时巡检的引擎列表（如 `["engine_a","engine_b"]`） |
| terminals | json | 参与定时巡检的终端列表（如 `["web"]`） |
| samples | integer | 每格采样数（默认 2） |
| last_run_at | timestamptz，nullable | 最近一次调度触发时间 |
| next_run_at | timestamptz，nullable | 下次到期触发时间 |
| last_drift_check_id | varchar(36) FK → drift_checks.id，nullable | 最近一次关联漂移检测 ID |
| last_status | varchar(32) | `idle \| running \| ok \| warning \| critical \| error` |
| last_error | text，nullable | 最近一次执行错误信息 |
| created_at | timestamptz | |
| updated_at | timestamptz | |

唯一约束：`(workbench_id)`；索引：`(enabled, next_run_at)`。

## 3. 不变量

1. `structured_output` 是快照的事实源；`recommendations`、`citations`、`retrieval_traces` 是它的规范化投影，必须一致。
2. 任何 `metric_results` 行必须能由同一 `run_id` 下的快照重算；A6 负责重算比对。
3. 一个品牌在同一快照内只能有一条 `recommendations`；rank 不得重复。
4. `cited=true` 的引用必须能在 `citations.chunk_id` 找到；trace 中 `cited=true` 的 chunk 必须出现在 citations 中。
5. 失败样本不写 snapshot；run 的 `completed_samples` 只统计成功快照，`total_samples` 保留计划数。
6. 跨工作台查询一律在服务端过滤；只改前端不算权限。
7. Job 状态迁移只能按契约 06 §1 允许的边；每次迁移必须写 `job_events`，非法迁移返回 409 且不落库。
8. `jobs.total` 必须等于 slot 数（问题 × 引擎 × 终端 × 采样）；`jobs.progress` 只由计数派生，重试与取消也不手工写 100。
9. monitor_run 的 `jobs.id` 与其 `monitoring_runs.id` 相同；不存在只有 job 没有 run 的 monitor_run。
10. A4 诊断/写作的输入不读取 `retrieval_traces`；证据只从 citations / recommendations 取。违反此条视为契约破坏。
11. 每条 `diagnosis_suggestions` 至少有一条 `suggestion_evidence`；无证据的问题不生成建议。
12. 存在的 `drafts` 必须已落 claims 或处于 draft 可编辑态；`status=verified` 仅当 claims 非空且无 unsupported/forbidden。
13. `publications` 成功时必须同时生成新 `corpus_versions` 行和新发布 `documents`，旧版本及其 documents/chunks 不得被修改。
14. `publications.retest_run_id` 只能指向同一 workbench 的复测 run（创建后可为 pending/running，用于复测幂等）；comparison 仅在 retest run `succeeded` 后计算，且不得用手填数字。
15. `users.password_hash` 只能是 PBKDF2-HMAC-SHA256（随机 salt ≥16B，迭代 ≥300k）编码串；数据库中禁止出现明文密码或可逆加密。
16. `auth_sessions` 只存 token 的 SHA-256；浏览器 cookie 为 HttpOnly。密码、token、cookie 不得进入日志或 `audit_logs.detail`。
17. 非系统管理员访问已知工作台但非成员 → 403；跨工作台资源 → 404（不泄露存在性）；成员角色缺少权限 → 403。`GET /workbenches` 只返回成员工作台，系统管理员返回全部。
18. 所有非 GET 请求、登录成功/失败、登出必须写审计；审计失败只记录日志，不得把业务成功伪装成失败，也不得在审计中写入敏感字段。
19. Agent 工具使用发起会话用户的身份与权限，工具层再次校验；权限不足的步骤记 `denied` 且不得产生该工具的业务写入；每一步写审计 `agent.tool.<tool>`。
20. `requires_confirmation=true` 的工具（发布、实验/复测、发起监测、发起对照）只有在用户显式 `approve` 后执行；`reject` 后会话 `cancelled`，不得写出版物、语料版本或新 run。
21. Agent 的 observation/decision/summary 只能引用工具真实输出中的数字，禁止手写 KPI、排名或收益；建议效果库无数据时如实返回空。
22. Agent 会话按工作台隔离：显式 `workbench_id` 非成员 → 403；按会话 id 跨工作台 → 404；会话只能由发起用户或系统管理员继续/查看（其他成员未见授权时 404）。

## 4. 环境偏差与迁移（必须显式记录）

- 当前开发机 Docker Hub 不可达，无法拉取 `pgvector/pgvector` 镜像；本机 `postgres:16` 不含 vector 扩展。
- A0/A1 实际使用 PostgreSQL `json`（非 `jsonb`）存储 `chunks.embedding`、`brands.aliases`、`snapshots.structured_output`；这**不影响** Engine Adapter / Snapshot 契约（它们只要求向量是 `list[float]`）。
- A1 继续用 JSON 向量 + Python 余弦相似度；拿到 pgvector 镜像或扩展后，用新的 Alembic 迁移把上述三列改为 `jsonb` 并按需增加 `vector(1024)`，迁移前不得声称“已使用 pgvector”。
- **A2 起 schema 由 Alembic 管理**：`0001_a0_a1_baseline` 显式创建 A0/A1 的 12 张表；`0002_a2_jobs` 新增 `jobs`、`job_events` 与 `questions` 唯一约束；`0003_a4_optimization` 新增 A4 的 7 张表（brand_facts / diagnoses / diagnosis_suggestions / suggestion_evidence / drafts / draft_claims / publications）。旧库 `alembic stamp 0001_a0_a1_baseline && alembic upgrade head`；新库直接 `alembic upgrade head`。`server/app/db.py::init_db` 只验证连通性，禁止再 `create_all`。
- 0003 可在空库与当前旧库直接升级；不修改 A2 表，不填历史数据。
- `0004_a5_auth` 新增 `users`、`auth_sessions`、`workbench_members`、`audit_logs`；不改 A0-A4 表。既有 A0-A4 测试默认以系统管理员身份运行。
- `0005_a7_agent` 新增 `agent_sessions`、`agent_steps`、`agent_memories`；不改 A0-A5 表，不填历史数据。升级前先由 `alembic upgrade head` 应用；旧库从 `0004` 直接升级。
- `0006_v2_intelligence` 新增 `hallucination_alerts`、`drift_checks`；不改 A0-A7 表，不填历史数据。升级后 `alembic current` 为 `0006_v2_intelligence (head)`。
- `0007_v2_closed_loop` 在 `questions` 新增 `is_benchmark`（默认 `false`），并新增 `benchmark_schedules` 定时巡检计划表；升级后 `alembic current` 为 `0007_v2_closed_loop (head)`。
- **已知偏差（延期迁移）**：现有开发库的 `recommendations` 没有 `rank>=1` CHECK 与 `(snapshot_id, rank)` / `(snapshot_id, brand_name)` 唯一约束，且存在 168 条重复品牌与 46 条 `rank<1` 的历史行。A2 的 0001 基线**不补**这些约束（补了会让旧库迁移失败，清理历史行超出本波授权）；新库同样只靠 `models.py` 的 ORM guard（before_flush）与读路径过滤（`rank >= 1`）保证新数据。等历史 QA 数据清理并获得授权后，再用新迁移补齐。
- 0001 基线按**当前实际物理表**生成（唯一约束/索引与旧库一致），因此 `alembic upgrade head` 在空库可建全表，`stamp 0001` 的旧库与 head 结构一致（差异仅上述 recommendations 约束，两侧都没有）。

## 5. 预留表（后续波次）

A5 的 `audit_logs`、`users`、`auth_sessions`、`workbench_members` 已在 §2A 正式接管；A7 的 `agent_sessions`、`agent_steps`、`agent_memories` 已在 §2B 正式接管。`jobs`、`job_events` 已由 A2 落地（见 §2）。组织/积分/开放 API 等表仍预留，加入前必须先升版本号。