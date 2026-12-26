# AAM 登录验证接入

本系统把 AAM 视为 OAuth2 / OIDC 身份提供方，采用 Authorization Code + PKCE 流程，用户信息从 AAM 的 userinfo 端点读取。若 AAM 的接口协议不同，请以企业实际接入规范调整 `backend/services/aam_service.py` 的端点适配；本地账号/RBAC/刷新会话体系不变。

## 登录流程

1. 浏览器打开 `/api/v1/auth/aam/login?next=/release-audit/audit`。
2. 后端生成一次性的 `state`、`nonce` 与 PKCE，并把 `state` 写入 HttpOnly、SameSite=Lax 的短时 Cookie。
3. 浏览器跳转到 AAM 授权端点；AAM 回调 `/api/v1/auth/aam/callback`。
4. 后端核对 `state` 与 Cookie 一致，消费掉服务端状态，使用授权码 + PKCE 换取 token，再调用 userinfo。
5. 后端按 `sub` 绑定/创建本地用户，签发与本地登录完全相同的 HttpOnly 刷新 Cookie（不把 token 放进 URL），随后跳回 `/login?next=...&aam=success`。
6. 前端启动时用刷新 Cookie 换取短期 access token，路由守卫跳转到 `next` 指定页面。

`next` 仅接受同源绝对路径，`//evil.example`、带协议/反斜杠的值会被回退到 `/dashboard`。

## 账号绑定与权限

- 以 AAM 的 immutable `sub` 绑定 `users.aam_subject`；不按用户名或邮箱自动接管已有本地账号。
- AAM 用户名与本地账号冲突时，新用户会使用 `aam_<hash>` 本地用户名。
- 新用户角色由 `OPS_AAM_ROLE_CLAIM` / `OPS_AAM_ROLE_MAP` 决定，默认 `OPS_AAM_DEFAULT_ROLE=viewer`；登录不会覆盖管理员事后调整的本地角色。
- 支持 `OPS_AAM_ALLOWED_EMAIL_DOMAINS` 邮箱域白名单。
- 可关闭自动开户：`OPS_AAM_AUTO_CREATE_USERS=false`。
- AAM 登录成功/失败都会写 `AUTH` 模块审计日志（`AAM_LOGIN` / `AAM_LOGIN_FAILED`）。

## 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `OPS_AAM_ENABLED` | `false` | 显示 AAM 登录入口 |
| `OPS_AAM_REQUIRED` | `false` | 强制 AAM 登录，同时禁用本地口令登录 |
| `OPS_AAM_PROVIDER_NAME` | `AAM` | 登录页显示的身份源名称 |
| `OPS_AAM_ISSUER` | 空 | OIDC issuer；设置后可自动 discovery `.well-known/openid-configuration` |
| `OPS_AAM_AUTHORIZATION_URL` / `OPS_AAM_TOKEN_URL` / `OPS_AAM_USERINFO_URL` | 空 | 显式端点（三个都填可绕过 discovery） |
| `OPS_AAM_CLIENT_ID` / `OPS_AAM_CLIENT_SECRET` | 空 | AAM 应用凭据 |
| `OPS_AAM_REDIRECT_URI` | 空 | 必须与 AAM 侧登记完全一致，例如 `https://ops.example.internal/api/v1/auth/aam/callback` |
| `OPS_AAM_SCOPES` | `openid profile email` | 授权 scope |
| `OPS_AAM_USERNAME_CLAIM` / `OPS_AAM_DISPLAY_NAME_CLAIM` / `OPS_AAM_EMAIL_CLAIM` | `preferred_username` / `name` / `email` | 用户信息 claim 名 |
| `OPS_AAM_ROLE_CLAIM` | 空 | 角色/组 claim；支持字符串、空格/逗号分隔或数组 |
| `OPS_AAM_ROLE_MAP` | `{}` | claim 值到 `viewer/operator/admin` 的 JSON 映射 |
| `OPS_AAM_ALLOWED_EMAIL_DOMAINS` | 空 | 逗号分隔的允许邮箱域；空表示不限制（启动安全告警） |
| `OPS_AAM_PKCE` | `true` | 使用 S256 PKCE |
| `OPS_AAM_TOKEN_AUTH_METHOD` | `client_secret_basic` | `client_secret_basic` 或 `client_secret_post` |
| `OPS_AAM_VERIFY_TLS` | `true` | 校验 AAM TLS 证书；仅测试才置 false |
| `OPS_AAM_HTTP_TIMEOUT` | `10` | 调用 AAM discovery/token/userinfo 的超时秒数 |
| `OPS_AAM_AUTO_CREATE_USERS` | `true` | 首次 AAM 登录是否自动创建本地用户 |

启用 AAM（`OPS_AAM_ENABLED` 或 `OPS_AAM_REQUIRED`）时，如果缺少 Client ID、Redirect URI，或既没有 Issuer 也没有完整三端点，应用会**拒绝启动**并在日志给出中文原因。

## 示例

```bash
OPS_AAM_ENABLED=true
OPS_AAM_REQUIRED=false
OPS_AAM_PROVIDER_NAME="集团 AAM"
OPS_AAM_ISSUER=https://aam.example.internal
OPS_AAM_CLIENT_ID=ops-center
OPS_AAM_CLIENT_SECRET=<secret>
OPS_AAM_REDIRECT_URI=https://ops.example.internal/api/v1/auth/aam/callback
OPS_AAM_ALLOWED_EMAIL_DOMAINS=example.internal
OPS_AAM_ROLE_CLAIM=groups
OPS_AAM_ROLE_MAP={"ops-admins":"admin","ops-operators":"operator"}
OPS_AAM_DEFAULT_ROLE=viewer
```

首次上线建议先 `OPS_AAM_ENABLED=true, OPS_AAM_REQUIRED=false`，保留本地管理员兜底并完成 AAM 登录验证；验证通过后再切换 `OPS_AAM_REQUIRED=true`。原有本地管理员账号仍保留在数据库中，可在紧急情况下通过关闭 AAM 强制模式恢复本地登录。

## 常见错误码

登录失败会跳回 `/login?aam_error=<code>`，前端显示对应中文提示：

- `aam_state_invalid`：state 过期、重复使用，或与当前浏览器 Cookie 不匹配
- `aam_email_not_allowed`：邮箱域不在白名单
- `aam_user_disabled`：本地账号被禁用
- `aam_user_not_provisioned`：关闭自动开户且该 AAM 用户尚未开通
- `aam_token_failed` / `aam_userinfo_failed`：AAM 授权码或用户信息验证失败
- `aam_provider_unreachable` / `aam_discovery_failed`：AAM 服务不可达
- `aam_config_invalid`：端点/issuer 配置不合法

## 测试

```bash
.venv/Scripts/python.exe -m pytest tests/test_aam_auth.py -q
```

测试使用本地假 AAM 提供方覆盖：授权跳转、PKCE/nonce、state Cookie 绑定、一次性消费、角色映射、邮箱域限制、同名账号隔离、强制模式禁用本地登录、配置不完整拒绝启动。

## AAM 独立身份中心策略与运维说明

- **TOTP MFA（RFC 6238）**：`mfa_required=true` 且用户已通过 `POST /api/v1/aam/mfa/enroll` + `/verify` 绑定 TOTP 时，`/oauth/authorize` 强制要求 6 位动态口令（30 秒步长、±1 窗口、防重放）；未绑定用户仍可密码登录，但会话与令牌 `mfa_verified=false`。目前仅支持 `totp`，`PUT /api/v1/aam/policies` 传入 `usb_key` 等未实现方式会返回 400。
- **会话策略**：
  - `max_concurrent_sessions`：超出上限时自动撤销最旧活跃会话并写入 `SESSION_SUPERSEDED` 审计。
  - `idle_lock_minutes`：**仅作用于 AAM 自身 SSO 会话**（`aam_sso` Cookie 与 `/oauth/userinfo` 校验）；业务系统由 access token TTL 与 RP 会话绑定控制。
  - `session_timeout_minutes`：OIDC 会话取 `min(client.token_ttl_minutes, policy.session_timeout_minutes)`。
  - `password_rotation_days`：当前版本**未执行**（`GET /api/v1/aam/policies` 返回 `password_rotation_enforced: false`）。
- **RBAC 权限矩阵**：`/api/v1/aam/rbac` 返回 `enforced: false`，仅作为参考模型展示，**不参与运行时鉴权**（运行时鉴权使用 `users.role`：`viewer` / `operator` / `admin`）。
- **审计链校验**：`GET /api/v1/aam/audit/verify` 与 `python -m backend.scripts.verify_aam_audit_chain` 按既有 canonical 格式逐行校验 `prev_hash` 与 `entry_hash`（历史局限：`ip_address` 不参与哈希计算）。
- **生产种子门控与演示数据清理**：生产模式（`OPS_ENV=production`）绝不写入演示 OIDC 客户端、演示会话或演示审计；仅在非生产且 `OPS_SEED_DEMO=true` 时生成，且演示客户端密钥为随机生成的一次性密钥。管理员可通过控制台或 `POST /api/v1/aam/maintenance/purge-demo`（`{"confirm": true}`）清理 `seeded_demo=true` 的演示会话与审计（不会删除已登记的 OIDC 客户端）。
- **`OPS_AAM_DEV_AUTO_APPROVE` 测试钩子隔离**：默认关闭且生产启动硬拒绝；即便在非生产环境显式开启，也**仅允许本机直连 loopback（`127.0.0.1` / `::1`，且无非 loopback 代理头）并使用专用测试客户端 `aam-dev-test-client`**。**严禁在共享开发、联调或演示监听环境中开启该开关。**

## OIDC Introspection、Revocation 与 JWKS 轮换运维

### 端点契约

- `/.well-known/openid-configuration` 已公布 `introspection_endpoint`（`/oauth/introspect`）与 `revocation_endpoint`（`/oauth/revoke`）。
- `POST /oauth/introspect`（RFC 7662）：需通过 `client_secret_basic` 或 `client_secret_post` 客户端认证（失败返回 `401`）；有效令牌返回 `active: true`、`iss`、`aud`/`client_id`、`sub`、`sid`、`jti`、`iat`、`exp`、`scope`、`token_type`、`mfa_verified`（不返回邮箱/口令/组等敏感声明）；无效、过期或已吊销令牌返回 `200 {"active": false}`。
- `POST /oauth/revoke`（RFC 7009）：需客户端认证（失败返回 `401`）；按 JWT 中的 `sid` 吊销对应 `AamSession` 并将 `jti` 写入共享状态吊销表，幂等返回 `200 {"ok": true}`。

### JWKS `kid` 双密钥轮换流程（显式运维操作，不做自动轮换）

AAM 签发的 RS256 JWT 均在 header 中携带 `kid`；`/.well-known/jwks.json` 同时发布 `active` 与 `retired` 公钥，轮换窗口内新旧令牌均可验签，无需停机。

1. **查看当前密钥状态**：
   ```bash
   python -m backend.aam_portal.scripts.rotate_jwks --list
   ```
2. **演练（dry-run，不修改数据库）**：
   ```bash
   python -m backend.aam_portal.scripts.rotate_jwks --rotate --dry-run
   ```
3. **执行显式轮换**：
   ```bash
   python -m backend.aam_portal.scripts.rotate_jwks --rotate --actor <ops-username>
   ```
   操作会生成新的 2048-bit RSA 密钥并置为 `active`，将旧 `active` 密钥置为 `retired`（保留在 JWKS 中），同时写入哈希链审计事件 `KEY_ROTATED`。
4. **验证双密钥共存**：访问 `/.well-known/jwks.json` 确认新旧 `kid` 并存；待旧令牌 TTL 全部过期后再按安全规范下线旧密钥。
5. **控制台入口**：管理员亦可在 AAM 控制台「密钥与证书」Tab 经二次确认调用 `POST /api/v1/aam/keys/rotate`。
