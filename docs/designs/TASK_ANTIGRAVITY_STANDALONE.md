# 反重力（Antigravity）子分支任务书 — 5 套独立子系统拆分 + 统一身份 SSO

- **所属分支**：`feat/standalone-antigravity`（从 `main @ 2cbb81d` 切出）
- **工作区路径**：`E:/ops_control_center/worktrees/antigravity`
- **来源**：2026-12-17 本地实测确认的问题与需求澄清：
  1. AAM 页账号菜单「AAM 单点登录刷新」、基础设施/可观测页「AAM 统一身份重新认证」整页跳到 `/api/v1/auth/aam/login`，未启用 AAM 时返回裸 JSON `{"detail":"AAM 登录未启用"}` 死页；从 AAM 左侧「接入子系统」进别的子系统后没有任何返回入口（单向死路）。
  2. **需求**：整套系统必须拆成 **5 个独立子系统**（各自独立前端、独立域名/入口），AAM 作为统一身份提供方——类似 Google 账号：在 AAM 登录一次，可直接进入其它子系统而无需再次输密码。**不是**在一个 SPA 里切 `/subsystems/*` 路由。旧统一平台页面（总览 / 应用中心 / 研发发布 / 镜像仓库 / 监控协同 / 基础设施 / 业务 Wiki / 软件制品库 / 安全与治理）**全部并入** 5 个子系统，不再保留统一平台大页面。AAM 登录验证**复用现有 `users` 表的用户名/密码**。

## 〇、共同契约（与 dsh 任务书一致，双方必须严格遵守）

### 1. 5 个独立系统 / 域名 / 目录 / 入口

| 系统 | compose 域名 | 本地演示 origin | 前端构建产物 | 后端入口 |
|---|---|---|---|---|
| AAM 统一身份与认证中心 | `aam.localhost` | `http://aam.localhost:8181` | `frontend/dist/aam/` | `backend.aam_portal.main:app` |
| 应用与研发交付中心 | `dev.localhost` | `http://dev.localhost:8182` | `frontend/dist/dev-release/` | `backend.dev_release_hub.main:app` |
| 发布审核与合规中心 | `audit.localhost` | `http://audit.localhost:8183` | `frontend/dist/release-audit/` | `backend.release_audit_hub.main:app` |
| 基础设施与运维中心 | `infra.localhost` | `http://infra.localhost:8184` | `frontend/dist/infra/` | `backend.infra_ops.main:app` |
| 可观测性与协同中心 | `obs.localhost` | `http://obs.localhost:8185` | `frontend/dist/obs/` | `backend.obs_collab.main:app` |

- 每个子系统后端进程在自己 origin 上同时提供：本系统前端（`/`、`/static/...`）、`/api/v1/*`、`/health`、`/health/ready`、`/docs`、`/openapi.json`、`/metrics`（如启用）；AAM 另含 `/oauth/*`、`/.well-known/*`。
- 前端构建：`cd frontend && npm run build` 一次构建全部 5 个应用，分别输出 `frontend/dist/<app>/index.html` + `assets/`；`base` 保持 `/static/`（资源 URL 为 `/static/assets/...`）。同时提供分应用脚本 `build:aam`、`build:dev-release`、`build:release-audit`、`build:infra`、`build:obs`（`build` 为 5 个串行/并行构建）。
- 浏览器直接访问 `http://<host>:<port>/`（`*.localhost` 由浏览器解析到 127.0.0.1，无需改 hosts）。

### 2. 登录 / SSO 流程（类 Google 账号）

- **业务子系统**（dev / audit / infra / obs）：**不再提供本地账号密码登录页**。前端启动调用 `GET /api/v1/auth/me`（401）→ 整页跳转同源 `/api/v1/auth/aam/login?next=<当前路径+查询>` → 后端 302 到 AAM（`OPS_AAM_AUTHORIZATION_URL`，compose 为 `http://aam.localhost/oauth/authorize`，本地为 `http://aam.localhost:8181/oauth/authorize`）→ 回跳 `<子系统>/api/v1/auth/aam/callback?code&state` → 后端换 token、绑定/开通本地用户、下发本域刷新 Cookie 并 302 回 `next`（默认 `/`）→ 前端进入系统。
- **AAM 身份提供方**（`backend/aam_portal/router.py`）：
  - `GET /oauth/authorize`：保持现有 client_id / redirect_uri / PKCE 校验。
    - 存在有效 **AAM SSO 会话 Cookie**（名 `aam_sso`，host-only、`HttpOnly`、`SameSite=Lax`、`Path=/`，生产 https 下加 `Secure`，有效期取 `AamPolicyConfig.session_timeout_minutes`，默认 30 分钟）且没有 `prompt=login` → 直接签发授权码并 302 回 `redirect_uri?code=&state=`（这就是“登录过一次，其它子系统免密进入”）。
    - 否则：浏览器请求（`Accept` 含 `text/html`）→ 返回 **HTML 登录页**（自包含内联样式/无外部 CDN；银行红黑配色；表单含用户名/密码，隐藏字段保留 client_id、redirect_uri、response_type、scope、state、nonce、code_challenge、code_challenge_method、prompt）；非浏览器请求（`Accept` 不含 `text/html`，兼容旧单测/脚本）→ 维持现在的 JSON `{"status":"login_required", ...}`。
  - `POST /oauth/authorize`（`application/x-www-form-urlencoded`）：
    - 校验 client / redirect_uri / PKCE（同现在）。
    - **用 `username` + `password` 校验现有 `users` 表**（用户存在、`verify_password` 通过、`is_active` 为真）；失败 → 重新渲染登录页（HTTP 401，提示“用户名或密码错误”）并写 AAM 审计（登录失败）；成功 → 角色/姓名/邮箱取该用户在 `users` 表的 `role`、`full_name`、`email`（**不再接受表单传入的 `role`**），建立 `AamSession`（写 `aam_sessions`，状态 active）与 `aam_sso` Cookie，签发授权码并 302 回 `redirect_uri?code=&state=`，写 AAM 审计（登录成功）。
    - `auto_approve=true` 钩子仅在环境变量 `OPS_AAM_DEV_AUTO_APPROVE=true`（默认 false）时可用；`OPS_ENV=production` 时必须被 `config.fatal_security_error()` 拒绝启动。供冒烟脚本/测试使用。
  - `GET /oauth/logout`：清除 `aam_sso` Cookie、把对应会话标记为已结束；若带 `post_logout_redirect_uri` 且其 origin 在 `OPS_AAM_POST_LOGOUT_REDIRECTS`（逗号分隔，默认含 5 个 compose host 与 5 个本地 `http://*.localhost:818x` origin）内 → 302 到该地址，否则 302 到 AAM 自己的登录页。
  - **AAM 控制台登录**：AAM 应用（`aam.localhost`）的 `/login` 页用现有 `POST /api/v1/auth/login`（用户名/密码）登录控制台；在 AAM 域登录成功时必须**同时建立 `aam_sso` Cookie**（实现方式自定，例如在 aam_portal 内新增登录路由同时返回 token + refresh cookie + 设置 `aam_sso`）。这样先登录 AAM 再访问其它子系统自动免密。
- **退出登录**：业务子系统「退出登录」→ `POST /api/v1/auth/logout` 清本域会话 → 整页跳 `http://<AAM>/oauth/logout?post_logout_redirect_uri=<encodeURIComponent(本系统 origin + '/')>`（清 AAM SSO，再回到本系统 → 未登录 → 跳 AAM 登录页）。AAM 控制台「退出登录」同样清本地会话 + 跳 `/oauth/logout`。
- **AAM 未启用/未配置时**（如本地只起单个业务子系统）：业务子系统前端从 `GET /api/v1/auth/config` 的 `aam_enabled=false` 得知后**不渲染**「AAM 重新认证」入口（也绝不整页跳一个返回 JSON 的地址）；后端 `/api/v1/auth/aam/login` 对浏览器请求返回 HTML 503 提示页由 dsh 负责。
- 业务子系统不得再接受本地密码登录：部署/本地运行器设置 `OPS_AAM_ENABLED=true`、`OPS_AAM_REQUIRED=true`（`local_login_enabled=false`，后端 `/api/v1/auth/login` 已会拒绝）。

### 3. 跨系统入口（子系统切换）

- 每个子系统应用页头提供「子系统切换」入口（菜单/下拉，列出 5 个系统并标出当前系统），链接为目标系统的**绝对 URL**：
  - 构建期环境变量（Vite）：`VITE_AAM_URL`、`VITE_DEV_RELEASE_URL`、`VITE_AUDIT_URL`、`VITE_INFRA_URL`、`VITE_OBS_URL`；
  - 默认值（本地直跑）：`http://aam.localhost:8181`、`http://dev.localhost:8182`、`http://audit.localhost:8183`、`http://infra.localhost:8184`、`http://obs.localhost:8185`；
  - compose 构建参数（dsh 传入）：`http://aam.localhost`、`http://dev.localhost`、`http://audit.localhost`、`http://infra.localhost`、`http://obs.localhost`。
- AAM 控制台左侧「接入子系统」列表的 4 个条目改为指向对应系统的绝对 URL（不再 `router.push('/subsystems/...')`）。
- 旧页面内的跨页跳转（如 `router.push('/dev-release')`、`/governance`、`/wiki` 等）按新归属改成同应用内路由或跨系统绝对 URL，不能出现死链。
- 根路径 `/`：每个业务子系统直接渲染自己的主页面（不再有 `/subsystems/*` 前缀，旧 `/subsystems/*` 路由无需保留）。

### 4. 静态托管契约（每个子系统后端）

每个子系统后端入口（反重力：`aam_portal/main.py`、`dev_release_hub/main.py`、`release_audit_hub/main.py`；dsh：`infra_ops/main.py`、`obs_collab/main.py`）都按同一规则托管自己那一个 app 的 dist：
- 目录：环境变量 `OPS_FRONTEND_DIST`（compose 设 `/app/frontend/<app>`），默认 `<repo>/frontend/dist/<app>`；
- `/static` → 静态文件（`/static/assets/*` 带 hash：`Cache-Control: public, max-age=31536000, immutable`；其它静态文件不缓存）；
- `/` 及非 API 路径 → SPA 回退返回 `index.html`（`Cache-Control: no-cache`），**绝不吞掉** `/api`、`/ws`、`/health`、`/health/ready`、`/docs`、`/openapi.json`、`/metrics`、`/oauth`、`/.well-known`、`/static`；
- 启用 gzip（放在安全中间件内，保持现有静态交付约束：hash 资源 immutable + gzip、SPA 壳 no-cache）。参照 `backend/main.py:178-240,409-436` 现有实现。
- 旧单体 `backend/main.py` 的 SPA 托管与 `tests/test_static_delivery.py` 随之调整：单体不再托管统一前端（或按你的实现改为可选），该测试改为覆盖你负责的 3 个子系统入口的静态交付不变量；`backend/main.py` 的 API 路由部分不要改。

## 一、反重力实施范围

### Task A1：前端拆分为 5 个独立应用
- 在 `frontend/` 内建立 5 个独立入口（建议 `frontend/apps/<app>/index.html + main.ts + router.ts + App.vue`，共享代码用 `frontend/src/` 或 `frontend/src/shared/`），每个应用只注册自己系统的路由与守卫，使用各自子系统壳：`BankSubsystemShell`（AAM / 研发交付 / 发布审核）、`BankOpsShell`（基础设施 / 可观测）；两套壳都补上「子系统切换」入口与统一退出流。
- 旧的统一壳 `AppLayout.vue`、`/subsystems/*` 路由与旧统一首页规划随拆分废弃（组件可移入各应用或删除；**不要保留一个能访问全部页面的统一入口**）。
- 每个应用独立构建到 `frontend/dist/<app>/`：`vite.config.ts` 按 `APP` 选择入口与 `outDir`，`base` 保持 `/static/`；`package.json` 提供 `build`（全部 5 个）与 `build:aam` / `build:dev-release` / `build:release-audit` / `build:infra` / `build:obs`；`type-check`、`test` 继续可用。
- 前端单测全部保留并适配新结构；新增：5 个入口各自可挂载、路由与守卫（未登录跳 `/api/v1/auth/aam/login?next=`；AAM 应用 `/login` 例外）、子系统切换链接（VITE_* 默认值与覆盖）、AAM 页左侧条目指向绝对 URL。

### Task A2：旧统一平台页面按归属并入 5 个子系统（功能不丢）
参考映射（最终路由路径与组件组织由你决定，但每个旧页面必须且只在一个子系统里可达；旧页面内引用其它系统的链接改为跨系统绝对 URL）：

| 旧页面 / 视图 | 归入系统 |
|---|---|
| `LoginView`（本地账号登录，作为 AAM 控制台登录页） | AAM |
| `AamPortalView`（AAM 控制台 6 页签） | AAM |
| `UsersView`、`GovernanceView` 的「权限申请审批」「我的授权」「用户管理」 | AAM |
| `AppCenterView`（应用中心） | 研发交付 |
| `DevReleaseHubView`（研发发布全部页签：变更与测试比对 / 分层变量 / 可视化流水线 / 标准流水线与投产审批 / 发布记录与冻结包 / 旧版发布工具 / PaaS·GitOps 交付） | 研发交付（与发布审核中心重叠的面板可保留在研发交付或并入发布审核，交付说明写明） |
| `ImageRegistryView`（镜像仓库晋级） | 研发交付 |
| `SoftwarePackagesView`（软件制品库） | 研发交付 |
| `ReleaseAuditSubsystemView`（发布审核与合规中心 6 页签） | 发布审核 |
| `GovernanceView` 的「审计日志」「发布审核设置」（`AuditView`、`ReleaseSettingsView`） | 发布审核（与“规范知识库与审计”共存或合并） |
| `InfraOpsView`（基础设施与运维中心 5 页签） | 基础设施 |
| `CmdbView`、`BatchView`、`SshView`（旧 CMDB / 批量运维 / Web 终端） | 基础设施 |
| `ObservabilityCollabView`（可观测性与协同中心 5 页签） | 可观测协同 |
| `MonitorCollabView`、`DashboardView`、`WikiView`（旧监控协同 / 总览 / 业务 Wiki） | 可观测协同 |

- 旧组件依赖 `AppLayout`/统一导航的部分适配到子系统壳内（保持红黑设计规范与现有交互）；原有功能入口不丢。
- 你负责的 3 个后端入口按新页面依赖补齐挂载：
  - `backend/aam_portal/main.py`：OIDC + aam_api + auth + AAM 控制台/用户管理/权限审批所需路由（如 `users`、`permissions`、`apps` 等）；
  - `backend/dev_release_hub/main.py`：现有 auth / apps / permissions / variables / pipelines / registries / packages / paas + 页面实际调用的其它路由（如 `release_audit`、`wiki`、`collaborations` 等按需补齐）；
  - `backend/release_audit_hub/main.py`：现有 auth / apps / audit / permissions / pipelines / release_audit / variables + 页面所需其它路由（如 `users` 等）。
- `backend/api/auth.py`（依赖方 SSO）属 dsh 本轮范围，你不要改。

### Task A3：AAM 身份提供方登录页与 SSO 会话（`backend/aam_portal/**`）
- 按「共同契约 §2」实现：`GET/POST /oauth/authorize` 的 HTML 登录页 + `users` 表密码校验 + `aam_sso` Cookie + 已登录直接签发授权码 + `prompt=login` 强制重登 + `GET /oauth/logout` + `OPS_AAM_DEV_AUTO_APPROVE` 门控（并在 `config.fatal_security_error()` 中禁止生产开启）+ AAM 域控制台登录同时建立 `aam_sso`。
- 登录页/错误页自包含（内联 CSS、无外链、银行红黑配色）。
- 同步更新 AAM 测试：`tests/test_antigravity_subsystems.py` 中旧的 `/oauth/authorize` 直接 POST username/role 拿 JSON 的用例改为密码登录或显式开启 `OPS_AAM_DEV_AUTO_APPROVE`；新增：
  - 浏览器 GET `/oauth/authorize`（无 Cookie、`Accept: text/html`）返回 HTML 登录页；非 HTML 请求仍是 JSON；
  - POST 正确密码 → 302 带 code+state，`Set-Cookie: aam_sso`（HttpOnly/SameSite=Lax）；错误密码 → 401 HTML 且不建会话；
  - 带 `aam_sso` Cookie 再次 GET `/oauth/authorize`（不同 client）→ 直接 302 签发 code；`prompt=login` → 仍显示登录页；
  - `/oauth/logout` 清 Cookie 且只允许白名单内 `post_logout_redirect_uri`；
  - `OPS_AAM_DEV_AUTO_APPROVE` 默认关闭时 `auto_approve=true` 不生效。

### Task A4：三个入口托管各自前端 + 静态交付测试
- 按「共同契约 §4」在 `aam_portal/main.py`、`dev_release_hub/main.py`、`release_audit_hub/main.py` 加入 SPA 静态托管（`OPS_FRONTEND_DIST` + 默认 `frontend/dist/<app>`）、`/static` immutable、SPA 壳 no-cache、gzip。
- 同步调整 `tests/test_static_delivery.py` 覆盖你负责的 3 个入口；`frontend/dist/<app>` 缺失时给出“请先 `cd frontend && npm ci && npm run build`”的明确失败信息。

## 二、禁止改动（dsh 范围）
`backend/api/auth.py`、`backend/services/aam_service.py`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/api/{cmdb,batch,ssh,alerts,observability,collaborations,dashboard,wiki,users,audit}.py`（只读引用其路由，不修改）、`docker-compose.yml`、`deploy/**`、`.env.example`、`tests/test_gateway_config.py`、`tests/test_subsystem_aam_sso.py`、`tests/test_infra_ops.py`、`tests/test_obs_collab.py`、`tests/test_deploy_config.py`。

## 三、验收门禁
- 前端：`cd frontend && npm ci && npm run type-check && npm test && npm run build` 全绿；`frontend/dist/{aam,dev-release,release-audit,infra,obs}/index.html` 均存在；各应用产物无外部 CDN 引用。
- 后端：`python -m pytest tests -q` 全绿（与 dsh 分支合并后跑全量；单独分支至少保证你负责的测试文件与不依赖 `frontend/dist/<app>` 的用例通过，并在交付说明注明）。
- 交付说明：改动文件清单、5 个应用路由表（每个旧页面的新归属）、新增测试名、门禁命令输出、与 dsh 契约的任何偏差。
