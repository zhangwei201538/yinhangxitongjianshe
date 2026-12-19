# 任务书：反重力分支 —— 二轮联调缺口修复：前端契约对齐、AAM 待办入口与 Playwright 依赖（2026-12-19）

- **所属分支**：`feat/standalone-antigravity`
- **工作区路径**：`E:\ops_control_center\worktrees\antigravity`
- **基线**：`main` = `1a5b06d`（二轮 A-13..A-18 / D-20..D-26 已合入并已部署到生产）
- **开工前**：在 `worktrees\antigravity` 先 `git merge main`（当前分支 HEAD `ed415ed` 是 `main` 的祖先，应可直接快进到 `1a5b06d`），再动代码；本分支与 dsh 分支并行，遇到同文件冲突优先保留 `main` 已合并版本，不重写 dsh 的实现。
- **数据安全**：只允许使用临时 SQLite / `%TEMP%` 临时库，**不得**写 `data/ops_center.db` 或生产库；`frontend/coverage/` 已存在于工作区但**不要提交**。
- **交付方式**：在本分支提交（commit），**不要 push、不要合并 main、不要操作生产**；完成后按“六、回传格式”回传。

---

## 一、背景与问题来源

2026-12-19 二轮合并演练与生产部署（`main@1a5b06d`）确认以下**尚未修复**的前端联调缺口：

1. dev / audit / obs / aam 主机缺少后端 ITSM/QA/Inbox 路由（dsh 本轮 D-27 负责挂载，AAM 入口由你 A-19 挂载）；前端面板已在页面挂载，但接口 404 时只能退回“契约示例/未采集”；
2. `frontend/src/api/itsm.ts`、`frontend/src/api/qaGate.ts` 的请求/响应字段与后端真实契约大面积不一致（后端落库时静默忽略未知字段，导致重大变更被存成 standard/B 级、门禁 UAT 签字/环境看板接口 404 或 405）；
3. `/api/v1/metrics/executive` 与 `/api/v1/metrics/release-journey` 后端无实现（dsh D-28 本轮实现），前端 `api/metrics.ts:133-136` 的兜底还调用了本主机不存在的 `/infra/overview`、`/aam/audit/verify`、`/audit/verify`、`/release/freeze/status`（真实路径为 `/release-audit/freeze-windows/current`）；
4. 统一待办 `MyInboxDrawer.vue` 用旧契约读取 `/itsm/inbox`，真实数据的 `category/subsystem/target_path` 全为 `undefined`（页签计数为 0、“前往处理”无法跳转）；
5. `@playwright/test` 不在 `frontend/package.json` devDependencies（CI 用 `npm install --no-save` 临时装），本地 `npm run test:e2e` 失败；E2E 默认端口仍是 8001–8005，与本地五进程 runner 的 8181–8185 不一致。

你与 **dsh** 并行：dsh 负责后端挂载、`/metrics/*` 实现、ITSM/QA 请求契约加固（`extra="forbid"`、UAT 结论校验、环境锁令牌收敛）与 CI 清理；**你负责所有前端适配、AAM 入口挂载、Playwright 依赖与 E2E 配置**。两边共同遵守“五、共享契约”。

---

## 二、本轮范围（A-19 → A-23）

### A-19【P0】AAM 入口挂载 `/api/v1/itsm` 路由（提供 `/itsm/inbox`）

**现象**
- `backend/aam_portal/main.py:84-87` 只挂载 `auth_api/users/permissions/apps/system` 与 OIDC/AAM 路由；AAM 控制台外壳（`BankOpsShell`/`BankSubsystemShell`/`AppLayout`）都渲染 `MyInboxDrawer` 并请求同源 `/api/v1/itsm/inbox`，AAM 主机（线上 `aam.*` / 本地 8181）返回 404。
- 其余业务主机由 dsh D-27 挂载；AAM 的 `backend/aam_portal/main.py` 归你负责。

**要求**
1. 在 `backend/aam_portal/main.py` 顶部导入 `from backend.itsm_hub.router import router as itsm_router`，并在现有 `for _router in (...)` 后（或其中）加入 `app.include_router(itsm_router, prefix=settings.API_PREFIX)`；不要修改 `backend/itsm_hub/**`。
2. 保持 `AamPortal` 既有路由与权限逻辑不变；`/itsm/inbox` 的鉴权沿用其内部 `require_operator`。
3. 仅改这一处后端入口，不要修改其他 `backend/**` 文件。

**回归测试（新增 `tests/test_aam_inbox_mount.py`）**
- AAM app 匿名访问 `/api/v1/itsm/inbox` → 401（不是 404）；
- 以 admin 登录后访问 → 200，响应包含 `generated_at/user/counts/items`；若 dsh D-29 已合入则 `counts` 含 `dual_control`（测试对 `dual_control` 键使用可选断言，避免并行分支失败）；
- OpenAPI 包含 `/api/v1/itsm/inbox`。

---

### A-20【P0】ITSM 前端对齐后端真实契约并补齐状态机操作

**现象（2026-12-19 实测）**
- `frontend/src/api/itsm.ts`：
  - `ChangeRequestItem` 使用 `cr_number/app_code/app_tier/env/change_level/impact_summary/planned_window_start/planned_window_end/requester/cab_approvals/pvt_note/freeze_exemption_ref`；后端实际返回 `change_no/application/system_tier/change_type/impact_scope/planned_start/planned_end/applicant/approvals/pvt_summary/emergency_exemption_no`，且写接口统一包在 `{"item": ...}`。
  - `createChangeRequest` 直接发送前端字段 → 后端（当前 `extra="ignore"`）返回 201 但落库为 `change_type=standard, system_tier=B, application='', impact_scope='', planned_start=None`，跳过双人审批与回退校验；dsh D-30 会改为返回 422，前端必须先对齐。
  - `approveChangeRequest` 把 `decision` 发往 `/itsm/changes/{id}/approve`；后端 `/approve` 只接收 `{comment, approval_token?}`（忽略 `decision`），驳回必须调用单独的 `/reject`；`closeChangeRequestPvt` 调用的 `/pvt-close` 在后端不存在（405），真实接口是 `POST /itsm/changes/{id}/pvt`，请求体 `{result: "passed"|"failed", summary, approval_token?}`。
  - `MajorIncidentReportItem` 使用 `incident_code/affected_systems/commander/regulatory_report_status/regulatory_deadline/started_at/rca_summary`；后端返回 `incident_no/application/impact_scope/regulatory_report/root_cause/rca/created_by/detected_at/status(open|investigating|reported|correcting|closed)/action_items[{id:int,title,owner,due_date,status:open|in_progress|closed}]`。
  - `FALLBACK_CHANGES` / `FALLBACK_MAJOR_INCIDENTS` / `FALLBACK_INBOX_ITEMS`（`itsm.ts:102-219`）在接口失败时展示虚构 CR/INC 数据。
- `frontend/src/components/itsm/ChangeRequestPanel.vue` 只调用创建/审批/PVT，没有调用 `submit`、`execute`、`start-pvt`、`reject`、`rollback`；新建表单没有 `cab_approvers` 输入，`env` 字段后端并不存在。

**要求**
1. 重写 `frontend/src/api/itsm.ts` 为“后端 DTO → 前端视图模型”的显式适配层（类型保持 UI 易用可以，但**必须**按“五、共享契约”映射；响应解包 `{item}` / `{items}`）：
   - `ChangeRequestItem` 可保留 UI 字段名，但需从后端字段如实映射（如 `cr_number←change_no`、`app_code←application`、`app_tier←system_tier`、`change_level←change_type`、`impact_summary←impact_scope`、`planned_window_start/end←planned_start/end`、`requester←applicant`、`cab_approvals←approvals`（`stage` 可用 `level` 映射如 “第 N 级会签”，`decision` 取后端值，`approval_token_ref` 用 `aam_verified ? "已核验" : ""` 或留空，不展示哈希））；`env` 无后端来源，UI 显示“— / 未记录”或移除该展示，不得伪造。
   - 创建请求体发后端字段：`{title, application: app_code, system_tier: app_tier, change_type: change_level, impact_scope, rollback_plan, planned_start, planned_end, emergency_exemption_no: freeze_exemption_ref, cab_approvers, description?}`；时间使用 ISO 8601（表单 `datetime-local` 值需带时区/按 UTC 处理或明确本地转换，避免后端 naive UTC 偏差）；`cab_approvers` 由表单输入（逗号分隔用户名），重大或 A 级至少 2 名非申请人审批人、常规至少 1 名（与后端校验一致；提交前做前端提示）。
   - 动作函数逐个对齐：`submitChangeRequest(id)` → `POST /itsm/changes/{id}/submit` 空 body；`approveChangeRequest(id, {comment, approval_token?})` → `/approve`；`rejectChangeRequest(id, {comment})` → `/reject`；`executeChangeRequest(id)` → `/execute`；`startPvtChangeRequest(id)` → `/start-pvt`；`closeChangeRequestPvt(id, {result: 'passed'|'failed', summary})` → `/pvt`；`rollbackChangeRequest(id, {reason})` → `/rollback`。
   - 错误处理：后端 422 的 `detail` 数组/字符串、400/403/409 的 `detail` 必须转为可读中文提示（`err instanceof Error` 已有 client 层时确认 client.ts 提取 detail；不足则补）。
   - **删除虚构 fallback 数据**：接口失败时返回 `{items: [], source: 'mock_fallback'|'unavailable', message}`（`source` 保留现有判别值以兼容测试），不再返回 `FALLBACK_*` 假数据；`source` 类型可改为 `'live' | 'unavailable'`（同步改组件与测试）。若确实要保留演示数据，只能放在显式开发开关下且默认关闭——建议直接删除。
   - Major incidents 映射：`incident_code←incident_no`、`affected_systems` 由 `application`（非空时 `[application]`）或 `impact_scope` 展示，`commander←created_by`，`regulatory_report_status` 若 `regulatory_report` 非空显示“已填报/待校验”语义（不得编造 `submitted/pending` 状态），`regulatory_deadline` 无来源显示 `null/未设定`，`started_at←detected_at`，`rca_summary←root_cause || rca`，`action_items` 映射 `status: closed→done, in_progress→in_progress, open→open`；如更清晰可直接把组件改为使用后端字段与状态枚举，测试同步更新。
2. 更新 `ChangeRequestPanel.vue`：
   - 列表/详情展示使用新映射字段；`CAB 会签记录` 展示 `approvals`（空时显示“暂无会签记录”）；
   - 按状态显示操作按钮并调用真实接口：`draft` → “提交 CAB 会签”（`submit`）；`pending_cab` → “CAB 会签通过”（走 DualControlModal 后调用 `approve`）与“驳回”（`reject`）；`approved` → “开始实施”（`execute`）；`executing` → “进入 PVT 验证”（`start-pvt`）；`pvt_pending` → “PVT 通过并关闭”/“PVT 不通过”（调用 `/pvt`，必须有说明，通过时后端必填 `summary`）；`executing/pvt_pending/approved` 可提供“登记回滚”调用 `/rollback`。按钮保留 `data-testid`（已有 `cr-cab-approve-btn` 等不得破坏 E2E）；移动端 `MobileActionBar` 同步。
   - 创建成功后重新加载列表并选中新建项；失败时展示后端 `detail`（403 SoD、409 状态非法、422 校验）。
   - `DualControlModal` 传入 `resource-id` 仍用 `cr_number`（即后端 `change_no`），`approval_token` 传给 `/approve`。
3. 更新 `frontend/tests/itsmAndDualControl.spec.ts` 与相关测试：
   - 覆盖：创建请求体字段映射（断言 `fetch`/api mock 收到的 body 是后端字段）、响应解包与字段映射、`submit/execute/start-pvt/pvt/reject` 端点与 payload、422/403 错误展示、无 fallback 假数据、incident 映射；
   - 既有对 `FALLBACK_CHANGES` / `FALLBACK_MAJOR_INCIDENTS` 的引用同步改为测试内自建 fixture。

---

### A-21【P0】QA 前端对齐后端真实契约（门禁列表/评估/UAT 签字/环境看板）

**现象**
- `frontend/src/api/qaGate.ts:55-102`：
  - `fetchQualityGates` 传 `?app_code=`（后端只认 `application`）；`TestGateRecord` 字段 `app_code/version_ref/pass_rate/coverage_percent/unit_test_status/sast_tool/sca_vulns/image_vulns/sbom_status/uat_signoff/release_allowed/blockers` 与后端 `serialize_gate` 输出的 `application/version/automation_pass_rate/coverage/sast_status/sast_summary/sca_status/sca_summary/image_scan_status/image_scan_summary/sbom_attachment/sbom_digest/signature_status` 不一致；
  - `fetchTestEnvReservations` 调 `/qa/envs`（后端为 `/qa/environments`）；字段 `env_name/locked/locked_until/change_request_id` 与后端 `environment/status/expires_at/application/baseline_version/owner` 不一致；
  - `submitUatSignoff` 调 `POST /qa/gates/{id}/uat-signoff`（后端为 `POST /qa/uat-signoffs`，需要 `{test_gate_id, application, version, business_owner, qa_owner, conclusion, opinion}`；`opinion` 为结论说明，`business_owner/qa_owner` 必填；后端不存 `attachment_url`）。
- `QualityGatePanel.vue`/`TestEnvBoard.vue` 依赖上述错位字段，真实接口接通后会渲染空白/错误“未采集”。

**要求**
1. 重写 `frontend/src/api/qaGate.ts` 为 DTO 适配层（严格按“五、共享契约”）：
   - `fetchQualityGates(appCode?)` → `GET /qa/gates?application=<appCode>`（空则不带查询）；
   - 对每条 gate，再调用 `GET /qa/gates/evaluate?application=<application>&version=<version>` 获取 `result`（`failed_checks/unconfigured_checks/allowed/checks`），或由 `QualityGatePanel` 在选中时按需评估；`release_allowed = result.allowed`，`blockers = [...failed_checks,...unconfigured_checks]` 或由 `checks` 生成中文列表；不得把评估失败当通过。
   - 映射：`app_code←application`、`version_ref←version`、`pass_rate←automation_pass_rate`、`coverage_percent←coverage`、`sast_status/sca/image_scan/signature_status` 按后端枚举映射到 `GateCheckStatus`（`warning`→`pending`/`failed` 需明确并测试；`unconfigured` 保持 `unconfigured`；`signed/passed/verified/valid`→`passed`，`failed/invalid/tampered/unsigned`→`failed`）；`sast_tool←sast_summary.tool || undefined`；`sca_vulns/image_vulns` 由 `sca_summary/image_scan_summary` 的 `critical/high` 生成（值为 null/缺省时显示未采集，缺失扫描状态为 `unconfigured` 时对应状态保持 `unconfigured`）；`sbom_status`：`sbom_attachment` 非空且 `sbom_digest` 以 `sha256:` 开头且长度 ≥71 → `passed`，否则 `failed`/`unconfigured`（与 `evaluate_quality_gate` 的 `checks.sbom` 语义一致）；`unit_test_status` 若无对应数据源移除该字段与 UI 展示，或明确显示“未采集”（严禁默认 passed）；
   - `uat_signoff`：从 `GET /qa/uat-signoffs?application=&version=` 取最新 `valid` 的签字单（或 evaluate 结果对应 signoff）映射：`conclusion` 属于 `passed/pass/approved/accepted` → `approved`，`rejected/failed` → `rejected`，无记录 → `pending`；`signer = business_owner / qa_owner`（拼接展示），`signed_at`，`conclusion` 展示 `opinion || conclusion`；无 `attachment_url` 则不展示/不提交；
   - `fetchTestEnvReservations()` → `GET /qa/environments?status=active`（或取全部后只展示 `status==='active'`），按后端 `environment`（SIT/UAT/PREPROD 等）映射为看板行：`env_name←environment`、`locked←status==='active'`、`locked_until←expires_at`、`baseline_version←baseline_version`、`owner←owner`、`change_request_id` 无来源显示 `—`（可展示 `application` 或 `purpose` 但不要伪造成变更单号）；保留 `id`；**不得把 `lock_token` 存进前端模型或渲染**。
   - `submitUatSignoff(gateId, payload)` 改为 `POST /qa/uat-signoffs`，payload：`{test_gate_id: gateId, application, version, business_owner, qa_owner, conclusion: status === 'approved' ? 'passed' : 'rejected', opinion}`。
2. 更新 `QualityGatePanel.vue`：
   - 签字表单新增必填输入：业务负责人 `business_owner`、测试负责人 `qa_owner`（默认值可为当前登录用户名，但必须可编辑、非空校验）；`opinion` 复用/替换现有“验收结论说明”输入；去掉/标注不提交的附件 URL；`status` 选择通过/驳回；
   - 展示字段与新映射一致；`release_allowed`/`blockers` 来自后端评估结果；未评估/接口失败时继续显示“未配置/未采集”并阻断放行按钮；
   - 调用成功后刷新门禁与 UAT 数据（重拉 `fetchQualityGates` 或重新评估）；
   - 失败时展示后端 `detail`。
3. 更新 `TestEnvBoard.vue` 按新字段渲染；空数据/未接入时保持“未接入”诚实提示。
4. 更新 `frontend/tests/qualityGatePanel.spec.ts` 与相关测试：覆盖 mapper（字段/状态/漏洞摘要/UAT 映射）、`/qa/environments` 调用、UAT 提交 payload 与端点、错误显示、未知/空字段显示“未采集”；旧 mock 响应需更新为后端真实形状。

---

### A-22【P0】指标大盘/发布全景/统一待办前端对齐后端真实契约

**现象**
- `frontend/src/api/metrics.ts:125-142`：`fetchExecutiveMetrics` 请求 `/metrics/executive` 失败后，用 `Promise.allSettled` 调 `/infra/overview`、`/aam/audit/verify`、`/audit/verify`、`/release/freeze/status`——这些在 obs（面板所在主机）同源下全部 404，或路径本身就是错的（真实冻结状态 `/release-audit/freeze-windows/current` 返回 `{frozen, window}`）；dsh D-28 将实现真实的 `/api/v1/metrics/executive` 与 `/api/v1/metrics/release-journey`。
- `frontend/src/api/itsm.ts:221-238` + `MyInboxDrawer.vue`：后端 `/itsm/inbox` 返回 `{generated_at,user,counts,items:[{id,type,source,entity_id,approval_id?,title,description,priority,status,created_at,link,actions}]}`；前端按 `{unread_count, items:[{category,subsystem,target_path,...}]}` 读取，真实数据下 `category` 全 undefined、页签计数全 0、“前往处理”跳转 `undefined`。

**要求**
1. `frontend/src/api/metrics.ts`：
   - `fetchExecutiveMetrics` 直接调用 `/metrics/executive`；失败时**不再调用同源不存在的回退路径**，返回 `source: 'unconfigured'` + 明确中文 `message`（保留 `dora` 四字段 null、`trend: []`、空/占位记录）；若保留任何回退，冻结状态只能调用 `/release-audit/freeze-windows/current` 并按 `{frozen, window}` 映射（不再调 `/release/freeze/status`），且只在同主机确有该路由时使用；建议直接删除回退调用，交由后端聚合接口提供全部 compliance。
   - `fetchReleaseJourneys` 对接成功后（dsh D-28 返回 `{items}`），确保 `source` 在 `items.length > 0` 时为 `'live'`，接口失败/空数据时 `unconfigured` 并展示后端 `message`；支持 `app_code` 查询参数。
   - 后端返回的 `source` 可能为 `'live' | 'partial' | 'unconfigured'`，`ExecutiveMetricsPanel` 仅 `live` 时隐藏 notice；`partial` 显示提示（现有逻辑已支持，测试覆盖）。
2. `frontend/src/api/itsm.ts` 的 `fetchUnifiedInbox` + `MyInboxDrawer.vue`：
   - 按后端 item 映射：`type: 'change_approval'|'permission_request'|'release_approval'` → `category: 'approval'`；`'dual_control'` → `'dual_control'`；`'alert'|'incident'` → `'incident'`；
   - `subsystem` 由 `link` 路径前缀或 `source` 推导（`/aam…`→`aam`、`/dev-release…`→`dev-release`、`/release-audit…`→`release-audit`、`/infra…`→`infra`、`/obs…`→`obs`；`alerting`→`infra`、`itsm`→`release-audit`），`target_path = link`（保底 `'/'`），`resource_id = String(entity_id)`，`title/description/priority/created_at` 直接映射；`priority` 若为 `P1/P2/P3/normal` 之外的值归一到 `normal`；
   - 读状态后端未提供：初始化 `read: false`（本地已读可保持现有内存/localStorage 行为），`unread_count = items.filter(!read).length`（或 `counts.total` 与本地已读差值），接口失败时返回 `items: []` + 明确 `message`（不展示虚构待办；删除 `FALLBACK_INBOX_ITEMS` 或改为测试 fixture）；
   - 修复“前往处理/立即认领”跳转：使用 `buildSubsystemUrlWithContext(subsystem, { path: target_path, app, env })`，对 `link` 里的 `?tab=...&cr=...` 做安全透传（复用现有 helper；若 `target_path` 已是带 query 的相对路径，确保最终 URL 正确）；
   - 页签计数（全部/待我审批/待我复核/待我认领）基于映射后的 `category` 正确计算。
3. 更新 `frontend/tests/executiveMetricsAndJourney.spec.ts`、`frontend/tests/unifiedWorkspace.spec.ts` 及相关测试：覆盖新映射/端点/导航 URL、失败空态、`source=partial` 展示、`dual_control` 待办、未知字段容错；删除对旧 fallback 数据的依赖。注意 `docs/handoff/api-contract.md` 不要修改。

---

### A-23【P1】补全 Playwright devDependency、修正 E2E 默认配置并跑通本地 E2E

**现象**
- `frontend/package.json` devDependencies 不含 `@playwright/test`（`frontend/package.json:21` 的 `test:e2e` 依赖它）；`.github/workflows/ci.yml:157` 用 `npm install --no-save` 绕过（dsh D-31 会清理 CI）。
- `frontend/e2e/playwright.config.ts:7-11` 与 `frontend/e2e/README.md` 默认端口为 8001–8005，而本地五进程 runner `deploy/local_subsystems.py` 默认端口 8181–8185（CI 已显式传 8181–8185 环境变量）；README 未说明 `E2E_ADMIN_PASS=admin123`（本地默认管理员口令）等运行前提。

**要求**
1. `frontend/package.json` devDependencies 增加 `"@playwright/test": "^1.50.0"`（与 CI 原版本一致），执行 `npm install --package-lock-only` 或实际安装更新 `frontend/package-lock.json`（确保 `npm ci` 可复现安装）；不要改动 dependencies。
2. 更新 `frontend/e2e/playwright.config.ts` 默认主机端口为 `http://127.0.0.1:8181..8185`（保留环境变量覆盖：`AAM_URL`/`DEV_RELEASE_URL`/`RELEASE_AUDIT_URL`/`INFRA_OPS_URL`/`OBS_COLLAB_URL`），同步更新 `frontend/e2e/README.md` 的端口与 `E2E_ADMIN_PASS`/`E2E_VIEWER_PASS` 说明。
3. 检查 `frontend/e2e/subsystems-smoke.spec.ts` 在新后端契约/前端改动下仍然合理（如 `?tab=itsm` 流程、双人复核按钮 testid 等）；不要求重写全部 case，但禁止靠“永久 skip”掩盖失败。
4. 在本地按 `deploy/local_subsystems.py` 起临时五进程栈（如 8181–8185，默认 admin/admin123 或 `--admin-pass` 自定，临时 DB），安装 chromium 后执行 `cd frontend && npm run test:e2e`，记录通过/跳过数量；未配置 `E2E_VIEWER_PASS` 的用例允许 skip，但未登录重定向/移动端溢出等无需凭据用例必须真实通过。若本机无法下载 Playwright 浏览器，在回传中说明并至少提供 `npm ci` + `npx playwright test --list` 可解析的静态证据。

**回归测试**
- `frontend/package.json` / lock 中含 `@playwright/test`；`npm ci`（临时目录或当前 `node_modules` 校验）能安装；
- `npm run test:e2e -- --list` 能列出用例且无 “command not found”；
- 实际运行结果（通过/失败/跳过）附在回传。

---

## 三、文件边界

- **允许修改**：`frontend/**`（含 `frontend/package.json`、`frontend/package-lock.json`、`frontend/e2e/**`、`frontend/src/**`、`frontend/tests/**`）、`backend/aam_portal/main.py`（仅 A-19 的挂载导入/注册）、`tests/test_aam_inbox_mount.py`、`docs/FRONTEND_ROUTE_MAP.md` 与本任务书。
- **禁止修改**：`backend/itsm_hub/**`、`backend/qa_gate/**`、`backend/api/**`、`backend/dev_release_hub/**`、`backend/release_audit_hub/**`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/main.py`、`backend/core/**`、`.github/workflows/ci.yml`（dsh D-31 负责）、`docs/handoff/**`。
- 与 dsh 的协同点：dsh 负责后端挂载与 `/metrics/*`、`extra="forbid"`、UAT 结论规范化（`approved` 提交后后端规范为 `passed`）、环境列表不返回 `lock_token`、`itsm/inbox` 新增 `dual_control`；前端按“五、共享契约”适配，不要依赖未约定的字段。

---

## 四、共享契约（与 dsh 任务书一致；以后端实现为准）

### 1) ITSM
- 信封：列表 `{"items":[...],"total":N}`；单条/写操作 `{"item":{...}}`。
- Change 字段：`id, change_no, title, description, change_type(standard|major|emergency), application_id, application, system_tier(A|B|C), system_classification, impact_scope, rollback_plan, planned_start, planned_end, status(draft|pending_cab|approved|executing|pvt_pending|closed|rolled_back|rejected), applicant, cab_approvers[], dual_approval_required, required_approvals, emergency_exemption_no, emergency_exemption_note, pvt_result, pvt_summary, pvt_verified_by, pvt_verified_at, submitted_at, closed_at, created_at, updated_at, approvals[{id,change_id,approver,level,decision,comment,aam_verified,decided_at,created_at}]`。
- 流程端点：`POST /itsm/changes` → `PUT /itsm/changes/{id}` → `POST /itsm/changes/{id}/submit` → `POST /itsm/changes/{id}/approve`(`{comment, approval_token?}`) 或 `POST /itsm/changes/{id}/reject`(`{comment}`) → `POST /itsm/changes/{id}/execute` → `POST /itsm/changes/{id}/start-pvt` → `POST /itsm/changes/{id}/pvt`(`{result: passed|failed, summary, approval_token?}`)；失败/回退用 `POST /itsm/changes/{id}/rollback`(`{reason}`)。**不存在 `/pvt-close`；`/approve` 不接收 `decision`。**
- Incident 字段：`id, incident_no, title, severity, application, summary, impact_scope, regulatory_report, root_cause, rca, action_items[{id:int,title,owner,due_date,status:open|in_progress|closed}], action_item_total, action_item_closed, action_items_open, status(open|investigating|reported|correcting|closed), detected_at, resolved_at, reported_at, closed_at, created_by, closed_by, created_at, updated_at`。
- Inbox：`{generated_at, user, counts:{changes,permissions,releases,alerts,incidents,dual_control,total}, items:[{id,type,source,entity_id,approval_id?,title,description,priority,status,created_at,link,actions}]}`（`type` 含 `change_approval|permission_request|release_approval|alert|incident|dual_control`）。

### 2) QA
- Gate 字段：`id, application, version, image_digest, test_plan, automation_pass_rate, coverage, sast_status, sast_summary, sca_status, sca_summary, image_scan_status, image_scan_summary, sbom_attachment, sbom_digest, signature_status, created_by, created_at, updated_at`；扫描状态 `passed|failed|warning|unconfigured`；`signature_status` 原样（通过值如 `signed/passed/verified/valid`）。
- `GET /qa/gates?application=&version=&limit=`；`GET /qa/gates/evaluate?application=&version=&image_digest=&mode=` → `{"result":{application,classification,required,mode,status,allowed,gate,checks,warnings,failed_checks,unconfigured_checks}}`。
- UAT 字段：`id, test_gate_id, application, version, image_digest, business_owner, qa_owner, conclusion, opinion, signed_at, created_by, signature_hash, signature_algorithm`；`POST /qa/uat-signoffs` 请求 `{test_gate_id?, application, version, image_digest?, business_owner, qa_owner, conclusion, opinion}`，后端把 `approved/pass/accepted/passed` 规范成 `passed`、`rejected/failed/fail/declined` 规范成 `rejected`，其它值 422；`GET /qa/uat-signoffs?application=&version=` 列表项额外含 `valid`。
- 环境占用字段：`id, environment, application, baseline_version, image_digest, purpose, owner, status(active|expired|released), acquired_at, expires_at, released_at, force_released`；`lock_token` 仅 reserve 响应返回，列表/释放不返回。`GET /qa/environments?environment=&status=`。

### 3) Metrics
- `GET /api/v1/metrics/executive` → 响应结构见 `frontend/src/api/metrics.ts` 的 `ExecutiveMetricsResponse`（`source: live|partial|unconfigured`；`dora.status: live|unconfigured`；缺失数据为 `null`，禁止 0 伪造）。
- `GET /api/v1/metrics/release-journey?app_code=` → `{"items":[{version_ref, app_code, overall_status, stages:[{key,label,status,owner,ref,timestamp,summary}]}]}`，stage 固定 6 个（`cr,build,qa_uat,audit,canary,prod_verify`），状态枚举 `passed|in_progress|blocked|pending|unconfigured`。

---

## 五、门禁命令

```bash
cd E:\ops_control_center\worktrees\antigravity
git merge main
# 后端（仅 A-19 相关）
E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe -m pytest tests/test_aam_inbox_mount.py tests/test_subsystem_route_mounts.py -q -p no:cacheprovider
# 前端
cd frontend
npm.cmd run type-check
npm.cmd run lint
npm.cmd run lint:css
npm.cmd run format:check
npm.cmd run test:coverage
npm.cmd run build
npm.cmd run test:e2e -- --list
```

验收基线（`main@1a5b06d`）：前端 `vitest` **43 files / 191 tests**；format:check / lint / lint:css / type-check 全绿；`npm run build` 产出 5 个 dist；后端 **836 passed, 2 skipped**。本轮要求：以上全部保持通过且新增/更新测试计入（不得减少既有测试数；若因移除虚构 fallback 而重写测试，用例数与断言覆盖不得下降），`npm run build` 成功，`npm run test:e2e -- --list` 可用；后端 AAM 挂载测试通过。

---

## 六、回传格式

每项 `A-19..A-23` 提供：实现 `文件:行`、新增/修改测试名、门禁实测数字、与 dsh 的接口对齐说明/遗留风险。最后附：
- `git log --oneline main..HEAD`
- 前端 vitest 文件数/用例数、format/lint/type-check/build 结果、E2E 运行结果
- 未完成项与原因（不得静默跳过）

**不要 push、不要合并 main、不要操作生产。**
