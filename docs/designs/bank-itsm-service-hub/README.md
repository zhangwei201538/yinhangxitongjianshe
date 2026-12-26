# Bank ITSM 服务管理中心（`itsm` 第六宿主）架构设计（实装版）

- 日期：2026-12-26
- 所属任务：A-76（第六宿主前端壳与共享装配）、A-78（统一工作流/通知中心前端）、A-79（ITSM MVP 前端闭环）、A-83/A-84
- 对应后端宿主：`backend/itsm_hub/main.py`（契约宿主键 `itsm_hub`，由 dsh D-88/D-89 交付并已合入本分支）
- 前端应用：`frontend/apps/itsm/{App.vue,main.ts,router.ts,index.html}`（构建产物 `frontend/dist/itsm`，子系统键 `itsm`，系统名「ITSM 服务管理中心」，AAM code `ITSM-HUB`）
- 本地地址：`http://itsm.localhost:8186`；生产：`itsm.<domain>`，loopback `127.0.0.1:8186`
- AAM 客户端：`bank-itsm-service-hub`；环境变量 `ITSM_AAM_CLIENT_SECRET` / `VITE_ITSM_URL`
- 状态：**已实装并通过六进程真实浏览器验收**（见 §9 与 `docs/STAGE_A_ANTIGRAVITY_DELIVERY.md`）

## 1. 目标架构

```mermaid
flowchart LR
  User["浏览器 / 值班与变更人员"] --> AAM["AAM (8181)\nOIDC / IGA / 机器身份"]
  User --> ITSM["ITSM 服务管理中心 (8186)\nfrontend/apps/itsm"]
  User --> Audit["Release Audit (8183)\n仅保留发布合规域"]
  ITSM -->|"itsmPortal.ts（写面 + 专有读面）"| ITSMAPI["itsm_hub 权威写面 / MVP"]
  ITSM -->|"workflowCenter.ts"| WFAPI["workflow_engine（itsm_hub 挂载）"]
  ITSM -->|"notificationCenter.ts"| NFAPI["notification_center（itsm_hub 挂载）"]
  ITSM -->|"itsm.ts（共享只读 + 个人收件箱回执）"| READAPI["六宿主只读 ITSM GET / inbox"]
  AAM -->|"aamIga.ts"| IGAAPI["aam_portal IGA（v37）"]
  WFAPI -->|"workflow.* outbox"| OUTBOX["domain_events outbox"]
  OUTBOX -->|"scheduler 每 5s 消费"| ADAPTER["itsm_hub/workflow_adapter.py\n校验 instance/证据后落业务状态"]
```

- 第六宿主复用既有 `BankSubsystemShell`（不另起第三套壳），应用包仅 4 文件（`frontend/apps/itsm/App.vue:1` 挂载 `ToastStack`/`ConfirmDialog`/`GlobalErrorFallback`；`frontend/apps/itsm/router.ts:5` 单路由 + `installBusinessSsoGuard`）。
- 共享装配：`frontend/src/appBootstrap.ts` 的 `mountSubsystemApp`/`installBusinessSsoGuard`/`redirectToAamLogin` 未分叉；`BaseModal.vue` 提供焦点圈定、Escape、焦点恢复与滚动锁（`frontend/src/components/BaseModal.vue:21`）。

## 2. 宿主与前端路由映射

`frontend/src/views/subsystems/ItsmServiceHubView.vue:37` 定义 9 个页签，全部为路由懒加载组件（`defineAsyncComponent`，`:10-17`），`?tab=` 与 URL 双向同步（`:49-76`），旧深链 `tab=itsm` 兼容映射到 `changes`。

| 路由 / Tab | 说明 | 目标 API 模块 | 归属宿主 |
| --- | --- | --- | --- |
| `/` (`tab=overview`) | ITSM 服务台总览与实时健康探测（`itsm-live-health`，`:78,109-123`） | `itsm.ts` / `itsmPortal.ts` / `workflowCenter.ts` | `itsm_hub` |
| `/?tab=incidents` | 事件管理与重大故障快报（权威写面迁自 release-audit） | `itsmPortal.ts`（写）+ `itsm.ts`（读） | `itsm_hub` |
| `/?tab=changes` | 变更/日历/封板豁免/双人复核（权威写面迁自 release-audit） | `itsmPortal.ts`（写）+ `itsm.ts`（读） | `itsm_hub` |
| `/?tab=problems` | 问题管理（Problem 状态机 + 多事件关联 + 变更引用 + 改进项 + 重开审计） | `itsmPortal.ts` | `itsm_hub` |
| `/?tab=knowledge` | 已知错误 (KnownError) 与知识库审核/发布/退役（真实工作流） | `itsmPortal.ts` + `workflowCenter.ts` | `itsm_hub` |
| `/?tab=sla` | SLA 业务日历、暂停原因、剩余时间、逾期与升级（后端计算） | `itsmPortal.ts` | `itsm_hub` |
| `/?tab=workflow` | 统一工作流中心（实例时间线、会签/或签、委托、超时/unknown fail-closed） | `workflowCenter.ts` | `itsm_hub` |
| `/?tab=notifications` | 通知中心（订阅、免打扰、值班代理、摘要、投递记录、脱敏） | `notificationCenter.ts` | `itsm_hub` |
| `/?tab=master-data` | 组织/供应商/服务目录最小主数据管理（PATCH 软停用） | `itsmPortal.ts` | `itsm_hub` |

## 3. 前端 API 模块与 C3 契约映射

| 前端模块 | 归属宿主（契约 `MODULE_HOST_MAP`） | 覆盖接口前缀 | 说明 |
| --- | --- | --- | --- |
| `frontend/src/api/itsm.ts` | 全部六宿主（共享只读 + 个人收件箱回执） | `/api/v1/itsm/*` GET、`/itsm/inbox*` | 写函数已拆出至 `itsmPortal.ts`；`LINK_PREFIX_TO_SUBSYSTEM` 含 `/itsm → itsm`；`canonicalizeInboxTargetPath` 将 `change_approval` 规范到 `/?tab=changes&change=<id>` |
| `frontend/src/api/itsmPortal.ts` | 仅 `itsm_hub` | `/api/v1/itsm/{changes,incidents,problems,known-errors,knowledge,sla,improvement-actions}`、`/api/v1/master-data/*` | 13 个变更写函数 + Problem/KnownError/Knowledge/Improvement/SLA/Incident/MasterData 方法；`PROBLEM_FLOW` 定义于 `:180` |
| `frontend/src/api/workflowCenter.ts` | 仅 `itsm_hub` | `/api/v1/workflow/*` | 定义版本/实例/决策/委托，unwrap `{item}` |
| `frontend/src/api/notificationCenter.ts` | 仅 `itsm_hub` | `/api/v1/notifications/*` | 订阅/偏好/值班代理/投递/摘要 + `redactSensitiveText`（`:139`） |
| `frontend/src/api/aamIga.ts` | 仅 `aam_portal` | `/api/v1/aam/iga/*` 等 | A-77 交付（`backend/aam_portal/routes/iga.py`） |

## 4. 角色与权限矩阵

- `viewer`：仅只读与个人收件箱回执，任何写动作服务端返回 `403`（e2e 用例 2 用真实 Bearer 双验证 `/itsm/problems`、`/itsm/changes`、`/notifications/digests/run`）。
- `operator`：可提交/关联事件与问题、维护草稿与个人通知偏好、发起流程与审批（服务端四眼 SoD 禁止审批本人发起的实例，返回 `403 self_review_forbidden`）。
- `admin` / `sec_admin` / `sys_admin`：管理主数据、注册工作流定义版本（`POST /workflow/definitions` 仅 admin）、值班代理维护、触发摘要周期；审批同样受四眼 SoD 约束。
- `auditor`：只读审计与状态查看，写动作服务端返回 `403`。

## 5. 状态机与不变量（C3）

- Problem：`new -> assessing -> root_cause_known -> change_in_progress -> resolved -> closed`（`itsmPortal.ts:180` `PROBLEM_FLOW`；`ProblemWorkbench.vue:213` 流转强校验：`root_cause_known` 必填 `root_cause`、`resolved` 必填 `resolution_summary`；`ProblemWorkbench.vue:262` 重开必填 `reason` 并展示 `reopen_count`/`reopen_reason` 审计）。
- KnownError / Knowledge：`draft -> in_review -> published -> retired`（`KnowledgeWorkspace.vue:76` 提交审核、`:112` 申请退役；发布/退役经真实工作流引擎与 outbox 消费，发布态只读快照 `kw-published-readonly`）。
- 工作流固定定义键：`itsm_knowledge_review`、`itsm_knowledge_retire`、`itsm_known_error_review`、`itsm_known_error_retire`（`backend/itsm_hub/workflow_adapter.py:52`），不自动 seed，缺失 active 定义时提交审核 409 fail-closed。
- 未知/非法深链 ID（`?problem=`、`?instance=`、`?change=`）显示明确错误，不静默回退第一条记录。

## 6. DTO 与接口清单（前端消费面）

| 领域 | 主要 DTO（前端类型） | 真实接口 |
| --- | --- | --- |
| 变更/事件 | `ChangeRequestItem`、`MajorIncidentReportItem`、`ChangeStageConfigItem`、`EmergencyExemptionRecord` | `itsm.ts` 读 + `itsmPortal.ts:42-176` 写；`/itsm/changes/{id}/{submit,approve,reject,execute,start-pvt,pvt-close,rollback,approval-stages,stage-decisions,execution,post-review}`、`/itsm/exemptions`、`/itsm/incidents`、`/itsm/incidents/{id}/actions/{idx}/close`、`/itsm/incidents/{id}/close` |
| 问题 | `ProblemRecord`（`:189`）、`ProblemIncidentLink`（`:218`）、`ImprovementActionRecord`（`:269`） | `GET/POST /itsm/problems`、`POST /problems/{id}/{transition,reopen,incidents,change-reference}`、`GET/POST/PATCH /itsm/improvement-actions` |
| 知识 | `KnownErrorRecord`（`:229`）、`KnowledgeArticleRecord`（`:248`） | `GET/POST /itsm/known-errors`、`POST /known-errors/{id}/{submit-review,retire}`、`GET/POST /itsm/knowledge`、`POST /knowledge/{id}/{submit-review,retire}` |
| SLA | `SlaCalendarRecord`（`:287`）、`SlaPolicyRecord`（`:305`）、`SlaTrackerRecord`（`:323`） | `GET/POST /itsm/sla/{calendars,policies,trackers}`、`POST /sla/trackers/{id}/{pause,resume,evaluate}` |
| 主数据 | `OrganizationRecord`（`:351`）、`VendorRecord`（`:364`）、`ServiceCatalogRecord`（`:377`） | `GET/POST/PATCH /master-data/{organizations,vendors,service-catalog}`（无 DELETE，PATCH `status=inactive` 软停用） |
| 工作流 | `WorkflowDefinitionRecord`（`:22`）、`WorkflowInstanceDetail`（`:97`）、`WorkflowDecisionRecord`（`:53`）、`WorkflowDelegationRecord`（`:103`） | `GET/POST /workflow/definitions`、`GET/POST /workflow/instances`、`POST /instances/{id}/stages/{stage_key}/decisions`、`POST /instances/{id}/delegate`、`GET/POST /workflow/delegations` |
| 通知 | `NotificationSubscriptionRecord`（`:10`）、`NotificationPreferenceRecord`（`:23`）、`NotificationOncallRecord`（`:38`）、`NotificationDeliveryRecord`（`:50`）、`NotificationDigestRecord`（`:87`） | `GET/POST/PUT/DELETE /notifications/subscriptions`、`GET/PUT /notifications/preferences`、`GET/POST/PUT/DELETE /notifications/on-call`、`GET /notifications/deliveries`、`GET /deliveries/{id}/attempts`、`GET /notifications/digests`、`POST /notifications/digests/run` |

## 7. 事件清单

- 工作流引擎事件：`workflow.instance.started`、`workflow.decision.recorded`、`workflow.stage.advanced`、`workflow.completed`、`workflow.rejected`、`workflow.timed_out`、`workflow.cancelled`（`backend/itsm_hub/workflow_adapter.py:48` 消费子集；`workflow_events` 时间线在 UI `wf-timeline` 展示并经 `redactSensitiveText` 脱敏）。
- 领域 outbox：`domain_events` 表由 scheduler（`backend/scheduler.py:358` `run_workflow_maintenance`，每 `OPS_COLLECT_INTERVAL=5s`）消费；ITSM adapter 校验 instance/business/status/outcome 证据后落 `published`/`retired`/回落 `draft`，不一致 fail-closed 不重放。
- 通知事件：`*/alert.*` 与精确事件订阅 fan-out、摘要窗口生成、投递尝试记录；外部渠道无 transport 时显式 `failed/unconfigured`，不伪造成功。

## 8. 从 `release-audit` 迁移清单

- 迁出（UI）：`frontend/src/views/subsystems/ReleaseAuditSubsystemView.vue:266-283` 不再挂载 ITSM 写页签/组件，旧 `/?tab=itsm` 深链显示迁移说明 `release-audit-itsm-moved` 并提供 `release-audit-itsm-link` 指向 `http://itsm.localhost:8186/?tab=changes`。
- 迁出（API 归属）：`frontend/src/api/itsmPortal.ts` 仅 `itsm_hub`；`release-audit` 后端仅保留 `readonly_mount`（POST 返回 405，e2e 用例 2 验证）。
- 保留：`release-audit` 保留 ReleaseProductionApproval、QA gate、WORM 与发布合规审计；其余五宿主及单体继续使用 `frontend/src/api/itsm.ts` 的只读与个人收件箱回执能力。
- 收件箱深链：`change_approval` 类待办统一落到 `itsm` 宿主 `/?tab=changes&change=<id>`（`itsm.ts` `canonicalizeInboxTargetPath`/`mapBackendInboxItem`，`unifiedWorkspace.spec.ts`、`inboxDeepLinksA73.spec.ts` 覆盖）。

## 9. 威胁模型与安全边界

- 未知角色、缺失或过期 token、错误 audience、epoch 不匹配一律 **fail-closed**；前端按钮隐藏不作为权限边界，e2e 以真实 Bearer 验证 401/403。
- 所有写动作二次确认（`ConfirmDialog.vue` `confirm-dialog-ok/cancel`）；错误 ID、状态冲突（409）、权限不足（403）、参数校验失败（422）、后端不可用统一由 `itsmErrorText`（`frontend/src/utils/itsmWorkbench.ts:4`）生成可区分中文提示，不静默回退。
- 工作流决策只显示服务器返回结果；409/403 后重新拉取真实实例状态；超时/`outcome=unknown` 显示 `wf-timeout-notice` 并隐藏审批按钮（`WorkflowCenterPanel.vue:84-95,631`）。
- 通知摘要/投递失败原因/时间线 payload 默认脱敏（`redactSensitiveText` 先处理私钥块与 Bearer，再处理 `key=value` 敏感键），不在浏览器回显明文秘密。
- Teleport 到 `body` 的 BaseModal 内部表单显式声明 `--b-line/--b-ink/--b-muted` token（各 ITSM 组件 `.itsm-form-stack`），避免脱离 `.bank-ops` 作用域后样式变量丢失。
- 切换入口门禁：仅在 dsh D-88/D-89 合入且六进程栈就绪后启用（`frontend/src/config/subsystems.ts:73-79`，提交 `06f0319`）。

## 10. 验收与测试证据

- 单元/组件测试：`frontend/tests/itsmHubShell.spec.ts`、`stageAWorkflowNotification.spec.ts`（8 用例）、`stageAItsmWorkbench.spec.ts`（9 用例）、`stageAItsmApiCoverage.spec.ts`（10 用例，API 适配器与 `itsmWorkbench` 纯函数）、`stageAItsmPanelCoverage.spec.ts`（17 用例，事件/主数据/SLA/知识/六宿主壳层交互）、`stageAWorkflowNotifyCoverage.spec.ts`（19 用例，问题工作台/工作流中心/通知中心写面与失败分支）、`aamIgaTab.spec.ts`、`unifiedWorkspace.spec.ts`、`inboxDeepLinksA73.spec.ts`、`itsmA69.spec.ts`、`itsmAndDualControl.spec.ts`、`standaloneApps.spec.ts`、`releaseNav.spec.ts`。实测 Vitest 76 文件 / 398 用例全过，覆盖率 statements/lines 87.61%、branches 72.39%、functions 55.58%（阈值 80/80/65/38，未降门槛，高于 86.2% 基线）。
- 真实浏览器验收：`frontend/e2e/stage-a-itsm.spec.ts` 7 个用例（六宿主切换/9 tab/移动无溢出/CSP/release-audit 迁移、变更写面 + viewer 401/403、事件→问题→流转→变更引用→重开审计→深链、主数据 CRUD/409/Escape/软停用持久化、工作流会签发布/自审 403/重复 409/退役/或签驳回恢复/委托、超时 sweep fail-closed、通知偏好/订阅跨刷新 + 全局退出联动），并在 `frontend/e2e/subsystems-smoke.spec.ts`、`round7-regressions.spec.ts` 中纳入第六宿主。
- 契约测试：`tests/test_frontend_api_contract.py`、`tests/test_frontend_dto_contract.py`（24 passed，0 预期红灯）。
- 实测数字与截图证据见 `docs/STAGE_A_ANTIGRAVITY_DELIVERY.md`。

## 11. 限制与未验收项

- 真实 PostgreSQL/Redis 六进程栈未在本机执行（本地为共享临时 SQLite + 独立 scheduler 进程）；外部通知 transport（邮件/IM/短信）未接入，投递失败显式 `failed/unconfigured`。
- 真实 AAM 签发线到 relying-party 的端到端联调（服务账号 token 消费）由 dsh D-88 侧覆盖，AAM 侧仅提供签发正确性测试（A-77 交付报告说明）。
- 既有 12 处手工审批流未迁移到工作流引擎（dsh 域，本轮范围外）。
- Secrets/PKI 版本化治理后端依赖 dsh `secrets_center`，列为跨线需求（见交付报告）。
- 工作流定义不自动 seed：首次使用前须由 admin 通过 UI「注册定义版本」或 `POST /api/v1/workflow/definitions` 注册 `itsm_*_review` / `itsm_*_retire`。
