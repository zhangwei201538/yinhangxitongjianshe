# 六宿主应用切换与深链说明（A-76 / A-83）

- 日期：2026-12-26
- 代码入口：`frontend/src/config/subsystems.ts`、`frontend/src/components/BankSubsystemShell.vue`、`frontend/src/components/shell/BankSubsystemSwitcher.vue`、`frontend/src/components/shell/BankUserMenu.vue`、`frontend/src/api/itsm.ts`

## 1. 六宿主注册表

`frontend/src/config/subsystems.ts:73-79` 注册第六宿主：

| 字段 | 值 |
| --- | --- |
| `key` | `itsm`（`SubsystemKey` 联合类型第 6 项，`:1`） |
| `clientId` | `bank-itsm-service-hub` |
| `name` | `ITSM 服务管理中心` |
| `code` | `ITSM-HUB` |
| `envVar` | `VITE_ITSM_URL` |
| `defaultUrl` | `http://itsm.localhost:8186`（本地六进程栈；生产 `itsm.<domain>`） |

`CODE_TO_KEY` 同步接受 `ITSM-HUB` 与 `ITSM`（`:94-95`）。`getSubsystemUrl('itsm', '/?tab=changes')` 用于跨宿主深链（如 release-audit 迁移入口、inbox 待办跳转）。

## 2. 切换器行为

- 顶栏 `subsystem-switcher-btn` 打开菜单 `subsystem-switcher-menu`，渲染 6 个 `<a>` 链接（e2e `subsystems-smoke.spec.ts` 用例 6 与 `stage-a-itsm.spec.ts` 用例 1 断言 `hrefs.length === 6`）。
- 切换时保留 `app`/`env` 上下文查询参数（`appContext.restoreContextFromQuery`），当前宿主项不重复导航；活跃 SSH 会话时经 `confirmLeaveIfActiveSsh` 二次确认。
- 单点登录：任一业务宿主登录后，其余宿主经 AAM SSO 免密进入（`subsystems-smoke.spec.ts` 用例 2 覆盖 `devRelease → releaseAudit → infraOps → itsm` 无密码框）；全局退出经 AAM `/oauth/logout` 后所有宿主会话失效（用例 3 + `stage-a-itsm.spec.ts` 用例 7）。
- 匿名访问任一业务宿主（含 `itsm`）跳转 AAM 登录并在登录后返回原深链（`waitForLoginRedirect`，用例 1）。

## 3. 深链规范

| 场景 | 规范深链 | 说明 |
| --- | --- | --- |
| 变更审批待办（inbox `change_approval`） | `${itsm}/?tab=changes&change=<cr_id 或 cr_number>` | `itsm.ts` `canonicalizeInboxTargetPath` 把旧 `tab=itsm` 规范到 `tab=changes`；`mapBackendInboxItem` 强制 `subsystem:'itsm'` |
| release-audit 旧 ITSM 入口 | `${itsm}/?tab=changes` | `ReleaseAuditSubsystemView.vue:266-283` 迁移说明 + 链接 `release-audit-itsm-link` |
| 问题工作台 | `${itsm}/?tab=problems&problem=<id>` | 非法/不存在 ID 显示 `pb-detail-error`，不回退第一条 |
| 工作流实例时间线 | `${itsm}/?tab=workflow&instance=<id>` | 非法 ID 显示 `wf-detail-error` |
| 事件转问题 | `${itsm}/?tab=problems&incidentRef=<MIR-...>` | `IncidentPanel.vue:182` `router.push`，问题创建 modal 自动预填来源事件引用并自动生成 SHA-256 证据摘要 |
| 知识/已知错误实例跳转 | `${itsm}/?tab=workflow&instance=<id>` | `KnowledgeWorkspace.vue:73` |

## 4. 路由同步与兼容

- `ItsmServiceHubView.vue:49-76`：`?tab=` 为唯一真源，点击页签 `router.replace` 保留其余 query（如 `problem`、`instance`）；未知 tab 回落 `overview`；旧 `tab=itsm` 映射到 `changes`。
- 六应用入口均为 `frontend/apps/<app>/{App.vue,index.html,main.ts,router.ts}` 独立引导；`vite.config.ts` `VALID_APPS`、`scripts/build-all.mjs` APPS、`package.json` `build:itsm` 已注册 `itsm`，产物输出 `frontend/dist/itsm/`。

## 5. 验收锚点

- 单元：`frontend/tests/releaseNav.spec.ts`（键与 clientId 恰为 6）、`frontend/tests/standaloneApps.spec.ts`（默认 URL 6 条并挂载 ItsmApp/router）、`frontend/tests/itsmHubShell.spec.ts`、`frontend/tests/unifiedWorkspace.spec.ts`、`frontend/tests/inboxDeepLinksA73.spec.ts`。
- 浏览器：`frontend/e2e/subsystems-smoke.spec.ts`（匿名跳转 / SSO 免密 / 全局退出 / 切换器 6 链接 / 双人复核 deep link）、`frontend/e2e/stage-a-itsm.spec.ts` 用例 1（切换器 + 9 tab + 移动无溢出 + CSP + release-audit 迁移）、`frontend/e2e/round7-regressions.spec.ts`（六 dist 校验）。
