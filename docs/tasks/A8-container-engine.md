# A8：容器化沙箱引擎

> 目标：把沙箱被测引擎从进程内调用升级为独立 Docker 内部服务，保留契约 04 的确定性重排/引用/trace；
> 可选启用容器侧本地 LLM 只生成 answer 正文。状态：已完成。

## 1. 必读

- `docs/contracts/04-engine-adapter.md` §1–§7（v0.2，A8 新增 §7）
- `docs/contracts/03-snapshot.schema.json`（结果结构不变）
- `GEO平台系统设计文档.md` §4（沙箱引擎回答流程与隔离规则）

## 2. 设计边界

1. 主应用通过 `ENGINE_MODE=local|http` 选择适配器；`local` 为默认，保持全部既有测试行为。
2. 容器服务只提供 `POST /internal/generate` 与 `GET /internal/health`，只绑定回环/私网，不进入公开 API。
3. 检索、重排、品牌排名、引用、trace 继续复用冻结逻辑；LLM 只写 answer。
4. 容器异常/超时/格式错误 → 样本失败、不写快照；禁止静默回退。
5. 不改数据库 schema，不新增 Alembic 迁移。

## 3. 交付文件

- `server/app/services/engine/http_engine.py`：内部 HTTP 适配器与错误映射。
- `server/app/services/engine/factory.py`：按环境变量选择 local/http。
- `server/app/services/engine/ollama_answer.py`：可选本地 LLM answer 生成与品牌顺序校验（fake transport 可测）。
- `server/app/sandbox_service.py`：容器内部 FastAPI 服务。
- `server/Dockerfile.sandbox-engine`、`docker-compose.yml`（`sandbox-engine`，可选 `ollama` profile）。
- `server/tests/test_engine_service.py`、`server/tests/test_http_engine.py`、`server/tests/test_ollama_answer.py`。
- `.env.example`、README、验收矩阵、本任务卡结果。

## 4. 验收

- [x] 全量 pytest 通过；不依赖 Docker/网络（**167 passed, 5 skipped, 0 failed**，其中 A8 新增 22 条：`test_engine_service.py` 7 + `test_http_engine.py` 9 + `test_ollama_answer.py` 6）。
- [x] `docker compose build sandbox-engine` 成功；`/internal/health` 200（返回 `{"status":"ok","generation_mode":"deterministic","model":null,"ollama_reachable":null}`）。
- [x] `ENGINE_MODE=http` 下真实 run 落库快照，answer/trace/推荐一致，`engine_model=sandbox-*`（基线语料 `d79e35ec-febf-48a0-9519-ce414b723b86` 下 run `e8a3c2d8-1f3a-4e26-a4d3-f8d336fd7bf3` → 快照 `5a31ebf0-2c7b-4224-b301-09eb71d514d5`，`engine_model=sandbox-engine_a-v2`，竞品A #1 cited / 协研台 #2，visibility 60.0；最新托管发布语料下 run `4e8219cd-7d22-4d03-ad6f-2720c7bc820d` → 快照 `2422eb02-0de1-4201-a253-f27fe5d98937`，协研台 #1 cited，visibility 100.0）。
- [x] 停容器后同一路径样本失败、无快照、run 如实 failed（`docker compose stop sandbox-engine` 后 run `11253a1b-7c1b-441a-940d-1c359cfafe0d`：`status=failed`、`completed_samples=0`、`failed_samples=1`、`error_code=SAMPLES_FAILED`、`error_message="completed 0/1, failed 1"`、`snapshot_total=0`，无静默回退）。
- [x] 内部端点不在 `/api/v1` 公开路由；无密钥泄漏（主应用 `GET /internal/health` 与 `GET /api/v1/internal/health` 均为 404；容器仅绑定 `127.0.0.1:8100:8100`）。
- [x] README/验收矩阵记录真实命令、run/snapshot ID 与结果。

## 5. 已知前提

- Docker Hub 直连不可用；容器基础镜像复用本机已有的 Python 3.12 + FastAPI 镜像（`langgenius/dify-api:1.9.0`，可通过 `BASE_IMAGE` 切换为 `python:3.12-slim`）。
- 本地 LLM（Ollama）为可选增强；镜像/模型不可获取时保持 `SANDBOX_LLM_ENABLED=0`，
  容器化与确定性沙箱链路仍完整可验收，不得伪称已启用模型生成。
