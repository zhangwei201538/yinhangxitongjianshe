# 阶段 A 目标架构、安全与运行说明（D-88 / D-89 / D-94）

> 适用版本：v38 / v39 迁移。本文是阶段 A 的设计事实与运维约束；带有“未实测”的条目不得解释为生产已验证。

## 1. 拓扑与独立宿主

阶段 A 的独立宿主共 **六个**（旧单体 `backend.main` 仅保留兼容入口，不计入独立宿主）：

| 宿主 | 本地入口 | 后端入口 | 前端 dist | AAM client |
| --- | --- | --- | --- | --- |
| AAM 身份中心 | `http://aam.localhost:8181` | `backend.aam_portal.main:app` | `aam` | 签发方 |
| 应用与研发交付中心 | `http://dev.localhost:8182` | `backend.dev_release_hub.main:app` | `dev-release` | `bank-dev-release-hub` |
| 发布审核与合规中心 | `http://audit.localhost:8183` | `backend.release_audit_hub.main:app` | `release-audit` | `bank-release-audit` |
| 基础设施与运维中心 | `http://infra.localhost:8184` | `backend.infra_ops.main:app` | `infra` | `bank-infra-ops` |
| 可观测性与协同中心 | `http://obs.localhost:8185` | `backend.obs_collab.main:app` | `obs` | `bank-observability-collab` |
| ITSM 服务管理中心 | `http://itsm.localhost:8186` | `backend.itsm_hub.main:app` | `itsm` | `bank-itsm-service-hub` |

生产渲染只把各宿主回环到 `127.0.0.1:8181..8186`，再由反向代理按主机名转发；`itsm.<domain>` 对应 ITSM 宿主。Prometheus targets、Traefik/Caddy、Compose 健康检查与迁移启动都属于同一拓扑，修改 targets 后需人工重启 Prometheus（2026-12-19 生产教训）。

## 2. 数据所有权

共享同一 PostgreSQL 集群不等于共享写权限。

| 数据域 | 唯一写入者 | 其他宿主允许的访问 |
| --- | --- | --- |
| ITSM 变更、事件、Problem、KnownError、SLA、Knowledge、ImprovementAction | `itsm_hub`（权威写路由 `/api/v1/itsm/**`） | 其他独立宿主仅保留既有 GET 深链与个人收件箱已读回执；不发跨域写 |
| 工作流、领域事件、通知中心、主数据登记表（Stage A） | `itsm_hub` 挂载的 `backend.workflow` / `domain_events` / `notification_center` / `master_data` | 其他宿主通过 API/领域事件消费，不直写表 |
| 发布审核、发布门、QA、WORM、发布域冻结 | `release_audit_hub` 及其发布/质量模块 | 只读投影；ITSM 只存稳定引用+摘要 |
| AAM 身份、会话、OIDC 客户端、v37 IGA/服务账号 | `aam_portal` | relying-party 消费 JWKS/introspect；不代写 AAM 表 |
| CMDB、PAM、批量、SSH、基础设施 | `infra_ops` | 只读或引用 |
| 应用/研发/流水线/制品库 | `dev_release_hub` | 只读或引用 |
| 可观测性、协同、Wiki、交接 | `obs_collab` | 只读或引用 |

`applications`、`users`、`server_assets` 沿用既有权威表；新主数据为组织、供应商、服务目录建立稳定 ID，新代码使用整数 FK/ID，禁止按名称模糊匹配授权。Problem 关联事件/变更/执行只保存 `incident_source+incident_ref`、`change_ref` 和 `evidence_digest`，ITSM 没有生产命令执行能力。

## 3. 共享工作流（v38）

表：`workflow_definitions`、`workflow_instances`、`workflow_instance_stages`、`workflow_decisions`、`workflow_delegations`、`workflow_events`。

- 定义按 `(key, version)` 不可变；实例启动绑定唯一版本，并生成有序阶段。
- 阶段支持会签 `all` 与或签 `any`；拒绝立即终结实例；自审、越权、重复决定 fail-closed。
- 有效决定用数据库条件原子更新阶段计数/状态：SQLite 写锁与 PostgreSQL 行锁下，同一阶段容量只会被成功占用一次；重复请求返回 409 且无额外事件。
- 委托有起止时间、可选工作流范围、启用位，决定运行人必须满足资格；记录 `reviewer` 与 `acted_as` 以便审计。
- 到期扫描原子置 `timed_out`/`outcome=unknown` 并记录升级目标；未知结果可查询，不暗中批准。
- 引擎只编排，不执行发布/生产命令。状态迁移、审计、`workflow_events` 与领域事件 outbox 同一事务提交；业务消费方必须通过本地 adapter 重新验证证据，引擎不可用或结果不明确不放行。

**Stage A 的真实消费方**：ITSM 知识/已知错误审核、发布、退役；通知摘要由调度器驱动。既有 12 处手工审批流本轮不迁移；迁移候选与顺序见 `docs/STAGE_A_DELIVERY.md`。

## 4. 通用领域事件与 outbox（v38）

表：`domain_events_outbox`、`domain_event_consumer_offsets`、`domain_event_deliveries`、`domain_event_dead_letters`。

- 业务事务内 `enqueue_domain_event` 写 outbox（事件 UUID、类型/版本、聚合、payload、correlation_id、幂等键）；调用方回滚则事件一并回滚。
- 消费者以数据库条件更新认领租约，递增尝试次数；`(consumer_name, event_id)` 幂等唯一。成功消费后记录 delivery 与单调 offset，再标记 outbox processed。
- 可重试错误指数退避；尝试耗尽进死信。副作用结果不明确（`AmbiguousSideEffect`）或租约过期恢复时不盲目重跑有副作用 handler，进入 `unknown` + open 死信供人工判定。
- 管理 API 可查/重投死信；重投仍受幂等记录保护。数据库是真相源，禁止进程内事件总线冒充跨进程可靠集成；DB 不可用直接抛出。

## 5. 通知中心（v38）

表：`notification_subscriptions`、`notification_preferences`、`notification_oncall_agents`、`notification_deliveries`、`notification_delivery_attempts`、`notification_digests`。

- 既有 `alert_notification_outbox` 及 `enqueue_event_notifications` 继续负责告警逐渠道投递、恢复/升级语义（D-24/D-74 不回退）。新 fan-out 只在原入队后追加：按用户订阅的事件类型、最低严重度、渠道和即时/摘要策略创建去重投递记录。
- 用户偏好包含 IANA 时区、跨午夜免打扰窗口、摘要频率/时刻；免打扰期间即时消息不被静默丢弃，转入摘要/延后。有效值班代理窗口可转交并保留原 principal 追溯。
- 即时/摘要投递都写尝试与失败原因；未配置真实 transport 显式失败为 unconfigured，不假报 delivered。摘要生成/发送幂等且有重试上限。
- 摘要是调度器 leader 维护任务，由 `backend.scheduler` 持有有效 leader lease 时调用；本地六进程 smoke runner 不含 scheduler，故摘要调度由专门 pytest 覆盖，不在 smoke 中伪造运行。

## 6. 主数据与服务凭证（v38）

主数据表：`master_organizations`、`master_vendors`、`master_service_catalog`。写 API 在 ITSM 宿主 `/api/v1/master-data/**`，组织/供应商/服务目录使用稳定 ID 与 FK，支持停用而非破坏历史引用。

依赖方（relying-party）机器凭证：`backend/core/service_tokens.py` 使用 AAM JWKS 验证 RS256 签名，并对每一次请求执行显式目标 `aud`、`scope`、`exp/nbf/iss` 与 `/oauth/introspect` 撤销检查。AAM/JWKS/introspection 不可达或响应不明确一律 503 fail-closed；aud 必须显式命名目标宿主，调用方不得沿用自身 client_id 当受众。短期、可轮换/撤销与 epoch 语义由 AAM v37 发行侧提供，本仓库消费侧用契约测试固定边界，跨线签发由反重力线交付。

## 7. ITSM MVP（v39）

表：`itsm_business_calendars`、`itsm_sla_policies`、`itsm_sla_trackers`、`itsm_problems`、`itsm_problem_incident_links`、`itsm_known_errors`、`itsm_knowledge_articles`、`itsm_improvement_actions`。

- Problem：`new → assessing → root_cause_known → change_in_progress → resolved → closed`，仅相邻合法迁移；重开从 resolved/closed 回 assessing，必须原因并审计。
- KnownError / Knowledge：`draft → in_review → published/retired`；审核、发布、退役通过版本化工作流实例，adapter 重验实例结果与证据后才改业务状态，定义未配置时 409 fail-closed。
- SLA：基于业务日历（时区、每周营业时段、节假日）累计工作分钟，不是 wall-clock 直减；tracker 支持暂停/恢复、累计暂停时长、剩余/逾期/升级计算，升级级别幂等推进。
- ImprovementAction 来源可为复盘/事件/问题/已知错误，只保存稳定来源引用；跨域不改 release/变更/事件表。

## 8. 威胁模型与边界

| 威胁 | 必要控制 |
| --- | --- |
| 伪造/重放机器令牌 | RS256 JWKS 验签、显式 aud/scope/exp/iss、每请求 introspect、撤销/epoch fail-closed、不记录 raw token |
| 竞态重复审批/消费/投递 | 数据库条件原子更新、唯一约束、事务内 outbox、幂等 delivery/lease/token；真实双进程竞争验收 |
| 自我批准/越权/职责冲突 | 发起人不可审批自己实例；角色与有效委托校验；viewer/auditor/sec_admin 全局只读；拒绝写审计 |
| 篡改历史定义/审计 | 定义版本只读、workflow_events 与 audit_logs 关联 correlation_id，已入哈希链审计不自动删除 |
| 结果不确定重复副作用 | 超时/歧义结果 unknown，不盲目重试；死信人工处置，消费方本地重新验证证据 |
| 依赖故障被伪装成功 | DB/Redis/AAM/provider 不可用显式 503 或失败状态；未配置 transport 记 unconfigured；不以 SQLite/mock 冒充 PG/Redis/provider 验收 |
| 跨域越权执行/泄密 | ITSM 无生产执行路由；跨域仅稳定 ID+摘要；DTO/事件/审计不含凭据明文；no local password bootstrap for machine paths |
| 演示数据残留 | 新表仅 `OPS_SEED_DEMO=true` 种子；默认零业务数据；prod_readiness/purge 覆盖 |

## 9. 保留、备份、RPO/RTO 与回滚

- **保留**：新表默认不自动物理删除；知识/问题/审批/工作流记录按业务生命周期人工归档。outbox 终态、dead-letter、unknown 与审计保留供追溯，目前没有自动清空策略。敏感级别见 `docs/DATA_MODEL.md`（主数据/SLA L2，工作流/审批/通知/ITSM 业务 L3，凭据/令牌不落新表）。
- **备份集合**：生产备份停止全部 6 web 宿主 + worker + scheduler 写者（`deploy/prod/backup/nightly_backup.py` 的 writer 集合，包含 `aether-itsm-hub`），在同一停写窗口内成对读取 PostgreSQL 与 uploads 等卷；不依赖已退役 `aether-api`。Redis 仅临时状态不要求持久备份。恢复先停写、恢复卷、恢复同批数据库、再启动验证。
- **目标（设计目标，生产实测未执行）**：数据库/备份 RPO 依赖夜间成对备份（默认保留 14 份）与人工 WAL/演练流程；对阶段 A 新表而言，可接受 RPO ≤ 最近一次成功成对备份。RTO 目标为当班维护窗口内（≤4 小时）完成同集合恢复、迁移校验与健康检查；该目标需生产演练测量，不在本任务中宣称已达成。unknown/死信可能需要人工判定，不计入自动 RTO。
- **迁移**：v38/v39 仅追加创建新表，可重复执行；升级库按序应用（在合并树包含反重力 v37：37→38→39）。`schema_migrations` 记录版本。**回滚**：应用回退到未识别新表的版本前，必须停止全部写者并保留同批数据库备份；本任务不提供破坏性 down migration，回退应恢复升级前备份，不能直接删 v38/v39 表而遗留 outbox/审计引用。重跑前向迁移前先核对备份与幂等约束。
- **未实测范围**：本机无 Docker/PostgreSQL/Redis 与外部 AAM/provider 时，真实 PG 迁移/容量/备份恢复/六宿主容器/外部投递只做静态检查或显式披露未验收；SQLite 测试不能替代这些结论。
