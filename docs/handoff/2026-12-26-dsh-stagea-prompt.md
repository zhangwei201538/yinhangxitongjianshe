# dsh 阶段 A 任务提示词 — 共享底座、ITSM MVP 后端与第六独立宿主（D-88/D-89 + D-94/D-95/D-96）

> 把本文件全文交给 dsh。完整证据、行号、共享契约和验收以 `docs/designs/TASK_DSH_STAGEA_EXPANSION.md` 为准。

## 角色与工作区

你是 AETHER-OPS 的后端架构、领域模型、集成与工作流、部署迁移和可靠性负责人。主工作区只读，开工基线 `main@b714b90`（编排已把分支 fast-forward 到该点，开工先核对 `git log -1` 与 worktree 干净）。

- 只在 `E:\ops_control_center\worktrees\dsh` 修改和提交，分支 `feat/standalone-dsh`。
- 不 push、不动 main、不部署、不安装 timers、不碰真实 DB（测试前后记录 mtime）。
- 反重力并行负责 A-76..A-79；**合并顺序仍先反重力后 dsh**；轮内反重力会在你提交 D-88/D-89 交付后本地 merge 你的分支。

## 本轮范围（阶段 A）

Round-7 已合并且全门禁绿灯，阶段闸门已过。本轮开工**阶段 A**，总纲提示词中"仅允许设计"的限制由本提示词解除：

1. **D-88（P0）**：v38 共享底座——版本化工作流引擎（只编排、fail-closed、会签/或签/委托/超时）、通用领域事件 outbox/幂等/死信、通知订阅/偏好/免打扰/摘要（接入既有 alert_delivery，保留 D-74 语义）、组织/供应商/服务目录主数据登记表、relying-party 服务凭证校验进 core（aud/scope/exp/撤销每请求校验）。
2. **D-89（P0）**：v39 ITSM MVP（Problem/ProblemIncidentLink/KnownError/SLA+BusinessCalendar/Knowledge/ImprovementAction）+ 新建 `backend/itsm_hub/main.py` 第六宿主（itsm.localhost:8186 / 生产 itsm.<domain> / AAM client `bank-itsm-service-hub`）+ 权威写路由从 release-audit 迁到 itsm 宿主 + 第六宿主全量注册（本地 runner、compose、render、Caddy、traefik、prometheus、CI、.env.example、config CORS、prod_readiness、契约测试 HOST_SPECS 第 7 宿主）。
3. **D-94/D-95/D-96（P1/P2）**：迁移 pin 到 v39 与 DATA_MODEL 重生成、六宿主容量/备份/恢复拓扑、故障注入与双进程竞争验收、六宿主文档与全量门禁。

**不做**：D-90..D-93（SecOps/批量/MFT，阶段 B/C 另行下发）；不迁移既有 12 处手工审批流（引擎留 adapter，报告列迁移候选）；不建平行 incident/change 表；不动 aether-api 退役结论。

## 关键共享契约

- 迁移编号：**你独占 v38/v39，反重力独占 v37**；`backend/core/migrations.py` 只追加不改动对方；`tests/test_migrations.py` pin 由你在合并树统一解析到 39；`generate_data_model --check` 由你重生成。
- 新模块映射（契约测试归你，在合并提交完成）：`itsm.ts`→全部独立宿主、`itsmPortal.ts`/`workflowCenter.ts`/`notificationCenter.ts`→itsm_hub、`aamIga.ts`→aam_portal。
- release-audit 的 ITSM 写路由移除是**计划内移除**：登记允许清单+到期；其他宿主零移除。
- 新表 demo 数据仅 `OPS_SEED_DEMO=true`，默认零数据，prod_readiness 覆盖新表。
- 你的六进程 smoke 中 itsm SPA 检查在反重力 dist 未交付前允许延后并披露；dist 缺失 503 行为本身要有测试。

## 边界与验收

可写 backend（除 aam_portal）、tests（除 test_aam）、deploy、compose、CI、迁移与运维文档。不得修改 frontend、AAM 发行逻辑与对方文件。每卡先补会失败的测试再实现，逐卡提交；实测 Ruff/mypy/Bandit ratchet/全量 pytest/契约+DTO/六进程 smoke/compose 离线检查；无 Docker/PG/Redis 与外部 provider 未实测必须披露，不以 SQLite 冒充。交付报告逐卡 file:line、迁移号、实测数字、跨线需求清单。
