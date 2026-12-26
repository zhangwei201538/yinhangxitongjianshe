# ADR-001：阶段 A 引入 ITSM 第六宿主并把 ITSM 权威写面迁出 release-audit

- 日期：2026-12-26
- 状态：已采纳（已实装并验收）
- 相关任务：A-76 / A-78 / A-79 / A-83 / A-84；共享契约 `docs/designs/TASK_ANTIGRAVITY_STAGEA_EXPANSION.md` C1–C5
- 相关文档：`docs/STAGE_A_ARCHITECTURE.md`、`docs/STAGE_A_DELIVERY.md`（dsh D-88/D-89 交付）、`docs/STAGE_A_ANTIGRAVITY_DELIVERY.md`

## 背景

Round-7 结束时平台为五宿主（AAM / dev-release / release-audit / infra / obs），ITSM 变更与事件权威写面 UI 只存在于 release-audit 应用，`frontend/src/api/itsm.ts` 映射全部五宿主。阶段 A 新增第六宿主 `bank-itsm-service-hub`（`backend/itsm_hub/main.py`，本地 `http://itsm.localhost:8186`）承载 ITSM 权威写面、Problem/KnownError/Knowledge/SLA/Improvement MVP、统一工作流引擎、领域事件 outbox、通知中心与主数据登记表。前端需要在不复制平行页面的前提下迁移写面、启用第六宿主切换入口并完成真实浏览器验收。

## 决策

1. **第六宿主复用既有壳与共享装配**：`frontend/apps/itsm` 仅 4 文件包（`App.vue`/`main.ts`/`router.ts`/`index.html`），复用 `BankSubsystemShell`、`appBootstrap.mountSubsystemApp`、`installBusinessSsoGuard`、`BaseModal`、`ConfirmDialog`、`ToastStack`，不分叉第三套壳。
2. **C3 API 模块拆分**：`itsm.ts` 保持共享只读 + 个人收件箱回执（六宿主）；新增 `itsmPortal.ts`、`workflowCenter.ts`、`notificationCenter.ts` 仅归属 `itsm_hub`；`aamIga.ts` 仅归属 `aam_portal`。13 个变更写函数从 `itsm.ts` 拆到 `itsmPortal.ts`，既有组件只改导入来源不复制实现。
3. **权威写面迁移而非平行页面**：`ChangeRequestPanel.vue` 及子组件原样迁入 `itsm` 宿主的 `?tab=changes`；`IncidentPanel.vue` 承接事件写面；`ReleaseAuditSubsystemView.vue` 移除 ITSM 写页签并保留 `/?tab=itsm` 迁移说明与跳转链接；后端 release-audit 仅挂只读 `readonly_mount`（写方法 405）。
4. **工作流/通知中心只展示真实服务器状态**：决策/委托/注册定义全部走 `/api/v1/workflow/*`；409/403 后重新拉取实例真实状态；超时与 `outcome=unknown` 渲染 fail-closed banner 并隐藏审批按钮；通知中心对摘要/失败原因/时间线 payload 使用 `redactSensitiveText` 脱敏。
5. **契约与状态机固定**：Problem 相邻状态机 + 重开必填原因与审计；KnownError/Knowledge 发布与退役经真实工作流 + outbox 消费；深链非法/不存在 ID 显示明确错误不回退第一条。
6. **切换入口门禁**：在 dsh D-88/D-89 未合入前不暴露 `itsm` 切换入口；合入 `integration/rehearsal` 后由提交 `06f0319` 启用 `subsystems.ts` 第 6 项、六宿主测试与 e2e fixtures 更新。

## 后果

- **正面**：六宿主统一 SSO/切换/退出语义；ITSM 写面与发布合规域解耦；工作流、通知、主数据与 ITSM MVP 由同一真实后端驱动并具备可审计的 outbox 终态；契约测试（API + DTO，24 passed）在合并树全绿。
- **代价/约束**：`release-audit` 的 ITSM 写路由计划内移除需在契约测试允许清单中带到期纪律登记（由 dsh 维护）；工作流定义不自动 seed，部署后需 admin 注册 `itsm_knowledge_review`、`itsm_knowledge_retire`、`itsm_known_error_review`、`itsm_known_error_retire` 后才可提交审核；Teleport 弹窗需在表单容器显式声明 bank token。
- **未覆盖**：真实 PostgreSQL/Redis 六进程栈、真实外部通知 transport、服务账号 token 端到端消费联调（dsh 侧覆盖）、Secrets/PKI 版本化治理后端（跨线需求）、既有 12 处手工审批流迁移（dsh 域，本轮范围外）。
