# 银行新子系统架构草案（2026-12-19）

> 状态：DSH-6 规划稿，尚未实现；用于后续拆分独立子系统与接口评审。现有发布审核/审批/封板实现仍是兼容基线。

## 1. ITSM / 变更与封板日历中心

### 1.1 职责边界

- 统一受理变更单（标准化、紧急、常规）、风险评估、实施/回滚方案、审批链、排期与实施窗口。
- 封板日历是全行/多环境共享的权威窗口源；发布中心在创建生产执行前同步校验，不能仅在 UI 隐藏按钮。
- ITSM 不直接执行生产命令；只保存发布中心返回的执行引用、结果摘要与复盘结论。

### 1.2 数据模型（建议表名）

| 实体 | 核心字段 | 约束/说明 |
|---|---|---|
| `itsm_change_tickets` | `id, ticket_no, title, change_type(standard/normal/emergency), risk_level, application, environment, planned_start_at, planned_end_at, status, submitted_by, implementation_plan, rollback_plan, created_at, updated_at` | `ticket_no` 唯一；状态 `draft/submitted/approved/rejected/scheduled/implementing/succeeded/failed/rolled_back/cancelled/closed`；时间统一存 naive UTC、API 输出带 `Z` |
| `itsm_change_approvals` | `id, ticket_id, stage, required_role, reviewer, decision, comment, decided_at` | `(ticket_id, stage, reviewer)` 唯一；硬性 SoD：`reviewer != submitted_by`，不同阶段可配置独立复核人；决策仅允许处理 `pending`，条件更新防并发双签 |
| `change_freeze_windows` | `id, name, reason, application(NULL=全局), starts_at, ends_at, enabled, created_by, created_at` | 沿用当前发布中心的表/迁移 `v24`；未来由日历中心维护、发布中心只读订阅或同库查询；`[starts_at, ends_at)` 生效 |
| `itsm_change_schedule` | `id, ticket_id, window_id, resource_key, reserved_start_at, reserved_end_at, capacity_state` | 窗口必须完全落在已批准变更单和未封板区间内；`resource_key` 可用于应用/集群/机房容量冲突检测 |
| `itsm_change_executions` | `id, ticket_id, executor, center(release/pipeline/manual), external_run_ref, started_at, finished_at, result, evidence_digest` | 仅存引用与证据摘要，不复制流水详情；`external_run_ref` 对应发布部署运行/手工任务编号 |
| `itsm_change_post_reviews` | `id, ticket_id, outcome, incident_ref, lesson, action_items_json, reviewed_by, reviewed_at` | 失败/回滚变更必须复盘；改进项可转为新任务 |

所有主表使用整数主键、审计字段与必要联合索引：审批 `(ticket_id, status)`，排期 `(resource_key, reserved_start_at, reserved_end_at)`，窗口 `(enabled, starts_at, ends_at)`。删除采用状态关闭，保留合规历史。

### 1.3 API 契约草案

统一前缀 `/api/v1/itsm`，沿用现有 JWT/RBAC 与审计哈希链；读需登录，提交需 operator，审批/封板管理需 admin（后续可细分变更经理角色）。

| 方法与路径 | 请求要点 | 响应/错误 |
|---|---|---|
| `POST /changes` | `title, change_type, risk_level, application, environment, planned_start_at, planned_end_at, implementation_plan, rollback_plan` | `201 {item}`；危险窗口/字段非法 `422` |
| `GET /changes?status=&application=&window_start=&window_end=` | 过滤与分页参数 | `200 {items, total}` |
| `POST /changes/{id}/submit` | 空体或幂等键 | `200 {item}`；仅 `draft` 可提交，其他 `409` |
| `POST /changes/{id}/approvals/{stage}/decide` | `decision(approved/rejected), comment` | `200 {item}`；自提自批 `403`，重复决策 `409`，记录失败审计 `ITSM_APPROVAL_SOD_DENIED` |
| `GET /freeze-windows/current?application=&at=` | 可选应用与评估时刻 | `200 {frozen, window}`；与发布中心现有响应结构一致 |
| `POST /freeze-windows` / `POST /freeze-windows/{id}/disable` | 创建或提前解除 | `201/200 {item}`；需 admin，写成功审计 |
| `GET /calendar?application=&from=&to=` | 日历区间 | `200 {freeze_windows, changes, capacity_conflicts}` |
| `POST /changes/{id}/executions` | `external_run_ref, center, result, evidence_digest` | `201 {item}`；仅已批准且处于实施窗口的变更单可登记 |
| `POST /changes/{id}/post-review` | `outcome, incident_ref, lesson, action_items` | `201 {item}` |

API 只做编排和状态机；禁止把密码、私钥、令牌放进变更内容/审计 detail，敏感附件走凭据中心引用。

### 1.4 与发布审核的联动点

1. **提交审批**：现 `ReleaseProductionApproval` 的 `submitted_by != reviewer` 经验证后保留；后续由 ITSM 审批链提供统一签核证据，发布中心仍保留本地硬门禁，不能依赖前端状态。
2. **生产前检查**：当前 `ensure_release_window_open(db, application)` 在 `deploy_pipeline` / `create_batch_deployment` 的生产分支执行，命中活动窗口抛 `ChangeFreezeError` 并由 API 映射 `409`。新中心接管日历时，将查询实现替换为带短缓存失效的远程客户端或只读库视图，保持同一错误语义与审计动作。
3. **变更单绑定执行**：生产部署请求新增可选 `itsm_ticket_id`；启用 ITSM 强制模式后必须为已批准、计划窗口覆盖当前时刻、应用/环境匹配的变更单，否则 `409`。部署运行写入执行引用，失败/回滚回写 ITSM。
4. **紧急例外**：仅显式 `emergency` 审批链 + 独立 break-glass 角色可创建带到期时间、原因、复核人的例外；仍写审计与事后复盘，不提供静默绕过开关。
5. **审计与指标**：共用现有 `record_audit`（v2 链），事件动作以 `ITSM_*` 命名；指标至少包括活动封板窗口数、待审批时长、变更成功率、回滚率、未复盘数量。

## 2. 凭据与证书 / 密钥治理中心（Secrets & KMS/PKI）

### 2.1 职责边界

- 统一凭据、TLS 证书、SSH 凭据、数据库账号、内部签名密钥的生命周期台账、到期提醒、轮换编排与证据留存。
- 生产秘密值由 Vault/KMS/HSM 或银行既有密钥平台托管；本中心保存**引用、版本、元数据、状态、密文信封或 provider key id**，默认不回显明文、不导出私钥。沿用现有 `OPS_DATA_KEY` 字段加密仅作小体和迁移兼容，不代替专用密钥平台。

### 2.2 数据模型（建议）

| 实体 | 核心字段 | 说明 |
|---|---|---|
| `cred_assets` | `id, name, kind(tls_cert/ssh_key/db_credential/api_secret/signing_key), environment, owner, provider, provider_ref, version, fingerprint, issued_at, not_before, expires_at, rotation_days, status, last_rotated_at, last_verified_at` | `(provider, provider_ref, version)` 唯一；`status=active/rotation_due/rotating/revoked/expired`；只存引用与公开指纹 |
| `certificate_records` | `id, cred_asset_id, common_name, sans_json, issuer, serial, not_before, not_after, chain_fingerprint, revocation_url, renewed_by` | 证书透明台账；与 `cred_assets` 一对一/一对多历史版本 |
| `credential_rotation_tasks` | `id, cred_asset_id, reason(expiry/manual/incident), due_at, started_at, finished_at, status, attempt, candidate_version, verified_targets_json, error_code, operator` | 状态 `pending/running/verifying/promoted/failed/rolled_back`；同一资产同一时刻仅一个活动任务（唯一条件索引或锁） |
| `kms_key_metadata` | `id, provider, key_id, purpose, algorithm, version_id, state, created_at, rotate_after, disabled_at` | 不保存秘密材料；记录用途、算法、版本和状态 |
| `credential_access_events` | `id, cred_asset_id, actor, action(issue/read_metadata/rotate/revoke/verify), target, result, client_ip, created_at, evidence_digest` | 与平台审计链关联；敏感读取只记“已授权使用”，不留明文 |

### 2.3 API、任务与监控契约

- `/api/v1/secrets/assets`：登记/更新元数据（写需 admin）、分页过滤、`GET .../{id}` 只返脱敏字段；`.../{id}/rotate` 创建异步轮换任务（幂等键），`.../{id}/revoke` 吊销；`.../{id}/verify` 执行只读连通/验签/到期校验。
- `/api/v1/pki/certificates`：导入证书链公开部分、上传 CSR/触发签发（由插件对接 CA）、续签、吊销；`GET /pki/certificates/expiring?within_days=30` 返回按到期排序列表。
- `/api/v1/kms/keys`：列出 provider key 元数据、创建用途绑定与版本轮换计划、禁用/销毁审批引用；具体密码学操作由 provider 插件完成。
- 分钟/小时级 scheduler 任务扫描 `expires_at`、`rotation_days`：T-30/T-7/T-1 生成告警与待轮换任务，避免重复事件用 dedup key；Prometheus 增加 `aether_credential_expires_seconds{kind,environment,owner}`、`aether_certificate_expired_total`、`aether_rotation_tasks_failed_total`、最近成功轮换时间等指标。
- 轮换安全流程：生成候选版本 → 在受控目标验证（SSH 登录/TLS 握手/数据库只读连接/签名验签）→ 灰度或双版本重叠 → 原子提升 active 版本 → 观察期内保留旧版本用于回滚 → 显式吊销旧版本。失败不覆盖仍有效的旧版本；所有状态迁移写审计并关联变更单。
- 权限：读取元数据需登录且按 owner/environment 授权；任何秘密值使用走短期租约/代理解密，取消永久明文下载；双人审批用于生产根证书、CA 私钥、签名根密钥及批量吊销。

### 2.4 现有系统接入与国密适配位

- 首批接入现有基础设施 SSH `server_assets` 凭据（当前以 `enc:v1:` 存储）、通知渠道密钥和发布中心 LLM API key：资产表增可选 `cred_asset_id`，旧字段仅过渡；新写入不再复制明文到业务表。迁移先双读核对、后切写、最终清理，不直接批量删除现有密文。
- 定义 provider SPI：`issue/rotate/revoke/read_metadata/verify`；实现可分为 Vault、云 KMS、企业 CA、本地开发 mock。业务层仅依赖接口与状态机，凭据值不穿过审计/日志/响应模型。
- 国密适配位：在 `CryptoProvider` 增可选 `sm2_sign/sm2_verify`、`sm2_encrypt/sm2_decrypt`、`sm3_digest`、`sm4_encrypt/sm4_decrypt` 能力声明与算法枚举 `SM2/SM3/SM4`；PKI provider 支持 SM2 证书链解析与验签字段映射，TLS 探测可由支持国密套件的独立网关/采集器执行。未装合规密码模块时能力探测失败并显式报错，不伪报支持；实际商用密码合规由选定 HSM/SDK/CA 评测决定。
- 交付分期：P1 只读台账 + 到期告警 + SSH/TLS 验活；P2 双版本轮换与回滚、Prometheus 指标、审计闭环；P3 KMS/HSM/国密 provider 与企业 CA 深度集成、跨区域灾备。

## 3. 边界与开放问题

- 两中心均先以现有单体/独立子系统共享库或明确的内部 API 契约接入，避免跨库双写；若独立部署，采用 outbox + 幂等消费同步冻结/审批事件，不把数据库连接跨域暴露。
- 关键待评审：角色矩阵（变更经理、安全管理员、审计员）、值班窗口/节假日时区、租户隔离、容灾等级、既有 Vault/CA/HSM 选型与国密合规范围。上述事项确定前，仅以兼容现有审批/封板行为为准，不新增隐式豁免。
