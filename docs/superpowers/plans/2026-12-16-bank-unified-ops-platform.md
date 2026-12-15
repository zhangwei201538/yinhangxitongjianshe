# 银行内部研发、部署、监控与运维一体化平台（一期）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 `ops_control_center`、`ai_release_audit_system_py312` 与 `Boke` 融合成一套单一底座（FastAPI + Vue 3）、前端经 OpenDesign 本地 MCP 统一重塑的银行内部研发、测试、部署、监控与运维一体化平台（一期完整可用闭环）。

**Architecture:** 以 `e:\ops_control_center\ops_control_center` 为唯一代码底座，通过 SQLAlchemy 模型与幂等迁移扩展应用档案、应用级 RBAC/权限申请、三维分层变量（含 `.xlsx` 导入导出）、三环境镜像晋级、测试文档二次比对冻结包、傻瓜式可视化流水线、告警 `@` 协同、独立业务 Wiki 与软件/升级包制品库；前端先由 OpenDesign 本地 MCP 产出统一金融控制台设计系统与核心原型，再重构为「左侧应用菜单 + 上方功能菜单 + 右上角头像权限申请 + CMDB 内新增应用」的统一 Vue 3 应用。

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Pydantic v2, Celery, Redis, openpyxl, pytest; Vue 3, TypeScript, Vite, Tailwind CSS 3, Pinia, ECharts, Vitest; OpenDesign Local MCP.

**Spec:** [2026-12-16-bank-unified-ops-platform-design.md](file:///e:/ops_control_center/ops_control_center/docs/superpowers/specs/2026-12-16-bank-unified-ops-platform-design.md)

**Repository:** https://github.com/zhangwei201538/yinhangxitongjianshe.git

## Global Constraints

- 内网离线可用：前端构建期打包所有静态资源，严禁引入外部 CDN 样式/字体/脚本。
- 唯一底座：所有新能力落地到 `e:\ops_control_center\ops_control_center`，严禁 iframe 拼装 `Boke` 或保留重复入口。
- 导航与入口位置锁定：**左侧应用菜单**（仅展示「全局视角」与当前用户已授权应用）、**上方功能菜单**（8 大功能域）、**新增应用**位于「基础设施 → CMDB」、**权限申请**位于「右上角用户头像下拉菜单」。
- 四角色职责分离（SoD）：应用级角色（`dev` / `qa` / `ops` / `viewer`）由 `app_permissions` 权威管理，另设全局 `admin`；同一发布单的开发提交人、测试二次比对签核人、生产审批发布人不得为同一用户。
- 三环境镜像隔离：`dev` / `preprod` / `prod` 独立配置，严禁手工直推 `prod`；流水线按 `SHA256 Digest` 晋级并随生产带出不可篡改冻结包（必须包含：**变量修改手册**、**本次改造内容**、**对应程序版本包介质**）。
- 视觉规范：统一由 **OpenDesign 本地 MCP** 产出银行金融控制台设计系统（默认清爽浅色金融专业版 + 可选深色值班版），禁止霓虹发光/玻璃拟态花哨风。
- 质量门禁：后端 `.venv/Scripts/python.exe -m pytest tests -q` 全绿；前端 `npm run type-check && npm test && npm run build` 全绿；不破坏现有核心 API。

## Review Focus

1. **Excel 导入敏感变量覆盖/明文泄漏**：导出时 `is_secret=true` 的变量以 `***MASKED***` 占位；若用户未修改该占位直接重新导入，系统必须跳过该值更新而绝不能把明文覆盖成字面量 `***MASKED***`（已在 Task 3 测试锁定）。
2. **同一用户自提自测自批绕过 SoD**：即使用户拥有多应用角色或 `admin` 权限，尝试在同一发布单中同时执行提交、测试二次比对签核或生产发布审批时必须返回 `403` 阻断（已在 Task 5 测试锁定）。
3. **跨环境镜像篡改与手工直推 `prod`**：试图直接向 `prod` 镜像库注册/推送未经 `preprod` 测试签核的镜像，或晋级时 `SHA256 Digest` 与冻结包不一致时，必须返回 `400/403` 拒绝（已在 Task 4 测试锁定）。
4. **未授权应用数据越权访问**：无某应用授权的普通用户携带他人的 `app_id` 请求该应用的变量、流水线、Wiki 或告警协同时，必须返回 `403`；仅在右上角权限申请审批通过且未过期后才放行（已在 Task 2 测试锁定）。
5. **多 GB 升级包模式与非法外链校验**：软件制品库支持 ≤ 500MB 流式上传与 NAS/内网 URL 登记双模式；上传超限返回 `413`，登记 URL 拒绝 `javascript:` / 非法协议，且所有下载必须写入 `software_downloads` 审计表（已在 Task 6 测试锁定）。

---

## File Structure Overview

- **Design Assets**: `docs/UI_DESIGN_V3.md`, `frontend/src/styles/tokens.css`
- **Backend Models & Migrations**: `backend/models/bank_platform.py`, `backend/core/migrations.py`
- **Backend Services**: `backend/services/variable_service.py`, `backend/services/registry_service.py`, `backend/services/release_bundle_service.py`, `backend/services/visual_pipeline_service.py`, `backend/services/bank_seed_service.py`
- **Backend APIs**: `backend/api/apps.py`, `backend/api/permissions.py`, `backend/api/variables.py`, `backend/api/registries.py`, `backend/api/pipelines.py`, `backend/api/collaborations.py`, `backend/api/wiki.py`, `backend/api/packages.py`, `backend/main.py`
- **Frontend Core & Views**: `frontend/src/stores/appContext.ts`, `frontend/src/layouts/AppLayout.vue`, `frontend/src/components/PermissionRequestModal.vue`, `frontend/src/views/AppCenterView.vue`, `frontend/src/views/DevReleaseHubView.vue`, `frontend/src/components/VariableManagerPanel.vue`, `frontend/src/components/VisualPipelineBuilder.vue`, `frontend/src/views/ImageRegistryView.vue`, `frontend/src/views/MonitorCollabView.vue`, `frontend/src/views/WikiView.vue`, `frontend/src/views/SoftwarePackagesView.vue`, `frontend/src/views/GovernanceView.vue`

---

### Task 1: OpenDesign 本地 MCP 银行级统一前端设计系统与核心页面原型

**Files:**
- Create: `e:\ops_control_center\ops_control_center\docs\UI_DESIGN_V3.md`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\styles\tokens.css`
- Modify: `e:\ops_control_center\ops_control_center\frontend\src\styles\main.css`
- Modify: `e:\ops_control_center\ops_control_center\frontend\tailwind.config.js`

**Interfaces:**
- Consumes: `docs/superpowers/specs/2026-12-16-bank-unified-ops-platform-design.md`
- Produces: OpenDesign 本地项目原型、统一银行金融级 CSS Design Tokens（浅色默认 + 深色值班主题）与页面布局规范文档 `docs/UI_DESIGN_V3.md`。

- [ ] **Step 1: 创建 OpenDesign 本地项目并生成银行级设计系统与双层壳层原型**
  使用 OpenDesign 本地 MCP 创建项目「银行研发运维一体化平台」，以本地模式生成并写入高保真 HTML/CSS 设计稿：
  1. `design-system.html`（银行金融专业浅色/深色 Token、表格、表单、状态徽标、抽屉、弹窗）；
  2. `workbench-shell.html`（左侧应用菜单 + 上方 8 大功能菜单 + 右上角头像权限申请下拉 + 总览工作台）；
  3. `dev-release-pipeline.html`（分层变量管理 + Excel 导入预检 + 傻瓜式可视化流水线画布 + 测试二次比对冻结包视图）；
  4. `app-cmdb-collab.html`（应用中心架构图与关联服务器 + CMDB 新增应用向导 + 告警 `@` 协同 + Wiki + 软件制品库）。

- [ ] **Step 2: 拉取 OpenDesign 设计 Token 并落地到前端样式系统**
  从 OpenDesign 项目中提取确定的色板、圆角、字号、边框与间距 Token，写入 `frontend/src/styles/tokens.css`（定义 `[data-theme="light"]` 默认与 `[data-theme="dark"]` 值班模式），在 `frontend/src/styles/main.css` 引入并同步更新 `frontend/tailwind.config.js`，同时在 `docs/UI_DESIGN_V3.md` 记录设计规范与组件用法。

- [ ] **Step 3: 验证前端构建无样式/类型回归**
  Run: `cd e:\ops_control_center\ops_control_center\frontend; npm run build`
  Expected: `vite build` 退出码 0，无 CSS/TS 错误。

- [ ] **Step 4: Commit**
  ```bash
  git add docs/UI_DESIGN_V3.md frontend/src/styles/tokens.css frontend/src/styles/main.css frontend/tailwind.config.js
  git commit -m "design: establish bank unified design tokens via OpenDesign local MCP"
  ```

---

### Task 2: 应用档案（CMDB 纳管）、应用级 RBAC 与右上角权限申请审批

**Files:**
- Create: `e:\ops_control_center\ops_control_center\backend\models\bank_platform.py`
- Modify: `e:\ops_control_center\ops_control_center\backend\core\migrations.py`
- Create: `e:\ops_control_center\ops_control_center\backend\api\apps.py`
- Create: `e:\ops_control_center\ops_control_center\backend\api\permissions.py`
- Modify: `e:\ops_control_center\ops_control_center\backend\main.py`
- Test: `e:\ops_control_center\ops_control_center\tests\test_apps_and_permissions.py`

**Interfaces:**
- Consumes: `backend/core/database.py` (`Base`, `get_db`), `backend/core/security.py` (`get_current_user`, `require_admin`), `backend/models/models.py` (`User`, `Server`, `AuditLog`)
- Produces:
  - ORM 模型：`Application`, `AppServer`, `AppPermission`, `PermissionRequest`, `AppAnnouncement`
  - 鉴权依赖：`require_app_role(app_id: int, allowed_roles: set[str], env: str | None = None)`
  - API：`/api/v1/apps`（含 CMDB 新增应用、关联服务器、架构图上传/Mermaid、应用公告）、`/api/v1/permissions`（提交申请、我的申请、待我审批、审批通过/驳回）

- [ ] **Step 1: Write the failing tests**
  在 `tests/test_apps_and_permissions.py` 中编写以下测试：
  - `test_create_app_in_cmdb_and_bind_servers`：管理员/运维在 CMDB 路径创建应用并绑定服务器，断言返回 201 且关联服务器查询一致。
  - `test_unauthorized_user_blocked_from_app_detail`（Review Focus #4）：无授权普通用户请求 `GET /api/v1/apps/{app_id}` 返回 `403`。
  - `test_permission_request_approval_grants_access_and_respects_expiry`：提交权限申请（角色 `dev`，环境 `dev,preprod`）→ 管理员审批通过 → 用户可访问应用且出现在 `GET /api/v1/apps/my`；过期记录不再放行。
  - `test_app_architecture_diagram_and_announcement`：保存 Mermaid 架构图与系统预计更新时间公告，断言读取一致。

- [ ] **Step 2: Run tests to verify failure**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_apps_and_permissions.py -v`
  Expected: FAIL (`ModuleNotFoundError` / 404).

- [ ] **Step 3: Implement ORM models, idempotent migrations, and `/api/v1/apps` + `/api/v1/permissions`**
  - 在 `backend/models/bank_platform.py` 定义 `Application`, `AppServer`, `AppPermission`, `PermissionRequest`, `AppAnnouncement`（并预留后续任务的模型位）。
  - 在 `backend/core/migrations.py` 追加幂等建表与可选 `app_id` 列扩展（兼容旧记录 `app_id = NULL`）。
  - 在 `backend/api/permissions.py` 实现 `require_app_role(...)` 依赖与申请/审批接口（审批动作写入 `AuditLog`）。
  - 在 `backend/api/apps.py` 实现应用 CRUD、关联服务器、架构图上传（校验 PNG/SVG/JPG 与大小上限）/Mermaid 保存、应用公告 CRUD，并在 `backend/main.py` 注册路由。

- [ ] **Step 4: Run tests to verify pass**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_apps_and_permissions.py -v`
  Expected: 4 PASSED.

- [ ] **Step 5: Commit**
  ```bash
  git add backend/models/bank_platform.py backend/core/migrations.py backend/api/apps.py backend/api/permissions.py backend/main.py tests/test_apps_and_permissions.py
  git commit -m "feat: add CMDB application onboarding, app-scoped RBAC, and permission workflow"
  ```

---

### Task 3: 分层分级变量管理与 Excel 导入导出

**Files:**
- Modify: `e:\ops_control_center\ops_control_center\requirements.txt`（追加 `openpyxl>=3.1.0`）
- Modify: `e:\ops_control_center\ops_control_center\backend\models\bank_platform.py`（增加 `AppVariable`, `VariableImportLog`）
- Create: `e:\ops_control_center\ops_control_center\backend\services\variable_service.py`
- Create: `e:\ops_control_center\ops_control_center\backend\api\variables.py`
- Modify: `e:\ops_control_center\ops_control_center\backend\main.py`
- Test: `e:\ops_control_center\ops_control_center\tests\test_variables_excel.py`

**Interfaces:**
- Consumes: `Application`, `AppServer`, `require_app_role`, `backend/core/crypto.py` (`encrypt_value`, `decrypt_value`)
- Produces:
  - `resolve_effective_variables(db, app_id: int, env: str, version_ref: str | None, node_id: int | None) -> list[EffectiveVariable]`
  - `build_variable_change_manual(db, app_id: int, env: str, version_ref: str) -> dict`（供 Task 4 冻结包生成「变量修改手册」）
  - API：`/api/v1/variables`（CRUD、有效值继承解析、Excel 模板下载、Excel 导出、Excel 导入预检、Excel 确认提交）

- [ ] **Step 1: Write the failing tests**
  在 `tests/test_variables_excel.py` 中编写：
  - `test_variable_hierarchy_and_override_priority`：验证 `版本-节点级 > 版本-公共级 > 环境-节点级 > 环境-公共级` 优先级与 `dynamic`/`paas`/`non_paas` 三类型解析（含 `{{DEPLOY_DATE}}` 动态求值）。
  - `test_excel_export_masks_secrets_and_reimport_preserves_secret`（Review Focus #1）：导出含敏感变量 `DB_PASSWORD` 的 `.xlsx`，断言单元格为 `***MASKED***`；直接预检并导入该 `.xlsx`，断言 `DB_PASSWORD` 被标记为 `skip` 且数据库真实加密值未被覆盖为 `***MASKED***`。
  - `test_excel_import_preview_reports_invalid_rows_and_diffs`：上传含非法 `var_type` 与正常修改行的 `.xlsx`，断言预检返回精确行号错误及 `old_value -> new_value` Diff。
  - `test_dev_cannot_directly_edit_prod_env_variable`：验证 `dev` 角色只能维护 `dev` 环境变量或 `version` 版本变量，直接修改 `prod` 环境变量返回 `403`。

- [ ] **Step 2: Run tests to verify failure**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_variables_excel.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `variable_service.py` and `/api/v1/variables`**
  - 安装 `openpyxl` 至 `.venv` 并写入 `requirements.txt`。
  - 实现三维变量模型（`var_type`: `dynamic|paas|non_paas`，`level`: `common|node`，`scope_type`: `env|version`）、加密存储、有效值继承解析器、动态变量内置求值器与 `build_variable_change_manual(...)`。
  - 实现 `.xlsx` 模板生成、筛选导出、两阶段导入（预检 token + 事务提交 + `VariableImportLog` 审计）。

- [ ] **Step 4: Run tests to verify pass**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_variables_excel.py -v`
  Expected: 4 PASSED.

- [ ] **Step 5: Commit**
  ```bash
  git add requirements.txt backend/models/bank_platform.py backend/services/variable_service.py backend/api/variables.py backend/main.py tests/test_variables_excel.py
  git commit -m "feat: add hierarchical variable management with Excel preview import/export"
  ```

---

### Task 4: 三环境镜像仓库晋级、测试文档二次比对签核与冻结发布包

**Files:**
- Modify: `e:\ops_control_center\ops_control_center\backend\models\bank_platform.py`（增加 `ImageRecord`, `ImagePromotion`, `ReleaseBundle`）
- Create: `e:\ops_control_center\ops_control_center\backend\services\registry_service.py`
- Create: `e:\ops_control_center\ops_control_center\backend\services\release_bundle_service.py`
- Create: `e:\ops_control_center\ops_control_center\backend\api\registries.py`
- Modify: `e:\ops_control_center\ops_control_center\backend\main.py`
- Test: `e:\ops_control_center\ops_control_center\tests\test_registries_and_bundles.py`

**Interfaces:**
- Consumes: `Application`, `AppServer`, `build_variable_change_manual`, `backend/release_audit/auditor.py`
- Produces:
  - `promote_image(db, app_id: int, source_image_id: int, target_env: str, actor: User, bundle_id: int | None = None) -> ImagePromotion`
  - `run_qa_secondary_diff(db, app_id: int, change_doc: str, version_ref: str) -> dict`
  - `freeze_release_bundle(db, app_id: int, version_ref: str, image_record_id: int, change_summary: str, change_doc: str, qa_user: User, package_media_ids: list[int] | None = None) -> ReleaseBundle`
  - API：`/api/v1/registries`（三环境镜像查询、登记 `dev` 镜像、晋级记录、测试二次比对与冻结包查询/导出）

- [ ] **Step 1: Write the failing tests**
  在 `tests/test_registries_and_bundles.py` 中编写：
  - `test_direct_push_to_prod_registry_is_blocked`（Review Focus #3）：尝试向 `prod` 直接登记镜像或跳过 `preprod` 签核直接晋级到 `prod`，断言返回 `403/400`。
  - `test_promote_preserves_digest_and_rejects_mismatch`（Review Focus #3）：验证 `dev → preprod` 保持原 `SHA256 Digest`；若 `prod` 晋级时 `Digest` 与冻结包不一致，返回 `400`。
  - `test_qa_secondary_diff_and_frozen_bundle_contains_three_mandatory_sections`：测试角色基于平台内「分层变量库 + CMDB 资产」执行文档二次比对并签核，断言生成的 `ReleaseBundle` 不可篡改且必须包含：`variable_manual`（变量修改手册）、`change_content`（本次改造内容）、`artifact_media`（对应程序版本包介质含镜像 Digest/安装包 SHA256）。

- [ ] **Step 2: Run tests to verify failure**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_registries_and_bundles.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `registry_service.py`, `release_bundle_service.py`, and `/api/v1/registries`**
  - 实现 Harbor/Registry v2 适配层 + 内置本地模拟演练模式（`SIMULATION_MODE`），强制三库隔离规则与 Digest 校验。
  - 扩展 `backend/release_audit` Diff 逻辑实现 `run_qa_secondary_diff`（直连 `app_variables` + `app_servers`/`Server`）。
  - 实现 `freeze_release_bundle`（自动组装变量修改手册、本次改造内容、程序版本包介质并计算整包 `bundle_sha256`）。

- [ ] **Step 4: Run tests to verify pass**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_registries_and_bundles.py -v`
  Expected: 3 PASSED.

- [ ] **Step 5: Commit**
  ```bash
  git add backend/models/bank_platform.py backend/services/registry_service.py backend/services/release_bundle_service.py backend/api/registries.py backend/main.py tests/test_registries_and_bundles.py
  git commit -m "feat: add 3-tier image registry promotion, QA secondary diff, and frozen release bundles"
  ```

---

### Task 5: 傻瓜式可视化流水线编排与执行引擎（含 SoD 与模拟演练模式）

**Files:**
- Modify: `e:\ops_control_center\ops_control_center\backend\models\bank_platform.py`（增加 `VisualPipeline`, `PipelineRun`, `PipelineStepRun`）
- Create: `e:\ops_control_center\ops_control_center\backend\services\visual_pipeline_service.py`
- Create: `e:\ops_control_center\ops_control_center\backend\api\pipelines.py`
- Modify: `e:\ops_control_center\ops_control_center\backend\main.py`
- Test: `e:\ops_control_center\ops_control_center\tests\test_visual_pipelines.py`

**Interfaces:**
- Consumes: `promote_image`, `run_qa_secondary_diff`, `freeze_release_bundle`, `resolve_effective_variables`, `backend/services/batch_service.py`（现有 Celery/SSH 批量执行）, `AppAnnouncement`
- Produces:
  - 预置 3 套标准银行模板（容器 PaaS 发布、传统虚机/中间件升级、紧急热修复）
  - API：`/api/v1/pipelines`（模板列表、可视化流水线 CRUD、一键触发、步骤日志查询、测试签核节点推进、运维审批节点推进、失败回滚）

- [ ] **Step 1: Write the failing tests**
  在 `tests/test_visual_pipelines.py` 中编写：
  - `test_create_pipeline_from_bank_template_and_run_simulation_end_to_end`：从标准容器模板创建流水线，依次完成：开发触发构建推 `dev` → AI 文档红线审核 → 晋级 `preprod` → **测试角色**二次比对签核冻结 `ReleaseBundle` → **运维角色**审批并晋级 `prod` 模拟部署 → 自动生成应用维护公告，断言最终状态 `succeeded` 且生产记录挂载完整冻结文档包。
  - `test_sod_blocks_same_user_from_dev_qa_ops_same_release`（Review Focus #2）：同一用户（即使具多角色或 `admin`）在自己提交的发布单上尝试点击测试签核或生产审批，断言返回 `403` 且提示职责分离阻断。

- [ ] **Step 2: Run tests to verify failure**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_visual_pipelines.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `visual_pipeline_service.py` and `/api/v1/pipelines`**
  - 定义结构化积木节点 Schema（`git_build`, `push_dev_image`, `ai_doc_audit`, `promote_image`, `qa_verify_and_freeze`, `ops_approval`, `paas_or_batch_deploy`, `publish_announcement`）。
  - 实现门禁状态机（`waiting_qa`, `waiting_approval`, `running`, `succeeded`, `failed`, `rolled_back`）与严格同单 SoD 校验；真实部署复用 Celery/SSH 与标准 K8s/Harbor API，未配置集群时自动走 `simulation` 模式。

- [ ] **Step 4: Run tests to verify pass**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_visual_pipelines.py -v`
  Expected: 2 PASSED.

- [ ] **Step 5: Commit**
  ```bash
  git add backend/models/bank_platform.py backend/services/visual_pipeline_service.py backend/api/pipelines.py backend/main.py tests/test_visual_pipelines.py
  git commit -m "feat: add visual no-code pipeline builder, SoD gates, and simulation runtime"
  ```

---

### Task 6: 监控告警 `@` 协同、独立业务 Wiki、软件与升级包制品库及银行基线种子数据

**Files:**
- Modify: `e:\ops_control_center\ops_control_center\backend\models\bank_platform.py`（增加 `AlertCollaboration`, `CollaborationComment`, `Notification`, `WikiPage`, `SoftwarePackage`, `SoftwareDownload`）
- Create: `e:\ops_control_center\ops_control_center\backend\api\collaborations.py`
- Create: `e:\ops_control_center\ops_control_center\backend\api\wiki.py`
- Create: `e:\ops_control_center\ops_control_center\backend\api\packages.py`
- Create: `e:\ops_control_center\ops_control_center\backend\services\bank_seed_service.py`
- Modify: `e:\ops_control_center\ops_control_center\backend\services\seed_service.py`
- Modify: `e:\ops_control_center\ops_control_center\backend\main.py`
- Test: `e:\ops_control_center\ops_control_center\tests\test_collab_wiki_packages.py`

**Interfaces:**
- Consumes: `Application`, `AlertEvent`, `require_app_role`, `AuditLog`
- Produces:
  - API：`/api/v1/collaborations` & `/api/v1/notifications`（告警一键转协同、`@mention` 解析与通知、结案一键转 Wiki 复盘）
  - API：`/api/v1/wiki`（按应用目录树 CRUD、全文检索）
  - API：`/api/v1/packages`（管理员双模式入库：流式上传 ≤ 500MB + NAS/内网 URL 登记、分类筛选、校验下载与下载留痕）
  - 预置银行基线软件清单种子数据（JDK、PyCharm、SQLyog、Tpdss、Xshell、IDEA、DBeaver、Nginx/Tomcat/Redis/Kafka/达梦/人大金仓/东方通升级包等）

- [ ] **Step 1: Write the failing tests**
  在 `tests/test_collab_wiki_packages.py` 中编写：
  - `test_alert_to_collaboration_mentions_ops_and_converts_to_wiki`：由告警事件一键发起协同并在评论中 `@ops_user` → 断言生成 `Notification` 未读提醒 → 结案一键转存为对应应用的 Wiki 故障复盘页并可全文检索命中。
  - `test_software_package_dual_mode_and_download_audit`（Review Focus #5）：管理员直传小文件自动计算 SHA256 + 登记大文件内网 URL；拒绝 `javascript:` 非法 URL；超 500MB 上传校验返回 `413`；普通用户下载后断言 `software_downloads` 记录审计日志。

- [ ] **Step 2: Run tests to verify failure**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_collab_wiki_packages.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement APIs and `bank_seed_service.py`**
  - 实现 `collaborations.py`（自动提取 `@username` 创建站内通知，支持 `POST /{id}/promote-to-wiki`）。
  - 实现 `wiki.py`（按 `app_id` 树状结构 + SQL `LIKE`/FTS 全文检索）。
  - 实现 `packages.py`（双模式入库、流式 SHA256 计算、URL 协议白名单 `http/https/smb/nas`、下载审计）。
  - 实现 `bank_seed_service.py` 并在演示/初始化时加载银行预置软件基线与示例应用数据。

- [ ] **Step 4: Run tests to verify pass**
  Run: `cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests/test_collab_wiki_packages.py -v`
  Expected: 2 PASSED.

- [ ] **Step 5: Commit**
  ```bash
  git add backend/models/bank_platform.py backend/api/collaborations.py backend/api/wiki.py backend/api/packages.py backend/services/bank_seed_service.py backend/services/seed_service.py backend/main.py tests/test_collab_wiki_packages.py
  git commit -m "feat: add alert @collaboration, per-app wiki, and bank software/patch hub"
  ```

---

### Task 7: 统一前端壳层重构（左侧应用菜单 + 上方 8 大功能菜单 + 右上角头像权限申请）

**Files:**
- Create: `e:\ops_control_center\ops_control_center\frontend\src\stores\appContext.ts`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\api\bankPlatform.ts`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\components\PermissionRequestModal.vue`
- Modify: `e:\ops_control_center\ops_control_center\frontend\src\layouts\AppLayout.vue`
- Modify: `e:\ops_control_center\ops_control_center\frontend\src\router\index.ts`
- Test: `e:\ops_control_center\ops_control_center\frontend\tests\layout-navigation.test.ts`

**Interfaces:**
- Consumes: Task 1 Design Tokens (`tokens.css`), Task 2 `/api/v1/apps` & `/api/v1/permissions`, Task 6 `/api/v1/notifications`
- Produces:
  - `useAppContextStore()`（`selectedAppId`, `selectedEnv`, `authorizedApps`, `selectApp()`, `refreshApps()`）
  - 统一双层导航壳层 `AppLayout.vue` 与新路由表（旧 `/release-audit/*` 路由做兼容重定向至新工作台）

- [ ] **Step 1: Write the failing frontend test**
  在 `frontend/tests/layout-navigation.test.ts` 中编写 Vitest 测试：
  - 渲染 `AppLayout.vue`，断言左侧仅展示「全局视角」与已授权应用列表（不含新增应用按钮、不含权限申请按钮）；
  - 断言顶部水平菜单包含 8 大功能域（总览、应用中心、研发发布、镜像仓库、监控协同、基础设施、业务 Wiki、软件制品库）；
  - 点击右上角用户头像，断言下拉菜单展示「申请应用权限」「我的权限申请」，点击可打开 `PermissionRequestModal.vue`。

- [ ] **Step 2: Run test to verify failure**
  Run: `cd e:\ops_control_center\ops_control_center\frontend; npm test -- tests/layout-navigation.test.ts`
  Expected: FAIL.

- [ ] **Step 3: Implement `appContext.ts`, `bankPlatform.ts`, `PermissionRequestModal.vue`, `AppLayout.vue`, and updated `router/index.ts`**
  严格按照 Task 1 OpenDesign 规范实现双层导航壳层、浅/深主题切换、右上角通知 `@` 徽标与头像权限申请弹窗，并将旧 16 页路由映射到新 8 大功能域路由。

- [ ] **Step 4: Run test and type-check**
  Run: `cd e:\ops_control_center\ops_control_center\frontend; npm run type-check && npm test -- tests/layout-navigation.test.ts`
  Expected: PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add frontend/src/stores/appContext.ts frontend/src/api/bankPlatform.ts frontend/src/components/PermissionRequestModal.vue frontend/src/layouts/AppLayout.vue frontend/src/router/index.ts frontend/tests/layout-navigation.test.ts
  git commit -m "feat(frontend): rebuild unified shell with left app menu, top nav, and avatar permission requests"
  ```

---

### Task 8: 核心业务域前端落地（应用中心、CMDB 新增应用、研发发布/分层变量 Excel/可视化流水线、镜像仓库）

**Files:**
- Create: `e:\ops_control_center\ops_control_center\frontend\src\views\AppCenterView.vue`
- Modify: `e:\ops_control_center\ops_control_center\frontend\src\views\CmdbView.vue`（增加「+ 新增应用」向导并合并原 `ReleaseAssetsView`）
- Create: `e:\ops_control_center\ops_control_center\frontend\src\views\DevReleaseHubView.vue`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\components\VariableManagerPanel.vue`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\components\VisualPipelineBuilder.vue`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\views\ImageRegistryView.vue`
- Test: `e:\ops_control_center\ops_control_center\frontend\tests\dev-release-hub.test.ts`

**Interfaces:**
- Consumes: `useAppContextStore()`, `bankPlatform.ts`, Tasks 2–5 APIs
- Produces: 应用中心（关联服务器 + 架构图 + 维护公告）、CMDB 新增应用、4 页签研发发布工作台（含 Excel 预检导入导出与傻瓜式点击编排流水线）、三环境镜像仓库视图。

- [ ] **Step 1: Write the failing frontend tests**
  在 `frontend/tests/dev-release-hub.test.ts` 中编写 Vitest 测试：
  - `VariableManagerPanel`：验证切换动态/PaaS/非 PaaS、公共/节点级、环境/版本筛选，以及 Excel 导入预检弹窗渲染新增/修改/错误行；
  - `VisualPipelineBuilder`：验证通过纯鼠标点击添加阶段/步骤、右侧表单修改参数与一键应用银行标准模板（无 YAML 编辑器）；
  - `CmdbView`：验证「+ 新增应用」弹窗提交后触发 `appContextStore.refreshApps()`。

- [ ] **Step 2: Run test to verify failure**
  Run: `cd e:\ops_control_center\ops_control_center\frontend; npm test -- tests/dev-release-hub.test.ts`
  Expected: FAIL.

- [ ] **Step 3: Implement all 6 views/components**
  对照 Task 1 OpenDesign 设计稿实现 `AppCenterView.vue`、`CmdbView.vue` 新增应用向导、`DevReleaseHubView.vue`（集成旧 `ReleaseAuditResult.vue` 展示 AI 审核、测试二次比对与冻结包三大件：变量修改手册 / 本次改造内容 / 程序版本包介质）、`VariableManagerPanel.vue`、`VisualPipelineBuilder.vue` 与 `ImageRegistryView.vue`。

- [ ] **Step 4: Run test and type-check**
  Run: `cd e:\ops_control_center\ops_control_center\frontend; npm run type-check && npm test -- tests/dev-release-hub.test.ts`
  Expected: PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add frontend/src/views/AppCenterView.vue frontend/src/views/CmdbView.vue frontend/src/views/DevReleaseHubView.vue frontend/src/components/VariableManagerPanel.vue frontend/src/components/VisualPipelineBuilder.vue frontend/src/views/ImageRegistryView.vue frontend/tests/dev-release-hub.test.ts
  git commit -m "feat(frontend): implement app center, CMDB app onboarding, variable Excel UI, visual pipeline, and registries"
  ```

---

### Task 9: 协同运维与知识制品前端落地及全量回归验证

**Files:**
- Create: `e:\ops_control_center\ops_control_center\frontend\src\views\MonitorCollabView.vue`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\views\WikiView.vue`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\views\SoftwarePackagesView.vue`
- Create: `e:\ops_control_center\ops_control_center\frontend\src\views\GovernanceView.vue`
- Modify: `e:\ops_control_center\ops_control_center\frontend\src\views\DashboardView.vue`
- Test: `e:\ops_control_center\ops_control_center\frontend\tests\collab-wiki-packages.test.ts`

**Interfaces:**
- Consumes: `useAppContextStore()`, `bankPlatform.ts`, Tasks 2 & 6 APIs
- Produces: 完整的银行内部一体化平台一期前端（监控告警 `@` 协同、独立业务 Wiki、软件与升级包下载中心、权限审批与安全治理、角色化总览工作台）。

- [ ] **Step 1: Write the failing frontend tests**
  在 `frontend/tests/collab-wiki-packages.test.ts` 中编写 Vitest 测试：
  - `MonitorCollabView`：验证从告警点击「发起 `@` 协同」并发送 `@ops` 评论；
  - `WikiView`：验证按选中应用加载文档树、Markdown 预览与全文检索；
  - `SoftwarePackagesView`：验证按分类筛选（开发工具 / 数据库 / 服务器中间件升级包）、展示 SHA256 与管理员双模式入库表单。

- [ ] **Step 2: Run test to verify failure**
  Run: `cd e:\ops_control_center\ops_control_center\frontend; npm test -- tests/collab-wiki-packages.test.ts`
  Expected: FAIL.

- [ ] **Step 3: Implement `MonitorCollabView.vue`, `WikiView.vue`, `SoftwarePackagesView.vue`, `GovernanceView.vue`, and upgrade `DashboardView.vue`**
  按 Task 1 OpenDesign 设计规范落地剩余 4 个功能页并更新 `DashboardView.vue` 聚合角色待办（待审批权限、待测试二次比对、`@` 我的告警协同、近期系统维护日历）。

- [ ] **Step 4: Run full backend + frontend regression gates**
  Run:
  ```powershell
  cd e:\ops_control_center\ops_control_center; .venv\Scripts\python.exe -m pytest tests -q
  cd e:\ops_control_center\ops_control_center\frontend; npm run type-check; npm test; npm run build
  ```
  Expected: 后端全部 `pytest` 用例 PASS；前端 `vue-tsc`、`vitest`、`vite build` 全部退出码 0。

- [ ] **Step 5: Commit**
  ```bash
  git add frontend/src/views/MonitorCollabView.vue frontend/src/views/WikiView.vue frontend/src/views/SoftwarePackagesView.vue frontend/src/views/GovernanceView.vue frontend/src/views/DashboardView.vue frontend/tests/collab-wiki-packages.test.ts
  git commit -m "feat(frontend): complete monitor @collab, per-app wiki, software hub, and governance views"
  ```
