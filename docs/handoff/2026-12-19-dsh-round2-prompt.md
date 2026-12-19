# dsh 二轮任务提示词 — 银行级新子系统底座、架构解耦与全维度测试门禁（D-20..D-26）

> 把本文件全文作为提示词交给 dsh。

## 角色与使命

你是 AETHER-OPS v3.0（五子系统独立架构：FastAPI + SQLAlchemy + PostgreSQL/SQLite + Redis + Traefik/Docker Compose）的 **后端架构、安全合规与质量基础设施负责人**。

本轮基于银行开发、业务、产品、测试四维专家评审结果，在上一轮 D-13..D-19（当前分支 HEAD：`8d828af`）基础上，完成 **7 项核心底座与新域建设（D-20..D-26）**：**ITSM 变更与重大故障子系统、PAM 堡垒机录像与 JIT 提权、QA 质量门禁与供应链准入、路由去混挂与分布式租约、企业级 KMS/国密/LDAP 适配与分级升级策略、CMDB 拓扑与 WORM 归档包、以及性能/混沌/安全/E2E 全维度 CI 门禁**。

你与 **反重力**（`feat/standalone-antigravity`，负责 A-13..A-18）并行工作。严禁越界修改对方文件范围；前后端联调接口需在本任务书契约基础上保持清晰、向后兼容并写明 OpenAPI Schema。

## 工作目录、分支与环境

- 主工作区（只读参考，**不要在此改代码**）：`E:\ops_control_center\ops_control_center`（当前 `main`：`b09bee8`）
- 你的 worktree：`E:\ops_control_center\worktrees\dsh`
- 你的分支：`feat/standalone-dsh`（当前 HEAD：`8d828af`；如仓库所有者已合并上轮分支到 `main`，先 `git merge main` 同步再开工）
- 只在 `worktrees\dsh` 中修改和提交，不要切到或提交 `main`，不要 push。

> **合并前置注意**：上轮反重力在 `bc491b3` 中同步修改了 `backend/core/spa_static.py`（503 响应与 `_json_safe` 校验处理器），后续合并到 `integration/rehearsal` 时请保留双方增强并确保 `_missing_build_page()` 无内联样式且返回 503。

## 可写范围（越界即停，并在总结里写“跨线需求”）

```text
backend/itsm_hub/**（新增）
backend/qa_gate/**（新增）
backend/core/**
backend/models/**
backend/services/**
backend/infra_ops/**
backend/obs_collab/**
backend/release_audit/**
backend/dev_release_hub/**
backend/release_audit_hub/**
backend/api/**
backend/scripts/**
tests/**（含新增 tests/perf/**、tests/chaos/**；勿改反重力新建的 tests/test_aam_*.py）
deploy/**
docker-compose.yml
.env.example
.github/workflows/ci.yml
pyproject.toml
requirements*.txt
docs/{ARCHITECTURE,OPERATIONS,SUBSYSTEMS_GATEWAY}.md
```

**不要碰**：
- `backend/aam_portal/**`（归反重力；需调用 AAM 双人复核验证接口时通过配置化 HTTP 客户端或抽象接口解耦）
- `frontend/**`、`docs/UI_DESIGN*.md`、`docs/screenshots/**`、`docs/ui-review/**`（归反重力）
- `docs/handoff/**`

## 全局约束

- **内网离线可用**：不引入联网运行时依赖；新增 Python 依赖写明版本上界。
- **零信任与可审计**：所有变更审批、JIT 提权、高危命令拦截、质量门禁豁免、WORM 归档均写入不可篡改业务审计哈希链；绝不吞掉加密/验签/门禁异常。
- **诚实性原则**：外部扫描器（Trivy/Cosign/SAST）、KMS/Vault、LDAP/AD 未配置时明确返回 `unconfigured` / `skipped`，绝不伪造 `passed`。
- **测试先行**：每张任务卡先写测试再实现；全量门禁零报错。
- **提交规范**：`type(scope): 描述`，每张任务卡至少一个独立提交。

## 门禁命令

```powershell
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m pytest tests -q
& $PY -m ruff check backend tests
& $PY -m mypy
```

---

## 任务卡（按优先级顺序执行）

### D-20 ITSM 变更与重大故障子系统骨架与统一待办 API（P0）

**目标**：建立银行生产变更与重大故障闭环管理域（`backend/itsm_hub/`），并可独立挂载或接入子系统网关：
- [ ] **数据模型与迁移**：
  - `ChangeRequest`（变更单号 CR、分级 `standard/major/emergency`、关联应用/等级、影响面说明、回退方案、计划窗口、状态机 `draft → pending_cab → approved → executing → pvt_pending → closed / rolled_back / rejected`、申请人/审批人列表）；
  - `ChangeApproval`（多级 CAB 会签记录，**强制校验审批人 ≠ 申请人**，支持关联 AAM 双人复核 `approval_token`）；
  - `MajorIncidentReport`（P1 重大故障监管快报、根因 RCA、整改 Action Item 闭环状态）。
- [ ] **核心 API**：
  - 变更单 CRUD、提交审批、CAB 审批/驳回、PVT 生产验证关闭；重大/核心系统变更自动校验回退方案与双人会签，封网期内仅允许带豁免批复的紧急变更；
  - `GET /api/v1/itsm/inbox`：跨子系统统一待办聚合接口（返回当前用户待审批变更/权限/发布、待认领告警与故障，供反重力 A-13 消费）。
- [ ] 补充回归测试覆盖状态机流转、自审拒绝、封网拦截、PVT 闭环与统一待办聚合。

---

### D-21 特权访问与堡垒机底座（PAM 会话录像 + JIT 临时提权 + 双人复核卡点）（P0）

**目标**：补齐银行堡垒机核心合规能力：
- [ ] **SSH 会话录像与回放**：在 `backend/api/ssh.py` 与 `backend/services/` 为 Web SSH 会话落地 **asciicast v2 格式录像落盘**（自动复用既有敏感词/密码行脱敏逻辑，严禁录制明文密码），新增管理员/审计员只读查询与回放 API（按会话 ID、用户、资产、时间范围检索）。
- [ ] **JIT（Just-In-Time）临时提权**：新增 `PrivilegeGrant` 模型与 API（申请临时访问指定生产资产/高危操作，带原因与最长有效期如 30~120 分钟；审批通过后生效，调度器/请求校验层到期自动回收，全过程写入审计链）。
- [ ] **高危操作双人复核联动**：为高危批量执行与受控 SSH 危险命令增加可选双人复核令牌校验钩子（调用 AAM `/api/v1/aam/dual-control/verify` 契约，支持本地可注入 verifier 便于单测）。

---

### D-22 QA 质量门禁与供应链准入后端（`backend/qa_gate/`）（P1）

**目标**：填补“开发交付 → 发布审核”之间的测试验证与供应链准入缺口，将 D-19 的 SBOM 占位升级为真实准入引擎：
- [ ] **数据模型与 API**：
  - `TestGateRecord`（关联应用、版本/镜像 digest、测试计划、自动化测试通过率、覆盖率、SAST/SCA/镜像扫描摘要 `critical/high/medium`、SBOM 附件/摘要、签名验签状态）；
  - `UatSignoff`（UAT 用户验收签字单：业务/测试负责人、结论、意见、时间戳，防篡改留痕）；
  - `TestEnvReservation`（SIT/UAT/准生产环境基线版本与占用锁，防止并行版本冲突）。
- [ ] **发布审核强卡点**：在 `backend/release_audit/` 接入质量门禁校验——核心/重要应用进入生产发布前，强制检查 UAT 已签字、无未豁免的 Critical 漏洞、且覆盖率/扫描策略达标；未接入外部扫描器时明确返回 `unconfigured`（支持可配置的严格/告警策略，绝不伪造通过）。
- [ ] 新增支持解析标准 SARIF / CycloneDX / Trivy JSON 报告的离线解析器与单元测试。

---

### D-23 路由去混挂、双套模型收口、分布式执行租约与 TraceID 贯穿（P1）

**目标**：解决架构审查中的“伪微服务”与单进程瓶颈：
- [ ] **路由去混挂**：严格按 `docs/FRONTEND_ROUTE_MAP.md` 收敛跨子系统重复写路由——`dev_release_hub` 移除 `wiki`/`collaborations`/`release_audit` 写路由（仅保留只读查询），`release_audit_hub` 将 `users` 收敛为只读映射查询，确保唯一权威写入口；同步更新 `tests/test_standalone_shared_api.py` 等回归测试。
- [ ] **分布式流水线租约**：为后台流水线执行引入基于 Redis（无 Redis 时降级本地锁）的心跳租约机制，支持多 Worker 水平扩展与失活节点自动接管，更新 `docs/OPERATIONS.md` 说明。
- [ ] **全链路 Correlation ID**：在公共中间件注入并透传 `X-Correlation-ID`（请求头 → 结构化日志 → 下游调用 → 审计记录），便于五子系统联合排障。
- [ ] **双套模型收口推进**：补齐 `AlertRule`/`ObsAlertRule` 与 `AlertCollaboration`/`ObsIncident` 的统一查询视图或双向状态同步服务。

---

### D-24 企业级 KMS/国密/LDAP 适配层与系统分级/告警升级策略（P1）

**目标**：补齐银行级安全扩展接口与差异化运营策略：
- [ ] **可插拔密钥与加密提供者**：在 `backend/core/crypto.py` 抽象 `SecretProvider` / `CipherBackend` 接口，保留现有 `MultiFernet` 默认实现，新增 Vault/KMS 适配桩与国密（SM3/SM4 接口契约与可插拔注册机制，缺失国密库时显式报错/标记未启用）。
- [ ] **企业目录同步（LDAP/AD）**：新增 `backend/services/directory_sync.py` 抽象与同步任务（支持定时同步组织架构与状态；检测到离职/停用账号时自动禁用本地用户、递增 `token_version` 并写入审计链）。
- [ ] **应用分级与告警升级（Escalation）**：为 `Application` 补齐系统等级（`tier`: `A/B/C` 核心/重要/一般），差异化驱动审批层级与封网限制；在 `obs_collab` 新增告警升级策略（主值班超时未 ACK 自动升级通知备值班/值班经理）。

---

### D-25 CMDB 依赖拓扑图谱与 WORM 监管归档包（P1）

**目标**：
- [ ] **CMDB 依赖拓扑**：新增 `CmdbDependency` 模型（应用→应用、应用→中间件、应用→主机/集群的上下游有向关系）与影响面查询 API（输入主机/应用返回受影响上游业务与系统等级）。
- [ ] **WORM 监管合规归档包**：新增 `backend/scripts/export_compliance_bundle.py` 与管理员接口——按时间范围打包导出变更单（CR）、发布审核记录、审计日志哈希链、链校验报告、容灾演练 RPO/RTO 证据，并生成总清单 `manifest.json` 与 SHA-256 完整性签名，同时支持校验导出包未被篡改。

---

### D-26 全维度测试与 CI 门禁升级（性能 / 混沌 / SAST / 契约 / E2E）（P2）

**目标**：补齐测试专家视角指出的非功能测试与 CI 盲区：
- [ ] **性能压测基线（`tests/perf/`）**：新增可离线运行的压测脚本（如 Locust 或纯 Python asyncio 并发压测），覆盖批量任务并发、日志写入吞吐与鉴权接口延迟，输出可对比的 P95/P99 基线报告模板。
- [ ] **混沌与降级测试（`tests/chaos/`）**：新增故障注入自动化测试，验证 Redis 不可用/超时、AAM 短暂不可达、下游 Webhook 超时时核心接口的熔断/降级与恢复行为。
- [ ] **OpenAPI 契约防漂移测试**：新增测试校验关键接口响应 Schema 与 `docs/handoff/api-contract.md` 关键契约不发生破坏性漂移。
- [ ] **CI 流水线升级（`.github/workflows/ci.yml`）**：
  - 接入 Python SAST 静态安全扫描（如 `bandit` 或 `ruff` `S` 安全规则集）；
  - 扩大 `mypy` 校验范围（逐步推进 `Mapped[...]` 迁移）；
  - 接入前端覆盖率检查（`npm run test:coverage`）与 Playwright E2E 冒烟 job（按反重力 A-18 提供的命令对接）。
