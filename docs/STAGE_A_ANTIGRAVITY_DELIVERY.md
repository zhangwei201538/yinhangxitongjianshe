# 阶段 A 交付报告（反重力线：A-76 尾项 / A-77 / A-78 / A-79 / A-83 / A-84）

- 日期：2026-12-26
- 工作树：`E:\ops_control_center\worktrees\antigravity`，分支 `feat/standalone-antigravity`
- 开工基线：`main@b714b90882614a41137f5f7bd328fd2a3acd398e`；轮内先合并 dsh 的 `integration/rehearsal`（`ffae7c9`，D-88/D-89 后端与集成修复），合并后未再修改 dsh 名下文件（itsm/workflow/notification/master_data 后端、`tests/test_frontend_api_contract.py`、`tests/test_frontend_dto_contract.py`、deploy/compose/CI、`docs/SUBSYSTEMS_GATEWAY.md`）。
- 约束执行：未 push、未动 main、未部署、未操作真实 DB（本地六进程栈使用共享临时 SQLite + 独立 `backend.scheduler` 进程）；未提交 `frontend/coverage/`、`frontend/test-results/`；外层个人文件未触碰。

## 1. 提交清单（按时间序）

| 提交 | 任务卡 | 摘要 |
| --- | --- | --- |
| `ffae7c9` | 集成 | Merge `integration/rehearsal`（D-88/D-89 后端 + 集成修复） |
| `8f2df86` | A-76 | ITSM 第六宿主壳、`frontend/apps/itsm`、vite/build-all 入口、A-78/A-79 API 契约骨架与初始设计文档 |
| `24575f7` | A-77 | AAM v37 IGA：服务账号/轮换/吊销、JML、再认证、第三方访问治理后端 + `AamIgaTab` + `aamIga.ts` + `tests/test_aam_iga.py` |
| `06f0319` | A-76 尾项 | 六宿主切换器入口启用（`ITSM-HUB` → `itsm`）、六宿主 smoke/round7 回归纳入第六宿主 |
| `84dafdc` | A-78 | 统一工作流中心与通知中心组件、C3 API 拆分（`itsmPortal`/`workflowCenter`/`notificationCenter` 仅 `itsm_hub`）、`itsmWorkbench` 工具与单测 |
| `8624068` | A-79 | ITSM MVP 闭环：事件/问题/已知错误/知识/SLA/主数据工作台，`release-audit` 写面迁出 |
| `8b554da` | A-83 | `frontend/e2e/stage-a-itsm.spec.ts` 六宿主浏览器验收（7 用例）、ConfirmDialog testid、BaseModal token 补齐 |
| `9768064` | 覆盖率 | 新增 `stageAItsmApiCoverage` / `stageAItsmPanelCoverage` / `stageAWorkflowNotifyCoverage` 三套单测，恢复并超过 86.2% 基线 |
| `f453d70` | A-84 | `docs/FRONTEND_ROUTE_MAP.md`（六应用）、`docs/designs/bank-itsm-service-hub/{README,UI_DESIGN,APP_SWITCHER,ADR-001-stage-a-itsm-host}.md` |

## 2. 逐卡交付（file:line）

### A-76 / A-76 尾项：第六宿主壳与切换入口

- 宿主应用入口：`frontend/apps/itsm/{index.html,main.ts,App.vue,router.ts}`；`frontend/vite.config.ts` 与 `frontend/scripts/build-all.mjs` 增加 `itsm` 应用；`frontend/package.json` 增加构建脚本。
- 壳层视图：`frontend/src/views/subsystems/ItsmServiceHubView.vue:37`（9 个 `TABS`：总览/事件/变更/问题/知识/SLA/工作流/通知/主数据）、`:49` `normalizeTab`（`?tab=itsm` 兼容映射到 `changes`）、`:67` `setActiveTab` 同步 `router.replace`、`:78,109-122` 三路实时读数探针（`live`/`loading`/`unavailable`，失败 fail-closed 不伪造数字）。
- 切换器注册：`frontend/src/config/subsystems.ts:73-79`（`itsm` / `bank-itsm-service-hub` / `ITSM-HUB` / `VITE_ITSM_URL` 默认 `http://itsm.localhost:8186`）、`:94-95`（`ITSM-HUB` 与旧别名 `ITSM` 映射）；切换器组件 `frontend/src/components/shell/BankSubsystemSwitcher.vue:45,52-54`。
- 回归纳入：`frontend/e2e/subsystems-smoke.spec.ts`、`frontend/e2e/round7-regressions.spec.ts`、`frontend/tests/standaloneApps.spec.ts`、`frontend/tests/releaseNav.spec.ts`。

### A-77：AAM v37 IGA 与机器身份治理

- 迁移：`backend/core/migrations.py:834` `_m037_aam_iga_and_machine_identities`、`:979` 注册 v37（仅追加，未占用其他迁移号）。
- 模型与路由：`backend/aam_portal/models.py`；`backend/aam_portal/routes/iga.py:166`（overview）、`:203`（创建服务账号）、`:237/:261/:281`（两阶段轮换 start/confirm/cancel）、`:301`（吊销）、`:319/:343`（token/introspect）、`:374`（客户端 audience 更新）、`:409/:438/:466`（JML 创建/审批/应用）、`:498/:523/:554/:572`（再认证活动/决策/应用/逾期扫描）、`:588/:624/:656/:679`（第三方组织/访问/吊销/到期扫描）。
- 服务层：`backend/aam_portal/services/iga.py:112`（服务账号一次性密钥，不落可重放明文）、`:282`（吊销并推进 revocation epoch）、`:448`（audience 更新）、`:502/:558/:593`（JML SoD 与 leaver fail-closed）、`:773`（再认证降级/撤销决策）、`:945/:990/:1048/:1092`（第三方合同到期自动吊销会话/扫描）；`backend/aam_portal/services/mfa_sessions.py:26` 会话失效联动。
- 前端：`frontend/src/api/aamIga.ts:147`（全部 IGA 适配器）；`frontend/src/components/aam/AamIgaTab.vue:90`（加载与诚实未配置状态）、`:122/:202/:244/:262`（创建服务账号/JML/第三方组织/第三方访问）、`:330` 一次性密钥横幅、`:342` 403 明确无权限态；`frontend/src/views/subsystems/AamPortalView.vue:17,184` 接入 `iga` 页签。
- 测试：`tests/test_aam_iga.py:99,128,241,253,307,341`（RBAC/未配置 provider、audience 与两阶段轮换、客户端 audience、JML SoD/leaver fail-closed、再认证降级与应用、第三方到期自动吊销）；`frontend/tests/aamIgaTab.spec.ts:34,95`。
- 实测：`tests/test_aam_iga.py` **6 passed**（46.06s，1 warning）；`frontend/tests/aamIgaTab.spec.ts` 2 passed。

### A-78：统一工作流中心与通知中心（真实 API 契约）

- C3 模块归属：`frontend/src/api/itsm.ts` 保持六宿主共享只读；`itsmPortal.ts` / `workflowCenter.ts` / `notificationCenter.ts` 仅 `itsm_hub`；`aamIga.ts` 仅 `aam_portal`。
- 工作流 API 与中心：`frontend/src/api/workflowCenter.ts:140`（定义/实例/决策/委托，`unwrapItem` 兼容信封与裸对象）；`frontend/src/components/itsm/WorkflowCenterPanel.vue:219` `runDecision`（先校验 active 节点与驳回必填意见，自审 403/重复决策 409 原样呈现并回拉服务器真实状态）、`:279` `submitStart`（context JSON 校验）、`:339` `submitDelegate`（实例级/全局委托）、`:413` `submitRegister`（角色白名单 `operator/admin/sys_admin`、正整数 `due_minutes`）、`:81-102,631` 超时/`outcome=unknown`/取消/驳回 fail-closed 提示并隐藏审批按钮。
- 通知中心 API 与中心：`frontend/src/api/notificationCenter.ts:139` `redactSensitiveText`、`:149` `notificationCenterApi`；`frontend/src/components/itsm/NotificationCenterPanel.vue:88` 偏好保存、`:136` 订阅创建（渠道/事件必填）、`:166/:180` 订阅启停/删除确认、`:210` 值班代理窗口校验、`:247/:261` 值班启停/移除、`:277` 投递尝试明细、`:289` 摘要周期运行。
- 公共工具：`frontend/src/utils/itsmWorkbench.ts:4` `itsmErrorText`（401/403/404/409/422/408/0/5xx fail-closed 文案，A-83 增加 404 分支）、`:23` `formatServerSeconds`（仅展示服务端秒数）、`:34` `sha256Hex`（纯 TS SHA-256，供事件证据摘要）。
- 测试：`frontend/tests/stageAWorkflowNotification.spec.ts`（8 用例：真实详情/时间线脱敏、决策 403→成功、空意见驳回与非法深链、超时提示、D-88 端点信封、偏好持久化、订阅与投递脱敏、redact 单测）。

### A-79：ITSM MVP 闭环工作台与写面迁出

- 事件：`frontend/src/components/itsm/IncidentPanel.vue:53` 登记事件（行动项逐行解析）、`:101` RCA/监管快报至少一项校验、`:136` 行动项关闭必填完成说明、`:160` 闭环关闭二次确认并呈现服务端门禁 409、`:182` 一键转问题深链。
- 问题：`frontend/src/components/itsm/ProblemWorkbench.vue:92` `loadAll`（403 禁止态/非法深链不静默回退）、`:156` `submitCreate`（可选事件关联自动计算 SHA-256 证据摘要）、`:203/:213` 相邻状态流转（`root_cause_known` 必填根因、`resolved` 必填解决摘要、二次确认、409 后重拉详情）、`:257/:262` 重开必填原因并展示审计计数/原因、`:306` 事件关联（64 位十六进制摘要校验）、`:354` 变更/执行引用（`execution_ref` 自动摘要）、`:391/:421` 改进项创建与 open→in_progress→completed 推进、`:440` 从问题生成 KnownError 草稿。
- 已知错误与知识：`frontend/src/components/itsm/KnowledgeWorkspace.vue:76` 提交审核（真实工作流引擎，定义缺失 409 fail-closed 原样呈现）、`:112` 退役（必填原因 + 二次确认）、`:162` 创建已知错误/知识草稿（知识正文必填）、`:71` 审核实例深链跳工作流中心；已发布只读快照不可编辑。
- SLA：`frontend/src/components/itsm/SlaPanel.vue:76` 服务端重算并展示 `new_escalations`、`:106` 暂停必填原因、`:126` 恢复二次确认、`:155` 启动计时（策略与正整数对象 ID 校验）、`:192` 业务日历创建（工作日/时段/时区）、`:231` 策略创建（`resolution_minutes >= response_minutes`）。
- 主数据：`frontend/src/components/itsm/MasterDataPanel.vue:127` 客户端编码/名称/外键预校验、`:143` `submitForm`（组织/供应商/服务目录创建与 PATCH 编辑/软停用，服务端 409/422 原文回显且不关闭弹窗）。
- 写面迁出：`frontend/src/views/subsystems/ReleaseAuditSubsystemView.vue:103` `itsmWorkbenchUrl`、`:266-280` 移除 ITSM 写页签并显示迁移说明与 `release-audit-itsm-link`（`${ITS}/?tab=changes`）；`frontend/src/api/itsmPortal.ts:405` 全部权威写接口（问题/已知错误/知识/改进项/SLA/事件/主数据），`:42` `createChangeRequest`（时间窗口 ISO 归一化、CAB 去重）、`:129` `decideChangeApprovalStage`、`:141` `recordChangeExecution`、`:150` `submitChangePostReview`、`:159` `createEmergencyExemption`（工单 ID 正整数校验）。
- 测试：`frontend/tests/stageAItsmWorkbench.spec.ts`（9 用例，覆盖问题流转/重开/变更引用 422、知识审核 fail-closed 与只读快照、SLA 未配置与暂停评估、主数据 409 重试、事件关闭 409 与转问题、release-audit 迁移链接）；`frontend/tests/itsmHubShell.spec.ts`。

### A-83：六宿主真实浏览器验收与弹窗可访问性

- 浏览器验收：`frontend/e2e/stage-a-itsm.spec.ts` 7 个用例：
  1. `:121` 六宿主切换器/9 页签/移动 390×844 无横向溢出/零 CSP 与 pageerror/`release-audit` 迁出链接（`:178-179`）；
  2. `:184` 变更写面真实流程 + 匿名 401、viewer 写 403（`/itsm/problems`、`/itsm/changes`、`/notifications/digests/run`）与 viewer 读 200（`:218-228`）+ `release-audit` 写路由 404/405（`:235`）；
  3. `:238` 事件→问题→流转→变更引用→重开审计（`pb-reopen-reason` 文本断言 `:307`）→刷新/深链与非法 ID 不静默回退；
  4. `:324` 主数据 CRUD 真实 409/422 回显、Escape 关闭、软停用 PATCH 跨刷新持久化；
  5. `:388` 工作流真实引擎：Knowledge 会签发布（`:475`）、自审 SoD 403（`:461-467`）、重复决策 409（`:488`）、Knowledge 退役、KnownError 或签驳回→draft→重提→发布（`:531,568,599`）、实例委托；
  6. `:620` 超时 sweep fail-closed：真实 scheduler 将逾期节点置 `timed_out`（`:656`），UI 显示 `wf-timeout-notice` 且无批准按钮（`:659-660`）；
  7. `:664` 通知偏好/订阅跨刷新持久化（`:676`）、摘要周期真实响应、全局退出联动。
- 辅助改造：`frontend/src/components/ConfirmDialog.vue:22,32` 增加 `confirm-dialog-cancel/ok`；7 个 ITSM 组件 `.itsm-panel`/`.itsm-form-stack` 显式声明 `--b-line/--b-ink/--b-muted`（BaseModal teleport 到 body 后不继承 `.bank-ops` 变量）；`ProblemWorkbench.vue:566` 增加 `data-testid="pb-detail-card" :data-problem-id`。
- 浏览器证据（关键截图已归档）：`docs/designs/bank-itsm-service-hub/evidence/itsm-overview-desktop.png`、`itsm-overview-mobile.png`、`problem-workbench-desktop.png`、`problem-workbench-mobile.png`（原始输出目录 `frontend/test-results/**` 不入库）。

### A-84：路由与设计文档更新

- `docs/FRONTEND_ROUTE_MAP.md`：标题更新为六子系统；`release-audit` 行标注 ITSM 写面迁出并链接 ITSM 宿主；新增 `itsm` 宿主行；新增 C3 模块→宿主映射表、release-audit 迁出清单、六应用入口说明。
- `docs/designs/bank-itsm-service-hub/README.md`：重写为实装版（架构 mermaid、9 页签路由映射、C3 模块映射、角色矩阵、状态机、DTO/接口清单、事件清单、迁出清单、威胁模型、验收证据、限制）。
- `docs/designs/bank-itsm-service-hub/UI_DESIGN.md`：壳层/9 页签、关键交互与 testid 状态、BaseModal a11y、错误/空态/权限语义、截图归档。
- `docs/designs/bank-itsm-service-hub/APP_SWITCHER.md`：六宿主注册表、`BankSubsystemSwitcher.vue` 行为、深链规范、路由同步与验收锚点。
- `docs/designs/bank-itsm-service-hub/ADR-001-stage-a-itsm-host.md`：背景、6 条决策（第六宿主、写面迁出、C3 拆分、真实引擎驱动、fail-closed、本地六进程栈）、后果与未覆盖项。

## 3. 实测门禁数字（本轮实跑）

| 门禁 | 命令 | 结果 |
| --- | --- | --- |
| TypeScript | `npm run type-check`（`vue-tsc --noEmit`） | 通过（0 error） |
| ESLint | `npm run lint`（`eslint . --max-warnings=0`） | 通过（0 warning/0 error） |
| Stylelint | `npm run lint:css` | 通过 |
| Prettier | `npx prettier --check src tests` | `All matched files use Prettier code style!` |
| Vitest + 覆盖率 | `npm run test:coverage` | **76 文件 / 398 用例全过**；statements **87.61%**、branches **72.39%**、functions **55.58%**、lines **87.61%**（阈值 80/80/65/38 未降；高于 86.2% 基线） |
| 六 dist 构建 | `node scripts/build-all.mjs` | **RC=0**，六应用全部 `✓ built`：aam 9.20s、dev-release 40.95s、release-audit 8.32s、infra 14.62s、obs 51.92s、itsm 9.21s |
| Playwright 全量（六进程栈） | `npx playwright test --config e2e/playwright.config.ts --reporter=line,json` | **62 passed / 0 failed / 0 skipped / 0 flaky**（2.8m，desktop 1440×900 + mobile 390×844 双项目，含 `stage-a-itsm.spec.ts`、`subsystems-smoke.spec.ts`、`round7-regressions.spec.ts`） |
| Playwright 结果校验 | `python backend/scripts/check_playwright_results.py <json>` | `{"errors": [], "playwright": {"failed": 0, "flaky": 0, "passed": 62, "skipped": 0}}`（RC=0） |
| ITSM 桌面专项 | `npx playwright test --project=desktop e2e/stage-a-itsm.spec.ts` | **7 passed**（2.4m） |
| 前后端契约 | `pytest tests/test_frontend_api_contract.py tests/test_frontend_dto_contract.py -q` | **24 passed**（86.02s） |
| A-77 后端 | `pytest tests/test_aam_iga.py -q` | **6 passed**（46.06s，1 warning） |

说明：覆盖率首轮因新增 ITSM 代码降至 84.06%，补测后恢复至 87.61%（`9768064`）；未降低 `vitest.config.ts` 阈值。

## 4. 真实请求/响应证据（浏览器与 API 直连）

- 匿名写 `POST /api/v1/itsm/problems` → **401**；viewer token 写 `/itsm/problems`、`/itsm/changes`、`/notifications/digests/run` → **403**；viewer `GET /api/v1/itsm/problems` → **200**（`stage-a-itsm.spec.ts:218-228`）。
- `release-audit` 宿主 `POST /api/v1/itsm/changes`（ops 有效 token）→ **404/405**（写路由已移除，`stage-a-itsm.spec.ts:235`）。
- 主数据重复编码创建 → 服务端 409/422 原文回显在 `md-form-error`，弹窗保持打开；Escape 关闭后错误消失（`stage-a-itsm.spec.ts:340-346`）。
- 工作流：Knowledge 会签真实引擎审批后 `wf-detail-status` 由「运行中」变「已通过」（`:475`）；发起人自审 → UI 呈现 `403`（`:461-467`）；重复决策 `POST /workflow/instances/{id}/stages/{stage}/decisions` → **409**（`:488`）；或签驳回后实例「已驳回」（`:568`），重提并审批后「已通过」（`:599`）。
- 超时：真实 scheduler sweep 将实例状态置 `timed_out`（`:656`），页面出现 `wf-timeout-notice` 且不再提供 `wf-approve-btn`（`:659-660`）。
- 通知偏好保存后 `nc-action-msg` 包含「持久化」，刷新后仍生效（`:676`）；投递/摘要失败原因中 `password=...`、`Bearer ...` 均显示为 `[REDACTED]`。

## 5. dist / chunk 变化（本轮六 dist 实测）

- `frontend/dist/itsm` 共 23 个 assets 文件；关键 chunk：
  - `index-7MP7O0ty.js` 31.72 kB（gzip 12.47 kB）、`index-C748xQ7l.css` 72.12 kB（gzip 14.95 kB）、`vendor-vue-CjGly7Pc.js` 114.92 kB（gzip 44.67 kB）；
  - 宿主壳 `ItsmServiceHubView-0zB0qhE8.js` 50.86 kB（gzip 17.78 kB）；
  - 懒加载页签：`ChangeRequestPanel-CHlSSe13.js` 48.32 kB（gzip 15.19）、`ProblemWorkbench-DigKEFCm.js` 27.29 kB（gzip 7.99）、`WorkflowCenterPanel-DSrHZUOc.js` 25.83 kB（gzip 8.58）、`NotificationCenterPanel-BGiIHt4v.js` 20.01 kB（gzip 6.39）、`SlaPanel-CLV-jg8l.js` 17.23 kB（gzip 5.46）、`KnowledgeWorkspace-r7sBZsej.js` 14.88 kB（gzip 4.71）、`MasterDataPanel-BEOpyCrW.js` 13.60 kB（gzip 4.05）、`IncidentPanel-DG1YlTqK.js` 11.70 kB（gzip 3.97）、`itsmWorkbench-CUEeHDCl.js` 2.51 kB、`notificationCenter-Xow7MmKI.js` 1.25 kB。
- 其余五应用入口 JS：aam 33.25 kB（gzip 12.93）、dev-release 33.35 kB（gzip 12.81）、release-audit 32.18 kB（gzip 12.55）、infra 32.19 kB（gzip 12.55）、obs 33.33 kB（gzip 12.79）；共享 CSS `index-C748xQ7l.css` 六应用一致（72.12 kB / gzip 14.95）。
- 构建注意：本机环境对批量删除有保护，重复构建前需先清理 `frontend/dist/<app>`，否则 vite `prepare-out-dir` 清理旧 `assets` 会被拦截；已用预清理 + 重建完成六应用验证。

## 6. 限制与未验收项

- 真实 PostgreSQL/Redis 六进程栈未执行（本地为共享临时 SQLite + 独立 `backend.scheduler` 进程），迁移 v37→v38→v39 升级链仅在临时 SQLite 与静态方言检查层面验证；不以 SQLite 结果冒充 PG 实测。
- 外部通知 transport（邮件/钉钉/企微/飞书/webhook/短信）未接入真实 provider；未配置时显式 `unconfigured`/`failed`，无真实外发验证。
- 真实 AAM 签发线到 relying-party 的服务账号 token 端到端联调未在本线执行（A-77 仅提供签发/轮换/吊销/内省的后端正确性测试与前端治理面测试；跨服务消费由 dsh D-88/D-89 侧覆盖）。
- 既有 12 处手工审批流未迁移到统一工作流引擎（dsh 域，阶段 A 范围外）。
- 工作流定义不自动 seed：`itsm_knowledge_review` / `itsm_knowledge_retire` / `itsm_known_error_review` / `itsm_known_error_retire` 首次使用前须由 admin 通过 UI「注册定义版本」或 `POST /api/v1/workflow/definitions` 注册；未注册时提交审核 409 fail-closed（e2e 已按真实行为验证）。
- `subsystems-smoke.spec.ts` 中「all five subsystem shells expose change-password entry」用例标题仍写 five（实际已覆盖六宿主，仅标题未改，dsh 域文件未触碰）。

## 7. 契约测试预期红灯清单

- **无**：`tests/test_frontend_api_contract.py` 与 `tests/test_frontend_dto_contract.py` 实测 **24 passed**，无预期红灯、无豁免新增。

## 8. 跨线需求清单（需其他线配合）

1. **Secrets/PKI 版本化治理后端**：AAM 服务账号密钥指纹/版本字段已预留（`secret_fingerprint`、`secret_version`、`pending_*`），真实 KMS/Vault 存储与轮换审计需 dsh `secrets_center` 提供版本化后端后对接。
2. **AAM 内建 JML 状态机迁移**：A-77 的 JML 目前由 AAM 侧表与路由承载（含 SoD 与 leaver fail-closed），后续若迁到统一工作流引擎需 dsh 提供 JML 专用工作流定义与回调契约。
3. **角色映射缺口**：本地六进程 runner 的 `ROLE_MAP` 仅覆盖 `admin/operator/viewer`；`support`、`auditor`、`sec_admin` 等角色在本地栈需映射或单独用户池，生产 AAM 角色需与 dsh 统一角色字典对齐。
4. **工作流定义自动 seed/初始化策略**：当前要求 admin 手动注册；若要在部署阶段自动初始化 `itsm_*` 定义，需 dsh 提供幂等 seed 或迁移内建定义方案。
5. **A-77 服务账号 token 端到端消费**：需 dsh D-88 侧以真实服务账号 token 调用 relying-party（含 audience、revocation epoch 校验）完成跨服务联调验收。
6. **真实 PG/Redis 与外部 transport 联调**：需平台/基础设施线提供可达的 PostgreSQL/Redis 与通知网关沙箱，替代本轮 SQLite + 假 provider 边界。
