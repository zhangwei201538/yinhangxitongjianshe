# 6 个独立子系统前端视图 → 后端路由映射清单

本文档梳理 6 个独立子系统前端入口所依赖的后端 API 路由面，标注当前仍存在跨域复用的旧视图，作为后端 API 面最小化与路由所有权治理的持续基线（阶段 A 起新增第六宿主 `itsm` / `bank-itsm-service-hub`，`http://itsm.localhost:8186`）。

| 子系统 | 前端入口 / 视图 | 核心后端路由前缀 | 跨域复用视图 / 风险标注 | 建议收敛方向 |
| --- | --- | --- | --- | --- |
| `bank-aam-portal` (`aam`) | `AamPortalView.vue`、`GovernanceView.vue`、`UsersView.vue` | `/oauth/*`, `/.well-known/*`, `/api/v1/aam/*`, `/api/v1/auth/*`, `/api/v1/users/*`, `/api/v1/permissions/*`, `/api/v1/apps/*`, `/api/v1/system/*` | `GovernanceView.vue` 与 `UsersView.vue` 为旧单体复用组件；`apps` 与 `permissions` 在多个子系统重复挂载 | 保留 AAM 为 `users` / `permissions` / `apps` 的唯一写入所有者，其他子系统改为只读代理或精简查询接口 |
| `bank-dev-release-hub` (`dev-release`) | `DevReleaseHubSubsystemView.vue` | `/api/v1/auth/*`, `/api/v1/apps/*`, `/api/v1/permissions/*`, `/api/v1/variables/*`, `/api/v1/pipelines/*`, `/api/v1/paas/*`, `/api/v1/registries/*`, `/api/v1/packages/*`, `/api/v1/release-audit/*`, `/api/v1/wiki/*`, `/api/v1/collaborations/*`, `/api/v1/system/*` | 混挂了 `release_audit`、`wiki`、`collaborations` 路由器（与 `release-audit`、`obs` 边界重叠） | 将 `wiki` / `collaborations` 的写操作收敛到 `obs`；`dev-release` 仅保留只读关联引用；将审批类 `release_audit` 写接口迁出至 `release-audit` |
| `bank-release-audit` (`release-audit`) | `ReleaseAuditSubsystemView.vue`、`AuditView.vue`、`ReleaseSettingsView.vue` | `/api/v1/auth/*`, `/api/v1/apps/*`, `/api/v1/permissions/*`, `/api/v1/release-audit/*`, `/api/v1/pipelines/*`, `/api/v1/variables/*`, `/api/v1/audit/*`, `/api/v1/registries/*`, `/api/v1/users/*`, `/api/v1/system/*` | `AuditView.vue` / `ReleaseSettingsView.vue` 为旧视图；混挂了 `users` 与 `pipelines` / `variables` 全量路由；**阶段 A 起 ITSM 权威写面（变更/事件/问题/知识/SLA/工作流/通知/主数据）已迁出至 `itsm` 宿主**，本宿主仅保留 ITSM 只读 GET 与个人收件箱回执，旧 `/?tab=itsm` 深链显示迁移说明 | `users` 改为只读用户名映射查询；`pipelines` / `variables` 仅保留审批与差异比对所需的只读视图；不再新增 ITSM 写 UI |
| `bank-itsm-service-hub` (`itsm`) | `ItsmServiceHubView.vue`（`frontend/apps/itsm`，9 页签：overview / incidents / changes / problems / knowledge / sla / workflow / notifications / master-data） | `/api/v1/auth/*`, `/api/v1/itsm/*`（只读 + 权威写 + Problem/KnownError/Knowledge/SLA/Improvement MVP）, `/api/v1/workflow/*`, `/api/v1/notifications/*`, `/api/v1/master-data/*`, `/api/v1/domain-events/*` | 无跨域复用视图；所有 ITSM 写面与 Stage A 共享底座仅挂载于本宿主（release-audit 只读代理除外） | 保持本宿主为 ITSM 权威写面与 Stage A 共享后端的唯一写入口；外部通知 transport 未配置时显式 `failed/unconfigured` |
| `bank-infra-ops` (`infra`) | 基础设施运维控制台（dsh 负责） | `/api/v1/infra/*`, `/api/v1/cmdb/*`, `/api/v1/ssh/*`, `/api/v1/batch/*`, `/api/v1/auth/*`, `/api/v1/system/*` | 与历史单体 `backend/main.py` 共享部分模型与 API | 由 dsh 确认并维持独立域边界 |
| `bank-observability-collab` (`obs`) | 可观测性与协同中心（dsh 负责） | `/api/v1/obs/*`, `/api/v1/alerts/*`, `/api/v1/observability/*`, `/api/v1/wiki/*`, `/api/v1/collaborations/*`, `/api/v1/auth/*`, `/api/v1/system/*` | 与 `dev-release` 的 `wiki` / `collaborations` 路由存在重叠 | 收敛为 `wiki` / `collaborations` 唯一写入口，移除 `dev-release` 重复写路由 |

## 身份、待办与质量门禁路由契约

| 能力 | 归属后端 | 前端消费入口 | 接口契约 |
| --- | --- | --- | --- |
| 一次性双人复核令牌 | `bank-aam-portal` | `DualControlModal.vue`、`ChangeRequestPanel.vue` | `POST /api/v1/aam/dual-control/{challenge,approve,verify}`、`GET /api/v1/aam/dual-control/challenges` |
| 统一待办聚合与 ITSM 变更/重大故障 | `itsm_hub` | `MyInboxDrawer.vue`、`ChangeRequestPanel.vue`、`MajorIncidentCard.vue` | `GET /api/v1/itsm/inbox`、`/api/v1/itsm/changes`、`/api/v1/itsm/changes/{id}/{approve,pvt-close}`、`/api/v1/itsm/incidents` |
| QA 质量门禁与测试环境锁 | `qa_gate` | `QualityGatePanel.vue`、`TestEnvBoard.vue` | `GET /api/v1/qa/gates`、`POST /api/v1/qa/gates/{id}/uat-signoff`、`GET /api/v1/qa/envs` |
| 管理层度量与端到端发布全景 | 聚合/度量 API | `ExecutiveMetricsPanel.vue`、`ReleaseJourneyTimeline.vue` | `GET /api/v1/metrics/executive`、`GET /api/v1/metrics/release-journey`；未接入真实数据时明确返回“未采集/待校验”，不调用其他宿主的替代路径伪造结果 |

## 协同、基础设施与审计路由契约

| 能力 | 归属后端 | 前端消费入口 | 接口契约 |
| --- | --- | --- | --- |
| 待办已读持久化与实时未读角标 | `itsm_hub` | `MyInboxDrawer.vue`、`BankOpsShell.vue`、`BankSubsystemShell.vue` | `GET /api/v1/itsm/inbox/unread-count`、`POST /api/v1/itsm/inbox/{id}/read`（404 降级为用户隔离 `localStorage`） |
| 大文件一次性票据流式下载 | `auth` | `api/client.ts` (`api.download`) | `POST /api/v1/auth/download-ticket`（404/405/501 回退 blob） |
| 三权分立角色、严格 MFA 与审批代理 | `bank-aam-portal` | `AamTriadRolesTab.vue`、`AamMfaWizardModal.vue`、`AamDelegationsTab.vue` | `GET/PUT /api/v1/aam/triad-roles`、`GET/POST/DELETE /api/v1/aam/delegations` |
| Web SSH 多标签、SFTP 与 PAM JIT | `infra_ops` / `ssh` / `pam` | `SshView.vue`、`SshSftpDrawer.vue`、`SshJitModal.vue` | `GET/POST /api/v1/ssh/{asset_id}/sftp/{list,upload,download}`、`POST /api/v1/pam/grants`、WS 首帧 `auth` |
| 业务服务门户与状态页 | `service_portal` | `ServicePortalView.vue` | `GET /api/v1/portal/{status,maintenance,requests}`、`POST /api/v1/portal/requests` |
| 灾备 BCM 工作台 | `dr_bcm` | `DrBcmPanel.vue` | `GET /api/v1/dr-bcm/overview`、`POST /api/v1/dr-bcm/steps/{id}/execute`、`POST /api/v1/dr-bcm/failback`、`GET /api/v1/dr-bcm/report/download` |
| 安全审计员专域（严格按角色显隐） | `release_audit` / `ssh` / `aam` | `ComplianceAuditWorkbench.vue` | `GET /api/v1/ssh/recordings`、`/api/v1/ssh/sessions/active`、`POST /api/v1/ssh/sessions/{id}/kill`、`POST /api/v1/compliance/worm/verify`、`GET /api/v1/compliance/regulatory-report/preview` |
| 交接班、业务拓扑、AIOps 与 FinOps | `obs_collab` / `cmdb` / `finops` | `ShiftHandoverPanel.vue`、`TopologyImpactPanel.vue`、`AiopsContextSidebar.vue`、`FinOpsDashboardPanel.vue` | `GET/POST /api/v1/obs-collab/handovers`、`POST /api/v1/obs-collab/handovers/{id}/ack`、`GET /api/v1/cmdb/topology/impact`、`GET /api/v1/obs-collab/aiops-context`、`GET /api/v1/finops/overview` |

**遗留入口清理**：
- 移除 `InfraOpsView.vue` 重复的 `legacy-cmdb` Tab（`/cmdb` 统一指向 `cmdb`）；
- 移除 `ObservabilityCollabView.vue` 重复的 `legacy-wiki` Tab（`/wiki` 统一指向 `wiki`）；
- 已不再有共享入口文件 `frontend/src/main.ts`、`frontend/index.html` 或共享 `frontend/src/router/` 源文件；废弃的 `frontend/src/navigation.ts` 不在版本索引中。当前每个子系统由 `frontend/apps/<app>/{index.html,main.ts,App.vue,router.ts}` 独立引导与配置路由，产物分别输出到 `frontend/dist/<app>/`。

## 模块化与跨子系统体验保护

- **AAM 后端拆层**：`backend/aam_portal/router.py`（2,377 → 71 行）拆分至 `backend/aam_portal/routes/{common,oidc_helpers,oidc_tokens,oidc_authorize,sessions,dual_control,governance,audit_users}.py`；`service.py`（1,205 → 96 行）拆分至 `backend/aam_portal/services/{crypto_audit,mfa_sessions,sod,password_lifecycle,bootstrap,dual_control}.py`。对外 `oidc_router`、`aam_api_router`、`aam_shared_router` 与 `service.py` 导出 100% 向后兼容。
- **前端 API 与大视图拆层**：
  - `frontend/src/api/bankPlatform.ts`（1,082 → 10 行）拆分至 `frontend/src/api/platform/{common,apps,variables,registries,pipelines,collab,packages}.ts`（原文件保留 barrel re-export；零消费 `wiki.ts` 已移除，`WikiPageItem` 已迁移至 `common.ts`）。
  - 6 个 >700 行核心视图/组件拆分为子组件与 composable：`WikiView.vue`（已随死代码清理移除）、`BankSubsystemShell.vue`、`SoftwarePackagesView.vue`、`ReleaseAuditSubsystemView.vue`、`VisualPipelineBuilder.vue`、`ChangeRequestPanel.vue`。
- **跨子系统体验保护**：
  - `useSshSessionGuard.ts`：联动 `SshView.vue` 与 `BankOpsShell.vue` / `BankSubsystemShell.vue`，活跃 SSH 会话期间注册 `beforeunload` 并在跨子系统切换前弹出二次确认对话框。
  - `useFormDraft.ts`：按 `username + route + formId` 隔离暂存草稿（已接入 `ChangeRequestPanel`、`ServicePortalView`、`ShiftHandoverPanel`），提交后自动清理且强制剥离密码/令牌/密钥/OTP 等敏感字段。

## 权限、自助改密与死代码治理

- **应用权限申请与撤销闭环（归属 AAM，`GovernanceView.vue` + `PermissionRequestModal.vue` + `PermissionRevokeModal.vue`）**：
  - 审核方回收：`POST /api/v1/permissions/grants/{grant_id}/revoke`，前端 `revokePermissionGrant(grantId, { reason })` 必填非空 `reason`（1..1000 字符），点击「回收授权」弹出 `PermissionRevokeModal`（`mode="admin"`），空/纯空白禁用确认，422/403/409 `detail` 原样呈现。
  - 普通用户申请入口：`GovernanceView.vue` 在「权限申请审批」动作栏、403 非审批人提示卡与「我的授权」动作栏均挂载「申请应用权限」按钮，打开 `PermissionRequestModal.vue`（`initialTab="apply"`），`listAllApps()` 返回无负责人字段的 `AppBasicItem[]`。
  - 本人自助撤销：`POST /api/v1/permissions/my/{perm_id}/revoke`，前端 `revokeMyPermission(permId, { reason? })`（可选，≤500 字符），统一由 `GovernanceView`「我的授权」页签与 `PermissionRequestModal`「我的生效权限」页签复用 `PermissionRevokeModal`（`mode="self"`）。
- **五子系统壳自助改密入口**：
  - `ChangePasswordModal.vue` 改调 `POST /api/v1/auth/change-password`（五宿主统一挂载），强制改密（`LoginView.vue`）保持不回退。
  - `BankUserMenu.vue` / `BankSubsystemShell.vue`（AAM / dev-release / release-audit）与 `BankOpsShell.vue`（infra / obs）恢复「修改密码」菜单项；`@saved` 后清理会话与 `appContext` 并经 AAM `/oauth/logout` 或 `/login` 重定向（不再在业务子系统推送不存在的本地 `/login`）。
- **死代码清理**：
  - 删除 `layouts/AppLayout.vue`、`components/AuditChainStatusCard.vue`、`components/ChangeFreezeBanner.vue`、`components/DangerConfirmModal.vue`、`components/shared/DataTable.vue`、`utils/prefetch.ts`、`api/platform/wiki.ts` 及孤儿测试 `layout-navigation.test.ts`、`prefetch.spec.ts`；删除 `revokePermission`、`listMentionCandidates`。
  - `frontend/src` 由 219 文件降至 213 文件（212 生产可达 + `env.d.ts`）。

## 七轮域模块拆分与契约映射（A-74，供 dsh D-82 同步 `MODULE_HOST_MAP`）

`frontend/src/api/round3Subsystems.ts` 已按业务域拆分为以下 7 个正式模块并更新全部消费者：

| 前端 API 模块 | 归属后端宿主（`MODULE_HOST_MAP`） | 覆盖接口前缀 |
| --- | --- | --- |
| `frontend/src/api/servicePortal.ts` | `infra_ops`, `obs_collab` | `/api/v1/portal/*` |
| `frontend/src/api/drBcm.ts` | `infra_ops` | `/api/v1/dr-bcm/*` |
| `frontend/src/api/pamCompliance.ts` | `infra_ops`, `release_audit_hub`（`/pam/*` 归属两者，`/compliance/*` 归属 `release_audit_hub`） | `/api/v1/pam/*`, `/api/v1/compliance/*` |
| `frontend/src/api/handover.ts` | `obs_collab` | `/api/v1/obs-collab/handovers*` |
| `frontend/src/api/topology.ts` | `infra_ops`, `obs_collab` | `/api/v1/cmdb/topology/impact` |
| `frontend/src/api/aiops.ts` | `obs_collab` | `/api/v1/obs-collab/incidents/{id}/aiops-context` |
| `frontend/src/api/finops.ts` | `infra_ops` | `/api/v1/finops/*` |

## 收敛优先级建议

1. **P0**：明确 `users` / `permissions` 唯一写入所有者为 `bank-aam-portal`；其他子系统不得再暴露管理员改密/建号/提权写路由。
2. **P1**：拆分 `dev-release` 中混挂的 `release_audit` 审批写接口，保证 SoD 审批仅能经 `bank-release-audit` 执行。
3. **P2**：剥离 `dev-release` 与 `obs` 重叠的 `wiki` / `collaborations` 写路由，减少重复挂载与权限面膨胀。

## 阶段 A 新增前端 API 模块 → 宿主映射（C3，供契约测试 `MODULE_HOST_MAP` 对齐）

| 前端 API 模块 | 归属后端宿主 | 覆盖接口前缀 | 消费方 |
| --- | --- | --- | --- |
| `frontend/src/api/itsm.ts`（共享只读） | 全部六宿主（`aam`、`dev_release`、`release_audit`、`infra_ops`、`obs_collab`、`itsm_hub`） | `/api/v1/itsm/*` GET、`/api/v1/itsm/inbox*` | `MyInboxDrawer.vue`、`ChangeRequestPanel.vue`、`IncidentPanel.vue`、`ProblemWorkbench.vue`、各宿主收件箱 |
| `frontend/src/api/itsmPortal.ts` | 仅 `itsm_hub` | `/api/v1/itsm/{changes,incidents,problems,known-errors,knowledge,sla,improvement-actions}`、`/api/v1/master-data/*` | `itsm` 应用 9 页签写面与专有读面 |
| `frontend/src/api/workflowCenter.ts` | 仅 `itsm_hub` | `/api/v1/workflow/*` | `WorkflowCenterPanel.vue`、`KnowledgeWorkspace.vue`、`ItsmServiceHubView.vue` 总览探测 |
| `frontend/src/api/notificationCenter.ts` | 仅 `itsm_hub` | `/api/v1/notifications/*` | `NotificationCenterPanel.vue`、`WorkflowCenterPanel.vue` 时间线脱敏 |
| `frontend/src/api/aamIga.ts` | 仅 `aam_portal` | `/api/v1/aam/iga/*`、`/api/v1/aam/service-accounts/*`、`/api/v1/aam/third-party/*` 等 | `AamIgaTab.vue`（AAM 控制台） |

- 状态机固定：Problem `new → assessing → root_cause_known → change_in_progress → resolved → closed`（重开必填原因+审计）；KnownError/Knowledge `draft → in_review → published → retired`（真实工作流 + outbox 消费）。
- 契约测试：`tests/test_frontend_api_contract.py` 与 `tests/test_frontend_dto_contract.py` 已在合并树完成新模块映射（24 passed，预期红灯清单为空）。

## release-audit 应用 ITSM 写面迁出清单（阶段 A）

- 移除的页签/组件：`ReleaseAuditSubsystemView.vue` 中的 ITSM 变更与重大故障写页签（`ChangeRequestPanel`、`IncidentPanel`、`MajorIncidentCard`、`ChangeCalendarView`、`ChangeWorkflowExtras` 等不再由 release-audit 渲染）；旧 `/?tab=itsm` 深链仅显示迁移说明卡 `release-audit-itsm-moved` 与跳转链接 `release-audit-itsm-link` → `http://itsm.localhost:8186/?tab=changes`。
- 后端挂载：`backend/release_audit_hub/main.py` 仅挂 `readonly_mount`（POST/PUT/PATCH/DELETE 返回 405），权威写挂载迁至 `backend/itsm_hub/main.py`。
- 保留面：ReleaseProductionApproval、QA gate、WORM、发布合规审计、统一待办与个人收件箱回执、共享只读 ITSM GET 深链（`GET /api/v1/itsm/changes`、`/incidents` 等）。
- 兼容与深链：inbox `change_approval` 统一规范为 `itsm` 宿主 `/?tab=changes&change=<id>`（`itsm.ts` `canonicalizeInboxTargetPath` / `mapBackendInboxItem`）；`unifiedWorkspace.spec.ts`、`inboxDeepLinksA73.spec.ts`、`e2e/subsystems-smoke.spec.ts` 与 `e2e/stage-a-itsm.spec.ts` 覆盖。

## 六应用入口与构建产物（阶段 A 起）

- 每个子系统由 `frontend/apps/<app>/{App.vue,index.html,main.ts,router.ts}` 独立引导，`vite.config.ts` `VALID_APPS` 与 `scripts/build-all.mjs` `APPS` 均含 `itsm`，产物输出 `frontend/dist/<app>/`（六份：`aam`、`dev-release`、`release-audit`、`infra`、`obs`、`itsm`）。
- 应用切换与深链规范详见 `docs/designs/bank-itsm-service-hub/APP_SWITCHER.md`；ITSM UI 规范见同目录 `UI_DESIGN.md`；架构决策见 `ADR-001-stage-a-itsm-host.md`。
