# 5 个独立子系统前端视图 → 后端路由映射清单

本文档梳理 5 个独立子系统前端入口所依赖的后端 API 路由面，标注当前仍存在跨域复用的旧视图，供下一轮后端 API 面最小化收敛（去混挂）使用。

| 子系统 | 前端入口 / 视图 | 核心后端路由前缀 | 跨域复用视图 / 风险标注 | 建议收敛方向 |
| --- | --- | --- | --- | --- |
| `bank-aam-portal` (`aam`) | `AamPortalView.vue`、`GovernanceView.vue`、`UsersView.vue` | `/oauth/*`, `/.well-known/*`, `/api/v1/aam/*`, `/api/v1/auth/*`, `/api/v1/users/*`, `/api/v1/permissions/*`, `/api/v1/apps/*`, `/api/v1/system/*` | `GovernanceView.vue` 与 `UsersView.vue` 为旧单体复用组件；`apps` 与 `permissions` 在多个子系统重复挂载 | 保留 AAM 为 `users` / `permissions` / `apps` 的唯一权威写入口，其他子系统改为只读代理或精简查询接口 |
| `bank-dev-release-hub` (`dev-release`) | `DevReleaseHubSubsystemView.vue` | `/api/v1/auth/*`, `/api/v1/apps/*`, `/api/v1/permissions/*`, `/api/v1/variables/*`, `/api/v1/pipelines/*`, `/api/v1/paas/*`, `/api/v1/registries/*`, `/api/v1/packages/*`, `/api/v1/release-audit/*`, `/api/v1/wiki/*`, `/api/v1/collaborations/*`, `/api/v1/system/*` | 混挂了 `release_audit`、`wiki`、`collaborations` 路由器（与 `release-audit`、`obs` 边界重叠） | 将 `wiki` / `collaborations` 的写操作收敛到 `obs`；`dev-release` 仅保留只读关联引用；将审批类 `release_audit` 写接口迁出至 `release-audit` |
| `bank-release-audit` (`release-audit`) | `ReleaseAuditSubsystemView.vue`、`AuditView.vue`、`ReleaseSettingsView.vue` | `/api/v1/auth/*`, `/api/v1/apps/*`, `/api/v1/permissions/*`, `/api/v1/release-audit/*`, `/api/v1/pipelines/*`, `/api/v1/variables/*`, `/api/v1/audit/*`, `/api/v1/registries/*`, `/api/v1/users/*`, `/api/v1/system/*` | `AuditView.vue` / `ReleaseSettingsView.vue` 为旧视图；混挂了 `users` 与 `pipelines` / `variables` 全量路由 | `users` 改为只读用户名映射查询；`pipelines` / `variables` 仅保留审批与差异比对所需的只读视图 |
| `bank-infra-ops` (`infra`) | 基础设施运维控制台（dsh 负责） | `/api/v1/infra/*`, `/api/v1/cmdb/*`, `/api/v1/ssh/*`, `/api/v1/batch/*`, `/api/v1/auth/*`, `/api/v1/system/*` | 与历史单体 `backend/main.py` 共享部分模型与 API | 由 dsh 确认并维持独立域边界 |
| `bank-observability-collab` (`obs`) | 可观测性与协同中心（dsh 负责） | `/api/v1/obs/*`, `/api/v1/alerts/*`, `/api/v1/observability/*`, `/api/v1/wiki/*`, `/api/v1/collaborations/*`, `/api/v1/auth/*`, `/api/v1/system/*` | 与 `dev-release` 的 `wiki` / `collaborations` 路由存在重叠 | 收敛为 `wiki` / `collaborations` 唯一写入口，移除 `dev-release` 重复写路由 |

## 二轮新增路由契约（A-13..A-16）

| 能力 | 归属后端 | 前端消费入口 | 接口契约 |
| --- | --- | --- | --- |
| 一次性双人复核令牌 | `bank-aam-portal`（反重力已实现） | `DualControlModal.vue`、`ChangeRequestPanel.vue` | `POST /api/v1/aam/dual-control/{challenge,approve,verify}`、`GET /api/v1/aam/dual-control/challenges` |
| 统一待办聚合与 ITSM 变更/重大故障 | `itsm_hub`（dsh D-20） | `MyInboxDrawer.vue`、`ChangeRequestPanel.vue`、`MajorIncidentCard.vue` | `GET /api/v1/itsm/inbox`、`/api/v1/itsm/changes`、`/api/v1/itsm/changes/{id}/{approve,pvt-close}`、`/api/v1/itsm/incidents` |
| QA 质量门禁与测试环境锁 | `qa_gate`（dsh D-22） | `QualityGatePanel.vue`、`TestEnvBoard.vue` | `GET /api/v1/qa/gates`、`POST /api/v1/qa/gates/{id}/uat-signoff`、`GET /api/v1/qa/envs` |
| 管理层度量与端到端发布全景 | 聚合/度量（待后端接入） | `ExecutiveMetricsPanel.vue`、`ReleaseJourneyTimeline.vue` | `GET /api/v1/metrics/executive`、`GET /api/v1/metrics/release-journey`（缺口时降级为诚实“未采集/待校验”并局部复用 `/infra/overview`、`/aam/audit/verify`、`/audit/verify`、`/release/freeze/status`） |

## 三轮新增路由契约与遗留清理（A-24..A-29）

| 能力 | 归属后端 | 前端消费入口 | 接口契约 |
| --- | --- | --- | --- |
| 待办已读持久化与实时未读角标 | `itsm_hub`（dsh D-33） | `MyInboxDrawer.vue`、`BankOpsShell.vue`、`BankSubsystemShell.vue` | `GET /api/v1/itsm/inbox/unread-count`、`POST /api/v1/itsm/inbox/{id}/read`（404 降级为用户隔离 `localStorage`） |
| 大文件一次性票据流式下载 | `auth`（dsh 待接） | `api/client.ts` (`api.download`) | `POST /api/v1/auth/download-ticket`（404/405/501 回退 blob） |
| 三权分立角色、严格 MFA 与审批代理 | `bank-aam-portal`（反重力已实现） | `AamTriadRolesTab.vue`、`AamMfaWizardModal.vue`、`AamDelegationsTab.vue` | `GET/PUT /api/v1/aam/triad-roles`、`GET/POST/DELETE /api/v1/aam/delegations` |
| Web SSH 多标签、SFTP 与 PAM JIT | `infra_ops` / `ssh` / `pam`（dsh 待接） | `SshView.vue`、`SshSftpDrawer.vue`、`SshJitModal.vue` | `GET/POST /api/v1/ssh/{asset_id}/sftp/{list,upload,download}`、`POST /api/v1/pam/jit/request`、WS 首帧 `auth_handshake` |
| 业务服务门户与状态页 | `service_portal`（dsh D-36） | `ServicePortalView.vue` | `GET /api/v1/portal/{status,maintenance,requests}`、`POST /api/v1/portal/requests` |
| 灾备 BCM 工作台 | `dr_bcm`（dsh D-35） | `DrBcmPanel.vue` | `GET /api/v1/dr-bcm/overview`、`POST /api/v1/dr-bcm/steps/{id}/execute`、`POST /api/v1/dr-bcm/failback`、`GET /api/v1/dr-bcm/report/download` |
| 安全审计员专域（严格按角色显隐） | `release_audit` / `ssh` / `aam` | `ComplianceAuditWorkbench.vue` | `GET /api/v1/ssh/recordings`、`/api/v1/ssh/sessions/active`、`POST /api/v1/ssh/sessions/{id}/kill`、`POST /api/v1/compliance/worm/verify`、`GET /api/v1/compliance/regulatory-report/preview` |
| 交接班、业务拓扑、AIOps 与 FinOps | `obs_collab` / `cmdb` / `finops`（dsh D-36/D-37） | `ShiftHandoverPanel.vue`、`TopologyImpactPanel.vue`、`AiopsContextSidebar.vue`、`FinOpsDashboardPanel.vue` | `GET/POST /api/v1/obs-collab/handovers`、`POST /api/v1/obs-collab/handovers/{id}/ack`、`GET /api/v1/cmdb/topology/impact`、`GET /api/v1/obs-collab/aiops-context`、`GET /api/v1/finops/overview` |

**已清理遗留项（A-29）**：
- 移除 `InfraOpsView.vue` 重复的 `legacy-cmdb` Tab（`/cmdb` 统一指向 `cmdb`）；
- 移除 `ObservabilityCollabView.vue` 重复的 `legacy-wiki` Tab（`/wiki` 统一指向 `wiki`）；
- 已不再有共享入口文件 `frontend/src/main.ts`、`frontend/index.html` 或共享 `frontend/src/router/` 源文件；废弃的 `frontend/src/navigation.ts` 不在版本索引中。当前每个子系统由 `frontend/apps/<app>/{index.html,main.ts,App.vue,router.ts}` 独立引导与配置路由，产物分别输出到 `frontend/dist/<app>/`。

## 四轮收尾重构与体验固化（A-38..A-42）

- **AAM 后端拆层**：`backend/aam_portal/router.py`（2,377 → 71 行）拆分至 `backend/aam_portal/routes/{common,oidc_helpers,oidc_tokens,oidc_authorize,sessions,dual_control,governance,audit_users}.py`；`service.py`（1,205 → 96 行）拆分至 `backend/aam_portal/services/{crypto_audit,mfa_sessions,sod,password_lifecycle,bootstrap,dual_control}.py`。对外 `oidc_router`、`aam_api_router`、`aam_shared_router` 与 `service.py` 导出 100% 向后兼容。
- **前端 API 与大视图拆层**：
  - `frontend/src/api/bankPlatform.ts`（1,082 → 10 行）拆分至 `frontend/src/api/platform/{common,apps,variables,registries,pipelines,collab,packages}.ts`（原文件保留 barrel re-export；六轮 A-53 已移除零消费 `wiki.ts` 并将 `WikiPageItem` 迁移至 `common.ts`）。
  - 6 个 >700 行核心视图/组件拆分为子组件与 composable：`WikiView.vue`（五轮 A-48 已随死代码清理移除）、`BankSubsystemShell.vue`、`SoftwarePackagesView.vue`、`ReleaseAuditSubsystemView.vue`、`VisualPipelineBuilder.vue`、`ChangeRequestPanel.vue`。
- **跨子系统体验保护**：
  - `useSshSessionGuard.ts`：联动 `SshView.vue` 与 `BankOpsShell.vue` / `BankSubsystemShell.vue`，活跃 SSH 会话期间注册 `beforeunload` 并在跨子系统切换前弹出二次确认对话框。
  - `useFormDraft.ts`：按 `username + route + formId` 隔离暂存草稿（已接入 `ChangeRequestPanel`、`ServicePortalView`、`ShiftHandoverPanel`），提交后自动清理且强制剥离密码/令牌/密钥/OTP 等敏感字段。

## 六轮修复与契约收口（A-50..A-56，2026-12-23）

- **应用权限申请与撤销闭环（归属 AAM，`GovernanceView.vue` + `PermissionRequestModal.vue` + `PermissionRevokeModal.vue`）**：
  - 审核方回收：`POST /api/v1/permissions/grants/{grant_id}/revoke`，前端 `revokePermissionGrant(grantId, { reason })` 必填非空 `reason`（1..1000 字符），点击「回收授权」弹出 `PermissionRevokeModal`（`mode="admin"`），空/纯空白禁用确认，422/403/409 `detail` 原样呈现。
  - 普通用户申请入口：`GovernanceView.vue` 在「权限申请审批」动作栏、403 非审批人提示卡与「我的授权」动作栏均挂载「申请应用权限」按钮，打开 `PermissionRequestModal.vue`（`initialTab="apply"`），`listAllApps()` 返回无负责人字段的 `AppBasicItem[]`。
  - 本人自助撤销：`POST /api/v1/permissions/my/{perm_id}/revoke`（契约 C1，dsh D-62），前端 `revokeMyPermission(permId, { reason? })`（可选，≤500 字符），统一由 `GovernanceView`「我的授权」页签与 `PermissionRequestModal`「我的生效权限」页签复用 `PermissionRevokeModal`（`mode="self"`）。
- **五子系统壳自助改密入口（契约 C2，dsh D-61）**：
  - `ChangePasswordModal.vue` 改调 `POST /api/v1/auth/change-password`（五宿主统一挂载），强制改密（`LoginView.vue`）保持不回退。
  - `BankUserMenu.vue` / `BankSubsystemShell.vue`（AAM / dev-release / release-audit）与 `BankOpsShell.vue`（infra / obs）恢复「修改密码」菜单项；`@saved` 后清理会话与 `appContext` 并经 AAM `/oauth/logout` 或 `/login` 重定向（不再在业务子系统推送不存在的本地 `/login`）。
- **死代码第二轮清理（契约 C3）**：
  - 删除 `layouts/AppLayout.vue`、`components/AuditChainStatusCard.vue`、`components/ChangeFreezeBanner.vue`、`components/DangerConfirmModal.vue`、`components/shared/DataTable.vue`、`utils/prefetch.ts`、`api/platform/wiki.ts` 及孤儿测试 `layout-navigation.test.ts`、`prefetch.spec.ts`；删除 `revokePermission`、`listMentionCandidates`。
  - `frontend/src` 由 219 文件降至 213 文件（212 生产可达 + `env.d.ts`）。

## 收敛优先级建议

1. **P0**：明确 `users` / `permissions` 唯一写权威为 `bank-aam-portal`；其他子系统不得再暴露管理员改密/建号/提权写路由。
2. **P1**：拆分 `dev-release` 中混挂的 `release_audit` 审批写接口，保证 SoD 审批仅能经 `bank-release-audit` 执行。
3. **P2**：剥离 `dev-release` 与 `obs` 重叠的 `wiki` / `collaborations` 写路由，减少重复挂载与权限面膨胀。
