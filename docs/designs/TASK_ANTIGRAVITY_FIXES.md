# 反重力（Antigravity）子分支修复任务书 — 本地功能检查问题分配

- **所属分支**：`feat/subsystems-antigravity`
- **工作区路径**：`E:/ops_control_center/worktrees/antigravity`
- **来源**：2026-12-17 本地演示环境（反重力 + dsh 合并演练树、一次性演示库、1440×900 真实浏览器）逐页签功能检查。发布审核与合规中心 6 个页签全部正常；以下问题集中在 AAM 身份中心与研发交付中心。
- **范围**：只修本任务书列出的问题；不要合并 `main` / `integration/rehearsal`；不要改动 dsh 负责的 `backend/infra_ops/**`、`backend/obs_collab/**`、`backend/models/infra_ops.py`、`backend/models/obs_collab.py`、`deploy/**`、`docker-compose.yml`、`.env.example`。

## 一、问题清单

### A-1（高）PaaS/GitOps 面板接口路径重复前缀，所有请求 404

- **位置**：`frontend/src/api/paas.ts:3`（`const PAAS_BASE = '/api/v1/paas'`）；`frontend/src/api/client.ts:4`（`API_BASE = '/api/v1'`）与 `client.ts:125`（`absolute ? path : \`${API_BASE}${path}\``）。
- **现象**：研发交付中心“应用档案”页签加载 GitOps 面板时请求 `GET /api/v1/api/v1/paas/overview` 返回 404，右下角弹 “Not Found”；面板显示 Gitea/Coolify 未配置、Traefik `0 / 0 在线`。`paas.ts` 里 10 个接口（`getPaasConfig`、`updatePaasConfig`、`testPaasConnectivity`、`getPaasOverview`、`listGiteaActions`、`dispatchGiteaAction`、`listCoolifyDeployments`、`triggerCoolifyDeploy`、`restartCoolifyApp` 等）全部受影响。
- **根因**：`paas.ts` 与 `main` 完全相同（来自主干 PaaS/GitOps 提交），修本分支即同时修好合并后结果。
- **要求**：把 `PAAS_BASE` 改为相对 `API_BASE` 的 `/paas`（使请求层拼出 `/api/v1/paas/...`）；不要改 `client.ts` 的通用前缀规则。
- **测试**：`frontend/tests/paasPanel.test.ts` 现在用 `vi.spyOn(paasApi, ...)` 直接 mock 了 API 函数，因此没拦住。请新增一个**不 mock `@/api/paas` 模块**的用例：mock `api.get/post/put`（或全局 `fetch`），分别调用 `getPaasOverview()`、`updatePaasConfig({...})`、`dispatchGiteaAction(...)` 等，断言最终路径为 `/paas/...`（即请求层拼完后是 `/api/v1/paas/...`），且任何路径都不含 `/api/v1/api/v1`。

### A-2（高）AAM 管理写接口权限过宽：普通 operator 可注册 OIDC 客户端并轮换签名密钥

- **位置**：`backend/aam_portal/router.py`：
  - `POST /clients`（550 行）、`PUT /clients/{client_id}`（589 行）、`PUT /rbac`（664 行）、`PUT /policies`（721 行）、`POST /keys/rotate`（771 行）、`POST /sessions/{session_id}/revoke`（822 行）、`POST /tokens/test-issue`（847 行）、`POST /tokens/revoke`（899 行）：当前均为 `require_role("operator")`；
  - `DELETE /clients/{client_id}`（621 行）：已经是 `require_role("admin")`。
- **现象（实测）**：用运维账号 `sre_ops`（全局角色 operator）调用 `POST /api/v1/aam/clients` → **201**，客户端被创建；`POST /api/v1/aam/keys/rotate` → **200**，RS256 签名密钥被轮换。与页面 RBAC 矩阵中 `sec_admin` 的职责（`aam:clients, aam:rbac, aam:keys, aam:sessions, aam:audit`）不符。
- **要求**：
  - 后端：上述 `/api/v1/aam/*` 写接口统一收紧为 `require_role("admin")`（与 `DELETE /clients/{client_id}` 一致）；只读 GET 保持 `get_current_user`；OIDC 协议端点（`/oauth/*`、`/.well-known/*`、`GET /oauth/userinfo`）不受影响。
  - 前端：`frontend/src/views/subsystems/AamPortalView.vue` 中非 admin 用户（`useAuthStore().isAdmin === false`，store 已有 `isAdmin`）进入时隐藏或禁用管理写入口（新建/编辑/轮换密钥/保存矩阵/保存策略/签发令牌/强制下线/轮换密钥），并展示只读提示；只读列表/审计仍可查看。
- **测试**：`tests/test_antigravity_subsystems.py`：
  - 新增 operator 负向用例：用 `_create_user_and_login(..., role="operator")`（或 `sre_ops`）调用每个写接口均返回 **403**，并校验数据未变化（客户端数、密钥 kid、矩阵、策略不变）；admin 调用仍 200/201；operator 的 GET 仍 200。
  - 检查现有用例：若有用 operator 身份调用 AAM 管理写接口的，改为 admin 并说明。
  - 前端测试：以 operator/非 admin 身份渲染 `AamPortalView`，断言管理写按钮不存在或禁用。

### A-3（中）AAM 页左侧“接入子系统”列表点击不跳转

- **位置**：`frontend/src/views/subsystems/AamPortalView.vue:97-105`（`sidebarItems`，id 即 `client_id`）与 `140-146`（`handleSelectSidebar`）。
- **现象**：在“安全总览”等页签点击左侧任意子系统条目（应用与研发交付中心 / 发布审核与合规中心 / 基础设施与运维中心 / 可观测性与协同中心），只有高亮变化，不跳转、无任何可见结果（仅当 `activeTab === 'apps'` 时才会带出该客户端编辑表单）。
- **要求**：点击条目按 `client_id` 用 `useRouter().push` 跳转到对应子系统路由：
  - `bank-dev-release-hub` → `/subsystems/dev-release`
  - `bank-release-audit` → `/subsystems/release-audit`
  - `bank-infra-ops` → `/subsystems/infra`
  - `bank-observability-collab` → `/subsystems/obs`
  在 `apps` 页签保持原行为（选中并 `startEditClient`）；未知 id 保持只选中不跳转。
- **测试**：`frontend/tests/bankSubsystems.spec.ts` 增加：mock `vue-router` 的 `useRouter`，点击侧栏条目后断言 `push` 收到对应路径（4 个 client_id 全覆盖）；在 `apps` 页签点击仍打开编辑表单。

### A-4（中）研发交付中心“分支与流水线”页签：触发运行后执行记录不刷新

- **位置**：`frontend/src/views/subsystems/DevReleaseHubSubsystemView.vue:214`（`<VisualPipelineBuilder :app-id="activeApp.id" />` 未监听任何事件）、`231-237`（“近期流水线执行记录”表，数据源 `pipelineRuns`）；`frontend/src/components/VisualPipelineBuilder.vue:441`（`handleTriggerRun`）与 `478`（`submitGateAction`）。
- **现象**：点击“一键触发运行”→“确认触发运行”后接口返回 201（`POST /api/v1/pipelines/{id}/runs`），但“近期流水线执行记录”表仍为空、页签角标 `分支与流水线 0` 不变；重新点选应用或刷新页面后才出现 `#1 … waiting_qa`。`VisualPipelineBuilder` 内部自己的 run 详情能正常显示步骤日志。
- **要求**：`VisualPipelineBuilder` 在触发运行成功、以及门禁动作（签核/审批/回滚/取消等）使运行状态变化成功后 `emit` 事件（如 `run-changed`）；`DevReleaseHubSubsystemView` 监听后重新拉取运行列表（`listPipelineRuns`）并刷新角标。
- **测试**：前端测试断言触发成功后 `listPipelineRuns` 被再次调用 / 执行记录行出现、角标更新。

### A-5（中）研发交付中心“应用档案”：GitOps 绑定字段没有编辑入口，空态提示指向不存在的位置

- **位置**：`frontend/src/components/PaasGitopsPanel.vue:264` 提示“暂无绑定 Gitea / Coolify / Traefik 的应用。请在「应用档案」中配置 `gitea_repo`、`coolify_app_uuid` 或 `traefik_domain`。”；但 `DevReleaseHubSubsystemView.vue:176-198` 的“应用台账参数”只读展示（193 行），没有编辑表单。后端与 API 客户端已具备能力：`frontend/src/api/bankPlatform.ts:519` `updateApp(appId, payload)`，`ApplicationUpdatePayload`（57-59 行）含 `gitea_repo`、`coolify_app_uuid`、`traefik_domain`；`backend/api/apps.py:73-75` `PUT /api/v1/apps/{id}` 已支持这三个字段。
- **要求**：在“应用档案”页签补充“编辑 GitOps 绑定”入口（表单三个字段：`gitea_repo`、`coolify_app_uuid`、`traefik_domain`，可留空），保存调用 `updateApp(activeApp.id, {...})`，成功后刷新应用数据并提示“GitOps 绑定已更新”，失败 `notify` 错误（403/422 原样提示）；同时修正 `PaasGitopsPanel.vue:264` 空态文案指向“应用档案 → 编辑 GitOps 绑定”。非 admin/无权限角色可隐藏入口（以 store 的 `isAdmin`/后端 403 为准）。
- **测试**：组件测试：打开编辑、填三个字段、保存 → 断言 `updateApp` 收到正确 payload、档案区刷新为新值；取消/失败路径不污染原值。

### A-6（低）镜像仓库晋级表“扫描状态”列显示成了环境值

- **位置**：`frontend/src/views/subsystems/DevReleaseHubSubsystemView.vue:272`（表头“扫描状态”），对应行单元格 `281` 行：`{{ img.promoted_from_env || 'dev' }}`。
- **现象**：该列显示 `dev` / `preprod` 等来源环境，与表头“扫描状态”不符；未晋级时还默认显示 `dev`。
- **要求**：二选一并补测试：若后端镜像数据没有扫描状态字段，把列名改为“来源环境”，单元格改为 `img.promoted_from_env || '—'`（不要默认 `'dev'`）；若后端有扫描字段则展示真实字段。不要改后端表结构。

### A-7（低）流水线运行记录“触发人”列与投产变更单“开发提交人”列为空

- **位置**：后端 `backend/services/visual_pipeline_service.py:1178` `serialize_pipeline_run` 返回的字段是 `submitted_by_username`（1222 行）；前端 `frontend/src/api/bankPlatform.ts:392` 的 `PipelineRunItem` 却定义为 `triggered_by: string`，`DevReleaseHubSubsystemView.vue:236`、`ReleaseAuditSubsystemView.vue:285`、`375` 渲染的都是 `run.triggered_by`（永远 `undefined`）。`VisualPipelineBuilder.vue:986` 已正确使用 `submitted_by_username || triggered_by`。
- **要求**：修正 `PipelineRunItem` 类型（加 `submitted_by_username?: string` 与 `submitted_by?: number | null`，`triggered_by` 标为可选兼容），三处模板改为显示 `run.submitted_by_username || run.triggered_by || '—'`（或统一 helper）。
- **测试**：更新/新增前端测试夹具使用 `submitted_by_username`，断言两处表格能显示提交人。

### A-8（回归确认，不在本分支改代码）AI 文档预审 BLOCK 仍显示“发布成功”并继续

- **现象**：模拟流水线运行到 `S2.1 AI 变更文档预审` 时步骤日志写 `结论=BLOCK`，但步骤状态为“发布成功”并继续到 `S2.2`。
- **说明**：该问题属于主干 `visual_pipeline_service.py` 旧逻辑，已在 `integration/rehearsal`（zcode 的 Z2/Z3 修复）中修正。本分支基于 main，**不要重复实现**以免与集成合并冲突；合并后回归确认，若仍存在再修。

## 二、附带清理（同一分支）

- **删除遗留文件**：工作区存在未跟踪文件 `tests/test_a4_endpoints.py`（2026-12-16 遗留，3 个用例引用的 `dev_owner` 等字段只存在于 integration 分支，在本分支全败，导致本分支 `pytest tests` 显示 4 failed）。请删除该文件，不要提交。
- **顺序依赖测试（可选）**：单独在本分支跑全量 `pytest tests -q` 时 `tests/test_paas_integration.py::test_paas_api_rbac_app_permission_and_audit` 会因前面测试把演示账号 `sre_ops` 置为禁用而失败（单跑 6/6 通过）。合并 dsh 分支后其 `tests/conftest.py` 的 `_preserve_demo_operator_state` 夹具会消除该问题；若希望本分支单独全绿，可把同款夹具加到本分支 `tests/conftest.py`（与 dsh 改动一致，合并时自动合并）。

## 三、验收门禁

- 后端：`E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m pytest tests -q` 全绿（删除遗留文件后 tracked 用例 493 个）。
- 前端：在 `frontend/` 下 `npm.cmd run type-check && npm.cmd test && npm.cmd run build` 全绿；构建产物无外部 CDN 引用。
- 每项修复（A-1～A-7）附对应回归测试；交付说明列出改动文件、测试名、门禁命令输出。
- 本分支不得修改 dsh 负责的文件（见文首范围）。
