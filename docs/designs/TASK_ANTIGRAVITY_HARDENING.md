# 任务书：反重力分支 —— AAM 策略真实化与前端交付质量（2026-12-18）

- **所属分支**：`feat/standalone-antigravity`
- **工作区路径**：`E:\ops_control_center\worktrees\antigravity`
- **基线**：`main` = `cb56ed9`（当前反重力分支落后 main 6 个提交、领先 0 个提交）
- **开工前**：先 `git merge main`，解决冲突后再动代码；本分支与 dsh 分支并行，遇到同文件冲突优先保留 main 已合并版本，不重写 dsh 的实现。
- **数据安全**：只用 `tests/conftest.py` 的临时 SQLite / `%TEMP%` 临时库；**不得**写 `data/ops_center.db` 或生产库；跑门禁前后记录真实库 mtime。
- **交付方式**：在本分支提交（commit），**不要 push、不要合并 main**；完成后回传每项的实现位置、测试名、门禁实测数字。

---

## 一、本轮范围（反重力负责）

### A-1【P1】AAM 策略从“展示”变为“真实生效”，并把无法生效的项诚实标注

**现象（2026-12-18 复核）**
- `AamPolicyConfig` 只有 `session_timeout_minutes`（SSO cookie）与 `pkce_s256_required` 被运行时读取；`mfa_required`、`mfa_methods`、`idle_lock_minutes`、`max_concurrent_sessions`、`password_rotation_days` 全无读取方。
- 所有会话硬编码 `mfa_verified=True`（`backend/aam_portal/sso.py:79`、`backend/aam_portal/router.py:497,515,1005,1023`、`backend/aam_portal/service.py:343`）。
- `AamRbacMatrix` 只有 AAM 自己的 CRUD，真实鉴权走 `users.role` + `require_role`（`backend/core/security.py:355`）。
- AAM 审计链 `prev_hash/entry_hash` 没有任何校验器；canonical 不含 `ip_address`（`backend/aam_portal/service.py:183`）。

**要求（分四块，可独立提交）**

**1）真实 TOTP MFA（不新增依赖）**
- 迁移 v23（`backend/core/migrations.py` 追加，dsh 占用 v21/v22）新增表 `aam_mfa_credentials`：
  `id、username(unique)、secret_encrypted(Text)、confirmed_at(DateTime,null)、last_used_step(Integer,default -1)、created_at`。
- `backend/aam_portal/service.py` 新增 RFC 6238 TOTP 工具（只用 `hmac/hashlib/base64/struct`）：
  - `generate_totp_secret()`（20 字节 base32）；
  - `totp_code(secret, step)` 6 位；
  - `verify_totp(secret, code, last_used_step)`：30 秒步长、±1 窗口、`hmac.compare_digest`；**拒绝 `step <= last_used_step`（防重放）**，成功后写回 `last_used_step`；
  - secret 用 `backend.core.crypto.encrypt_text/decrypt_text` 加密存储。
- 新增自助接口（普通登录用户可用）：
  - `POST /api/v1/aam/mfa/enroll` → 生成 pending secret，返回 `otpauth://totp/AAM:{username}?secret=...&issuer=AAM`（只返回一次明文 secret，不返回二维码图片）；
  - `POST /api/v1/aam/mfa/verify` `{code}` → 校验后 `confirmed_at=now`；
  - `DELETE /api/v1/aam/mfa`（本人需当前密码；admin 可重置他人）→ 删除凭据并审计 `MFA_RESET`。
- OIDC 登录流程（`GET/POST /oauth/authorize`）：
  - 密码校验通过后，若策略 `mfa_required=true` **且该用户已有 confirmed TOTP** → 登录页显示“动态口令”输入框，POST 必填 `otp`；校验失败 → 401 + `SSO_MFA_FAILED` 审计；成功 → `mfa_verified=True`；
  - 若 `mfa_required=true` 但用户未绑定 → 允许密码登录但会话/令牌 `mfa_verified=False`，并在 AAM 控制台显示“待绑定 MFA”提示（**禁止再写 True**）；
  - `mfa_required=false` → 行为同今天，但 `mfa_verified=False`。
  - `AamAuthCode` 增加 `mfa_verified` 列（同 v23），`_issue_auth_code/_issue_code_for_user` 传值；`token_endpoint` 的 `AamSession` 与 claims 使用该值；`sso.create_sso_session` 增加 `mfa_verified` 参数。
- `mfa_methods` 只支持 `totp`；若策略里含 `usb_key` 等未实现方式，`PUT /policies` 拒绝（400）或 UI 标注“未实现”，二者取一并在文档写清。
- AAM 控制台（`POST /api/v1/auth/login`，`backend/aam_portal/main.py:57-65`）维持本地口令登录，但其 SSO 会话 `mfa_verified=False`（控制台属于本地管理入口，不作为 SSO 强制 MFA 路径），并在 UI 显示绑定入口与提示；**不得**伪造 `True`。
- 前端：AAM 控制台（`frontend/src/views/subsystems/AamPortalView.vue` + `frontend/src/api/aamPortal.ts`）新增“MFA 绑定/重置”面板（展示 otpauth URI、输入 6 位码确认），策略页显示“已绑定/未绑定人数”。

**2）会话策略真实执行**
- `max_concurrent_sessions`：在 `create_sso_session` 与 `token_endpoint` 创建 `AamSession` 前统计该 username 的 active 会话；达到上限则撤销最旧一条并审计 `SESSION_SUPERSEDED`（不拒绝新登录）。
- `idle_lock_minutes`：`AamSession` 增加 `last_seen_at`（v23）；`sso.current_sso_user` 与 `userinfo_endpoint` 更新它；超过 idle 则按 `session_revoked` 拒绝。文档写明“idle 只作用于 AAM 自身 SSO 会话；业务系统由 access token TTL + 会话绑定控制”（dsh D-1）。
- `session_timeout_minutes`：`token_endpoint` 的 `AamSession.expires_at` 取 `min(client.token_ttl_minutes, policy.session_timeout_minutes)`，让策略优先。
- `password_rotation_days`：本轮不实现（涉及共享 `users` 表与 dsh 的 users 接口）；`GET /policies` 增加 `password_rotation_enforced: false`，策略页标注“未执行”。

**3）RBAC 矩阵诚实化**
- `GET /api/v1/aam/rbac` 返回增加 `"enforced": false` 与说明字段；AAM 控制台矩阵页顶部显示“参考模型，不参与运行时鉴权（运行时使用 users.role：viewer/operator/admin）”。**不要**尝试把矩阵接进鉴权（与真实角色模型不一致，风险大于收益）。

**4）AAM 审计链校验**
- `service.verify_aam_audit_chain(db)`：按**现有 canonical 原样**逐行重算（含 ip 不参与——这是现状，文档注明局限），返回 `{ok, checked, first_break_id}`；新增 `GET /api/v1/aam/audit/verify`（admin）与 `backend/scripts/verify_aam_audit_chain.py`（退出码 0/1）。
- 不得修改历史行的哈希算法，否则旧链无法验证。

**回归测试（新增 `tests/test_aam_mfa.py`、`tests/test_aam_policies.py`、`tests/test_aam_audit_chain.py`）**
- RFC 6238 已知向量（SHA-1、30s、6 位截断）+ 同码二次提交被拒（重放）；
- enroll → verify → 登录带 OTP 成功；错误码/过期窗口失败；未绑定用户 `mfa_verified=False`；`mfa_required=false` 不弹 OTP；
- `max_concurrent_sessions=2` 时第 3 次登录撤销最旧会话并写审计；idle 超时拒绝；OIDC 会话过期取策略较小值；
- RBAC 响应含 `enforced=false`；
- 审计链：3 行验证通过、篡改 detail 后失败并给出行 id。

**验收**
- 现有 AAM SSO 测试（`tests/test_aam_idp_sso.py`、`tests/test_subsystem_aam_sso.py`）全部保持绿色；本地 smoke 66/66（未绑定用户不要求 OTP，见门禁）。

---

### A-2【P1】关闭 aam / dev / audit 三个子系统的匿名 API 文档

**现象**
- 线上 `https://aam.xiaolizi.zgywz.top/docs`、`dev`、`audit` 的 `/docs|/redoc|/openapi.json` 匿名 200（2026-12-18 实测）；`backend/core/config.py:297-299` 的 `docs_enabled()` 没有应用到这三个入口。

**要求**
- 在 `backend/core/spa_static.py`（本分支自有）新增 `api_docs_kwargs()`：`settings.docs_enabled()` 为 False 时返回 `{"docs_url": None, "redoc_url": None, "openapi_url": None}`；`backend/aam_portal/main.py:35-40`、`backend/dev_release_hub/main.py:29-34`、`backend/release_audit_hub/main.py:29-34` 的 `FastAPI(...)` 展开该字典。
- 在 `install_security_and_gzip` 的中间件里，生产模式对 `/docs`、`/redoc`、`/openapi.json` 直接 404（防御未来新入口漏配）。
- dsh 的 infra/obs 由其 D-2 自行处理（不要 import dsh 的 `subsystem_hosting` helper，避免跨分支依赖）。

**回归测试（新增 `tests/test_api_docs_gating.py`）**
- 生产模式下三个 `create/app` 的 `/docs|/redoc|/openapi.json` → 404，`/health`/`/health/ready` 200；
- 开发模式 `/docs` 200；
- 现有 `tests/test_static_delivery.py`、`tests/test_spa.py` 不回归。

**验收**
- 生产模式下三个 host 的匿名文档全部关闭（本地用 `OPS_ENV=production` 构造验证）。

---

### A-3【P1】前端交付质量：格式化、按 tab 懒加载、全局错误兜底、旧入口清理、演示填充

**现象（2026-12-18 实测）**
- `npm run format:check` 103 个文件不合格；`npm run lint` 8 warning、`lint:css` 9 error。
- 5 个 shell 顶部静态 import 全部 tab 视图（`frontend/src/views/InfraOpsView.vue:5-7`、`ObservabilityCollabView.vue:6-8` 等），构建产物 dev-release **5.8 MB JS**、obs **6.3 MB JS**（未压缩），无路由级懒加载。
- `mountSubsystemApp`（`frontend/src/appBootstrap.ts:59-88`）无 `app.config.errorHandler`，也没有 `error/unhandledrejection` 兜底。
- 旧单 SPA 入口（`frontend/index.html`、`frontend/src/main.ts`、`frontend/src/App.vue`、`frontend/src/router/index.ts`）仍在版本库；`frontend/dist` 根残留 12-17 13:25 的旧构建。
- `frontend/src/views/LoginView.vue:159-163` 演示快速填充仍提供已删除的 `sre_ops/ops123456`。

**要求**

**1）格式化与 lint**
- 执行 `npm run format` 后 `npm run format:check` 必须 0 差异；`npm run lint` 0 warning、`npm run lint:css` 0 error（含 dsh D-4 允许改的 3 个文件——本分支负责最终格式化，dsh 只做门禁配置）。
- 该提交建议独立为“chore(frontend): prettier format”，避免与功能改动混在一起。

**2）按 tab 懒加载**
- 5 个 shell（`AamPortalView`、`DevReleaseHubSubsystemView`、`ReleaseAuditSubsystemView`、`InfraOpsView`、`ObservabilityCollabView`）与 `BankOpsShell`/`BankSubsystemShell`：tab 视图改为 `defineAsyncComponent(() => import('@/views/...'))`；仅 shell、布局、auth store、UI store 允许静态 import。
- 目标：首次进入各系统首页时，`echarts`/`mermaid`/`xterm` 等重依赖不进首屏请求；记录并回传 5 个 `dist/<app>` 改前/改后的 JS 总量与首屏实际加载列表（网络日志）。建议目标：dev-release/obs 首屏 JS ≤ 1.5 MB（原 5.8/6.3 MB），aam/audit/infra 不增大。
- 静态测试 `tests/lazyShells.spec.ts`：5 个 shell 文件中不存在 `import X from '@/views/` 形式的静态视图导入（shell 内部小组件除外，列白名单）。

**3）全局错误兜底**
- `mountSubsystemApp` 增加 `app.config.errorHandler`、`window.addEventListener('error')`、`window.addEventListener('unhandledrejection')`：统一 `console.error` + `uiStore.notify('页面发生错误…', 'error')`（不新增后端上报接口）；AAM 应用与 4 个业务应用都生效。
- 测试 `tests/errorHandler.spec.ts`：触发组件渲染异常与 rejected promise，断言 toast 调用、且不重复弹窗。

**4）旧入口清理**
- 删除 `frontend/index.html`、`frontend/src/main.ts`、`frontend/src/App.vue`、`frontend/src/router/index.ts`（先确认无引用；`build-all.mjs`/`vite.config.ts` 不依赖它们），并删除 `frontend/dist` 根的旧 `index.html`/`assets`（未跟踪产物，重新 `npm run build` 生成 5 个目录）。
- 旧单体 `backend/main.py` 的 `/` 将不再有旧 SPA（返回构建提示/404 可接受；生产旧单体仅回环）。在回传中说明。
- 测试：`vue-tsc`、`vitest`、`vite build` 5 个 dist 全绿；`git grep 'src/main.ts'` 无引用。

**5）演示快速填充**
- `LoginView.vue` 删除 `sre_ops` 按钮，仅保留 `admin`（仅 `auth.demoMode && auth.localLoginEnabled` 时显示），按钮文案标注“本地演示默认口令”；同步更新 `frontend/tests/loginRace.spec.ts` 等断言。

**验收**
- `npm run format:check`、`lint`、`lint:css`、`type-check`、`test`、`build` 全绿；浏览器证据：点击每个 tab 时才加载对应视图 chunk（附网络请求列表）；首屏包体数字回传。

---

### A-4【P1】AAM 种子门控与默认密钥清除 + 演示身份数据清理

**现象**
- `seed_aam_defaults` 不受 `OPS_SEED_DEMO` 门控且 AAM 启动必跑（`backend/aam_portal/main.py:29`），任何空 AAM 库首启都会写入：4 个默认 OIDC 客户端（弱密钥 `dev-hub-secret-2026` 等，`backend/aam_portal/service.py:233-266`）、3 个虚构用户（`zhanggong/chenyu.cs/zhoumin`）的“活跃会话”、演示审计；匿名 `/.well-known/openid-configuration` 也会懒触发（`router.py:56-58`）。

**要求**
1. 拆分 `seed_aam_defaults`：
   - `ensure_aam_essentials(db)`：策略默认行、RS256 签名密钥（空库时生成）、RBAC 参考矩阵（`enforced=false` 标注见 A-1）；**生产与开发都执行**；
   - `seed_aam_demo(db)`：默认 OIDC 客户端、3 个假会话、演示审计；**仅 `settings.SEED_DEMO` 为 true 且非 production 时执行**；
   - `_ensure_seeded()` 只调用 essentials。
2. 删除 `service.py` 里的字面量弱密钥：demo 客户端密钥改为 `secrets.token_urlsafe(24)`（每次种子生成一次性明文只用于哈希，不回显）；生产客户端一律由 `sync_aam_clients`/管理台登记（dsh D-3 已移除其默认值）。
3. 演示行标记：v23 迁移给 `AamSession`、`AamAuditLog` 增加 `seeded_demo BOOLEAN NOT NULL DEFAULT FALSE`；种子行写 true。对**历史已存在的种子行**做一次性回填：`AamSession.username IN ('zhanggong','chenyu.cs','zhoumin') AND client_id LIKE 'bank-%'` → `seeded_demo=true`（这三个用户在 `users` 表不存在，安全）；审计只回填 `event_type IN ('AAM_BOOTSTRAP','OIDC_TOKEN_ISSUED') AND detail` 精确匹配种子文本的行，避免误标真实审计。
4. 新增管理员接口 `POST /api/v1/aam/maintenance/purge-demo`：默认 dry-run 返回将删除计数；`{"confirm": true}` 才删除 `seeded_demo=true` 的会话/审计并写审计 `AAM_DEMO_PURGED`；**绝不按 client_id 删除客户端**（生产客户端与种子同名但 later 被 sync 重建、未带标记）。
5. 文档：AAM 控制台/`docs/AAM_INTEGRATION.md` 写明“生产不写演示身份数据；控制台可直接注销种子会话”。

**回归测试（新增 `tests/test_aam_seed_gating.py`、`tests/test_aam_purge_demo.py`）**
- `OPS_ENV=production` + 空 AAM 表启动/请求 discovery → 无默认客户端、无假会话、无演示审计；签名密钥/策略仍存在；
- `OPS_ENV=development` + `OPS_SEED_DEMO=true` → 演示行存在且 `seeded_demo=true`；
- purge dry-run 0 删除；confirm 后演示行消失、真实会话（手工插入）保留；客户端行不受影响；
- 回填迁移只标记 3 个虚构用户与精确审计文本。

**验收**
- 生产模式 AAM 登录仍可用（sync 注册的客户端不受影响）；本地 smoke 66/66。

---

### A-5【P2】移动端视口与安全区（含 390×844 模拟证据）

**现象**
- 4 处 `100vh`、0 处 `dvh`；手机浏览器地址栏会压缩可视高度，华为 ArkWeb 无真机验收记录。

**要求**
- 将 `frontend/src/**` 的 4 处 `100vh` 改为 `min-height:100vh; min-height:100dvh` 双写；shell 顶部/底部加 `env(safe-area-inset-*)`（刘海屏/手势条）；检查表格横向滚动在 390px 宽度下可用。
- 用 headless Chrome 390×844（DPR 3）截取 5 个系统首页 + 1 个表格页，记录无横向溢出、无被地址栏遮挡；回传截图路径与 `document.scrollingElement.scrollWidth <= clientWidth` 断言。
- 真机（华为）验收仍是用户动作（见“不派发”清单），不得声称已真机验证。

**验收**
- 新增/更新 `frontend/tests/viewport.spec.ts`（静态断言不再出现裸 `100vh`、含 `100dvh`）；截图与断言证据回传。

---

### A-6【P2】AAM 子系统补齐共享 capabilities 与数据来源标记

**现象**
- 线上 `aam.xiaolizi.zgywz.top/api/v1/system/capabilities` 404（其余 4 个 host 为 401/200），前端读取能力标志的契约在 AAM 上不一致；AAM overview 无法区分演示种子与真实数据。

**要求**
- `backend/aam_portal/main.py` include `backend/api/system.py` 的 router（AAM 可复用共享实现；不改 `system.py` 内容）。
- `GET /api/v1/aam/overview` 增加 `demo_seeded: bool`、`data_source: "seeded_demo" | "mixed" | "live"`（按 `seeded_demo` 行数与真实行数判定）与 `mfa_enrolled_users`/`mfa_unenrolled_users`（A-1 数据）；不改变已有字段。
- 前端 AAM 控制台显示“演示数据/真实数据”与“MFA 绑定覆盖率”。

**回归测试**
- `tests/test_standalone_shared_api.py` 扩展到 `create_aam_app`（或直接在 AAM 入口 TestClient）：`/api/v1/system/capabilities` 未登录 401、登录 200；
- overview 字段断言（种子/混合/真实三态 + MFA 计数）。

---

## 二、本轮不派发（需评审/用户决策，勿在本分支实现）

| 事项 | 原因 |
|---|---|
| API 面收敛（5 个 host 共享 apps/permissions/pipelines 等路径：dev 101 / obs 95 / audit 82 / infra 65 / aam 41 条） | 每个 shell 内嵌的旧视图正在调用跨域 API，删路由会直接打坏页面；需要与前端拆分同批设计，先出方案再改 |
| 平台自监控（5 个子系统 `/metrics`、Prometheus 目标、Alertmanager/Grafana、日志聚合） | 跨 dsh/反重力/部署三层，属于平台级任务；本轮只记录不实施 |
| 华为真机验收、生产演示数据实际清理执行、生产 `/docs` 关闭后的线上复验 | 需要用户设备/生产操作，Agent 不执行 |
| LICENSE 类型、Git tag | 需用户决定；dsh 只写 `docs/RELEASING.md`，不擅自加许可证 |
| `OPS_ADMIN_PASS=admin123` 硬拒绝、Redis pub/sub 亚秒级跨 worker | 开放决策，待用户拍板 |

---

## 三、与 dsh 的边界与协调（重要）

- **允许修改**：`frontend/**`、`backend/aam_portal/**`、`backend/dev_release_hub/**`、`backend/release_audit_hub/**`、`backend/core/spa_static.py`、`backend/api/system.py`（仅 A-6 include，不改内容）、`backend/core/migrations.py`（**只追加 v23 及其 handler**）、`backend/aam_portal/models.py`、`tests/` 下本分支新增用例、`docs/AAM_INTEGRATION.md`、本任务书。
- **禁止修改（dsh 负责）**：`backend/services/**`（含 `aam_service.py`、`subsystem_hosting.py`、`audit_service.py`、`seed_service.py`）、`backend/api/auth.py`、`backend/core/token_service.py`、`backend/core/security.py`、`backend/core/config.py`、`backend/models/models.py`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/main.py`、`docker-compose.yml`、`.env.example`、`deploy/**`、`.github/**`、`CHANGELOG.md`。
- **迁移编号**：dsh 本轮占用 v21（审计链）、v22（种子锁）；本分支使用 **v23**（MFA/会话/演示标记）。合并时若顺序变化，按仓库规则（`backend/core/migrations.py` 顶部注释）重编号并同步迁移测试。
- **同文件冲突预告**：dsh D-4 只对 `frontend/src/views/InfraOpsView.vue`、`ObservabilityCollabView.vue`、`styles/bank-ops.css` 做格式修正；本分支 A-3 会重写这两个 vue 的 import 与渲染。合并时保留本分支结构 + 吸收 dsh 的格式；冲突由编排方统一解决。
- **门禁归属**：dsh 在 CI 增加 `lint`/`lint:css`/`format:check`；本分支必须先让这三个命令本地全绿（含 A-3 格式化），否则 dsh 合并后 CI 会红。

---

## 四、回归确认（开工前逐条核对，不要重复实现）

- 已合并到 main：`/api/v1/system/capabilities` 共享路由（`9608334`）、AAM 写端点 admin-only、`aam_sso` HTML 登录、post-logout 白名单、`tests/test_aam_idp_sso.py`、`tests/test_subsystem_aam_sso.py`、本地 5 进程 runner + smoke 66/66。
- 不要重新引入：`OPS_DEMO_MODE`、`sre_ops` 账号、固定 OIDC 默认密钥、`mfa_verified=True` 硬编码。
- dsh 本轮会改：RP 侧 id_token 校验与 AAM 会话绑定（D-1）、infra/obs docs（D-2）、compose 密钥必填（D-3）。本分支不要做这些；若 A-1 的 `sid`/claims 需要 RP 配合，只在回传中列为依赖。
- 本分支新增测试文件名不得与 dsh 的 `test_aam_session_binding.py` 等重名。

---

## 五、门禁（本分支、临时库）

```bash
git merge main
git worktree list

# 后端
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m pytest tests -q -p no:cacheprovider
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m ruff check backend tests
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m mypy

# 前端
cd frontend
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run format:check
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run lint
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run lint:css
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run type-check
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm test
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run build

# 本地 5 进程 + SSO smoke（A-1/A-4 后必跑）
python deploy/local_subsystems.py --admin-pass <12位以上强口令>
python deploy/smoke_subsystems.py --local --admin-pass <同口令>
```

**验收数字**
- 后端 ≥ **661 passed**，0 failed；ruff/mypy 按当前配置通过。
- 前端 34 文件 / **168 tests**（新增用例后不得低于 168）；`format:check`/`lint`/`lint:css` 0；`vue-tsc` 0 错误；`npm run build` 生成 5 个 dist。
- 覆盖率 branch ≥ **75%**（dsh 在 CI 加阈值；本分支本地用 `--cov=backend` 自查）。
- 本地 smoke **66/66**；A-1 后增加“未绑定 MFA 用户可登录但 `mfa_verified=false`”断言。
- 浏览器证据：懒加载前后首屏请求列表与包体数字、移动端 390×844 截图与溢出断言。
- 真实库 `data/ops_center.db` mtime 前后一致。

---

## 六、回传格式

每项 A-n：实现文件:行、新增/修改测试名、门禁实测数字、遗留风险（如 dsh D-1 依赖、生产旧种子行清理需运维执行）。最后附：
- `git log --oneline main..HEAD`
- 包体改前/改后表（5 个 app）
- 临时库路径与真实库 mtime 对照
- 未完成项与原因（不得静默跳过）

**不要 push、不要合并 main、不要操作生产。**
