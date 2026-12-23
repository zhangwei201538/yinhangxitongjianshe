# 反重力六轮任务提示词 — 应用权限申请/撤销闭环、五子系统壳改密入口、死代码第二轮清理与 E2E（A-50..A-56）

> 把本文件全文作为提示词交给反重力。任务书全文见 `docs/designs/TASK_ANTIGRAVITY_ROUND6_FIXES.md`（A-50..A-56），两处内容一致，冲突时以任务书为准。

## 角色与使命

你是 AETHER-OPS v3.1.0（五子系统独立架构：FastAPI + SQLAlchemy + Vue 3 + TypeScript + Vite + Tailwind + Pinia）的 **AAM 身份治理与全平台前端体验/测试门禁负责人**。

五轮交付（A-43..A-49 / D-50..D-59）已合入 `main`（`d88c627`，2026-12-21）。本轮是 2026-12-23 项目静态审查后的 **六轮修复（A-50..A-56）**，聚焦 6 项：
1. **A-50（P0）** 修复「回收授权」按钮必 422 的缺陷（缺必填 `reason`）；
2. **A-51（P0）** 在五子系统构建下恢复应用权限「申请」入口 + 「我的授权」自助撤销 + `scope=all` DTO 对齐；
3. **A-52（P0）** 在五子系统壳恢复已登录状态「修改密码」入口（走 dsh D-61 新端点）；
4. **A-53（P1）** 前端死代码第二轮清理（AppLayout 等 7 个不可达文件 + 零调用 API helper + 孤儿测试）；
5. **A-54（P1）** Playwright E2E 扩充本轮链路；
6. **A-55/A-56（P2）** 文档与全量门禁、5 套 dist 重编、交付报告。

你与 **dsh**（`feat/standalone-dsh`，负责 D-60..D-65）并行工作。严禁越界修改对方文件范围；**合并顺序：先反重力、后 dsh**（dsh D-63 的白名单清零依赖本侧 A-53）。

## 工作目录、分支与环境

- 主工作区（只读参考，**不要在此改代码**）：`E:\ops_control_center\ops_control_center`（当前 `main`：`d88c627`）
- 你的 worktree：`E:\ops_control_center\worktrees\antigravity`
- 你的分支：`feat/standalone-antigravity`（开工前确认 worktree 干净并 `git merge main` 至 `d88c627`）
- 只在 `worktrees\antigravity` 中修改和提交，不要切到或提交 `main`，不要 push。
- Node PATH：`E:\ops_control_center\.tools\node\node-v22.23.5-win-x64`；venv（如需）：`E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe`

## 可写范围（越界即停，并在总结里写“跨线需求”）

```text
frontend/**
docs/UI_DESIGN*.md
docs/FRONTEND_ROUTE_MAP.md
docs/ui-review/**
docs/screenshots/**（如需）
backend/aam_portal/**（本轮预期不改）
tests/test_aam_*.py（仅可新增）
```

**不要碰**：
- `backend/**`（除 `backend/aam_portal/**`）、`tests/**` 既有文件、`deploy/**`、`docker-compose.yml`、`.env.example`、`requirements*.txt`、`pyproject.toml`、`.github/**`、`.gitea/**`、`README.md`、`CHANGELOG.md`、`SECURITY.md`、`docs/{ARCHITECTURE,OPERATIONS,RELEASING,SUBSYSTEMS_GATEWAY,DATA_MODEL}.md`、`docs/designs/**`、`docs/handoff/**`

## 共享契约（与 dsh 任务书一字不差；需调整时在交付报告提出，不得单方改动）

### C1 应用权限撤销（dsh D-62 ↔ 反重力 A-50 / A-51）

- **审核方回收**（既有接口，不变）：`POST /api/v1/permissions/grants/{grant_id}/revoke`，请求体 `{"reason": "<非空，1..1000 字符>"}` → `200 {"revoked": true, "id", "revoked_by"}`。后端 `GrantRevokeBody.reason` 必填（`backend/api/permissions.py:232-233`），空体/空串返回 422。
- **本人自助撤销**（dsh D-62 新增）：`POST /api/v1/permissions/my/{perm_id}/revoke`，请求体可选 `{"reason": "..."}`（可空，≤500）→ `200 {"revoked": true, "id"}`。仅本人授权可撤销；非本人或不存在统一 `404`；已撤销 → `409`；过期未撤销允许撤销；审计 action=`self_revoke_permission`。
- 前端 helper：`revokePermissionGrant(grantId: number, payload: { reason: string })`（改签名）；新增 `revokeMyPermission(permId: number, payload?: { reason?: string })`；删除旧 `revokePermission`（`DELETE /permissions/{permId}` 后端不存在）。

### C2 自助修改密码（dsh D-61 ↔ 反重力 A-52）

- 新增统一端点：`POST /api/v1/auth/change-password`（`auth.router`，五宿主均已挂载），请求体 `{"old_password": "...", "new_password": "..."}` → `200 {"status": "ok"}`；错误原密码/新口令不合策略 → `400` + 中文 `detail`；成功写 `AUTH/CHANGE_PASSWORD` 审计并使该用户所有会话失效。
- 既有 `POST /api/v1/users/me/change-password` 保留不动。前端 `ChangePasswordModal.vue` 改调 `/auth/change-password`，请求/响应字段不变；强制改密（LoginView）流程不回退。

### C3 死 API helper 清理（dsh D-63 ↔ 反重力 A-53）

- 反重力删除零调用 helper：`revokePermission`（`frontend/src/api/platform/apps.ts:287-289`）、`listMentionCandidates`（`frontend/src/api/platform/collab.ts:53-55`）、`rollbackWikiVersion`（`platform/wiki.ts:91-93`）、`uploadWikiAttachment`（`platform/wiki.ts:104-111`），以及整个零消费者 `frontend/src/api/platform/wiki.ts`（11 个导出全仓 0 个 `*.vue` 调用；`collab.ts:3` 仅 `import type` 引用 `WikiPageItem`，删除前将该类型迁移到 `platform/common.ts` 或保留纯类型导出）。
- 同步更新 `frontend/tests/apiContract.spec.ts` 的 `BANK_PLATFORM_API_CONTRACT`（移除对应 key）并从 `frontend/src/api/bankPlatform.ts` barrel 移除 `platform/wiki` 的 `export *`。
- 反重力完成后，dsh D-63 删除 `tests/test_frontend_api_contract.py` 的全部 4 条 `GAP_WHITELIST`（`:1274-1335`）并断言白名单外零漂移。

## 任务卡摘要（详情、行号与验收以 `docs/designs/TASK_ANTIGRAVITY_ROUND6_FIXES.md` 为准）

### A-50（P0）「回收授权」原因必填修复

- 现状：`frontend/src/views/GovernanceView.vue:465-473`「回收授权」→ `handleRevokeActiveGrant`（`:187-203`）→ `frontend/src/api/platform/apps.ts:283-285` `revokePermissionGrant` 固定发 `{}` → 后端 `GrantRevokeBody.reason` 必填（`backend/api/permissions.py:232-233,665-680`）必 422；`a4_a5_behaviors.spec.ts` 未覆盖真实请求体。
- 要求：`revokePermissionGrant(grantId, {reason})` 发送非空 `reason.trim()`；GovernanceView 点击先弹原因输入（空/纯空白禁用确认），422/403/409 的 detail 可读提示、不误报成功；更新 `apiContract.spec.ts:34` 并加请求体验证；新增 vitest 回归。

### A-51（P0）应用权限「申请」入口 + 我的授权自助撤销 + DTO 对齐

- 现状：`createPermissionRequest` 唯一调用点是 `frontend/src/components/PermissionRequestModal.vue:163`，而该弹窗只被不可达的 `AppLayout.vue:669` 挂载（五套 `apps/*/router.ts` 都到不了 AppLayout）；`frontend/src/views/subsystems/AamPortalView.vue:227-228` 只挂 `GovernanceView :allowed-tabs="['permissions','my-grants']"`，普通用户无申请表单；`PermissionRequestModal.vue:135` 撤销调 `revokePermission`→不存在的 `DELETE /permissions/{permId}`；`listAllApps()` 声明返回 `BankApplicationBasic`（apps.ts:5-15 含 owner 字段）但后端 `scope=all` 走 `backend/api/apps_parts/common.py:135-148` 只返回 `id/code/name/department/tier/status`（且故意不含负责人，`tests/test_app_ownership_hardening.py:346-360` 守护）。
- 要求：AAM 门户权限 tab / GovernanceView 提供「申请权限」按钮打开 `PermissionRequestModal`（`initialTab="apply"`），非审批人有清晰说明与申请入口；「我的授权」撤销改调 `revokeMyPermission`（契约 C1，`POST /permissions/my/{perm_id}/revoke`）并接入 GovernanceView my-grants 与/或弹窗 grants 页签（不留两套互相打架的撤销入口）；新增 `AppBasicItem` 类型并改 `listAllApps` 返回类型与测试 mock；vitest 覆盖申请提交 payload、scope=all 渲染不依赖 owner、自助撤销、404/403 诚实报错。

### A-52（P0）已登录状态「修改密码」入口恢复

- 现状：旧单页的「修改密码」只在死代码 `AppLayout.vue:30,507,675`；当前壳账号菜单只有 AAM 登录/退出（`frontend/src/components/shell/BankUserMenu.vue:47-66`、`frontend/src/components/BankOpsShell.vue:229-243`）；且 `ChangePasswordModal.vue:44` 调的 `/users/me/change-password` 仅 AAM 宿主挂载（`release_audit_hub` 的 users 是只读 GET，dev/infra/obs 未挂）。
- 要求：`ChangePasswordModal.vue` 改调 `POST /auth/change-password`（契约 C2，dsh D-61 提供）；`BankUserMenu.vue` 加 `changePassword` emit 与菜单项（`data-testid="bank-menu-change-password"`），`BankOpsShell.vue` 账号菜单加同类按钮（`data-testid="bank-account-change-password"`）；`BankSubsystemShell.vue` 与 `BankOpsShell.vue` 挂载 `ChangePasswordModal`（`v-if`），`@saved` 后复用各自 shell 现有登出/清理流程（业务 app 无 `/login` 路由，不得 push 不存在的路由）；vitest 覆盖打开、saved 清会话、forcedPasswordChange 不回归。

### A-53（P1）前端死代码第二轮清理与 API 契约表对齐

- 现状：以 5 个 `apps/*/main.ts|App.vue|router.ts` 为根的 import 可达图扫描，`frontend/src` 219 个文件里 7 个生产不可达、仅被测试引用：`layouts/AppLayout.vue`（679 行）、`components/AuditChainStatusCard.vue`（62）、`components/ChangeFreezeBanner.vue`（30）、`components/DangerConfirmModal.vue`（139）、`components/shared/DataTable.vue`（51）、`utils/prefetch.ts`（76）、`components/PermissionRequestModal.vue`（505，A-51 转正）；`api/platform/wiki.ts` 整模块 0 消费者。
- 要求：先复核可达性并留证据；只删确证不可达的文件及孤儿测试（`frontend/tests/layout-navigation.test.ts` 整个、`prefetch.spec.ts` 整个；`a4_a5_behaviors.spec.ts` 删 AppLayout 用例约 `:983-1078`；`sharedComponents.spec.ts` 删 DataTable 用例；`dualControlAndDangerModals.spec.ts` 删 DangerConfirmModal 用例；`complianceComponents.spec.ts` 删 AuditChainStatusCard/ChangeFreezeBanner 用例；保留 `a4_a5_behaviors.spec.ts:181` PermissionRequestModal 用例并更新）；按 C3 删 helper 并更新 `apiContract.spec.ts` 清单与 barrel；同步 `docs/FRONTEND_ROUTE_MAP.md`（第 45 行仍提 WikiView 已删等）；报告删除前后文件数/行数/5 dist 体积。

### A-54（P1）Playwright E2E 扩充

- 在 `frontend/e2e/subsystems-smoke.spec.ts` 或同目录新增专题 spec：权限申请弹窗可打开并（如 demo 数据允许）提交成功；「我的授权」自助撤销入口可见/可触发；五子系统壳用户菜单存在「修改密码」并打开弹窗可关闭（**不要实际提交修改共享 admin 密码**）；维持既有 16 用例 × desktop/mobile 全绿；报告 `npx playwright test --list` 项目数。

### A-55（P2）文档与验收记录

- 更新 `docs/FRONTEND_ROUTE_MAP.md`、`docs/UI_DESIGN.md`（如变化）；新增 `docs/ui-review/2026-12-23-round6.md`（修复项、证据、测试与 dist 体积实测）。

### A-56（P2）全量门禁、五套 dist 重编与交付报告

- 在 `worktrees\antigravity\frontend` 实测并贴结果：`npm.cmd run type-check`、`lint`、`lint:css`、`format:check`、`test:coverage`、`build`（5 dists）、`test:e2e -- --list`。
- 交付总结：A-50..A-55 逐项完成证据（file:line）、新增/修改/删除文件清单、测试数量与 dist 体积对比、契约 C1/C2/C3 落地确认、任何跨线事项。

## 全局约束

- 零 `v-html` / `innerHTML` / `@ts-ignore` / `console.log` / 静态内联 `style=`；离线可用，不增外链运行时依赖。
- 回归确认（不要回退）：WS 票据 `purpose/asset_id`、AAM 控制台登录 MFA 与 forced-password 流、`useSshSessionGuard` / `useFormDraft`、渠道 masked-form、DualControlModal、下载票据契约、Round 5 的 `AamSecretsTab`/ITSM 日历与审批链/飞书/SMS 表单。
- 提交规范 `type(scope): 描述`，每张任务卡至少一个独立提交。

## 门禁命令

```powershell
cd E:\ops_control_center\worktrees\antigravity\frontend
npm.cmd run type-check
npm.cmd run lint
npm.cmd run lint:css
npm.cmd run format:check
npm.cmd run test:coverage
npm.cmd run build
npm.cmd run test:e2e -- --list
# 若触及 AAM 后端（预期不改）：
& E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe -m pytest tests/test_aam_*.py -q
& E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe -m ruff check backend/aam_portal tests/test_aam_*.py
```
