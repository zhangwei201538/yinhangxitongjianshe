# 六套独立子系统与 AAM 统一身份 SSO（阶段 A）

整套系统已拆分为 **6 个独立子系统**：各自独立域名/端口、独立后端进程、独立前端构建产物（`frontend/dist/<app>/`），由每个子系统后端同时托管自己的前端与 API。旧单体 `backend.main` 仅保留兼容入口，不计入独立宿主。**不再保留统一平台大页面、共享 `frontend` 网关服务或 `/subsystems/*` 路由前缀。**

| 系统 | compose 域名 | 本地演示 origin | 前端产物 | 后端入口 |
| --- | --- | --- | --- | --- |
| AAM 统一身份与认证中心 | `aam.localhost` | `http://aam.localhost:8181` | `frontend/dist/aam/` | `backend.aam_portal.main:app` |
| 应用与研发交付中心 | `dev.localhost` | `http://dev.localhost:8182` | `frontend/dist/dev-release/` | `backend.dev_release_hub.main:app` |
| 发布审核与合规中心 | `audit.localhost` | `http://audit.localhost:8183` | `frontend/dist/release-audit/` | `backend.release_audit_hub.main:app` |
| 基础设施与运维中心 | `infra.localhost` | `http://infra.localhost:8184` | `frontend/dist/infra/` | `backend.infra_ops.main:app` |
| 可观测性与协同中心 | `obs.localhost` | `http://obs.localhost:8185` | `frontend/dist/obs/` | `backend.obs_collab.main:app` |
| ITSM 服务管理中心 | `itsm.localhost` | `http://itsm.localhost:8186` | `frontend/dist/itsm/` | `backend.itsm_hub.main:app` |

## 一、登录 / SSO 流程（类 Google 账号）

1. 业务子系统（dev / audit / infra / obs / itsm）不再提供本地账号密码登录。前端启动调用 `GET /api/v1/auth/me`（401）→ 整页跳转同源 `/api/v1/auth/aam/login?next=<当前路径+查询>`。
2. 后端生成一次性 `state`、`nonce` 与 PKCE S256，写入 host-only `HttpOnly; SameSite=Lax` 的 `aether_ops_aam_state` Cookie（HTTPS 下加 `Secure`），302 到 AAM 授权端点（compose：`http://aam.localhost/oauth/authorize`；本地：`http://aam.localhost:8181/oauth/authorize`）。
3. AAM 无有效 `aam_sso` 会话 Cookie 时返回自包含 HTML 登录页（银行红黑配色）；表单校验现有 `users` 表用户名/密码，成功后建立 AAM SSO 会话与 `aam_sso` Cookie 并 302 回 `<子系统>/api/v1/auth/aam/callback?code&state`。同一 AAM Cookie 再次访问其它子系统 authorize 时直接 302 签发 code（免密）。
4. 业务子系统回调校验 `state` Cookie 绑定（一次性消费），后端以 `client_secret` + PKCE `code_verifier` 换取 token、调用 userinfo、按 `sub` 绑定/开通本地用户；下发本域刷新 Cookie（`HttpOnly; SameSite=Lax; Path=/`，HTTPS 下 `Secure`）并 302 直接回到安全 `next` 路径（默认 `/`）。失败重定向带 `aam_error=<code>`，不向浏览器返回裸 JSON，也不把 token/code 放入 URL 前端参数。
5. 退出登录：业务子系统前端 `POST /api/v1/auth/logout` 清本域会话 Cookie 与 token，然后整页跳转 `http://<AAM>/oauth/logout?post_logout_redirect_uri=<encodeURIComponent(本系统 origin + '/')>`；AAM 清 `aam_sso` 并按白名单回跳。
6. **AAM 未启用/未配置**：浏览器访问 `/api/v1/auth/aam/login`（`Accept` 含 `text/html`）返回自包含 **HTML 503** 页面“AAM 统一身份未配置”，含重试与返回首页链接；非浏览器请求保留 JSON 404。

### 认证相关环境变量

| 变量 | 说明 |
| --- | --- |
| `OPS_AAM_ENABLED` / `OPS_AAM_REQUIRED` | 5 个业务子系统均为 `true`（禁用本地口令登录）；AAM 自身为 `false`，不继承依赖方配置 |
| `OPS_AAM_AUTHORIZATION_URL` | 浏览器可达的 AAM authorize；compose 为 `http://aam.localhost/oauth/authorize`，本地为 `http://aam.localhost:8181/oauth/authorize` |
| `OPS_AAM_TOKEN_URL` / `OPS_AAM_USERINFO_URL` | 后端调用：compose 为 `http://aam-portal:8000/oauth/token`、`/oauth/userinfo`；本地为 `http://127.0.0.1:8181/oauth/...` |
| `OPS_AAM_CLIENT_ID` / `OPS_AAM_CLIENT_SECRET` / `OPS_AAM_REDIRECT_URI` | 5 个独立 OIDC 客户端（含 `bank-itsm-service-hub`）；回调 `<origin>/api/v1/auth/aam/callback`，与 `aam-clients-sync` 同步 |
| `OPS_AAM_ROLE_CLAIM=role`；`OPS_AAM_ROLE_MAP={"admin":"admin","operator":"operator","viewer":"viewer"}`；`OPS_AAM_DEFAULT_ROLE=viewer` | AAM 用户信息角色映射；未映射默认 viewer 只读 |
| `OPS_AAM_DEV_AUTO_APPROVE` | 默认 `false`。仅本地自动化冒烟/测试可显式开启 `true`，生产（`OPS_ENV=production`）禁止开启 |
| `OPS_AAM_POST_LOGOUT_REDIRECTS` | 登出回跳 origin 白名单（逗号分隔）；默认含 6 个 compose host 与 6 个本地 origin |
| `OPS_FRONTEND_DIST` | 每个子系统自己的前端 dist 目录（compose：`/app/frontend/<app>`；默认 `<repo>/frontend/dist/<app>`） |

生产注意：`OPS_AAM_DEV_AUTO_APPROVE` 必须为 `false`；生产环境必须 `OPS_ENV=production` 并使用 HTTPS，刷新 Cookie 与 AAM 状态/SSO Cookie 在 HTTPS 请求下自动带 `Secure`；请通过 AAM 门户人工登记客户端并移除 `aam-clients-sync` 一次性任务与默认演示口令。

## 二、静态托管契约（每个子系统后端）

- `/static` → 该子系统的 `OPS_FRONTEND_DIST` 静态文件；`/static/assets/*`（Vite 内容哈希）返回 `Cache-Control: public, max-age=31536000, immutable`，其它静态文件 `no-cache`，缺失资源 404 不继承 immutable。
- `/` 及非 API 路径 → `index.html` SPA 回退，`Cache-Control: no-cache`；深链刷新可用。
- 绝不吞掉 `/api`、`/ws`、`/health`、`/health/ready`、`/docs`、`/openapi.json`、`/metrics`、`/oauth`、`/.well-known`、`/static`；未匹配的排除前缀返回 404。
- 启用 gzip（阈值 1000 字节、level 6），位于安全响应头中间件内侧；安全头含 `nosniff`、`X-Frame-Options: DENY`、严格 CSP、HTTPS 时 HSTS。
- 业务页面 CSP 的 `style-src` 由 `OPS_CSP_STRICT_STYLE` 控制，**默认 `false`**（`style-src 'self' 'unsafe-inline'`）：Mermaid 架构图（研发交付「应用中心」、Wiki 图）在渲染时注入内联 `<style>`/`style=`，严格策略下浏览器会拒绝、图形不可读，故 `style-src 'self'` 仅作为改造完成后的显式开启项；`/docs`、`/redoc` 的 Swagger/ReDoc 保持单独策略。缺失构建页与服务端渲染的登录/改密页不再包含内联样式。
- `frontend/dist/<app>/index.html` 缺失时，`/` 与 `/static/*` 返回明确的 **HTTP 503 构建提示**（“前端尚未构建：请先执行 `cd frontend && npm ci && npm run build`…”），API 路由保持可用。
- `/health/ready` 返回 `database`、`redis` 及 `components` 状态：始终 `SELECT 1`；配置 `OPS_REDIS_URL` 时追加短超时 `PING`，任一必需组件不可用返回 503，响应不包含连接串、凭据或堆栈。
- 共享实现：`backend/services/subsystem_hosting.py`；基础设施入口 `backend/infra_ops/main.py`，可观测入口 `backend/obs_collab/main.py`，第六宿主入口 `backend/itsm_hub/main.py`。

### ITSM 服务管理中心（itsm-hub）

- 第六独立宿主，唯一权威 ITSM 写路由 `/api/v1/itsm/**`（含既有变更/重大事件写与阶段 A 的 Problem、KnownError、SLA、Knowledge、ImprovementAction）。
- `release-audit` 保留发布审核、QA、WORM 与自身合规域，以及既有 ITSM GET 深链/个人收件箱回执；不再挂 ITSM 权威写路由。
- 阶段 A 共享 API 仅挂该宿主：`/api/v1/workflow/**`、`/api/v1/domain-events/**`、`/api/v1/notifications/**`、`/api/v1/master-data/**`。
- 无生产命令执行能力；跨域只保存稳定 ID 与证据摘要。缺失 `frontend/dist/itsm` 时 SPA 返回明确 503，API/health 保持可用。

### 基础设施与运维中心（infra-ops）

除 `/api/v1/infra/*` 与 `/api/v1/auth/*` 外，已挂载旧基础设施页面所需路由：

- `cmdb.router`（`/api/v1/cmdb/*`：主机台账、元数据、探活、删除）；
- `batch.router`（`/api/v1/batch/jobs*`）；
- `ssh.router`（WebSocket `/ws/ssh/{asset_id}`，不带 `/api/v1` 前缀；票据仍由 `/api/v1/auth/ws-ticket` 签发；Web SFTP：`GET /api/v1/ssh/{asset_id}/sftp/list?path=<dir>`、`GET /api/v1/ssh/{asset_id}/sftp/download?path=<file>`（支持一次性 `?ticket=` 下载票据）、`POST /api/v1/ssh/{asset_id}/sftp/upload`（multipart `path`/`file`，单文件上限 `OPS_SFTP_MAX_BYTES`，默认 52428800 字节）；SFTP 仅面向 `password`/`key` SSH 资产，`local` 资产额外要求 `OPS_ALLOW_LOCAL_EXEC=true` 且 admin；成功/拒绝记 `SFTP_LIST`/`SFTP_DOWNLOAD`/`SFTP_UPLOAD`/`SFTP_DENIED` 审计）；
- `release_audit.router`（旧环境资产面板 `/api/v1/release-audit/assets*`）；
- `apps.router`（应用列表/环境资产绑定/纳管向导）与 `collaborations.notifications_router`（站内通知）。

### 可观测性与协同中心（obs-collab）

除 `/api/v1/obs/*` 与 `/api/v1/auth/*` 外，已挂载旧总览/监控协同/业务 Wiki/告警页面所需路由：

- `dashboard.router`（`/api/v1/dashboard/overview`）；
- `alerts.router`（`/api/v1/alerts/*`）、`observability.router`（`/api/v1/observability/*`，含 WebSocket `/api/v1/observability/ws/logs`）；
- `collaborations.router` + `collaborations.notifications_router`（`/api/v1/collaborations*`、`/api/v1/notifications*`）；
- `wiki.router`（`/api/v1/wiki*`）、`apps.router`、`permissions.router`、`pipelines.router`、`cmdb.router`（总览/协同/业务 Wiki 依赖）。

两套子系统原有业务 API（rules/routing/logs/traces/incidents/wiki、hosts/inspections/drills/params/policies）保持并写入统一审计日志（`OBSERVABILITY` / `INFRA`）。

## 三、Docker Compose / Traefik 编排

- `docker-compose.yml`：包含 `traefik`、`aam-portal`、`dev-release-hub`、`release-audit`、`infra-ops`、`obs-collab`、`itsm-hub`、`aam-clients-sync`（一次性任务），并保留 `db`/`redis`/`aether-api`/`celery-worker`/`scheduler`/`prometheus` 供基础编排与兼容验证使用。该清单不是生产默认拓扑：`deploy/prod/render_standalone_prod.py` 默认执行 no-monolith render，剔除 `aether-api`；只有显式 `--include-monolith` 才保留兼容单体。
- `x-subsystem-env` 仅包含数据库/密钥/种子等公共项；`x-relying-party-env` 仅被 5 个业务子系统继承（AAM 自身 `OPS_AAM_ENABLED=false`）；`x-subsystem-build-args` 为 6 个子系统传入 `VITE_AAM_URL=http://aam.localhost` 等 6 个绝对地址。
- 6 个子系统服务各自设置 `OPS_FRONTEND_DIST=/app/frontend/<app>`；`deploy/Dockerfile` 一次 `npm run build` 生成 6 个 dist 并复制到运行镜像 `/app/frontend/<app>/`。
- `deploy/traefik/dynamic.yml`：每个 host 一条路由，全部路径都转发给对应子系统服务自身（不再有共享 `frontend` 服务、根路径重定向或 API/UI 分流）。
- 固定编排子网 `172.30.0.0/16`，子系统仅信任该网段 Traefik 转发的 `X-Forwarded-*` 头。

启动：

```bash
cp .env.example .env
# 编辑 .env：替换所有 replace-with-*，填写强随机 OPS_SECRET_KEY / OPS_DATA_KEY / OPS_ADMIN_PASS、
# 5 个 *_AAM_CLIENT_SECRET（含 ITSM_AAM_CLIENT_SECRET）、OPS_METRICS_TOKEN 等；生产保持 OPS_AAM_DEV_AUTO_APPROVE=false。
docker compose up -d --build
docker compose ps
```

访问 `http://aam.localhost`、`http://dev.localhost`、`http://audit.localhost`、`http://infra.localhost`、`http://obs.localhost`、`http://itsm.localhost`（`*.localhost` 由浏览器解析到本机回环）。`aam-clients-sync` 日志应显示 `[AAM-SYNC] 完成，共 5 个 OIDC 客户端`；首次访问任意业务域名会跳到 AAM 登录页，登录一次后其余域名免密进入。

## 四、本地无 Docker 六进程运行器

```bash
cd frontend && npm ci && npm run build && cd ..
python deploy/local_subsystems.py
```

运行器自动：

- 在系统临时目录创建全新 SQLite（`dsh-local-subsystems-*`，绝不触碰仓库 `data/`），6 个进程共用同一组随机 `OPS_SECRET_KEY` / `OPS_DATA_KEY`；
- 设置 `OPS_ENV=development`、`OPS_SEED_DEMO=true`（可用 `--no-seed` 关闭）、`OPS_RUN_COLLECTOR=true`（可用 `--no-collector` 关闭）、`OPS_REMOTE_METRICS_ENABLED=false`、`OPS_REGISTRY_MODE=simulation`，管理员口令取 `--admin-pass` / `OPS_ADMIN_PASS`，缺省为本地演示口令 `admin123` 并在日志提示；
- 先启动 AAM（`:8181`）等待 `/health/ready`，调用 `backend/scripts/sync_aam_clients.py` 登记 5 个本地回调 OIDC 客户端，再启动 dev `:8182`、audit `:8183`、infra `:8184`、obs `:8185`、itsm `:8186` 并等待 6 个 `/health/ready`；
- 打印 6 个访问地址与登录提示；Ctrl+C 统一终止子进程并清理临时库（`--keep-data` 可保留排障，`--skip-dist-check` 仅后端排障，`--port-base` 可调整起始端口）。

## 五、端到端冒烟脚本

```bash
# 本地六进程（管理员口令默认 admin123，或与运行器 --admin-pass / OPS_ADMIN_PASS 一致）
python deploy/smoke_subsystems.py --local --admin-pass admin123

# Compose / Traefik 网关
python deploy/smoke_subsystems.py --gateway http://127.0.0.1 --admin-pass '<OPS_ADMIN_PASS>'

# 仅当 AAM 显式开启 OPS_AAM_DEV_AUTO_APPROVE=true 时走自动同意钩子
python deploy/smoke_subsystems.py --local --auto-approve
```

脚本校验：6 个子系统 `/health` 服务名；各 `/` 首页返回各自独立前端且资源引用互不相同（并实际请求首页引用的 `/static/assets/*`）；未登录 `/api/v1/auth/me` 与业务接口 401、`/auth/config` 强制 AAM 且禁用本地口令；dev 登录 → AAM HTML 登录页 → `admin` + 密码 → 回调 → refresh → `me(admin)`；用同一 AAM Cookie 访问 audit/infra/obs/itsm authorize **直接 302 免密签 code** → 各自回调 → me；篡改 `state` / `code` → 错误重定向且不建会话；业务子系统登出清本域 Cookie 并吊销旧 access token；AAM `/oauth/logout` 清 `aam_sso` 并回跳白名单地址，随后 authorize 回到 HTML 登录页。itsm SPA 检查在反重力 `dist/itsm` 尚未合入前按任务书明确披露延后，不以跳过其他检查替代。输出 `[PASS]/[FAIL]` 与汇总，存在失败时退出码 1。

## 六、自动化测试与门禁

```bash
# 后端（仓库 venv）
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m pytest tests -q

# 前端（由反重力负责 6 个应用构建）
cd frontend && npm.cmd run type-check && npm.cmd test && npm.cmd run build

# 新增/更新的关键回归测试
pytest tests/test_subsystem_aam_sso.py tests/test_infra_ops.py tests/test_obs_collab.py tests/test_gateway_config.py -q
```

- `tests/test_subsystem_aam_sso.py`：未配置 AAM 时浏览器 HTML 503 / API JSON 404、默认 `next=/`、state Cookie 属性、PKCE S256 校验、刷新 Cookie `HttpOnly; SameSite=Lax; Path=/`、登出清 Cookie 并吊销会话、`.localhost` 端点校验、角色映射与 RBAC。
- `tests/test_infra_ops.py` / `tests/test_obs_collab.py`：旧路由暴露（401 而非 404/SPA）、WebSocket 路由挂载、SPA 静态托管不变量（gzip、immutable、no-cache、排除前缀 404）、缺失 dist 的 503 明确构建提示。
- `tests/test_gateway_config.py`：Compose 6 子系统环境/构建参数/前端 dist 路径、Traefik 6 host 独立路由且无共享 frontend、Dockerfile 六应用构建与复制、`.env.example`、OIDC 客户端同步、本地运行器进程计划与本地回调、冒烟脚本拓扑/ Cookie 辅助函数。

## 七、ITSM、QA 与共享路由归属

- `bank-dev-release-hub` 不再注册 `wiki`/`collaborations`/`release-audit` 写方法，仅克隆 GET 只读查询（`backend/core/readonly_router.py`）；`bank-release-audit` 的 `users` 同样只读，写操作在 AAM。
- 主网关和 infra 独立入口挂载 `/api/v1/itsm/*`、`/api/v1/pam/*`、`/api/v1/qa/*`、`/api/v1/directory/*`、`/api/v1/compliance/*`；obs 入口挂载告警升级与 `/api/v1/obs/unified/*` 视图。所有入口接入纯 ASGI 关联 ID 中间件并返回 `X-Correlation-ID`，不改变既有 GZip/静态交付语义。
- CI 覆盖 Bandit SAST、expanded mypy 纯模块清单、前端覆盖率与 Playwright E2E 冒烟；契约测试读取 `docs/handoff/api-contract.md`。该文件是跨端接口基线，修改时必须同步评审所有消费方。

## 八、业务服务、灾备与协同路由归属

- 统一入口 `backend.main:app` 额外挂载 `/api/v1/dr-bcm/*`、`/api/v1/portal/*`、`/api/v1/finops/*`、`/api/v1/obs-collab/handovers*`、`/api/v1/obs-collab/incidents/{id}/aiops-context` 及合规条款/监管快报路径。
- `infra.localhost`（`backend.infra_ops.main`）挂载 DR/BCM、服务门户与 FinOps 路由，以及 CMDB `/topology/impact`、`/discovery/providers|sync`；`obs.localhost`（`backend.obs_collab.main`）挂载值班交接与 AIOps 上下文；`audit.localhost`（`backend.release_audit_hub.main`）挂载 WORM 合规归档、下载票据消费与监管快报接口。
- 新表由 `init_db()` 注册（迁移版本 m029 收件箱回执、m030 DR/BCM、m031 服务门户与交接班）；无 Redis/K8s/Prometheus/外部扫描器时保持降级或 `unconfigured`，不伪造成功。高可用部署见 `docs/OPERATIONS.md` §17 与 `deploy/prod/docker-compose.ha.yml`。

## 九、路由所有权与兼容入口

- **路由零漂移**：服务门户、DR/BCM、obs-collab、ITSM、infra-ops、FinOps、apps、visual pipeline、registry 按职责拆分为子模块；原 `router` 继续聚合所有原路径/方法/状态/Schema，`python deploy/smoke_subsystems.py --local` 的 70 项 SSO/网关冒烟基线仍为通过条件。
- **写入所有者与生产入口**：生产默认渲染不包含旧单体 `aether-api`；AAM 负责认证/治理，dev 负责应用/流水线/制品，audit 负责发布审核/WORM/QA（ITSM 权威写已迁出），infra 负责 CMDB/SSH-SFTP/DR/门户/FinOps，obs 负责可观测/AIOps/交接/Wiki，itsm 负责变更/事件/Problem/KnownError/SLA/Knowledge/ImprovementAction 及阶段 A 共享工作流、事件 outbox、通知中心、主数据登记表。旧单体启动 `[DEPRECATION]` 日志；仅 `OPS_LEGACY_MONOLITH=true` 时显式保留，详细映射表见 `docs/ARCHITECTURE.md`。
- **legacy-monolith 兼容入口**：根目录 `start.sh` 与 `start.ps1` 直接启动 `backend.main:app` 的 8000 端口，只用于本地兼容与排障；它们不调用生产渲染器，也不会把单体重新加入 default no-monolith render。六子系统本地验证使用 `deploy/local_subsystems.py`，生产拓扑以 `deploy/prod/README.md` 为准。`deploy/prod/docker-compose.ha.yml` 同样属于 **legacy-monolith** 参考拓扑，不代表六子系统 HA 方案。
- **编排验收**：`python -m backend.scripts.verify_compose_stack --mode standalone|ha --dry-run` 离线检查环境透传/探针/日志/弱默认；去掉 `--dry-run` 后实时检查六子系统健康、OIDC 发现、`/metrics` 令牌门禁、Scheduler 选主、Celery 队列与 worker。退出码 0=通过（可有 WARN）、1=FAIL、2=UNCONFIGURED。
- **投产自检**：`python -m backend.scripts.prod_readiness_check --format json|markdown [--strict]`；密钥、门禁、KMS/国密/LDAP/Harbor/SIEM、DB 池、审计链与 WORM 归档逐项输出 `pass/fail/warn/configured/unconfigured`，外部依赖未接入保持 `unconfigured`。用法与下线/回滚路径见 `docs/OPERATIONS.md` §18。
- **契约兼容**：SFTP `/api/v1/ssh/{asset_id}/sftp/{list,download,upload}` 与一次性下载票据保持不变；`password_change_required/password_change_reason`、CMDB topology `mode=graph` 与 `prod_label_match` 的前后端规则保持一致。不得为拆层改变这些共享契约。
