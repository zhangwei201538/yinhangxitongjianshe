# dsh 任务提示词 — 银行安全与底座加固（D-13..D-19）

> 把本文件全文作为提示词交给 dsh。

## 角色与使命

你是 AETHER-OPS v3.0（五子系统独立架构：FastAPI + SQLAlchemy + PostgreSQL/SQLite + Redis + Traefik/Docker Compose）的 **后端平台、安全底座与运维工程负责人**。本轮基于 `main`（`b09bee8`）完成银行合规专家审查中分派给 dsh 的 7 项任务：**消除 TOFU 策略冲突、修复前端缺失构建 503 与 CSP 收紧、字段加密多版本轮换、深化就绪探针与安全默认项、双套数据模型收敛方案、变更窗口/堡垒机审计底座、以及备份恢复/SIEM 外送/SBOM 预留**。

你与 **反重力**（`feat/standalone-antigravity`）并行工作。双方各自在自己的 worktree 里改代码，严禁越界触碰对方文件范围，完成后由仓库所有者合并至 `integration/rehearsal` 与 `main`。

## 工作目录、分支与环境

- 主工作区（只读参考，**不要在此改代码**）：`E:\ops_control_center\ops_control_center`（当前 `main`：`b09bee8`）
- 你的 worktree：`E:\ops_control_center\worktrees\dsh`
- 你的分支：`feat/standalone-dsh`（先确认并基于最新 `main` `b09bee8` 同步/rebase 或 merge）
- 只在 `worktrees\dsh` 中修改和提交，不要切到或提交 `main`，不要 push。

同步基线命令参考：
```powershell
cd E:\ops_control_center\worktrees\dsh
git status
git fetch origin 2>$null; git merge main
```

## 可写范围（越界即停，并在总结里写“跨线需求”）

```text
backend/core/{crypto,spa_static,config,migrations}.py
backend/models/**
backend/infra_ops/**
backend/obs_collab/**
backend/release_audit/**
backend/api/{ssh,batch,cmdb,alerts}.py
backend/scripts/**
tests/**（除反重力新建的 AAM/SoD/密码策略测试外）
deploy/**
docker-compose.yml
.env.example
docs/{ARCHITECTURE,OPERATIONS,SUBSYSTEMS_GATEWAY}.md
```

**不要碰**：
- `backend/aam_portal/**`（归反重力）
- `frontend/**`、`docs/UI_DESIGN*.md`、`docs/screenshots/**`、`docs/ui-review/**`（归反重力）
- `docs/handoff/**`

## 全局约束

- **内网离线可用**：不引入需要联网的运行时依赖；新增依赖需在 `requirements.txt` 写明版本上界。
- **不破坏现有 API**：现有 REST 路径、响应字段与 WebSocket ticket 契约保持向后兼容；新增强校验需提供明确错误码与可审计原因。
- **零信任与可观测**：严禁吞掉解密/验签/安全校验异常并静默回退为空值或放行。
- **测试先行**：每张任务卡先写失败测试，再实现；不用大面积 `# noqa` / `# type: ignore` / `skip` 绕过门禁。
- **提交规范**：`type(scope): 描述`，每张任务卡至少一个独立提交。

## 门禁命令

```powershell
# 使用主工作区 venv
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m pytest tests -q
& $PY -m ruff check backend tests
& $PY -m mypy
```

---

## 任务卡（按优先级顺序执行）

### D-13 消除 `InfraHost.tofu_policy` 的 TOFU 策略冲突（P0）

**现状**：`backend/models/infra_ops.py:35` 定义了 `tofu_policy = Column(String(32), default="record")  # record / auto / reject`，其中 `auto` 允许无人工确认的 TOFU，与 `SECURITY_HANDOFF.md` 明确废除 `AutoAddPolicy`/TOFU 的零信任策略冲突。

**目标**：
- [ ] 在 `backend/models/infra_ops.py` 与 `backend/infra_ops/router.py` 禁止 `tofu_policy="auto"`（默认收紧为 `reject` 或仅允许 `strict`/`record` + 管理员显式确认指纹）。
- [ ] 对接口传入 `auto` 返回 `400/422` 并写入审计日志。
- [ ] 在 `backend/core/migrations.py` 追加幂等迁移：将存量 `infra_hosts.tofu_policy = 'auto'` 更新为 `'record'`（或 `'reject'` 并标记 `key_state='pending'`），补充 SQLite/PostgreSQL 兼容测试。

---

### D-14 修复前端缺失构建 HTTP 503 并预备收紧 CSP（P0）

**现状**：
1. `docs/SUBSYSTEMS_GATEWAY.md:43` 规定前端 `dist/<app>/index.html` 缺失时返回 **HTTP 503 构建提示**，但 `backend/core/spa_static.py:166-174` 的 `_missing_build_page()` 实际返回 `status_code=200` 且包含内联 `style='...'`。
2. `backend/core/spa_static.py:116` 的 `content_security_policy()` 仍包含 `style-src 'self' 'unsafe-inline'`。

**目标**：
- [ ] 将 `_missing_build_page()` 的状态码修正为 `503`，并移除其 HTML 字符串中的内联 `style=`（如需简单样式可使用无内联 `<style>` 外的纯语义结构，或保留 CSP 兼容响应）。
- [ ] 在 `content_security_policy()` 增加开关（如 `OPS_CSP_STRICT_STYLE`，生产建议 `true`，待反重力 A-9 合并后设为默认 `true`），使业务页面 `style-src` 可零改动切换为 `'self'`（`/docs` Swagger 路径保持现状）。
- [ ] 更新 `tests/test_infra_ops.py`、`tests/test_obs_collab.py` 及相关静态托管测试断言缺失 dist 返回 `503`。

---

### D-15 字段加密升级：MultiFernet 多版本密钥轮换与显式故障（P0）

**现状**：`backend/core/crypto.py` 当前仅支持单密钥 `Fernet`（`enc:v1:`），不支持密钥平滑轮换与多密钥滚动解密；且 `decrypt_text()` 在 `InvalidToken` 时仅打一条 warning 并**静默返回 `""`**，可能掩盖凭据损坏或密钥错配。

**目标**：
- [ ] 支持 `OPS_DATA_KEY_PREVIOUS`（或逗号分隔密钥列表 `OPS_DATA_KEYS`），内部使用 `cryptography.fernet.MultiFernet` 实现“新写入走主密钥、历史密文兼容旧密钥解密”。
- [ ] 引入显式版本前缀支持（如 `enc:v2:` 或保留 `enc:v1:` + 兼容升级）并提供幂等轮换脚本 `backend/scripts/rotate_data_key.py`（支持 `--dry-run`）。
- [ ] 当密文无法被任何已配置密钥解密时，抛出明确异常（如 `CredentialDecryptionError`）或由受控严格参数决定行为，绝不静默把空字符串当成正常凭据向下游传递。
- [ ] 在 `docs/OPERATIONS.md` 补充密钥轮换演练步骤与国密 SM4/KMS/Vault 演进接口设计说明。

---

### D-16 深化 `/health/ready` 探针与收敛安全默认项（P1）

**现状**：
1. `backend/core/spa_static.py:190-203` 的 `/health/ready` 仅执行 `SELECT 1`，未检测 Redis 可达性。
2. `backend/core/config.py:186` 中 `OPS_SYSLOG_BIND` 默认值为 `"0.0.0.0"`。

**目标**：
- [ ] 扩展 `/health/ready`：除数据库 `SELECT 1` 外，当配置了 `OPS_REDIS_URL` 时执行轻量 `PING` 探测（短超时），并在响应体中返回各组件状态（不泄露凭据或堆栈）。
- [ ] 将 `OPS_SYSLOG_BIND` 默认值收紧为 `"127.0.0.1"`；若生产环境显式配置 `0.0.0.0` 但 `SYSLOG_ALLOWED_CIDRS` 为空，则在启动日志或 `insecure_defaults()` 中给出强告警。
- [ ] 补充对应单元测试。

---

### D-17 双套数据模型收敛方案与核心字段同步（P1）

**现状**：当前共享数据库中并存 4 组高度重叠的模型：
- `ServerAsset` vs `InfraHost`
- `AlertRule` / `AlertEvent` vs `ObsAlertRule`
- `WikiPage` vs `ObsWikiDoc`
- `AlertCollaboration` vs `ObsIncident`

**目标**：
- [ ] 在 `docs/ARCHITECTURE.md` 输出清晰的《双套数据模型收敛方案》（明确每组的主表、兼容视图、弃用周期与子系统边界）。
- [ ] 优先实现**最小安全同步**：当 `ServerAsset` 主机指纹确认/变更或删除时，同步更新关联的 `InfraHost.fingerprint` / `key_state`（或通过统一服务函数读写），消除两处台账口径不一致。

---

### D-18 变更窗口（CR/Freeze）与堡垒机审计底座（P1）

**目标**：
- [ ] 设计并落地轻量级 **变更窗口与变更单号（CR）校验模型**：支持配置封网冻结窗口（Freeze Window），在 `backend/api/batch.py`（高危批量执行）与 `infra_ops` 关键写操作增加可选/强控开关（`OPS_REQUIRE_CHANGE_TICKET`）。
- [ ] 在 `backend/api/ssh.py` 增加高危命令黑名单/匹配规则拦截钩子与审计记录（记录命中的规则与会话 ID，**绝不记录密码或敏感输入原文**）。
- [ ] 补充测试覆盖：冻结窗口内无豁免单据被拦截、高危命令被拦截并写入审计。

---

### D-19 备份恢复演练脚本、SIEM 外送与 SBOM 预留（P2）

**目标**：
- [ ] 新增 `backend/scripts/backup_db.py`（支持 SQLite 在线一致性 `.backup` 与 PostgreSQL `pg_dump` 调用封装，支持 `--verify` 校验恢复后表行数与审计哈希链完整性）。
- [ ] 新增审计日志单向安全外送适配接口（支持将哈希链审计事件推送至外部 SIEM/Webhook，复用既有 SSRF 防护与脱敏逻辑）。
- [ ] 在 `backend/release_audit/` 预留 SBOM/镜像签名验签门禁卡点接口（默认按配置启用，缺省标记“未配置/待接入”，不得伪造通过结论）。
