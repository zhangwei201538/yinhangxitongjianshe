# 七轮修复任务书 — dsh（D-66..D-87）

- 日期：2026-12-24
- 所属分支：`feat/standalone-dsh`；工作区：`E:\ops_control_center\worktrees\dsh`
- 审查基线：`main@7892aa2a6cdf89179cbcacd995a448c3de64df4a`
- 开工：确认 worktree 干净，先 `git merge main`，再核对行号。对应反重力任务书 `TASK_ANTIGRAVITY_ROUND7_FIXES.md`。
- **合并顺序：先反重力、后 dsh**。反重力独占 v35，dsh 独占 v36；CI 零跳过门禁依赖反重力 A-63。
- 发布建议：D-66..D-70、D-76 未修复前，不得把当前 default render 称为可安全发布，不得安装备份/恢复 timers，不得执行真实 restore。
- 原则：先修数据丢失、重复执行和门禁绕过，再做架构/文档；不得用静默降级、宽容断言或关闭检查换取绿灯。

## 共享契约（与反重力任务书一致）

### C1 迁移编号与合并顺序

- 反重力独占 **v35**（AAM 安全纪元/MFA 轮换）；dsh 独占 **v36**（QA/告警等约束）。先合并反重力，再合并 dsh；不得覆盖对方迁移。
- v36 至少考虑：QA active reservation 的数据库唯一约束、漏洞 finding/waiver 关系、告警活跃事件/投递幂等。能在现有表安全实现的不要无谓加表。

### C2 QA/发布准入证据

- 严重漏洞豁免必须逐 finding ID 匹配，禁止按数量抵消；UAT/gate/application/version/image_digest 必须精确绑定。旧空 digest/纯计数格式在严格模式下证据不足，不能作为通配符。
- 反重力按最终 DTO 展示未豁免 finding 和阻断原因；双方不得单方保留旧放行路径。

### C3 封网豁免

- 封网提交与生产执行只接受正式存在、`active`、未过期、编号和 ticket_id 均匹配的豁免。任意文本编号、过期或错误关联一律阻断并审计。
- 反重力移除任意文本放行的 UI 假设并展示真实状态。

### C4 E2E 与 CI

- 反重力提供确定性账号/业务夹具并消除非预期 skip；dsh CI 必须检查 Playwright 实际结果：`failed=0` 且非预期 `skipped=0`。`--list`、进程启动成功或只有匿名用例通过均不算 E2E 通过。
- 测试账号为一次性临时数据，不提交真实口令，不修改共享 admin 口令。

## 任务卡

### D-66（P0）五子系统持久化卷缺失，重建即丢文件且跨服务不可见

**证据**：`docker-compose.yml:508-664` 五子系统均无 `volumes`；只有旧 API/worker/scheduler 挂载 uploads（`:235-238,312-313,432-433`）。renderer `deploy/prod/render_standalone_prod.py:105-123` 不补挂载。上传、SSH 录像、合规归档因此写入各容器可写层；默认移除单体后，worker/scheduler 与其他子系统也看不到彼此文件。Redis 开启 AOF 却没有 `/data` 卷（`docker-compose.yml:108-121,695-698`），队列/结果可随重建丢失。

**要求**：
- [ ] 给实际读写服务挂载共享 uploads、SSH recordings、compliance archives，并显式设置对应目录环境；worker/scheduler/backup helper 使用同一卷。Redis 增加 `redis_data:/data`。
- [ ] 卷必须进入同一备份/恢复方案；HA 不能只保 uploads 而遗漏录像/归档。
- [ ] 制定现有生产容器层数据迁移方案：先盘点和备份，再按来源导出、校验 SHA-256、处理重名，最后切卷；禁止直接挂空卷造成“看不见旧数据”。
- [ ] 测试跨服务读写、容器 recreate 后文件和哈希不变、Redis 重启后任务可恢复；静态检查每个 rendered service 的解析路径不落在容器层。

### D-67（P0）权威子系统收不到 Celery/真实执行配置，且连接池预算失控

**证据**：共享环境 `docker-compose.yml:5-42` 缺少 Celery、pipeline live、registry、batch 等配置；它们只给旧 API/worker/scheduler（`:140-142,261-263,343-345`）。于是子系统默认 `OPS_USE_CELERY=false`、live=false/simulation（`config.py:138-146,186-189`），实际长任务落在 web 进程。token/lockout、QA/LDAP、DB pool 等已文档化设置也未透传。五个进程各默认 10+20 连接，单 web 层即可尝试 150 个连接（`database.py:14-22`），尚未计 worker/单体。

**要求**：
- [ ] 将 Celery broker/result、pipeline lease/queue、registry、batch、认证策略、QA/LDAP 和 DB pool 设置传给实际消费者；保持 live/simulation 默认安全，但 operator 的显式配置必须生效。
- [ ] 计算 web + Celery prefork + scheduler + 管理连接的预算，配置 PostgreSQL/PgBouncer 与池上限，保留余量。
- [ ] rendered env 测试使用非默认值逐项断言；真实执行一个 pipeline 和一个 batch，证明任务在 Celery worker 而非 web 容器，Harbor 模式不再意外落回 simulation。

### D-68（P0）备份拓扑与单体退役冲突，timers 还会立即启动任务

**证据**：`nightly_backup.py:34,53-56` 默认 stop/API container 仍含 `aether-api`，`:282-311,459-469` 在 default render 中必失败且从未停齐五个写入者；`restore_drill.py:192-198,385-400` 也依赖单体。两个 timer 的 `[Unit] Requires=`（`aether-backup.timer:3`、`aether-restore-drill.timer:3`）会在启动 timer 时连带启动 oneshot，违背 installer 的“不立即执行”说明。恢复演练还会新 dump 当前库，而非恢复保留的 `database.dump`（`restore_drill.py:339-446`）。

**要求**：
- [ ] 从实际 rendered topology 得出全部 writer（五子系统 + worker + scheduler），backup 全程停齐并在 `finally` 恢复；用专用 helper/one-off container 访问 DB 和共享卷，删除单体依赖。
- [ ] 移除 timer 的 `Requires=`/任何隐式激活；安装/启动 timer 不得触发 service，backup 与 restore 必须互斥。
- [ ] 演练必须恢复选定的已提交 dump + 对应文件卷到隔离环境，验证行数、审计链、文件哈希和代表性下载；不得用“当前库还能 dump”代替恢复证据。
- [ ] 在无 `aether-api` 的 rendered stack 实测 nightly/weekly，故障注入时不得发布新备份且必须重启所有 writer。

### D-69（P0）部署脚本可把失败备份/503 当成功，并可能留下坏 Caddy 配置

**证据**：`deploy_standalone.py:111-120` 的 `pg_dump | gzip` 无 `pipefail`，可留下空/半截备份仍成功；`:160-164` 的 verify 用 `curl -s` 且 `echo FAIL` 返回 0，甚至检查已退役 8000。`:140-141,153-155` 写死默认 stage，并在 validate 前覆盖 live Caddyfile；`update_env_standalone.py:20-29,42-54` 每次部署覆盖 operator 的邮件域策略。

**要求**：
- [ ] 远程 shell 使用 `set -euo pipefail`；备份写受限临时文件，`pg_restore --list` 验证后原子发布，包含全部持久卷和 checksum。
- [ ] verify 只检查实际拓扑 8181–8185，`curl -fsS` + readiness body 校验，任何 503/超时/拒绝连接都聚合为非零；接入更强 HTTPS verifier。
- [ ] 全程使用 `AETHER_STAGE`；Caddy 先在 staging validate，再原子安装/reload，失败自动保留/恢复旧配置。
- [ ] 保留已有邮件域或要求显式部署参数，生产拒绝占位域。测试覆盖 pg_dump 失败、部分输出、503、连接失败、自定义 stage、非法 Caddy 和二次 env merge。

### D-70（P0）Redis 故障导致重复 live 执行，崩溃恢复又重放已完成主机

**证据**：`core/leases.py:151-171,227-276` 在 Redis acquire/redeem 失败后退回进程内 lease；`pipeline/runtime.py:283-312` 接受它，多个进程可同时执行同一 live run。`executors/batch_deploy.py:218-240` 每批创建 BatchJob，但汇总只在内存，step 输出到全部返回后才写（`pipeline/engine.py:78-89`）；恢复 `runtime.py:414-453` 从第一批重跑。Coolify 路径 `:119-134` 仅受理就返回 live_output，base executor 将其映射成功，缺 UUID 还标 `health_check=passed`。

**要求**：
- [ ] Redis 配置/多进程/live 模式下 lease 必须 fail-closed；内存 lease 仅限显式单进程开发/测试，绝不能驱动 live side effects。故障使 run 可恢复并产生告警。
- [ ] 持久化 run/step/batch/host 的幂等 claim 与结果，在每批副作用前后校验 lease；崩溃后复用已完成批次和主机结果，只续跑首个未完成项。
- [ ] Coolify 仅在终态成功时完成步骤；queued/running 必须等待/轮询或有界回调，失败即失败，缺 UUID 是派发/核验失败，不是健康通过。
- [ ] 回归：两个进程在 Redis 故障时均不得执行；第一批/首台主机成功后崩溃只续跑剩余项；Coolify queued/succeeded/failed/no-UUID 全矩阵。

### D-71（P1）批量任务静默本地降级、看门狗覆盖终态、缺失目标被算作成功

**证据**：`batch_service.py:613-631` 捕获所有 Celery 异常后静默本地执行，本地槽位不足仍提交；API 仅在 Celery 关闭时预约槽位（`api/batch.py:233-253`）。`:654-681` 看门狗用陈旧 ORM 行无条件提交 failed，可覆盖另一会话已完成的 status/results。`:418-477` 只加载仍存在资产并按返回结果计数，目标在执行前删除时会少报失败甚至 `completed`。

**要求**：
- [ ] 默认 broker 投递失败则持久化 failed + 503，不得静默执行；若保留显式 fallback，必须日志/审计、全路径容量限制和 durable recovery。
- [ ] 看门狗改为条件原子 UPDATE，仅回收仍 pending/running 且超时的行，审计只针对实际更新行。
- [ ] 对照原始 target IDs，为缺失资产生成明确失败结果，最终状态/计数覆盖全部请求目标。
- [ ] 回归覆盖两进程 broker 故障、满队列、看门狗与完成竞态、两目标删其一；不得通过放宽状态断言验收。

### D-72（P1）QA 豁免/UAT/发布证据可错配，环境预约也有并发竞态

**证据**：`qa_gate/gate.py:264-287` 仅按 critical 总数减 waiver 数，未匹配 vulnerability_id，重复/无关 waiver 可抵消真实漏洞。`:183-191` 允许空 digest 和 NULL gate 充当通配符；生产调用未传版本（`release_audit/delivery.py:443,545`），`:357-366` 会吃最新应用证据。`qa_gate/router.py:406-455` 预约环境是 check-then-insert，模型无 active 唯一约束。

**要求**：
- [ ] 扫描摘要保留具体 critical finding ID；waiver 只对同 gate、同 finding、有效且未撤销的一条生效，重复/无关 waiver 不能降低 unwaived。
- [ ] UAT 与生产准入强制 gate/application/version/image_digest 精确一致；新发布必须携带不可变版本/digest 和新证据，不能复用旧 gate。
- [ ] v36 增加数据库级 active reservation 唯一约束（如 partial unique index），冲突转 409；同人幂等复用也必须事务化。
- [ ] 测试重复 waiver、无关 CVE、两个 digest 共用空 UAT、旧 release 授权新 release，以及两个并发预约只成功一个。

### D-73（P1）任意豁免文本可绕过封网提交和生产执行

**证据**：`itsm_hub/routes/changes.py:296-309` 没有正式 exemption 行时，只要 `emergency_exemption_no` 非空即放行；`services/prod_gate.py:146-150,330-346` 同样只检查字符串形状，未验证有效期和 ticket 关联。

**要求**：按 C3 将提交和生产执行统一到同一正式豁免校验；任意字符串、过期、撤销、编号/ticket 不匹配均 409/阻断并写审计。迁移已有文本时不得自动伪造正式批复。回归覆盖两个入口及合法豁免成功路径，前端按契约同步。

### D-74（P1）告警规则双写不生效、重复事件/通知及失败后永不重投

**证据**：
- `/obs/rules` 操作 `ObsAlertRule`（`obs_collab/routes/rules.py:61-196`），调度只评 `AlertRule`（`alert_service.py:930-947`）；手动同步还会 `channel_ids="[]"` 并把 GLOBAL 错映射（`obs_collab/unified.py:78-97`），手动 evaluate 不发送通知。
- `alert_service.py:952-955,1014-1048` 检查/插入非原子，无 active 唯一约束，可重复 firing/通知。
- `:1052-1072` 只对新事件投递，失败后没有消费者重试；secrets expiry 也在投递前去重（`secrets_center/expiry_scan.py:154-178`）。
- 秘密延期/吊销后没有关闭旧 expiry 事件（`expiry_scan.py:131-178`、`service.py:475-537`）。

**要求**：
- [ ] 选择一个规范写入/评估服务，`/obs/rules` 事务性适配，不再靠手动同步；GLOBAL/ALL、路由和 channel 映射完整，create/update/delete 后立即影响同一 evaluator。
- [ ] v36 建立 active event 与 notification outbox 的幂等约束；并发评估最多一个 open event、每渠道一次成功投递。
- [ ] 持久化 per-event/per-channel attempts，有限退避重试，成功渠道不重复；恢复通知遵守既有 `notify_on_resolve` 契约。
- [ ] 秘密延期、禁用、吊销时解析旧事件并停止升级。测试完整走 scheduler tick → event → 实际通知，不只检查序列化 route。

### D-75（P1）两套日志 API 对同一操作呈现不同历史

**证据**：syslog 和 `/observability/logs` 使用 `SystemLog`（`syslog_service.py:525-552`、`api/observability.py:51-116`），`/obs/logs` 读写 `ObsLogEntry`（`obs_collab/routes/logs.py:32-76`），没有投影。两套 UI 都在使用，不能仅按“重复代码”删表。

**要求**：先明确 host/syslog 与 trace/collab 的所有权；若产品声称是同一日志流，则选规范存储并提供一致字段/保留策略，否则实现明确的联邦检索/来源标签，禁止一边有记录另一边却假装完整历史。用一条 syslog 和一条 API 记录验证两个视图对数据源、host/service/timestamp 的呈现一致且不作假。

### D-76（P0）PostgreSQL 恢复可用 host 别名绕过同源保护，dump 还直接覆盖最终文件

**证据**：`backend/scripts/backup_db.py:308-313` 仅比较 URL host/port/database 字面量，`localhost` 与 `127.0.0.1` 可绕过，然后 `:320-325` 执行 `pg_restore --clean --if-exists`，有清空源库风险。`:195-220` 让 pg_dump 直接写最终路径，`--force` 下失败可先破坏上一份好备份。

**要求**：
- [ ] dump/restore 前通过连接核验实际 server/database identity（而非 DNS 字符串），同源必须拒绝；保留显式一次性恢复库保护，任何 restore 子进程启动前失败。
- [ ] dump 写目标目录唯一临时文件，校验成功后 `os.replace` 原子发布，所有异常清理临时文件且旧文件字节不变。
- [ ] 测试 loopback 别名、同实例不同 URL、pg_dump 部分写入后失败/超时、已有好备份；不得对真实 DB 做恢复实验。

### D-77（P1）调度/备份故障可长期“健康”，Prometheus 也无自监控闭环

**证据**：`scheduler.py:316-321` 每轮异常仍刷新 heartbeat，`schedule_healthcheck.py:15-26` 只看 PID/heartbeat。`platform_selfcheck.py:401-417,436-444` 只有最后 Boolean，死调度可留下永久 `up=1`，无备份 marker 时 age 序列缺失；`prometheus-rules.yml:47-55` 仅 `age >`，`absent()` 不触发。Prometheus 自身无 healthcheck，文档却称有（`docs/OPERATIONS.md:97`），规则记录 ALERTS 也不会自行通知任何人。

**要求**：
- [ ] 分离 liveness、last attempt、last success、consecutive failures；持续失败使 readiness/告警失败，恢复后自动恢复。
- [ ] 对 self-check 与 backup 同时覆盖 stale 和 absent；Prometheus 增加真实 readiness healthcheck，修正文档。
- [ ] 将告警接到外部 Alertmanager 或现有真实通知渠道并验证投递，不能只生成 ALERTS 记录。
- [ ] 故障注入：每轮异常、调度死亡、无 marker、通知失败，均须有可观察的非健康/告警；恢复不重复轰炸。

### D-78（P1）Compose 用静态存活当就绪，网络/代理信任边界也不一致

**证据**：五健康检查都打 `/health`（`docker-compose.yml:525-652`），不查依赖；local runner 还从 ready 回退 liveness（`local_subsystems.py:226-234`），CI 同样轮询 `/health`，静态门禁 `verify_compose_stack.py:349-356` 固化了错误预期。Base Compose 以 production 运行却在 `:52-57,78-82,483-486` 暴露 HTTP；`.env.example:165-175` 的假 HTTPS issuer 又与 HTTP callback 冲突。Uvicorn 命令写死 `--forwarded-allow-ips 172.30.0.0/16`（如 `docker-compose.yml:515`），renderer 的 narrowing env 不会改变实际 CLI。

**要求**：
- [ ] Compose/CI 使用 `/health/ready`，超时明确失败；`/health` 仅保留 liveness。DB/Redis 独立故障必须能让 readiness 失败。
- [ ] Base Compose 明示 local-only，HTTP gateway 默认仅 loopback，本地 issuer/callback/前端 origins 一致；生产只走 rendered Caddy/HTTPS。Traefik insecure dashboard 不得暴露到非 loopback。
- [ ] forwarded allow IPs 使用实际配置并缩到真实代理路径，直连容器伪造 X-Forwarded-* 不得改变审计 IP/scheme。
- [ ] 静态检查与真实 compose 故障测试同步更新，不得再把错误健康语义写成契约。

### D-79（P1）优雅关闭可能卡 event loop/10s 强杀；本地采集器实际为零

**证据**：`backend/main.py:118-120`、`dev_release_hub/main.py:60-63`、`pipeline/runtime.py:212-219` 在 async shutdown 中同步 wait executor，Compose 无 `stop_grace_period`；`infra_ops/main.py:38-55` 未调用已有 batch cleanup（`batch_service.py:77-87`）。本地 runner 虽给五进程 `OPS_RUN_COLLECTOR=true`，但只有旧单体/scheduler 消费该 flag，五个 standalone lifespan 均不启动 collector，所以草稿“5 个采集器”不准确，**实际是没有采集器**；并发首启 seed 还可能争用 SQLite。

**要求**：
- [ ] 停止接收新工作，阻塞 wait 移出 event loop，提供有界 cancel/checkpoint 与各宿主 executor cleanup；stop_grace_period 与可恢复工作上限一致，Celery ack/recovery 单独验证。
- [ ] local runner 启动一个受监督的 scheduler，或明确标注无采集；优先实现恰好一个采集者，首始 seed 串行后再并发启动，反复启动无锁库。
- [ ] `start.sh` 的 0.0.0.0 + reload 仅作兼容开发入口，默认 loopback 并拒绝被误当生产启动。
- [ ] admin123/development 仅在 127.0.0.1 + 临时 DB 的 runner 中保留，不得把它描述成生产漏洞或扩散到 Compose。

### D-80（P2）确定性 N+1/图扫描与巨型模块债务

**证据**：service request 列表在 `service_portal/router.py:595-608` 最多序列化 500 条，每条又查 progress（`services/requests.py:255-260`）；CMDB `cmdb_topology.py:80-157` 全边扫描 + per-edge 查询。Escalation `obs_collab/escalation.py:123-200` 在嵌套循环查已有事件。`alert_service.py` 1103 行、`verify_compose_stack.py` 1483、`prod_readiness_check.py` 1457、`obs_collab/aiops.py` 1028，职责混杂。

**要求**：批量预取并按 key 分组，CMDB 建索引/复用已加载 application map；SQL 计数在 1 与 500 请求时保持常数，大图无 per-edge SQL/O(VE) 扫描。按职责拆 alert 传输/评估、静态/live compose 检查、readiness checks、AIOps 关联/排名/HTTP，保持 API 不变。不要仅因路由层 `.query(` 数量做全仓 repository 重写。

### D-81（P1）ITSM 全路由挂遍五宿主，共享 inbox 与写权限边界混杂

**证据**：完整 `itsm_router` 不只 infra/obs，而是 AAM/dev/audit/infra/obs 和旧单体全部挂载（各 `main.py`；旧单体 `backend/main.py:332`）。实际完整 change/incident 写 UI 主要在 release-audit，其他宿主只需要 shared inbox。全量挂载扩大了每宿主写 API 面并增加鉴权组合漂移。

**要求**：拆出 shared inbox readonly mount 与 authoritative change/incident write routes；按真实消费者确定唯一写宿主，不破坏跨系统 inbox。比较各宿主**解析后的 OpenAPI method+path**，做匿名/viewer/operator 鉴权矩阵和真实深链；不得用 `router.routes` 的 lazy wrapper 长度当证据。

### D-82（P1）前后端契约门禁只看 API 文件和路径，漏掉本轮真实 DTO 缺陷

**证据**：`tests/test_frontend_api_contract.py:25,1113-1129` 排除 Vue，补充扫描可发现 83 个额外 route findings（如 `AuthImage.vue:32`）；`:1339-1362,1545-1568` 不比较 HTTP method，也不比较请求/响应 DTO。当前 `GAP_WHITELIST` 为空只证明路径存在，无法发现 portal/handover/DR/FinOps/ITSM 的必 422 和映射错误。

**要求**：把 Vue 调用和 3 个动态点纳入登记，校验 method+path+host；为所有 mutating form 和非 CRUD adapter 加真实 request/response fixtures。反重力 A-74 拆分 `round3Subsystems.ts` 后同步 MODULE_HOST_MAP，不得重新添加白名单或删除发现来变绿。

### D-83（P1）后端测试共享顺序状态，且多条断言可永真/容忍错误结果

**证据**：`tests/conftest.py:17-24,47-68` 每运行只建/种一次库，`:94-104` 明确为 order-dependent suites 保留状态，导致 `test_antigravity_subsystems.py:61-69` 接受 201/409。`test_docs_consistency.py:58-60` 的 LICENSE 断言在缺失/空文件都通过；`test_architecture_decoupling.py:181` 检查不存在的 `channels_json` 而 `else True`，`:139-143` 容忍新行导致的审计链断裂；`test_cmdb_topology_worm.py:267` 用“相等或长度 64”放行错误 hash。全 suite 无 per-test timeout。

**要求**：引入事务/独立 DB fixture，集成场景才显式共享；每个端点只接受文档化状态。修正上述断言为真实属性，保留并加强原回归，不因文件名含 roundN 删除测试。加入合理的 per-test timeout 和慢用例报告，定位hang而非只延长 job。

### D-84（P2）安全/类型/风格门禁存在系统性过滤与豁免

**实测**：CI Bandit `-ll -iii` 隐藏全部当前 10 条 medium-severity（4 medium-confidence、6 low-confidence）；这些是需要 triage 的 scanner findings，不等于 10 个已确认漏洞。`test_ci_contract.py:9-12,71` 还用硬编码 merge flag 锁死该 suffix。Ruff 有 80 个 per-file 条目/105 个单规则豁免（`pyproject.toml:27-107`）；mypy 只显式列 32/268 个后端文件且 `follow_imports=silent`（`:115-149`）。

**要求**：移除 merge-state flag 和 `-iii`，逐条确认/修复/有理由地登记 scanner baseline；B104 的字符串校验等不得盲改。Ruff/mypy 建立只降不升的 ratchet，清理本轮触及文件并扩展 mypy 模块，禁止新增豁免或批量 `# type: ignore/# nosec` 换绿；报告真实剩余数。

### D-85（P2）产品文档夹杂轮次/提示词/陈旧口径，仓库卫生需分层处理

**证据**：README 的 D-51/D-54、5 处“权威”、2 处“本轮”及不存在的 LICENSE 树条目（`README.md:3,56,63,101,106,115,151,157,168,174`）；`CHANGELOG.md:5-40` 偏任务流水。`docs/handoff` 12 篇 prompt 与真正 API contract 混放，`docs/designs` 还有 TASK_DISTRIBUTION；ARCHITECTURE 仍写 A-9/D-20 等。28 个测试文件名和 61 个模块 docstring 带任务编号。外层还有 `.tmp_remote_exec.py`（AutoAddPolicy）、PyCharm main.py、scratch 文件和旧 tar/zip，但 worktrees 是活跃工作区，个人 resume/recovery 文件不能盲删。

**要求**：
- [ ] 当前 README/CHANGELOG/ARCHITECTURE 改为持久的功能、所有者和发布口径；LICENSE 未由用户选择前只移除树中的虚假存在，不得擅自添加许可证。
- [ ] 提示词移出当前产品文档或明确归档，保留真正的 API contract/设计决策和本轮活动任务书；不改写 Git 历史、不删活跃 worktree。
- [ ] 测试改名只以领域可读性为目的并保留全部用例/引用；代码注释去任务编号。
- [ ] HA 明标 legacy-monolith，兼容 start 脚本与 default no-monolith render 的关系写清；不要声称单体已全面删除。
- [ ] 外层个人文件、旧归档、`.tmp_remote_exec.py` 只列处置清单，未经用户确认不由本分支删除或执行。

### D-86（P1）CI 没跑真实 rendered topology，且未阻止 E2E 大量 skip

**证据**：Docker CI 只 build/inspect（`.github/workflows/ci.yml:94-102`），浏览器 smoke 使用 local runner，release-gate 主要是静态 render/readiness（`.github/workflows/release-gate.yml:39-59`），所以 D-66..D-79 可在全绿时进入发布。E2E 当前实测配置 admin 后仍 24 passed/13 skipped/1 failed，CI 只传 admin。

**要求**：
- [ ] 增加 ephemeral rendered-Compose integration：CI-only secrets，启动真实拓扑，验证 readiness 依赖失败、共享卷 recreate、Celery 实际派发、registry/live env、无单体 backup/restore、部署 verify 遇故障非零。
- [ ] 按 C4 解析 Playwright 结果，failed 或非预期 skipped 即失败；日志无论成败都可诊断。ECharts 修复后把生产依赖 audit 阈值调整为能阻止同级别已知公告。
- [ ] 本地无 Docker 时明确标为未执行，不得把静态检查称为已验证 compose；CI 真实运行记录进入交付报告。

### D-87（P2）全量门禁与交付要求

- [ ] 每张卡先补可复现旧缺陷的测试，逐卡提交；不 push、不动 main、不部署、不安装 timer、不操作真实数据库。
- [ ] 实测 `ruff check backend tests`、扩展后的 mypy、triaged Bandit、`pytest tests -q -p no:cacheprovider --cov=backend --cov-branch --cov-fail-under=75`，贴当前数字而非历史数字。
- [ ] 前端静态门禁/构建在合并后的反重力代码上复验；五宿主 resolved OpenAPI 做基线对比，意外移除为 0。
- [ ] 关键项必须有真实 transport/compose/browser 证据；SQLite 并发通过不能冒充 PostgreSQL 已验证，未跑 PG/Redis/Docker 的项目逐项披露。
- [ ] 交付表逐项列 D-66..D-86 的 file:line、测试和限制；真实 `data/ops_center.db` mtime 前后不变。

## 边界与既有回归

- 可写：`backend/**`（除 `aam_portal`）、`tests/**`（除 `test_aam_*.py`）、`deploy/**`、compose、`.env.example`、`requirements*.txt`、`pyproject.toml`、CI、`README/CHANGELOG/SECURITY` 和运维文档；仅可在 `backend/core/migrations.py` 增加 **v36**。
- 不得修改：`frontend/**`、`backend/aam_portal/**`、AAM 测试、反重力 UI 文档、对方任务卡。外层目录与个人文件不属本分支可写范围。
- 不得回退：批量执行池/短 DB session/队列上限、告警 recovery 通知、审计链/WORM、SSRF/IP pinning、SSH host key、双人复核、下载/WS 票据、演示数据默认关闭和五宿主路由契约。
- 明确排除的误报：本地 runner 不是“五采集器”而是零采集器；admin123 仅限 loopback 临时库；每批 commit 本身不是原子性 bug（真正问题是缺少恢复协议）；兼容 facade 与 DevReleaseHub 组合视图不是重复实现；显式 unconfigured/simulation 不应报成伪造成功。
