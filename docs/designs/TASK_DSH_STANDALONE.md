# dsh 子分支任务书 — 5 套独立子系统拆分 + 统一身份 SSO（依赖方 / 网关 / 本地运行器）

- **所属分支**：`feat/standalone-dsh`（从 `main @ 2cbb81d` 切出）
- **工作区路径**：`E:/ops_control_center/worktrees/dsh`
- **来源**：2026-12-17 本地实测确认的问题与需求澄清：
  1. AAM 页账号菜单「AAM 单点登录刷新」、基础设施/可观测页「AAM 统一身份重新认证」整页跳到 `/api/v1/auth/aam/login`，未启用 AAM 时返回裸 JSON `{"detail":"AAM 登录未启用"}` 死页；从 AAM 左侧进别的子系统后没有任何返回入口。
  2. **需求**：整套系统必须拆成 **5 个独立子系统**（各自独立前端、独立域名/入口），AAM 作为统一身份提供方——类似 Google 账号：在 AAM 登录一次，可直接进入其它子系统而无需再次输密码。**不是**在一个 SPA 里切 `/subsystems/*` 路由。旧统一平台页面全部并入 5 个子系统，不再保留统一平台大页面。AAM 登录验证**复用现有 `users` 表的用户名/密码**。
- 你的范围：依赖方 SSO 端点与流程、基础设施/可观测两个子系统入口（挂载旧路由 + 托管各自前端）、compose/Traefik/Dockerfile、本地无 Docker 五进程运行器、冒烟脚本、网关/部署文档与相关测试。**前端（全部）与 AAM 身份提供方（`backend/aam_portal/**`）、研发交付/发布审核入口由反重力负责。**

## 〇、共同契约（与反重力任务书一致，双方必须严格遵守）

### 1. 5 个独立系统 / 域名 / 目录 / 入口

| 系统 | compose 域名 | 本地演示 origin | 前端构建产物 | 后端入口 |
|---|---|---|---|---|
| AAM 统一身份与认证中心 | `aam.localhost` | `http://aam.localhost:8181` | `frontend/dist/aam/` | `backend.aam_portal.main:app` |
| 应用与研发交付中心 | `dev.localhost` | `http://dev.localhost:8182` | `frontend/dist/dev-release/` | `backend.dev_release_hub.main:app` |
| 发布审核与合规中心 | `audit.localhost` | `http://audit.localhost:8183` | `frontend/dist/release-audit/` | `backend.release_audit_hub.main:app` |
| 基础设施与运维中心 | `infra.localhost` | `http://infra.localhost:8184` | `frontend/dist/infra/` | `backend.infra_ops.main:app` |
| 可观测性与协同中心 | `obs.localhost` | `http://obs.localhost:8185` | `frontend/dist/obs/` | `backend.obs_collab.main:app` |

- 每个子系统后端进程在自己 origin 上同时提供：本系统前端（`/`、`/static/...`）、`/api/v1/*`、`/health`、`/health/ready`、`/docs`、`/openapi.json`、`/metrics`（如启用）；AAM 另含 `/oauth/*`、`/.well-known/*`。
- 前端构建：`cd frontend && npm run build` 一次构建全部 5 个应用，分别输出 `frontend/dist/<app>/index.html` + `assets/`；`base` 保持 `/static/`。同时提供 `build:<app>` 分应用脚本。
- 浏览器直接访问 `http://<host>:<port>/`（`*.localhost` 由浏览器解析到 127.0.0.1，无需改 hosts）。

### 2. 登录 / SSO 流程（类 Google 账号）

- **业务子系统**（dev / audit / infra / obs）：**不再提供本地账号密码登录页**。前端启动调用 `GET /api/v1/auth/me`（401）→ 整页跳转同源 `/api/v1/auth/aam/login?next=<当前路径+查询>` → 后端 302 到 AAM（`OPS_AAM_AUTHORIZATION_URL`，compose 为 `http://aam.localhost/oauth/authorize`，本地为 `http://aam.localhost:8181/oauth/authorize`）→ 回跳 `<子系统>/api/v1/auth/aam/callback?code&state` → 后端换 token、绑定/开通本地用户、下发本域刷新 Cookie 并 302 回 `next`（默认 `/`）→ 前端进入系统。
- **AAM 身份提供方**（`backend/aam_portal/router.py`，反重力负责实现）：
  - `GET /oauth/authorize`：有效 `aam_sso` Cookie（host-only、`HttpOnly`、`SameSite=Lax`、`Path=/`，生产 https 加 `Secure`，TTL 取 `session_timeout_minutes`）且无 `prompt=login` → 直接 302 签 code；否则浏览器（`Accept` 含 `text/html`）→ HTML 登录页（用户名/密码 + 隐藏的 client_id/redirect_uri/scope/state/nonce/code_challenge/method/prompt）；非浏览器 → JSON `{"status":"login_required", ...}`。
  - `POST /oauth/authorize`（form）：`username` + `password` 校验现有 `users` 表；失败 401 HTML；成功按该用户 `role/full_name/email` 签发 code、建 AamSession 并 Set-Cookie `aam_sso`，302 回 `redirect_uri?code=&state=`。`auto_approve=true` 仅在 `OPS_AAM_DEV_AUTO_APPROVE=true` 时生效（`OPS_ENV=production` 禁止开启）。
  - `GET /oauth/logout`：清 `aam_sso`、结束会话；`post_logout_redirect_uri` 仅允许 `OPS_AAM_POST_LOGOUT_REDIRECTS` 白名单内 origin，否则 302 到 AAM 登录页。
  - AAM 控制台（aam 域）登录成功也建立 `aam_sso`。
- **退出登录**：业务子系统「退出登录」→ `POST /api/v1/auth/logout` 清本域会话 → 整页跳 `http://<AAM>/oauth/logout?post_logout_redirect_uri=<encodeURIComponent(本系统 origin + '/')>`。
- **AAM 未启用/未配置时**：业务子系统前端据 `GET /api/v1/auth/config` 的 `aam_enabled=false` 隐藏「AAM 重新认证」入口；后端 `/api/v1/auth/aam/login` 对浏览器请求返回 **HTML 503 提示页**（“AAM 统一身份未配置”，可含返回/重试链接），**绝不返回裸 JSON 页面**（非浏览器请求可保留 JSON）。
- 业务子系统不得再接受本地密码登录：运行环境设 `OPS_AAM_ENABLED=true`、`OPS_AAM_REQUIRED=true`（`local_login_enabled=false`）。

### 3. 跨系统入口（子系统切换）
- 每个子系统应用页头「子系统切换」入口列出 5 个系统（绝对 URL），构建期变量 `VITE_AAM_URL`、`VITE_DEV_RELEASE_URL`、`VITE_AUDIT_URL`、`VITE_INFRA_URL`、`VITE_OBS_URL`；默认 `http://aam.localhost:8181`、`http://dev.localhost:8182`、`http://audit.localhost:8183`、`http://infra.localhost:8184`、`http://obs.localhost:8185`；compose 构建参数传 `http://aam.localhost`、`http://dev.localhost`、`http://audit.localhost`、`http://infra.localhost`、`http://obs.localhost`。
- 根路径 `/` 直接是本系统主页面（不再有 `/subsystems/*` 前缀）。

### 4. 静态托管契约（每个子系统后端）
每个子系统后端入口（反重力：`aam_portal/main.py`、`dev_release_hub/main.py`、`release_audit_hub/main.py`；dsh：`infra_ops/main.py`、`obs_collab/main.py`）都按同一规则托管自己那一个 app 的 dist：
- 目录：`OPS_FRONTEND_DIST`（compose 设 `/app/frontend/<app>`），默认 `<repo>/frontend/dist/<app>`；
- `/static` 静态文件（`/static/assets/*` hash 资源：`Cache-Control: public, max-age=31536000, immutable`；其它不缓存）；
- `/` 与非 API 路径 → SPA 回退 `index.html`（`Cache-Control: no-cache`），**绝不吞掉** `/api`、`/ws`、`/health`、`/health/ready`、`/docs`、`/openapi.json`、`/metrics`、`/oauth`、`/.well-known`、`/static`；
- gzip 启用（放在安全中间件内，hash 资源 immutable + gzip、SPA 壳 no-cache）。参照 `backend/main.py:178-240,409-436`。

## 一、dsh 实施范围

### Task D1：依赖方 SSO 流程（`backend/api/auth.py`、`backend/services/aam_service.py`）
- `/api/v1/auth/aam/login`：未配置 AAM（`not settings.aam_ready()`）时：浏览器（`Accept` 含 `text/html`）→ **HTML 503 提示页**（“AAM 统一身份未配置”，自包含样式）；非浏览器 → 保留 JSON 404。已配置 → 现有 302 流程（state Cookie host-only/`SameSite=Lax`/https 时 `Secure`、PKCE S256、nonce、`next` 进入 state 记录并按 `safe_next_path` 校验）。
- `/api/v1/auth/aam/callback`：保持 state Cookie 绑定校验；换 token（client_secret + PKCE verifier）、取 userinfo、`resolve_aam_user`、下发本域刷新 Cookie（HttpOnly/`SameSite=Lax`/`Path=/`，https 时 `Secure`）；302 到安全 `next`（默认 `/`）；失败走 `_aam_frontend_redirect` 带 `aam_error` 交给前端提示（不对浏览器返回裸 JSON）。确认各子系统会话互相独立（Cookie 仅限本域）。
- `POST /api/v1/auth/logout`：清本域会话（已有）；核对 `AAM_REQUIRED=true` 时 `POST /api/v1/auth/login` 被拒（403/禁用）且 `GET /api/v1/auth/config` 返回 `aam_enabled=true, aam_required=true, local_login_enabled=false`。
- 测试（`tests/test_subsystem_aam_sso.py` 扩充）：aam 未配置时浏览器 GET `/api/v1/auth/aam/login` 返回 HTML（非 JSON）；配置时 302 到 authorize 且含 PKCE S256/state；callback 校验 state、成功建会话（沿用现有 fake provider/monkeypatch 方式）；`AAM_REQUIRED=true` 本地登录被拒；logout 清 Cookie。

### Task D2：基础设施 / 可观测入口挂载旧路由 + 各自前端静态托管
- `backend/infra_ops/main.py`：在现有 auth + infra_router 基础上挂载旧「基础设施 / 批量运维 / Web 终端」页面调用的路由：`cmdb.router`（prefix `/api/v1`）、`batch.router`、`ssh.router`（**不带 API 前缀**，含 WebSocket `/ws/ssh/{asset_id}`；参照 `backend/main.py:312`），以及 `CmdbView`/`BatchView`/`SshView` 实际调用的其它接口（按视图代码核对补齐）；按契约 §4 托管 `frontend/dist/infra`。
- `backend/obs_collab/main.py`：在现有 auth + obs_router 基础上挂载旧「总览 / 监控协同 / 业务 Wiki」页面调用的路由：`dashboard.router`、`alerts.router`、`observability.router`（含 WebSocket `/api/v1/observability/ws/logs`）、`collaborations.router` + `collaborations.notifications_router`、`wiki.router` 等（按视图代码核对）；按契约 §4 托管 `frontend/dist/obs`。
- 保持 `lifespan` 的 `init_db`/demo seed 行为、`/health`、`/health/ready`。
- 测试（`tests/test_infra_ops.py`、`tests/test_obs_collab.py` 增补或新增测试文件）：入口暴露旧路由（如 `/api/v1/cmdb/assets`、`/api/v1/batch/jobs`、`/api/v1/dashboard/...`、`/api/v1/alerts/...`、`/api/v1/wiki/...` 等返回 401 而非 404/SPA）；SPA 静态托管不变量（`/static/assets/*` immutable+gzip、`/` 与深链返回 index.html no-cache、`/api/*` 不被回退吞掉、dist 缺失时明确报错）。

### Task D3：Dockerfile / Compose / Traefik 编排
- `deploy/Dockerfile`：node 阶段执行 `npm ci && npm run build` 产出 5 个 dist，运行镜像包含 `/app/frontend/<app>/`（按反重力产出的 `frontend/dist/<app>` 布局）。
- `docker-compose.yml`：
  - 5 个子系统服务增加 `OPS_FRONTEND_DIST=/app/frontend/<app>`；
  - 4 个业务子系统（`dev-release-hub`、`release-audit`、`infra-ops`、`obs-collab`）补：`OPS_AAM_ENABLED=true`、`OPS_AAM_REQUIRED=true`、`OPS_AAM_AUTHORIZATION_URL=http://aam.localhost/oauth/authorize`、`OPS_AAM_TOKEN_URL=http://aam-portal:8000/oauth/token`、`OPS_AAM_USERINFO_URL=http://aam-portal:8000/oauth/userinfo`、`OPS_AAM_CLIENT_ID` / `OPS_AAM_CLIENT_SECRET` / `OPS_AAM_REDIRECT_URI=http://<host>/api/v1/auth/aam/callback`（与 `aam-clients-sync` 的 4 个客户端一致）、角色映射（`OPS_AAM_ROLE_CLAIM=role`、`OPS_AAM_ROLE_MAP={"admin":"admin","operator":"operator","viewer":"viewer"}`、`OPS_AAM_DEFAULT_ROLE=viewer`）、`OPS_ENV=${OPS_ENV:-production}`；
  - `aam-portal`：`OPS_FRONTEND_DIST=/app/frontend/aam`、`OPS_AAM_DEV_AUTO_APPROVE=${OPS_AAM_DEV_AUTO_APPROVE:-false}`、`OPS_AAM_POST_LOGOUT_REDIRECTS`；AAM 自身 `OPS_AAM_ENABLED=false`（现有 `x-subsystem-env` 共享块只给 4 个业务子系统用，注意别让 AAM 继承 `OPS_AAM_REQUIRED=true`）；
  - 5 个子系统服务构建参数传 `VITE_AAM_URL` 等 5 个（值为 `http://<host>`，端口 80）；
  - 保留现有 `aether-api`、`celery-worker`、`scheduler`、`prometheus`、`db`、`redis` 服务；若调整共享 env 需同步调整 `tests/test_deploy_config.py`、`tests/test_engineering_contract.py`（保持断言意图）。
- `deploy/traefik/dynamic.yml`：每个 host 的 `/api`、`/oauth`、`/.well-known`、`/health`、`/docs`、`/openapi.json`、`/metrics` → 对应子系统服务；其余（`/` 页面与 `/static`）→ **同一子系统服务**（不再指向共享 `frontend` 服务，移除或停用共享 `frontend` 路由与服务）；保留 `aam-clients-sync`。
- `.env.example`：新增 `OPS_AAM_DEV_AUTO_APPROVE=false`、`OPS_AAM_POST_LOGOUT_REDIRECTS`（默认含 5 个 compose host 与本地 5 origin）、VITE 构建参数说明；更新/删除“统一 Vue 3 SPA / 共享 frontend 服务”等过时描述；保证 `test_engineering_contract.py` 的 OPS_* 全覆盖（若反重力在 config.py 新增 `OPS_AAM_DEV_AUTO_APPROVE`/`OPS_AAM_POST_LOGOUT_REDIRECTS`，必须同步写入 `.env.example`）。

### Task D4：本地无 Docker 五进程运行器（新增 `deploy/local_subsystems.py` 或等价脚本）
- 一条命令启动 5 个 uvicorn 进程（契约 §1 本地列）：aam `127.0.0.1:8181`、dev `:8182`、audit `:8183`、infra `:8184`、obs `:8185`；浏览器访问 `http://aam.localhost:8181` 等。
- 共用一套全新临时 SQLite（`OPS_DATABASE_URL=sqlite:///<temp>/ops_center.db`，默认系统临时目录，不碰仓库 `data/`）、`OPS_SEED_DEMO=true`、`OPS_RUN_COLLECTOR=true`（可关）、`OPS_REMOTE_METRICS_ENABLED=false`、`OPS_REGISTRY_MODE=simulation`、5 进程共用同一组随机 `OPS_SECRET_KEY`/`OPS_DATA_KEY`；管理员口令取 `OPS_ADMIN_PASS`（缺省用本地演示口令并在日志提示）。
- AAM 进程：`OPS_ENV=development`、`OPS_AAM_ENABLED=false`、`OPS_AAM_DEV_AUTO_APPROVE=false`、`OPS_AAM_POST_LOGOUT_REDIRECTS` 含 5 个本地 origin、`OPS_FRONTEND_DIST=<repo>/frontend/dist/aam`。
- 4 个业务子系统进程：`OPS_ENV=development`、`OPS_AAM_ENABLED=true`、`OPS_AAM_REQUIRED=true`、`OPS_AAM_AUTHORIZATION_URL=http://aam.localhost:8181/oauth/authorize`、`OPS_AAM_TOKEN_URL=http://127.0.0.1:8181/oauth/token`、`OPS_AAM_USERINFO_URL=http://127.0.0.1:8181/oauth/userinfo`、`OPS_AAM_CLIENT_ID/SECRET/REDIRECT_URI=http://<host>:<port>/api/v1/auth/aam/callback`、角色映射同上；`OPS_FRONTEND_DIST=<repo>/frontend/dist/<app>`。
- 启动后自动向 AAM 登记 4 个 OIDC 客户端（复用/扩展 `backend/scripts/sync_aam_clients.py`，支持本地 AAM base URL 与本地回调地址），等待 5 个 `/health/ready` 就绪；打印 5 个访问地址与登录提示；Ctrl+C 统一退出。可选参数 `--port-base`、`--no-seed` 等。

### Task D5：冒烟脚本 `deploy/smoke_subsystems.py`
- 按新拓扑重写（支持 `--gateway` 与 `--local` 两种入口）：5 个 host 首页各自返回本系统自己的前端（断言 5 份首页/资源引用不同）；未登录访问业务 API 401。
- 完整 SSO：dev 的 `/api/v1/auth/aam/login?next=/` → 302 到 aam host authorize → 无 SSO Cookie 时返回 HTML 登录页 → POST `admin` + 密码（`--admin-pass`/环境变量）或显式开启的 `auto_approve` 钩子 → 回跳 dev callback → `/api/v1/auth/me` 200（admin）；用同一 AAM Cookie 访问 audit / infra / obs 的 authorize → **直接 302 签发 code（不再出现登录页）** → 各自 callback → me 200（SSO 免密证明）；篡改 code/state → 401 或错误重定向；AAM `/oauth/logout` 后再 authorize → 回到登录页。
- 输出 PASS/FAIL 汇总。

### Task D6：文档与测试
- `docs/SUBSYSTEMS_GATEWAY.md` 更新为新拓扑（5 域名/端口、SSO 流程、本地运行器用法、冒烟用法、生产注意：`OPS_AAM_DEV_AUTO_APPROVE` 必须关闭、https 下 Cookie Secure）。
- 更新 `tests/test_gateway_config.py`（每 host 页面路由到各自子系统服务、无共享 frontend 路由、compose 5 服务 env/构建参数、sync 任务）、`tests/test_deploy_config.py` / `tests/test_engineering_contract.py`（如 compose/.env 有调整则同步，保持断言意图）。

## 二、禁止改动（反重力范围）
`frontend/**`（全部）、`backend/aam_portal/**`、`backend/dev_release_hub/**`、`backend/release_audit_hub/**`、`backend/core/config.py`（新环境变量由反重力在 config.py 新增，你只在 `.env.example`/compose 里按契约名称使用）、`tests/test_antigravity_subsystems.py`、`tests/test_static_delivery.py`、`backend/main.py` 的 SPA 托管段。

## 三、验收门禁
- 后端：`python -m pytest tests -q` 全绿（与反重力分支合并后跑全量；静态交付相关测试需先 `cd frontend && npm ci && npm run build` 产出 5 个 dist）。
- 本地运行器实跑：`python deploy/local_subsystems.py` 能起 5 个进程；`python deploy/smoke_subsystems.py --local ...` PASS（把输出贴进交付说明）。
- 交付说明：改动文件、测试名、门禁命令输出、与契约的任何偏差。
