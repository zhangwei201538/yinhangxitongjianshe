# 任务书：dsh 分支 —— Redis 共享闭环、SoD 四眼原则、审计留存与可观测加固（2026-12-19）

- **所属分支**：`feat/standalone-dsh`
- **工作区路径**：`E:\ops_control_center\worktrees\dsh`
- **基线**：`main` = `b09bee8`
- **开工前**：先 `git merge main`，解决冲突后再动代码；本分支与反重力分支并行，遇到同文件冲突优先保留 `main` 已合并版本，不重写反重力的实现。
- **数据安全**：只允许使用 `tests/conftest.py` 的临时 SQLite / `%TEMP%` 临时库；**不得**写 `data/ops_center.db` 或生产库；跑门禁前后记录真实库 mtime。
- **交付方式**：在本分支提交（commit），**不要 push、不要合并 main、不要操作生产**；完成后按“四、回传格式”回传。

---

## 一、本轮范围（DSH-1 → DSH-6）

### DSH-1【P0】`docker-compose.yml` 与生产渲染模板补齐 5 子系统 `OPS_REDIS_URL` 与 `OPS_AAM_ISSUER`

**现象（2026-12-19 审查确认）**
- `docker-compose.yml:5-18` 的 `x-subsystem-env` 缺失 `OPS_REDIS_URL`；全文件仅 `aether-api`（113）、`aether-celery-worker`（202）、`aether-scheduler`（254）配置了 Redis。
- 导致 5 个独立子系统（`aam-portal`、`dev-release-hub`、`release-audit`、`infra-ops`、`obs-collab`）全部退化为进程内内存状态：登录限流、access `jti` 吊销、WS 踢下线、refresh 记录互不共享，`obs-collab` 也收不到 `scheduler`/syslog 的实时日志。
- `docker-compose.yml:32` 的 `OPS_AAM_ISSUER: ""` 为空，无法配合反重力 `AG-2` 固化 issuer。

**要求**
1. 在 `docker-compose.yml` 的 `x-subsystem-env` 中新增：
   ```yaml
   OPS_REDIS_URL: redis://:${REDIS_PASSWORD:?set REDIS_PASSWORD in .env}@redis:6379/2
   ```
   并确保 5 个独立子系统服务在需要时 `depends_on: redis (condition: service_healthy)`。
2. 在 `x-relying-party-env` 及 `aam-portal` 环境中显式传递 `OPS_AAM_ISSUER`（默认 `http://aam.localhost`，生产渲染脚本 `deploy/prod/render_standalone_prod.py` 中渲染为 `https://aam.{{DOMAIN}}`）。
3. 同步检查 `.env.example` 与 `tests/test_deploy_config.py` / `tests/test_prod_manifest.py` 契约测试，补充断言。

**回归测试**
- 静态断言：5 个独立子系统最终环境变量均含 `OPS_REDIS_URL` 与正确的 `OPS_AAM_ISSUER`；`render_standalone_prod.py` 输出同理。

---

### DSH-2【P0】`infra_ops` / `obs_collab` 入口补齐启动安全门禁、历史凭据加密与日志实时中继

**现象（2026-12-19 审查确认）**
- `backend/infra_ops/main.py`、`backend/obs_collab/main.py` 的 `lifespan` 均未调用 `settings.fatal_security_error()`、`settings.insecure_defaults()`、`encrypt_legacy_credentials(db)`。
- `backend/obs_collab/main.py` 未启动 `log_relay_loop()`，无法接收 `scheduler`/`syslog` 通过 Redis `aether:logs:live` 发布的实时日志。
- 两个入口缺少 NaN/Infinity 安全的 `RequestValidationError` 处理器。

**要求**
1. 在两个入口 `lifespan` 开头调用：
   - `fatal_security_error = settings.fatal_security_error()`，非空直接 `raise RuntimeError(fatal_security_error)`；
   - `for w in settings.insecure_defaults(): logger.warning("[SECURITY] %s", w)`；
   - `init_db()` 后执行 `encrypt_legacy_credentials(db)`。
2. 在 `obs_collab/main.py` 中，当 `state_backend_is_shared()` 为 True 时启动 `asyncio.create_task(log_relay_loop())`，并在 `finally` 中安全 cancel 与 await。
3. 在 `backend/services/subsystem_hosting.py` 中注册 NaN/Infinity 安全的 `RequestValidationError` 处理器，并将第 134 行的文档 404 门禁由 `settings.is_production()` 统一改为 `not settings.docs_enabled()`（与 `spa_static.py` 对齐）。

**回归测试（新增 `tests/test_infra_obs_startup_security.py`）**
- 生产模式缺密钥/弱口令启动 `create_infra_app` / `create_obs_collab_app` → 抛出 `RuntimeError`；
- 非生产模式 `OPS_DOCS_ENABLED=false` 时 `/docs` 返回 404；
- 接收含 `NaN` 的 JSON 请求返回 422 且不崩溃。

---

### DSH-3【P1】补齐发布审批 SoD 四眼原则（Maker-Checker）、并发锁与变更封板期骨架

**现象（2026-12-19 审查确认）**
- `backend/release_audit/delivery.py:354-371` 的 `review_approval` 未校验 `row.submitted_by != reviewer`，管理员可**自提自批**投产文档。
- 审批更新未使用 `with_for_update()` 或原子条件更新，并发请求可能重复审批。
- 缺少变更冻结/封板期校验模型与阻断机制。

**要求**
1. `review_approval` 增加硬性 SoD 校验：若 `row.submitted_by == reviewer`，拒绝审批（在 `api/release_audit.py` 映射为 HTTP `403` 并写入 `RELEASE_APPROVAL_SOD_DENIED` 失败审计）。
2. 为 `review_approval` 增加并发安全（PostgreSQL 用 `with_for_update()`，通用层面用 `UPDATE ... WHERE id=? AND status='pending'` 检查受影响行数）。
3. 规划/新增变更冻结窗口（封板期）数据模型与只读/管理接口草案（或最小可用实现：`ChangeFreezeWindow` 表 + 查询当前是否处于封板期 + 生产发布检查钩子）。如需新增 DB 迁移，使用下一个连续编号并同步 `tests/test_migrations.py`。

**回归测试（新增 `tests/test_release_approval_sod.py`）**
- 同一用户提交后自行审批 → 403 + 审计记录存在；
- 不同管理员审批 → 200 成功；
- 并发重复审批 → 仅一次成功，其余返回 400/409。

---

### DSH-4【P1】修复审计哈希链与留存策略冲突 + 大表流式校验 + 规范序列化升级

**现象（2026-12-19 审查确认）**
- `backend/services/retention_service.py:54-56` 默认 180 天直接 `DELETE` 旧 `audit_logs` 行，导致保留的后续行 `prev_hash` 断链，`verify_audit_chain` 永久报错。
- `backend/services/audit_service.py:117-120` 的 `verify_audit_chain` 使用 `.all()` 全量加载，大表会 OOM。
- `audit_service.py:15-26` 的 canonical 串使用裸 `|` 分隔，若 `target`/`detail` 含 `|` 可产生字段拼接歧义；且 `record_audit` 内部直接 `db.commit()`（109 行）。

**要求**
1. **修复留存断链**：
   - 在 `retention_service.py` 中，默认**禁止**直接删除已纳入哈希链（`entry_hash IS NOT NULL`）的 `audit_logs` 行（仅允许输出告警并跳过，或改为按归档脚本显式触发并写入锚点 checkpoint 记录）；保持既有非链历史行为或以开关控制，确保执行 `purge_old_data` 后 `verify_audit_chain(db)` 仍为 `ok=True`。
2. **流式校验防 OOM**：
   - `verify_audit_chain(db)` 改用按 `id` 升序游标分批读取（例如每批 500–1000 行），保持内存占用恒定。
3. **消除 `|` 拼接歧义**：
   - 新增明确版本的 canonical 方案（或 JSON `sort_keys=True, separators=(",", ":")`），同时在校验器中**向后兼容**历史行的 `v1` 管道符哈希（不得破坏旧链校验）。
4. 评估并文档化 `record_audit` 内部 `db.commit()` 的事务边界（如需兼容现有调用方，可增加可选参数 `commit: bool = True`）。

**回归测试（扩展 `tests/test_audit_chain.py`）**
- 写入带哈希链的审计行并模拟超期后执行 `purge_old_data(db)` → 校验链仍 `ok=True`；
- 含 `|` 字符的 `detail`/`target` 写入与篡改校验均准确；
- 分批校验逻辑覆盖跨批次边界（batch_size 小于总行数）。

---

### DSH-5【P1】统一子系统 `/metrics` Prometheus 暴露

**现象（2026-12-19 审查确认）**
- 仅旧单体 `backend/main.py` 暴露 `/metrics`，5 个生产独立子系统均无 `/metrics` 端点，Prometheus 无法采集核心服务指标。

**要求**
1. 在 `backend/services/subsystem_hosting.py` 提供共享的 `/metrics` 挂载 helper（沿用 `OPS_METRICS_TOKEN` Bearer 鉴权与 `OPS_METRICS_ALLOWED_IPS` 白名单，空令牌全拒绝），挂载到 `infra_ops` 和 `obs_collab`。
2. 同步提供可供反重力侧（`aam_portal` / `dev_release_hub` / `release_audit_hub`）直接复用的无副作用函数签名与调用说明。
3. 更新 `deploy/prometheus/` 抓取配置与 `docker-compose.yml` 注释。

**回归测试**
- 无令牌/错令牌访问 `/metrics` 返回 401/403；正确 `OPS_METRICS_TOKEN` 返回 200 且含 Prometheus 文本指标。

---

### DSH-6【P2】CI 镜像构建校验、ORM 类型演进与银行新子系统架构草案

**要求**
1. `.github/workflows/ci.yml` 增加 `docker-build` job（验证 `deploy/Dockerfile` 可正常构建，不推送远端镜像）。
2. 输出一份简短架构草案文档 `docs/designs/BANK_NEW_SUBSYSTEMS_DRAFT.md`：
   - **ITSM / 变更与封板日历中心**（数据模型 + API 契约 + 与发布审核联动点）；
   - **凭据与证书/密钥治理中心（Secrets & KMS/PKI）**（TLS 证书过期监控、SSH/DB 凭据轮换、国密适配位）。
3. 可选推进一小批 `backend/models/**` 向 SQLAlchemy `Mapped[...]` 迁移并在回传中说明 `mypy` 告警下降数（勿一次性大改造成冲突）。

---

## 二、文件边界

- **允许修改**：`docker-compose.yml`、`.env.example`、`.github/workflows/**`、`deploy/**`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/services/**`、`backend/release_audit/**`、`backend/api/release_audit.py`、`backend/core/config.py`、`backend/core/migrations.py`（新连续编号）、`docs/designs/BANK_NEW_SUBSYSTEMS_DRAFT.md`、`docs/OPERATIONS.md`、`tests/` 下本分支新增/扩展测试、本任务书。
- **禁止修改（反重力负责）**：`backend/aam_portal/**`、`backend/dev_release_hub/**`、`backend/release_audit_hub/**`、`backend/core/spa_static.py`、`frontend/**`。

---

## 三、门禁命令

```bash
git merge main
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m pytest tests -q -p no:cacheprovider --cov=backend --cov-branch --cov-fail-under=75
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m ruff check backend tests
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m mypy
```

---

## 四、回传格式

每项 `DSH-n` 提供：实现 `文件:行`、新增/修改测试名、门禁实测数字、遗留风险与对反重力的协同接口说明（如 `/metrics` helper 调用方式、变更封板 API）。最后附：
- `git log --oneline main..HEAD`
- 真实库 `data/ops_center.db` mtime 前后对照
- 未完成项与原因（不得静默跳过）

**不要 push、不要合并 main、不要操作生产。**
