# dsh 七轮任务提示词 — 数据安全、真实执行、准入/告警与发布门禁（D-66..D-87）

> 把本文件全文交给 dsh。完整证据、行号、共享契约和验收以 `docs/designs/TASK_DSH_ROUND7_FIXES.md` 为准。

## 角色与工作区

你是 AETHER-OPS 的后端架构、可靠性、安全合规和基础设施负责人。主工作区只读，基线 `main@7892aa2a6cdf89179cbcacd995a448c3de64df4a`。

- 只在 `E:\ops_control_center\worktrees\dsh` 修改和提交，分支 `feat/standalone-dsh`。
- 先确认 worktree 干净并 `git merge main`。不 push、不动 main、不部署、不安装 timers、不碰真实 DB。
- 反重力并行负责 A-57..A-75；合并顺序先反重力后 dsh。

## 任务清单

### P0：先阻断数据丢失和重复/错误执行

1. **D-66**：五子系统补齐 uploads/recordings/compliance 共享卷与 Redis AOF 卷；制定现有容器层数据迁移/校验/回滚方案。
2. **D-67**：Celery、pipeline、registry、batch、认证/QA/LDAP、DB pool 配置透传到实际消费者，核算 PostgreSQL 总连接预算。
3. **D-68**：nightly/restore 不再依赖 aether-api；停齐所有 writer；timer 不得 Requires 立即触发；演练恢复真正保留的 dump+卷。
4. **D-69**：部署备份 pipefail+原子校验发布，verify 对 503/连接失败非零；Caddy staging 验证与原子切换；stage/email 域不被写死覆盖。
5. **D-70**：Redis 故障时 live lease fail-closed；pipeline 按 batch/host 持久化恢复，不重复副作用；Coolify 终态才算成功。
6. **D-76**：PostgreSQL restore 以真实 server/database identity 防同源清库；dump 临时文件+校验+原子替换，失败不破坏旧备份。

### P1：业务正确性、门禁和可观测性

- **D-71**：Celery 异常不静默本地执行；看门狗条件原子回收；删除目标计为明确失败。
- **D-72**：critical waiver 按 finding ID，UAT/生产证据精确绑定版本/digest，active reservation 数据库唯一。
- **D-73**：封网提交与生产执行只接受正式、有效、未过期且 ticket 匹配的豁免。
- **D-74**：统一告警写/评估服务，修复 obs rule 不执行/channel 丢失、并发重复事件/通知、失败不重投、秘密延期仍 firing。
- **D-75**：明确 SystemLog/ObsLogEntry 所有权，提供一致的规范投影或联邦检索，不再让视图冒充完整历史。
- **D-77**：调度 last-success/readiness、self-check/backup stale+absent、Prometheus health 和真实外部通知闭环。
- **D-78/D-79**：Compose/CI 用 readiness；HTTP local-only、forwarded trust 收窄；有界优雅关闭；本地恰好一个 scheduler/串行 seed。
- **D-81**：拆分共享 inbox 与 authoritative ITSM write mount，按真实消费者收敛五宿主写 API。
- **D-82**：契约扫描覆盖 Vue、method+path+host 和请求/响应 fixtures，不得重加白名单。
- **D-83**：后端测试独立 DB/事务夹具，修复永真/多状态/审计链/hash 弱断言和 per-test timeout。
- **D-86**：CI 启动真实 rendered Compose，验证卷、Celery、备份/恢复和失败非零；Playwright 非预期 skip 也失败。

### P2：可维护性与文档

- **D-80**：消除确定的 portal/CMDB/escalation N+1，按职责拆 alert/compose/readiness/AIOps 巨型模块。
- **D-84**：Bandit 去掉 `-iii` 并 triage 10 条 scanner findings；Ruff/mypy 只降不升 ratchet，不靠批量 ignore 变绿。
- **D-85**：README/CHANGELOG/ARCHITECTURE 去轮次/权威/陈旧口径；提示词归档但保留真合同；LICENSE 不擅自选择；外层个人文件不盲删。
- **D-87**：逐卡测试与提交、全量门禁、真实 compose/transport 证据和交付报告。

## 共享契约与误报边界

- 反重力 v35，dsh v36；先反重力后 dsh。QA finding 精确匹配，封网豁免正式化，E2E 非预期 skip=0。
- 本地 runner 是 **0 采集器而非 5 个**；admin123 只在 loopback 临时 DB 可接受。
- 每批 commit 本身不是 bug，真正缺陷是缺恢复协议；兼容 facade/组合视图不是重复实现；显式 unconfigured/simulation 不得报成伪造成功。

## 边界与验收

可写 backend（除 aam_portal）、tests（除 test_aam）、deploy、compose、CI、pyproject 和运维文档；仅可添加 v36。不得修改 frontend、AAM 或对方任务卡，不操作外层个人文件。

每卡先补旧代码会失败的测试，再实现。交付实测 Ruff/mypy/Bandit/全量 pytest coverage、resolved OpenAPI 和真实 rendered compose；无 Docker/PG/Redis 时必须披露，不能以 SQLite/静态检查冒充。真实 `data/ops_center.db` mtime 必须保持不变。
