# dsh 三轮修复任务书 — 双人复核闭环、部署配置、SFTP、迁移与契约收口（D-38..D-45）

> 把本文件全文作为提示词交给 dsh。

## 角色与使命

你是 AETHER-OPS v3.0（五子系统独立架构：FastAPI + SQLAlchemy + PostgreSQL/SQLite + Redis + Traefik/Docker Compose）的 **后端架构、安全合规与基础设施负责人**。

三轮合并演练（`main = integration/rehearsal = 855f58a`，2026-12-20）已完成。本轮针对演练、浏览器/接口实测暴露的**跨分支契约缺口与遗留不足**，完成 **8 项修复（D-38..D-45）**；反重力并行负责 A-30..A-37（前端/AAM）。跨线接口契约以本任务书“共享契约”一节为准。

## 工作目录、分支与环境

- 主工作区（只读参考，**不要在此改代码**）：`E:\ops_control_center\ops_control_center`（`main`：`855f58a`）
- 你的 worktree：`E:\ops_control_center\worktrees\dsh`
- 你的分支：`feat/standalone-dsh`（当前 `86fb87c`，落后 `main` 1 个 integration 修复提交）
- 开工第一步：`git merge main`，把分支快进到 `855f58a` 后再实现；只在 `worktrees\dsh` 中修改和提交，不要切到或提交 `main`，不要 push。

## 回归确认（先读！不要重复实现已有修复）

`855f58a` 已在 integration 上修复以下内容，**不要回退或重复实现**，你的改动必须与它们兼容：

- `frontend/src/api/client.ts` 的 `api.download()` 已改为向 `/auth/download-ticket` 发送 `/api/v1/...` 绝对路径（不含查询串），最终下载 URL 保留查询串。
- 已为 `audit/export`、`variables/excel/*`、`registries/bundles/{id}/export`、`dr-bcm/.../report`、`pam/sessions/{id}/download` 接入 `resolve_download_user`（支持一次性 `?ticket=`）；`GET /api/v1/compliance/worm/export` 已新增。
- `backend/aam_portal/router.py` 已提供 `aam_shared_router`（仅 `dual-control challenge/approve/verify` + `GET /aam/audit/verify`），已挂载到 `release_audit_hub/main.py` 与 `infra_ops/main.py`；`/aam/audit/verify` 已允许 `auditor` 角色；AAM `/dual-control/verify` 已支持 `aam_dc_` 审批令牌作为 Bearer 以及 `operation/target/username` 别名；`ssh.py` 的复核动作已对齐为 `ssh:prod_login`。
- `deploy/local_subsystems.py` 已为依赖方设置 `OPS_AAM_DUAL_CONTROL_VERIFY_URL=http://127.0.0.1:<port_base>/api/v1/aam/dual-control/verify`（**不要删除**）。
- `obs_collab/main.py` 已挂载 `service_portal_router`；`release_audit_hub/main.py` 已挂载 `pam.router`。
- `tests/test_standalone_shared_api.py` 已在用例开始时清理 `AamMfaCredential`。

## 可写范围（越界即停，并在总结里写“跨线需求”）

```text
backend/core/**
backend/models/**
backend/services/**
backend/api/**
backend/itsm_hub/**
backend/qa_gate/**
backend/infra_ops/**
backend/obs_collab/**
backend/release_audit/**
backend/release_audit_hub/**
backend/dev_release_hub/**
backend/dr_bcm/**
backend/service_portal/**
backend/finops/**
backend/scripts/**
tests/**（勿改反重力维护的 tests/test_aam_*.py）
deploy/**
docker-compose.yml
.env.example
.github/workflows/ci.yml
pyproject.toml
requirements*.txt
docs/{ARCHITECTURE,OPERATIONS,SUBSYSTEMS_GATEWAY}.md
```

**不要碰**：

- `backend/aam_portal/**` 与 `tests/test_aam_*.py`（归反重力；需要 AAM 逻辑时只读导入 `backend.aam_portal.service`，参照 `backend/api/metrics.py` 先例）
- `frontend/**`、`docs/UI_DESIGN*.md`、`docs/FRONTEND_ROUTE_MAP.md`、`docs/screenshots/**`、`docs/ui-review/**`（归反重力）
- `docs/handoff/**`

## 全局约束

- **内网离线可用**：不引入联网运行时依赖；新增 Python 依赖写明版本上界。
- **零信任与三权分立**：所有拒绝/放行写审计链；不得把原始令牌/密码写入日志或数据库（只存哈希引用）。
- **诚实性原则**：外部系统/凭据未配置时显式报错或返回 `unconfigured`，绝不伪造成功。
- **测试先行**：每张任务卡先写回归测试再实现；全量门禁零报错。
- **提交规范**：`type(scope): 描述`，每张任务卡至少一个独立提交。

## 门禁命令（Windows PowerShell）

```powershell
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m pytest tests -q
& $PY -m ruff check backend tests
& $PY -m mypy
```

> 提示：D-32 把 PBKDF2 迭代升到 600k 后全量 `pytest` 约 16 分钟，请在后台运行并耐心等待；单独回归时只跑相关测试文件。

## 跨分支共享契约（与反重力 A-30..A-37 对齐，两边必须一致）

### C1. 生产环境判定（D-43 ↔ A-31）

`backend/services/prod_gate.py::_contains_prod` 与前端 `requiresDualControl` 必须遵守同一规则：

- ASCII 文本按非字母数字切分（`[^a-z0-9]+`），任一词元等于 `prod` / `production` / `prd`（不区分大小写，允许前置点号如 `.prod` 拆出 `prod`）→ 判定为生产。
- 中文文本包含 `生产` 且紧邻其前不是否定/预生产前缀（`非`、`未`、`不`、`准`、`预`）→ 判定为生产；`生产环境`、`生产集群` 命中；`非生产`、`未生产`、`准生产`、`预生产` 不命中。
- 不得再用裸子串 `"prod" in text` / `"生产" in text`（会误伤 `product-api`、`reproduce`、`非生产环境`）。
- 示例真值表：`prod`→true，`prod-db-01`→true，`PRODUCTION`→true，`prd-core`→true，`k8s.prod`→true，`product-api`→false，`reproduce`→false，`非生产环境`→false，`准生产`→false，`预生产`→false，`生产环境`→true，`核心生产集群`→true，`demo-workload`→false。

### C2. 拓扑图模式（D-45 ↔ A-30）

`GET /api/v1/cmdb/topology/impact?mode=graph[&focus=<node_id>]`（需登录；`get_current_user`）：

```json
{
  "mode": "graph",
  "nodes": [
    {"id": "application:1", "name": "core-ledger", "category": "application", "node_type": "application", "type_id": "1",
     "product_line": "核心银行", "tier": "A", "asset_id": null, "hostname": null}
  ],
  "links": [
    {"source": "application:1", "target": "host:3", "relation_type": "runs_on", "criticality": "critical"}
  ],
  "impacted_node_ids": ["host:3", "application:1"],
  "impacted_business_lines": ["核心银行"],
  "focus_node_id": "host:3",
  "data_source": "cmdb_dependency_graph"
}
```

- `nodes` 来自 CMDB 资产（`category="host"`, `id="host:<asset.id>"`）、应用（`category="application"`, `id="application:<app.id>"`）以及依赖边中出现的中间件（`middleware:<id>`）/集群（`cluster:<id>`）；`cluster` 归 `category="cluster"`。没有依赖边时也返回资产/应用节点（links 可为空）。
- `links` 的 `source`/`target` 必须是对应节点的 `id`；方向与 `CmdbDependency` 一致（`source depends_on target`）。
- 带 `focus` 时复用现有反向 BFS：`impacted_node_ids` = 起始节点 + 受影响应用节点（及 BFS 路径上的节点），`impacted_business_lines` 为受影响应用的 product_line 去重列表，`focus_node_id` 回显；`focus` 指向不存在节点返回 404 `{"detail": "拓扑节点不存在"}`。
- 不带 `mode=graph` 的现有 `asset_id/node_id/id` 行为与返回结构**保持不变**（向后兼容，现有测试不能改坏）。

### C3. CAB 审批双人复核（D-38 ↔ 既有前端）

- 动作名固定：`ticket:ops_approve`；`resource_id` = `ChangeRequest.change_no`（前端 `selected.cr_number` 是同一值）。
- 前端 `DualControlModal` 从 AAM 取得 `approval_token`（`aam_dc_...`，一次性，5 分钟），随 `POST /api/v1/itsm/changes/{id}/approve` 的 `approval_token` 字段提交。
- 后端校验调用 `verify_dual_control(token, username=user.username, operation="ticket:ops_approve", target=row.change_no)`；底层 `AamDualControlVerifier` 已与 AAM `/api/v1/aam/dual-control/verify` 对齐（令牌作 Bearer + `operation/target/username` 别名）。

### C4. 批量高危命令双人复核（A-32 使用现有后端契约）

- 动作名固定：`batch.execute.high_risk`；`resource_id`/验证 `target` = 按请求 `target_asset_ids` 顺序映射出的主机名用英文逗号拼接：`",".join(hostname for id in target_asset_ids)`。
- 请求字段：`POST /api/v1/batch/jobs` 支持 `confirm: bool`、`change_ticket: Optional[str]`、`dual_control_token: Optional[str]`（`BatchJobCreateWithChange`，`backend/api/batch.py:31-36`）。
- 双人复核/生产门禁失败时返回的 `detail` 为对象 `{"code": ..., "message": ...}`（`codes`: `DUAL_CONTROL_REQUIRED` / `INVALID_DUAL_CONTROL_TOKEN` / `DUAL_CONTROL_UNAVAILABLE` / `CHANGE_TICKET_REQUIRED` / `ITSM_CHANGE_*` / `PAM_JIT_GRANT_REQUIRED` / `CHANGE_FREEZE_EXEMPTION_REQUIRED`）。

### C5. SFTP API（D-41 ↔ A-26 既有抽屉，前端不改接口）

- `GET /api/v1/ssh/{asset_id}/sftp/list?path=<dir>` → `{"path": "<dir>", "entries": [{"name": "...", "path": "/abs/remote/path", "is_dir": bool, "size": int, "mtime": "..."|null}]}`。
- `GET /api/v1/ssh/{asset_id}/sftp/download?path=<file>` → 文件流（`FileResponse`/`StreamingResponse`，`Content-Disposition: attachment`）；必须支持 `?ticket=` 一次性下载票据（`resolve_download_user(request, ticket, db, allowed_roles=VALID_ROLES)`，票据只绑定 `request.url.path`，查询串保留在 URL 上）。
- `POST /api/v1/ssh/{asset_id}/sftp/upload`（multipart：`path`=远端目录，`file`=文件）→ 200/201 `{"name": "...", "path": "...", "size": int}`；超过 `OPS_SFTP_MAX_BYTES`（默认 50 MiB）返回 413。

### C6. 口令生命周期（D-44 ↔ A-35）

- `TokenResponse` 新增可选字段：`password_change_required: bool = False`、`password_change_reason: Optional[str] = None`（默认值保证向后兼容）。
- 前端 `LoginResponse` 同名字段；为 true 时控制台登录后弹出不可关闭的修改口令弹窗，改密成功后重新登录。

## 任务卡（按优先级顺序执行）

### D-38 P1 CAB 审批必须服务端校验双人复核令牌（消除“只存哈希不验证”）

**现状问题（file:line）**：

- `backend/itsm_hub/router.py:617-655` `approve_change()` 只在 `payload.approval_token` 存在时写入 `approval.approval_token = "sha256:" + sha256(...)`（645-647 行），**从未调用 AAM/双人复核验证**：任意字符串、重放令牌、未审批挑战都会通过；`ChangeRequestPanel.vue:188-198` 前端却已走 `DualControlModal` 真实 challenge/approve 流程（action=`ticket:ops_approve`，resource_id=`change_no`）。

**要求**：

- [ ] CAB 审批（`pending_cab` → `approved` 的 `approve_change`）必须校验 `approval_token`：缺失返回 409 `{"code": "DUAL_CONTROL_REQUIRED", "message": "..."}` 并记 `CHANGE_APPROVE_DENIED` 审计；存在则调用 `verify_dual_control(token, username=user.username, operation="ticket:ops_approve", target=row.change_no)`；捕获 `DualControlError`：`InvalidDualControlToken`→403、`DualControlRequired`→409、`DualControlUnavailable`→503，`detail` 为 `{"code": exc.code, "message": str(exc)}`，写入失败审计（不得把原始令牌写入 detail/日志），审批状态保持不变。
- [ ] 校验通过后才把 `approval.decision = "approved"` 并落库；`approval.approval_token` 继续只存 `sha256:` 引用；审计 detail 增加 `dual_ticket=<ticket_id>`（验证器返回值）。
- [ ] 不得改变 `reject_change` 与其它 ITSM 端点的既有契约；`change_type=emergency` 等分支不受影响。
- [ ] 更新现有测试（`tests/test_itsm_change_incident.py:85,93,125,165,171,175` 等）合法地注入假验证器并提供令牌（参考 `tests/test_pam_recording_jit_dual_control.py:178` 的 `FakeVerifier` + `monkeypatch.setattr(dual_control, "get_dual_control_verifier", ...)` 或 `set_dual_control_verifier`），不得删除/弱化原有断言。
- [ ] 新增回归测试：无令牌 409 且审批仍 pending + 审计存在；无效令牌 403 + 审批仍 pending；验证器不可用 503；有效令牌 200 且假验证器收到 `operation="ticket:ops_approve"`、`target=change_no`；响应/数据库不含原始令牌。

### D-39 P1 Compose/环境变量契约补齐（双人复核验证地址、门禁与 D-32/D-36 新参数）

**现状问题（file:line）**：

- `docker-compose.yml:33-59` `x-relying-party-env` 没有 `OPS_AAM_DUAL_CONTROL_VERIFY_URL` 和 `OPS_DUAL_CONTROL_REQUIRED`；`OPS_AAM_ISSUER` 默认 `http://aam.localhost`（44 行）是浏览器域名，容器内无法解析（内部 token/userinfo 用的是 `http://aam-portal:8000`，40-42 行）→ `AamDualControlVerifier` 由 issuer 推导出的验证 URL 在 Compose 中连接失败，双人复核恒 503 fail-closed。
- `.env.example:249+` 已写入 `OPS_DOWNLOAD_TICKET_SECONDS`、`OPS_MAX_BUNDLE_BYTES`、`OPS_PASSWORD_HASH_ITERATIONS/LEGACY_ITERATIONS`、`OPS_K8S_DISCOVERY_*`、`OPS_PROMETHEUS_DISCOVERY_*`、`OPS_COMPLIANCE_ARCHIVE_DIR` 等，但 `docker-compose.yml` 未透传到容器，运维改 `.env` 无效。

**要求**：

- [ ] `x-relying-party-env` 增加：`OPS_DUAL_CONTROL_REQUIRED: ${OPS_DUAL_CONTROL_REQUIRED:-false}`、`OPS_AAM_DUAL_CONTROL_VERIFY_URL: ${OPS_AAM_DUAL_CONTROL_VERIFY_URL:-http://aam-portal:8000/api/v1/aam/dual-control/verify}`（内部 DNS，避免经由公网域名回环）。
- [ ] 共享环境（`x-subsystem-env` 或对应服务）透传：`OPS_DOWNLOAD_TICKET_SECONDS`、`OPS_MAX_BUNDLE_BYTES`、`OPS_PASSWORD_HASH_ITERATIONS`、`OPS_PASSWORD_HASH_LEGACY_ITERATIONS`、`OPS_COMPLIANCE_ARCHIVE_DIR`、`OPS_SSH_RECORDING_DIR`、`OPS_K8S_DISCOVERY_URL/TOKEN/CA_FILE`、`OPS_PROMETHEUS_DISCOVERY_URL/TOKEN`、`OPS_SFTP_MAX_BYTES`（D-41 新增）。保持默认值与 `backend/core/config.py` 一致，不硬编码密钥。
- [ ] 检查 `deploy/prod/render_standalone_prod.py` 渲染后的生产 compose 保留内部验证 URL（不会被 `OPS_AAM_ISSUER` 覆盖或丢失）；`deploy/prod/docker-compose.ha.yml` 同步。
- [ ] 更新 `tests/test_deploy_config.py`（含 `test_all_five_subsystems_share_redis_and_default_aam_issuer`）：新增断言覆盖上述透传键、验证 URL 指向 `aam-portal:8000`、compose 配置仍可通过 `docker compose config` 结构测试；不要把测试改成空断言。
- [ ] 不修改 `deploy/local_subsystems.py` 里 855f58a 已加的本地验证 URL。

### D-40 P1 本地五进程运行器隔离运行期目录（防止写入仓库 data/）

**现状问题（file:line）**：

- `deploy/local_subsystems.py:111-132` 只设置 DB/密钥/种子等，未设置 `OPS_UPLOAD_DIR`、`OPS_COMPLIANCE_ARCHIVE_DIR`、`OPS_SSH_RECORDING_DIR`；三者默认都落在仓库 `data/`（`backend/core/config.py:113,279,327`）。本地浏览器点击“导出 WORM 归档”已在仓库 `data/compliance_archives/` 产生文件；SSH 录像/上传同理。

**要求**：

- [ ] 运行器在每次运行的临时目录（`TemporaryDirectory(prefix="dsh-local-subsystems-")`）下创建 `uploads/`、`compliance_archives/`、`recordings/ssh/`，并在 5 个进程环境里设置 `OPS_UPLOAD_DIR`、`OPS_COMPLIANCE_ARCHIVE_DIR`、`OPS_SSH_RECORDING_DIR` 指向它们；退出时随临时目录清理（`--keep-data` 时保留）。
- [ ] 不改变现有默认端口/启动顺序/`--admin-pass` 等 CLI 行为；smoke 仍 70/70。
- [ ] 新增回归测试（`tests/test_smoke_harness.py` 或新文件）：`build_plan`/等价函数输出的 env 中三个目录位于同一次运行的临时根目录且不等于仓库 `data/` 下路径；退出后（无 `--keep-data`）目录被清理。

### D-41 P1 Web SFTP 后端接口（`/api/v1/ssh/{asset_id}/sftp/list|download|upload`）

**现状问题（file:line）**：

- `frontend/src/components/ssh/SshSftpDrawer.vue:37,59,75` 已调用三个 SFTP 接口并展示“后端 SFTP 传输接口未就绪（待联调）”提示；`backend/api/ssh.py` 只有 `/ws/ssh/{asset_id}`，无任何 SFTP 路由；`infra_ops/main.py:92` 与 `backend/main.py:328` 已挂载 `ssh.router`，新增路由自动可用。

**要求**：

- [ ] 按“共享契约 C5”实现 `list`、`download`、`upload` 三个端点；复用现有 SSH 连接/主机密钥校验/凭据解密逻辑（与 WS SSH 相同的资产权限、`auth_type=local` 需 `OPS_ALLOW_LOCAL_EXEC` 且 admin、operator 才能操作；非 SSH 资产返回明确 400/403）。
- [ ] 安全：远端路径仅 POSIX 规范化，禁止 NUL/换行/控制字符；上传按块流式写临时文件再 rename，超过 `OPS_SFTP_MAX_BYTES` 返回 413 并清理临时文件；下载流式发送并支持 `?ticket=`（C5）；连接/命令超时；所有成功/失败写审计（`SFTP_LIST` / `SFTP_DOWNLOAD` / `SFTP_UPLOAD` / `SFTP_DENIED`，target 含 asset.hostname 与截断后的远端路径，不记录文件内容/凭据）。
- [ ] 可测试接缝：把 paramiko SFTP 客户端封装成可注入/可 monkeypatch 的工厂；单元测试用假 SFTP 客户端覆盖 list/download/upload 正常路径、角色/资产拒绝、超限 413、路径校验、下载票据（一次性 + 重放 401）、审计落库；不依赖真实 SSH 服务器。
- [ ] 更新 `docs/SUBSYSTEMS_GATEWAY.md` 或 `docs/OPERATIONS.md` 的接口清单；新增配置 `SFTP_MAX_BYTES`（`OPS_SFTP_MAX_BYTES` 默认 52428800）进 config/.env.example/compose（D-39）。
- [ ] 不改前端抽屉的请求路径与字段名；如发现前端字段解析缺陷写入交付总结“跨线需求”，不要直接改 `frontend/**`。

### D-42 P1 版本化迁移 v32：补齐 AAM 治理/双人复核/口令策略表

**现状问题（file:line）**：

- `backend/aam_portal/models.py:13..251` 共 13 张表，`backend/core/migrations.py` 的 `MIGRATIONS`（592-618 行，当前到 v31）只在 v23 创建了 `aam_mfa_credentials` 并改了 3 张表的列；`aam_dual_control_challenges`、`aam_password_policy_states`、`aam_user_profiles`、`aam_approval_delegations`、`aam_governance_policies` 仅依赖 `create_all`，在“只跑迁移”的部署/校验流程里缺失。

**要求**：

- [ ] 新增 `_m032_aam_governance_and_dual_control_tables(conn)` 并注册 `(32, "aam_governance_and_dual_control_tables", ...)`：以 `Model.__table__.create(bind=conn, checkfirst=True)` 幂等创建上述 5 张缺失表（可同时兜底其余旧 AAM 表是否缺失，但不要修改已有列/数据）；兼容 SQLite 与 PostgreSQL。
- [ ] 处理 `run_migrations` 对 v32 在全新库（create_all 已建表）与旧库（缺表）两种情况均幂等无报错；更新 `tests/test_migrations.py` 中对迁移数量/最新版本的断言并新增：旧库缺表场景补建成功 + 再次运行返回 `[]`。
- [ ] 在 `docs/OPERATIONS.md`（或 `docs/ARCHITECTURE.md`）数据库迁移小节补充 v32 说明。

### D-43 P2 `is_prod_asset` 生产判定误判收窄（并与前端共享规则）

**现状问题（file:line）**：

- `backend/services/prod_gate.py:56-62` `_contains_prod` 使用裸子串：`"prod" in text or "生产" in text`。`hostname="product-api-01"`、`group_name="reproduce"` 会被判为生产；`"非生产环境"`、`"准生产"` 因含 `"生产"` 也被判为生产 → 无辜触发 `CHANGE_TICKET_REQUIRED` / `PAM_JIT_GRANT_REQUIRED` 硬门禁。

**要求**：

- [ ] 按“共享契约 C1”实现精确判定（建议提取纯函数 `prod_label_match(text) -> bool` 供 `is_prod_asset` 与测试复用）；tags 的 dict/list 解析逻辑保持现有口径（对每个字符串值应用同一判定）。
- [ ] 新增表驱动回归测试（`tests/test_round3_d33_prod_gate.py`）：覆盖 C1 真值表（≥12 条）与 `is_prod_asset` 在 tags/group/region/hostname 上的组合；现有 `test_round3_d33_prod_gate.py` 全通过。
- [ ] 在交付总结写明最终函数名/规则，供反重力 A-31 前端镜像。

### D-44 P2 口令轮换/强制改密闭环：控制台登录返回标记 + 自助改密清理策略状态

**现状问题（file:line）**：

- `backend/api/auth.py:225-276` `login()` 从不调用 `check_password_change_required`（该检查只存在于 `backend/aam_portal/router.py:332,475,716` 的 OAuth/SSO 流程）；`backend/aam_portal/router.py:1741` 却向控制台返回 `"password_rotation_enforced": true`。
- `backend/api/users.py:218-246` `change_own_password()` 自行改哈希，不更新 `AamPasswordPolicyState`（`must_change_password` 永远清不掉、历史口令库不追加、`password_changed_at` 不刷新），导致 `POST /users/me/change-password` 改密后仍被 SSO 流程判定“需要改密”。

**要求**：

- [ ] `backend/api/auth.py` 的 `TokenResponse` 增加 `password_change_required: bool = False`、`password_change_reason: Optional[str] = None`；`login()` 密码校验与限流通过后调用 `check_password_change_required(db, user)`（从 `backend.aam_portal.service` 只读导入，参照 `backend/api/metrics.py` 先例），把结果填入响应；不改变 401/429/403 行为，不影响现有登录测试。
- [ ] `POST /api/v1/users/me/change-password` 改用 `backend.aam_portal.service.change_user_password` 的校验与状态更新（校验原密码 → 调用 `change_user_password(db, current, req.new_password, actor=current.username, ip_address=...)`，处理其返回的复杂度/历史复用/同口令错误为 400；成功后写现有 `CHANGE_PASSWORD` 审计并 `invalidate_user_sessions`；避免与 AAM 审计重复可接受但要在总结说明）。
- [ ] 回归测试：管理员在策略状态里置 `must_change_password=True`（或把 `password_changed_at` 调到超过 `password_rotation_days`）后调用登录 → 200 且 `password_change_required=true` 且有 reason；调用 `/users/me/change-password` 改密成功后再次登录 → flag=false；新口令与历史重复被拒 400（不泄漏具体哈希）；现有认证/口令测试全通过。
- [ ] 不需要改前端（A-35 由反重力处理）；若 `TokenResponse` 在别处被手写复制需同步。

### D-45 P1 CMDB 拓扑图模式接口（`mode=graph`，支撑 A-30 业务影响拓扑页签）

**现状问题（file:line）**：

- `frontend/src/api/round3Subsystems.ts:340-358` 调 `GET /api/v1/cmdb/topology/impact?focus=<nodeId>`（无参数时也不带任何节点参数），期望 `{nodes, links, impacted_node_ids, impacted_business_lines}`；`backend/api/cmdb.py:666-690` 实际要求 `asset_id`/`node_id`/`id` 之一且 `backend/service_portal/service.py:1319-1512` 返回 `{node, affected_applications, affected_product_lines, ...}` → 面板恒 400，只显示“未配置 / 待采集”。

**要求**：

- [ ] 按“共享契约 C2”在 `GET /api/v1/cmdb/topology/impact` 增加 `mode: Optional[str] = Query(None)` 与 `focus: Optional[str] = Query(None, max_length=160)` 处理：`mode=graph` 返回图结构（节点/边/受影响节点/业务线/focus），复用现有 `edges` 构建逻辑（`CmdbDependency` + `AppServer` 绑定）与 `query_topology_impact` 的反向 BFS；`mode` 非 `graph` 时保持现有行为完全不变（原 400/404 规则与返回字段不动）。
- [ ] 节点 `id` 统一 `"<type>:<id>"`（`application:<id>`/`host:<asset_id>`/`middleware:<id>`/`cluster:<id>`），`links` 只引用存在的节点 id（对无法解析的悬空边跳过并在日志 debug 记录，不抛错）；空库返回 `nodes=[]`, `links=[]`, `impacted_*` 空列表。
- [ ] `focus` 不存在返回 404 `{"detail": "拓扑节点不存在"}`；`focus` 为空字符串按未提供处理；`impacted_node_ids` 与 `affected_applications` 保持一致（至少包含起始节点与受影响应用节点）。
- [ ] 新增回归测试（`tests/test_cmdb_impact_round3.py` 或新文件）：未登录 401；`mode=graph` 在有资产/应用/依赖边时返回节点与有效 links；无数据时返回空图 200；带 `focus` 返回 impacted 节点/业务线与 focus 回显；未知 focus 404；原有 node_id/asset_id 查询用例全通过；不破坏现有 `/cmdb/impact` 等接口。

## 交付总结要求

- 按任务卡给出：改动文件清单（含函数/行号）、新增测试清单、实际运行的每条门禁命令及输出摘要（`passed/skipped/failed` 数字与覆盖率）、未完成/不确定事项、跨线需求（如 D-41/A-30/D-43 需要反重力对齐的细节）。
- 最终门禁（worktree 根目录）：

```powershell
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m ruff check backend tests
& $PY -m mypy
& $PY -m pytest tests -q --cov=backend --cov-branch --cov-fail-under=75
```

预期：`ruff`/`mypy` 0 错误；`pytest` ≥ 963 passed / 2 skipped / 0 failed；覆盖率 ≥ 75%。
