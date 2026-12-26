# 阶段 A 交付报告（D-88 / D-89 + D-94 / D-95 / D-96）

- 日期：2026-12-26（Asia/Tokyo）
- 工作树：`E:\ops_control_center\worktrees\dsh`，分支 `feat/standalone-dsh`
- 开工基线：`HEAD=364067366f778a82ae823d0cff95af9bd92c9620`，仅比 `main@b714b90882614a41137f5f7bd328fd2a3acd398e` 多阶段 A 派工文档；工作树起始干净。
- 约束执行：未 push、未动 main、未部署、未安装 timers、未触碰真实 `data/ops_center.db`（开工记录 mtime `2026-12-17T05:33:32.3340187Z`，结束时复核见 §6）。
- 范围外保持：D-90..D-93（SecOps/批量/MFT）、12 处既有手工审批流迁移、平行 incident/change 表、aether-api 退役结论均未实施。

## 1. 迁移号与数据模型

| 迁移 | 内容 | 新表数 | 证据 |
| --- | --- | ---: | --- |
| v38 | 工作流 6、通用领域事件 outbox 4、通知中心 6、主数据 3 | 19 | `backend/core/migrations.py:834`, `:868`, `:900`; ORM `backend/workflow/models.py`, `backend/domain_events/models.py`, `backend/notification_center/models.py`, `backend/master_data/models.py` |
| v39 | ITSM 业务日历、SLA 政策/跟踪、Problem、ProblemIncidentLink、KnownError、KnowledgeArticle、ImprovementAction | 8 | `backend/core/migrations.py:854`, `:906`; `backend/itsm_hub/mvp_models.py:28` 起 |

- v37 由反重力独占，本分支未占用；合并树升级链必须 **37→38→39**。本地实跑临时 SQLite 日志出现 `[MIGRATION] applied v38` 与 `v39`（六进程启动日志可见）；`tests/test_migrations.py` 13 passed，覆盖 36→38→39 升级、空表零数据、重复执行幂等、并发初始化与 PostgreSQL 方言静态编译。
- `backend/core/database.py:101,104,111,116` 已注册全部新模型。`backend/scripts/generate_data_model.py` 已加入 5 个新模型模块与 27 张新表的用途/保留/敏感级；生成结果 **129 张表、1641 个字段、19 个模型模块**（原 102 表/1290 字段），`docs/DATA_MODEL.md` 重生成且 `--check` 通过。
- 实库 PostgreSQL 执行/容量/恢复未实测（无 PostgreSQL/Docker），只完成 SQLAlchemy PostgreSQL 方言 DDL 编译/静态检查；不以 SQLite 结果冒充。

## 2. D-88 共享底座逐项交付

### 2.1 版本化工作流引擎

| 交付 | 位置 |
| --- | --- |
| 6 张 ORM 表、唯一约束、外键、审计事件 | `backend/workflow/models.py:30`（Definition）、`:50`（Instance）、`:84`（InstanceStage）、`:114`（Decision）、`:141`（Delegation）、`:164`（Event） |
| 定义注册/历史版本只读与冲突 | `backend/workflow/service.py:344` `register_definition` |
| 实例启动、阶段展开、幂等键 | `backend/workflow/service.py:489` `start_instance`（支持 `commit=False` 供 ITSM 单事务绑定） |
| 会签/或签/拒绝/委托/自审/越权、数据库条件更新 | `backend/workflow/service.py:788` `decide_stage`，同包 `service.py` 的委托校验与唯一约束 |
| 到期扫描→`timed_out`/`outcome=unknown`/升级目标，幂等一次事件 | `backend/workflow/service.py:1395` `sweep_due_stages` |
| API `/workflow`（定义写 admin，其余写 operator+，读登录） | `backend/workflow/router.py:51` |
| 调度器 leader-only 超时扫描＋ITSM 终态消费 | `backend/workflow/maintenance.py:28`; `backend/scheduler.py:333` |

- 条件 UPDATE 先占 stage 容量、唯一 `(stage_id, reviewer)`/幂等键兜底；两线程竞态只产生一张决策、一次完成事件、一条成功审计。
- 引擎无业务执行面；状态迁移/审计/`workflow_events`/领域 outbox 同事务；outbox 或审计故障注入整体回滚为 `WorkflowEngineUnavailable`，恢复重试只生效一次。真实 outbox 消费由 ITSM adapter 重验证据后落业务状态。

### 2.2 通用领域事件 outbox

| 交付 | 位置 |
| --- | --- |
| Outbox/Offset/Delivery/DeadLetter 四表、约束、租约列 | `backend/domain_events/models.py:35`, `:143` |
| 事务内入队、幂等键、不提交外层事务 | `backend/domain_events/service.py:531` `enqueue_domain_event` |
| 条件 UPDATE＋RETURNING/租约认领（PG 子查询 SKIP LOCKED 分支） | `backend/domain_events/service.py:670` `claim_next_event` |
| 消费成功同事务写 processed/delivery/单调 offset；瞬时指数退避/耗尽死信；不明确结果 `unknown` 不重放 | `backend/domain_events/service.py:976` `process_pending_events` |
| 人工重投（unknown 必须确认+理由+审计）、幂等防重复 | `backend/domain_events/service.py:1193` `redrive_dead_letter` |
| 管理 API `/domain-events` admin-only、查 outbox/unknown/dead-letter/重投 | `backend/domain_events/router.py:142` |

- 租约过期恢复的 `claim_reason=lease_recovery` 不直接调用 handler；已 processed delivery 仅对账；缺失 handler/普通未归类异常保守进 unknown。
- 未伪装 Redis broker；可靠路径是数据库轮询，Redis 不参与成功判定。

### 2.3 通知中心

| 交付 | 位置 |
| --- | --- |
| 订阅/偏好/值班代理/投递/尝试/摘要 6 表 | `backend/notification_center/models.py:19`, `:79`, `:106`, `:152` |
| 告警 fan-out：`*/alert.*`/精确事件、严重度、渠道、精确优先、幂等 dedupe、来源 outbox 关联 | `backend/notification_center/service.py:1071` `fanout_alert_event` |
| 跨午夜 DND、IANA 时区/DST、有效值班代理 `[start,end)`、即时/摘要选择 | `backend/notification_center/service.py:208` `in_dnd`, `:355` `active_oncall_agent` |
| 即时投递 CAS/重试/尝试记录；inbox 本地送达，其他渠道无 transport 显式 `failed/unconfigured` | `backend/notification_center/runtime.py:238` `process_due_deliveries` |
| 摘要窗口幂等生成/CAS 发送/重试 | `backend/notification_center/runtime.py:582` `build_due_digests`, `:793` `run_notification_cycle` |
| API `/notifications`（本人订阅/偏好；admin 管理代理/维护；不暴露 claim_token） | `backend/notification_center/router.py:26` |
| 接入 legacy enqueue 的兼容 hook（独立 savepoint，不改返回/旧异常语义） | `backend/services/alert_delivery.py:83` |
| 摘要在 scheduler leader 有效租约内运行 | `backend/scheduler.py:311` |

- D-24/D-74 原 `alert_notification_outbox` 写入、trigger/resolved、恢复/升级语义未改；通知中心仅追加订阅投递。兼容回归 34 项通过。
- 未配置真实外部 transport 未被包装为成功；本地 `inbox` 语义是持久化通知记录送达并有成功尝试行。

### 2.4 主数据登记表

- ORM：`backend/master_data/models.py:21` `MasterOrganization`、`:51` `MasterVendor`、`:73` `MasterServiceCatalog`；稳定 code 唯一、可停用、FK RESTRICT，父组织防自环/任意长度循环。
- API `/master-data`：`backend/master_data/router.py:52`；组织/供应商/服务目录 GET 列表详情＋POST/PATCH，无 DELETE；operator+ 写、登录用户读；全部写同事务审计 `MASTER_DATA`，仅按整数 ID 解析/FK，不做名称匹配授权。
- 默认不 seed；新代码不需要重建 `applications/users/server_assets`。

### 2.5 relying-party 机器凭证

- `backend/core/service_tokens.py:173` `ServicePrincipal`、`:350` `ServiceTokenVerifier`、`:1030` `require_service_token(expected_audience, required_scope)`；加入 mypy 门禁 `pyproject.toml:119`。
- 每请求：严格 RS256、JWKS 缓存/未知 kid 强刷、`iss/exp/iat/nbf`、显式目标 `aud`、scope、必需 `jti/sub/client_id`、禁止 `alg=none/HS`/额外未校验 header、每请求 `/oauth/introspect`（不缓存）核验 active/回显一致性/epoch 别名；未配置/超时/非200/畸形一律 503 fail-closed；错误体/日志不含 raw token/secret。
- 232 项消费侧与 v37 契约 fixture 通过；真实 AAM 签发线未联调（见 §5 跨线清单）。

## 3. D-89 ITSM MVP、权威迁移与第六宿主

### 3.1 领域实现

| 能力 | 位置 |
| --- | --- |
| Problem 固定相邻状态机、重开原因/计数/审计、事件多关联、变更/执行稳定引用与摘要校验 | `backend/itsm_hub/mvp_service.py:460` `transition_problem`, `:521` `reopen_problem`, `:694` `set_problem_change_reference` |
| BusinessCalendar/SLA Policy/Tracker ORM | `backend/itsm_hub/mvp_models.py:28`,`:44`,`:76` |
| 时区/营业时段/节假日/DST 工作日历累计、暂停/恢复、逾期/升级百分比/幂等升级 | `backend/itsm_hub/sla.py:393` `business_seconds_between`, `:443` `evaluate_sla`, `:548` `evaluate_tracker` |
| KnownError/Knowledge 审核、发布、退役：真实 workflow `start_instance(commit=False)`→终态 outbox→本地重验 instance/evidence/correlation→发布并审计 | `backend/itsm_hub/workflow_adapter.py:163` 提交审核、`:492` `handle_workflow_event`、`:833` `process_itsm_workflow_events` |
| ImprovementAction 从复盘/事件/问题/已知错误来源创建与受控更新 | `backend/itsm_hub/mvp_service.py`、`backend/itsm_hub/routes/improvements.py` |
| 26 条新 ITSM 路径（Problem/KnownError/Knowledge/SLA/ImprovementAction） | `backend/itsm_hub/mvp_router.py:9`，各 `backend/itsm_hub/routes/{problems,known_errors,knowledge,sla,improvements}.py` |
| 显式演示种子（8 表各 1 条可识别 DEMO 行，幂等、无新列） | `backend/itsm_hub/demo_seed.py:41`；仅 `backend/services/seed_service.py:712,718` 的 `OPS_SEED_DEMO` 分支调用 |

- 写接口 operator+、读登录用户，viewer 403；严格 DTO `extra=forbid`；成功写与审计同事务并含 `correlation_id`；来源事件/变更只存稳定 ID+摘要，无生产命令入口。
- 工作流定义不自动 seed；缺失 active 定义时提交审核 409 fail-closed。固定键：`itsm_knowledge_review`、`itsm_knowledge_retire`、`itsm_known_error_review`、`itsm_known_error_retire`。
- `backend/itsm_hub/main.py:59` `create_itsm_app`：六宿主工厂，挂 auth/metrics、既有 ITSM 读+权威写、`mvp_router`、`workflow`/`domain-events`/`notifications`/`master-data`；`/health`/`/health/ready`/metrics/SPA，缺失 dist 503；lifespan 启动迁移与受控 seed。
- `backend/release_audit_hub/main.py:93` 已摘除 ITSM 权威写导入/挂载；保留只读 GET/个人回执及自身发布合规域；其他宿主零移除。

### 3.2 第六宿主全量注册（file:line）

| 类别 | 证据 |
| --- | --- |
| 本地 runner：offset 5/8186、5 个 RP、端口连续校验、itsm dist 缺失显式 pending | `deploy/local_subsystems.py:44`, `:90`, `:105`, `:408`, `:435` |
| 冒烟：APP_DEFS/BUSINESS_KEYS、`defer` 仅允许 503 披露、同一 AAM Cookie 免密遍历 itsm | `deploy/smoke_subsystems.py:32`, `:38`, `:130`, `:142`, `:159`, `:395` |
| AAM 客户端同步第 5 RP `bank-itsm-service-hub` | `backend/scripts/sync_aam_clients.py:54` |
| Compose `itsm-hub`、共享卷/health/depends_on、sync env、post-logout 12 origins、VITE_ITSM_URL | `docker-compose.yml:783`, `:838`, `:618`, `:143`; `.env.example:223,231,243`; `backend/core/config.py:287,293` |
| 生产 render KINDS/ports/service/dist/secret/VITE、Caddy 第 6 站、Traefik、Prometheus、Deploy 就绪、verify_*、update_env、Dockerfile ARG/ENV | `deploy/prod/render_standalone_prod.py:25,26,33,35,41,48,129,136`; `deploy/prod/Caddyfile.template:48`; `deploy/traefik/dynamic.yml:27,53`; `deploy/prometheus.yml:27`; `deploy/prod/deploy_standalone.py:207`; `deploy/prod/verify_standalone_https.py:25,146,169`; `deploy/prod/verify_demo_data_https.py:25,155`; `deploy/prod/update_env_standalone.py:21,36`; `deploy/Dockerfile:10,16` |
| CI `.env.ci` 密钥、hosts alias、六个就绪 curl、六应用构建/ITS_URL | `.github/workflows/ci.yml:136,207,225,243,330,344` |
| 备份/恢复 writer 集合纳入 `aether-itsm-hub`；compose 离线检查/CI rendered verify/readiness 六宿主 | `deploy/prod/backup/nightly_backup.py:47,57,347`; `backend/scripts/compose_stack_common.py:65`; `deploy/ci_verify_rendered.py:66,129`; `backend/scripts/prod_readiness_compose_checks.py:22,30` |
| 新表 demo 残留完整性/识别（v38 19 表零值门槛、v39 8 表按固定 DEMO 标记计数，共 48 必需表） | `backend/scripts/prod_readiness_state_checks.py:36,57,79,414` |
| 契约 HOST_SPECS 第 7 宿主、MODULE_HOST_MAP（itsm.ts 全独立宿主、itsmPortal/workflowCenter/notificationCenter→itsm_hub、aamIga→aam_portal）、PREFIX 归属、19 条 release-audit 计划移除白名单到期 2027-01-31、冻结路由摘要核验（旧 release 181→保留162，其余宿主不变，移除均已在 itsm 注册） | `tests/test_frontend_api_contract.py:66,84,1185-1227,1324,1353-1412,1996` |
| DTO Stage A 夹具 76 calls / 38 请求体 / 76 响应 schema，新模块归 itsm_hub | `tests/test_frontend_dto_contract.py:36,1834,3132,3203,3251` |
| 既有 ITSM 写回归切到 itsm 宿主（取代 release-audit） | `tests/test_itsm_change_incident.py:15`; `tests/test_itsm_round5_d53.py` import; `tests/test_round7_logs_routes.py:26,75,89`; `tests/test_stagea_host.py` |

## 4. D-94 / D-95 / D-96 验收证据

### 4.1 自动化实测（本机本轮）

| 门禁/套件 | 实测结果 | 说明 |
| --- | --- | --- |
| Ruff `backend tests` | **All checks passed!** | 最终根复跑；deploy 脚本不在仓库 Ruff 门禁范围，历史部署脚本仍有旧格式诊断，不伪报 |
| mypy 无参（37 模块） | **Success: no issues found in 37 source files** | 新增 `backend/core/service_tokens.py`；阶段 A 各新包独立 mypy 0（workflow/master_data/notification_center/domain_events/ITSM/服务凭证） |
| Bandit + quality ratchet | **errors=[]**；bandit_results=9 / mypy_files=37 / ruff per-file=72 / single exemptions=96 | 不放宽基线 |
| DATA_MODEL --check | **matches metadata/annotations** | 129 表/1641 字段/19 模型模块 |
| 迁移 | **13 passed** | 含新增 v38/v39 空表、幂等、链式升级、PG 静态编译；真实 PG 未跑 |
| 工程/文档/宿主/维护 | **21 passed** | `test_engineering_contract`/`test_docs_consistency`/`test_stagea_host`/`test_stagea_maintenance` |
| 工作流 | **10 passed** | 真实 SQLite，含双线程竞争、outbox/audit 故障回滚、超时扫描幂等 |
| 领域事件 | **25 passed** | 19 服务 +5 API +1 真实双 OS 进程 SQLite WAL 抢租约 |
| 通知中心 | **18 passed**；既有 alert/notify/scheduler **34 passed** | 两线程同投递 transport 仅调用 1 次；兼容回归不回退 |
| 主数据 | **10 passed** | CRUD/冲突/环路/FK/RESTRICT/按 ID/审计 |
| ITSM MVP | **11 passed**（7 领域 +4 真实 workflow/outbox 发布退役） | 真实引擎/消费，无 mock 成功；默认定义不 seed |
| 服务凭证 | **232 passed** | 真实 RSA fixture、本地 MockTransport；v37 真进程未联调 |
| 编排/拓扑/CI/smoke/Compose 单测 | **82 passed** | 六/七宿主更新、无放宽 |
| DTO + OpenAPI 计划迁移 | **9 passed** | DTO 文件 8 项全过；API 迁移定向通过 |
| API 全量契约 + readiness + cd_round5 + backup | **84 passed** | 计划移除白名单/到期/其他宿主零漂移 |
| 离线 Compose standalone | **exit 0；PASS=9 FAIL=0 WARN=1** | WARN 为原有 data-init/traefik 辅助服务无探针；写入临时渲染检查 7 项全 pass |
| 离线 Compose HA | **exit 0；PASS=9 FAIL=0 WARN=0** | 仅离线静态，非真实 Docker 起栈 |
| 真实六进程本地栈 smoke | **83 passed, 1 deferred, 0 failed** | 真实 8181..8186 六个 OS 进程、AAM cookie SSO/回调/401/刷新/登出/audit/itsm 路径通过；唯一 deferred 为反重力未交付的 ITSM SPA，主机 `/` 实测 503 |
| 全量 pytest + coverage | **首轮分片：1683 passed / 5 failed / 3 skipped，共 1691 项；合并覆盖率 82.09%（41445 statements、12438 branches，366 files）**。5 项失败全部修复后定向复跑 **20 passed**（含扩展后的 13 项 metrics 参数用例）；最终有效计数 **1690 passed / 0 known failed / 3 existing skipped**。未做修复后的二次整套重跑，不把定向复跑表述为另一轮全量。 | 环境无 pytest-xdist 且 pip 安装超时；以 **12 个真实 OS 进程**按测试文件分片（等价 `--dist loadfile` 的文件粒度隔离，但非 xdist 调度），各写独立 `.coverage.shardN`，`coverage combine` 后 `coverage report --fail-under=75` exit 0。12 分片总耗时约 38 分钟。3 项 skip 为 `test_pg_auth.py:16`（未设 `OPS_TEST_DATABASE_URL`）与 `test_state_store_redis.py:12,53`（未设 `OPS_REDIS_URL`）的既有外部 CI skip，非新增功能跳过。 |

**分片首轮 5 项失败的分诊与修正：**

1. `test_architecture_decoupling.py::test_correlation_id_flows_through_header_logs_outbound_and_audit_chain`：仍从 `release-audit` 创建 ITSM 重大事件；权威写切到 `itsm-hub` 后改为 `itsm_app`，release-audit 只读 users 断言保留。定向复跑通过。
2. `test_aam_session_epoch.py::test_v35_migration_adds_epoch_and_mfa_rotation_columns_and_legacy_null_fails_closed`：旧断言 `[35,36]` 未含新迁移；同步为 `[35,36,38,39]`（合并树 v37 加在 36 后），定向复跑通过。
3. `test_subsystem_metrics.py::test_prometheus_scrapes_monolith_and_all_five_subsystems`：遗漏 ITSM 抓取目标；测试改为六宿主并加入 ITSM `/metrics` 认证/IP allowlist 参数用例，整文件 13 项定向复跑通过。
4. `test_batch_concurrency.py::test_job_pool_bounds_concurrency_and_keeps_api_responsive`：12 分片高负载下 `/health/ready` 实测 1.34s 超过原 1.0s 墙钟阈值，是并行机器资源争用抖动；单独复跑同一用例通过，不修改原阈值或放宽断言。
5. `test_round3_d34_ha.py::test_scheduler_run_loop_acquires_leadership_writes_heartbeat_and_releases_on_shutdown`：新增维护钩子位于原成功心跳之前，测试在 monitor 迭代后立即 cancel 时还没写心跳。将通知/工作流维护移动到原 `_touch_heartbeat()` 之后（仍在有效 leader lease 内、失败仍由外层捕获记 failed attempt），保持原取消/心跳语义；该 HA 用例、通知 scheduler 源码约束与阶段 A 维护测试全部定向复跑通过。

### 4.2 故障/并发覆盖与未实测边界

- 已实测（SQLite/进程级）：两线程审批竞争、两个独立 OS 进程抢同一 outbox 事件、两线程同一通知投递仅一次 transport、outbox/审计故障回滚、DB session 回滚重试、租约过期恢复不重放、`AmbiguousSideEffect` unknown 死信、AAM/JWKS/introspect 不可用/畸形/撤销 fail-closed、SLA 暂停/DST/升级、真实工作流发布/退役幂等重放。
- **未实测**：真实 PostgreSQL/Redis/外部 AAM v37 签发/provider、Docker Compose 起栈、生产 HTTPS/备份恢复/容量压测、真实浏览器 Playwright/SSO 六宿主全动作、ITSM 前端页面与 dist。当前证据是 SQLite 临时库、真实本地六进程 SQLite、MockTransport 与静态/临时渲染检查；不得把 SQLite 或 mock 当作 PG/provider/浏览器验收。
- 六进程 smoke 为使用现有五个旧 dist + `--allow-stale-dist`（因反重力 frontend 线未交付/本线禁止改前端）完成；ITSM dist 缺失按 D-89 明确延后。交付真实六份 dist 后须重跑完整 smoke/HTTPS/E2E 验收。

## 5. 跨线需求清单（交编排协调，不代改对方文件）

1. **AAM v37 签发侧（反重力）**：令牌 header 仅 `alg=RS256, typ=at+jwt|JWT, kid`；claims 含 `iss/sub/client_id/service_account_id?/aud/scope/iat/exp/jti` 与已对齐 epoch（fixture 用 `sepoch`）。`/oauth/introspect` 需回显调用方 `client_id`（不是 aud 值冒充）、aud 集合、当前服务账号 epoch/版本，撤销 active=false；不返回 `cnf/act` 等未校验语义 claim。真实签发与各宿主依赖方联调、契约 fixture 更新由 v37 线完成。
2. **前端/AAM IGA（反重力）**：交付 `frontend/apps/itsm`、`frontend/dist/itsm`、`frontend/src/api/{itsmPortal,workflowCenter,notificationCenter,aamIga}.ts` 与 A-76..A-79/A-83/A-84；实际导出函数/参数/返回映射后补 DTO 函数级适配器夹具，并把 E2E/Playwright ITSM 数据创建从 release-audit 切到 itsm host；完成真实六 dist 六进程/HTTPS/浏览器逐动作验收。
3. **测试归属协调**：`tests/test_aam_session_epoch.py:223` 的迁移头旧断言已在集成时同步为 `[35,36,38,39]`（仅测试期望，不改 AAM 行为）；最终合并 v37 后应为 `[35,36,37,38,39]`，由反重力/编排确认。`test_engineering_contract.py` 已兼容本分支五前端与合并树六前端，两态都要求已存在 app 的 main.ts 与 README 清单；`pyproject` mypy 37 与本线一致。
4. **合并顺序**：仍先反重力后 dsh；反重力在本地 merge 本分支后不得改 dsh 名下文件；最终 dsh 集成时按契约统一 v37..v39 pin、DATA_MODEL、最终 HOST_SPECS/MODULE_HOST_MAP、DTO 夹具与六进程 smoke。

## 6. 12 处既有手工审批流迁移候选与顺序建议（本轮不迁移）

证据基线见任务书 D-88；本轮仅提供版本化引擎/adapter 机制与真实 ITSM 消费，不替换以下既有硬门禁。排序按“先低爆炸半径影子验证、后强生产硬门禁”：

| 顺序 | 现有手工审批流 | 位置 | 建议/前置 |
| ---: | --- | --- | --- |
| 1 | Pipeline 运维审批 | `backend/api/pipelines.py:543`, `backend/services/pipeline/lifecycle.py:269` | 先影子写 workflow 事件/对账，不改变现有放行；验证 lease/fencing 与本地 adapter |
| 2 | 权限申请 | `backend/api/permissions.py:447,493-506` | 多级角色与 SoD 映射、撤回/重交语义 |
| 3 | QA 豁免 / UAT | `backend/qa_gate/router.py:240,305` | 证据重验 adapter、双签与到期豁免 |
| 4 | PAM 授权 | `backend/api/pam.py:352`, `backend/services/privilege_grants.py:83` | 与 JIT 过期回收/硬门禁同事务边界，JIT 不可绕过 |
| 5 | 审批委托（AAM） | `backend/aam_portal/models.py:222-231` | 与 `workflow_delegations` 互操作/同步规则与循环委托防绕过，需 AAM 线协同 |
| 6 | AAM 双人复核 | `backend/services/dual_control.py:163` | 高敏身份操作，保留一次性 challenge 与本地复核证据，不可仅依赖工作流状态 |
| 7 | 堡垒机确认级 | `backend/infra_ops/bastion_guard.py:123` | SSH 会话级实时确认，延迟/断线/unknown 必须继续拒绝 |
| 8 | 发布门审批 | `backend/api/release_audit.py:531,544,571`, `backend/release_audit/delivery.py:321,342,363` | 发布域本地证据/冻结/WORM 硬门禁仍必须重验，双人复核先稳定 |
| 9 | 单级 CAB | `backend/itsm_hub/routes/changes.py:347,429` | 与现有 staged 兼容，保留 freeze/SoD/审批 token 语义 |
| 10 | 变异步多级审批 | `backend/itsm_hub/routes/change_center.py:290,347` | 唯一权威变更模型不重建；需阶段/角色/日历迁移与回填 |
| 11 | 紧急豁免 | `backend/itsm_hub/routes/change_center.py:718`, `backend/itsm_hub/exemptions.py:13` | break-glass 时限、复盘、事后审计强约束最后迁移 |
| 12 | 变更工单豁免 | `backend/infra_ops/routes/change_control.py:284,333` | 生产硬门禁与封网双模型最后迁移，必须有本地 fail-closed adapter |

## 7. 运维/安全/回滚文档

- 目标架构、数据所有权、威胁模型、保留、RPO/RTO 设计目标与未实测声明：`docs/STAGE_A_ARCHITECTURE.md`。
- 六宿主/端口/SSO/客户端、ITSM 权威边界、静态托管与 smoke 口径：`docs/SUBSYSTEMS_GATEWAY.md` + `README.md`。
- 六宿主数据库连接预算（6×8 + 4 worker×8 + scheduler×8 + legacy×8 +16管理=112，`max_connections=120`）、Prometheus 手工重启、v38/v39 启动/备份/恢复/回滚、工作流/死信/通知/服务凭证排障：`docs/OPERATIONS.md` §20；容量/备份 writer 集合实现与 `deploy/prod/README.md`、`backup/README.md`、`nightly_backup.py` 同步。
- 阶段 A 安全边界已追加 `SECURITY.md`；设计/交接索引更新为 Stage A 当前任务。
