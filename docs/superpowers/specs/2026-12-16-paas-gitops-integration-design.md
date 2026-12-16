# AETHER-OPS PaaS 部署与 Gitea / Actions / Coolify / Traefik 一体化集成设计

**日期**: 2026-12-16  
**状态**: 待最终审批（Builder Check 已完成）  
**工作规模**: 项目级（Project）

---

## 1. 背景与目标（Intent & Why）

本地 WSL2 Docker 环境中已经运行了一套完整的单节点 PaaS 交付链路（以 `http://demo.localhost/` 的 `Visual PaaS Demo` 为例）：
- **Gitea**（`http://localhost:3001`，示例仓库 `gitadmin/paas-demo`）：源码托管与分支推送触发。
- **Gitea Actions + `act_runner`**（`http://localhost:3001/gitadmin/paas-demo/actions`）：隔离容器内的自动化测试与校验。
- **Coolify**（`http://localhost:18000`，`coollabsio/coolify:4.7.11`）：Docker 镜像构建、容器编排与部署 API。
- **Traefik**（`coolify-proxy`，`traefik:v3.8`，端口 `80/443/8080`）：反向代理与域名路由（当前承载 `http://demo.localhost/`）。

与此同时，`ops_control_center`（AETHER-OPS）已具备应用中心（`AppCenterView`）、研发发布中心（`DevReleaseHubView`）、可视化流水线（`visual_pipeline_service.py`）、镜像仓库、CMDB、可观测性与发布审核等模块。

本设计的目标是**双向打通**：
1. **用这套 PaaS 链路部署 AETHER-OPS 自身**，使其通过 `Gitea → Gitea Actions → Coolify → Traefik` 自动化上线到 `http://ops.localhost/`。
2. **将 Gitea、Gitea Actions、Coolify 与 Traefik 全部集成进 AETHER-OPS**，使 AETHER-OPS 成为唯一的统一控制面，同时纳管 `http://demo.localhost/`（`paas-demo`）与 AETHER-OPS 自身。

---

## 2. 范围界定（Goals / Non-Goals / Anti-Goals）

### Goals
- **自动化部署 AETHER-OPS**：在 Gitea 建立/推送 `ops_control_center` 仓库（如 `gitadmin/aether-ops`），配置 `.gitea/workflows/deploy.yml` 在 `act_runner` 中运行后端 `pytest` 与前端 `vitest`/`npm run build`，通过后调用 Coolify 部署整套服务，并由 Traefik 路由至 `http://ops.localhost/`。
- **统一控制面后端集成**：在 FastAPI 后端新增 PaaS/GitOps 集成模块，对接 Gitea API、Coolify API 与 Traefik/健康探针，并将 `visual_pipeline_service.py` 中的 `paas_or_batch_deploy` 在 `live` 模式下对接真实 Coolify 部署。
- **统一控制面前端集成**：在 AETHER-OPS 的「研发发布」「应用中心」「总览」中集成 Gitea 仓库/Actions 流水线状态、Coolify 应用/部署控制与日志、Traefik 域名路由与健康状态，并将 `paas-demo`（`demo.localhost`）作为纳管应用展示。
- **安全与权限一致**：复用 AETHER-OPS 现有 RBAC（`viewer` 只读、`operator` 触发/部署、`admin` 配置集成凭据）、Fernet 凭据加密（`enc:v1:`）与操作审计日志（`record_audit`），并保留现有可视化流水线的 SoD 三权分立门禁。

### Non-Goals
- 不替换或移除底层的 Gitea、Coolify 或 Traefik 容器本身；它们继续作为底层 Git、CI、PaaS 编排与反向代理引擎运行。
- 不在本期实现多节点 Kubernetes 调度或跨主机远程集群联邦（仅针对当前单节点 Docker/Coolify 环境）。
- 不破坏现有 `demo.localhost`（`paas-demo`）的正常运行；它将被保留并纳管到 AETHER-OPS 中。

### Anti-Goals
- **禁止明文落库或向前端回传 Token**：Gitea / Coolify API Token 必须使用 `backend/core/crypto.py` 加密存储，接口返回时脱敏。
- **禁止绕过现有发布门禁**：接入 Coolify 真实部署后，生产环境（`prod`）流水线仍必须经过 QA 签核冻结与运维审批（SoD），不能因新增直连 API 而绕过安全校验。
- **禁止在未配置集成凭据时阻塞系统启动**：若 `OPS_GITEA_TOKEN` / `OPS_COOLIFY_TOKEN` 未配置，AETHER-OPS 仍应正常启动，并在 PaaS 集成面板提示“未配置/未连接”。

---

## 3. 约束条件（Constraints）

- **运行环境**：Windows 宿主机 + WSL2 Ubuntu Docker 引擎。`coolify-proxy`（Traefik）占用宿主 `80/443/8080`，Gitea 占用 `3001/2222`，Coolify 占用 `18000/6001-6002`。
- **容器网络互通**：AETHER-OPS 容器运行在 Docker 网络中时，访问 Gitea/Coolify 不能使用 `127.0.0.1:3001` 或 `127.0.0.1:18000`（会指向容器自身），需通过 Docker 桥接网段/服务名或 `host.docker.internal`（由配置注入，默认同时兼容本地开发与容器内网）。
- **现有技术栈**：后端 Python 3.11 + FastAPI + SQLAlchemy（SQLite/PostgreSQL）+ Celery/Redis；前端 Vue 3 + TypeScript + Vite + Tailwind + Pinia。
- **非演示模式安全要求**：`OPS_ADMIN_PASS`、`OPS_SECRET_KEY`、`OPS_DATA_KEY`、`OPS_METRICS_TOKEN`、`POSTGRES_PASSWORD`、`REDIS_PASSWORD` 在 Coolify 环境变量中必须显式配置，不得使用占位弱口令。

---

## 4. 方案对比与选型（Approaches）

### 方案一：深度控制面集成（已选定）
- **做法**：用 `Gitea → Actions → Coolify → Traefik` 部署 AETHER-OPS 至 `http://ops.localhost/`；同时在 AETHER-OPS 后端封装 Gitea/Coolify/Traefik API 客户端，将应用绑定、Actions 流水线状态、Coolify 部署触发/日志、Traefik 路由健康全部收口到 AETHER-OPS 界面，并把 `paas_or_batch_deploy` 对接到真实 Coolify 部署。
- **取舍**：需要配置 Gitea/Coolify API Token 并编写前后端集成模块，但能真正实现“一个平台统一管控”，不产生两套割裂的流水线。

### 方案二：部署上线 + 轻量状态聚合（已放弃）
- **做法**：同样通过 PaaS 链路部署 AETHER-OPS，但平台内只增加只读聚合页展示 Gitea/Coolify 状态和外链跳转，不改造现有流水线执行器。
- **取舍**：改动更小，但深度操作仍需跳回 Coolify/Gitea 原生界面，无法满足“全部集成到一个平台”的目标。

---

## 5. 关键架构与实现设计（How）

### 5.1 本项目通过 PaaS 链路部署到 `http://ops.localhost/`
1. **Gitea 仓库与 CI 工作流**：
   - 在 Gitea（`http://localhost:3001`）创建/推送仓库 `gitadmin/aether-ops`（包含 `ops_control_center` 代码）。
   - 新增 `.gitea/workflows/deploy.yml`：
     - `verify` 任务：在 `act_runner` 中运行后端单元测试（`pytest tests -q`）与前端类型检查/单测/构建（`npm run type-check && npm test && npm run build`）。
     - `deploy` 任务（依赖 `verify` 成功，且仅 `main` 分支触发）：调用 Coolify 受令牌保护的部署 Webhook/API 触发构建与滚动上线。
2. **Coolify 编排与 Traefik 路由**：
   - 在 Coolify（`http://localhost:18000`）创建 `aether-ops` 服务（基于 `docker-compose.yml` 或多容器栈：`db`、`redis`、`aether-api`、`celery-worker`、`scheduler`）。
   - 将 `aether-api` 接入 `coolify` 网络并配置 Traefik 标签，路由规则为 `Host(\`ops.localhost\`)` → `aether-api:8000`，同时配置 `OPS_CORS_ORIGINS=http://ops.localhost` 与 `OPS_FORWARDED_ALLOW_IPS`（信任 `coolify-proxy` 网段）。
   - 保留 `http://demo.localhost/`（`paas-demo`）不变，由 Traefik 继续路由。

### 5.2 平台集成数据模型与配置
1. **环境变量（`backend/core/config.py`）**：
   - 新增 `OPS_GITEA_URL`、`OPS_GITEA_TOKEN`、`OPS_COOLIFY_URL`、`OPS_COOLIFY_TOKEN`、`OPS_TRAEFIK_API_URL`（可选，默认探测 `coolify-proxy` 或直接对绑定域名执行 HTTP `/healthz`/`/health/ready` 探活）。
2. **数据库扩展（`backend/models/bank_platform.py` + `backend/core/migrations.py`）**：
   - 新增 `paas_integrations` 表（或平台配置表）：持久化 Gitea / Coolify / Traefik 集成地址、加密后的 Token（`enc:v1:`）、启用状态与最近连通性检查结果；优先读取 DB 配置，回退环境变量。
   - 在 `Application` 模型新增可选关联字段：`gitea_repo`（如 `gitadmin/paas-demo`）、`coolify_app_uuid`、`traefik_domain`（如 `demo.localhost`、`ops.localhost`），用于将 CMDB/应用中心的应用与底层 PaaS 资源一一绑定。

### 5.3 后端集成服务与 API（`/api/v1/paas`）
新增 `backend/services/paas_integration_service.py` 与 `backend/api/paas.py`：
- **集成配置与连通性（Admin）**：
  - `GET /api/v1/paas/config`（脱敏返回 URL 与是否已配 Token）
  - `PUT /api/v1/paas/config`（加密保存，写入审计日志）
  - `POST /api/v1/paas/test`（测试 Gitea / Coolify / Traefik 连通性）
- **统一总览与实时状态（Viewer+）**：
  - `GET /api/v1/paas/overview`：聚合 Gitea 仓库列表、最近 Actions 运行状态、Coolify 应用/容器状态、Traefik 路由与域名健康检查结果。
  - `GET /api/v1/paas/gitea/repos/{owner}/{repo}/actions`：获取 Actions workflow runs 与任务状态。
  - `GET /api/v1/paas/coolify/apps/{uuid}/deployments`：获取 Coolify 部署历史与构建日志。
- **操作与触发（Operator+）**：
  - `POST /api/v1/paas/gitea/repos/{owner}/{repo}/actions/dispatch`：触发或重跑 Gitea Actions。
  - `POST /api/v1/paas/coolify/apps/{uuid}/deploy`（及 `/restart`）：触发 Coolify 部署或重启，记录审计日志。**权限策略（已确认）**：`operator` / `admin` 可直接在 PaaS 面板触发运维部署/重启（审计留痕），不强制要求先走完发布单；而「可视化流水线」的生产发布仍强制执行 QA 签核与运维审批（SoD）门禁。
  - **【设计定案】权限边界**：`/api/v1/paas/*` 校验全局 RBAC；若 Coolify 应用/Gitea 仓库已绑定 `Application`，非 `admin` 用户同时校验对应 `app_id` 的 `AppPermission`（`overview` 按授权应用过滤，未绑定 `Application` 的资源按全局角色放行）。
- **可视化流水线联动（`backend/services/visual_pipeline_service.py`）**：
  - 当 `VisualPipeline.execution_mode == "live"` 且步骤为 `paas_or_batch_deploy`（`deploy_mode == "paas_rolling"`）且应用已绑定 `coolify_app_uuid` 时，真实调用 Coolify Deploy API 并将返回的 `deployment_uuid`、状态与详情写入 `PipelineStepRun.output_json`；未绑定或 `simulation` 模式保持原有模拟演练行为。
  - **【设计定案】异步生命周期**：`paas_or_batch_deploy` 派发 Coolify 部署拿到 `deployment_uuid` 后即记录派发结果并结束当前 HTTP 同步步骤（避免长耗时构建超时，也避免 AETHER-OPS 自部署重启自身容器时连接中断），后续构建/上线结果通过 PaaS 面板轮询 Coolify 部署状态接口实时呈现。
  - **【设计定案】变量与配置策略**：`live` 模式直接触发 Coolify 既有的代码源与环境变量配置进行构建部署，不反向覆盖 Coolify 中托管的敏感密钥（如 `OPS_SECRET_KEY`、`POSTGRES_PASSWORD`），仅将 `version_ref` / `git_commit` 作为部署溯源记录在步骤输出与审计日志中。

### 5.4 前端统一平台界面
- **研发发布中心（`DevReleaseHubView.vue`）**：新增 **「PaaS / GitOps 交付」** 标签页（或在「应用中心 / 总览」提供统一入口卡片），集中展示：
  1. **集成链路拓扑条**：`Gitea → Gitea Actions → Coolify → Traefik` 实时连通状态与快捷链接。
  2. **纳管 PaaS 应用卡片**：默认纳管 `paas-demo`（`http://demo.localhost/`）与 `aether-ops`（`http://ops.localhost/`），显示运行时状态、健康探针（`/healthz`）、一键部署/重启、查看 Coolify 构建日志抽屉。
  3. **Gitea Actions 流水线面板**：展示最近提交、Workflow 运行状态、触发重跑按钮。
  4. **集成设置弹窗（仅 Admin）**：配置/测试 Gitea & Coolify URL 与 Token，绑定应用与 `gitea_repo` / `coolify_app_uuid` / `traefik_domain`。
- **应用中心（`AppCenterView.vue`）与总览（`DashboardView.vue`）**：展示应用绑定的 `traefik_domain` 可点击访问徽标与 PaaS 部署健康摘要。

---

## 6. 留给实施阶段（Builder）决策的细节

以下实现细节由实施者根据运行环境实测确定，无需再次向用户确认：
1. **Coolify v4.7.11 实际 REST API 路径与字段映射**：实施时需通过当前运行的 Coolify 实例验证 `/api/v1/applications`、`/api/v1/deploy`、`/api/v1/deployments/{uuid}` 等接口的真实请求/响应格式。
2. **Traefik 路由获取方式**：优先读取 `coolify-proxy`（8080）API（若开启）或 Coolify 应用的 `fqdn` 字段，并结合后端对目标域名的 HTTP `/healthz` / `/health/ready` 主动探活。
3. **前端组件拆分与样式细节**：沿用现有 `UI_DESIGN_V3.md` 的深色科技风组件体系（`PageHeader`、`StatusBadge`、弹窗/抽屉组件）组织 `PaaS` 面板。
4. **种子数据与初始化引导**：支持通过脚本或幂等引导逻辑将 `paas-demo`（`demo.localhost`）与 `aether-ops`（`ops.localhost`）登记为平台纳管应用（仅在显式配置或引导时写入，不破坏非演示模式测试门禁）。
