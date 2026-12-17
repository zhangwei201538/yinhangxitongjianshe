# dsh 子分支任务书

- **所属分支**：`feat/subsystems-dsh`
- **工作区路径**：`E:/ops_control_center/worktrees/dsh`
- **设计稿来源**：`docs/designs/bank-infra-ops/`、`docs/designs/bank-observability-collab/`

## 一、实施范围

1. **Task D1：拆分基础设施与运维中心 (`bank-infra-ops`)**
   - 将 CMDB 主机巡检、灾备切换演练、中间件参数配置、网络与网关策略拆分为独立子系统（FastAPI API + Vue 3 前端）。
   - 前端严格还原 `docs/designs/bank-infra-ops/index.html` 原型（银行红 `#DC4446` 顶栏/左侧集群列表 + 黑色字体区分 + 左上角系统名 + 右侧行员头像 + 中间纯白 `#FFFFFF` 参数表单）。
   - 对接 `bank-aam-portal` OIDC/PKCE 登录态与角色权限校验。

2. **Task D2：拆分可观测性与协同中心 (`bank-observability-collab`)**
   - 剥离并实现告警阈值与路由规则配置、链路追踪与日志检索、值班排班与应急协同工单（含告警一键沉淀 Wiki）。
   - 前端严格还原 `docs/designs/bank-observability-collab/` 原型并接入 AAM OIDC 登录态。

3. **Task D3：多子系统网关路由与 Docker Compose 编排联调**
   - 在 `docker-compose.yml` 与 Traefik 路由中为 5 套子系统分配独立入口域名/路径前缀（如 `aam.localhost`、`dev.localhost`、`audit.localhost`、`infra.localhost`、`obs.localhost`）。
   - 编写跨子系统端到端冒烟测试，验证 AAM 单点登录跳转、Token 校验与 5 个子系统页面健康检查。

## 二、验收门禁

- 后端：`pytest tests -q` 全绿，覆盖基础设施巡检/告警协同 API 与 AAM Token 鉴权。
- 前端：`npm.cmd run type-check && npm.cmd test && npm.cmd run build` 全绿，100% 离线打包无外部 CDN 依赖。
