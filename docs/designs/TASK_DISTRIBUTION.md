# 5 大银行子系统设计稿归档与任务分发清单（dsh / 反重力）

> 本清单用于将 OpenDesign 生成的 5 套银行传统红黑配色原型归档至项目目录，并拆分为 **反重力 (Antigravity)** 与 **dsh** 两方并行推进的实施任务。

---

## 一、设计稿本地归档目录

所有原型已下载至 `e:\ops_control_center\ops_control_center\docs\designs\`：

| 子系统 | 目录路径 | 包含文件 | 核心定位 |
| :--- | :--- | :--- | :--- |
| **1. AAM 统一身份与认证中心** | `docs/designs/bank-aam-portal/` | `index.html`, `styles.css`, `app.js` | 独立 OIDC/PKCE 认证中心、RBAC 权限矩阵、MFA 与会话策略、密钥证书、登录审计 |
| **2. 应用与研发交付中心** | `docs/designs/bank-dev-release-hub/` | `index.html`, `styles.css`, `app.js` | 应用目录、三维变量库、可视化流水线、Gitea GitOps 与 Coolify 发布联动 |
| **3. 发布审核与合规中心** | `docs/designs/bank-release-audit/` | `index.html`, `styles.css`, `app.js` | 变更单审批、差异处置、SoD 三权分立门禁、冻结包与 SHA256 校验、审计留痕 |
| **4. 基础设施与运维中心** | `docs/designs/bank-infra-ops/` | `index.html` | 集群与主机巡检、灾备切换演练、中间件配置、网络与网关策略 |
| **5. 可观测性与协同中心** | `docs/designs/bank-observability-collab/` | `index.html`, `styles.css`, `app.js`, `data.js` | 告警阈值与路由规则、链路追踪与日志检索、值班排班与应急协同工单 |

---

## 二、统一视觉与接入契约（双方共同遵守）

1. **银行传统红黑配色与布局骨架**：
   - **左上角交界处**：固定展示子系统名称与编号（银行红背景 + 黑色加粗字体）。
   - **顶部导航栏**：银行红背景（`#DC4446`）+ 黑色加粗标签（`font-weight: 700`），中间为功能页签，右侧为行员头像与账号/会话菜单。
   - **左侧边栏**：银行红背景 + 黑色紧凑字体（`font-weight: 500`，与顶栏字体粗细/字号区分），展示应用 / 集群切换列表。
   - **中间主工作区**：纯白背景（`#FFFFFF`）参数配置表单与高密度数据表格。
   - **离线可用**：严禁引入外部 CDN 字体、样式或脚本。
2. **统一身份认证（AAM OIDC/PKCE）**：
   - 其余 4 套子系统统一通过 OIDC/PKCE 对接 `bank-aam-portal`（参考 `docs/AAM_INTEGRATION.md` 环境变量规范）。
   - 保持开发/测试/运维四角色职责分离（SoD）与操作审计留痕。

---

## 三、任务分发：反重力（Antigravity）

**负责范围**：`bank-aam-portal`（新建独立 AAM 系统）+ `bank-dev-release-hub` + `bank-release-audit`

### Task A1：独立搭建 AAM 统一身份与认证中心 (`bank-aam-portal`)
- **设计稿参考**：`docs/designs/bank-aam-portal/index.html`、`styles.css`、`app.js`
- **后端实现**：
  - 独立 FastAPI 服务与 SQLite/PostgreSQL 数据模型（OIDC Clients、RBAC 角色矩阵、MFA/Session 策略、证书密钥轮换、登录审计日志）。
  - 实现标准 OIDC Discovery (`/.well-known/openid-configuration`)、Authorize (PKCE S256)、Token、JWKS、UserInfo 与会话强制下线接口。
- **前端实现**：
  - 严格还原 `bank-aam-portal` 设计稿的红黑顶栏/侧边栏与纯白表单交互，支持客户端注册编辑、RBAC 矩阵保存、密钥轮换二次确认、测试令牌签发与吊销。

### Task A2：拆分应用与研发交付中心 (`bank-dev-release-hub`)
- **设计稿参考**：`docs/designs/bank-dev-release-hub/index.html`、`styles.css`、`app.js`
- **实施内容**：
  - 从现有 `ops_control_center` 剥离并重构应用档案、变量管理、可视化流水线与 PaaS/GitOps (`backend/api/paas.py` / `apps.py`) 为独立子系统前端与后端模块。
  - 接入 Task A1 提供的 AAM OIDC 登录态。

### Task A3：拆分发布审核与合规中心 (`bank-release-audit`)
- **设计稿参考**：`docs/designs/bank-release-audit/index.html`、`styles.css`、`app.js`
- **实施内容**：
  - 剥离并独立部署变更单、差异阻断、SoD 三权分立门禁、测试二次比对冻结包与 SHA256 校验模块。
  - 确保越权/SoD 拦截强制写入不可篡改审计日志，并接入 AAM OIDC 登录态。

---

## 四、任务分发：dsh

**负责范围**：`bank-infra-ops` + `bank-observability-collab` + 跨子系统网关/部署编排

### Task D1：拆分基础设施与运维中心 (`bank-infra-ops`)
- **设计稿参考**：`docs/designs/bank-infra-ops/index.html`
- **实施内容**：
  - 将 CMDB 主机巡检、灾备切换演练、中间件参数配置、网络与网关策略拆分为独立子系统（FastAPI API + Vue 3 前端）。
  - 前端严格还原红黑顶栏/左侧集群列表 + 纯白参数配置表单样式。
  - 对接 `bank-aam-portal` OIDC/PKCE 登录与角色权限校验。

### Task D2：拆分可观测性与协同中心 (`bank-observability-collab`)
- **设计稿参考**：`docs/designs/bank-observability-collab/index.html`、`styles.css`、`app.js`、`data.js`
- **实施内容**：
  - 剥离并实现告警阈值与路由规则配置、链路追踪与日志检索、值班排班与应急协同工单（含告警转 Wiki 沉淀）。
  - 对接 `bank-aam-portal` OIDC/PKCE 登录与角色权限校验。

### Task D3：多子系统网关路由与 Docker Compose 编排联调
- **实施内容**：
  - 在 `docker-compose.yml` 与 Traefik 配置中为 5 套子系统分配独立子域名/路径前缀（例如 `aam.localhost`、`dev.localhost`、`audit.localhost`、`infra.localhost`、`obs.localhost` 或统一路径反代）。
  - 编写跨子系统端到端冒烟测试脚本，验证 AAM 单点登录跳转、Token 校验与 5 个子系统页面可访问性。

---

## 五、可直接转发给 dsh 的任务指令（摘要）

> 请基于 `ops_control_center/docs/designs/` 下已归档的银行红黑配色设计稿，负责 **基础设施与运维中心 (`bank-infra-ops`)** 与 **可观测性与协同中心 (`bank-observability-collab`)** 的前后端拆分实现，以及 5 套子系统的 Docker Compose / Traefik 网关路由编排与 AAM OIDC 单点登录联调。所有界面须严格遵循 `docs/designs/` 原型的「红底黑字顶栏/侧边栏 + 左上角系统名 + 右侧行员头像 + 中间纯白参数表单」规范，并离线打包无外部 CDN 依赖。
