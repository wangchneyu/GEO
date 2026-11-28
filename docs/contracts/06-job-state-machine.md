# 契约 06：Job 状态机（v0.2 / A2）

> 目的：监测/诊断/写作/发稿都是长任务；必须有可查询进度、可重试、可取消、幂等的统一状态机。
> A0 的 skeleton 是同步教学端点，不实现本状态机；A2 落地 monitor_run 的 job 状态机，A6 负责验收。

## 1. 状态与合法迁移

```text
pending ──start──▶ running ──ok────────▶ succeeded
   │                  │
   │                  ├──error─────────▶ failed ──retry──▶ pending
   └──cancel──────────┴──cancel────────▶ cancelled
```

| from \ to | running | succeeded | failed | cancelled | pending |
|---|---|---|---|---|---|
| pending | ✅ 开始执行 | ❌ | ❌ | ✅ | ❌ |
| running | ❌ | ✅ 全部成功 | ✅ 有失败样本 / STALE | ✅ 协作取消 | ❌ |
| failed | ❌ | ❌（必须经 retry） | ❌ | ❌ | ✅ retry |
| succeeded | ❌ | ❌ | ❌ | ❌ | ❌ |
| cancelled | ❌ | ❌ | ❌ | ❌ | ❌ |

- 终态：`succeeded / failed / cancelled`；`failed` 只能通过 retry 回到 `pending` 再重新开始。
- 禁止且必须 409：`succeeded → running`、`cancelled → running`、`failed → succeeded`，以及任何未列出的边（包括同状态迁移）。
- 每次合法迁移写一条 `job_events(from_status, to_status, message)`。
- 取消端点幂等：已终态直接返回当前对象，不产生迁移事件。

## 2. 字段

| 字段 | 类型 | 说明 |
|---|---|---|
| id | str | UUID；monitor_run 与 `monitoring_runs.id` 相同 |
| type | str | monitor_run / diagnose / draft / publish / retest；A2 只实现 monitor_run |
| workbench_id | str | 服务端权限过滤 |
| status | str | 上表五态 |
| progress | int | 0–100；由 completed/failed/total 计算，不手工填（§4） |
| total | int | 计划样本数 = 问题 × 引擎 × 终端 × 采样 |
| completed | int | 已成功写入快照的样本数 |
| failed | int | 失败样本数（不写快照） |
| attempts | int | 当前 attempt 序号，创建为 1，每次 retry +1 |
| max_attempts | int | 默认 3，范围 1–5 |
| idempotency_key | str? | 提交方生成；`(workbench_id, key)` 唯一，NULL 不冲突 |
| error_code / error_message | str? | 失败摘要；STALE 时 `error_code=STALE` |
| created_at / started_at / finished_at / heartbeat_at | datetime? | UTC |
| payload | jsonb | 任务参数快照：`question_ids/engines/terminals/samples/corpus_version_id`；不得含密钥 |

`payload` 在 retry 时原样复用，保证补跑同一组采样格。

## 3. 幂等

- `POST /api/v1/runs` 接受 `Idempotency-Key` 头或 body `idempotency_key`；头优先。
- 同一 `workbench_id + idempotency_key` 只创建一个 job/run；首次 202，重复提交 200 + 原对象，不重复调用引擎、不重复写快照。
- 并发提交用唯一约束 `uq_job_workbench_idempotency` 兜底：捕获冲突后回查已有 job 返回。
- 任务执行可重入：已存在采样格（`run_id, question_id, engine, terminal, sample_index` 唯一）直接跳过，不重写快照。

## 4. 进度与心跳

- `processed = completed + failed`。
- `progress = floor(processed / total * 100)`（`total > 0`；`total = 0` 时为 0）。
- 终态 `succeeded` / `failed` 强制 `progress = 100`；`cancelled` 保留实际 `processed` 百分比，不强制 100。
- 每个样本**开始时**更新 `heartbeat_at`；`running` 且 `now - heartbeat_at > JOB_STALE_SECONDS`（默认 300 秒）时，在 `GET /jobs/{id}`、`GET /runs/{id}`、`POST /jobs/{id}/cancel`、`POST /jobs/{id}/retry` 中判定为 STALE：迁移 `running → failed`，`error_code=STALE`，可 retry。
- 失败样本：`failed += 1`，不写 snapshot、不增加 completed，继续下一个样本。
- 最终 `succeeded` 仅当 `completed == total`；否则 `failed`，`error_message` 写 `completed X/total, failed Y`，保留已成功快照。
- 指标 `sample_count` 使用成功快照数，不把失败样本当 0 分计入。

## 5. 取消与原子性

- 取消是协作式：worker 在每个样本边界重新读取 job 状态；发现 `cancelled` 立即停止。
- 取消瞬间正在生成的样本可能完成并落库（真实采样，保留）；此后不再新增快照。
- 单个样本的写入必须原子：snapshot + structured_output + recommendations + citations + retrieval_traces + 计数/心跳在同一事务提交；失败整体回滚，只单独记 `failed`。
- 不允许“答案已生成但引用没写”的半快照。

## 6. API 与实现范围（A2）

- `POST /api/v1/runs`：创建 monitor_run job + run（`run.id == job.id`）；返回 `job_id/run_id/status/total_samples/completed_samples/failed_samples/progress`。
- **不实现 `POST /api/v1/jobs`**：monitor_run 统一走 `POST /runs`；diagnose/draft/publish/retest 只保留字段，不实现执行器与创建入口。
- `GET /api/v1/jobs/{job_id}`：状态、进度、错误、attempts、heartbeat、`run_id`。
- `POST /api/v1/jobs/{job_id}/cancel`：幂等；终态返回当前状态。
- `POST /api/v1/jobs/{job_id}/retry`：仅 `failed`；`attempts >= max_attempts` 返回 409；重置计数并异步执行。
- 权限：job 必须属于调用者的工作台；A5 接鉴权后跨工作台 404/403。
- 执行器：单进程 `ThreadPoolExecutor`（`JOB_WORKERS` 默认 2），不是生产队列；进程重启会丢失 pending/running（标记 STALE 后可人工重试），生产需替换为 Celery/RQ。

## 7. 验收（A6）

- [ ] 状态迁移非法时拒绝（如 succeeded→running）。
- [ ] 同一 idempotency_key 并发提交只创建一个 job。
- [ ] 重试不重复写已成功快照。
- [ ] 取消后不再新增快照。
- [ ] 部分成功 run 的指标 sample_count 等于成功快照数。
- [ ] 跨工作台访问 job 返回 403/404。
- [ ] 心跳超时能被标记 STALE 并可重试。