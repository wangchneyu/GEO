# A5 任务卡：登录 / 工作台角色 / 服务端隔离 / 审计

## 0. 目标与边界

在 A4 全部端点之上加真实鉴权：未登录 401，无角色 403，跨工作台资源 404；所有写操作落审计。前端加登录页与当前用户/角色退出。禁止用前端隐藏代替权限；所有校验必须在服务端。

## 1. 先读

- 设计 §9.1（组织/用户/工作台/审计）、§12.1（五角色）、§12.2（版本）、§14.3 A11 相关。
- 契约 01 §1/§5、02 §1/§4；A4 任务卡与已落地 API。
- `server/app/main.py`、`db.py`、所有 `api/*.py`。

## 2. DB（迁移 0004，只新增）

- `users`：id、email unique、password_hash、display_name、is_system_admin(bool)、is_active(bool)、created_at、last_login_at。
- `auth_sessions`：id、user_id FK、token_hash unique、created_at、expires_at、revoked_at、last_seen_at。
- `workbench_members`：id、workbench_id FK、user_id FK、role(admin/operator/editor/executive/agency)、created_at；唯一 `(workbench_id,user_id)`。
  - `admin` 品牌运营管理员、`operator` 品牌运营、`editor` 内容编辑、`executive` 管理层、`agency` 代理商；系统管理员用 `users.is_system_admin` 全局越权。
- `audit_logs`：id、workbench_id(nullable)、actor_user_id(nullable)、action、object_type、object_id(nullable)、result(success/denied/error)、detail(json)、ip、created_at；索引 `(workbench_id, created_at)`、`actor_user_id`。
- 不建组织/积分/开放 API（后续波次），但字段留扩展余地。

## 3. 认证

- `POST /api/v1/auth/login` body `{email,password}` → 200 `{user:{user_id,email,display_name,is_system_admin,memberships:[{workbench_id,name,role}]}}`，设置 HttpOnly cookie `geo_session`（`SameSite=Lax`、`Path=/`、本地 http 不设 Secure、7 天过期）。
- `POST /api/v1/auth/logout`：撤销当前 session，清 cookie；幂等。
- `GET /api/v1/me`：未登录 401；已登录返回同上 user。
- `GET /api/v1/auth/sessions`（本人）可选；`DELETE /api/v1/auth/sessions/{id}` 撤销本人会话（可选）。
- 密码哈希：标准库 PBKDF2-HMAC-SHA256，随机 salt ≥16B，迭代 ≥300k；禁止明文/可逆。Session token 32B `secrets.token_urlsafe`，库中只存 SHA-256；cookie 不写日志。
- 登录失败统一 401 `invalid email or password`；简单限流（同 email/IP 5 次/分钟，内存实现即可），不泄露邮箱是否存在。
- 种子账号（脚本 `server/scripts/seed/seed_users.py`，幂等）：
  - `admin@geo.local / Admin-demo-2026`：系统管理员；
  - `demo@geo.local / Demo-demo-2026`：`admin` 角色，成员=协研台演示工作台；
  - `editor@geo.local / Editor-demo-2026`：`editor`；
  - `viewer@geo.local / Viewer-demo-2026`：`executive`；
  - `agency@geo.local / Agency-demo-2026`：`agency`，可访问演示工作台 + 一个第二工作台（测试跨工作台用，或测试中自建）。
  - 密码只放 README 演示说明与种子脚本，不写日志。

## 4. 权限矩阵（服务端）

权限集合：`read`、`monitor_write`、`questions_write`、`diagnosis_read`、`diagnosis_write`、`draft_write`、`publish`、`admin`。

| 角色 | read | monitor_write | questions_write | diagnosis_read | diagnosis_write | draft_write | publish | admin |
|---|---|---|---|---|---|---|---|---|
| system_admin | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| admin | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| operator | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| editor | ✅ | ❌ | ❌ | ✅ | ❌ | ✅ | ❌（提交送审） | ❌ |
| executive | ✅ | ❌ | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| agency | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |

- 依赖 `require_workbench(workbench_id, permission)`：系统管理员通过；非成员访问已知工作台 → 403；资源不属于可访问工作台 → 404（不泄露存在性）；成员角色无权限 → 403。
- 所有 `/api/v1` 端点（除 health、auth/login、docs/openapi）必须登录；所有读写端点必须做 workbench 权限。
- 资源权限推导：run/job → workbench_id；snapshot → run；draft/publication/diagnosis/suggestion → workbench；brand-fact → workbench；questions 参数 → workbench。
- 端点最低权限：
  - GET runs/metrics/funnel/snapshots/jobs/questions/brand-facts/diagnoses/drafts/publications/attribution/hosted → read；
  - POST /runs、cancel/retry → monitor_write；
  - POST /questions、import → questions_write；
  - POST /diagnoses、PATCH suggestion status → diagnosis_write；
  - POST /drafts、PATCH、verify、rewrite → draft_write；
  - POST /publications、retest、hosted build/export、retrofit → publish；
  - `/admin/*` → admin。
- `GET /workbenches` 只返回成员工作台；系统管理员返回全部（前端仍过滤 QA）。
- skeleton 端点：要求登录 + 演示工作台 monitor_write（A0 测试用系统管理员）。
- A0/A1/A2/A4 既有测试必须通过：`conftest.py` 默认登录系统管理员（可改 conftest，但需保留显式 401 用例）；自建 workbench 由系统管理员访问，无需补 membership。

## 5. 审计

- 记录所有非 GET 请求 + 登录成功/失败/登出：actor、action=`METHOD path`、object_type/object_id（能从 path/body 解析则填）、result、ip、detail（只放必要字段，禁止密码/token/cookie/密钥）。
- 401/403 也记录 result=denied；业务 409 记录 error。
- `GET /api/v1/admin/audit?workbench_id=&actor_user_id=&action=&limit=&offset=`：系统管理员可全量；工作台 admin 只能本工作台且不能看系统管理操作；403/404 规则同上。
- 审计写入失败不得影响主事务？第一版允许在主请求后独立 Session 写入；若失败记录日志但不回滚业务（不伪装成功操作未发生）。

## 6. 前端

- `geo-prototype/`：真实登录页（email/password），登录后进 dashboard；未登录/会话过期 API 返回 401 → 跳登录并保留 redirect。
- 顶栏显示真实 display_name/role/工作台；退出调用 logout。
- 工作台下拉只显示 `memberships`；无权限按钮隐藏只是 UX，仍以服务端为准。
- 失败/403/404 显示明确提示，不静默。
- 不改 A3 已完成的真实数据链路；不恢复 mock 数字。

## 7. 文件所有权

可改：`models.py`、`schemas.py`、`api/**`（加 auth/users/admin + 各路由鉴权）、`services/auth.py|audit.py`、`migrations/versions/0004_a5_auth.py`、`server/scripts/seed/seed_users.py`、`server/tests/conftest.py`、新增 `server/tests/test_auth.py`、`geo-prototype/**`、README。
不要改：A0-A4 的迁移、已有测试断言（除 conftest 默认证）、契约（主控先更新 01/02）、A3/A4 任务卡。

## 8. 契约（主控先落盘）

- 01：users/auth_sessions/workbench_members/audit_logs 字段与索引；A5 正式接管预留表。
- 02：auth/login/logout/me、admin/audit，以及全端点 401/403/404 通用规则；workbenches 过滤。
- 错误体仍 `{"detail": "..."}`；`401` 带 `WWW-Authenticate: Cookie`（可选）。

## 9. 验收（DoD）

- [x] 迁移 0004 空库/旧库 upgrade head；A0-A4 表不变（head=`0004_a5_auth`）。
- [x] 登录成功/失败/登出/过期；cookie HttpOnly；库中无明文密码/token（`test_auth.py` 4 条）。
- [x] 未登录访问所有受保护端点 401；editor 发稿 403；executive 发起 run 403；跨工作台 run/snapshot/draft/publication 404；系统管理员通过。
- [x] `GET /workbenches` 只返回成员；演示账号只看到演示工作台。
- [x] 审计覆盖 run 创建/取消/重试、问题创建、诊断、草稿、发布、复测、登录；无密码/token。
- [x] A0 基线 60.0 不变；全套测试通过；前端登录 → 看板/run/快照真实数据可走通。
- [x] README 写演示账号、登录流程与角色说明；不提交 git。

## 10. 报告

1. 迁移 head、账号/角色表；2. 权限矩阵实测（401/403/404 逐端点）；3. 审计样例；4. 前端浏览器验证；5. 未完成/风险；6. 可复现命令。禁止只写“已完成”。

**完成记录（2026-11-18，主控）**：迁移 head `0004_a5_auth`；`seed_users.py` 创建 5 账号/5 成员关系；`pytest` 135 passed / 5 skipped（`test_auth.py` 9 条）；端点 401/403/404 与审计脱敏见 `server/scripts/acceptance/acceptance_matrix.md` §2.2；前端在 `http://127.0.0.1:8012/demo/` 通过 DOM 断言验证登录/角色/审计/过期/退出（8011 为旧进程未重启）；未完成项：按钮级 UX 隐藏（服务端已强制 403，界面保留按钮并显示错误），A6 独立复验待最终波次。