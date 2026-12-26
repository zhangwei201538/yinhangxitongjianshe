# AETHER-OPS 数据模型与保留策略

> 版本：3.1.0。本文的**表清单、归属模块与字段名**由 SQLAlchemy `Base.metadata` 自动生成；
> 用途、保留策略与敏感级别由 `backend/scripts/generate_data_model.py` 中的人工注解维护。

## 生成与校验

```bash
python -m backend.scripts.generate_data_model          # 重新生成 docs/DATA_MODEL.md
python -m backend.scripts.generate_data_model --check  # 仅校验文档与 metadata/代码证据一致
```

当前快照：**135 张表、1748 个字段、19 个模型模块**。新增/删除 ORM 表而未同步注解时生成器会报错，不静默漏表。

## 口径

- **保留策略**：以当前 `backend/services/retention_service.py` 与 `backend/core/config.py` 的实现为准。“未纳入自动保留清理”不等于“永不删除”，表示业务删除、归档或合规处置未由该保留器自动执行。
- **时间与删除**：已入业务审计哈希链的记录与 WORM/录像证据目录不进入自动清理；`OPS_AUDIT_RETENTION_DAYS`、`OPS_INBOX_RECEIPT_RETENTION_DAYS`、`OPS_PAM_GRANT_RETENTION_DAYS` 的 `0` 表示禁用该日龄策略；`OPS_MAX_METRIC_POINTS`、`OPS_MAX_LOG_ENTRIES` 按条数保留最新值。
- **敏感级别**：`L1 公开`（运维锁/无业务信息）；`L2 内部`（常规业务与运行元数据）；`L3 敏感`（审计、变更审批、凭据元数据、日志/报告、部署与变量历史）；`L4 高敏感`（口令哈希、MFA/私钥/令牌、密文凭据或加密变量值）。所有表默认不对外公开。
- **边界**：这是**表级**数据字典；具体列约束以 SQLAlchemy 模型及迁移为准，完整列名见文末字段索引。

## 冻结/变更窗口双模型与统一读路径

> 决策日期：2026-12-21。范围仅冻结窗口与 CR 豁免；变更排期不是这两张表。

### 代码事实与结论

1. **两张窗口表都是“冻结/禁发”语义，不是“排期”表。** v24 创建 `change_freeze_windows`（`backend/core/migrations.py:538`；
   登记于 `backend/core/migrations.py:966`），模型为 `ChangeFreezeWindow`（`backend/release_audit/freeze.py:20`），
   只按 `application`（NULL/空=全局）区分发布应用。
   v26 同批创建 `change_windows` 与 `change_tickets`（`backend/core/migrations.py:564`；登记于 `backend/core/migrations.py:968`），
   模型分别为 `ChangeWindow`（`backend/models/infra_ops.py:157`）与 `ChangeTicket`（`backend/models/infra_ops.py:173`）；前者用 `scope=all|batch|infra`，
   后者是预批准 CR 豁免资格，不是排期。实际变更单的计划实施窗口保存在 `itsm_change_requests.planned_start/planned_end`。
2. **历史事实是“两个独立日历”而非清晰分工**：`ensure_release_window_open` 原本只读 v24，
   `enforce_change_control` 原本只读 v26；
   而 `prod_gate`、ITSM 提交、日历与合规指标又同时读取两者，且 end 边界曾分别采用 `< ends_at` 与 `<= ends_at`。
   因此任何单表都不能单独作为全局“当前未冻结”的权威。
3. **稳定决策：保留两表与既有 CRUD，不迁移/不删表；统一有效读模型。** 该决策不修改 ORM 结构或既有迁移，
   以 `backend/release_audit/freeze.py` 中两个统一谓词作为运行时唯一有效判断：
   `find_effective_release_freeze`（`backend/release_audit/freeze.py:86`）与 `find_effective_infra_freeze`（`backend/release_audit/freeze.py:115`）。
   `ensure_release_window_open`（`backend/release_audit/freeze.py:154`）与 `enforce_change_control`
   （`backend/infra_ops/change_control.py:126`，调用 `backend/infra_ops/change_control.py:145`）
   均消费统一结果。**物理归并仍需后续单独迁移**；在完成前不得把任一表的列表/current 接口当作全局闸门状态。

### 权威源与兼容读路径（按作用域）

| 物理来源 | 管理写权威（CRUD/API） | 生效语义与兼容读 |
| --- | --- | --- |
| `change_freeze_windows`（v24） | 发布审核 `POST /release-audit/freeze-windows` / `disable`；写服务见 `backend/release_audit/freeze.py:190`、`backend/release_audit/freeze.py:228` | 应用定向冻结仍只拦截匹配应用的生产发布；其 `application` 为空的行表示**全局冻结**，兼容读路径也将其作为 infra/batch 高影响写的冻结源 |
| `change_windows`（v26） | infra `POST /infra/change-windows` / `disable`；写服务见 `backend/infra_ops/change_control.py:226`、`backend/infra_ops/change_control.py:258` | `scope=batch/infra` 只拦截对应操作域；`scope=all` 为**全局冻结**，兼容读路径也将其作为生产发布冻结源 |
| `change_tickets`（v26） | infra `POST /infra/change-tickets` / `revoke`；写/查/吊销见 `backend/infra_ops/change_control.py:284`、`backend/infra_ops/change_control.py:322`、`backend/infra_ops/change_control.py:333` | 仅作为 infra/batch `enforce_change_control` 的 CR 豁免；不被 `ensure_release_window_open` 消费，不能解除发布封板，也不是日历权威 |

**时间口径**：统一为 naive UTC 的半开区间 `[starts_at, ends_at)`。`enabled=true` 且 `starts_at <= now < ends_at`
才生效；`now == ends_at` 已解冻；未启用、未来、已过期窗口均不阻断。
管理序列化器与两个门禁一并按此口径（`backend/infra_ops/change_control.py:54`）。

**作用域矩阵（无 CR 豁免时）**：

| 生效行 | `ensure_release_window_open(app=A)` | `ensure_release_window_open(app=B)` | infra 写 | batch 写 |
| --- | --- | --- | --- | --- |
| v24 全局（`application` NULL/空） | 阻断 | 阻断 | 阻断 | 阻断 |
| v24 `application=A` | 阻断 | 放行 | 放行 | 放行 |
| v26 `scope=all` | 阻断 | 阻断 | 阻断 | 阻断 |
| v26 `scope=infra` | 放行 | 放行 | 阻断 | 放行 |
| v26 `scope=batch` | 放行 | 放行 | 放行 | 阻断 |

**CR 例外**：冻结期携带 `change_tickets` 中 `approved`、作用域匹配且处于有效期的 CR，可让 infra/batch
`enforce_change_control` 放行并审计；发布 `ensure_release_window_open` 始终拒绝封板期内生产发布。生产命令/发布硬门禁的
ITSM 紧急变更与 PAM JIT 仍由 `prod_gate` 独立校验，不由 `ChangeTicket` 替代。

### 全部真实读写点审计

| 表/路径 | 读点 | 写点 |
| --- | --- | --- |
| `change_freeze_windows` 服务与 API | `backend/release_audit/freeze.py:71`、`backend/release_audit/freeze.py:42`、`backend/release_audit/freeze.py:168`；`backend/api/release_audit.py:613`、`backend/api/release_audit.py:624`；`backend/api/release_audit.py:634`、`backend/api/release_audit.py:665` | `backend/release_audit/freeze.py:190`、`backend/release_audit/freeze.py:228`（仅由发布审核 API 调用） |
| `change_windows` 服务与 API | `backend/infra_ops/change_control.py:54`、`backend/infra_ops/change_control.py:88`、`backend/infra_ops/change_control.py:268`；`backend/infra_ops/routes/change_control.py:32`；`backend/infra_ops/routes/change_control.py:44`、`backend/infra_ops/routes/change_control.py:75` | `backend/infra_ops/change_control.py:226`、`backend/infra_ops/change_control.py:258`（仅由 infra 变更控制 API 调用） |
| `change_windows` 门禁读 | `backend/infra_ops/change_control.py:126` → `backend/release_audit/freeze.py:115`；infra/batch 调用方 `backend/infra_ops/routes/common.py:100`、`backend/infra_ops/routes/hosts.py:69`、`backend/infra_ops/routes/dr_drills.py:52`、`backend/infra_ops/routes/policies.py:67`、`backend/infra_ops/routes/middleware_params.py:75`、`backend/api/batch.py:193` | 无直接业务写入 |
| `change_freeze_windows` 发布门禁读 | `backend/release_audit/freeze.py:154` → `backend/release_audit/freeze.py:86`；生产标准流水线与生产批量部署调用 `backend/release_audit/delivery.py:443`、`backend/release_audit/delivery.py:555` | 无直接业务写入 |
| 两表在统一生产硬门禁/ITSM/指标中的读 | `prod_gate`：`backend/services/prod_gate.py:108`、`backend/services/prod_gate.py:125`、`backend/services/prod_gate.py:323`、`backend/services/prod_gate.py:324`；ITSM 提交/日历/计数：`backend/itsm_hub/routes/common.py:324`、`backend/itsm_hub/routes/changes.py:297`、`backend/itsm_hub/routes/change_center.py:458`、`backend/itsm_hub/routes/change_center.py:473`、`backend/itsm_hub/routes/change_center.py:488`、`backend/itsm_hub/routes/change_center.py:915`；合规指标：`backend/api/metrics.py:259`、`backend/api/metrics.py:286`、`backend/api/metrics.py:300` | 这些消费者只读；写点仍只有上述两个领域服务 |
| `change_tickets` | `backend/infra_ops/change_control.py:126`（有效 CR 查询）、`backend/infra_ops/change_control.py:322`；`backend/infra_ops/routes/change_control.py:90`；`backend/infra_ops/routes/change_control.py:101`、`backend/infra_ops/routes/change_control.py:133` | `backend/infra_ops/change_control.py:284`、`backend/infra_ops/change_control.py:333`（仅由 infra 变更控制 API 调用） |

> `backend/infra_ops/router.py` 与 `backend/itsm_hub/router.py` 中的同名 re-export 仅是兼容门面，不是额外读写路径。
> 迁移中的 `create(checkfirst=True)` 只建表，不写业务行。

### 跨模型回归护栏

`tests/test_freeze_model_consistency.py` 在隔离的临时 SQLite 元数据上实测：任一表放置全局活跃冻结时两门禁都拒绝；
无窗口、禁用、未来、过期以及精确 `ends_at` 边界两门禁都放行；`starts_at` 边界生效；应用/操作域定向冻结不越界；
序列化 `active` 与门禁一致；有效 `ChangeTicket` 仅豁免 infra，不解除发布封板。入口见 `tests/test_freeze_model_consistency.py:128`、`tests/test_freeze_model_consistency.py:147`、`tests/test_freeze_model_consistency.py:198`、`tests/test_freeze_model_consistency.py:208`。

## 按模块的数据字典

### AAM 身份与治理（19 张）

> 模型模块：`backend.aam_portal.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `aam_approval_delegations` | 13 | 限时审批委托及防循环关系 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_audit_logs` | 12 | AAM 登录、令牌与身份治理哈希链审计 | 未纳入自动清理；建议随合规归档长期保留 | L3 敏感 |
| `aam_auth_codes` | 18 | 一次性 OAuth2/OIDC 授权码、PKCE 挑战与令牌交换状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；授权码一次性消费 | L4 高敏感 |
| `aam_dual_control_challenges` | 18 | 一次性双人复核挑战与哈希批准令牌 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |
| `aam_governance_policies` | 6 | AAM 治理与强制策略扩展开关 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_jml_requests` | 22 | 人员入转离申请与生效/撤权状态（无 HR 对接时人工驱动） | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_mfa_credentials` | 8 | 用户 TOTP MFA 凭据与防重放状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |
| `aam_oidc_clients` | 16 | 依赖方 OIDC 客户端注册、回调与密钥摘要 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |
| `aam_password_policy_states` | 6 | 口令年龄、强制改密标记与历史哈希 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |
| `aam_policy_configs` | 11 | 全局 MFA 与会话安全策略 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_rbac_matrix` | 9 | 子系统与角色的权限矩阵 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_recert_campaigns` | 13 | 周期性权限复核活动与期限 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_recert_items` | 14 | 权限复核逐条结论与逾期处理 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_service_accounts` | 25 | 机器身份/服务账号、显式 audience、暂存轮换与撤销状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |
| `aam_sessions` | 18 | AAM SSO 活跃/吊销会话及令牌摘要 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |
| `aam_signing_keys` | 10 | RS256 令牌签发密钥与 JWKS 公钥 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；密钥按轮换流程处置 | L4 高敏感 |
| `aam_third_party_access` | 20 | 第三方人员访问授权、担保人与合同到期撤权 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_third_party_orgs` | 12 | 第三方组织与合同档案 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `aam_user_profiles` | 8 | 三权角色、组织范围声明绑定 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |

### 阶段 A 共享工作流（6 张）

> 模型模块：`backend.workflow.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `workflow_decisions` | 11 | 逐阶段审批决定、意见、证据摘要与委托来源 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `workflow_definitions` | 9 | 版本化工作流定义与阶段配置（历史版本只读） | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `workflow_delegations` | 11 | 限时工作流审批委托关系 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `workflow_events` | 7 | 工作流状态迁移领域事件留痕 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `workflow_instance_stages` | 16 | 实例阶段状态、审批模式、截止与升级信息 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `workflow_instances` | 18 | 工作流实例、业务引用、当前阶段与最终结果 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |

### 阶段 A 领域事件 Outbox（4 张）

> 模型模块：`backend.domain_events.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `domain_event_consumer_offsets` | 6 | 各消费者单调推进的事件消费游标 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `domain_event_dead_letters` | 16 | 耗尽重试或副作用不明确的死信及人工处置状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `domain_event_deliveries` | 11 | 消费幂等记录、尝试次数与失败原因 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `domain_events_outbox` | 21 | 事务内写入的通用领域事件 outbox、租约、重试与终态 | 已处理事件保留审计追溯；unknown 与 dead-letter 人工定责后按治理归档，不自动删除 | L3 敏感 |

### 阶段 A 通知中心（6 张）

> 模型模块：`backend.notification_center.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `notification_deliveries` | 22 | 通知中心逐订阅投递任务与状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `notification_delivery_attempts` | 8 | 通知渠道投递尝试与失败原因（不含凭据明文） | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `notification_digests` | 15 | 用户摘要窗口、状态与幂等去重键 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `notification_oncall_agents` | 9 | 限时值班代理与转交关系 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `notification_preferences` | 12 | 用户时区、免打扰窗口与摘要偏好 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `notification_subscriptions` | 10 | 用户事件类型、严重度、渠道订阅与即时或摘要选择 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |

### 阶段 A 主数据登记表（3 张）

> 模型模块：`backend.master_data.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `master_organizations` | 10 | 组织主数据稳定 ID、层级与状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `master_service_catalog` | 12 | 服务目录主数据及组织/供应商 FK 引用 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `master_vendors` | 10 | 供应商主数据稳定 ID、风险级别与状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |

### 核心运维（账号、资产、告警、批量、审计）（13 张）

> 模型模块：`backend.models.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `alert_events` | 15 | 告警触发、确认、解决事件及通知派发结果 | 自动：仅 resolved 且 fired_at 早于 OPS_ALERT_RETENTION_DAYS（默认 90；0 禁用） | L2 内部 |
| `alert_notification_outbox` | 17 | 逐事件、逐渠道的通知投递尝试、退避与成功状态 | 随 alert_events 级联清理；成功渠道不重复投递 | L3 敏感 |
| `alert_rules` | 16 | 告警规则、阈值、静默窗口与渠道绑定 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `audit_chain_head` | 3 | 业务审计哈希链的单行头指针 | 已入哈希链记录不自动删除；到期仅允许带锚点的归档/检查点流程 | L3 敏感 |
| `audit_logs` | 13 | 统一操作与安全审计日志（带关联 ID 的哈希链） | 条件自动：仅删除未入链（entry_hash IS NULL）且早于 OPS_AUDIT_RETENTION_DAYS 的行（默认 180；0 禁用）；已入链行不自动删除 | L3 敏感 |
| `batch_job_results` | 11 | 批量任务逐主机执行结果与输出 | 随批任务清理：删除 executed_at 早于 OPS_BATCH_RETENTION_DAYS 的结果（默认 90；0 禁用） | L3 敏感 |
| `batch_jobs` | 15 | 批量任务定义、状态、发起人与命令摘要 | 自动：仅终端状态且 created_at 早于 OPS_BATCH_RETENTION_DAYS 的任务（默认 90；0 禁用） | L3 敏感 |
| `metric_snapshots` | 11 | 服务器资产指标时间序列快照 | 自动：每资产保留最新 OPS_MAX_METRIC_POINTS 条（默认 300） | L2 内部 |
| `notification_channels` | 6 | 通知渠道类型、地址配置及加密后的 webhook/SMTP 等密钥 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；停用渠道按业务删除 | L4 高敏感 |
| `ops_seed_lock` | 3 | 首次演示种子写入的跨进程并发锁 | 单行运行状态；无业务保留价值 | L1 公开 |
| `server_assets` | 29 | CMDB 服务器资产、访问凭据密文与已确认 SSH 主机指纹 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；删除资产时由业务清理 | L4 高敏感 |
| `system_logs` | 8 | 平台与业务日志汇聚 | 自动：全局保留最新 OPS_MAX_LOG_ENTRIES 条（默认 2000） | L2 内部 |
| `users` | 11 | 本地账号、口令哈希、角色与启用状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |

### 应用治理与研发交付（22 张）

> 模型模块：`backend.models.bank_platform`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `alert_collaborations` | 12 | 告警协同单、指挥记录与升级关联 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `app_announcements` | 10 | 应用公告与预计维护时间窗口 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `app_permissions` | 10 | 应用级 RBAC 授权、数据范围与有效期 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `app_servers` | 6 | 应用与 CMDB 服务器资产的多对多环境绑定 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `app_variables` | 15 | 应用/环境/节点级变量、版本值与密文值 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；保留版本历史 | L4 高敏感 |
| `applications` | 28 | 应用档案、负责人、tier、仓库与环境元数据 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `collaboration_comments` | 6 | 协同单评论与 @ 用户通知 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `image_promotions` | 12 | dev→preprod→prod 镜像晋级记录与失败摘要 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `image_records` | 11 | 镜像元数据、SHA-256 digest 与源/目标位置 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `notifications` | 8 | 站内通知、接收者与已读状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `paas_integrations` | 11 | Gitea/Coolify/Traefik PaaS 集成地址及访问令牌 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |
| `permission_requests` | 15 | 应用权限申请、审批与生效记录 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `pipeline_runs` | 18 | 可视化流水线运行、审批、报告与状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `pipeline_step_runs` | 12 | 流水线步骤执行日志与结构化结果 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `release_bundles` | 14 | 签核后的不可变发布包、手册、校验和及冻结状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `software_downloads` | 5 | 软件包下载明细与一次性下载记录 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `software_packages` | 16 | 软件/升级包元数据、校验和、存储位置与发布说明 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；二进制文件占用按存储治理 | L3 敏感 |
| `variable_import_logs` | 13 | Excel 变量导入批次与统计记录 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `visual_pipelines` | 10 | 可视化流水线定义、步骤 JSON 与执行模式 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `wiki_images` | 9 | Wiki 图片元数据与相对文件路径 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `wiki_page_versions` | 9 | Wiki 页面不可变历史版本 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `wiki_pages` | 11 | 应用业务 Wiki 页面、目录、权限与内容 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |

### 基础设施与变更控制（9 张）

> 模型模块：`backend.models.infra_ops`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `change_tickets` | 12 | 预批准 CR 变更单，可在冻结期或强制 CR 开关下豁免 infra/batch 高影响写操作 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；吊销保留审计轨迹 | L2 内部 |
| `change_windows` | 9 | 基础设施/批量的旧版封网冻结窗口（scope=all|batch|infra） | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；停用保留历史行 | L2 内部 |
| `cmdb_dependencies` | 13 | CMDB 有向依赖边与业务影响关系 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `infra_clusters` | 6 | 基础设施集群元数据 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `infra_dr_drills` | 17 | 基础设施灾害演练计划与结果 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `infra_host_inspections` | 10 | 基础设施主机巡检记录 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `infra_hosts` | 23 | 基础设施主机扩展属性、角色、容量与兼容指纹 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `infra_middleware_params` | 13 | 中间件实例参数与登记值 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `infra_network_policies` | 16 | 网络与网关访问策略、TLS 模式 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |

### 发布冻结窗口（1 张）

> 模型模块：`backend.release_audit.freeze`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `change_freeze_windows` | 9 | 发布变更封板窗口（application 为空=全局，否则仅指定应用） | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；停用保留历史行 | L2 内部 |

### 发布审核与交付（10 张）

> 模型模块：`backend.models.release_audit`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `release_audit_env_assets` | 10 | 按分类/应用/投产日/键隔离的发布环境变量值 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；保留投产日版本快照 | L3 敏感 |
| `release_audit_env_history` | 15 | 发布环境变量资产变更前/后历史 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；审计历史 | L3 敏感 |
| `release_audit_knowledge` | 5 | 发布审核 RAG 规范库与检索条目 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `release_audit_pipelines` | 11 | 发布审核 PaaS 可视化流水线定义 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `release_audit_runs` | 11 | 发布文档审核结论、Diff、Trace 与报告 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `release_audit_settings` | 2 | 发布审核 LLM/集成设置（可能含加密密钥） | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L4 高敏感 |
| `release_batch_deployments` | 18 | 发布中心批量机部署记录、逐台进度与审批关联 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `release_deployment_runs` | 17 | 标准流水线部署运行、阶段状态与日志 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `release_production_approvals` | 11 | 投产文档审批、审阅人、意见与状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；合规留痕 | L2 内部 |
| `release_standard_pipelines` | 10 | 标准模测/生产流水线模板与阶段定义 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |

### ITSM 变更与重大故障（7 张）

> 模型模块：`backend.itsm_hub.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `itsm_change_approvals` | 12 | 变更 CAB 多阶段审批人、角色、决策与意见 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；审批留痕 | L3 敏感 |
| `itsm_change_executions` | 8 | 变更在发布/流水线/手工中心的外部执行引用与结果摘要 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `itsm_change_post_reviews` | 9 | 失败/回滚变更复盘结论、事故引用与行动项 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `itsm_change_requests` | 28 | 变更单、风险、计划实施窗口、申请人与状态机 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；关闭后作为变更历史留存 | L3 敏感 |
| `itsm_emergency_exemptions` | 12 | 紧急豁免批复、到期状态、审阅人与复盘关联 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `itsm_inbox_read_receipts` | 4 | 统一待办的每用户已读回执 | 自动：删除 read_at 早于 OPS_INBOX_RECEIPT_RETENTION_DAYS 的回执（默认 90；0 禁用） | L2 内部 |
| `itsm_major_incident_reports` | 20 | 重大故障报告、时间线、根因与行动项 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；合规留痕 | L3 敏感 |

### ITSM 问题、SLA、知识与改进行动（8 张）

> 模型模块：`backend.itsm_hub.mvp_models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `itsm_business_calendars` | 9 | SLA 业务日历、时区、营业时段与节假日 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `itsm_improvement_actions` | 15 | 来源于复盘、事件、问题或已知错误的改进行动 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `itsm_knowledge_articles` | 15 | 知识文章、审核、发布、退役状态与工作流实例引用 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `itsm_known_errors` | 16 | 已知错误、症状、根因与规避措施及审核状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `itsm_problem_incident_links` | 8 | 问题与多事件的稳定 ID 引用和证据摘要 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `itsm_problems` | 26 | 问题记录、根因证据、状态机、重开原因与外部执行引用摘要 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `itsm_sla_policies` | 15 | SLA 目标、日历引用、暂停条件与升级规则 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `itsm_sla_trackers` | 13 | 问题与改进行动的 SLA 累计、暂停与升级状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |

### QA 门禁（4 张）

> 模型模块：`backend.qa_gate.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `qa_quality_waivers` | 8 | 质量门禁豁免、审批人与到期信息 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `qa_test_env_reservations` | 14 | 测试环境锁、预约人与租期 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `qa_test_gate_records` | 19 | QA 质量门禁证据、覆盖率、漏洞与结论 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `qa_uat_signoffs` | 13 | UAT 签核人、结论、意见与时间 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |

### 可观测性与协同（11 张）

> 模型模块：`backend.models.obs_collab`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `obs_alert_escalation_events` | 9 | 告警升级事件、通知结果与恢复状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_alert_escalation_policies` | 12 | 告警超时升级策略与通知目标 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_alert_rules` | 17 | 观测域告警规则兼容元数据 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_incident_responders` | 7 | 协同事件响应人与职责 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_incident_timeline` | 6 | 协同事件时间线及自动/人工记录 | 自动：全局保留最新 OPS_MAX_LOG_ENTRIES 条（默认 2000） | L2 内部 |
| `obs_incidents` | 16 | 运维协同事件、严重级别、状态与负责人 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_log_entries` | 7 | 观测域结构化日志与来源 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_oncall_shifts` | 12 | 值班排班、联系人、经理与时间窗口 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_routing_rules` | 11 | 日志/告警路由与匹配规则 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_trace_spans` | 10 | 链路追踪 span、延迟与父子关系 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `obs_wiki_docs` | 10 | 观测域 Wiki 兼容投影 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |

### 值班交接（2 张）

> 模型模块：`backend.obs_collab.handover`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `obs_shift_handover_audits` | 11 | 交接班追加式哈希链审计 | 未纳入自动清理；业务审计留痕 | L3 敏感 |
| `obs_shift_handovers` | 20 | 交接班冻结快照、未决事项与签收 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |

### PAM 临时授权（1 张）

> 模型模块：`backend.models.pam`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `pam_privilege_grants` | 21 | 限时、经审批的 JIT 临时授权，绑定主体/资产/操作 | 自动：仅 expired/rejected/revoked 且 expires_at 早于 OPS_PAM_GRANT_RETENTION_DAYS（默认 90；0 禁用）；active/pending 不删 | L3 敏感 |

### DR/BCM（3 张）

> 模型模块：`backend.dr_bcm.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `dr_bcm_drill_executions` | 37 | 灾备演练执行、状态机、指标与证据轨迹 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `dr_bcm_runbooks` | 11 | 灾备切换/回切 Runbook 与有序步骤 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `dr_bcm_targets` | 21 | 应用/等级绑定的 RTO/RPO 连续性目标 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |

### 服务门户（4 张）

> 模型模块：`backend.service_portal.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `portal_maintenance_windows` | 18 | 计划维护/停机窗口与渠道公告 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `portal_service_catalog_requests` | 22 | 环境、权限或发布窗口自助申请与审批状态 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L3 敏感 |
| `portal_service_progress_nodes` | 14 | 服务申请的有序进度与操作节点 | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺 | L2 内部 |
| `portal_service_request_audits` | 14 | 服务申请追加式哈希链审计 | 未纳入自动清理；业务审计留痕 | L3 敏感 |

### 凭据与证书台账（2 张）

> 模型模块：`backend.secrets_center.models`

| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |
| --- | ---: | --- | --- | --- |
| `secrets_access_events` | 7 | 凭据台账访问与验活事件摘要（不落明文） | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；建议随凭据治理审计归档 | L3 敏感 |
| `secrets_assets` | 21 | 凭据/证书/密钥元数据台账（到期、状态、指纹与 PEM 公共部分，不含明文材料） | 未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺；凭据治理记录保留到期与验活历史 | L3 敏感 |

## 附录：当前 metadata 字段索引

字段名按 `Base.metadata` 中各表的声明顺序导出，不含类型与约束；类型与默认值以 ORM/迁移为准。

### AAM 身份与治理

- `aam_approval_delegations` (13)：`id`, `delegation_id`, `delegator`, `delegatee`, `scopes`, `reason`, `starts_at`, `ends_at`, `status`, `created_by`, `created_at`, `revoked_at`, `revoked_by`
- `aam_audit_logs` (12)：`id`, `event_type`, `actor`, `subject`, `client_id`, `ip_address`, `status`, `detail`, `prev_hash`, `entry_hash`, `seeded_demo`, `created_at`
- `aam_auth_codes` (18)：`id`, `code`, `client_id`, `redirect_uri`, `subject`, `username`, `display_name`, `email`, `role`, `groups`, `scope`, `nonce`, `code_challenge`, `code_challenge_method`, `consumed`, `mfa_verified`, `expires_at`, `created_at`
- `aam_dual_control_challenges` (18)：`id`, `challenge_id`, `action`, `resource_id`, `requester`, `change_request_id`, `reason`, `status`, `approver`, `comment`, `mfa_verified`, `approval_token_hash`, `approved_at`, `token_expires_at`, `consumed_at`, `consumed_by`, `expires_at`, `created_at`
- `aam_governance_policies` (6)：`id`, `policy_key`, `mfa_enforce_dual_control`, `mfa_enforce_high_risk_login`, `updated_by`, `updated_at`
- `aam_jml_requests` (22)：`id`, `request_id`, `request_type`, `target_username`, `display_name`, `email`, `department`, `business_line`, `requested_role`, `requested_triad_role`, `reason`, `source`, `status`, `requester`, `approver`, `approver_comment`, `approved_at`, `applied_at`, `applied_by`, `created_at`, `updated_at`, `seeded_demo`
- `aam_mfa_credentials` (8)：`id`, `username`, `secret_encrypted`, `confirmed_at`, `last_used_step`, `pending_secret_encrypted`, `pending_created_at`, `created_at`
- `aam_oidc_clients` (16)：`id`, `client_id`, `client_name`, `app_code`, `client_secret_hash`, `redirect_uris`, `grant_types`, `scopes`, `audiences`, `require_pkce`, `token_auth_method`, `token_ttl_minutes`, `owner`, `status`, `created_at`, `updated_at`
- `aam_password_policy_states` (6)：`id`, `username`, `password_changed_at`, `must_change_password`, `history_hashes`, `updated_at`
- `aam_policy_configs` (11)：`id`, `policy_key`, `mfa_required`, `mfa_methods`, `pkce_s256_required`, `session_timeout_minutes`, `idle_lock_minutes`, `max_concurrent_sessions`, `password_rotation_days`, `updated_by`, `updated_at`
- `aam_rbac_matrix` (9)：`id`, `role_code`, `role_name`, `app_code`, `permissions`, `sod_conflicts`, `description`, `updated_by`, `updated_at`
- `aam_recert_campaigns` (13)：`id`, `campaign_id`, `name`, `scope`, `reviewer`, `due_at`, `overdue_action`, `status`, `created_by`, `created_at`, `updated_at`, `completed_at`, `seeded_demo`
- `aam_recert_items` (14)：`id`, `campaign_id`, `username`, `current_role`, `current_triad_role`, `department`, `decision`, `target_role`, `comment`, `decided_by`, `decided_at`, `applied_at`, `created_at`, `updated_at`
- `aam_service_accounts` (25)：`id`, `service_account_id`, `name`, `description`, `owner`, `audiences`, `scopes`, `token_ttl_minutes`, `secret_hash`, `secret_fingerprint`, `secret_version`, `pending_secret_hash`, `pending_secret_fingerprint`, `pending_secret_version`, `pending_created_at`, `revocation_epoch`, `status`, `last_used_at`, `expires_at`, `created_by`, `created_at`, `updated_at`, `revoked_at`, `revoked_by`, `seeded_demo`
- `aam_sessions` (18)：`id`, `session_id`, `subject`, `username`, `display_name`, `role`, `client_id`, `ip_address`, `user_agent`, `mfa_verified`, `user_token_version`, `status`, `created_at`, `last_seen_at`, `expires_at`, `revoked_at`, `revoked_by`, `seeded_demo`
- `aam_signing_keys` (10)：`id`, `kid`, `algorithm`, `public_jwk`, `private_pem_encrypted`, `fingerprint_sha256`, `status`, `created_at`, `rotated_at`, `expires_at`
- `aam_third_party_access` (20)：`id`, `access_id`, `org_code`, `username`, `full_name`, `email`, `contract_ref`, `sponsor`, `owner`, `allowed_scopes`, `valid_from`, `contract_expires_at`, `status`, `auto_revoked_at`, `revoked_by`, `revoke_reason`, `created_by`, `created_at`, `updated_at`, `seeded_demo`
- `aam_third_party_orgs` (12)：`id`, `org_code`, `name`, `org_type`, `sponsor`, `contact_name`, `contact_email`, `status`, `created_by`, `created_at`, `updated_at`, `seeded_demo`
- `aam_user_profiles` (8)：`id`, `username`, `triad_role`, `department`, `business_line`, `assigned_by`, `created_at`, `updated_at`

### 阶段 A 共享工作流

- `workflow_decisions` (11)：`id`, `instance_id`, `stage_id`, `reviewer`, `acted_as`, `decision`, `comment`, `evidence_json`, `correlation_id`, `idempotency_key`, `created_at`
- `workflow_definitions` (9)：`id`, `key`, `version`, `name`, `description`, `stages_json`, `status`, `created_by`, `created_at`
- `workflow_delegations` (11)：`id`, `delegator`, `delegate`, `workflow_key`, `starts_at`, `ends_at`, `enabled`, `reason`, `created_by`, `created_at`, `updated_at`
- `workflow_events` (7)：`id`, `instance_id`, `stage_id`, `event_type`, `payload_json`, `correlation_id`, `created_at`
- `workflow_instance_stages` (16)：`id`, `instance_id`, `stage_key`, `name`, `position`, `approval_mode`, `required_roles_json`, `status`, `required_count`, `decided_count`, `due_at`, `escalated_at`, `escalation_target`, `completed_at`, `created_at`, `updated_at`
- `workflow_instances` (18)：`id`, `instance_no`, `definition_id`, `definition_key`, `definition_version`, `business_type`, `business_id`, `title`, `status`, `outcome`, `current_stage`, `context_json`, `correlation_id`, `idempotency_key`, `created_by`, `created_at`, `updated_at`, `completed_at`

### 阶段 A 领域事件 Outbox

- `domain_event_consumer_offsets` (6)：`id`, `consumer_name`, `event_type`, `last_event_id`, `last_outbox_id`, `updated_at`
- `domain_event_dead_letters` (16)：`id`, `outbox_id`, `event_id`, `consumer_name`, `event_type`, `event_version`, `payload_json`, `error`, `attempts`, `resolution_status`, `correlation_id`, `created_at`, `updated_at`, `resolved_by`, `resolved_at`, `resolution_note`
- `domain_event_deliveries` (11)：`id`, `consumer_name`, `outbox_id`, `event_id`, `status`, `attempts`, `last_error`, `correlation_id`, `idempotency_key`, `created_at`, `processed_at`
- `domain_events_outbox` (21)：`id`, `event_id`, `event_type`, `event_version`, `aggregate_type`, `aggregate_id`, `payload_json`, `correlation_id`, `idempotency_key`, `status`, `attempts`, `max_attempts`, `next_attempt_at`, `lease_owner`, `lease_token`, `lease_expires_at`, `last_error`, `claim_reason`, `created_at`, `updated_at`, `processed_at`

### 阶段 A 通知中心

- `notification_deliveries` (22)：`id`, `alert_event_id`, `source_outbox_id`, `event_type`, `severity`, `recipient`, `channel`, `title`, `message`, `status`, `delivery_mode`, `dedupe_key`, `correlation_id`, `attempts`, `max_attempts`, `next_attempt_at`, `claim_token`, `last_error`, `digest_id`, `created_at`, `updated_at`, `delivered_at`
- `notification_delivery_attempts` (8)：`id`, `delivery_id`, `attempt_no`, `channel`, `status`, `error`, `correlation_id`, `attempted_at`
- `notification_digests` (15)：`id`, `username`, `window_start`, `window_end`, `scheduled_for`, `status`, `item_count`, `attempts`, `max_attempts`, `last_error`, `correlation_id`, `dedupe_key`, `created_at`, `updated_at`, `sent_at`
- `notification_oncall_agents` (9)：`id`, `principal_username`, `agent_username`, `starts_at`, `ends_at`, `enabled`, `created_by`, `created_at`, `updated_at`
- `notification_preferences` (12)：`id`, `username`, `timezone`, `dnd_enabled`, `dnd_start`, `dnd_end`, `digest_enabled`, `digest_frequency`, `digest_hour`, `digest_minute`, `created_at`, `updated_at`
- `notification_subscriptions` (10)：`id`, `username`, `event_type`, `min_severity`, `channels_json`, `delivery_mode`, `enabled`, `created_by`, `created_at`, `updated_at`

### 阶段 A 主数据登记表

- `master_organizations` (10)：`id`, `code`, `name`, `parent_id`, `status`, `owner`, `description`, `created_by`, `created_at`, `updated_at`
- `master_service_catalog` (12)：`id`, `code`, `name`, `description`, `criticality`, `status`, `owning_org_id`, `vendor_id`, `owner_username`, `created_by`, `created_at`, `updated_at`
- `master_vendors` (10)：`id`, `code`, `name`, `status`, `risk_level`, `contact_ref`, `description`, `created_by`, `created_at`, `updated_at`

### 核心运维（账号、资产、告警、批量、审计）

- `alert_events` (15)：`id`, `rule_id`, `rule_name`, `asset_id`, `hostname`, `severity`, `metric`, `current_value`, `threshold`, `message`, `status`, `dispatch_status`, `fired_at`, `acknowledged_by`, `resolved_at`
- `alert_notification_outbox` (17)：`id`, `event_id`, `channel_id`, `kind`, `channel_name`, `title`, `message`, `status`, `attempts`, `max_attempts`, `next_attempt_at`, `last_attempt_at`, `delivered_at`, `last_error`, `claim_token`, `created_at`, `updated_at`
- `alert_rules` (16)：`id`, `name`, `metric`, `operator`, `threshold`, `severity`, `target_group`, `silence_minutes`, `silenced_until`, `denoise_window_seconds`, `for_seconds`, `notify_on_resolve`, `enabled`, `channel_ids`, `created_at`, `updated_at`
- `audit_chain_head` (3)：`id`, `last_hash`, `last_id`
- `audit_logs` (13)：`id`, `username`, `module`, `action`, `target`, `detail`, `client_ip`, `status`, `correlation_id`, `prev_hash`, `entry_hash`, `app_id`, `created_at`
- `batch_job_results` (11)：`id`, `job_id`, `asset_id`, `hostname`, `ip`, `status`, `exit_code`, `stdout`, `stderr`, `duration_ms`, `executed_at`
- `batch_jobs` (15)：`id`, `name`, `execution_type`, `command`, `target_asset_ids`, `status`, `total_targets`, `success_count`, `failed_count`, `operator`, `duration_ms`, `created_at`, `claim_token`, `claimed_at`, `finished_at`
- `metric_snapshots` (11)：`id`, `asset_id`, `hostname`, `cpu_usage`, `mem_usage`, `disk_usage`, `disk_io_mbps`, `net_in_kbps`, `net_out_kbps`, `load_avg`, `recorded_at`
- `notification_channels` (6)：`id`, `name`, `channel_type`, `config_json`, `enabled`, `created_at`
- `ops_seed_lock` (3)：`id`, `acquired_at`, `owner`
- `server_assets` (29)：`id`, `hostname`, `ip`, `port`, `ssh_user`, `auth_type`, `ssh_password`, `ssh_key`, `ssh_host_key_fingerprint`, `group_name`, `region`, `os_info`, `cpu_cores`, `memory_gb`, `disk_gb`, `tags`, `status`, `cpu_usage`, `mem_usage`, `disk_usage`, `disk_io_mbps`, `net_in_kbps`, `net_out_kbps`, `load_avg`, `services_json`, `description`, `last_heartbeat`, `created_at`, `updated_at`
- `system_logs` (8)：`id`, `asset_id`, `hostname`, `service`, `level`, `message`, `source`, `created_at`
- `users` (11)：`id`, `username`, `password_hash`, `full_name`, `role`, `email`, `is_active`, `aam_subject`, `token_version`, `created_at`, `last_login_at`

### 应用治理与研发交付

- `alert_collaborations` (12)：`id`, `app_id`, `alert_event_id`, `title`, `severity`, `status`, `summary`, `assignee_user_id`, `created_by`, `promoted_wiki_id`, `created_at`, `updated_at`
- `app_announcements` (10)：`id`, `app_id`, `title`, `content`, `planned_update_time`, `env`, `severity`, `is_pinned`, `created_by`, `created_at`
- `app_permissions` (10)：`id`, `app_id`, `user_id`, `role`, `envs`, `granted_by`, `expires_at`, `is_active`, `created_at`, `updated_at`
- `app_servers` (6)：`id`, `app_id`, `server_id`, `env`, `role_label`, `created_at`
- `app_variables` (15)：`id`, `app_id`, `var_type`, `level`, `target_node_id`, `paas_group`, `scope_type`, `scope_ref`, `key`, `value_enc`, `is_secret`, `description`, `updated_by`, `created_at`, `updated_at`
- `applications` (28)：`id`, `code`, `name`, `department`, `tier`, `owner_user_id`, `owner_username`, `dev_owner_user_id`, `dev_owner_username`, `qa_owner_user_id`, `qa_owner_username`, `ops_owner_user_id`, `ops_owner_username`, `description`, `dev_registry`, `preprod_registry`, `prod_registry`, `gitea_repo`, `coolify_app_uuid`, `traefik_domain`, `architecture_type`, `architecture_mermaid`, `architecture_image_path`, `architecture_image_url`, `status`, `created_by`, `created_at`, `updated_at`
- `collaboration_comments` (6)：`id`, `collaboration_id`, `author_user_id`, `content`, `mentions_json`, `created_at`
- `image_promotions` (12)：`id`, `app_id`, `source_image_id`, `target_image_id`, `source_env`, `target_env`, `image_digest`, `bundle_id`, `mode`, `status`, `promoted_by`, `created_at`
- `image_records` (11)：`id`, `app_id`, `env`, `registry_url`, `image_name`, `image_tag`, `image_digest`, `git_commit`, `source_image_id`, `pushed_by`, `created_at`
- `notifications` (8)：`id`, `user_id`, `category`, `title`, `content`, `link_path`, `is_read`, `created_at`
- `paas_integrations` (11)：`id`, `gitea_url`, `gitea_token`, `coolify_url`, `coolify_token`, `traefik_api_url`, `enabled`, `last_check_status`, `last_check_at`, `updated_by`, `updated_at`
- `permission_requests` (15)：`id`, `app_id`, `applicant_user_id`, `applicant_username`, `role`, `envs`, `duration_days`, `requested_expires_at`, `reason`, `status`, `reviewer_user_id`, `reviewer_username`, `review_comment`, `reviewed_at`, `created_at`
- `pipeline_runs` (18)：`id`, `pipeline_id`, `app_id`, `version_ref`, `change_summary`, `change_doc`, `status`, `execution_mode`, `submitted_by`, `qa_signed_by`, `ops_approved_by`, `dev_image_id`, `preprod_image_id`, `prod_image_id`, `bundle_id`, `announcement_id`, `started_at`, `finished_at`
- `pipeline_step_runs` (12)：`id`, `run_id`, `stage_index`, `step_index`, `step_type`, `step_name`, `status`, `logs`, `output_json`, `actor_user_id`, `started_at`, `finished_at`
- `release_bundles` (14)：`id`, `app_id`, `version_ref`, `image_record_id`, `image_digest`, `change_content_json`, `variable_manual_json`, `artifact_media_json`, `qa_diff_report_json`, `qa_signed_by`, `qa_signed_at`, `bundle_sha256`, `is_frozen`, `created_at`
- `software_downloads` (5)：`id`, `package_id`, `user_id`, `client_ip`, `downloaded_at`
- `software_packages` (16)：`id`, `name`, `category`, `version`, `os_arch`, `storage_mode`, `file_path`, `external_url`, `file_size`, `sha256`, `is_baseline`, `status`, `release_notes`, `uploaded_by`, `created_at`, `updated_at`
- `variable_import_logs` (13)：`id`, `app_id`, `scope_type`, `scope_ref`, `filename`, `operator`, `added_count`, `updated_count`, `skipped_count`, `error_count`, `change_reason`, `summary_json`, `created_at`
- `visual_pipelines` (10)：`id`, `app_id`, `name`, `description`, `template_key`, `stages_json`, `execution_mode`, `created_by`, `created_at`, `updated_at`
- `wiki_images` (9)：`id`, `app_id`, `page_id`, `name`, `original_name`, `content_type`, `size`, `uploaded_by`, `created_at`
- `wiki_page_versions` (9)：`id`, `page_id`, `app_id`, `version`, `title`, `content_md`, `content_size`, `updated_by`, `created_at`
- `wiki_pages` (11)：`id`, `app_id`, `parent_id`, `title`, `slug`, `category`, `content_md`, `version`, `updated_by`, `created_at`, `updated_at`

### 基础设施与变更控制

- `change_tickets` (12)：`id`, `ticket_no`, `title`, `scope`, `status`, `valid_from`, `valid_until`, `note`, `created_by`, `revoked_by`, `revoked_at`, `created_at`
- `change_windows` (9)：`id`, `name`, `reason`, `scope`, `starts_at`, `ends_at`, `enabled`, `created_by`, `created_at`
- `cmdb_dependencies` (13)：`id`, `source_type`, `source_id`, `source_name`, `target_type`, `target_id`, `target_name`, `relation_type`, `criticality`, `description`, `created_by`, `created_at`, `updated_at`
- `infra_clusters` (6)：`id`, `code`, `name`, `description`, `region`, `created_at`
- `infra_dr_drills` (17)：`id`, `code`, `cluster_id`, `name`, `mode`, `status`, `target_rpo_seconds`, `target_rto_seconds`, `actual_rpo_seconds`, `actual_rto_seconds`, `steps_json`, `note`, `started_by`, `started_at`, `finished_at`, `created_by`, `created_at`
- `infra_host_inspections` (10)：`id`, `host_id`, `cluster_id`, `hostname`, `status`, `summary`, `metrics_json`, `issues_json`, `inspected_by`, `inspected_at`
- `infra_hosts` (23)：`id`, `cluster_id`, `hostname`, `role`, `ip`, `port`, `ssh_user`, `conn_timeout`, `tofu_policy`, `idc`, `env`, `spec`, `os_info`, `key_state`, `fingerprint`, `latency_ms`, `status`, `cpu_usage`, `mem_usage`, `disk_usage`, `last_inspected_at`, `created_at`, `updated_at`
- `infra_middleware_params` (13)：`id`, `cluster_id`, `component`, `instance`, `env`, `param_key`, `param_value`, `unit`, `risk_level`, `description`, `updated_by`, `created_at`, `updated_at`
- `infra_network_policies` (16)：`id`, `cluster_id`, `name`, `kind`, `source`, `destination`, `port`, `protocol`, `action`, `priority`, `tls_mode`, `enabled`, `description`, `updated_by`, `created_at`, `updated_at`

### 发布冻结窗口

- `change_freeze_windows` (9)：`id`, `name`, `reason`, `application`, `starts_at`, `ends_at`, `enabled`, `created_by`, `created_at`

### 发布审核与交付

- `release_audit_env_assets` (10)：`id`, `category`, `service_name`, `release_date`, `version`, `image_digest`, `item_key`, `item_value`, `status`, `updated_at`
- `release_audit_env_history` (15)：`id`, `asset_id`, `old_category`, `old_service_name`, `old_release_date`, `old_item_key`, `old_item_value`, `old_status`, `new_category`, `new_service_name`, `new_release_date`, `new_item_key`, `new_item_value`, `new_status`, `changed_at`
- `release_audit_knowledge` (5)：`id`, `title`, `category`, `content`, `created_at`
- `release_audit_pipelines` (11)：`id`, `commit_id`, `branch`, `author`, `service_name`, `release_date`, `commit_msg`, `git_diff`, `paas_status`, `deploy_env`, `created_at`
- `release_audit_runs` (11)：`id`, `service_name`, `release_date`, `pipeline_id`, `verdict`, `summary`, `diff_json`, `trace_json`, `report_md`, `created_by`, `created_at`
- `release_audit_settings` (2)：`key`, `value`
- `release_batch_deployments` (18)：`id`, `application`, `release_date`, `version`, `image_digest`, `environment`, `hosts_json`, `results_json`, `status`, `total_hosts`, `success_count`, `failed_count`, `requested_by`, `approval_id`, `note`, `started_at`, `finished_at`, `created_at`
- `release_deployment_runs` (17)：`id`, `pipeline_id`, `pipeline_name`, `pipeline_type`, `application`, `release_date`, `version`, `image_digest`, `status`, `stages_json`, `logs_json`, `requested_by`, `approval_id`, `note`, `started_at`, `finished_at`, `created_at`
- `release_production_approvals` (11)：`id`, `application`, `release_date`, `title`, `document_content`, `status`, `submitted_by`, `reviewed_by`, `review_comment`, `created_at`, `reviewed_at`
- `release_standard_pipelines` (10)：`id`, `name`, `pipeline_type`, `description`, `stages_json`, `requires_approval`, `enabled`, `created_by`, `created_at`, `updated_at`

### ITSM 变更与重大故障

- `itsm_change_approvals` (12)：`id`, `change_id`, `approver`, `level`, `stage`, `required_role`, `decision`, `comment`, `approval_token`, `aam_verified`, `decided_at`, `created_at`
- `itsm_change_executions` (8)：`id`, `change_id`, `executor`, `center`, `external_run_ref`, `result`, `evidence_digest`, `created_at`
- `itsm_change_post_reviews` (9)：`id`, `change_id`, `outcome`, `incident_ref`, `lesson`, `action_items_json`, `reviewed_by`, `reviewed_at`, `created_at`
- `itsm_change_requests` (28)：`id`, `change_no`, `title`, `description`, `change_type`, `application_id`, `application`, `system_tier`, `impact_scope`, `rollback_plan`, `planned_start`, `planned_end`, `status`, `applicant`, `cab_approvers_json`, `dual_approval_required`, `required_approvals`, `approval_mode`, `emergency_exemption_no`, `emergency_exemption_note`, `pvt_result`, `pvt_summary`, `pvt_verified_by`, `pvt_verified_at`, `submitted_at`, `closed_at`, `created_at`, `updated_at`
- `itsm_emergency_exemptions` (12)：`id`, `exemption_no`, `ticket_id`, `reason`, `expires_at`, `reviewer`, `status`, `created_by`, `post_review_id`, `reviewed_at`, `created_at`, `updated_at`
- `itsm_inbox_read_receipts` (4)：`id`, `username`, `item_id`, `read_at`
- `itsm_major_incident_reports` (20)：`id`, `incident_no`, `title`, `severity`, `application`, `summary`, `impact_scope`, `regulatory_report`, `root_cause`, `rca`, `action_items_json`, `status`, `detected_at`, `resolved_at`, `reported_at`, `closed_at`, `created_by`, `closed_by`, `created_at`, `updated_at`

### ITSM 问题、SLA、知识与改进行动

- `itsm_business_calendars` (9)：`id`, `code`, `name`, `timezone`, `weekly_schedule_json`, `holidays_json`, `enabled`, `created_at`, `updated_at`
- `itsm_improvement_actions` (15)：`id`, `action_no`, `title`, `description`, `source_type`, `source_ref`, `problem_id`, `owner`, `priority`, `status`, `due_at`, `completed_at`, `created_by`, `created_at`, `updated_at`
- `itsm_knowledge_articles` (15)：`id`, `article_no`, `title`, `summary`, `content`, `category`, `status`, `workflow_instance_id`, `author`, `reviewer`, `published_at`, `retired_at`, `retire_reason`, `created_at`, `updated_at`
- `itsm_known_errors` (16)：`id`, `known_error_no`, `problem_id`, `title`, `symptom`, `root_cause`, `workaround`, `status`, `workflow_instance_id`, `created_by`, `reviewed_by`, `published_at`, `retired_at`, `retire_reason`, `created_at`, `updated_at`
- `itsm_problem_incident_links` (8)：`id`, `problem_id`, `incident_source`, `incident_id`, `incident_ref`, `evidence_digest`, `linked_by`, `created_at`
- `itsm_problems` (26)：`id`, `problem_no`, `title`, `description`, `severity`, `status`, `application_id`, `service_id`, `owner`, `assigned_to`, `root_cause`, `workaround`, `evidence_json`, `change_ref`, `execution_ref`, `execution_evidence_digest`, `resolution_summary`, `reopen_reason`, `reopen_count`, `workflow_instance_id`, `correlation_id`, `created_by`, `created_at`, `updated_at`, `resolved_at`, `closed_at`
- `itsm_sla_policies` (15)：`id`, `code`, `name`, `description`, `service_id`, `severity`, `response_minutes`, `resolution_minutes`, `calendar_id`, `pause_statuses_json`, `escalation_rules_json`, `enabled`, `created_by`, `created_at`, `updated_at`
- `itsm_sla_trackers` (13)：`id`, `policy_id`, `subject_type`, `subject_id`, `started_at`, `paused_at`, `pause_reason`, `paused_seconds_total`, `last_state`, `escalation_level`, `last_evaluated_at`, `created_at`, `updated_at`

### QA 门禁

- `qa_quality_waivers` (8)：`id`, `gate_id`, `vulnerability_id`, `reason`, `approved_by`, `expires_at`, `revoked_at`, `created_at`
- `qa_test_env_reservations` (14)：`id`, `environment`, `application`, `baseline_version`, `image_digest`, `purpose`, `owner`, `lock_token`, `status`, `acquired_at`, `expires_at`, `released_at`, `force_released`, `created_at`
- `qa_test_gate_records` (19)：`id`, `application`, `version`, `image_digest`, `test_plan`, `automation_pass_rate`, `coverage`, `sast_status`, `sast_summary_json`, `sca_status`, `sca_summary_json`, `image_scan_status`, `image_scan_summary_json`, `sbom_attachment`, `sbom_digest`, `signature_status`, `created_by`, `created_at`, `updated_at`
- `qa_uat_signoffs` (13)：`id`, `test_gate_id`, `application`, `version`, `image_digest`, `business_owner`, `qa_owner`, `conclusion`, `opinion`, `signed_at`, `created_by`, `signature_hash`, `created_at`

### 可观测性与协同

- `obs_alert_escalation_events` (9)：`id`, `source_type`, `source_id`, `policy_id`, `stage`, `notified_to`, `channel`, `detail`, `created_at`
- `obs_alert_escalation_policies` (12)：`id`, `name`, `severity`, `ack_timeout_seconds`, `notify_secondary`, `notify_manager`, `secondary_target`, `manager_target`, `enabled`, `created_by`, `created_at`, `updated_at`
- `obs_alert_rules` (17)：`id`, `code`, `name`, `target`, `metric`, `operator`, `threshold`, `unit`, `duration_seconds`, `severity`, `enabled`, `state`, `channels_json`, `last_fired_at`, `created_by`, `created_at`, `updated_at`
- `obs_incident_responders` (7)：`id`, `incident_id`, `name`, `role`, `team`, `state`, `acked_at`
- `obs_incident_timeline` (6)：`id`, `incident_id`, `kind`, `actor`, `text`, `created_at`
- `obs_incidents` (16)：`id`, `code`, `title`, `severity`, `status`, `summary`, `commander`, `owner`, `impact_json`, `systems_json`, `alert_rule_id`, `created_by`, `created_at`, `updated_at`, `resolved_at`, `promoted_wiki_id`
- `obs_log_entries` (7)：`id`, `ts`, `service`, `level`, `message`, `trace_id`, `host`
- `obs_oncall_shifts` (12)：`id`, `shift_date`, `day_label`, `primary_name`, `secondary_name`, `manager_name`, `phone_masked`, `shift_range`, `changed`, `change_note`, `changed_by`, `updated_at`
- `obs_routing_rules` (11)：`id`, `name`, `match_severity`, `match_target`, `channels_json`, `dedup_window_seconds`, `enabled`, `description`, `updated_by`, `created_at`, `updated_at`
- `obs_trace_spans` (10)：`id`, `trace_id`, `span_id`, `parent_span_id`, `service`, `operation`, `status`, `duration_ms`, `started_at`, `attributes_json`
- `obs_wiki_docs` (10)：`id`, `title`, `category`, `tags_json`, `summary`, `content_md`, `source_incident_id`, `created_by`, `created_at`, `updated_at`

### 值班交接

- `obs_shift_handover_audits` (11)：`id`, `handover_id`, `seq`, `action`, `actor_username`, `actor_role`, `detail`, `snapshot_hash`, `prev_hash`, `entry_hash`, `created_at`
- `obs_shift_handovers` (20)：`id`, `handover_no`, `shift_date`, `outgoing_operator`, `outgoing_role`, `incoming_operator`, `incoming_role`, `status`, `notes`, `summary_json`, `alerts_count`, `incidents_count`, `changes_count`, `ack_comment`, `acknowledged_by`, `acknowledged_at`, `audit_head_hash`, `audit_event_count`, `created_at`, `updated_at`

### PAM 临时授权

- `pam_privilege_grants` (21)：`id`, `request_no`, `applicant`, `asset_id`, `asset_name`, `operation`, `reason`, `duration_minutes`, `high_risk`, `status`, `approved_by`, `approval_comment`, `rejected_by`, `approved_at`, `starts_at`, `expires_at`, `revoked_at`, `revoked_by`, `revoke_reason`, `created_at`, `updated_at`

### DR/BCM

- `dr_bcm_drill_executions` (37)：`id`, `code`, `name`, `target_id`, `runbook_id`, `mode`, `status`, `target_code_snapshot`, `application_snapshot`, `application_name_snapshot`, `system_tier_snapshot`, `target_rto_seconds`, `target_rpo_seconds`, `actual_rto_seconds`, `actual_rpo_seconds`, `rto_met`, `rpo_met`, `overall_passed`, `runbook_snapshot_json`, `step_logs_json`, `fault_injections_json`, `check_results_json`, `conclusion`, `conclusion_note`, `archive_summary`, `archived`, `archived_at`, `archived_by`, `started_by`, `started_at`, `switched_at`, `verifying_at`, `finished_at`, `notes`, `created_by`, `created_at`, `updated_at`
- `dr_bcm_runbooks` (11)：`id`, `code`, `name`, `target_id`, `mode`, `version`, `description`, `steps_json`, `created_by`, `created_at`, `updated_at`
- `dr_bcm_targets` (21)：`id`, `code`, `application`, `application_name`, `system_tier`, `rto_seconds`, `rpo_seconds`, `owner`, `primary_datacenter`, `standby_datacenter`, `primary_cluster`, `standby_cluster`, `topology_json`, `description`, `last_drill_status`, `last_drill_passed`, `last_drill_at`, `last_drill_id`, `created_by`, `created_at`, `updated_at`

### 服务门户

- `portal_maintenance_windows` (18)：`id`, `code`, `title`, `description`, `maintenance_type`, `starts_at`, `ends_at`, `affected_applications_json`, `affected_channels_json`, `impact_level`, `announcement`, `status`, `cancelled_at`, `cancelled_by`, `created_by`, `updated_by`, `created_at`, `updated_at`
- `portal_service_catalog_requests` (22)：`id`, `request_no`, `request_type`, `title`, `reason`, `application_id`, `application_code`, `application_name`, `environment`, `permission_name`, `planned_start`, `planned_end`, `priority`, `status`, `requester_user_id`, `requester_username`, `requester_role`, `audit_head_hash`, `audit_event_count`, `completed_at`, `created_at`, `updated_at`
- `portal_service_progress_nodes` (14)：`id`, `request_id`, `node_key`, `sequence`, `name`, `description`, `status`, `actor_username`, `actor_role`, `comment`, `started_at`, `completed_at`, `created_at`, `updated_at`
- `portal_service_request_audits` (14)：`id`, `request_id`, `seq`, `action`, `node_id`, `node_key`, `actor_username`, `actor_role`, `from_status`, `to_status`, `detail`, `prev_hash`, `entry_hash`, `created_at`

### 凭据与证书台账

- `secrets_access_events` (7)：`id`, `asset_id`, `actor`, `action`, `result`, `evidence_digest`, `created_at`
- `secrets_assets` (21)：`id`, `name`, `kind`, `environment`, `owner`, `provider`, `provider_ref`, `version`, `fingerprint`, `not_before`, `not_after`, `expires_at`, `rotation_days`, `status`, `last_rotated_at`, `last_verified_at`, `labels`, `source_table_ref`, `public_cert_pem`, `created_at`, `updated_at`
