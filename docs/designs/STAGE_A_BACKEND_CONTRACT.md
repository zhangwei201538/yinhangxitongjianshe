# 阶段 A 后端实现契约（D-88 / D-89）

> 本文件是阶段 A 并行实现时的内部契约，最终以 `TASK_DSH_STAGEA_EXPANSION.md` 与交付报告为准。所有表均为新建，禁止更改既有表结构或 v1..v36 迁移。

## v38 表（D-88）

### 工作流（`backend/workflow/models.py`）

- `workflow_definitions`: id, key, version, name, description, stages_json, status(`active|retired`), created_by, created_at。唯一 `(key, version)`；版本历史只读。
- `workflow_instances`: id, instance_no, definition_id→workflow_definitions.id, definition_key, definition_version, business_type, business_id, title, status(`running|approved|rejected|timed_out|cancelled`), outcome(`pending|approved|rejected|unknown`), current_stage, context_json, correlation_id, idempotency_key(unique), created_by, created_at, updated_at, completed_at。
- `workflow_instance_stages`: id, instance_id→workflow_instances.id, stage_key, name, position, approval_mode(`all|any`), required_roles_json, status(`pending|active|approved|rejected|skipped|timed_out`), required_count, decided_count, due_at, escalated_at, escalation_target, completed_at, created_at, updated_at。唯一 `(instance_id, stage_key)`。
- `workflow_decisions`: id, instance_id, stage_id→workflow_instance_stages.id, reviewer, acted_as(可空，委托时记录委托人), decision(`approve|reject`), comment, evidence_json, correlation_id, idempotency_key, created_at。唯一 `(stage_id, reviewer)`；唯一 idempotency_key。
- `workflow_delegations`: id, delegator, delegate, workflow_key(可空=全部), starts_at, ends_at, enabled, reason, created_by, created_at, updated_at。
- `workflow_events`: id, instance_id, stage_id(可空), event_type, payload_json, correlation_id, created_at。

API 前缀 `/workflow`：

- `POST/GET /workflow/definitions`、`GET /workflow/definitions/{key}`（可选 version）
- `POST/GET /workflow/instances`、`GET /workflow/instances/{instance_id}`
- `POST /workflow/instances/{instance_id}/stages/{stage_key}/decisions`（body: decision, comment, evidence）
- `POST /workflow/instances/{instance_id}/delegate`、`POST /workflow/delegations`、`GET /workflow/delegations`
- 写权限 operator+，定义写 admin；viewer 由全局依赖拒绝为 403。

状态机：会签 `all` 全部 required_count 同意才通过；或签 `any` 第一张有效同意即通过；任一拒绝即拒绝。自审、越权、重复决策 409/403 且无副作用。每次有效迁移与 outbox 事件 `workflow.*` 在同一事务。`sweep_due_stages` 到期原子更新 stage=`timed_out`、instance=`timed_out`、outcome=`unknown` 并写事件；结果可查询。引擎不执行外部副作用，不提供执行发布/生产命令的能力。

### 领域事件 outbox（`backend/domain_events/models.py`）

- `domain_events_outbox`: id, event_id(unique uuid), event_type, event_version, aggregate_type, aggregate_id, payload_json, correlation_id, idempotency_key(unique), status(`pending|processing|processed|failed|dead_letter|unknown`), attempts, max_attempts, next_attempt_at, lease_owner, lease_expires_at, last_error, created_at, updated_at, processed_at。
- `domain_event_consumer_offsets`: id, consumer_name, event_type, last_event_id, updated_at。唯一 `(consumer_name, event_type)`。
- `domain_event_deliveries`: id, consumer_name, outbox_id, event_id, status(`processed|failed|unknown`), attempts, last_error, correlation_id, idempotency_key(unique), created_at, processed_at。唯一 `(consumer_name, event_id)`。
- `domain_event_dead_letters`: id, outbox_id, event_id, consumer_name, event_type, event_version, payload_json, error, attempts, resolution_status(`open|redriven|discarded`), correlation_id, created_at, updated_at。

API `/domain-events`（admin）：列表 outbox、列表/重投 dead-letter、查 unknown。服务：`enqueue_domain_event`（仅 flush，不提交，事务内），`claim_next_event`（条件 UPDATE + lease，原子）、`process_pending_events`、`fail_event`（安全可重试错误指数退避，耗尽或 `AmbiguousSideEffect` 进入 dead-letter/unknown，不盲目重试）、`redrive_dead_letter`、`mark_event_processed`。禁止进程内队列冒充可靠投递；DB 不可用直接抛出。

### 通知中心（`backend/notification_center/models.py`）

- `notification_subscriptions`: id, username, event_type, min_severity, channels_json, delivery_mode(`immediate|digest`), enabled, created_by, created_at, updated_at。唯一 `(username, event_type)`。
- `notification_preferences`: id, username(unique), timezone, dnd_enabled, dnd_start, dnd_end, digest_enabled, digest_frequency, digest_hour, digest_minute, created_at, updated_at。
- `notification_oncall_agents`: id, principal_username, agent_username, starts_at, ends_at, enabled, created_by, created_at, updated_at。
- `notification_deliveries`: id, alert_event_id(可空，FK alert_events.id), source_outbox_id(可空，FK alert_notification_outbox.id), event_type, severity, recipient, channel, title, message, status(`pending|digesting|delivered|failed|cancelled`), delivery_mode, dedupe_key(unique), correlation_id, attempts, max_attempts, next_attempt_at, claim_token, last_error, digest_id(可空), created_at, updated_at, delivered_at。
- `notification_delivery_attempts`: id, delivery_id→notification_deliveries.id, attempt_no, channel, status(`delivered|failed`), error, correlation_id, attempted_at。
- `notification_digests`: id, username, window_start, window_end, scheduled_for, status(`pending|ready|sent|failed`), item_count, attempts, max_attempts, last_error, correlation_id, dedupe_key(unique), created_at, updated_at, sent_at。

API `/notifications`：`GET/POST/PUT/DELETE /subscriptions`、`GET/PUT /preferences`（当前用户）、`GET/POST/DELETE /on-call`、`GET /deliveries`、`GET /digests`、`POST /digests/run`（内部/维护）。现有 `alert_delivery.enqueue_event_notifications` 保留原通知 outbox 与 recovery/升级语义，入队成功后追加通知中心 fan-out：仅对匹配订阅生成 delivery；即时/摘要/免打扰/值班代理全部落库；未配置真实传输不得标记成功。摘要任务在 scheduler 的 leader 维护循环调用。所有函数支持注入 `now` 与 transport，便于确定性测试。

### 主数据登记表（`backend/master_data/models.py`）

- `master_organizations`: id, code(unique), name, parent_id(可空自关联), status(`active|inactive`), owner, description, created_by, created_at, updated_at。
- `master_vendors`: id, code(unique), name, status, risk_level, contact_ref, description, created_by, created_at, updated_at。
- `master_service_catalog`: id, code(unique), name, description, criticality(`low|medium|high|critical`), status, owning_org_id→master_organizations.id, vendor_id→master_vendors.id, owner_username, created_by, created_at, updated_at。

API `/master-data`：`/organizations`、`/vendors`、`/service-catalog` 的 GET 列表/详情与 POST/PATCH；operator+ 写、登录用户读。新引用使用整数 FK/ID，不按名称匹配授权。代码只追加，不改应用/用户/资产既有表。

### serving 凭证（`backend/core/service_tokens.py`）

- 机器 Bearer token 必须 RS256；显式 `aud` 包含目标宿主（如 `bank-itsm-service-hub`）；`scope` 含所需 scope；`exp` 未过期；`iss` 匹配配置。未知一律 fail-closed。
- JWKS 缓存 + 未知 kid 强刷；每请求调用 `/oauth/introspect`（配置的客户端凭据），要求 `active=true` 且回显 claims 不矛盾；AAM/JWKS/introspect 不可达或响应不合法抛 503。401 无效。暴露 `ServicePrincipal`、`ServiceTokenVerifier`、`require_service_token(expected_audience, required_scope)` 依赖与明确异常。

## v39 表（D-89，`backend/itsm_hub/mvp_models.py`）

- `itsm_business_calendars`: id, code(unique), name, timezone, weekly_schedule_json(如 `{"mon":[["09:00","17:00"]]}`), holidays_json(list YYYY-MM-DD), enabled, created_at, updated_at。
- `itsm_sla_policies`: id, code(unique), name, description, service_id(可空 FK master_service_catalog.id), severity, response_minutes, resolution_minutes, calendar_id→itsm_business_calendars.id, pause_statuses_json, escalation_rules_json(如 `[{"at_percent":75,"level":1,"notify_roles":["admin"]}]`), enabled, created_by, created_at, updated_at。
- `itsm_sla_trackers`: id, policy_id→itsm_sla_policies.id, subject_type(`problem|improvement|knowledge`), subject_id, started_at, paused_at, pause_reason, paused_seconds_total, last_state, escalation_level, last_evaluated_at, created_at, updated_at。唯一 `(policy_id, subject_type, subject_id)`。
- `itsm_problems`: id, problem_no(unique), title, description, severity, status(`new|assessing|root_cause_known|change_in_progress|resolved|closed`), application_id(可空 FK applications.id), service_id(可空 FK master_service_catalog.id), owner, assigned_to, root_cause, workaround, evidence_json, change_ref(可空，稳定 ID/编号), execution_ref, execution_evidence_digest, resolution_summary, reopen_reason, reopen_count, workflow_instance_id(可空), correlation_id, created_by, created_at, updated_at, resolved_at, closed_at。唯一业务约束由服务层/条件更新保证。
- `itsm_problem_incident_links`: id, problem_id→itsm_problems.id, incident_source(`major_incident_report|obs_incident|external`), incident_id(可空整数), incident_ref(稳定字符串), evidence_digest, linked_by, created_at。唯一 `(problem_id, incident_source, incident_ref)`。
- `itsm_known_errors`: id, known_error_no(unique), problem_id(可空 FK), title, symptom, root_cause, workaround, status(`draft|in_review|published|retired`), workflow_instance_id, created_by, reviewed_by, published_at, retired_at, retire_reason, created_at, updated_at。
- `itsm_knowledge_articles`: id, article_no(unique), title, summary, content, category, status(`draft|in_review|published|retired`), workflow_instance_id, author, reviewer, published_at, retired_at, retire_reason, created_at, updated_at。
- `itsm_improvement_actions`: id, action_no(unique), title, description, source_type(`post_review|incident|problem|known_error`), source_ref, problem_id(可空 FK), owner, priority(`low|medium|high|critical`), status(`open|in_progress|completed|cancelled`), due_at, completed_at, created_by, created_at, updated_at。

API（仅 itsm 宿主，新增 router 导出 `mvp_router`，prefix `/itsm`，由 `backend/itsm_hub/mvp_router.py` 汇总）：

- `/itsm/problems`：列表/详情/创建/状态迁移 `/problems/{id}/transition`/重开 `/problems/{id}/reopen`/关联事件 `/problems/{id}/incidents`（GET/POST）/关联变更 `/problems/{id}/change-reference`（只存 ID/摘要）。
- `/itsm/known-errors`：列表/详情/创建、`/known-errors/{id}/submit-review`、`/retire`。
- `/itsm/knowledge`：列表/详情/创建、`/knowledge/{id}/submit-review`、`/retire`；审核/发布/退役必须由工作流实例驱动，未配置定义时 409/503 fail-closed，绝不直接假发布。
- `/itsm/sla/calendars`（GET/POST）、`/itsm/sla/policies`（GET/POST）、`/itsm/sla/trackers`（POST 启动/GET 评估/`/pause`/`/resume`/`/evaluate`）。
- `/itsm/improvement-actions`：列表/详情/创建/PATCH；支持来源复盘/事件，跨域仅稳定 ID+摘要。
- 所有写接口 operator+，读接口登录用户；全部写审计（含 correlation_id）；ITSM 宿主不允许任何生产命令执行端点。

工作流消费：`workflow.completed` 事件携带 `business_type=knowledge_publish|knowledge_retire|known_error_publish|...`，`backend/itsm_hub/workflow_adapter.py` 的消费器只在本地重新校验 instance outcome/evidence 后推进状态并写审计。scheduler/运维测试可调用 `process_itsm_workflow_events(db)`；引擎本身不改 ITSM 表。

## 分工与文件边界

- 并行实现者仅修改分配的新文件/明确给出的既有文件；不执行 git commit/push，不运行针对真实 `data/ops_center.db` 的命令；测试自动使用 conftest 临时 SQLite。
- 根协调者独占 `backend/core/migrations.py`、`backend/core/database.py`、`backend/itsm_hub/main.py`、`backend/itsm_hub/mvp_router.py` 的最终汇总、`backend/itsm_hub/router.py` 的最终汇总、`backend/services/seed_service.py` 汇总、DATA_MODEL/交付文档。
- 迁移 v38 创建上述全部 v38 表；v39 创建全部 v39 表。模型必须可同时在 SQLite/PostgreSQL 方言编译，不使用 SQLite 专有 DDL/AUTOINCREMENT，不使用数据库专有 JSON 操作符。
- 非 AAM backend 可写，`backend/aam_portal/**` 与 `frontend/**` 禁改。跨线依赖写交付报告，不代改对方文件。
