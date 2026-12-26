# ITSM 服务管理中心前端 UI 设计说明（A-76 / A-78 / A-79 / A-83）

- 日期：2026-12-26
- 适用范围：`frontend/apps/itsm` + `frontend/src/components/itsm/**` + `frontend/src/views/subsystems/ItsmServiceHubView.vue`
- 视觉基线：沿用 `docs/UI_DESIGN_V3.md`（Bank Ledger Pro v3.0 浅色默认 + 值班深色）与 `frontend/src/styles/bank-ops.css`（`.bank-ops` 作用域 token），不引入第二套视觉语言。

## 1. 壳层与信息架构

- 复用 `BankSubsystemShell.vue`（与 AAM / dev-release / release-audit 同一壳），不新建第三套壳：顶栏 9 页签（`ItsmServiceHubView.vue:37`）、右上角子系统切换器、用户菜单（改密 / 退出）、统一待办抽屉、全局搜索。
- 顶栏页签：`服务台总览`、`事件管理`、`变更与豁免`、`问题管理`、`已知错误与知识`、`SLA 日历`、`工作流中心`、`通知中心`、`主数据`。
- 左侧快捷工作域：变更与封板豁免（CHG）、问题管理（PRB）、统一工作流中心（WF）、通知中心（NTF），meta 行显示服务端读数（不可用时显示「实时读数不可用」）。
- 总览页：实时健康徽标 `itsm-live-health`（`live` / `unavailable` / 探测中）+ 问题/变更/工作流实例计数 + 6 张入口卡（`overview-jump-*`），全部数据来自真实 API，无静态假数据。
- 移动 390×844：`BankSubsystemShell` 响应式折叠 + 表格 `.bank-table-wrap` 横向滚动，`assertNoHorizontalOverflow` 在 e2e 用例 1 中对每个页签断言无横向溢出。

## 2. 页面与状态设计

| 页面 | 关键交互 | 明确状态（空/无权限/错误/未配置） |
| --- | --- | --- |
| 事件管理 `IncidentPanel.vue` | 登记事件（标题/级别/摘要/影响/根因/监管快报/行动项）、展开处置、RCA/监管快报更新、行动项关闭（必填完成说明）、闭环关闭报告（409 门禁展示）、转问题深链 | `inc-empty`、`inc-load-error`、`inc-action-error`、`inc-create-error` |
| 变更与豁免 `ChangeRequestPanel.vue` | 复用既有 `ChangeRequestCreateForm.vue` / `ChangeRequestDetail.vue` / `ChangeWorkflowExtras.vue` / `ChangeCalendarView.vue` / `DualControlModal.vue` / `MobileActionBar.vue`；写函数改由 `@/api/itsmPortal` 提供 | `cr-form-error`、`cr-action-error`、`cr-deeplink-error`、`cr-fallback-banner` |
| 问题管理 `ProblemWorkbench.vue` | 列表 + 详情、状态机流转条（当前步骤高亮 `is-current`）、流转 modal（`root_cause_known` 必填根因、`resolved` 必填复盘摘要）、重开 modal（必填原因 + 审计计数/原因）、关联事件 modal（自动 SHA-256 证据摘要）、变更引用 modal（`datalist` 来自真实变更单）、改进项 CRUD/推进、生成 KnownError 草稿、`?problem=` 深链 | `pb-empty`、`pb-forbidden`、`pb-load-error`、`pb-detail-error`（非法/不存在 ID 不静默回退）、`pb-action-error` |
| 已知错误与知识 `KnowledgeWorkspace.vue` | KnownError / Knowledge 双 tab、新建草稿、提交审核（真实工作流）、申请退役（必填原因）、发布态只读快照、实例深链跳转工作流中心 | `kw-published-readonly`、`kw-action-error`、`kw-create-error`、`kw-retire-error`、`kw-load-error` |
| SLA 日历 `SlaPanel.vue` | Tracker 表、未配置 banner、启动/暂停（必填原因）/恢复/评估、新建日历/策略；剩余时间使用服务端计算秒数经 `formatServerSeconds` 格式化 | `sla-unconfigured-banner`、`sla-load-error`、`sla-pause-error`、`sla-start-error`、`sla-action-error` |
| 工作流中心 `WorkflowCenterPanel.vue` | 实例表 + 状态筛选、详情节点卡（会签 all / 或签 any、`decided/required`、`due_at`、升级）、服务器决策（approve / reject；驳回必填意见；409/403 后重新同步真实状态）、时间线（决策 + 引擎事件，payload 脱敏）、超时/`outcome=unknown` banner、定义版本表、委托表、发起实例/委托/注册定义 3 个 BaseModal | `wf-empty`、`wf-forbidden`、`wf-load-error`、`wf-detail-error`、`wf-action-error`、`wf-timeout-notice` |
| 通知中心 `NotificationCenterPanel.vue` | 4 子 tab：偏好与免打扰 / 事件订阅 / 值班代理 / 投递与摘要；偏好保存、订阅创建/启停、值班代理 CRUD（admin）、摘要与投递记录、失败原因脱敏展示、admin 可立即执行摘要周期 | `nc-error`、`nc-action-msg`、`nc-sub-error`、`nc-oncall-error`；投递/摘要区域明示「敏感字段（口令/密钥/Token）默认脱敏」 |
| 主数据 `MasterDataPanel.vue` | 组织 / 供应商 / 服务目录三 tab CRUD；新建/编辑 modal（编辑时 code 不可变、PATCH 软停用 `status=inactive`）；服务目录依赖组织/供应商下拉；422/409 服务端错误原文展示 | `md-load-error`、`md-form-error`、`md-action-msg`；缺组织/供应商时显示前置依赖提示 |

## 3. 弹窗与可访问性（A-83）

- 所有新 modal 复用 `BaseModal.vue`：打开时焦点落入首个可聚焦元素（ConfirmDialog 优先聚焦取消按钮 `[data-confirm-cancel]`）、Tab 焦点圈定、Escape 仅关闭栈顶弹窗、关闭后焦点恢复、body 滚动锁按栈计数。
- `ConfirmDialog.vue` 增加稳定测试锚点 `confirm-dialog-cancel` / `confirm-dialog-ok`，所有写动作经 `ui.confirmDialog` 二次确认（含危险色 danger 变体）。
- 表单控件均带 `<label>` 或 `aria-label`；错误信息 `role="alert"`；成功消息 `role="status"`；表格容器可横向滚动；交互控件满足键盘操作。
- Teleport 到 `body` 的弹窗内容不再继承 `.bank-ops` 作用域 CSS 变量，因此在各 ITSM 组件的 `.itsm-form-stack`（弹窗表单容器）与 `.itsm-panel` 上显式声明 `--b-line/--b-ink/--b-muted`，保证 `.bank-input`/`.bank-select`/`.bank-textarea` 在浅/深主题下样式一致。

## 4. 错误、空态与权限语义

- 统一错误文案：`frontend/src/utils/itsmWorkbench.ts:4` `itsmErrorText` 按 401/403/404/409/422/408/5xx/网络错误生成中文 fail-closed 提示，保留服务端 detail。
- 只读角色（`viewer` / `auditor`）：写按钮按 `auth.can('operator')` 隐藏，但服务端仍强制 403（前端隐藏不作为权限边界）；工作流只读角色显示「当前为只读角色，审批动作需 operator 及以上权限」。
- 空态诚实：默认安装零数据时各表格显示明确空态文案，不填充演示假数据；`OPS_SEED_DEMO=true` 时仅后端 seed 可识别 `[DEMO]` 行。

## 5. 截图与验收

- 浏览器验收脚本：`frontend/e2e/stage-a-itsm.spec.ts`（desktop 1440×900 与 mobile 390×844 双项目）。
- 截图由 Playwright 输出到 `frontend/test-results/**`（不入库）；关键截图已归档到 `docs/designs/bank-itsm-service-hub/evidence/`：`itsm-overview-desktop.png`、`itsm-overview-mobile.png`、`problem-workbench-desktop.png`、`problem-workbench-mobile.png`。实测数字（通过/失败/跳过）见 `docs/STAGE_A_ANTIGRAVITY_DELIVERY.md`。
