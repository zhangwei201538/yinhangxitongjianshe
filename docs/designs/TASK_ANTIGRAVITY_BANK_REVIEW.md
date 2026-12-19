# 任务书：反重力分支 —— 银行级启动安全加固、OIDC 固化和前端交付治理（2026-12-19）

- **所属分支**：`feat/standalone-antigravity`
- **工作区路径**：`E:\ops_control_center\worktrees\antigravity`
- **基线**：`main` = `b09bee8`
- **开工前**：先 `git merge main`，解决冲突后再动代码；本分支与 dsh 分支并行，遇到同文件冲突优先保留 `main` 已合并版本，不重写 dsh 的实现。
- **数据安全**：只允许使用 `tests/conftest.py` 的临时 SQLite / `%TEMP%` 临时库；**不得**写 `data/ops_center.db` 或生产库；跑门禁前后记录真实库 mtime。
- **交付方式**：在本分支提交（commit），**不要 push、不要合并 main、不要操作生产**；完成后按“六、回传格式”回传。

---

## 一、本轮范围（AG-1 → AG-6）

### AG-1【P0】三个子系统入口补齐启动安全门禁、历史凭据加密与中断流水线恢复

**现象（2026-12-19 审查确认）**
- `backend/aam_portal/main.py`、`backend/dev_release_hub/main.py`、`backend/release_audit_hub/main.py` 的 `lifespan` 均未调用 `settings.fatal_security_error()`、`settings.insecure_defaults()`、`encrypt_legacy_credentials(db)`。
- `backend/dev_release_hub/main.py` 启动未调用 `mark_interrupted_runs(db)`，重启前处于 `running` 的可视化流水线任务会永久卡死。
- 三个入口缺少 `backend/main.py:141-145` 的 `RequestValidationError` NaN/Infinity 安全 JSON 处理器。

**要求**
1. 在三个子系统 `lifespan` 开头调用：
   - `fatal_security_error = settings.fatal_security_error()`，非空直接 `raise RuntimeError(fatal_security_error)`；
   - `for w in settings.insecure_defaults(): logger.warning("[SECURITY] %s", w)`；
   - `init_db()` 后在 DB session 中执行 `encrypt_legacy_credentials(db)`；
   - `backend/dev_release_hub/main.py` 额外调用 `mark_interrupted_runs(db)` 并在 `finally` 中调用 `shutdown_pipeline_executor(wait=True)`。
2. 抽取并在三个 app 上注册 NaN/Infinity 安全的 `RequestValidationError` 处理器（建议放在 `backend/core/spa_static.py` 中，避免重复拷贝）。
3. 核查 `if db.query(User).count() == 0: seed_initial_data(db)` 逻辑：确保非空库重启时不会遗漏必要的账号安全引导（若涉及 `seed_service.py` 修改，列为对 dsh 的依赖并在回传中说明，不越界修改）。

**回归测试（新增 `tests/test_standalone_startup_security.py`）**
- `OPS_ENV=production` + 缺失/弱 `OPS_SECRET_KEY` 或 `OPS_AAM_CLIENT_SECRET`（`AAM_REQUIRED=true`）启动三个 app → 抛出 `RuntimeError`；
- `dev-release` 启动时将预置的 `running` `PipelineRun` 标记为 `failed`；
- 三个 app 接收含 `NaN` 的 JSON 请求返回 422 且不崩溃。

---

### AG-2【P1】AAM OIDC Discovery 固化 Issuer，防止 Host 头投毒

**现象（2026-12-19 审查确认）**
- `backend/aam_portal/router.py:62-63` 的 `_issuer_base(request)` 直接返回 `str(request.base_url).rstrip("/")`，受 `Host` 头影响。
- `openid_configuration`（`router.py:76-93`）缺少 `end_session_endpoint`、`sid`（`claims_supported`）等声明。

**要求**
1. `_issuer_base(request)` 优先读取显式配置的 `settings.AAM_ISSUER`（`OPS_AAM_ISSUER`），为空时才回退 `request.base_url`；生产模式下如未配置 `OPS_AAM_ISSUER`，在 `aam_portal/main.py` 启动时发出明确安全告警（或与 dsh `DSH-1` 协同在 `render_standalone_prod.py` 中固定注入后再改为硬阻断）。
2. `openid_configuration` 补充：
   - `"end_session_endpoint": f"{base}/oauth/logout"`
   - `claims_supported` 中增加 `"sid"`
   - 保持现有字段向后兼容。

**回归测试（扩展 `tests/test_aam_idp_sso.py`）**
- 配置 `OPS_AAM_ISSUER=https://aam.example.com` 后，伪造 `Host: evil.example` 请求 `/.well-known/openid-configuration`，断言 `issuer` 与所有 endpoint 均使用 `https://aam.example.com`；
- 断言返回含 `end_session_endpoint` 与 `claims_supported` 含 `"sid"`。

---

### AG-3【P1】AAM 控制台高权管理员 MFA 引导与口令合规策略准备

**要求**
1. 在 AAM 控制台前端（`AamPortalView.vue`）为尚未绑定 TOTP 的高权账号（尤其是 `admin`）增加醒目的绑定引导横幅/弹窗，提供一键跳转 MFA 绑定流程。
2. 针对 `password_rotation_days` / 历史口令禁复用：先在 `AamPolicyConfig` 策略页明确展示当前执行状态，并设计所需最小字段变更方案（若需修改共享 `users` 表结构，**先与 dsh 协调迁移编号**，本轮不擅自改 `backend/models/models.py`）。

---

### AG-4【P1】`spa_static.py` 与 `subsystem_hosting.py` 契约收敛

**现象（2026-12-19 审查确认）**
- `backend/core/spa_static.py:198` `/health/ready` 失败分支使用 f-string 拼 JSON；
- `backend/core/spa_static.py:173` 缺失前端构建时返回 HTTP `200`，与 `subsystem_hosting.py:157` 的 `503` 不一致。

**要求**
1. `/health/ready` 异常响应改为 `JSONResponse(content={"status": "not_ready", "error": type(exc).__name__}, status_code=503)`。
2. `_missing_build_page` 状态码统一改为 `503`。

**回归测试**
- 更新/扩展 `tests/test_static_delivery.py` 与 `tests/test_spa.py` 断言。

---

### AG-5【P1】前端包体治理与依赖锁死

**现象（2026-12-19 实测 `frontend/dist/`）**
- 残留旧单体构建 `frontend/dist/assets/`（**7,107.0 KB JS**）；
- `frontend/dist/obs/`：**6,255.1 KB JS**；
- `frontend/dist/dev-release/`：**5,772.8 KB JS**；
- `frontend/package.json:27` 中 `"mermaid": "^12.4.1"` 为 caret 范围，非精确锁定。

**要求**
1. 删除未跟踪的旧 `frontend/dist/assets/`（重新 `npm run build` 确认仅产出 5 个独立子系统目录）。
2. 将 `frontend/package.json` 中 `"mermaid"` 改为精确版本（与 `package-lock.json` 实际解析版本一致）。
3. 核查 `obs` 与 `dev-release` 的 Vite 构建 chunk 分布，确保 `echarts`、`mermaid`、`@xterm/xterm` 等重依赖不进入首屏入口 chunk，回传 5 个 app 的**入口 chunk 大小 + 总 JS 大小**对照表。

---

### AG-6【P2】银行合规前端交互与跨域旧视图收敛清单

**要求**
1. 增强 `frontend/src/appBootstrap.ts` 全局错误处理：生成短追踪号（如 `ERR-XXXXXX`），提供页面级兜底提示组件/按钮（复制排障信息、返回首页）。
2. 增加银行合规 UI 占位/状态组件（对接已有或 dsh 即将提供的接口）：
   - 审计链完整性状态卡片（对接 `/api/v1/audit/verify` 与 `/api/v1/aam/audit/verify`）；
   - 发布审核页面“自提自批禁止（SoD 四眼原则）”明确提示；
   - 变更封板期提示条（接口就绪前先做组件与 mock 单测，不硬编码假阻断数据）。
3. 输出一份 **5 个子系统前端视图 → 所需后端路由映射表**（Markdown 文档），标注哪些跨域旧视图需要拆分或迁移，作为下一轮后端 API 面最小化收敛（去混挂）的依据。

---

## 二、文件边界

- **允许修改**：`backend/aam_portal/**`、`backend/dev_release_hub/**`、`backend/release_audit_hub/**`、`backend/core/spa_static.py`、`frontend/**`、`tests/` 下本分支新增或对应的前端/启动安全测试、`docs/AAM_INTEGRATION.md`、本任务书。
- **禁止修改（dsh 负责）**：`docker-compose.yml`、`.github/**`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/services/**`（除按契约调用既有函数）、`backend/release_audit/**`、`backend/core/config.py`、`backend/core/migrations.py`（除非与 dsh 确认新编号）、`backend/models/models.py`。

---

## 三、门禁命令

```bash
git merge main
# 后端
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m pytest tests -q -p no:cacheprovider
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m ruff check backend tests
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m mypy

# 前端
cd frontend
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run format:check
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run lint
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run lint:css
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run type-check
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm test
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run build
```

---

## 四、回传格式

每项 `AG-n` 提供：实现 `文件:行`、新增/修改测试名、门禁实测数字、遗留风险与对 dsh 的依赖。最后附：
- `git log --oneline main..HEAD`
- 5 个 app 构建包体表（首屏入口 JS / 总 JS）
- 真实库 `data/ops_center.db` mtime 前后对照
- 未完成项与原因（不得静默跳过）

**不要 push、不要合并 main、不要操作生产。**
