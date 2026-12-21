# 五轮修复与补齐任务书 — dsh（D-50..D-59）

- 日期：2026-12-21
- 所属分支：`feat/standalone-dsh`；工作区：`E:\ops_control_center\worktrees\dsh`
- 起点：先 `git merge main`（main @ `0fa0571`，含四轮收尾与集成修复 `64a3cbd`/`0fa0571`），再开工
- 背景：2026-12-21 全项目多角度缺口审查（功能完整性 / 集成真实性 / 安全 / 可运维性 / 文档 / 契约），本书记录分配给 dsh 的 10 项。反重力侧对应任务书 `TASK_ANTIGRAVITY_ROUND5_FIXES.md`（A-43..A-49）。
- **合并顺序：先反重力、后 dsh**（D-58 的 Bandit 豁免移除依赖 A-44）。

## 本轮明确不派发（避免范围漂移，双方都不要顺手做）

通知摘要 digest、i18n、a11y 深化、威胁模型文档、生产演示数据实际清理（编排侧动作）、git tag 打标、LICENSE 文件（类型待用户确认）、服务器 root 密钥化——均不在任何一方任务内。

## 共享契约（与反重力任务书一字不差；需调整时在交付报告提出，不得单方改动）

### C1 秘钥与证书台账（D-52 ↔ A-45）

- 前缀 `/api/v1/secrets`；`expires_at` 为到期扫描权威字段（tls_cert 时等于 `not_after`）；时间一律 UTC、输出带 `Z`。
- `GET /assets?kind=&environment=&status=&expiring_within_days=&page=&page_size=` → `{"items":[{id,name,kind,environment,owner,provider,provider_ref,version,fingerprint,not_before,not_after,expires_at,rotation_days,status,last_rotated_at,last_verified_at,labels,source_table_ref}],"total"}`——**永不包含密文/明文/私钥材料**。
- `POST /assets`、`PUT /assets/{id}`（admin）；`GET /assets/{id}`（admin/sec_admin/auditor，脱敏）。
- `GET /expiring?within_days=30`（按到期升序）；`POST /assets/{id}/verify`（admin/sec_admin）→ `{"result":"ok|failed|unconfigured","reason","checked_at"}`。
- kind 枚举：`tls_cert|ssh_key|db_credential|api_secret|channel_secret|registry_credential|signing_key`。
- 指标：`aether_secret_expires_seconds{kind,environment}`、`aether_secret_expired_total`、`aether_secret_verify_fail_total`。
- P1 只读台账：不做轮换执行、不迁移现有密文、不新增任何"取值"路径。

### C2 ITSM 变更中心扩展（D-53 ↔ A-46）

- `POST /itsm/changes/{id}/approvals`（admin，配置阶段 `[{stage,required_role}]`）。
- `POST /itsm/changes/{id}/approvals/{stage}/decide` body `{decision:"approved|rejected",comment}` → `200 {item}`；已决策 `409`（条件更新防并发双签）；自提自批 `403` + 审计 `ITSM_APPROVAL_SOD_DENIED`。变更对象新增 `approvals:[{stage,required_role,reviewer,decision,comment,decided_at}]`。
- `GET /itsm/calendar?application=&from=&to=` → `{freeze_windows:[...],changes:[...],capacity_conflicts:[...]}`。
- `POST /itsm/changes/{id}/executions` body `{center:"release|pipeline|manual",external_run_ref,result,evidence_digest}` → `201`。
- `POST /itsm/changes/{id}/post-review` body `{outcome,incident_ref,lesson,action_items}` → `201`；failed/rolled_back 且未复盘的变更置 `closed` → `409`。
- `POST /itsm/emergency-exemptions` body `{ticket_id,reason,expires_at,reviewer}`（admin；审计；到期自动失效；强制关联复盘）。
- `GET /itsm/changes/metrics` → `{active_freeze_windows,avg_approval_hours,change_success_rate,rollback_rate,unreviewed_count}`。
- 前端一律经 `frontend/src/api/itsm.ts` 适配层消费；无 fabricated fallback；未就绪/404 时诚实空态（延续 A-20 规则）。

### C3 通知通道扩展（D-55 ↔ A-49）

- `channel_type` 新增 `feishu`（必填 `webhook_url`、可选 `secret`；HTTP 2xx 视为发送成功）与 `sms`（`provider/phone/template`；未配置 `OPS_SMS_PROVIDER` 时校验与 dispatch 双双诚实失败，不伪造成功）。
- 前端表单字段按类型切换可见性；掩码回传遵循既有 masked 契约（`******`/空敏感字段不覆盖已存值）；类型枚举文案与后端一致。

### C4 前后端契约测试约束（D-59 ↔ 反重力 API 层）

- dsh 在 `tests/test_frontend_api_contract.py` 扫描 `frontend/src/api/**/*.ts` 中的 `/api/v1/...` 路径字面量（含模板串），按宿主映射断言存在于对应宿主的 OpenAPI。
- 反重力约束：新增 API 调用必须以完整路径字面量出现在 `frontend/src/api/**` 模块（模板串可含 `{id}` 段）；不得只靠运行时拼接构造路径；确需动态段（ws、下载等）以可扫描常量定义并在映射表登记。

## D-50（P0）生产定时备份与恢复演练自动化

- 现象：备份仅发生在每次部署的手动步骤（`deploy/prod/deploy_standalone.py:115` 的 pg_dump）；仓库虽有 `backend/scripts/backup_db.py`（含 `--verify-url` 恢复校验，见 `docs/OPERATIONS.md:404`），但无任何定时执行与失败告警；生产为单机+本地盘，是当前最大爆炸半径。
- 要求：
  1. 新增 `deploy/prod/backup/`：夜间备份脚本（pg_dump 自定义格式 + uploads 卷 tar，成对一致性按 OPERATIONS §6.1 的停写纪律；保留 N 份轮转，默认 14）+ 每周恢复演练（`backup_db.py --verify-url` 到临时恢复库）+ `install_backup_timer.sh`（主机 systemd timer 单元模板，`OnCalendar=daily`、`OnFailure` 记日志）。
  2. 备份完成后把 `backup_state.json` 写入 uploads 根（时间、大小、校验和、最近一次恢复演练结果）。
  3. 与 D-51 联动：自监控读取该标记，超过 25 小时未成功备份即告警。
  4. `docs/OPERATIONS.md` §6 增补定时备份小节（安装、轮转、演练、失败处置、备份加密建议）。
- 边界：脚本在仓库内交付并本地可 `--dry-run`；实际安装到生产主机由编排会话在下一次部署执行，不在本任务内。
- 回归测试：轮转/清理/标记解析的纯函数单测；`tests/test_deploy_config.py` 断言新文件与 systemd 单元关键行存在。
- 验收：pytest 全绿；`--dry-run` 输出结构化 JSON 计划。

## D-51（P0）平台自监控与告警接入既有渠道

- 现象：`deploy/prometheus.yml` 仅 6 个抓取目标、无 `rule_files`；全仓无 alertmanager/grafana；`backend/scheduler.py:234-248` 已有授权回收/流水线接管/告警升级任务，但**平台自身**（磁盘、DB/Redis 可达、审计链、备份新鲜度、调度租约）没有任何告警路径——"监控别人的系统没人监控自己"。
- 要求：
  1. scheduler 新增 leader-only 自检任务（默认每小时，新配置 `OPS_PLATFORM_SELFCHECK_INTERVAL_SECONDS`）：DB roundtrip、Redis ping（若配置）、数据目录磁盘水位（`OPS_PLATFORM_DISK_WARN_PERCENT` 默认 85）、审计链快速核验（复用现有 verifier）、调度租约状态、D-50 备份新鲜度；未配置项如实输出 `unconfigured`，不伪造。
  2. 告警经现有 notification 渠道分发：仅向配置了 `platform_alerts: true` 的渠道发送（安全默认：不配置即不发送）；dedup key + 恢复通知遵循 alert-engine 既有契约（含 notify_on_resolve）。
  3. `/metrics` 新增：`aether_platform_selfcheck_up`、`aether_platform_disk_free_bytes{dir}`、`aether_backup_age_seconds`、`aether_audit_chain_ok`。
  4. 新增 `deploy/prometheus-rules.yml` 最小规则集（up==0、selfcheck 指标越限、备份超期），prometheus.yml 挂载 `rule_files`，`prometheus-entrypoint.sh` 同步。
- 回归测试：各探针成败路径（磁盘阈值边界、备份超期边界）、`platform_alerts` 过滤、unconfigured 诚实输出。
- 验收：pytest 全绿；本地 5 进程冒烟 70/70 不回归。

## D-52（P1）凭据与证书治理中心 P1（后端台账）

- 现象：`docs/designs/BANK_NEW_SUBSYSTEMS_DRAFT.md` §2 规划的凭据/证书/密钥治理中心完全未实现（全后端 grep `cred_asset|certificate_record|credential_rotation|kms_key_metadata` 零命中）；SSH 凭据/渠道密钥/镜像库密码/LLM key 分散在各表 `enc:v1` 列与环境变量，无到期台账、无轮换计划、无到期告警；`backend/core/crypto.py:216/272/293` 的国密/Vault/KMS 为诚实桩（保持不动，本期不接 provider）。
- 要求（本期=P1 只读台账+到期告警）：
  1. 迁移 **v34**：`secrets_assets`（字段见 C1；唯一 `(provider,provider_ref,version)`）+ `secrets_access_events`（actor/action/result/evidence_digest，不落明文）。
  2. API 按契约 **C1** 实现（含 `/expiring` 与 `POST /{id}/verify` 只读验活：到期/连通检查按 kind 诚实实现，无实现的 kind 返回 `unconfigured`）。
  3. 一次性回填适配器（只建台账行、不改原表、不复制密文）：`server_assets` 凭据（provider_ref=`server_assets:{id}`）、`notification_channels`、registry 三库凭据、LLM key（provider=`env`，标注不可验活）。
  4. scheduler 到期扫描：T-30/T-7/T-1 生成告警（dedup 防重），Prometheus 指标按 C1。
  5. 证书解析：kind=`tls_cert` 支持 PEM 公共部分导入（cryptography 解析 CN/SAN/serial/not_after；**拒绝含 `PRIVATE KEY` 的输入**）。
- 回归测试：RBAC（viewer/operator 403）、脱敏响应、唯一约束、到期扫描 dedup、证书解析正反例、`extra="forbid"`。
- 验收：pytest 全绿；OpenAPI 含全部新路径。

## D-53（P1）ITSM 变更中心补齐（对照草案 §1）

- 现象：`backend/itsm_hub/routes/{changes,incidents,inbox}.py` 已有单级 approve/reject；草案 §1 的多阶段审批链、`/itsm/calendar`、执行登记、失败/回滚强制复盘、变更时效/成功率指标、紧急 break-glass 均缺失。
- 要求（迁移 **v33**：`itsm_change_approvals`/`itsm_change_executions`/`itsm_change_post_reviews`/`itsm_emergency_exemptions`）：
  1. 多阶段审批：阶段配置（admin）+ `decide` 端点（契约 C2：条件更新防并发双签 409、自提自批 403 + `ITSM_APPROVAL_SOD_DENIED` 审计）；全部必需阶段通过才允许 `execute`（否则 409）。
  2. `GET /itsm/calendar`（冻结窗口 + 变更单 + 容量冲突聚合）。
  3. `POST /itsm/changes/{id}/executions`（登记外部执行引用，不复制流水详情）。
  4. 复盘门禁：failed/rolled_back 变更未写 post-review 不得置 closed（409）。
  5. 紧急豁免：`POST /itsm/emergency-exemptions`（reason/expires_at/reviewer 必填；admin；审计；到期自动失效；强制关联复盘）。
  6. `GET /itsm/changes/metrics`（C2 字段）。
  7. 兼容：现有单级 approve/reject 保留为"单阶段"特例，既有 ITSM 测试零回归。
- 回归测试：并发双签条件更新、SoD、状态机全路径、日历聚合、复盘门禁、豁免到期失效、`extra="forbid"`。
- 验收：pytest 全绿。

## D-54（P1）冻结/变更窗口双模型澄清与统一

- 现象：v24 `change_freeze_windows`（发布冻结门禁 `ensure_release_window_open` 使用）与 v26 `change_windows`+`change_tickets`（infra 变更控制）并存（`backend/core/migrations.py:501/527`），权威源未定义，存在"两个日历"漂移风险。
- 要求：
  1. 先审计两者真实语义与全部读写点，结论写入 `docs/DATA_MODEL.md`（D-57 交付物）专门一节：若语义不同（冻结=禁发窗口 vs 变更=排期窗口），明确分工、两处 API/文档标注权威源；若确属重复，收敛为单一权威表+兼容读路径，另一张表迁移归并。
  2. 无论结论：发布冻结门禁与 infra 变更控制必须有跨模型一致性测试（同一时刻两读路径对"当前是否冻结/可变更"给出一致答案）。
  3. 结论与证据（file:line）写入交付报告。
- 回归测试：见上；既有 release freeze 409 与 change control 测试零回归。
- 验收：决策文档 + 一致性测试通过。

## D-55（P2）通知通道扩展（飞书真实 + SMS 诚实桩）

- 现象：`backend/services/alert_service.py:36` `_HTTP_CHANNEL_TYPES=("dingtalk","wecom","webhook")`，仅额外 SMTP；无飞书/SMS。
- 要求（契约 **C3**）：
  1. `feishu` 通道：webhook bot `POST {"msg_type":"text","content":{"text":...}}`，HTTP 2xx 视为成功；复用既有 SSRF 校验/allowlist/超时/响应上限；配置校验与掩码遵循 channel-config 既有契约。
  2. `sms` 通道：provider SPI 诚实桩——未配置 `OPS_SMS_PROVIDER`（及对应密钥）时 dispatch 返回 False 且原因明确，配置校验同理；不伪造发送成功。
  3. `.env.example`、compose 透传、README 表同步新增变量。
- 回归测试：feishu 成功/失败/占位拒绝；sms unconfigured 路径；渠道类型枚举校验。
- 验收：pytest 全绿。（通知摘要 digest 本轮明确推迟，见开头声明。）

## D-56（P2）新增表保留策略与合规证据盘占用可见性

- 现象：`backend/services/retention_service.py:42-94` 仅覆盖 metric/log/audit/alert_events/batch；v24–v32 及新表（itsm 工单、obs 事件/时间线、待办收据、pam 授权等）只增不减；SSH 录像/合规归档目录无占用可见性。
- 要求：
  1. 扩展 retention：`OPS_INBOX_RECEIPT_RETENTION_DAYS`（默认 90）、`OPS_PAM_GRANT_RETENTION_DAYS`（默认 90，仅清理已过期且非活跃行）、`obs_incident_timeline` 比照日志保留；0=禁用；**审计哈希链与 WORM 合规归档明确排除，不得自动删除**。
  2. `/metrics` 增加录像目录与合规归档目录字节数（`aether_dir_bytes{dir=...}`）+ `docs/OPERATIONS.md` 手工清理 runbook（合规证据默认不自动删除）。
- 回归测试：retention 边界（0 禁用、不删审计链、只删过期 grant）。
- 验收：pytest 全绿。

## D-57（P1）文档与版本一致性修复

- 现象：README 多处与现实不符——`:63` compose 服务描述（实际 14 个服务）、`:287` "CI 三个作业"（实际 8 个）、`:285` mypy 段（"门禁为 backend/core/config.py + 798 告警"，与 pyproject 实际 32 模块清单矛盾，README 末尾章节又是正确的）、`:157` 环境变量表声称"列全"（`.env.example` 151 项 `OPS_` vs README 83 行）、目录树 `:37-49` 仍列已删除的 `frontend/index.html`/`src/main.ts`/`App.vue`/`router/`、`:21` API 模块清单缺 itsm/qa/metrics/compliance/directory 等。版本不一致：`CHANGELOG.md` 头部"v3.1"，`pyproject.toml:3`/`frontend/package.json:3`/`backend/core/config.py:108` 均为 3.0.0；无 SECURITY.md；0 个 git tag。
- 要求：
  1. README 全面对齐现状（上述各点 + 快速启动/子系统章节复查）；环境变量表改为"分域摘要 + 指向 `.env.example` 为权威清单"。
  2. 版本统一为 **3.1.0**（pyproject、`frontend/package.json`、`APP_VERSION`、CHANGELOG 标题；注意 `frontend/package.json` 属反重力文件——**改为在交付报告里列出待改值，由编排在合并时改**，不要跨边界改文件）。
  3. 新增 `SECURITY.md`（漏洞报告流程、支持范围、响应时限、联系方式占位）。
  4. LICENSE 明确跳过（类型待用户确认，CHANGELOG 已注明）。
  5. 新增 `docs/DATA_MODEL.md`：按模块的数据字典（表/用途/保留策略/敏感级别），可脚本生成+人工补注；含 D-54 的冻结/变更窗口决策章节。
  6. git tag 由编排会话在合并后打，不在本任务内。
- 验收：`tests/test_engineering_contract.py` 全绿；README 声明逐条可对上代码。

## D-58（P2）Gitea CD 现实化 + 单体退出生产渲染 + 演示残留检测

- 现象：`.gitea/workflows/deploy.yml` 触发 **Coolify**（生产不使用 Coolify），secrets 缺失时 `exit 0` 静默跳过——CD 是死代码且失败被吞；`deploy/prod/render_standalone_prod.py:55` 仍保留弃用单体 `aether-api`；`prod_readiness_check.py` 无演示数据残留检测（生产演示数据自 12-17 一直未清）。
- 要求：
  1. 重写 `.gitea/workflows/deploy.yml`：删除 Coolify 触发；push main 时执行真实可跑的离线验收——`render_standalone_prod.py` 渲染 + `verify_compose_stack --mode standalone --dry-run` + `prod_readiness_check`（对渲染 compose），失败即红、不得静默跳过。
  2. `render_standalone_prod.py` 默认**剔除 aether-api 服务**（新增 `--include-monolith` 逃生开关；`deploy/prod/README.md` 回滚章节说明"回滚=使用旧 bundle 的 compose"，因此新渲染不含单体不影响回滚）。
  3. `prod_readiness_check.py` 增加演示残留检测（复用 `purge_demo_data.py` 的识别逻辑；`--strict` 下 fail/warn）。
  4. 依赖：**须在 A-44 合并后**才移除 `.github/workflows/ci.yml:38` 的 `-x backend/aam_portal` Bandit 豁免；若先合则保留豁免并在报告注明。
- 回归测试：`tests/test_prod_manifest.py`/`test_ci_contract.py` 扩展（新 deploy.yml 步骤断言、单体剔除断言；豁免移除断言在 A-44 合并后生效）。
- 验收：pytest 全绿；渲染 compose（默认）无 aether-api。

## D-59（P1）前后端 API 契约测试（DTO drift 门禁）

- 现象：历轮合并中前后端字段漂移全部靠人工浏览器抓取（第二轮 30+ 处），无自动契约门禁；`frontend/src/api/**.ts` 手写类型与后端 Pydantic 无对账。
- 要求（契约 **C4**）：
  1. 新增 `tests/test_frontend_api_contract.py`：扫描 `frontend/src/api/**/*.ts` 的 `/api/v1/...` 字面量路径（含模板串），按 `docs/FRONTEND_ROUTE_MAP.md` 的"模块→宿主"映射（映射表写在测试内并注明维护方式），用 TestClient 生成 6 个 app 的 OpenAPI 路径集合并断言存在。
  2. 第一层（6 宿主并集）必须全绿；第二层（按宿主归属）对 FRONTEND_ROUTE_MAP 列出的模块全绿；允许显式白名单条目（必须带过期时间注释）。
  3. 首跑记录当前真实缺口并全部白名单化（注明清理计划），不得为过测试放宽数据。
- 验收：测试全绿（白名单外零漂移）；报告当前白名单规模。

## 迁移编号约定

- dsh 本轮固定使用 **v33**（ITSM 表，D-53）与 **v34**（secrets 台账，D-52），先后自定但编号固定。
- 反重力如确需迁移取 **v35** 并在其任务书声明；合并冲突时按"编号靠后者重排"惯例处理。

## 边界（不得修改对方负责的文件）

- 不得修改：`frontend/**`、`backend/aam_portal/**`、`docs/UI_DESIGN*.md`、`docs/designs/bank-*`（静态原型）、`docs/AAM_INTEGRATION.md`（A-47 归反重力）。
- 可写：`backend/**`（除 aam_portal）、`backend/core/migrations.py`（v33/v34）、`tests/**`、`deploy/**`、`docker-compose.yml`、`.env.example`、`requirements*.txt`、`pyproject.toml`、`.github/**`、`.gitea/**`、`README.md`、`SECURITY.md`、`docs/{ARCHITECTURE,OPERATIONS,RELEASE_AUDIT,RELEASING,SUBSYSTEMS_GATEWAY,FRONTEND_ROUTE_MAP,DATA_MODEL}.md`。

## 回归确认（先查 main@0fa0571，不得重复实现）

- scheduler 已有：privilege grants 过期回收（`backend/scheduler.py:234-236`）、流水线接管（`:239-241`）、告警升级（`:244-248`）——D-51 在既有循环上扩展，不重建框架。
- 已存在且直接复用：`backend/scripts/backup_db.py`（`--verify-url`）、`purge_demo_data.py`、`prod_readiness_check.py`、`verify_compose_stack.py`、`release_audit/siem_export.py`、`services/directory_sync.py`（ldap3 可选依赖，保持现状）。
- 审计哈希链/WORM/双人复核/下载票据/WS 票据等既有契约不得削弱（详见 `SECURITY_HANDOFF.md`）。
- 安全默认规则（详见项目评审惯例）：新增默认一律拒绝/收窄，绝不 wildcard。

## 交付与门禁

- 全部工作提交在 `feat/standalone-dsh`，**不 push、不动 main、不部署**。
- 工具链：venv `E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe`；Node 置 PATH：`.tools\node\node-v22.23.5-win-x64`。
- 门禁（交付报告给**实测**数字，不沿用本文引用值）：
  1. `ruff check backend tests` 0 error；`mypy`（pyproject 清单）0 error；
  2. 先 `cd frontend && npm ci && npm run build`（5 dists），再 `pytest tests -q -p no:cacheprovider --cov=backend --cov-branch --cov-fail-under=75`——全绿且覆盖率不低于合并后基线（main 实测 1086 passed / 4 skipped / 81.65%）；
  3. `deploy/smoke_subsystems.py --local` 70/70（用独立临时端口与临时 DB，结束即清理）；
  4. 每项自带回归测试通过。
