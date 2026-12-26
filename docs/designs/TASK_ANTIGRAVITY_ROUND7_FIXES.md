# 七轮修复任务书 — 反重力（A-57..A-75）

- 日期：2026-12-24
- 所属分支：`feat/standalone-antigravity`；工作区：`E:\ops_control_center\worktrees\antigravity`
- 审查基线：`main@7892aa2a6cdf89179cbcacd995a448c3de64df4a`
- 开工：确认只存在既有未跟踪 `frontend/coverage/`，不得提交它；先 `git merge main`，再核对下列行号。
- 对应任务书：`TASK_DSH_ROUND7_FIXES.md`。**合并顺序：先反重力、后 dsh**（dsh 使用 v36 迁移，CI 的零跳过门禁依赖本侧 E2E 修复）。
- 原则：先修可被利用的身份漏洞，再修测试和前端问题；不得为赶进度削弱断言、放宽鉴权或删除回归测试。

## 共享契约（与 dsh 任务书一致）

### C1 迁移编号与合并顺序

- 反重力独占 **v35**：AAM 会话安全纪元及 MFA 轮换所需字段，可合并为一个迁移。
- dsh 独占 **v36**：QA/告警等后端修复所需约束；不得占用 v35。
- 先合并反重力，再合并 dsh。dsh 开工后如 main 已更新，应再次 `git merge main`；双方不得覆盖对方迁移。

### C2 QA/发布准入证据

- dsh 将严重漏洞豁免改为“具体 finding ID 对具体 finding ID”，并强制 UAT/gate/application/version/image_digest 精确绑定。
- 反重力前端不得继续只传计数或空 digest 来取得通过；按 dsh 的最终 DTO 展示未豁免 finding、证据不匹配和阻断原因。旧格式若需兼容，只能在严格模式下视为证据不足，不能当作通配符放行。

### C3 封网豁免

- dsh 封网提交与生产执行统一只接受：正式存在、`active`、未过期、编号和 ticket_id 均匹配的豁免。
- 反重力移除以任意文本编号取得放行的 UI 假设，接入正式豁免选择/申请状态；失效、过期、错误关联均显示真实阻断原因，不做伪成功回退。

### C4 E2E 与 CI

- 反重力负责确定性的账号/业务前置数据、修复桌面与移动端的异步竞态，并消除“没有数据就 skip”的假覆盖。
- dsh 在 CI 增加结果门禁：Playwright `failed=0` 且非预期 `skipped=0`；仅列出不执行不算通过。
- 测试账号必须是一次性临时数据，口令由全局夹具生成或通过 CI 环境注入，不得提交真实口令，不得修改共享 admin 口令。

## 任务卡

### A-57（P0）任何 viewer 可读取并 replay 管理员 SSO Cookie

**证据**：`backend/aam_portal/routes/sessions.py:297-321` 仅以 `get_current_user` 保护 `GET /aam/sessions`，向任意登录用户返回最近 100 条的原始 `session_id`；`backend/aam_portal/sso.py:88-107,110-119,132-152` 证明同一个值直接就是 `aam_sso` Cookie，校验时不绑定 IP/UA。`POST /sessions/{session_id}/revoke`（`sessions.py:324-333`）还把 bearer secret 放进 URL。低权限用户可据此接管仍有效的管理员 SSO。

**要求**：
- [ ] API 永不返回、记录或在 URL 中传递 `AamSession.session_id`。列表/撤销改用已有的数值主键 `AamSession.id`（`models.py:113-114`）或与 Cookie 无关的公开引用；前端会话列表同步改用该引用。
- [ ] 会话管理限制到既定安全角色；viewer 不得枚举他人会话。角色限制是纵深防御，不能替代移除 secret。
- [ ] 检查审计 detail、其他 DTO 和前端日志，确保没有把 Cookie/session_id 再泄露到这些位置。
- [ ] 回归：viewer 的列表响应不包含任何可用作 `aam_sso` 的值，不能枚举他人会话；admin 可用公开 ID 撤销目标会话；被撤销 Cookie 立即失效，其他会话不受影响。

### A-58（P0）改密/重置/禁用/降权后 SSO 与 OIDC Token 仍有效

**证据**：`services/password_lifecycle.py:92-99` 和 `api/users.py:187-209` 增加 `User.token_version`，但 `aam_portal/sso.py:132-163` 不检查它；`AamSession`（`models.py:108-129`）没有安全纪元。`oidc_tokens.py:290-328` 的 userinfo 在 SID 对应行不存在时甚至仍返回旧 claims，且不加载当前用户；`:331-379` 的 introspection 同样不检查 token_version/is_active/当前 role。

**要求**：
- [ ] 用 v35 给 AAM 会话记录签发时的 `user_token_version`；SSO 与 OIDC 会话创建都写入。旧行按安全默认失效并明确强制重新登录，不得把 NULL 当成永远有效。
- [ ] SSO、userinfo、introspection 统一 fail-closed：SID/会话必须存在且 active，用户必须存在且 active，token_version 必须一致；角色发生变化时旧 token/session 不得继续沿用旧权限。
- [ ] 改密、管理员重置、禁用、角色变更走同一撤销/纪元判断；不得只吊销 RP refresh token 或只关闭 WebSocket。
- [ ] 回归矩阵覆盖：自助改密、强制改密、管理员重置、禁用、降权。旧 SSO 不能换码，userinfo 返回 401，introspect 返回 `active:false`；新登录正常。

### A-59（P1）高危角色 MFA 策略被既有 SSO 和强制改密流程绕过

**证据**：正常密码登录使用 `evaluate_login_mfa_policy` 并阻断高危未绑定用户（`oidc_authorize.py:290-340`），但既有 SSO 分支 `:136-148` 只看全局 `mfa_required`；强制改密在 `:294-315` 先于高危阻断返回，`/oauth/change-password` 又在 `:469-493` 重复较弱判断，随后 `:512-543` 直接签发 SSO 和授权码。

**要求**：
- [ ] 所有登录/续期/强制改密路径统一复用 `evaluate_login_mfa_policy`，不得再复制一套只检查全局开关的逻辑。
- [ ] 高危未绑定用户在强制改密分支前即被阻断；已有但未验证 MFA 的 SSO 必须重新完成 TOTP，不得签发新 code。
- [ ] 覆盖全局 MFA 开关 × 高危策略 × 已绑定/未绑定 × 既有 SSO/强制改密；浏览器验证真实表单和 Cookie/code 序列。

### A-60（P1）MFA 重新绑定无需再认证且会立即清掉旧因子

**证据**：`aam_portal/routes/audit_users.py:100-129` 仅凭 bearer token 就覆盖已有 `secret_encrypted` 并清零 `confirmed_at/last_used_step`；相比之下解除绑定在 `:154-181` 要求当前密码。被盗 token 可用于替换或削弱受害者 MFA。

**要求**：
- [ ] 区分首次绑定与已确认因子的轮换。轮换要求近期密码认证 + 当前 OTP，或走单独受控的管理员恢复流程。
- [ ] v35 可增加 pending secret 字段：新因子验证成功前，旧已确认因子保持可用，不得提前清空 secret/confirmed_at/last_used_step；完成后撤销旧会话。
- [ ] 回归：无再认证的重复 enroll 不改变任何旧凭据；错误旧 OTP 被拒绝；新因子确认前旧 OTP 仍可用，确认后按设计轮换；全过程有审计且不记录 secret/OTP。

### A-61（P1）OIDC 授权码与撤销端点三项协议缺陷

**证据**：
- `oidc_tokens.py:155-189` 允许省略 `redirect_uri`，从而跳过精确比对。
- `:183-208,279` 先读后写 `consumed`，无原子占用，并发请求可重复兑换同一 code。
- `:405-417` 在验证 token 是否属于当前 client 之前就 `_revoke_jti`，client A 可吊销 client B 的 token，且会话状态与 JTI 状态不一致。

**要求**：
- [ ] authorization_code 兑换强制非空 `redirect_uri` 并精确匹配；缺失/不匹配不消费 code。
- [ ] 用数据库条件更新/行锁实现 `WHERE consumed=false` 的原子占用，只有胜者创建 AAM 会话和 token；SQLite/PostgreSQL 均有并发回归。
- [ ] 任何状态修改前验证 `aud`、SID 与已认证 client 的归属；跨 client 撤销保持幂等响应但不得修改 JTI 或会话。
- [ ] 测试：两个独立 DB session 同时兑换只得到一个 200；跨 client 撤销后 B 的 userinfo/introspect 仍有效，同 client 撤销仍有效。

### A-62（P2）`DEV_AUTO_APPROVE` 危险测试钩子隔离

**事实边界**：`oidc_authorize.py:117-134` 在显式开启时会按调用者给出的 username/role 签发真实 code；默认关闭（`config.py:270-276`）且生产启动拒绝（`:476-500`），所以**不是默认生产漏洞**。但非生产共享监听环境一旦开启，仍是可远程利用的认证旁路。

**要求**：仅在 loopback 请求和明确的专用测试 client 上允许该钩子；非 loopback 即使 flag 开启也拒绝。保留 flag-off 和生产拒绝测试，文档标明不得用于共享开发/演示环境。

### A-63（P1）Vitest/Playwright 当前实测不稳定且存在假覆盖

**实测证据（main@7892aa2）**：
- 静态前端门禁通过，但 `test:coverage` 为 **55 文件/286 用例通过，1 文件/1 用例失败**：`frontend/tests/dev-release-hub.test.ts:532` 在 30s 超时，单测单独运行 127ms 通过；多份“通过”的 spec 仍输出真实 `localhost:3000 ECONNREFUSED`。
- 临时五进程真实 Playwright：无凭据时 6 passed/32 skipped；配置 admin 后 **24 passed/13 skipped/1 failed**。移动端场景 17 在 `frontend/e2e/subsystems-smoke.spec.ts:314` 期望“申请理由”却得到“请选择目标业务系统”。
- CI 仅提供 admin（`.github/workflows/ci.yml:130-138`），viewer/auditor 用例必跳过；无变更单、未读消息、第二 SSH 主机或个人授权时也直接 skip（`subsystems-smoke.spec.ts:146,192,220,271,338`），不同 worker 共享数据还会相互影响。

**要求**：
- [ ] 修复 Vitest 的异步等待、状态泄漏和未 mock 请求；禁止用增大超时或忽略网络错误掩盖。完整 coverage 连续两次稳定通过，测试不得访问真实 `localhost:3000`。
- [ ] E2E 全局夹具用现有 API 创建独立 viewer/auditor 与每项所需业务数据；桌面/移动端不得竞争同一条申请、未读消息或授权。
- [ ] 场景 17 先等待应用选项加载并明确选择应用，再验证空理由；不得把合理的应用必填校验改成宽松断言。
- [ ] 按 C4 消除非预期 skip，增加 A-57/A-58 的真实浏览器回归；不得修改共享 admin 口令。
- [ ] 验收报告列实际 passed/failed/skipped，不允许只贴 `--list` 的 38。

### A-64（P1）ECharts 已知 XSS 公告升级

**实测**：`npm audit --omit=dev --audit-level=high` 报告 `echarts <6.1.0` 的 moderate XSS（GHSA-fgmj-fm8m-jvvx），修复需 6.1.0 主版本升级。不得直接 `npm audit fix --force` 了事。

**要求**：核对当前 tooltip/富文本输入路径，升级到已修复版本并处理 API/类型变化；保留按需加载。vitest、五套 build、真实浏览器逐图检查（含非空 canvas、tooltip、Mermaid 共存、CSP 无命中），再复查 npm audit。若确认某利用路径不可达可降风险描述，但不能据此继续保留有公告的运行依赖。

### A-65（P0）服务门户提交必 422，状态/进度真实响应被错误映射

**证据**：`frontend/src/api/round3Subsystems.ts:196-203` 和 `ServicePortalView.vue:27-32,71-83` 发送 `request_type:"env"`、`product_line`、`detail`；严格后端 DTO 要 `environment/reason/environment` 及类型字段并禁止额外字段（`service_portal/router.py:69-70,145-185,558-580`）。状态后端返回 `name`、`red/yellow/green`、嵌套 `sla`，前端却读 `service_name/healthy/degraded/outage/sla_30d_pct`；请求列表的 `application_*/progress` 也被错读为 `product_line/stages/current_stage_index/requester`。

**要求**：按后端 canonical DTO 做 adapter 和表单映射，覆盖 environment/permission/release-window；用真实响应 fixture 渲染应用名、健康、SLA 和 progress。不得通过放宽后端 `extra="forbid"` 或继续显示 `source=live` 的空假数据来验收。组件测试必须提交有效 payload 并验证所有字段。

### A-66（P0）交接班创建必 422，记录空白且签收按钮越权显示

**证据**：`round3Subsystems.ts:338-344`/`ShiftHandoverPanel.vue:47-51` 发送 `shift_name/incoming_user/summary`，后端只接受 `incoming_operator/notes/shift_date`（`obs_collab/handover.py:547-557,582-597`）。响应的 `outgoing_operator/incoming_operator/counts/object summary` 与前端字段不符（`:372-397`），导致 `[object Object]`/undefined；`:500-507` 只允许指定 incoming operator 签收，UI 却向所有人显示按钮（`ShiftHandoverPanel.vue:137-143`）。

**要求**：映射真实请求/响应，按当前用户和记录状态控制签收入口，403 不能当成功。浏览器验证 A 创建、指定 B 签收、其他操作员无签收动作；counts 和结构化 summary 均正确展示。

### A-67（P0）DR/BCM 硬编码 execution=1、step=undefined，可能操作错误演练

**证据**：`round3Subsystems.ts:233-250` 默认执行 ID 1，`DrBcmPanel.vue:61-94` 按钮不传选中 execution；step 调 `executeDrBcmStep(step.id)`，后端 step 没有 id，实际要 1-based `step_index`（`dr_bcm/routes/executions.py:213-240`）。目标响应 `code/application/application_name/system_tier/rto_seconds/rpo_seconds` 也被错读。

**要求**：建立 target → runbook → execution 的真实选择链，advance/rollback/report 全部使用当前 execution 的数字 ID 和当前 step index；禁止任何默认 1/undefined。非 running execution 不得变更。回归用 execution 42 证明所有请求只打 42，覆盖 planned/completed 阻断及目标字段。

### A-68（P0）SSH 录像回放 `/undefined/replay`，活跃会话/WORM 字段错位

**证据**：后端录像给 `session_id/asset_name`，没有 `id/hostname/duration_seconds`（`services/session_recording.py:28-50`），`ComplianceAuditWorkbench.vue:74-81,228-232` 却用 `rec.id`。活跃会话没有 `hostname/client_ip`（`services/ws_registry.py:88-109`），WORM 返回 `archive_sha256/error` 而 UI 读 `digest/detail`（`api/compliance.py:204-232`）。

**要求**：按真实 DTO 映射并用 `session_id` 回放；活跃会话只展示实际存在字段或补充有权限的后端 DTO（不得凭空编造）；WORM 成功显示 archive_sha256，失败显示真实 error。测试真实 session_id、成功/失败核验和活跃会话 fixture。

### A-69（P0）ITSM 豁免/复盘表单必 422，失败变更又被映射回草稿

**证据**：`ChangeWorkflowExtras.vue:56-61,150-168` 把 `selected.cr_number` 字符串传给要求整数 `ticket_id` 的后端（`itsm_hub/routes/change_center.py:136-140,715-723`），切换 CR 还不刷新；默认复盘 `outcome=resolved` 不在允许集合（`:52-55,113-125`）。执行失败的后端 `status=failed`（`:595-612`）不在 `itsm.ts:39-42,282-292,358-370` 枚举中，未知值回退 draft，展示错误操作。`configureChangeApprovals` 还发送裸数组而后端要 `{stages:[...]}`（`itsm.ts:697-699`）。

**要求**：豁免使用 `selected.id` 并满足 C3；切换 CR 重置/重填表单。复盘默认值改为后端允许且语义正确的 outcome；failed 保留为 failed 并进入复盘流程。修正或删除 dormant helper，不能留一个调用即 422 的导出。测试默认提交、切换 CR、失败状态动作和审批链 payload。

### A-70（P1）auditor/sec_admin/sys_admin 被前端降级成 viewer

**证据**：`stores/auth.ts:11,41-54` 和 `api/types.ts:1-2` 只识别 viewer/operator/admin，其他后端合法角色落到 viewer；后端明确支持 auditor/sec_admin/sys_admin（`core/security.py:460-477`）。这些派生标志控制 audit workbench 和 secrets 入口（`AamPortalView.vue:51-53,213-217`、`ComplianceAuditWorkbench.vue:19-22`）。

**要求**：建立单一后端角色/triad_role 映射，前端 guards 与服务端授权语义一致，未知角色 fail-closed 而不是冒充 viewer 文案。逐角色测试 login/refresh/workbench/secrets，启用真实 auditor E2E；前端显示权限不能替代后端鉴权。

### A-71（P1）FinOps 成功响应被丢弃，页面标 live 却全空

**证据**：`round3Subsystems.ts:127-134,401-424` 期望 `capacity_points/scaling_suggestions/idle_assets/cost_allocation`；后端 forecast 返回 `items/high_water_alerts`（`finops/analyzers/capacity.py:284-319`），成本返回 `by_department/by_application`（`cost.py:272-317`），僵尸资产返回 `asset_id/applications/matched_rule`（`zombies.py:82-97,140-151`）。

**要求**：逐一映射 forecast、建议、成本和 idle assets 的真实字段，使用稳定 asset_id，展示应用与命中规则；真实 fixture 下各面板非空，空数据与映射错误不得都显示为“暂无”。

### A-72（P1）两个危险/误导性前端状态：TOFU 选项与 capability 失败假扮 simulation

**证据**：`InfraHostModal.vue:108-114` 仍可选 `auto`，但 create/update 都明确拒绝（`infra_ops/routes/hosts.py:77-89,119-131`）。`stores/capabilities.ts:18-44` 把任何 capabilities 请求错误写成 `registry_mode=simulation, loaded=true`，随后展示“演练模式”并启用示例动作（`QaSecondaryDiffPanel.vue:81-101`、`DevReleaseHubView.vue:130-135`）。

**要求**：移除/禁用 auto 并解释安全指纹流程；capabilities 分为 loading/loaded/error，错误显示“能力未知/不可用”，禁止 simulation-only 动作，不得假装已确认 simulation。测试全部可选主机策略和能力成功 simulation/Harbor/失败三态。

### A-73（P1）统一收件箱深链到错误 tab/记录，点击后还已标记已读

**证据**：后端 release approval 链到 `tab=workbench&approval=...`（`itsm_hub/routes/inbox.py:138-151`），`DevReleaseHubView.vue:55-84` 不识别该 tab/approval，落 QA diff；ITSM 的 change/cr 参数（`inbox.py:63,106`）未被 `ChangeRequestPanel.vue:88,120-130` 使用，只选第一条；alert 链到规则管理而不是对应 AlertEvent 认领（`:154-177`）。

**要求**：定义并统一 canonical deep-link，目标页解析 tab + resource ID 并选中准确工作流；无效 ID 显示明确错误，不得悄悄选第一条或别的 tab。逐类点击真实 inbox item，先断言目标资源/动作，再验证已读持久化。

### A-74（P2）前端可维护性、可访问性与文案/死代码收尾

- **契约门禁外的调用**：`tests/test_frontend_api_contract.py` 当前不扫 Vue；配合 dsh D-82 修正 `AuthImage.vue:32`、`AppCenterView.vue:112`、`AuditView.vue:125` 等调用的 method/DTO fixtures，不能靠路径存在就认定表单可用。
- **不可访问 modal**：`InfraHostModal.vue:35-47,132-139`、`ObsShiftModal.vue:21-34,68-73` 等自定义 `role=dialog` 缺 focus 初始位置、focus trap、Escape、焦点恢复；统一复用 BaseModal 并扫描 infra/obs 同类 wrapper。
- **死/ dormant 导出**：`aamPortal.ts:156,277,306` 的零消费者导出及 A-69 的审批 helper 要删除或真正接线，不得只为契约表保留。
- **陈旧/营销文案**：`AamSsoTab.vue:119-123` 与后端 `password_rotation_enforced=True`（`governance.py:165-184`）不一致；`metrics.ts:212` 的“发布全景占位”改诚实 empty/unavailable。精简 `obsFormat.ts:45-62` 和 `CollabDetailPanel.vue:147`，但保留 AAM 数据来源 badge 与 RBAC 未强制安全提示，不能为“去 AI 味”隐藏事实。
- **正式模块命名**：`api/round3Subsystems.ts` 已 435 行且跨 portal/DR/PAM/handover/topology/AIOps/FinOps，按域拆分并更新 importer；dsh D-82 同步契约扫描映射。
- **UI 设计文档**：`docs/UI_DESIGN_V3.md:3-4` 删除无产品价值的设计代号/外部工具 conversationId；`UI_DESIGN.md` 已标历史，不必为风格而删除。
- **AAM N+1**：`backend/aam_portal/routes/governance.py:125-161` 保存 RBAC 时逐项查询，批量预取 keyed rows 并加 SQL 计数回归。
- **大 lazy chunks**：本轮 build 的 elk 约 1.52MB、mermaid core 683KB、cynefin 656KB、ECharts 580KB；先测路由实际加载，不为消警告盲目拆包或提高阈值，避免首屏/同 tab 不必要加载。

### A-75（P2）交付门禁与回归证据

- [ ] 每项先写能复现旧缺陷的测试，再实现；提交按任务卡拆分，不 push、不动 main、不部署。
- [ ] 实测 `ruff check backend/aam_portal tests/test_aam_*.py`、相关 AAM pytest；前端 `type-check/lint/lint:css/format:check/test:coverage/build` 全绿。
- [ ] Playwright 在临时五进程上跑完整 desktop/mobile，贴实际 passed/failed/skipped；A-57/A-58 给真实 Cookie/code/token 序列，禁止只测函数。
- [ ] 五套 dist、ECharts 图表与 CSP 做真实浏览器验证；数据库只用临时目录，报告真实 DB mtime 未变。
- [ ] 交付表逐项列 A-57..A-74 的 file:line、测试、遗留限制；没有完成的卡必须明确标注，不得改任务书勾选代替实现。

## 边界与既有回归

- 可写：`frontend/**`、`backend/aam_portal/**`、`tests/test_aam_*.py`（可新增/修改本侧用例）、`docs/UI_DESIGN*.md`、`docs/FRONTEND_ROUTE_MAP.md`、`docs/ui-review/**`、`docs/screenshots/**`；仅 A-58/A-60 可在 `backend/core/migrations.py` 增加 **v35** 及对应迁移测试。
- 不得修改：`backend/**` 其他目录、`tests/**` 其他文件、`deploy/**`、compose、CI、README/CHANGELOG、dsh 所有任务卡文件。`ops_control_center` 外层目录及个人文件不在本分支清理范围。
- 不得回退：MFA/TOTP 反重放、OIDC PKCE、强制改密、双人复核、下载/WS 票据、会话撤销、AAM secrets 只读 DTO、审计哈希链、既有五子系统可达性和渠道 masked form。
- 禁止新增 `v-html/innerHTML/@ts-ignore/console.log`，禁止新增运行时外链依赖；禁止用放宽 Pydantic `extra`、降低角色校验或删除测试来通过。
