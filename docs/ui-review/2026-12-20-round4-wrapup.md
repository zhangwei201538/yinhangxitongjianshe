# 四轮收尾 UI/UX 与工程质量验收记录（2026-12-20）

## 1. 范围

覆盖任务卡 **A-38..A-42**：
- A-38：`backend/aam_portal/router.py` 与 `service.py` 拆层重构（保持 100% 路由与导出兼容）。
- A-39：`frontend/src/api/bankPlatform.ts` 模块化及 6 个 >700 行视图/组件拆分。
- A-40：活跃 SSH 离页保护、敏感字段过滤型本地草稿防丢（`useFormDraft.ts`）、移动端（`375×812` / `<768px`）精修。
- A-41：五子系统 Playwright E2E 扩充（新增用例 14..16，覆盖审计员专域、多标签切换保护、草稿持久化与 `375×812` 四大面板零横向溢出）。
- A-42：前后端全量门禁、安全模式扫描与 5 套 `frontend/dist/*` 产物最终构建。

## 2. 移动端（`<768px` / `375×812`）检查结论

| 视图/组件 | 关键适配措施 | 横向溢出检查 |
| --- | --- | --- |
| `ServicePortalView.vue` | `.portal-two-col` 改为 `minmax(min(100%, 280px), 1fr)`；草稿提示条 `flex-wrap` | 已加容器约束 `overflow-x: hidden` |
| `DrBcmPanel.vue` | `.bcm-table-wrap` 表格独立横向滚动；`.bcm-step-main` 增加 `min-width: 0; overflow-wrap: anywhere` | 表格可横向滚动、页面无溢出 |
| `ComplianceAuditWorkbench.vue` | `.audit-grid` 改为 `minmax(min(100%, 300px), 1fr)`；面板 `min-width: 0; overflow-x: auto`；列表项 `flex-wrap` | 已加容器约束 |
| `FinOpsDashboardPanel.vue` | `.finops-grid` 改为 `minmax(min(100%, 240px), 1fr)`；面板 `min-width: 0; overflow-x: auto` | 已加容器约束 |
| `ShiftHandoverPanel.vue` | `.ho-grid` 改为 `minmax(min(100%, 280px), 1fr)`；面板 `min-width: 0`；草稿提示条 `flex-wrap` | 已加容器约束 |
| `SshView.vue` | 根节点增加 `max-w-full overflow-x-hidden`；双列均保留 `min-w-0` | 已加容器约束 |

## 3. E2E 验收用例清单（`frontend/e2e/subsystems-smoke.spec.ts`）

- 用例 1..10：SSO 跳转/免密切换/单点登出、viewer 只读拦截、桌面与移动无溢出、App Switcher 上下文透传、`Ctrl+K`、双人复核弹窗、统一待办未读持久化。
- 用例 11 & 14：三权分立角色隔离（`viewer` 隐藏并拦截审计专域；`auditor` 可正常进入录像回放与一键哈希链核验）。
- 用例 12 & 15：Web SSH 多标签切换不中断原会话，生产节点触发双人复核。
- 用例 13：`portal` / `dr-bcm` / `handover` / `finops` 在 `1280×800` 与 `375×812` 均无横向溢出。
- 用例 16：表单草稿在页面刷新后自动恢复，且支持一键清空。
