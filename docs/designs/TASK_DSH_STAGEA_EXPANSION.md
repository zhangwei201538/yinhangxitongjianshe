# 阶段 A 扩张任务书 — dsh（D-88/D-89 + D-94/D-95/D-96 阶段 A 范围）

- 日期：2026-12-26
- 所属分支：`feat/standalone-dsh`；工作区：`E:\ops_control_center\worktrees\dsh`
- 开工基线：`main@b714b90882614a41137f5f7bd328fd2a3acd398e`（编排已将分支 fast-forward 到该点；开工时核对 `git log -1` 与 worktree 干净）。
- 背景：Round-7（A-57..A-75 / D-66..D-87）已合并 main 且全门禁绿灯（1367 passed / 81.95%、Playwright 48/48 零跳过、Vitest 331 全过、五进程 smoke 70/70）。2026-12-24 总纲提示词的阶段闸门已满足，本任务书为**阶段 A 开工书**，取代总纲提示词中"仅允许设计"的限制。
- 阶段 A 范围：**共享集成/工作流/通知底座 + AAM IGA（反重力）+ ITSM MVP + 第六独立宿主**。对应反重力任务书 `TASK_ANTIGRAVITY_STAGEA_EXPANSION.md`（A-76..A-79 + A-83/A-84 阶段 A 范围）。
- **本轮不做**：D-90..D-93（SecOps/批量调度/MFT，阶段 B/C 另行下发）、不迁移既有 12 处手工审批流到工作流引擎（见 D-88）、不建平行 incident/change 表、不动 aether-api 退役结论、不安装备份 timers、不部署。
- 原则：先契约/迁移/威胁模型，再会失败的测试，再实现；不得用 mock 成功、静默降级或放宽断言换绿灯；显式 `unconfigured`/`simulation` 是诚实设计，不报成缺陷，也不得把未配置伪装成成功。

## 共享契约（与反重力任务书逐字一致）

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

### D-88（P0）共享集成、工作流、通知与主数据底座（v38）

**证据**：
- 无工作流通用模型：102 表中无 workflow_definition/instance（`tests/test_migrations.py` head=36）；v33 只建了变更多级审批（`backend/itsm_hub/models.py:57-86`）。手工审批流并存 12 处：ITSM 单级 CAB（`backend/itsm_hub/routes/changes.py:347,429`）、变更多级（`routes/change_center.py:290,347`）、发布门审批（`backend/api/release_audit.py:531,544,571` + `backend/release_audit/delivery.py:321,342,363`）、pipeline 运维审批（`backend/api/pipelines.py:543` + `backend/services/pipeline/lifecycle.py:269`）、权限申请（`backend/api/permissions.py:447,493-506`）、PAM 授权（`backend/api/pam.py:352` + `backend/services/privilege_grants.py:83`）、QA 豁免/UAT（`backend/qa_gate/router.py:240,305`）、紧急豁免（`routes/change_center.py:718` + `backend/itsm_hub/exemptions.py:13`）、AAM 双人复核（`backend/services/dual_control.py:163`）、变更工单豁免（`backend/infra_ops/routes/change_control.py:284,333`）、审批委托（`backend/aam_portal/models.py:222-231`）、堡垒确认级（`backend/infra_ops/bastion_guard.py:123`）。
- 唯一 outbox 是告警通知 outbox（`backend/models/models.py:211-240` + `backend/services/alert_delivery.py:33,86,220,241`，已被 `backend/secrets_center/expiry_scan.py:165-180` 复用）；无通用领域事件 outbox、无死信（全库无 dead_letter）；correlation_id 已有（`backend/core/correlation.py:17-40` + v27 审计列）。
- 通知现状：`backend/services/alert_service.py:39` `_HTTP_CHANNEL_TYPES=(dingtalk,wecom,webhook,feishu)` + SMTP + SMS SPI（`:49,59-79`）；升级写站内信（`backend/obs_collab/escalation.py:70-96`）；统一收件箱是虚拟聚合（`backend/itsm_hub/routes/inbox.py:70-195`）；无订阅/偏好/免打扰/摘要表。
- 主数据缺口：applications 登记表已有（`backend/models/bank_platform.py:23-29`）；组织/供应商/服务目录无登记表（"vendor" 仅 SMS provider 配置）；名称字符串并行使用（`backend/itsm_hub/models.py:26`、`backend/release_audit/freeze.py:27`、`backend/models/infra_ops.py:194-209`、`backend/aam_portal/models.py:18,40`、`backend/models/bank_platform.py:31`）。
- 机器身份缺口：AAM 无服务账号表（`backend/aam_portal/models.py` 全量清点）；aud 直接铸成 client_id（`backend/aam_portal/routes/oidc_tokens.py:317`）；`AamOidcClient`（`backend/aam_portal/models.py:10-29`）无 audience 列；子系统间 RS256 校验只在 code 兑换（`backend/services/aam_service.py:311,358,397`），运行时 API 走共享 HS256（`backend/core/security.py:388-457`）。

**要求**：
- [ ] v38 工作流模型：版本化 `workflow_definitions`（历史版本只读）、`workflow_instances`、实例 stage 状态、决策（意见/复核）、委托（对接 `aam_approval_delegations` 语义）、超时与升级事件；状态迁移一律数据库条件原子更新，重复决策 409、自审/越权/引擎不可用 fail-closed，全程审计含 correlation_id。
- [ ] 引擎只编排不执行：消费方（发布/生产域）经本地 adapter 重新验证证据，工作流不可用或响应不明确不得放行。Stage A 真实消费方 = D-89 的 ITSM 流程（复盘/知识审核/发布退役）与通知摘要调度；既有 12 处审批流本轮**不迁移**，但引擎 API 必须为后续逐个迁移留 adapter，交付报告列出迁移候选清单与顺序建议。
- [ ] v38 集成底座：通用领域事件 outbox（事务内写入）、consumer offset、幂等键、重试/死信记录；禁止进程内事件总线冒充跨进程可靠集成；broker/DB 故障不得静默本地执行。
- [ ] v38 通知中心后端：订阅（事件类型/严重度/渠道）、用户偏好、免打扰窗口、值班代理、即时/摘要选择、摘要状态；接入 `alert_delivery` enqueue 路径（保留 Round-7 D-74 的 recovery/升级语义不回退）；投递尝试与失败原因可追溯；摘要任务在 scheduler 进程运行（D-51/D-52 先例：本地六进程 runner 无 scheduler，须有 pytest 覆盖）。
- [ ] v38 主数据登记表：组织、供应商、服务目录（stable ID；应用/人员/资产沿用现有 applications/users/server_assets，不重建）；登记表写 API 挂 itsm 宿主；新代码禁止以名称模糊匹配做授权（存量字符串列保留，新表一律 FK/ID）。
- [ ] relying-party 服务凭证校验进 core：每请求验证 aud/scope/exp/撤销（复用 AAM JWKS 与 `/oauth/introspect`，A-47 已有）；服务账号撤销沿用 v35 epoch 语义；AAM 不可达或校验不明 fail-closed，绝不放行。
- [ ] 对反重力 v37 的服务账号签发提供消费侧契约测试（audience/scope/过期/撤销各状态）。

**验收**：
- [ ] 两个独立进程竞争同一审批/通知/事件只产生一次有效副作用（真实双进程测试，非单进程模拟）。
- [ ] 会签/或签/委托/超时各至少一条真实流程（由 D-89 ITSM 消费），非 mock 成功。
- [ ] 故障注入：DB/Redis/AAM 不可用不静默本地执行；恢复后可判定、可重放、不重复副作用；超时结果 unknown 可查询。
- [ ] 新 DTO/事件版本化 + correlation_id/幂等键断言进入契约测试。

### D-89（P0）ITSM MVP 后端与第六独立宿主（v39）

**证据**：
- `backend/itsm_hub` 已是路由包：`router.py:97-104` 只读/权威写双挂载、`mounts.py:66-77` 双挂载机制、`routes/{changes,incidents,inbox,change_center}.py`；权威写当前只在 release-audit（`backend/release_audit_hub/main.py:94-96`，注释 "the only standalone host with the full change/incident write UI"）；其余只读挂载：`backend/aam_portal/main.py:191`、`backend/dev_release_hub/main.py:95`、`backend/infra_ops/main.py:80`、`backend/obs_collab/main.py:103`、`backend/main.py:332`。
- 无 `backend/itsm_hub/main.py`；宿主工厂模式先例：`backend/services/subsystem_hosting.py`（api_docs_kwargs:115 / install_subsystem_http:191 / install_subsystem_frontend:234）、`backend/infra_ops/main.py:63-111`。
- 五宿主硬编码点（新增第六宿主必须逐项同步，行号以 b714b90 为准）：`deploy/local_subsystems.py:43-88`（APPS）、`:90-95`（CLIENT_NAMES）、`:396-399`（连续端口校验 5→6）、`:535-536`；`deploy/smoke_subsystems.py:30-37`（APP_DEFS/BUSINESS_KEYS）、`:176`（unique==5→6）、`:432-434`；`backend/scripts/sync_aam_clients.py:20-53`（CLIENT_DEFINITIONS 4→5 RP）；`docker-compose.yml:597-773`（五服务）、`:104-134`（x-relying-party-env）、`:136-142`（VITE 构建参数）、`:548-591`（prometheus/traefik depends_on）、`:613`（post-logout 白名单 10→12 origins）、`:776-802`（aam-clients-sync）；`deploy/prod/render_standalone_prod.py:25-39`（KINDS/LOOPBACK_PORTS/SERVICE_KEY/SECRET_ENV）、`:119-153`（dist 映射+VITE 参数+sync env）、`:201-205`（"5-system" 头）；`deploy/prod/Caddyfile.template:1-46`（5 站点块）；`deploy/prod/deploy_standalone.py:207-212`（就绪循环）；`deploy/prod/verify_standalone_https.py:19-25`；`deploy/prod/verify_demo_data_https.py:19-26`；`deploy/prod/update_env_standalone.py:21,31-35`；`deploy/traefik/dynamic.yml:7-48`；`deploy/prometheus.yml:18-26`；`deploy/Dockerfile:5-14`（VITE ARG/ENV）；`.github/workflows/ci.yml:133-136,201-205,223-240,327-340`；`.env.example:211-241`；`backend/core/config.py:287-295`（本地 CORS origins）；`backend/scripts/prod_readiness_compose_checks.py:23-29`（RENDER_SUBSYSTEM_PORTS）。
- 测试侧：`tests/test_frontend_api_contract.py:26`（"six app objects"）、`:66-84`（HOST_SPECS）、`:1179-1293`（MODULE_HOST_MAP，itsm.ts 现映射全部五宿主 :1189-1196）、`:1305-1310`（PREFIX_HOST_MAP）、`:1731-1739`（宿主集合断言）；`tests/test_frontend_dto_contract.py`（round-7 D-82 请求/响应 DTO 夹具）；`tests/test_gateway_config.py:14-55,82,115-163,172`；`tests/test_prod_manifest.py:39,92-102`；`tests/test_round7_topology.py:13,110`；`tests/test_deploy_config.py:193-202,245`；`tests/test_local_subsystems_dist_freshness.py:89`；`tests/test_local_subsystems_runtime_dirs.py:63`；`tests/test_smoke_harness.py:27`。
- Problem/已知错误/SLA/知识/改进项零表；双封板模型判定在 `backend/release_audit/freeze.py:86-152`。

**要求**：
- [ ] 新建 `backend/itsm_hub/main.py`：按六宿主模式组装（install_subsystem_http + correlation + auth.router + itsm 双路由 + `/health` + readiness + install_subsystem_metrics + install_subsystem_frontend(itsm)）；挂 ITSM 域、工作流、通知中心、主数据登记表 API；无本地密码登录；模型注册进 `backend/core/database.py:100-111` 导入清单。
- [ ] 权威迁移：itsm 宿主挂 `authoritative_write_router`；release-audit 摘除写挂载（`backend/release_audit_hub/main.py:96`），保留只读+回执与其自身发布合规流；其他宿主不动。迁移前后逐宿主比对 resolved OpenAPI：release-audit 仅计划内写路由移除（登记允许清单+到期），其余宿主零移除。
- [ ] v39 表：`itsm_problems`（C3 状态机、根因/证据、重开原因+审计）、`itsm_problem_incident_links`（一问题关联多事件）、`itsm_known_errors`、`itsm_sla_policies` + `itsm_business_calendars`（时区/暂停原因/升级规则）、`itsm_knowledge_articles`（审核/发布/退役走工作流引擎）、`itsm_improvement_actions`（来源复盘/事件）；按项目惯例带版本/审计字段。
- [ ] SLA 计算基于业务日历+时区+暂停条件+升级规则，输出剩余/逾期/升级状态；禁止 wall-clock 直减。
- [ ] 跨域只引用：问题关联变更引用既有 `itsm_change_requests`（ID/FK）；执行引用保存 execution 引用+证据摘要；不改 release 域表、不建平行 incident/change 表。
- [ ] 第六宿主全量注册（对照上方证据清单逐项）：本地 runner offset 5/8186 + 端口校验 5→6 + smoke unique 5→6；sync_aam_clients 第 5 个 RP `bank-itsm-service-hub`（`ITSM_AAM_CLIENT_SECRET`/`ITSM_AAM_REDIRECT_URI`）；compose 新服务（卷/healthcheck/depends_on）+ x-relying-party-env + `VITE_ITSM_URL` 构建参数 + aam-clients-sync + post-logout 12 origins；render KINDS+8186+SECRET_ENV+dist 映射；Caddyfile 第 6 站点；deploy_standalone 就绪 8186；verify_*/update_env/.env.example/Dockerfile ARG+ENV/ci.yml（hosts 别名、就绪 curl、.env.ci 密钥）；config.py CORS 增 `http://itsm.localhost:8186`；prod_readiness_compose_checks；traefik dynamic.yml；prometheus.yml。
- [ ] 契约测试更新：HOST_SPECS 第 7 宿主（docstring six→seven）；PREFIX_HOST_MAP 评估 /itsm、工作流、通知、主数据前缀归属；MODULE_HOST_MAP 在合并提交按 C3 完成（itsm.ts 全宿主、itsmPortal/workflowCenter/notificationCenter→itsm_hub、aamIga→aam_portal）；DTO 夹具覆盖新请求/响应。
- [ ] E2E/测试夹具中 ITSM 数据创建从 release-audit 切到 itsm 宿主（round-7 "E2E 的 ITSM 夹具改从 release-audit 创建" 的后续）。
- [ ] 新表 demo 种子仅 `OPS_SEED_DEMO=true`；默认零数据；prod_readiness 演示残留扫描覆盖新表。

**验收**：
- [ ] 六进程本地栈（8181..8186）：health/ready 全绿、匿名 401、viewer 403；itsm SPA 检查在反重力 dist 未交付前允许延后并披露（宿主 503 行为本身要有测试：dist 缺失时 503 而非崩溃）。
- [ ] 事件→问题→变更→执行引用→复盘→知识 全链路经真实 API 落库；重开/审核/发布/退役/SLA 暂停与升级各有真实测试。
- [ ] 枚举 itsm 宿主路由证明无任何生产执行能力；跨域引用只存 ID+摘要。
- [ ] resolved OpenAPI 比对：仅计划内移除；新增路由契约测试覆盖；六进程 smoke 通过（itsm SPA 项按上条豁免规则）。

### D-94（P1）迁移、部署、容量与生产拓扑（阶段 A 范围）

- v38/v39：SQLite 测试 + PostgreSQL 真实执行（无 PG 披露）；二次迁移幂等；升级库连续应用 v37..v39；`tests/test_migrations.py` pin 由 dsh 在合并树统一到 39；`generate_data_model --check` 与 `docs/DATA_MODEL.md` 重生成。
- 第六宿主容器：compose/render 新服务（loopback 8186，不默认暴露新端口）；readiness/metrics/日志纳入；备份 writer 集合与恢复拓扑更新（沿用 D-68 全 writer 停齐方案，不得重新引入 aether-api 依赖）；PG 连接预算按 6 web + worker + scheduler 重算（D-67 先例）。
- prometheus targets 变更后需手动重启 prometheus 的运维说明更新（2026-12-19 生产教训）。

### D-95（P1）契约、并发与真实故障验收

- 契约扫描覆盖第 7 宿主与 C3 全部新模块；0 意外移除（计划内移除登记白名单+到期）；请求/响应 DTO 与事件版本断言；`test_frontend_dto_contract.py` 夹具同步。
- 故障注入：DB/Redis/AAM JWKS/provider 不可用、重复消息、并发审批、进程崩溃、超时 unknown、恢复重放；真实 PostgreSQL 唯一约束/lease/持久卷/备份恢复/部署 verify（无 Docker/PG/Redis 披露，不以 SQLite 冒充）。
- 与反重力共同执行真实 SSO 六进程浏览器验收与逐动作检查（合并前至少各自查漏，合并树完整复跑）。

### D-96（P2）文档与全量门禁

- 目标架构、数据所有权图、事件与 API 目录、威胁模型、保留策略、RPO/RTO、迁移与回滚方案；更新 DATA_MODEL/OPERATIONS/SECURITY/SUBSYSTEMS_GATEWAY/README 表为六宿主口径（`docs/SUBSYSTEMS_GATEWAY.md`、`README.md:11-15` 宿主表、`deploy/prod/README.md:9-13`）。
- 每期实测 Ruff、扩展 mypy、分诊 Bandit（`bandit-baseline.json` ratchet 不放宽）、全量 pytest coverage、前端门禁与真实 compose/browser；逐项 file:line、迁移号、测试与限制；外部 provider 未实测明确列出，不宣称全功能完成。

## 文件边界

- 可写：新领域后端（`backend/workflow/**`、`backend/notification_center/**`、`backend/itsm_hub/**`）、现有非 AAM backend、`tests/**`（AAM 测试除外）、deploy、compose、CI、迁移（v38/v39）、运维文档。
- 不得修改：`frontend/**`（反重力名下全部）、`backend/aam_portal/**`（v37 发行侧归反重力；你的校验器只消费其契约）；协作例外仅限 `backend/core/migrations.py` 双方追加与 `tests/test_migrations.py` pin（dsh 最终解析）。
- 不 push、不动 main、不部署、不安装 timers、不操作真实 `data/ops_center.db`（测试前后记录 mtime）；不处理外层个人文件。
- 与反重力的跨线需求一律写入交付报告由编排协调，不得代改对方文件。

## 交付门禁

- 每卡先补旧代码会失败的测试再实现，逐卡独立提交。
- 全量门禁实测：Ruff 0、mypy（36+ 模块）0、Bandit 分诊 ratchet 通过、全量 pytest（`--dist loadfile` 四 worker，coverage ≥75）全绿零跳过新增、契约/DTO 测试全绿、六进程 smoke、真实 compose 离线检查（standalone/HA）。
- 交付报告：逐卡 file:line、迁移号、测试、实测数字、限制与未执行项（Docker/PG/Redis/外部 provider）、跨线需求清单、12 处审批流迁移候选清单。
