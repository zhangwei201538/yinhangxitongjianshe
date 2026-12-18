> **历史快照（数字以最新门禁为准）**：本文保留 2026-12-16 P0 交接时的原始记录；当前五子系统拆分、AAM SSO 与 2026-12-18 加固结果见 `CHANGELOG.md`、`docs/OPERATIONS.md` 与最新 CI 门禁。

# AETHER-OPS 后端 P0 安全交接

本文档面向下一次前端/后端联调。后端已按零信任方式强制校验权限、会话与出站目标；前端隐藏按钮仅用于体验，不能作为安全边界。

## 1. 最终权限矩阵

所有 REST（`/api/v1/**`、`/metrics`）与 WebSocket 都以数据库中的当前用户 `role`、`is_active`、`token_version` 为准。未登录、令牌无效/过期、用户删除或禁用、`token_version` 不匹配返回 `401`；已登录但角色不足返回 `403`。

| 能力 | viewer | operator | admin |
|---|---:|---:|---:|
| dashboard / 资产列表与详情 / 指标历史 / 日志查询 / 告警事件与规则查询 / 批量任务查询 | ✅ | ✅ | ✅ |
| 查看/搜索/导出审计、查看/测试通知渠道配置 | ❌ | ❌ | ✅ |
| 资产创建、修改、删除（含任意字段） | ❌ | ❌ | ✅ |
| 资产探测 `/cmdb/assets/{id}/probe`、`/cmdb/probe-all` | ❌ | ✅ | ✅ |
| 告警规则创建/修改/删除、渠道创建/修改/删除/测试 | ❌ | ❌ | ✅ |
| 告警 ack / resolve / silence / evaluate | ❌ | ✅ | ✅ |
| 手动写入日志 `POST /observability/logs` | ❌ | ✅ | ✅ |
| 批量命令：`password` / `key` / `simulated` 节点 | ❌ | ✅ | ✅ |
| 批量命令：`auth_type=local` 节点（还需 `OPS_ALLOW_LOCAL_EXEC=true`） | ❌ | ❌ | ✅ |
| Web SSH：`password` / `key` / `simulated` 节点 | ❌ | ✅ | ✅ |
| Web SSH：`auth_type=local` 节点（还需 `OPS_ALLOW_LOCAL_EXEC=true`） | ❌ | ❌ | ✅ |
| 用户创建/列出/修改/启停/重置密码/删除 | ❌ | ❌ | ✅ |
| 修改自己的密码 | ✅ | ✅ | ✅ |
| 全站其他业务写接口（Wiki、应用、变量、流水线、发布等） | ❌（统一只读保护） | 按各自应用级角色约束 | 按各自业务规则（admin 全局放行） |

说明：

- 全局 `viewer` 的任何非 `GET/HEAD/OPTIONS` 请求会在进入业务处理前被拒绝；仅保留自己的改密与申请 WS ticket 两个会话操作。应用级 `app_permissions` 仍生效，不能把全局 viewer 提升为可写。
- 权限拒绝会写 `AUTH/PERMISSION_DENIED`（或 `ROLE_DENIED`、`SSH_SESSION_DENIED`、`LOCAL_EXEC_DENIED`）失败审计，目标只记录方法/路径或资产标识，不记录请求体/密钥。
- 删除用户接口：`DELETE /api/v1/users/{user_id}`，管理员不能删除自己或最后一个活跃管理员。

## 2. WebSocket ticket 接口契约（前端对接）

长期 JWT **只放在 REST 的 `Authorization: Bearer <access_token>` 请求头**。REST 不接受 `?token=`；WS URL 只接受下列短期一次性 ticket，不能直接使用 access token。

### 2.1 申请 ticket

`POST /api/v1/auth/ws-ticket`

认证：`Authorization: Bearer <access_token>`

请求 JSON：

```json
// 日志流（viewer/operator/admin 均可）
{"purpose": "logs"}

// Web SSH（operator/admin；local 节点仅 admin；asset_id 必填）
{"purpose": "ssh", "asset_id": 123}
```

成功 `200`：

```json
{"ticket": "<opaque-random-ticket>", "expires_in": 30, "purpose": "ssh", "asset_id": 123}
```

日志流的 `asset_id` 为 `null`。

错误：

- `401`：未登录/access token 无效、用户被禁用/删除、token_version 已失效；
- `403`：viewer 申请 `purpose=ssh`，或 operator 申请 `local` 资产的 SSH ticket，或本机执行全局关闭；
- `404`：SSH 目标资产不存在；
- `422`：缺少 `purpose`、purpose 不是 `ssh|logs`、`ssh` 缺 `asset_id`、`logs` 误传 `asset_id`。

### 2.2 建立连接

```text
WS /api/v1/observability/ws/logs?ticket=<ticket>
WS /ws/ssh/{asset_id}?ticket=<ticket>
```

ticket 默认 30 秒过期（`OPS_WS_TICKET_SECONDS`），是随机不透明字符串，服务端仅存其 SHA-256 键，记录绑定：

- 用户 `sub` 与当前登录会话 `sid`；
- `purpose` 与 `asset_id`（SSH 必须与路径资产完全一致）；
- 用户当前 `password_fingerprint`、`token_version`；
- 绝对过期时间。

消费采用原子 `pop`，**首次使用立即失效**；用途或资产不匹配、重放、过期、签名 token 冒充、伪造/不存在的用户统一在连接时以 `4401` 关闭。连接时查数据库校验用户存在、`is_active`、角色、`token_version`、密码指纹和会话吊销状态。已建立的 WS 在登出/改密/禁用/降权/删除后通过关闭码 `4410` 断开（同进程即时，跨 Worker 由共享状态和 `OPS_WS_REVALIDATE_SECONDS` 复核）。角色不足/本机限制返回 `4403`；但正常流程在申请票时已先返回 REST `403`。

前端应在每次打开 SSH/日志 WS 前单独申请对应用途的 ticket，不要缓存复用；重连必须重新申请。

## 3. 用户与会话接口

原有登录 `POST /api/v1/auth/login`、刷新 `POST /api/v1/auth/refresh`、登出 `POST /api/v1/auth/logout`、`GET /api/v1/auth/me` 保持不变。登录失败（不存在用户、错误密码、已禁用用户）统一返回 `401` 与“用户名或密码错误”，不存在用户也执行一次等量密码哈希校验；并按 `IP + username` 与单独 `IP` 维度限流锁定。

REST 响应不返回 refresh token；refresh 仅存于 HttpOnly / SameSite=Strict Cookie。

用户管理（全部需要 admin，除自己的改密）：

| 方法与路径 | 说明 |
|---|---|
| `GET /api/v1/users` | 列出用户（不返回密码哈希） |
| `POST /api/v1/users` | `{username,password,role,full_name?,email?}`，role 为 `viewer|operator|admin` |
| `PUT /api/v1/users/{id}` | 修改 `full_name/email/role/is_active`；角色/启停变化递增 `token_version` |
| `DELETE /api/v1/users/{id}` | 删除用户；旧 token 因查不到用户立即失效 |
| `POST /api/v1/users/{id}/reset-password` | `{new_password}`；递增 `token_version`，旧 token 失效 |
| `POST /api/v1/users/me/change-password` | `{old_password,new_password}`；任何已登录角色均可修改自己，成功后旧 token 失效，需要重新登录 |

JWT 携带 `sub/role/pv/tv/jti/sid/exp`；`tv` 对应数据库 `users.token_version`。旧 token 在改密、重置、禁用/启用、角色修改后返回 `401`，WS 在消息处理前及周期复核时拒绝。

## 4. SSH 主机密钥确认接口

资产新增只读输出字段 `ssh_host_key_fingerprint`（`""` 表示未确认）。指纹格式为 OpenSSH SHA256：`SHA256:<43 位 base64>`。可用运维侧命令获取后交管理员录入：

```bash
ssh-keyscan -p PORT HOST 2>/dev/null | ssh-keygen -lf -
```

管理员确认/轮换：

`POST /api/v1/cmdb/assets/{asset_id}/host-key/confirm`（仅 admin）

```json
// 首次确认
{"fingerprint": "SHA256:xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"}

// 指纹变化时显式确认（缺少 confirm_change=true 返回 409）
{"fingerprint": "SHA256:yyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyy", "confirm_change": true}
```

成功返回更新后的 `ServerAssetOut`（含 `ssh_host_key_fingerprint`）。首次确认无需 `confirm_change`；已有不同指纹时必须显式 `confirm_change=true`。错误：`400` 指纹格式错误，`403` 非 admin，`404` 资产不存在，`409` 变化未显式确认。

也可以在 `POST /api/v1/cmdb/assets` 创建时由 admin 直接带 `ssh_host_key_fingerprint` 首次确认，或在 `PUT /api/v1/cmdb/assets/{id}` 中带 `ssh_host_key_fingerprint` 与 `confirm_host_key_change: true`。

连接行为：

- 未确认指纹或指纹不匹配：在发送任何凭据前拒绝连接，分别写 `SSH_HOST_KEY_UNKNOWN` / `SSH_HOST_KEY_MISMATCH` 失败审计；不会自动更新资产或 known_hosts；
- 不再使用 `AutoAddPolicy`/TOFU，不再读写全局 `known_hosts`；
- Paramiko 始终 `allow_agent=False, look_for_keys=False`；未加密 RSA/ECDSA/Ed25519 私钥支持；加密私钥明确报错，不会以空密码重试；
- 本机 PTY 仅继承白名单环境变量（`PATH/HOME/LANG/LC_*/USER/LOGNAME/SHELL/TMPDIR/TZ`）并覆盖 `TERM/PS1`。

## 5. 凭据加密、脱敏与迁移

- SSH 密码、私钥列通过 SQLAlchemy `EncryptedText`（Fernet，前缀 `enc:v1:`）透明加解密；通知渠道整段 `config_json` 加密落库。生产必须显式提供独立强随机 `OPS_DATA_KEY`（≥32 字符、与 `OPS_SECRET_KEY` 不同）；丢失该密钥将无法解密已有密文。
- 资产 API 永不返回 `ssh_password`/`ssh_key`；通知渠道 API 对 key 名含 `password/secret/token/key/sign/webhook/url` 等敏感字段统一返回 `******`。
- 更新资产时 `ssh_password`/`ssh_key` 传空字符串或 `******` 保持原值；更新渠道配置时敏感字段传 `******` 或空字符串保持原值，其他字段正常更新。
- 审计写入统一经过 `redact_sensitive_text`（PEM 私钥、URL userinfo、Bearer/Basic、`password=/token=/secret=`、URL query token、`--password`、`sshpass -p`、`mysql -p` 等）；批量命令入库前脱敏，批量 stdout/stderr、远程采集错误摘要同样脱敏；SSH 终端审计遇到疑似密码/密钥输入整行省略，不记录原始内容。
- 旧库升级：`init_db()` 在 `create_all` 后运行版本化迁移。迁移 v15 幂等增加 `users.token_version`、`server_assets.ssh_host_key_fingerprint`；v16 幂等加密旧明文 SSH/渠道值，并清理旧审计/批量命令/结果中的明显凭据。启动阶段的 `encrypt_legacy_credentials()` 保留作二次兜底。
- 升级前请备份 SQLite 文件（或 PostgreSQL `pg_dump`）并固定 `OPS_DATA_KEY`；迁移不可逆，不提供自动降级。升级后的新库不存在旧明文测试密码；旧资产未确认主机指纹前，真实 SSH 连接会按设计被拒绝，需要 admin 逐台确认指纹。

## 6. 环境变量（新增/变更/移除）

| 变量 | 默认 | 说明 |
|---|---|---|
| `OPS_ENV` | `production` | `production` 启用严格启动校验；`development`/`test` 仅本地调试 |
| `OPS_SECRET_KEY` | 无（空） | JWT 签名密钥；生产必须 ≥32 字符且不得为占位/已知值 |
| `OPS_DATA_KEY` | 无（空） | 独立字段加密密钥；生产必须 ≥32 字符，不得与 `OPS_SECRET_KEY` 相同；非生产可回退由签名密钥派生 |
| `OPS_ADMIN_PASS` | 无（空） | 管理员初始密码，必须来自环境变量；生产要求 ≥12 位、至少三类字符且非弱口令/占位值 |
| `OPS_SEED_DEMO` | `false` | 显式允许演示**业务数据**种子；不创建固定账号，生产模式拒绝 true。替代旧 `OPS_DEMO_MODE` |
| `OPS_CORS_ORIGINS` | `http://127.0.0.1:8000` | 逗号分隔来源 allowlist；生产含 `*` 拒绝启动 |
| `OPS_DOCS_ENABLED` | `true` | 非生产是否开放 `/docs`、`/redoc`、`/openapi.json`；生产始终关闭 |
| `OPS_METRICS_ALLOWED_IPS` | `(空)` | `/metrics` 可选来源 IP/CIDR allowlist；空=不额外限制来源，仅校验凭据 |
| `OPS_ALLOW_INSECURE_WEBHOOK_DEV` | `false` | 显式允许本地开发/测试使用 `http://` webhook；生产禁止启用 |
| `OPS_WEBHOOK_ALLOWED_HOSTS` | `(空)` | 企业内网/loopback webhook allowlist，精确 `host` 或 `host:port` |
| `OPS_SMTP_ALLOWED_HOSTS` | `(空)` | 企业内网/loopback SMTP allowlist，精确 `host` 或 `host:port` |
| `OPS_SMTP_ALLOWED_PORTS` | `465,587` | SMTP 允许端口 allowlist |
| `OPS_WEBHOOK_TIMEOUT_SECONDS` | `5` | 出站 webhook/SMTP 超时（秒） |
| `OPS_WEBHOOK_MAX_RESPONSE_BYTES` | `65536` | webhook 响应最大读取字节，超限失败 |

移除/失效：`OPS_SSH_HOST_KEY_POLICY`、`OPS_KNOWN_HOSTS_FILE`（主机指纹改为资产表 + admin 确认）；`OPS_DEMO_MODE` 由 `OPS_SEED_DEMO` 替代。

生产启动拒绝条件（`Settings.fatal_security_error()`，API/Scheduler/Celery 均校验）：`OPS_SECRET_KEY` 缺失/短/占位；`OPS_DATA_KEY` 缺失/短/占位或等于签名密钥；设置了弱 `OPS_ADMIN_PASS`；`OPS_SEED_DEMO=true`；CORS 含 `*`；启用开发 http webhook；AAM 配置/参数非法等。管理员创建/轮换仍由启动账号引导校验，缺少环境变量或仍为弱默认值同样拒绝。

## 7. 出站通知（SSRF/SMTP）与指标

- Webhook 默认仅允许 `https`，禁止重定向（3xx 作为失败，不跟随），DNS 解析所有地址后逐项校验并固定连接到已校验 IP（保留 Host/SNI），禁用环境代理，设置连接/读取超时与响应大小上限。
- 默认阻止 loopback、私网、link-local、云 metadata（如 `169.254.169.254`、`100.100.100.200`、`fd00:ec2::254`）、multicast、unspecified、reserved 等。link-local/metadata 即使 allowlist 也始终阻止；私网/loopback 仅精确 allowlist 主机（可选端口）放行。
- SMTP 需要端口在 `OPS_SMTP_ALLOWED_PORTS` 且地址通过同样校验；私网 SMTP 主机必须进入 `OPS_SMTP_ALLOWED_HOSTS`。使用 SSL、5 秒级超时、固定已校验 IP。
- 钉钉渠道配置 `secret` 时按官方 `timestamp + "\n" + secret`、HMAC-SHA256、Base64、URL `timestamp/sign` 签名。
- Prometheus：`deploy/prometheus.yml` 已配置 `authorization.type: Bearer` 与 `credentials_file: /tmp/metrics_token`；`deploy/prometheus-entrypoint.sh` 从 `OPS_METRICS_TOKEN` 写凭据文件。API 仅在 Bearer 等于该独立令牌（或 admin access token）时放行；未配置令牌一律拒绝。如设置 `OPS_METRICS_ALLOWED_IPS`，必须包含 Prometheus 容器的实际出口 IP/CIDR。

## 8. 测试与未验证事项

- 独立安全回归：`tests/test_p0_security.py`（临时 SQLite；覆盖权限矩阵、改密/禁用/删除 token 与 WS、生产配置拒绝、旧 SQLite 升级加密、渠道/资产密钥保留、主机指纹未知/变更、SSRF/SMTP、CSV、WS ticket 绑定/重放）。
- 旧库迁移/兼容断言在 `tests/test_migrations.py`、`tests/test_ssh_security.py` 等原有测试中按新安全模型更新。
- 本次最终验证命令与结果（使用项目虚拟环境）：
  - `python -m pytest tests -q` → **535 passed, 13 warnings in 261.42s**
  - `ruff check backend tests` → **All checks passed**
  - `python -m mypy` → **Success: no issues found in 1 source file**

未在本次环境验证（不得视为已通过）：

- 真实 Docker Compose 构建/启动与容器网络内 Prometheus 抓取（本地仅静态检查 compose/env/SQL 和 pytest）；
- 真实远程 SSH 服务器（RSA/ECDSA/Ed25519 未加密私钥、加密私钥报错、真实指纹首次确认/轮换），pytest 使用 loopback Paramiko 服务端和策略单测；
- 真实钉钉、企业微信、SMTP、企业内网 allowlist 的连通性/证书/签名送达；
- PostgreSQL 16 实机迁移与并发启动（迁移保持 SQL 兼容并有静态编译测试）；
- Redis 共享状态真机并发（含原子 ticket pop）以及多 Worker WS 广播；
- 前端界面/按钮与新的 ticket 请求体、`******` 回传、Authorization 下载审计导出等对接（由后续前端 agent 处理；本次未修改 `frontend/` 业务界面）。
