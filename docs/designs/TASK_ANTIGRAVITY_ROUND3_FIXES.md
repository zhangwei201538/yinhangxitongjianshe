# 反重力（Antigravity）三轮修复任务书 — 拓扑联调、SSH/批量硬门禁前端闭环、审计工作台与视图拆分（A-30..A-37）

> 把本文件全文作为提示词交给反重力。

## 角色与使命

你是 AETHER-OPS v3.0（五子系统独立架构：FastAPI + SQLAlchemy + PostgreSQL/SQLite + Redis + Traefik/Docker Compose + Vue 3/TypeScript）的 **AAM 身份治理与全平台前端体验/测试门禁负责人**。

三轮合并演练（`main = integration/rehearsal = 855f58a`，2026-12-20）已完成。本轮针对演练与真实浏览器/接口实测暴露的**跨分支契约缺口与遗留不足**，完成 **8 项修复（A-30..A-37）**；dsh 并行负责 D-38..D-45（后端/部署）。跨线接口契约以本任务书“共享契约”一节为准。

## 工作目录、分支与环境

- 主工作区（只读参考，**不要在此改代码**）：`E:\ops_control_center\ops_control_center`（`main`：`855f58a`）
- 你的 worktree：`E:\ops_control_center\worktrees\antigravity`
- 你的分支：`feat/standalone-antigravity`（当前 `6f284d9`，落后 `main` 1 个 integration 修复提交）
- 开工第一步：`git merge main`，把分支快进到 `855f58a` 后再实现；只在 `worktrees\antigravity` 中修改和提交，不要切到或提交 `main`，不要 push。`frontend/coverage/` 是未跟踪产物，不要提交。

## 回归确认（先读！不要重复实现已有修复）

`855f58a` 已在 integration 上修复以下内容，**不要回退或重复实现**：

- `frontend/src/api/client.ts` `api.download()` 已修正票据路径（`/api/v1/...` 前缀、查询串保留在最终 URL）；下载票据流程不要改回旧逻辑。
- `frontend/src/components/ssh/SshJitModal.vue` 已改为 `POST /pam/grants`（原 `/pam/jit/request` 不存在）且仅对 `status === 'active'` 的授权触发倒计时；A-36 在其上扩展，不要回退。
- `backend/aam_portal/router.py` 已有 `aam_shared_router`（`dual-control challenge/approve/verify` + `GET /aam/audit/verify`），已挂载到 audit/infra 宿主；`/dual-control/verify` 已接受 `aam_dc_` 一次性审批令牌 Bearer 与 `operation/target/username` 别名；`/aam/audit/verify` 已允许 `auditor`；`ssh.py` 双人复核动作已对齐 `ssh:prod_login`。
- `frontend/src/api/round3Subsystems.ts` 已由 prettier 格式化（不要引入格式回退）。
- `tests/test_standalone_shared_api.py` 已清理 `AamMfaCredential`（你维护的 AAM 测试不要再新增跨用例污染）。

## 可写范围（越界即停，并在总结里写“跨线需求”）

```text
backend/aam_portal/**
tests/test_aam_*.py 以及你新建的 AAM 测试文件
frontend/**
docs/UI_DESIGN*.md
docs/FRONTEND_ROUTE_MAP.md
docs/screenshots/**
docs/ui-review/**
```

**不要碰**：

- `backend/core/**`、`backend/models/**`、`backend/services/**`、`backend/itsm_hub/**`、`backend/qa_gate/**`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/release_audit/**`、`backend/dr_bcm/**`、`backend/service_portal/**`、`backend/finops/**`（归 dsh）
- `backend/api/{ssh,batch,cmdb,alerts,pipelines,pam,compliance,audit,variables,registries,users,auth}.py`、`backend/scripts/**`、`deploy/**`、`docker-compose.yml`、`.github/workflows/ci.yml`（归 dsh）
- `docs/handoff/**`

## 全局约束

- **内网离线**：禁止运行时外链 CDN/字体/脚本；新增依赖必须锁版本。
- **诚实性原则**：所有 SLA、拓扑、演练、AIOps、FinOps、监管快报、口令策略数据来自后端真实返回；接口未接入/字段缺失时明确展示“未配置 / 待采集”，严禁写死假“通过”或假数据。
- **零内联样式与安全基线**：严禁 `v-html`、`innerHTML`、`eval()` 与静态 `style=`；严禁通过 URL Query 拼接敏感令牌（双人复核令牌只能走首帧握手或 POST body）。
- **代码质量**：不新增 `any`、`@ts-ignore`、`console.log`；新建与拆分后的单组件严格控制在 ≤ 350 行。
- **提交规范**：`type(scope): 描述`，每张任务卡至少一个独立提交。

## 门禁命令（Windows PowerShell）

```powershell
# 后端（AAM 相关）
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m pytest tests/test_aam_*.py -q
& $PY -m ruff check backend/aam_portal tests/test_aam_*.py

# 前端（在 worktrees\antigravity\frontend 下）
cd E:\ops_control_center\worktrees\antigravity\frontend
npm.cmd run type-check
npm.cmd run lint
npm.cmd run lint:css
npm.cmd run format:check
npm.cmd run test:coverage
npm.cmd run build
npm.cmd run test:e2e -- --list
```

## 跨分支共享契约（与 dsh D-38..D-45 对齐，两边必须一致）

### C1. 生产环境判定（A-31 ↔ D-43）

前端 `requiresDualControl`/生产提示与后端 `backend/services/prod_gate.py::_contains_prod` 必须遵守同一规则：

- ASCII 文本按非字母数字切分（`[^a-z0-9]+`），任一词元等于 `prod` / `production` / `prd`（不区分大小写）→ 判定为生产。
- 中文文本包含 `生产` 且紧邻其前不是否定/预生产前缀（`非`、`未`、`不`、`准`、`预`）→ 判定为生产；`生产环境`、`核心生产集群` 命中；`非生产`、`未生产`、`准生产`、`预生产` 不命中。
- 不得再用裸子串 `includes('prod')` / `includes('生产')`（会误伤 `product-api`、`reproduce`、`非生产环境`）。
- 示例真值表：`prod`→true，`prod-db-01`→true，`PRODUCTION`→true，`prd-core`→true，`k8s.prod`→true，`product-api`→false，`reproduce`→false，`非生产环境`→false，`准生产`→false，`预生产`→false，`生产环境`→true，`核心生产集群`→true，`demo-workload`→false。
- 判定输入范围：`group_name`、`region`、`hostname` 以及 `tags`（数组元素/对象值）与后端 `is_prod_asset` 一致。

### C2. 拓扑图模式（A-30 ↔ D-45）

`GET /api/v1/cmdb/topology/impact?mode=graph[&focus=<node_id>]`（需登录）：

```json
{
  "mode": "graph",
  "nodes": [
    {"id": "application:1", "name": "core-ledger", "category": "application", "node_type": "application", "type_id": "1",
     "product_line": "核心银行", "tier": "A", "asset_id": null, "hostname": null}
  ],
  "links": [
    {"source": "application:1", "target": "host:3", "relation_type": "runs_on", "criticality": "critical"}
  ],
  "impacted_node_ids": ["host:3", "application:1"],
  "impacted_business_lines": ["核心银行"],
  "focus_node_id": "host:3",
  "data_source": "cmdb_dependency_graph"
}
```

- `nodes[].category` ∈ `application | middleware | host | cluster`；`nodes[].id` 为 `"<type>:<id>"`；`links[].source/target` 为节点 id；无依赖边时仍返回资产/应用节点（links 可为空）。
- 带 `focus` 时返回 `impacted_node_ids`/`impacted_business_lines`/`focus_node_id`；`focus` 不存在返回 404 `{"detail": "拓扑节点不存在"}`。
- 不带 `mode=graph` 的原有 `asset_id/node_id/id` 行为不变。

### C3. CAB 审批双人复核（dsh D-38 使用既有前端）

- 动作名：`ticket:ops_approve`；`resource_id` = `change_no`（前端 `selected.cr_number` 同值）；前端现有 `DualControlModal` 传 `approval_token` 不变。

### C4. 批量高危命令双人复核（A-32 ↔ 既有后端）

- 动作名固定：`batch.execute.high_risk`；`resource_id`（AAM 挑战）= 验证 `target` = 按 `batchForm.target_asset_ids` 顺序映射的主机名用英文逗号拼接：`target_asset_ids.map(id => hostnameOf(id)).join(',')`。
- `POST /api/v1/batch/jobs` 请求字段：`confirm: bool`、`change_ticket?: string`、`dual_control_token?: string`。
- 失败 `detail` 为对象 `{"code": ..., "message": ...}`：`DUAL_CONTROL_REQUIRED`（409）、`INVALID_DUAL_CONTROL_TOKEN`（403）、`DUAL_CONTROL_UNAVAILABLE`（503）、`CHANGE_TICKET_REQUIRED`（409）、`ITSM_CHANGE_*`（409/404）、`PAM_JIT_GRANT_REQUIRED`（409）、`CHANGE_FREEZE_EXEMPTION_REQUIRED`（409）。

### C5. SFTP API（A-26 既有抽屉契约，dsh D-41 实现）

- `GET /api/v1/ssh/{asset_id}/sftp/list?path=<dir>` → `{"path": "<dir>", "entries": [{"name", "path", "is_dir", "size", "mtime"?}]}`。
- `GET /api/v1/ssh/{asset_id}/sftp/download?path=<file>` → 文件流（支持一次性 `?ticket=`，`api.download()` 已自动走票据）。
- `POST /api/v1/ssh/{asset_id}/sftp/upload`（multipart `path` + `file`）→ 200/201 `{"name","path","size"}`；超 `OPS_SFTP_MAX_BYTES`（默认 50 MiB）返回 413。

### C6. 口令生命周期（A-35 ↔ D-44）

- 登录响应 `LoginResponse` 新增 `password_change_required?: boolean`、`password_change_reason?: string | null`（后端默认 `false/null`）。
- 为 true 时控制台登录后必须弹出不可关闭的修改口令弹窗，改密成功后清除会话并提示重新登录。

### C7. 错误详情可读性

`frontend/src/api/client.ts::detailToMessage` 当前只处理字符串/数组/`{msg}`，对后端对象式 `detail: {code, message}` 会回退为“请求失败 (409)”。A-31/A-32 依赖可读的门禁拒绝原因，请在 `detailToMessage` 增加 `{message: string}` / `{code, message}` 分支（优先 `message`，可保留 `code` 前缀或附注），并补单测。

## 任务卡（按优先级顺序执行）

### A-30 P1 业务影响拓扑页签联调（消除恒 400“未配置/待采集”）

**现状问题（file:line）**：

- `frontend/src/api/round3Subsystems.ts:340-358` `fetchTopologyImpact()` 请求 `/cmdb/topology/impact?focus=...`（无参数时不带任何节点参数），期望 `{nodes, links, impacted_node_ids, impacted_business_lines}`；后端 `backend/api/cmdb.py:666-690` 需要 `asset_id/node_id/id` 且返回 `affected_applications` 结构 → 页面恒显示“未配置 / 待采集”。`frontend/src/components/observability/TopologyImpactPanel.vue:18-66` 的图例/分类写死 `channel/app/middleware/host`。

**要求**：

- [ ] 按“共享契约 C2”改写 `fetchTopologyImpact(focus?)`：调用 `/cmdb/topology/impact?mode=graph`（有 focus 时追加 `&focus=<encodeURIComponent(id)>`），类型更新为后端真实结构（`category` 为 `application|middleware|host|cluster`），保留 `source: 'live'|'unavailable'` 包装与错误信息。
- [ ] `TopologyImpactPanel.vue`：图例与分类映射改为 `业务应用 / 中间件 / 主机 / 集群`（或从响应推导，不写死 `channel`）；下拉选项使用返回的 `nodes`（`value=node.id`）；有 `impacted_node_ids` 时高亮并显示受影响业务线 banner；空图显示诚实的空态（“暂无 CMDB 依赖数据”），接口失败显示后端错误信息而不是伪造数据。
- [ ] 更新 `frontend/tests/a28Panels.spec.ts`（或新增）用 mock API 返回 C2 结构，断言节点/连线/受影响业务线渲染、切换 focus 再次请求带 `mode=graph&focus=`、接口失败显示错误态；确保不出现 `any`/内联样式。

### A-31 P1 Web SSH 生产硬门禁前端闭环（变更单号、4409/ws_control、生产判定对齐）

**现状问题（file:line）**：

- `frontend/src/views/SshView.vue:99-103` `requiresDualControl` 只看 `tags/group` 子串，缺 `region`/`hostname` 且与后端误判规则不一致；`connect()`（144-174 行）连接生产节点时没有任何 ITSM 变更单号输入/传递；`frontend/src/api/client.ts:274-292` `openWs()` 只发 `{purpose:'ssh', asset_id}`，不发 `change_ticket`（后端 `WsTicketRequest.change_ticket` 已支持，`backend/api/ssh.py:236-246` 读取）；后端生产门禁拒绝时发 `{"type":"ws_control","event":"prod_gate_denied","code","message"}` 后以 **4409** 关闭（`backend/api/ssh.py:327-338`）。
- `frontend/src/components/ssh/SshTerminalPane.vue:187-235` `onmessage` 只处理 `session_revoked`，其余帧（含 `prod_gate_denied`、`auth_ok`）原样写入终端显示原始 JSON；`frontend/src/utils/wsSession.ts:26-36` 没有 4409 的关闭文案且 `shouldReconnectWs(4409)` 为 true → 门禁拒绝后会进入自动重连循环。

**要求**：

- [ ] 新增 `frontend/src/utils/prodEnv.ts`（或合适位置）按“共享契约 C1”实现生产判定并补表驱动单测（C1 真值表 ≥12 条）；`SshView.requiresDualControl` 改用它，输入覆盖 `group_name/region/hostname/tags`。
- [ ] `SshView`/`SshTerminalPane`：连接生产节点（或用户显式填写时）可输入 ITSM 变更单号（每个标签页保存 `changeTicket`），通过 `api.openWs(path, { dualControlToken, changeTicket })` 传入；`client.ts::openWs` 在 `purpose=ssh` 的 `/auth/ws-ticket` 请求体中附带 `change_ticket`（仅非空时，≤64 字符，不发 URL query）。
- [ ] `utils/wsSession.ts`：新增 `WS_PROD_GATE_DENIED_CODE = 4409` 及文案；`shouldReconnectWs` 对 4409 返回 false；新增解析任意 `ws_control` 帧的辅助函数（`session_revoked`/`prod_gate_denied`/`auth_ok`）。
- [ ] `SshTerminalPane.vue`：`prod_gate_denied` 帧 → 显示可读中文原因（`code`/`message`）、`statusText` 置为拒绝状态、`ui.notify(..., 'error')`、阻断自动重连、不要把 JSON 写入终端；`auth_ok` 帧 → 状态提示“双人复核握手验证通过”，不写入终端；onclose 4409 使用对应文案并确保不重连；保留 4401/4403/4410 现有行为。
- [ ] 更新/新增 Vitest：`wsTicket.spec.ts` 断言 `change_ticket` 进入 ws-ticket body；`sshWorkbenchA26.spec.ts` 断言 4409 不重连、`prod_gate_denied` 不把 JSON 写入终端且显示原因、`auth_ok` 不写入终端；`prodEnv` 表驱动测试。

### A-32 P1 批量运维硬门禁与高危命令双人复核 UI + 对象式错误详情可读

**现状问题（file:line）**：

- `frontend/src/views/BatchView.vue:239-269` 首次 409 一律当“高危命令二次确认”弹窗，随后 `confirm:true` 重发；从不传 `change_ticket` 或 `dual_control_token`（后端 `backend/api/batch.py:154-220` 需要它们：生产目标/全局开关触发 `ProdGateError`，高危命令 `level=confirm` 且 `OPS_DUAL_CONTROL_REQUIRED=true` 时缺令牌返回 409 `DUAL_CONTROL_REQUIRED`）。
- `frontend/src/api/client.ts:44-60` `detailToMessage` 不识别 `{code, message}`，上述失败只显示“请求失败 (409)”。

**要求**：

- [ ] 按“共享契约 C7”扩展 `detailToMessage`：支持 `{message}` / `{code, message}` 对象（返回含 `message` 的可读文本），补 `a24Fixes.spec.ts`（或新 spec）单测；不改变字符串/数组/`{msg}` 既有行为。
- [ ] `BatchView.vue`：表单增加“ITSM 变更单号（生产目标必填，可留空）”输入并随 `/batch/jobs` 两次请求都发送 `change_ticket`；解析结构化 `ApiError.detail.code`：
  - `CHANGE_TICKET_REQUIRED` / `ITSM_CHANGE_*` / `PAM_JIT_GRANT_REQUIRED` / `CHANGE_FREEZE_EXEMPTION_REQUIRED`：直接用后端 `message` 报错提示，不再进入确认弹窗。
  - 409 且 detail 为字符串“需要二次确认”（或非结构化）→ 保持现有二次确认弹窗；确认后若 `OPS_DUAL_CONTROL_REQUIRED` 开启/返回 `DUAL_CONTROL_REQUIRED` → 打开 `DualControlModal`（`action="batch.execute.high_risk"`，`:resource-id` = 选中资产按 `target_asset_ids` 顺序的主机名逗号拼接，`:applicant` = 当前用户，`use-backend-token`），拿到 `approvalToken` 后带 `confirm:true, dual_control_token` 重发；`INVALID_DUAL_CONTROL_TOKEN` 显示错误并允许重新打开弹窗；`DUAL_CONTROL_UNAVAILABLE` 诚实提示服务不可用。
  - 避免重复下发：仅最终成功请求计为一次提交；按钮在弹窗/请求期间禁用。
- [ ] 新增 Vitest（如 `frontend/tests/batchHardGate.spec.ts`）：覆盖生产门禁错误直接展示、`{code,message}` 错误文案、双人复核弹窗流程（mock api.post 与 DualControlModal 事件）断言请求体含 `change_ticket` 与 `dual_control_token`、`confirm:true`、resource_id 为逗号拼接主机名；保留现有 BatchView 测试通过。

### A-33 P1 安全审计员专域工作台收口（监管快报选故障、强踢角色门控、导出文案）

**现状问题（file:line）**：

- `frontend/src/api/round3Subsystems.ts:293-315` `fetchRegulatoryPreview(incidentId = 1)` 写死 incident id=1；`ComplianceAuditWorkbench.vue:84-96` 直接调用 → 无 id=1 故障时恒 404“未配置/待采集”。
- `ComplianceAuditWorkbench.vue:104-124` 对所有可进入工作台的角色（含 `auditor`）显示“强制踢出”按钮；后端 `backend/api/pam.py:109-140` 的 terminate 仅允许 `admin`/`sec_admin`（`auditor` 会 403）。
- `ComplianceAuditWorkbench.vue:128` 导出文件名提示 `worm-audit-archive.tar.gz`，后端实际返回 `.zip`。

**要求**：

- [ ] 监管快报预览：用现有 `listMajorIncidents()`（`frontend/src/api/itsm.ts:599`，`GET /api/v1/itsm/incidents`）加载重大故障列表，提供下拉选择（默认第一条；无数据时显示“暂无重大故障报告，无法生成监管快报”且不发预览请求），调用 `/compliance/major-incidents/{id}/regulatory-report`；加载/空/失败态清晰，不伪造内容。
- [ ] 强踢门控：按 `auth` 角色（`admin`/`sec_admin` 可强踢；`auditor` 只读）隐藏或禁用强踢按钮并显示说明“仅系统管理员/安全保密员可强制下线在线会话”；在线会话列表对 auditor 仍可查看；不改变后端权限。
- [ ] WORM 导出按钮文件名提示改为 `.zip`（或由通知说明实际格式），成功后提示“已发起下载”。
- [ ] 更新 `frontend/tests/complianceComponents.spec.ts`：覆盖无故障时空态不请求、选择故障后请求正确 id、auditor 看不到/点不到强踢按钮、admin 可见可点。

### A-34 P1 InfraOpsView `?tab=` 深链解析 + E2E 用例真实断言

**现状问题（file:line）**：

- `frontend/src/views/InfraOpsView.vue:49-67` `resolveInitialTab()`/watcher 只认路径 `/cmdb|/batch|/ssh`，忽略 `route.query.tab`；`frontend/e2e/subsystems-smoke.spec.ts:214` 打开 `infra/?tab=ssh` 实际落在 CMDB，`test 12` 只数标签按钮（未真正验证 SSH 工作台），`test 13` 打开 `infra/?tab=dr-bcm` 实际检查的是 CMDB 页面，测试空转。

**要求**：

- [ ] `InfraOpsView.vue` 的 `resolveInitialTab` 与路由 watcher 解析 `route.query.tab`，仅接受合法 TabId（`cmdb|inspect|dr|dr-bcm|middleware|policy|finops|batch|ssh`），保留现有路径映射（`/cmdb`→cmdb、`/batch`→batch、`/ssh`→ssh），非法值回退 cmdb。
- [ ] 更新 `frontend/e2e/subsystems-smoke.spec.ts`：test 12 在点击前断言 Web SSH 工作台标题/终端区域可见（`?tab=ssh` 生效）再验证多标签；test 13 分别断言业务状态门户标题与灾备 BCM 工作台标题可见后再做无横向溢出断言（避免空转）；确保 `npm.cmd run test:e2e -- --list` 能列出全部用例。
- [ ] 新增/更新 Vitest（`bankOpsSubsystems.spec.ts` 或新 spec）：`?tab=dr-bcm`/`?tab=ssh` 初始 tab 正确、非法 tab 回退 cmdb。

### A-35 P2 控制台强制改密前端闭环（对接 dsh D-44 登录标记）

**现状问题（file:line）**：

- 后端 `backend/api/auth.py:225-276` 的登录即将在 D-44 返回 `password_change_required`/`password_change_reason`；前端 `frontend/src/api/types.ts:17` `LoginResponse` 无此字段；`frontend/src/views/LoginView.vue:54` 登录后直接进入控制台；`ChangePasswordModal.vue` 默认可关闭且仅在 `AppLayout.vue:675` 手动打开。

**要求**：

- [ ] `LoginResponse` 类型增加 `password_change_required?: boolean`、`password_change_reason?: string | null`；`auth.login` 保留返回/会话信息以便登录页读取（若 store 只保存 user，请新增必要字段，不破坏现有调用）。
- [ ] `LoginView.vue` 登录成功且 `password_change_required === true` 时：不进入正常控制台或立即弹出**不可关闭**的 `ChangePasswordModal`（新增 `closable=false`/`force` prop：隐藏关闭按钮、禁止遮罩/Esc 关闭），展示后端 `password_change_reason`；改密成功（`POST /users/me/change-password`，dsh D-44 会清策略状态）后清除本地会话并提示用新口令重新登录；改密失败保持弹窗可重试。
- [ ] 兼容旧后端（字段缺失/false 时行为不变）；新增 Vitest（如 `frontend/tests/forcedPasswordChange.spec.ts`）：flag=true 时弹窗不可关闭、成功改密后调用登出/清理；flag=false 时不弹窗。
- [ ] 不改 `backend/api/auth.py`/`users.py`（dsh 负责）；若需后端补充字段写入交付总结“跨线需求”。

### A-36 P2 SSH JIT 授权状态与审批 UI（在 A-26/SshJitModal 基础上扩展）

**现状问题（file:line）**：

- `frontend/src/components/ssh/SshJitModal.vue` 提交 `POST /pam/grants` 后只提示“已提交…等待审批”并关闭；`SshView.vue` 无任何入口查看自己的申请状态、到期时间，管理员也没有审批/驳回/撤销入口（后端 `backend/api/pam.py:240+` 已提供 `GET /pam/grants`、`POST /pam/grants/{id}/approve|reject|revoke`、`POST /pam/grants/expire`）。

**要求**：

- [ ] `SshJitModal.vue` 保持提交 `POST /pam/grants`（`{asset_id, asset_name, operation: 'ssh.connect', reason, duration_minutes, high_risk}`），新增“我的 JIT 申请”列表（`GET /pam/grants`，展示 `request_no/asset_name/operation/status/duration_minutes/starts_at/expires_at/reason`，状态映射 pending/active/rejected/revoked/expired）；管理员勾选“全部用户”（`GET /pam/grants?all=true`）可看到待审批申请并执行通过/驳回（`POST /pam/grants/{id}/approve|reject`，body `{comment}`），申请人可撤销待审批/生效中申请（`POST /pam/grants/{id}/revoke`，body `{reason}`，需输入或确认理由）；操作后刷新列表并 `ui.notify` 结果。
- [ ] 提交成功后不关闭弹窗（或刷新列表显示 pending 状态）；仅当 `item.status === 'active'` 且 `expires_at` 有效时才向 `SshView` emit `granted` 启动倒计时（保留 855f58a 行为）。
- [ ] 错误与空态诚实展示（接口 404/403 显示后端消息；无申请显示“暂无 JIT 申请”）；不新增内联样式/`any`。
- [ ] 更新/新增 `frontend/tests/sshJitModal.spec.ts`：提交后列表刷新显示 pending；active 才 emit granted；管理员 approve 调用正确接口与 body；auditor/viewer 不显示审批按钮（按 `auth` 角色）。

### A-37 P2 巨型视图继续拆分（A-29 遗留：组件 ≤350 行）

**现状问题（file:line）**：

- 当前行数：`frontend/src/views/ObservabilityCollabView.vue` 2412 行、`frontend/src/views/InfraOpsView.vue` 1607 行、`frontend/src/views/subsystems/AamPortalView.vue` 1094 行（A-29 要求按功能域拆分，单组件 ≤350 行）；`ReleaseAuditSubsystemView.vue` 763 行、`SshView.vue` 496 行可作为次级目标。

**要求**：

- [ ] 将上述三个视图按页签/功能域拆分为 `defineAsyncComponent` 子组件与 composable（例如 `components/obs/*`、`components/infra/*`、`components/aam/*`、`composables/*`），**每个新文件 ≤350 行**；父视图只保留页签状态、路由/上下文联动与子组件装配（若父壳仍因历史状态略超 350，需在总结中说明剩余行数并尽量逼近）。
- [ ] 行为与接口契约不变：所有现有 Vitest（≥49 文件/236 测试）继续通过；懒加载不改变首屏与路由行为；不要回退 A-28/A-29 已做的标签清理或 855f58a 的修复。
- [ ] 至少为拆分后的页签补/保留挂载测试（确保子组件渲染与 API 调用仍在），并在交付总结列出每个新文件行数。

## 交付总结要求

- 按任务卡给出：改动/新增文件清单、每项新增测试、实际门禁命令与输出摘要（`vitest` 文件/测试数、AAM pytest 数、type-check/lint/lint:css/format:check/build 结果、`test:e2e -- --list` 数量）、未完成/不确定事项、跨线需求（如 A-30/A-31/A-32/A-35 对 dsh 契约的依赖）。
- 最终门禁：

```powershell
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m pytest tests/test_aam_*.py -q
& $PY -m ruff check backend/aam_portal tests/test_aam_*.py
cd E:\ops_control_center\worktrees\antigravity\frontend
npm.cmd run type-check; npm.cmd run lint; npm.cmd run lint:css; npm.cmd run format:check
npm.cmd run test:coverage
npm.cmd run build
npm.cmd run test:e2e -- --list
```

预期：AAM 测试全通过、ruff 0 错误；前端所有静态门禁通过、`vitest` ≥ 49 文件 / 236 测试（含新增用例）全部通过、5 个 dist 构建成功、e2e 列表 ≥ 18 条。
