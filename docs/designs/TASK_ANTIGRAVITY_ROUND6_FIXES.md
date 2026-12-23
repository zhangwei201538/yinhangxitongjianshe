# 六轮修复任务书 — 反重力（A-50..A-56）

- 日期：2026-12-23
- 所属分支：`feat/standalone-antigravity`；工作区：`E:\ops_control_center\worktrees\antigravity`
- 起点：先 `git merge main`（main @ `d88c627`，含五轮交付与集成修复），确认 worktree 干净后开工
- 背景：2026-12-23 项目静态审查（功能可触发缺陷 / 前后端契约 / 五子系统可达性 / 前端构建产物 / 文档）确认的 7 项，分配反重力。dsh 侧对应任务书 `TASK_DSH_ROUND6_FIXES.md`（D-60..D-65）。
- **合并顺序：先反重力、后 dsh**（dsh D-63 的契约白名单清零依赖本侧 A-53 删除死 API helper）。

## 本轮明确不派发（避免范围漂移，双方都不要顺手做）

i18n、a11y 深化、通知摘要 digest、新业务页面、git tag/推送、生产部署、LICENSE 文件、`frontend/dist` 在 main 工作区的重建（属编排侧合并后动作）、根目录旧文件/旧 worktree 清理、本地 `.env` 重新生成——均不在任何一方任务内。

## 共享契约（与 dsh 任务书一字不差；需调整时在交付报告提出，不得单方改动）

### C1 应用权限撤销（dsh D-62 ↔ 反重力 A-50 / A-51）

- **审核方回收**（既有接口，不变）：`POST /api/v1/permissions/grants/{grant_id}/revoke`，请求体 `{"reason": "<非空，1..1000 字符>"}` → `200 {"revoked": true, "id", "revoked_by"}`。后端 `GrantRevokeBody.reason` 必填（`backend/api/permissions.py:232-233`），空体/空串返回 422。
- **本人自助撤销**（dsh D-62 新增）：`POST /api/v1/permissions/my/{perm_id}/revoke`，请求体可选 `{"reason": "..."}`（可空，≤500）→ `200 {"revoked": true, "id"}`。
  - 仅 `grant.user_id == 当前用户` 的本人授权可撤销；非本人或不存在统一 `404`（不泄露存在性）；已撤销（`is_active=false`）→ `409`；已过期但未撤销允许正常撤销（置 `is_active=false`）。
  - 写审计：module=`PERMISSION`，action=`self_revoke_permission`，detail 含 `grant_id` 与 reason（无则 `-`）。
  - 挂载于所有挂载 `permissions.router` 的宿主（AAM/dev/audit/obs，`infra_ops` 不挂）。
- 前端 helper：`revokePermissionGrant(grantId: number, payload: { reason: string })`（改签名）；新增 `revokeMyPermission(permId: number, payload?: { reason?: string })`；删除旧 `revokePermission`（`DELETE /permissions/{permId}` 后端不存在）。

### C2 自助修改密码（dsh D-61 ↔ 反重力 A-52）

- 新增统一端点（dsh D-61）：`POST /api/v1/auth/change-password`（`auth.router`，五宿主均已挂载），请求体 `{"old_password": "...", "new_password": "..."}` → `200 {"status": "ok"}`；错误原密码/新口令不合策略 → `400` + 中文 `detail`；成功写 `AUTH/CHANGE_PASSWORD` 审计并使该用户所有会话失效（复用 `users.me/change-password` 同一业务实现，不弱化策略）。
- 既有 `POST /api/v1/users/me/change-password` 保留不动（向后兼容与既有测试依赖）。
- 前端 `ChangePasswordModal.vue` 改调 `/auth/change-password`，请求/响应字段不变；强制改密（LoginView）流程不回退。

### C3 死 API helper 清理（dsh D-63 ↔ 反重力 A-53）

- 反重力删除这些 **生产零调用** 的 helper：`revokePermission`（`frontend/src/api/platform/apps.ts:287-289`）、`listMentionCandidates`（`frontend/src/api/platform/collab.ts:53-55`）、`rollbackWikiVersion`（`frontend/src/api/platform/wiki.ts:91-93`）、`uploadWikiAttachment`（`frontend/src/api/platform/wiki.ts:104-111`），以及整个零消费者的 `frontend/src/api/platform/wiki.ts`（11 个导出全仓 0 个 `*.vue` 调用；仅 `collab.ts:3` 以 `import type` 引用 `WikiPageItem`，删除前将该类型迁移到 `platform/common.ts` 或保留纯类型导出）。
- 同步更新 `frontend/tests/apiContract.spec.ts` 的 `BANK_PLATFORM_API_CONTRACT`（移除对应 key，保持“每个导出函数恰有一项”），并从 `frontend/src/api/bankPlatform.ts` barrel 移除 `platform/wiki` 的 `export *`。
- 反重力完成后，dsh D-63 删除 `tests/test_frontend_api_contract.py` 的全部 4 条 `GAP_WHITELIST`（`:1274-1335`）并断言白名单外零漂移。

## 任务卡（按优先级顺序执行）

### A-50（P0）「回收授权」原因必填修复（UI 100% 422 缺陷）

**现状问题**：`GovernanceView.vue:465-473` 的「回收授权」按钮 → `handleRevokeActiveGrant`（`:187-203`）→ `revokePermissionGrant(perm.id)`（`frontend/src/api/platform/apps.ts:283-285`）固定发送 `{}`。后端 `GrantRevokeBody.reason` 必填 `min_length=1`（`backend/api/permissions.py:232-233,665-680`），空体必 422（既有后端回归 `tests/test_app_ownership_hardening.py:212-213` 明确断言 `json={}`→422）。`frontend/tests/apiContract.spec.ts:34` 只校路径不校请求体，所以没拦住。

**目标**：
- [ ] `revokePermissionGrant(grantId: number, payload: { reason: string })`：发出 `POST /permissions/grants/${grantId}/revoke`，body `{reason: payload.reason.trim()}`；更新 `apiContract.spec.ts` 契约条目并补一个“调用时带非空 reason”的断言（组件测试断言 spy 入参亦可）。
- [ ] `GovernanceView.vue` 点击「回收授权」先弹出原因输入（基于既有 `BaseModal` / 现有确认弹层模式；零 `v-html`、无静态内联 style、可访问性达标），空/纯空白原因禁用确认；成功刷新列表并 toast；422/403/409 的 `detail` 原样可读提示，不误报成功。
- [ ] 回归 vitest：填写原因→调用 `revokePermissionGrant(id,{reason})` 且列表刷新；空原因不调用；模拟 422 失败显示错误且按钮恢复可用。
- [ ] 核对 `revokePermissionGrant(` 全部调用点仅剩 GovernanceView（当前仅 `:191`）。

**验收**：vitest/type-check/lint 全绿；实测（或组件测试）确认请求体含非空 `reason`。

---

### A-51（P0）应用权限「申请」入口落地 + 我的授权自助撤销 + DTO 对齐

**现状问题**：
- 五子系统构建下普通用户没有提交应用级权限申请的 UI。`createPermissionRequest` 全仓唯一调用点是 `PermissionRequestModal.vue:163`，而该弹窗只被不可达的 `AppLayout.vue:669` 挂载（五套 `apps/*/router.ts` 均无法到达 AppLayout）。
- AAM 门户「权限审批与授权」tab 只挂了 `GovernanceView :allowed-tabs="['permissions', 'my-grants']"`（`AamPortalView.vue:227-228`）；GovernanceView 只有审批与只读「我的授权」，普通用户进 permissions tab 只会看到 403 提示（`GovernanceView.vue:140`）。后端 `POST /api/v1/permissions/requests` 与 `GET /api/v1/apps?scope=all`（注释明确“fills the permission-request dialog”，`backend/api/apps_parts/common.py:138-140`）已就绪可用。
- `PermissionRequestModal.vue:135` 撤销「我的授权」调用 `revokePermission` → `DELETE /permissions/{permId}`，后端无此路由（白名单 `tests/test_frontend_api_contract.py:1275-1287` 有登记）。
- 类型漂移：`listAllApps()` 声明返回 `BankApplicationBasic`（`apps.ts:5-15` 含 `owner_user_id/owner_username/dev_owner…`），而后端 `scope=all` 走 `_serialize_app_basic`（`backend/api/apps_parts/common.py:135-148`）只返回 `id/code/name/department/tier/status`，且故意不含负责人字段（`tests/test_app_ownership_hardening.py:346-360` 守护）。

**目标**：
- [ ] 让所有已登录用户在 AAM 门户可达「申请应用权限」：在 `AamPortalView.vue` 的权限 tab 或 `GovernanceView` 顶部动作区提供「申请权限」按钮，点击打开 `PermissionRequestModal`（`initialTab="apply"`）；提交后 `@submitted` 刷新。非审批人进入 `permissions` tab 时给出清晰说明与申请入口（不是只抛 403 文案）；审批区仅 admin/应用负责人可见/可用。
- [ ] 「我的授权」撤销改调 `revokeMyPermission`（契约 C1；`POST /permissions/my/{perm_id}/revoke`）：`PermissionRequestModal` 的 grants 页签与/或 `GovernanceView` 的 my-grants 页签接入（不要留两套会互相打架的撤销入口）；带可选原因；处理 404/409/网络错误。
- [ ] 新增 `AppBasicItem`（`id/code/name/department/tier/status`），`listAllApps(): Promise<AppBasicItem[]>`；`PermissionRequestModal` 与相关测试 mock 改为该类型；运行时行为不变。
- [ ] 回归 vitest：普通用户可打开申请弹窗、选应用/角色/环境/理由并成功提交（断言 `createPermissionRequest` payload 完整）；scope=all 列表不依赖 owner 字段即可渲染；自助撤销调用新端点；接口 404/403 诚实报错、无伪成功。

**验收**：vitest/type-check 全绿；`PermissionRequestModal.vue` 从“仅测试引用”变为可达生产组件。

---

### A-52（P0）已登录状态「修改密码」入口恢复（五子系统壳）

**现状问题**：旧单页的「修改密码」菜单只在死代码 `AppLayout.vue`（`:30,507,675`）。当前壳的账号菜单只有 AAM 登录/退出：`components/shell/BankUserMenu.vue:47-66`、`components/BankOpsShell.vue:229-243`，用户登录后无法自助改密。且 `ChangePasswordModal.vue:44` 调用的 `/users/me/change-password` 仅 AAM 宿主挂载（`backend/aam_portal/main.py:191`；`release_audit_hub/main.py:97` 的 users 为只读 GET 镜像；dev/infra/obs 未挂 users.router），在业务子系统壳中会 404——dsh D-61 提供五宿主统一的 `POST /api/v1/auth/change-password`（契约 C2）。

**目标**：
- [ ] `ChangePasswordModal.vue` 改调 `POST /auth/change-password`，body/响应不变；`forcedPasswordChange.spec.ts` 与 LoginView 强制改密流程保持全绿（含 mock 路径同步）。
- [ ] `BankUserMenu.vue` 增加 `changePassword` emit 与菜单项（`data-testid="bank-menu-change-password"`，样式沿用 `bank-menu-item`）；`BankOpsShell.vue` 账号菜单增加同类按钮（如 `data-testid="bank-account-change-password"`）。
- [ ] `BankSubsystemShell.vue` 与 `BankOpsShell.vue` 挂载 `ChangePasswordModal`（受控 `v-if`）；`@saved` 后复用各自 shell 现有登出/转向登录流程清理本地会话与 appContext（不得跳转到不存在的路由；业务 app 无 `/login` 路由）。
- [ ] 回归 vitest：两种壳中菜单可见→点击打开弹窗；`saved` 触发会话清理；强制改密 LoginView 用例不回归。

**验收**：vitest/type-check/lint 全绿；AAM / dev-release / release-audit（BankSubsystemShell）与 infra / obs（BankOpsShell）五套前端均有修改密码入口。

---

### A-53（P1）前端死代码第二轮清理与 API 契约表对齐

**现状问题**：以 5 个 `apps/*/main.ts|App.vue|router.ts` 为根的 import 可达图扫描，`frontend/src` 219 个文件里仍有 7 个 **生产不可达、仅被测试引用**：`layouts/AppLayout.vue`（679 行，A-51/A-52 落地后不再需要）、`components/AuditChainStatusCard.vue`（62）、`components/ChangeFreezeBanner.vue`（30）、`components/DangerConfirmModal.vue`（139）、`components/shared/DataTable.vue`（51）、`utils/prefetch.ts`（76）、`components/PermissionRequestModal.vue`（505，A-51 后转正）。另有 `api/platform/wiki.ts` 整模块 0 消费者、`collab.ts:53` 的 `listMentionCandidates` 0 消费者、`apps.ts:287` 的 `revokePermission` 待删除（契约 C3）。Round 5 A-48 只清掉了 WikiView/CmdbView，这批被漏掉，且 6 个以上测试文件仍在测它们，造成“功能还在”的假象。

**目标**：
- [ ] 先用 import 图脚本/构建工具复核可达性并把前后证据（文件清单、行数、引用计数）写进交付报告；**只删确证不可达**的文件及其孤儿测试，有疑问列入报告「待议」清单。
- [ ] 候选：`AppLayout.vue`、`AuditChainStatusCard.vue`、`ChangeFreezeBanner.vue`、`DangerConfirmModal.vue`、`shared/DataTable.vue`、`utils/prefetch.ts`、`platform/wiki.ts`、`listMentionCandidates`、`revokePermission`（按契约 C3 迁移 `WikiPageItem` 类型、更新 barrel 与 `apiContract.spec.ts` 清单、移除不再成立的行）。
- [ ] 清理孤儿测试：`frontend/tests/layout-navigation.test.ts`（整文件 350 行，只测 AppLayout）、`frontend/tests/prefetch.spec.ts`（整文件 144 行）；从 `a4_a5_behaviors.spec.ts` 删除 AppLayout 用例（约 `:983-1078`）及其失用 import；`sharedComponents.spec.ts` 删 DataTable 用例；`dualControlAndDangerModals.spec.ts` 删 DangerConfirmModal 用例；`complianceComponents.spec.ts` 删 AuditChainStatusCard 与 ChangeFreezeBanner 用例（其余用例保留）。`a4_a5_behaviors.spec.ts:181` 的 PermissionRequestModal 用例因 A-51 转正要保留/更新。
- [ ] `docs/FRONTEND_ROUTE_MAP.md` 如有相关引用同步更正。
- [ ] 交付报告给：删除前后 `frontend/src` 文件数、行数、5 套 `dist` 体积变化；剩余 `frontend/tests` 数。

**验收**：vitest 全绿、type-check/build clean、5 dists 构建成功且体积不增。

---

### A-54（P1）Playwright E2E 扩充（Round 6 链路）

**目标**（在 `frontend/e2e/subsystems-smoke.spec.ts` 或同目录新增专题 spec）：
- [ ] 应用权限申请弹窗：普通用户（或 viewer 角色）能打开、选择应用/角色/环境/填写理由并提交，断言成功提示或「我的申请」出现记录（若依赖后端 demo 种子数据不可用，允许只覆盖到表单校验与打开弹窗，并在报告说明）。
- [ ] 「我的授权」自助撤销入口存在并可触发（至少断言按钮可见 / 调用新端点；不得改动共享 admin 口令以免影响其它用例）。
- [ ] 五子系统壳的用户菜单存在「修改密码」入口，点击打开 `ChangePasswordModal` 并可关闭（**不要实际提交修改共享 admin 密码**）。
- [ ] 维持既有 16 个用例 × desktop/mobile 两 project 全绿；报告 `npx playwright test --list` 的项目数。

**验收**：`npm run test:e2e -- --list` 项数 ≥ 既有 32 并新增用例；本机可跑（若本机环境无法起五进程，至少在 CI e2e-smoke 逻辑下可跑，并在报告注明实测范围）。

---

### A-55（P2）前端文档与验收记录更新

- [ ] 更新 `docs/FRONTEND_ROUTE_MAP.md`（权限申请入口归属 AAM、A-51/A-53 变更）、`docs/UI_DESIGN.md`（如版式/入口有变化）。
- [ ] 新增 `docs/ui-review/2026-12-23-round6.md`：本轮修复项、前后截图或组件证据、测试与 dist 体积实测数字。

---

### A-56（P2）全量门禁、五套 dist 重编与交付报告

- [ ] 在 `worktrees\antigravity\frontend` 跑通并贴**实测**结果：`npm.cmd run type-check`、`npm.cmd run lint`、`npm.cmd run lint:css`、`npm.cmd run format:check`、`npm.cmd run test:coverage`（阈值见 `vitest.config.ts`）、`npm.cmd run build`（5 dists）、`npm.cmd run test:e2e -- --list`。
- [ ] 若涉及 AAM 后端改动（本轮预期无）：`pytest tests/test_aam_*.py -q` 与 `ruff check backend/aam_portal tests/test_aam_*.py`。
- [ ] 交付总结列出：A-50..A-55 逐项完成证据（file:line）、新增/修改/删除文件清单、测试数量与 dist 体积对比、任何需与 dsh 联合确认的边界事项（契约 C1/C2/C3 是否按约定落地）。

---

## 全局约束

- **只写允许范围**：`frontend/**`、`docs/UI_DESIGN*.md`、`docs/FRONTEND_ROUTE_MAP.md`、`docs/ui-review/**`、`docs/screenshots/**`（如需）、`frontend/e2e/**`；`backend/aam_portal/**` 本轮预期不改（如改只限该目录，并新增 `tests/test_aam_*.py`）。不得修改 `backend/**` 其它目录、`tests/**` 既有文件、`deploy/**`、`docker-compose.yml`、`.env.example`、`pyproject.toml`、`README.md`、`CHANGELOG.md`、`docs/handoff/**`。
- 零 `v-html` / `innerHTML` / `@ts-ignore` / `console.log` / 静态内联 `style=`；离线可用，不增运行时外链依赖。
- 提交规范 `type(scope): 描述`，每张任务卡至少一个独立提交；只提交在 `worktrees\antigravity` 的 `feat/standalone-antigravity`，**不 push、不动 main、不部署**。
- 工具链：`cd E:\ops_control_center\worktrees\antigravity\frontend`；Node 置 PATH：`E:\ops_control_center\.tools\node\node-v22.23.5-win-x64`；venv（如需）：`E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe`。
- 回归确认（不要回退）：WS 票据 `purpose/asset_id`、AAM 控制台登录 MFA 与 forced-password 流、`useSshSessionGuard` / `useFormDraft`、渠道 masked-form、DualControlModal、下载票据契约、Round 5 的 `AamSecretsTab`/ITSM 日历与审批链/飞书/SMS 表单。
