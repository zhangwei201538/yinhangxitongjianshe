# 第七轮修复交付证据（D-66–D-87）

日期：2026-12-24—25。基线：`main@7892aa2`，工作分支 `feat/standalone-dsh`。先反重力、后 dsh 的合并顺序保持不变；未 push、未部署生产、未安装 timer、未执行真实生产 restore。

## 真实运行证据

- 临时 rendered no-monolith Compose 已构建并启动 PostgreSQL 16、Redis 7、五宿主、Celery、scheduler 与 Prometheus；五宿主和监控均达到 healthy。暴露并修复了 build context、空库并发建表、命名卷权限、脚本导入路径和 Prometheus 行尾/挂载问题。
- uploads、SSH 录像、合规归档跨 infra/obs 可见，force-recreate 后 SHA-256 不变：`707c87c205b75c7b46be6c081c9a45a2ddfc8ebc8c8e623418061a68225d3364`。
- 非默认值断言通过：Celery 开启、Harbor 模式不回退 simulation、DB pool=3、batch queue=7。Celery 实际消费 batch 与 pipeline；batch 对缺失目标如实 `failed`，pipeline `succeeded`。
- Redis worker 停止时排队、重启后恢复任务：`b01ae4d6-0fd9-4071-a5f5-a39d0f461abb`。DB 与 Redis 分别停止时 readiness 均失败，恢复后重新 ready。
- 真实备份集 `20261224T061243Z`：610,935 bytes，payload SHA-256 `84ae6f915ce2627c6d8b92f96b0ea202c64a6dc6b70dbfc462ef0e9f0ec59427`。
- 隔离恢复该集合：行数一致、审计链 6 条通过、四类卷 10 个文件哈希一致、代表性读取通过、临时数据库和卷清理完成。`last_success_at` 未被演练改写。
- CI 容器、备份卷、runner 和生成配置均已清理；真实 `data/ops_center.db` 的初始与复核 mtime ticks 均为 `639330824123340187`，未被测试写入。

## 逐项交付表

| 项 | 主要实现位置 | 验证与限制 |
| --- | --- | --- |
| D-66 | `docker-compose.yml` 持久卷锚点与 `data-init`；`deploy/prod/backup/nightly_backup.py`；`container_restore.py` | 五宿主+worker/scheduler 共享三类卷，Redis `/data` 持久化；跨服务、recreate、备份/恢复实测通过。生产容器层迁移 runbook 见 `deploy/prod/backup/README.md`。 |
| D-67 | `docker-compose.yml` 的 `x-runtime-env`；`.env.example`；`deploy/ci_verify_rendered.py` | Celery、pipeline、registry、batch、认证、QA/LDAP、DB pool 全透传；环境示例去除后段覆盖前段的重复赋值。非默认环境实测。预算：5 web*8 + 4 prefork*8 + scheduler*8 + legacy*8 + 16 管理连接 < 120。 |
| D-68 | `nightly_backup.py` writer 解析/停写；`restore_drill.py`；两个 timer | 不再依赖 `aether-api`，停齐 writer，timer 无 `Requires=`；恢复直接消费选定 dump 与全卷，不重 dump 当前库。真实 nightly/restore 通过。 |
| D-69 | `deploy_standalone.py`；`update_env_standalone.py`；`backend/scripts/backup_db.py` | 全命令 pipefail、备份校验后发布、8181–8185 readiness 聚合、Caddy 先验后切及回滚、邮件域二次合并。未对生产 SSH 执行。 |
| D-70 | `core/leases.py`；`services/pipeline/{runtime,engine,support}.py`；`executors/batch_deploy.py` | 内存 lease 仅显式单进程开发/测试；live Redis fail-closed；批次/host checkpoint 与确定性幂等恢复。14 项执行回归通过。 |
| D-71 | `services/batch_service.py`；`api/batch.py`；`paas_integration_service.py` | broker 失败持久化 failed+503；条件 watchdog、全路径容量、缺失目标计数；Coolify 按 UUID 轮询 succeeded/failed/timeout/no-UUID。 |
| D-72 | `qa_gate/{gate,router,models}.py`；`release_audit/delivery.py`；`core/migrations.py` v36 | finding ID 精确 waiver、UAT/gate/application/version/digest 精确绑定、active reservation 唯一约束。重复/无关 waiver、跨 digest、并发预约回归通过。 |
| D-73 | `itsm_hub/exemptions.py`；`routes/changes.py`；`services/prod_gate.py` | 两入口共用 active+未过期+编号+ticket_id 正式校验；非法文本/过期/撤销/错配均阻断并审计。相关 5 项及 D20/D53 20 项通过。 |
| D-74 | `services/alert_delivery.py`；`obs_collab/{unified,routes/rules}.py`；`secrets_center/*`；`NotificationOutbox` | 统一规则投影、active event 幂等、per-channel 有限退避、resolve、秘密延期/禁用/吊销关闭。专属+相关 90 项通过；外部发送后、delivered 提交前仍有重投窗口，不宣称 exactly-once。 |
| D-75 | `services/log_federation.py`；两个日志 GET；`itsm_hub/mounts.py` | host/syslog 与 trace/collab 明确分源，联邦 top-N 与 source 标签，不复制历史；六宿主 GET 深链保留，release-audit 唯一 ITSM 写宿主。71+44 项通过。 |
| D-76 | `backend/scripts/backup_db.py` | 唯一受限临时 dump、PGDMP 校验后原子替换、旧文件保留；`system_identifier+current_database` 识别 loopback 别名同库并先拒绝。部分写入/超时回归通过。 |
| D-77 | `scheduler.py`；`schedule_healthcheck.py`；`platform_selfcheck.py`；`deploy/prometheus-rules.yml` | attempt/success/连续失败分离；stale/absent 监控；Prometheus readiness；真实通知渠道复用。9 项自监控回归通过。 |
| D-78 | `docker-compose.yml`；`render_standalone_prod.py`；`docker-compose.ha.yml` | 本地编排 loopback-only，生产显式 Caddy 渲染；代理信任缩至实际网关，HA 同步三类卷/池上限/readiness。standalone/HA 静态 FAIL=0。 |
| D-79 | `deploy/local_subsystems.py`；`start.sh`；宿主 lifespan；executor shutdown | 五宿主+一个受监督 scheduler，首始串行初始化；无默认 0.0.0.0/reload；executor 在线程中等待优雅关闭。 |
| D-80 | `service_portal/*`、`cmdb_topology.py`、`obs_collab/escalation.py`、静态检查 helpers、`alert_delivery.py`、`aiops_*.py` | 500 请求 SELECT 3、CMDB 应用查询 1、告警事件批量预取；静态脚本 37 项、AIOps 4 项回归通过；AST/API 对照兼容。 |
| D-81 | `itsm_hub/mounts.py`；`itsm_hub/router.py`；`release_audit_hub/main.py` | 非权威宿主 8 GET + 1 个本人收件箱已读回执 POST，无其他写；release 28 method+path/20 写。匿名/viewer/operator 矩阵通过。 |
| D-82 | `tests/test_frontend_api_contract.py`、`test_frontend_dto_contract.py`；`change_center.py` 请求 union | 13/13 路由契约通过；35 个 mutating path 与 OpenAPI fixtures 通过。反重力新 DTO 43/43 通过。当前旧 DTO 保留真实差异，见“未解除依赖”。 |
| D-83 | `tests/conftest.py`；`test_database_isolation.py`；严格化既有断言；`ws_registry.py` | 每测试 fresh schema+迁移+seed，env/engine/SessionLocal 隔离；SQLite 测试临时对象使用内存存储，避免 Windows 沙箱临时文件权限差异。64/64 告警隔离、20/20 D-83/AAM/backfill、双进程初始化回归通过。在线 WS 注册表同步剔除已关闭事件循环，消除跨用例陈旧会话。 |
| D-84 | `pyproject.toml`；`quality-ratchet.json`；`run_bandit_gate.py`；`docs/BANDIT_BASELINE.md` | Ruff 72/96（从 80/105 下降）；mypy 36 模块零错误；Bandit 9 条逐项分诊，跨平台基线与 ratchet 通过。Stevedore 缓存隔离到临时目录，Windows 受限用户缓存不再触发重试。 |
| D-85 | README/CHANGELOG/ARCHITECTURE/OPERATIONS/DATA_MODEL/backup docs/handoff；生成器 | 产品文档改为功能/所有者/发布口径，提示词归档，HA 标 legacy-monolith，LICENSE 不虚构。外层个人文件只列处置清单，未读取/执行/删除。 |
| D-86 | `.github/workflows/ci.yml`；`ci_verify_rendered.py`；`check_playwright_results.py`；`deploy/Dockerfile` | rendered Compose 真实集成已执行并清理；Playwright 解析 6/6。E2E 账号/业务夹具与非预期 skip 仍依赖反重力 A-63。 |

## 未解除依赖与明确限制

1. **C2 前端证据**：`LegacyReleaseBatchDeployPanel.vue` 和 `StandardPipelinesPanel.vue` 都未提交 `version`、`image_digest`；反重力工作树也同样存在。后端已强制新生产发布携带并绑定这两个值，合并前必须由前端补齐，不能回退后端校验。
2. **旧 DTO 适配**：当前 dsh 旧 adapter 的 13 项差异仍作为真实失败保留；反重力最新拆分模块在同一 43 个 fixtures 下已 43/43 通过，需按合并顺序合入，不在后端重复造字段。
3. **E2E**：新增 JSON 结果门禁要求 passed>0、failed=0、非预期 skipped=0。反重力 A-63 的确定性账号/业务夹具未合入前，不把匿名或跳过用例当 E2E 通过。
4. **前端既有测试卫生**：五宿主构建、type-check、ESLint、Stylelint 通过；Prettier 仍有 19 个文件格式差异。Vitest 全用例已覆盖，但 `refreshCoordinator` 与 `standaloneApps` 存在顺序污染，需隔离运行；覆盖率 85.17%，另有 `usePolling` teardown 后访问 `document` 的未处理异常，不能宣称前端门禁全绿。
5. **真实边界**：PostgreSQL/Redis/Docker/Celery/备份恢复已用临时环境实测；外部 Harbor/Coolify/KMS/Vault/LDAP、真实通知供应商、真实生产 SSH 和 timer 未执行。fake transport 仅用于单元故障矩阵，不冒充外部验收。

## 最终门禁汇总

- **Python 全量与覆盖率**：执行 `pytest tests -q -p no:cacheprovider --cov=backend --cov-branch --cov-fail-under=75`，结果 **1350 passed、2 failed、3 skipped**；总覆盖率 **81.91%**，75% 阈值已达到。两个失败仅为上述 DTO 真实缺口：生产面板缺 version/digest，以及旧 TypeScript adapter 的 13 项差异；无其他失败。三个 skip 是一个 PostgreSQL CI 和两个 Redis CI 外部服务用例，未配置对应服务，不计为通过。
- **Ruff / mypy / Bandit**：Ruff 全仓通过，ratchet 保持 per-file entries=72、单规则豁免=96；mypy 36 个模块零错误；Bandit 9 条分诊基线通过，ratchet `errors=[]`。
- **Compose / 数据模型**：standalone `PASS=9 FAIL=0 WARN=1`（仅 data-init/Traefik 可选探针提示），HA `PASS=9 FAIL=0 WARN=0`；`generate_data_model --check` 与当前元数据/注解完全一致。
- **前端既有门禁**：五宿主 build、type-check、ESLint、Stylelint 通过；Prettier、Vitest 顺序污染和 teardown 异常仍按“未解除依赖”保留，未宣称全绿。
- **工作树与数据卫生**：80 个本轮临时目录/覆盖率及源码字节码缓存已清理；`git diff --check` 通过，`frontend/**`、`backend/aam_portal/**` 无修改。真实 `data/ops_center.db` mtime ticks 复核仍为 `639330824123340187`。
