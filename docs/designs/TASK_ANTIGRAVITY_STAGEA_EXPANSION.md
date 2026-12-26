# 阶段 A 扩张任务书 — 反重力（A-76..A-79 + A-83/A-84 阶段 A 范围）

- 日期：2026-12-26
- 所属分支：`feat/standalone-antigravity`；工作区：`E:\ops_control_center\worktrees\antigravity`
- 开工基线：`main@b714b90882614a41137f5f7bd328fd2a3acd398e`（编排已将分支 fast-forward 到该点；开工时核对 `git log -1`；未跟踪 `frontend/coverage/` 不得提交）。
- 背景：Round-7（A-57..A-75 / D-66..D-87）已合并 main 且全门禁绿灯（Playwright 48/48 零跳过、Vitest 331 全过 86.2%、五 dist 构建全过、五进程 smoke 70/70）。2026-12-24 总纲提示词的阶段闸门已满足，本任务书为**阶段 A 开工书**，取代总纲提示词中"仅允许设计"的限制。
- 阶段 A 范围：**新 itsm 宿主前端壳与共享装配 + AAM IGA/机器身份/第三方治理 + 统一工作流与通知中心前端 + ITSM MVP 前端闭环**。对应 dsh 任务书 `TASK_DSH_STAGEA_EXPANSION.md`（D-88/D-89 + D-94/D-95/D-96）。
- **轮内顺序（本轮特有，必须遵守）**：
  1. 先做 **A-77**（AAM 自足，不依赖 dsh）与 **A-76** 的设计文档、共享装配抽取、itsm 应用骨架——此阶段不得在 UI 暴露 itsm 切换入口（避免死链）。
  2. 待 dsh 在 `feat/standalone-dsh` 提交 D-88/D-89 交付后，本地 `git merge feat/standalone-dsh` 获取后端，再实装 **A-78/A-79**、六宿主注册与浏览器验收。
  3. dsh 未交付前，A-78/A-79 只允许契约设计、类型与单元级测试（mock 仅限单元测试，不得宣称浏览器完成或真实后端验收）。
- **本轮不做**：A-80..A-82（SecOps/批量调度/MFT/现有中心扩展，阶段 B/C/D 另行下发）；不迁移既有审批流到工作流引擎（dsh 域）；不建平行 Incident/Change/CMDB/Alerts 页面。
- 原则：真实 API 驱动一切页面；无配置/无数据/无权限/请求失败必须是可区分状态；禁止静态卡片、伪造进度、未知状态回退；显式 `unconfigured` 是诚实设计，不伪造 provider 成功。

## 共享契约（与 dsh 任务书逐字一致）

### C1 第六宿主、权威边界与注册分工

- 新宿主身份块（双方不得另起名称）：
  - 后端模块：`backend/itsm_hub/main.py`（包内新增 main，uvicorn 目标 `backend.itsm_hub.main:app`）；契约测试宿主键 `itsm_hub`。
  - 前端应用：`frontend/apps/itsm`（App.vue/index.html/main.ts/router.ts），构建产物 `frontend/dist/itsm`，子系统键 `itsm`，系统名 "ITSM 服务管理中心"，AAM code `ITSM-HUB`。
  - 本地：`http://itsm.localhost:8186`（local_subsystems offset 5，端口基 8181）；生产：`itsm.<domain>`，loopback `127.0.0.1:8186`。
  - AAM 客户端：`bank-itsm-service-hub`；密钥 env `ITSM_AAM_CLIENT_SECRET`；redirect `<origin>/api/v1/auth/aam/callback`；前端构建参数 `VITE_ITSM_URL`。
- 权威迁移：ITSM 权威写路由从 release-audit 迁到 itsm 宿主（现状：`backend/release_audit_hub/main.py:94-96` 是唯一权威写挂载）。release-audit 保留其发布合规域（ReleaseProductionApproval、QA gate、WORM 等不动），摘除 ITSM 写挂载；其余五宿主+单体维持只读+个人收件箱回执（Round-7 D-81 语义不变）。跨宿主 resolved OpenAPI diff 中 release-audit 的写路由移除是**计划内移除**，登记契约测试允许清单（含到期纪律）；其他宿主零移除。
- 注册分工：反重力改 `frontend/**`（vite VALID_APPS、build-all APPS、package.json build:itsm、subsystems.ts、前端测试与 e2e fixtures）；dsh 改 deploy/compose/CI/env/契约测试与后端（详见 D-89 注册清单）。
- 轮内顺序与合并：合并顺序仍**先反重力、后 dsh**。轮内依赖（A-78/A-79 需要 D-88/D-89 的后端）：dsh 提交 D-88/D-89 交付后，反重力在本地 `git merge feat/standalone-dsh` 获取后端再实装前端并做浏览器验收；反重力在该合并后不得修改 dsh 名下文件。dsh 最终合并时吸收集成修正：契约测试 HOST_SPECS 第 7 宿主、MODULE_HOST_MAP（含 itsm.ts 再归属与新模块映射）、smoke 计数、`tests/test_migrations.py` pin 统一到 v39、`generate_data_model --check` 与 `docs/DATA_MODEL.md` 重生成。E2E/契约夹具中 ITSM 数据创建从 release-audit 切到 itsm 宿主。

### C2 迁移编号

- **v37 反重力独占**（AAM audience 支持/服务账号/IGA/第三方治理）；**v38 dsh 独占**（工作流/领域事件 outbox/死信/通知订阅偏好摘要/主数据登记表）；**v39 dsh 独占**（ITSM MVP：问题/已知错误/SLA/知识/改进项）。
- `backend/core/migrations.py` 双方只允许**追加**（新 `_m0XX` 函数 + MIGRATIONS 元组项），不得改动对方条目；升级库必须连续应用 37→38→39。v40+ 未编排分配不得占用。
- `tests/test_migrations.py` 的 36 pin：各自分支先更新到自己的头（反重力 37 / dsh 39），dsh 合并时统一解析为 39；`generate_data_model --check` 门禁与 `docs/DATA_MODEL.md` 由 dsh 在合并树重生成（当前 pin 102 表/1290 字段）。

### C3 契约与命名（前端 API 模块 → 宿主）

- `frontend/src/api/itsm.ts`（既有）：共享只读+个人回执 → 全部独立宿主。
- `frontend/src/api/itsmPortal.ts`（新）：ITSM 工作台写面与专有读面 → 仅 `itsm_hub`。
- `frontend/src/api/workflowCenter.ts`（新）→ 仅 `itsm_hub`；`frontend/src/api/notificationCenter.ts`（新）→ 仅 `itsm_hub`。
- `frontend/src/api/aamIga.ts`（新）→ 仅 `aam_portal`。
- 反重力不得修改 `tests/test_frontend_api_contract.py` 与 `tests/test_frontend_dto_contract.py`；新模块映射与 itsm.ts 再归属由 dsh 在合并提交完成（round-5 secrets.ts 先例）。反重力分支上契约扫描对"新模块未映射"的红灯属**预期**，必须在交付报告中列明（round-5 处理先例），其余测试不得因此放宽。
- 状态机固定：Problem `new → assessing → root_cause_known → change_in_progress → resolved → closed`（重开必须记录原因+审计）；KnownError/Knowledge `draft → in_review → published → retired`。
- 机器凭证：aud 必须显式命名目标宿主（服务账号不得沿用 aud=client_id 现状，见 `backend/aam_portal/routes/oidc_tokens.py:317`）；短期、可轮换/撤销（epoch 语义）；relying-party 每请求校验 aud/scope/exp/撤销，未知一律 fail-closed。

### C4 数据所有权与安全

- itsm 宿主独占 ITSM 领域写 API；工作流/通知/主数据后端模块归 dsh（建议 `backend/workflow/**`、`backend/notification_center/**`），Stage A 其 API 只挂 itsm 宿主；AAM IGA 归 aam 宿主。共享物理 PostgreSQL ≠ 共享写所有权，禁止跨中心写对方表。
- 现有 Incident/Change 唯一权威模型不另建平行表；Problem/已知错误/SLA/知识/改进项为 v39 新表；跨域只保存稳定 ID 引用与证据摘要；ITSM 不得执行生产命令，发布/生产域保留本地硬门禁。
- 新表 demo 数据仅在 `OPS_SEED_DEMO=true` 时种子，默认安装零数据；`prod_readiness` 演示残留扫描覆盖新表。
- 秘密只存 provider 引用/版本/指纹，不在 DTO/事件/审计/浏览器传明文；新集成一律 correlation_id、幂等键、outbox、重试与死信；工作流只编排、不可用或响应不明确时 fail-closed；SoD/双人复核/JIT/正式 break-glass/过期撤权适用。

### C5 验收与证据

- 真实六进程栈（8181..8186）+ 真实 PostgreSQL/Redis 条件下验证；无 Docker/PG/Redis 时必须披露未执行，不得以 SQLite/静态检查冒充。
- 浏览器逐 tab、逐主要写动作（创建/审批/执行/失败/恢复/刷新/退出）；fail-on-unexpected-network；Playwright 非预期 skip 即未完成；检查控制台/CSP/失败请求/真实 DTO/深链/下载/ws-ticket/敏感字段泄漏。
- 故障注入至少覆盖：DB/Redis/AAM JWKS/provider 不可用、重复消息、并发审批、进程崩溃、超时 unknown（不得盲目重试造成重复副作用）、恢复重放。
- 每卡独立提交 + 实测数字（Ruff/mypy 分诊 Bandit/全量 pytest coverage/前端全门禁/六 dist/Playwright），不得照抄历史数字；外部 provider 未实测明确列为未验收。

## 任务卡

### A-76（P0）目标架构、新宿主前端壳与共享装配

**证据**：
- 五应用均为 4 文件包（`frontend/apps/{aam,dev-release,release-audit,infra,obs}/{App.vue,index.html,main.ts,router.ts}`）；共享装配 `frontend/src/appBootstrap.ts:12-57`（redirectToAamLogin/installAamGuard/installBusinessSsoGuard/MountSubsystemAppOptions）与 mount :148-186；aam 是唯一 `isAam` 应用（`frontend/apps/aam/main.ts:1-8`）。
- 双壳并存：`frontend/src/components/BankSubsystemShell.vue:38-54`（aam/dev/audit；消费先例 `frontend/src/views/subsystems/AamPortalView.vue:121-132`）与 `frontend/src/components/BankOpsShell.vue:34-49`（infra/obs）；切换器来自 `frontend/src/config/subsystems.ts:25-71,92-100`（getSubsystemList/navigateToSubsystem/buildSubsystemUrlWithContext）。
- 构建面：`frontend/vite.config.ts:5` VALID_APPS、`frontend/scripts/build-all.mjs:7` APPS、`frontend/package.json:9-14` per-app build scripts、输出 `frontend/dist/<app>`（vite.config.ts:15,26）；dist 缺失时宿主 503（`backend/services/subsystem_hosting.py:234-279`）。
- 前端测试 pin 五应用：`frontend/tests/releaseNav.spec.ts:26-28`（键与 clientId 恰为 5）、`frontend/tests/standaloneApps.spec.ts:138-155`（默认 URL 恰 5 条）、`frontend/e2e/fixtures.ts:7-13`（SUBSYSTEMS 5 origins）。

**要求**：
- [ ] 设计文档 `docs/designs/bank-itsm-service-hub/`（沿用 bank-* 目录先例）：目标架构图、前端路由/宿主映射、角色矩阵、DTO 清单、事件清单、威胁模型、新能力与现有模块的迁移关系（含 release-audit 应用迁出 ITSM 写面的清单）。
- [ ] 抽取共享装配：shell、AppSwitcher、用户菜单、inbox 深链、错误/空态、BaseModal、API client 的可复用装配，不复制整份应用；itsm 应用不得分叉第三套壳（复用 BankSubsystemShell 或抽取后的共享装配）。
- [ ] `frontend/apps/itsm` 4 文件包 + `installBusinessSsoGuard` + `ItsmServiceHubView`（系统名 "ITSM 服务管理中心"，code `ITSM-HUB`）：lazy routes、移动 390×844、统一版本与健康状态、匿名跳 AAM 登录返回。
- [ ] 注册（反重力名下文件）：`vite.config.ts` VALID_APPS、`build-all.mjs` APPS、`package.json` `build:itsm`、`subsystems.ts` itsm 条目（`VITE_ITSM_URL` 默认 `http://itsm.localhost:8186`、clientId `bank-itsm-service-hub`、code `ITSM-HUB`）、前端测试与 e2e fixtures 更新为 6。**切换入口仅在六进程栈可用（已合并 dsh D-89）后启用**；未启用前 UI 不得暴露 itsm 死链。
- [ ] ECharts 按需注册与既有 chunk 契约照旧（禁止整包 import）；Mermaid/CSP 用法不违反 strict-style CSP（2026-12-19 CSP 教训）。
- [ ] dsh 未交付期间 itsm 应用可先行开发视图骨架与单元级测试；`install_subsystem_frontend` 503 行为不作为前端门禁失败。

**验收**：
- [ ] 六进程栈：匿名访问跳 AAM、登录返回、全局退出联动、SSO 会话隔离（沿用 round-7 SSO 用例模式，新增 itsm 宿主）。
- [ ] 旧五应用路由/产物零回归（dist diff + 既有 Playwright 全绿；入口 chunk 体积前后对比报告，不无故增大）。
- [ ] 实测六 dist 构建成功 + `build-all` 产物完整性校验 + 390×844 截图。

### A-77（P0）AAM IGA、机器身份与第三方访问治理（v37）

**证据**：
- `backend/aam_portal/models.py:10-29` AamOidcClient 无 audience 列；`routes/oidc_tokens.py:317` aud 直接铸成 client_id；无服务账号/机器身份表（aam_portal/models.py 全量清点）；introspect/revoke/JWKS 已有（`routes/oidc_tokens.py:416,476,126-136`）；审批委托 `models.py:222-231`；v35 会话安全纪元与 MFA 轮换已落地（A-58/A-59/A-60）；A-57 纪律：不向 viewer 泄露可重放凭证、不返回 raw session_id。
- 外包/第三方、入转离、权限复核、合同到期撤权目前零表零界面。

**要求**：
- [ ] v37 服务账号/机器身份：责任人 owner、scopes、**显式 audiences**（aud=目标宿主，不得沿用 client_id 充当）、短期 TTL、轮换 staged-cutover（A-60 先例：确认前不破坏旧凭证）、撤销、last_used_at、状态；签发/轮换/撤销 API 与 AAM 控制台 UI；任何接口不得返回可重放的秘密列表（A-57 纪律），只返回引用/版本/指纹。
- [ ] `AamOidcClient` 增 audience 支持（v37），人员客户端默认 aud=client_id 兼容存量。
- [ ] 人员入转离（JML）：申请-审批-生效状态机与界面（无 HR 系统时以申请驱动，诚实标注）；入职建号/转岗调权/离职撤权对 SSO/OIDC fail-closed（v35 纪元语义）；若复用 dsh 工作流引擎 API 需待 D-88 交付，否则先 AAM 内建状态机+审计并在报告列为迁移候选。
- [ ] 权限复核/recertification：campaign（范围、复核人、期限、结论、逾期未复核的处理），复核结论生效走既有 RBAC/权限面，不另造权限存储。
- [ ] 第三方访问治理：组织/人员/合同/担保人、访问时间窗、合同到期自动撤权（到期即禁用，SSO/OIDC 立即失效）；外包账号必须有到期时间与责任人。
- [ ] Secrets/PKI 仅 AAM 扩展面：保持 A-45 只读台账边界；候选版本/受控提升/观察期/吊销等治理 UI 依赖 dsh secrets_center 版本化后端，属跨线需求**写入交付报告**（本轮不擅自扩 dsh 域）。
- [ ] 与 dsh 校验器的契约测试对接：audience/scope/过期/撤销各状态由 dsh 消费侧覆盖，AAM 侧提供签发正确性测试。

**验收**：
- [ ] 真实浏览器：服务账号创建→签发→轮换（旧凭证失效前 staged）→撤销→旧 token fail-closed；第三方合同到期自动撤权即时生效。
- [ ] viewer/operator/admin/auditor/sec_admin/sys_admin 六角色服务端 401/403 双验证（前端隐藏不算数）。
- [ ] 无 Vault/CA/HSM 环境显示 honest `unconfigured`；不伪造 provider 成功；不泄露任何明文秘密。

### A-78（P1）统一工作流与通知中心前端（itsm 应用）

- 工作流中心：定义列表、只读版本、实例时间线、当前节点、审批意见、委托/撤回/超时与失败原因展示；审批动作显示**真实服务器决策**，不以本地状态假装成功；自审、越权、重复决策（409）、工作流不可用均可见且 fail-closed。
- 通知中心：按事件/严重度的订阅、渠道、免打扰、值班代理、即时/摘要选择、投递记录与失败原因；秘密/敏感内容默认脱敏。
- 依赖 dsh D-88 API（模块名按 C3：`workflowCenter.ts`/`notificationCenter.ts`）；dsh 未交付前只做契约设计与单元级测试，mock 仅限单元测试。
- 验收：会签/或签/委托/超时各至少一条真实浏览器流程；用户偏好跨刷新保留；digest 预览不泄露原事件敏感字段；无权限/状态冲突/引擎不可用有明确可见状态，不悄悄回退。

### A-79（P1）ITSM MVP 前端闭环

**证据**：
- ITSM 写面 UI 现在只在 release-audit 应用（`backend/release_audit_hub/main.py:94-96` 注释 "the only standalone host with the full change/incident write UI"）；`frontend/src/api/itsm.ts` 当前映射全部五宿主（round-7 契约 `:1189-1196`）；变更日历/多级审批/豁免 UI 为 round-5 A-46 + round-7 A-69 契约（豁免 ticket 数值 ID、failed 不回退 draft）；inbox 深链 A-73 先例（深链到准确 tab/resource/action）。

**要求**：
- [ ] 迁移变更/事件写面 UI 从 release-audit 应用到 itsm 应用（复用组件，不复制平行页面）；release-audit 应用保留发布合规面并移除已迁走的 ITSM 写面；`itsm.ts` 按 C3 拆分（共享只读 vs `itsmPortal.ts` 写面）。
- [ ] Problem 工作台：从事件创建问题、关联多事件、根因与证据记录、创建/关联既有变更（引用 ID）、执行引用查看、复盘、改进项跟踪；状态机按 C3；重开必须填写原因并展示审计。
- [ ] KnownError 与 Knowledge 工作区：审核/发布/退役经工作流引擎（会签/或签真实流程）；发布态只读快照。
- [ ] SLA 视图：业务日历、暂停原因、剩余时间、逾期、升级——基于后端 SLA 计算，禁止前端 wall-clock 直减；未配置 SLA 策略显示真实原因。
- [ ] 变更封板/豁免沿用 Round-7 契约（正式豁免、ticket_id 数值、过期阻断）。
- [ ] 主数据最小管理页：组织/供应商/服务目录真实 CRUD 与校验错误展示（应用管理沿用现有面，不重复）。
- [ ] 错误 ID/无权限/状态冲突不得悄悄选择第一条记录（A-69 纪律）；写动作二次确认。

**验收**：
- [ ] 真实浏览器闭环：事件→问题→变更→执行引用→复盘→知识，逐步刷新后仍存在，深链可达（A-73 标准）。
- [ ] viewer/operator/admin/auditor 服务端 403 验证；失败分支（重复决策 409、封板阻断、豁免过期重新阻断）有真实用例。
- [ ] release-audit 应用迁出后无死按钮/死路由（其保留面全绿）。

### A-83（跨阶段）可访问性、安全与真实浏览器门禁

- 所有新 modal 复用 BaseModal：焦点圈定、Escape、焦点恢复、键盘操作、390×844 移动适配。
- 新 role/scope 不得只靠前端隐藏按钮，必须服务端 401/403 双验证；未知角色 fail-closed。
- 逐 tab、逐主要写动作 Playwright：创建/审批/执行/失败/恢复/刷新/退出全覆盖；无数据不得 skip；fail-on-unexpected-network；非预期 skip 即未完成。
- 检查控制台、CSP 违规、失败请求、真实 DTO、深链、下载/ws-ticket、敏感字段泄漏；保留截图、网络序列与实际 passed/failed/skipped 数字。

### A-84（跨阶段）文档与交付门禁

- 更新 `docs/FRONTEND_ROUTE_MAP.md`（六应用）、`docs/designs/bank-itsm-service-hub/` 设计文档、UI 设计说明、应用切换说明与阶段 ADR；`docs/SUBSYSTEMS_GATEWAY.md`/README 宿主表归 dsh，不代改。
- 每卡独立提交/报告；实测 type-check、lint、lint:css、format:check、coverage、全部 6 个 app build、完整 Playwright——不得照抄历史数字。
- 每项给 file:line、真实请求/响应、浏览器证据、dist 变化与限制；未接真实外部 provider 的能力明确列为未验收；契约扫描红灯预期项按 C3 在交付报告中列明。

## 文件边界

- 可写：`frontend/**`、`backend/aam_portal/**`、对应 AAM 测试、UI/路由文档与设计文档；`backend/core/migrations.py` 仅允许追加 v37（协作例外）。
- 不得修改：itsm/workflow/notification/主数据后端（dsh 名下）、`tests/test_frontend_api_contract.py`、`tests/test_frontend_dto_contract.py`、deploy/compose/CI、`docs/SUBSYSTEMS_GATEWAY.md` 等运维文档。
- 不 push、不动 main、不部署、不操作真实 DB；未跟踪 `frontend/coverage/` 不提交；外层个人文件不处理。
- 跨线需求（如 Secrets 版本化后端、工作流 API 形态变更）一律写入交付报告由编排协调，不得代改对方文件。

## 交付门禁

- 每卡先补会失败的测试再实现，逐卡独立提交；dsh 依赖项未到位的卡按"轮内顺序"降级为设计/单元级并在报告标注。
- 前端全门禁实测：type-check、ESLint、Stylelint、Prettier、Vitest coverage（不低于现有 86.2% 基线，不降门槛）、六 dist 构建、完整 Playwright（六进程栈，零非预期 skip）。
- 交付报告：逐卡 file:line、真实请求/响应与浏览器证据、dist/chunk 变化、实测数字、限制与未执行项、契约扫描预期红灯清单、跨线需求清单。
