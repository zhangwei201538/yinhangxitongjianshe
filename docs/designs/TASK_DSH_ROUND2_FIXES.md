# 任务书：dsh 分支 —— 二轮联调缺口修复：路由挂载、指标聚合与接口契约加固（2026-12-19）

- **所属分支**：`feat/standalone-dsh`
- **工作区路径**：`E:\ops_control_center\worktrees\dsh`
- **基线**：`main` = `1a5b06d`（二轮 A-13..A-18 / D-20..D-26 已合入并已部署到生产）
- **开工前**：在 `worktrees\dsh` 先 `git merge main`（当前分支 HEAD `d379063` 是 `main` 的祖先，应可直接快进到 `1a5b06d`），再动代码；本分支与反重力分支并行，遇到同文件冲突优先保留 `main` 已合并版本，不重写反重力的实现。
- **数据安全**：只允许使用 `tests/conftest.py` 的临时 SQLite / `%TEMP%` 临时库；**不得**写 `data/ops_center.db` 或生产库；跑门禁前后记录真实库 mtime。
- **交付方式**：在本分支提交（commit），**不要 push、不要合并 main、不要操作生产**；完成后按“五、回传格式”回传。

---

## 一、背景与问题来源

2026-12-19 二轮合并演练与生产部署（`main@1a5b06d`）确认以下**尚未修复**的联调缺口：

1. `backend/itsm_hub/router.py` 与 `backend/qa_gate/router.py` 只挂载在旧单体 `backend/main.py:310-312` 与 `backend/infra_ops/main.py:71-73`，dev / audit / obs / aam 主机上相关接口全部 404，前端面板只能退回“契约示例/未采集”；
2. `/api/v1/metrics/executive` 与 `/api/v1/metrics/release-journey` 在后端没有任何实现，obs / dev / audit 大屏与时间线永远处于占位；
3. 前端 `api/itsm.ts` / `api/qaGate.ts` 与后端契约字段不一致（详见反重力任务书 A-20/A-21，反重力负责适配后端真实契约）；后端侧存在“未知字段被静默忽略、写入默认值”和“UAT 结论不校验取值、环境占用锁令牌在列表接口泄露”等问题；
4. 统一待办 `/api/v1/itsm/inbox` 没有双人复核（dual_control）待办，且前端 `unread_count/category` 等字段与后端不一致；
5. `.github/workflows/ci.yml:157` 仍以 `npm install --no-save --no-package-lock @playwright/test@^1.50.0` 临时安装 Playwright（反重力 A-23 会把它加入 `frontend/package.json` devDependencies）。

你与 **反重力** 并行：反重力负责 `frontend/**`、`backend/aam_portal/**` 与前端契约映射；**你负责全部后端挂载/聚合/契约加固与 CI**。两边共同遵守下面的“四、共享契约”。

---

## 二、本轮范围（D-27 → D-31）

### D-27【P0】把 ITSM / QA / Inbox 路由挂载到所有实际使用它们的子系统

**现象（2026-12-19 生产实测）**
- `backend/dev_release_hub/main.py:80-91` 只挂载 `auth/apps/permissions/variables/pipelines/paas/registries/packages/system` 与只读镜像 → dev 主机（8182/线上 `dev.*`）`/api/v1/qa/gates`、`/api/v1/qa/environments`、`/api/v1/itsm/inbox` 均 404。
- `backend/release_audit_hub/main.py:57-68` 同样未挂载 `itsm_hub` / `qa_gate` → audit 主机（8183/线上 `audit.*`）`/api/v1/itsm/*`、`/api/v1/qa/*` 均 404；`ReleaseAuditSubsystemView.vue:526-538` 的 `ChangeRequestPanel` / `MajorIncidentCard` / `QualityGatePanel` 全部退回示例态。
- `backend/obs_collab/main.py:99-112` 未挂载 `itsm_hub` → obs 主机（8185/线上 `obs.*`）`/api/v1/itsm/inbox` 404（`MyInboxDrawer` 在 5 个子系统外壳都渲染）。
- `backend/aam_portal/main.py:84-87` 同样缺 `/api/v1/itsm/inbox`（由反重力 A-19 在 AAM 入口挂载，**你不要改 `backend/aam_portal/**`**）。
- `backend/infra_ops/main.py:71-73` 与 `backend/main.py:310-312` 已挂载，保持不变。

**要求**
1. `backend/dev_release_hub/main.py`：导入并挂载 `itsm_router`、`qa_gate_router`（`prefix=settings.API_PREFIX`）。
2. `backend/release_audit_hub/main.py`：导入并挂载 `itsm_router`、`qa_gate_router`。
3. `backend/obs_collab/main.py`：导入并挂载 `itsm_router`（至少提供 `/itsm/inbox`；完整路由可接受）。
4. 检查新增路由与既有路由是否存在路径/方法冲突（`/qa`、`/itsm` 前缀当前未被占用）；保持相关模型/表已由 `init_db()`/`create_all` 创建。
5. 路由权限沿用 `itsm_hub/router.py` 与 `qa_gate/router.py` 内已有的 `get_current_user` / `require_admin` / `require_operator`，不要放宽。

**回归测试（新增 `tests/test_subsystem_route_mounts.py`，只覆盖你负责的 4 个 app：dev / audit / obs / infra + 单体）**
- 参数化断言每个 app 的 OpenAPI/`TestClient` 路由存在：
  - `dev`：`/api/v1/qa/gates`、`/api/v1/qa/environments`、`/api/v1/itsm/inbox` 匿名 401、登录 admin 后 200；
  - `audit`：`/api/v1/itsm/changes`、`/api/v1/itsm/incidents`、`/api/v1/itsm/inbox`、`/api/v1/qa/gates`、`/api/v1/qa/environments` 匿名 401、登录后 200；
  - `obs`：`/api/v1/itsm/inbox` 匿名 401、登录后 200；
  - `infra`：保持 `/itsm/inbox`、`/qa/gates` 可用。
- 测试用 `FastAPI` app 工厂与临时 DB 的方式参考 `tests/test_standalone_shared_api.py` / `tests/test_subsystem_metrics.py`；不要改动反重力将新增的 AAM 挂载测试文件。

---

### D-28【P0】实现 `/api/v1/metrics/executive` 与 `/api/v1/metrics/release-journey` 真实聚合接口

**现象**
- `frontend/src/api/metrics.ts:125-223` 调用 `/metrics/executive` 与 `/metrics/release-journey`；全仓 `backend/` 无任何实现（`grep` 为空），`ExecutiveMetricsPanel`（`ObservabilityCollabView.vue:2340`）与 `ReleaseJourneyTimeline`（`DevReleaseHubSubsystemView.vue:526`、`ReleaseAuditSubsystemView.vue:538`、`ObservabilityCollabView.vue:2342`）只能显示未接入占位。
- 前端兜底还调用了 `/infra/overview`、`/aam/audit/verify`、`/audit/verify`、`/release/freeze/status`，这些路径在同主机不存在或路径写错（真实路径为 `/release-audit/freeze-windows/current`，返回 `{frozen, window}`）——前端兜底由反重力 A-22 清理，后端负责提供真实聚合接口。

**要求**
1. 新增路由模块（建议 `backend/api/metrics.py`，`APIRouter(prefix="/metrics")`；或 `backend/metrics_hub/router.py`，保持文件边界内），并挂载到：
   - `backend/dev_release_hub/main.py`、`backend/release_audit_hub/main.py`、`backend/obs_collab/main.py`、`backend/infra_ops/main.py`、`backend/main.py`；
   - 挂载路径统一为 `prefix=settings.API_PREFIX`。
2. `GET /api/v1/metrics/executive`（鉴权 `get_current_user`，匿名 401），响应**严格匹配**反重力 `ExecutiveMetricsResponse`（见“四、共享契约”）：
   - `dora.deploy_frequency_per_week`：近 7 天内 `ReleaseBatchDeployment.environment == "production"` 且 `status == "success"` 的条数（次/周）；若近 28 天窗口内没有任何 production 部署记录则返回 `null`（无数据不是 0 次）。
   - `dora.lead_time_hours`：对能按 `application` + `release_date` 关联到 `ReleaseProductionApproval.created_at` 与 `ReleaseBatchDeployment.finished_at` 的生产部署，取 `finished_at - approval.created_at` 的中位数小时数（保留 2 位小数）；没有可关联记录返回 `null`。
   - `dora.change_failure_rate_pct`：窗口内已结束（`status != "running"`）生产部署中非 `success` 占比 ×100（保留 2 位小数）；无已结束记录返回 `null`。
   - `dora.mttr_minutes`：近 28 天内 `ObsIncident` 与 `MajorIncidentReport` 中 `severity in ("P1","P2")` 且 `resolved_at` 非空的记录，取 `(resolved_at - detected_at/created_at)` 的中位数分钟数（保留 2 位小数）；无记录返回 `null`。
   - `dora.trend`：最近 4 个自然周（每周一个 bucket）的 `{period, deploy_frequency, lead_time_hours, change_failure_rate, mttr_minutes}`，公式同上；无任何数据时返回 `[]`。
   - `dora.status`：`"live"` 当且仅当四个 DORA 主指标全部非 `null`，否则 `"unconfigured"`（不得用 0 伪造缺失值）。
   - `tier_sla`：固定返回 A/B/C 三行（`label` 分别“核心系统（A 类）/重要系统（B 类）/一般系统（C 类）”，`target_sla_pct` 99.99/99.9/99.5）；当前 schema 无可用可用率数据源时 `actual_sla_pct = null`、`error_budget_used_pct = null`、`status = "unconfigured"`。
   - `compliance`：
     - `unconfirmed_ssh_hosts`：`ServerAsset` 中 `auth_type in ("password", "key")` 且 `ssh_host_key_fingerprint` 为空字符串/NULL 的主机数（整型；没有此类资产则为 0）；
     - `overdue_password_users`：`AamPasswordPolicyState` 关联活跃 `User`（`is_active == True`），`must_change_password == True` 或 `now - password_changed_at > AamPolicyConfig.password_rotation_days`（默认 90 天）的账号数；无状态记录按 0 计；
     - `freeze_window_active` / `freeze_window_name`：当前时刻生效的 `ChangeFreezeWindow`（`enabled=True`，`starts_at <= now < ends_at`，参考 `backend/release_audit/freeze.py::find_active_freeze_window`），无生效窗口时为 `false` / `""`；为兼容旧窗口可同时检查启用的 `ChangeWindow`（见 `itsm_hub/router.py::_is_frozen` 语义），但名称取 `ChangeFreezeWindow.name`；
     - `aam_audit_chain_ok`：`backend.aam_portal.service.verify_aam_audit_chain(db)["ok"]`；
     - `business_audit_chain_ok`：`backend.services.audit_service.verify_audit_chain(db)["ok"]`；
     - `updated_at`：`utc_iso_z(now)`。
   - `source`：`"live"` 仅当 `dora.status == "live"` 且 `compliance` 所有字段非空、且 `tier_sla` 存在实际值；`"partial"` 当至少一个字段非空；否则 `"unconfigured"`。`message` 为中文说明（哪些字段未采集）。
   - 所有时间比较用 `backend.core.time_utils.utc_now()`（naive UTC）与 `utc_iso_z`，不得直接 `datetime.now()`。
3. `GET /api/v1/metrics/release-journey?app_code=`（鉴权 `get_current_user`，匿名 401），响应 `{ "items": [ReleaseJourneyItem...] }`：
   - 从真实表按 `(app_code, version_ref)` 汇总（候选版本来自 `PipelineRun.version_ref`、`TestGateRecord.version`，取最新 20 个；`app_code` 参数同时匹配 `Application.code` 或 `Application.name`，不区分大小写，忽略空值）；
   - 每个 item 固定 6 个 stage，顺序与 `key` 固定为：`cr`(变更单 CR)、`build`(镜像构建)、`qa_uat`(QA / UAT 门禁)、`audit`(合规审核)、`canary`(灰度发布)、`prod_verify`(生产指标验证)；
   - 各阶段数据来源（无记录时 `status="unconfigured"`、`ref="—"`、`timestamp=null`、`summary` 说明未采集，**不得伪造**）：
     - `cr`：匹配 `ChangeRequest.application == app_code` 且 `title`/`description` 包含 `version_ref` 的最新记录；`draft`→pending、`pending_cab`→in_progress、`approved/executing/pvt_pending/closed`→passed、`rejected/rolled_back`→blocked；`ref=change_no`、`owner=applicant`；
     - `build`：最新 `PipelineRun`（按 `Application.code == app_code` 且 `version_ref` 匹配）；`succeeded`→passed、`failed`→blocked、`running/waiting_qa/waiting_approval`→in_progress；`ref` 取 `ImageRecord`/digest 或 `RUN-{id}`，`owner` 取 `submitted_by` 用户名，`timestamp` 取运行更新时间；
     - `qa_uat`：最新 `TestGateRecord`（`application`/`version` 匹配）调用 `evaluate_quality_gate(db, application=..., version=...)`；`status=="passed"`→passed、`"failed"`→blocked、`"unconfigured"`→unconfigured；`ref=f"GATE-{id}"`、`owner=created_by`、`summary` 来自 `failed_checks/unconfigured_checks`；
     - `audit`：最新 `ReleaseProductionApproval`（`application == app_code` 且 `title` 包含 `version_ref`，或同一应用 `release_date` 匹配 `TestGateRecord` 所在版本无直接关联时取该应用最新记录）；`approved`→passed、`rejected`→blocked、`pending`→in_progress；
     - `canary`：最新 `ReleaseBatchDeployment`（`application == app_code`）；`success`→passed、`running`→in_progress、其它→blocked；
     - `prod_verify`：匹配 `ChangeRequest.application == app_code` 且包含 `version_ref` 的 PVT 字段；`pvt_result=="passed"`→passed、`"failed"/"rolled_back"`→blocked、`status=="pvt_pending"` 或 `pvt_result==""`→pending；
   - `overall_status`：任一 `blocked` → `blocked`；否则任一 `in_progress` → `in_progress`；全部 `passed` → `passed`；否则 `unconfigured`/`pending`（不得把 `unconfigured` 当 `passed`）。
4. 更新 `tests/test_openapi_contract_drift.py`（或本分支新测试）把这两个路径纳入 OpenAPI 断言。
5. 性能：查询必须带 `limit`/窗口过滤，禁止全表无界加载（审计链校验除外，保持现有 keyset/流式实现）。

**回归测试（新增 `tests/test_metrics_aggregation.py`）**
- 空库（仅迁移后的临时库）：`/metrics/executive` 返回 200，`dora` 四项为 `null`、`trend=[]`、`source != "live"`；`/metrics/release-journey` 返回 `{"items": []}`；匿名 401；
- 种子数据验证：
  - 插入 2 条生产部署（1 success、1 failed）与审批记录 → 校验部署频率、失败率数值与 `source`；
  - 插入 P1 已解决故障 1 条 → 校验 MTTR 数值；
  - 插入 1 台无指纹 SSH 资产、1 个超期改密账号、1 个当前生效封板窗口 → 校验 `compliance` 字段与 `freeze_window_name`；
  - 篡改业务审计链一行 → `business_audit_chain_ok == False`（或隔离到独立用例）；
  - 构造 1 个应用 + `PipelineRun`/`TestGateRecord`/`ChangeRequest` → `release-journey` 返回 6 阶段且状态映射正确，`app_code` 过滤生效；
- 挂载验证纳入 D-27 的 `tests/test_subsystem_route_mounts.py`（dev/audit/obs/infra 上 `/api/v1/metrics/executive` 匿名 401 / 登录 200）。

---

### D-29【P1】统一待办 `/api/v1/itsm/inbox` 补充双人复核待办并保持字段向后兼容

**现象**
- `backend/itsm_hub/router.py:967-1120` 的 `unified_inbox` 只产出 `change_approval/permission_request/release_approval/alert/incident`，没有 `dual_control` 类型；前端 `MyInboxDrawer.vue` 有“待我复核”页签但永远为 0。
- 后端响应 `{generated_at,user,counts,items}` 中的 item 字段为 `type/source/entity_id/title/description/priority/status/created_at/link/actions`；前端旧代码期望 `unread_count/category/subsystem/target_path` 等（反重力 A-22 负责适配后端契约，你不要改成旧字段）。

**要求**
1. 在 `unified_inbox` 中查询 `AamDualControlChallenge`（只读引用 `backend.aam_portal.models.AamDualControlChallenge`，**不要修改 `backend/aam_portal/**`**）：`status == "pending"`、`expires_at > now`、且 `requester != user.username`（admin 看到全部，operator 也可看到待复核项）；每个 challenge 输出一条：
   ```json
   {
     "id": "dual-control:<challenge_id>",
     "type": "dual_control",
     "source": "release-audit",
     "entity_id": "<challenge_id>",
     "title": "双人复核：<action>",
     "description": "<resource_id> · 申请人 <requester> · <reason 截断>",
     "priority": "P2",
     "status": "pending",
     "created_at": "<utc_iso_z>",
     "link": "/release-audit?tab=itsm&cr=<change_request_id or resource_id>",
     "actions": ["review"]
   }
   ```
   `counts` 增加 `"dual_control"` 键并计入 `total`（保留现有 `changes/permissions/releases/alerts/incidents/total` 键）。
2. 现有 item 字段不得删除或改名（反重力按现有字段映射）；只允许新增。
3. 若 `AamDualControlChallenge` 表不存在（旧库）不得让 `/itsm/inbox` 500：捕获 `OperationalError`/`ProgrammingError` 并降级为 0 条或明确 warn（测试覆盖）。

**回归测试（扩展 `tests/test_itsm_change_incident.py` 或新增 `tests/test_inbox_dual_control.py`）**
- 插入 1 条 pending、未过期的 challenge（requester=admin，另一用户 reviewer）→ reviewer 的 inbox 含 `type=dual_control` 且 `counts.dual_control == 1`、`link` 正确；admin 看不到自己发起的待复核项；
- 已过期/已消费的 challenge 不出现；
- 原有 `change_approval` 等项仍存在、字段不变。

---

### D-30【P1】ITSM / QA 请求契约加固：禁止静默忽略未知字段、校验 UAT 结论、列表不泄露环境锁令牌

**现象**
- `backend/itsm_hub/router.py:280-357` 的 `ChangeCreate/ChangeUpdate/DecisionIn/PvtIn/IncidentCreate/IncidentUpdate` 与 `backend/qa_gate/router.py:86-132` 的 `GateCreate/UatCreate/ReserveIn/ReleaseIn` 都是默认 Pydantic `extra="ignore"`；2026-12-19 实测前端旧字段（`cr_number/app_code/change_level/impact_summary/planned_window_start/...`）提交 `POST /api/v1/itsm/changes` 返回 201，但实际落库 `change_type=standard, system_tier=B, application='', impact_scope='', planned_start=None`，会**静默绕过**双人审批与回退方案校验。
- `UatCreate.conclusion`（`qa_gate/router.py:117,308`）只做 `max_length=24`，任意字符串都能落库；`evaluate_quality_gate` 只在结论属于 `{passed,pass,approved,accepted}` 时视为通过，其余落成 failed，但提交端不校验，易产生无效签字单。
- `backend/qa_gate/gate.py::serialize_reservation` 把 `lock_token` 返回给所有调用方；`GET /api/v1/qa/environments` 任何登录用户都能拿到他人占用锁的 `lock_token`。

**要求**
1. 为上述所有 ITSM / QA 请求模型统一设置 Pydantic v2 `model_config = ConfigDict(extra="forbid")`（可定义共享 `BaseModel` 子类）；未知字段返回 422（保留 FastAPI 默认 `detail` 列表结构）。同步检查 `PvtIn.result` 已校验 `passed/failed`（现有）。
2. `UatCreate.conclusion` 校验取值：仅接受 `passed/approved/pass/accepted` 或 `failed/rejected/fail/declined`（忽略大小写/首尾空白），存储时规范化为 `passed` 或 `rejected`；其它值返回 422/400。更新 `tests/test_qa_gate.py` 与直接构造 `UatSignoff` 的测试（签名依赖 conclusion 字段，保持 `verify_uat_signature` 仍能验证新行；历史 `approved` 行也仍能校验）。
3. 环境占用锁令牌收敛：`serialize_reservation(row, include_token: bool = False)`；`POST /qa/environments/reserve` 成功响应（201 与复用 200）保留 `lock_token`；`GET /qa/environments`、`POST /qa/environments/{id}/release` 响应**不返回** `lock_token`。同步更新 `tests/test_qa_gate.py` 中依赖列表字段的断言，并新增断言：列表响应不含 `lock_token`、reserve 响应含。
4. 更新既有测试中带有多余字段的 payload（例如 `tests/test_itsm_change_incident.py:51` 的 `"applicant": "ignored-from-token"` 需删除），并新增用例断言旧前端字段名提交返回 422、不再静默 201。
5. 检查 `tests/test_openapi_contract_drift.py`、`tests/test_itsm_change_incident.py`、`tests/test_qa_gate.py` 全部通过。

**回归测试（新增/扩展）**
- `POST /api/v1/itsm/changes` 带未知字段 `{"cr_number": "CR-1", "app_code": "CBS", "change_level": "major"}` → 422；
- `POST /api/v1/qa/uat-signoffs` 未知字段或非法 `conclusion` → 422；合法 `approved` → 201 且响应 `conclusion == "passed"`；
- `GET /api/v1/qa/environments` 不返回 `lock_token`，reserve 响应返回。

---

### D-31【P2】CI 清理 Playwright 临时安装步骤并对齐依赖契约测试

**现象**
- `.github/workflows/ci.yml:157` 仍有 `npm install --no-save --no-package-lock @playwright/test@^1.50.0`；反重力 A-23 会把 `@playwright/test` 正式加入 `frontend/package.json` devDependencies 并更新 lockfile。依赖两个分支都合入后，CI 应统一由 `npm ci` 安装。

**要求**
1. `.github/workflows/ci.yml` 的 `e2e-smoke` job：删除 `npm install --no-save --no-package-lock @playwright/test@^1.50.0` 这一行，保留 `npx playwright install --with-deps chromium` 与 `npm run test:e2e`；确保该 job 在构建前端时已执行 `npm ci`（现有 Build the five standalone frontends 步骤已有）。
2. 扩展 `tests/test_ci_contract.py`：
   - 断言 `.github/workflows/ci.yml` 不再包含 `--no-save` 与 `@playwright/test@`；
   - 断言 `frontend/package.json` 的 `devDependencies` 含 `@playwright/test`（此断言依赖 A-23 合入；在 merge rehearsal 上生效；若单分支运行需在回传中注明，不得删掉断言）；
   - 保留既有 `npm ci` / `npm run test:e2e` 断言。
3. 不修改 `frontend/package.json` / `frontend/package-lock.json`（归反重力）。

**回归测试**
- `pytest tests/test_ci_contract.py -q` 在合入 A-23 后的树通过；单分支上仅 `@playwright/test` 依赖断言按预期失败，回传中说明。

---

## 三、文件边界

- **允许修改**：`backend/itsm_hub/**`、`backend/qa_gate/**`、`backend/api/**`（新增 metrics 路由）、`backend/dev_release_hub/main.py`、`backend/release_audit_hub/main.py`、`backend/obs_collab/main.py`、`backend/infra_ops/main.py`、`backend/main.py`、`backend/services/**`（如需要共享辅助函数）、`.github/workflows/ci.yml`、`tests/**` 下本分支新增/扩展测试、本任务书。
- **禁止修改**：`backend/aam_portal/**`（归反重力；A-19 在那里挂载 itsm 路由）、`backend/core/spa_static.py`、`frontend/**`、`docs/handoff/**`、`deploy/prod/**`（除非确有生产渲染参数遗漏，先回传说明）。
- 不得新增数据库迁移（本轮不涉及表结构变更；`AamDualControlChallenge` 等已有表由现有迁移/create_all 管理）。

---

## 四、共享契约（反重力 A-20/A-21/A-22 按此适配，你以此实现）

### 1) ITSM（后端为唯一事实来源）
- 信封：列表 `{"items":[...],"total":N}`；单条/写操作 `{"item":{...}}`。
- Change 字段：`id, change_no, title, description, change_type(standard|major|emergency), application_id, application, system_tier(A|B|C), system_classification, impact_scope, rollback_plan, planned_start, planned_end, status(draft|pending_cab|approved|executing|pvt_pending|closed|rolled_back|rejected), applicant, cab_approvers[], dual_approval_required, required_approvals, emergency_exemption_no, emergency_exemption_note, pvt_result, pvt_summary, pvt_verified_by, pvt_verified_at, submitted_at, closed_at, created_at, updated_at, approvals[{id,change_id,approver,level,decision,comment,aam_verified,decided_at,created_at}]`。
- 流程端点：`POST /itsm/changes` → `PUT /itsm/changes/{id}` → `POST /itsm/changes/{id}/submit` → `POST /itsm/changes/{id}/approve`(`{comment, approval_token?}`) 或 `POST /itsm/changes/{id}/reject`(`{comment}`) → `POST /itsm/changes/{id}/execute` → `POST /itsm/changes/{id}/start-pvt` → `POST /itsm/changes/{id}/pvt`(`{result: passed|failed, summary, approval_token?}`)；失败/回退用 `POST /itsm/changes/{id}/rollback`(`{reason}`)。**不存在 `/pvt-close`；`/approve` 不接收 `decision`。**
- Incident 字段：`id, incident_no, title, severity, application, summary, impact_scope, regulatory_report, root_cause, rca, action_items[{id:int,title,owner,due_date,status:open|in_progress|closed}], action_item_total, action_item_closed, action_items_open, status(open|investigating|reported|correcting|closed), detected_at, resolved_at, reported_at, closed_at, created_by, closed_by, created_at, updated_at`。
- Inbox：`{generated_at, user, counts:{changes,permissions,releases,alerts,incidents,dual_control,total}, items:[{id,type,source,entity_id,approval_id?,title,description,priority,status,created_at,link,actions}]}`。

### 2) QA
- Gate 字段：`id, application, version, image_digest, test_plan, automation_pass_rate, coverage, sast_status, sast_summary, sca_status, sca_summary, image_scan_status, image_scan_summary, sbom_attachment, sbom_digest, signature_status, created_by, created_at, updated_at`；扫描状态枚举 `passed|failed|warning|unconfigured`；`signature_status` 原样返回（通过值如 `signed/passed/verified/valid`）。
- `GET /qa/gates?application=&version=&limit=`；`GET /qa/gates/evaluate?application=&version=&image_digest=&mode=` → `{"result":{application,classification,required,mode,status,allowed,gate,checks,warnings,failed_checks,unconfigured_checks}}`。
- UAT 字段：`id, test_gate_id, application, version, image_digest, business_owner, qa_owner, conclusion, opinion, signed_at, created_by, signature_hash, signature_algorithm`；`POST /qa/uat-signoffs` 请求 `{test_gate_id?, application, version, image_digest?, business_owner, qa_owner, conclusion, opinion}`；`GET /qa/uat-signoffs?application=&version=` 列表项额外含 `valid`。
- 环境占用字段：`id, environment, application, baseline_version, image_digest, purpose, owner, status(active|expired|released), acquired_at, expires_at, released_at, force_released`；`lock_token` 仅 reserve 响应返回，列表/释放响应不返回。`GET /qa/environments?environment=&status=`。

### 3) Metrics
- `GET /api/v1/metrics/executive` → 见 D-28 与 `frontend/src/api/metrics.ts` 的 `ExecutiveMetricsResponse`。
- `GET /api/v1/metrics/release-journey?app_code=` → `{"items":[{version_ref, app_code, overall_status, stages:[{key,label,status,owner,ref,timestamp,summary}]}]}`，stage 固定 6 个，状态枚举 `passed|in_progress|blocked|pending|unconfigured`。

---

## 五、门禁与回传格式

```bash
cd E:\ops_control_center\worktrees\dsh
git merge main
E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider --cov=backend --cov-branch --cov-fail-under=75
E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe -m ruff check backend tests
E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe -m mypy
```

验收基线（`main@1a5b06d`）：后端 **836 passed, 2 skipped, 79.29% branch coverage**，ruff/mypy 全绿。本轮要求：全量 pytest 不低于 836 passed（新增测试计入，0 failed；PG/Redis 2 skipped 可保留）、branch coverage ≥ 75%、ruff 0 错误、mypy 通过；真实库 `data/ops_center.db` mtime 前后不变。

每项 `D-27..D-31` 回传：实现 `文件:行`、新增/修改测试名、门禁实测数字、与反重力的协同接口说明、遗留风险。最后附：
- `git log --oneline main..HEAD`
- `data/ops_center.db` mtime 前后对照
- 未完成项与原因（不得静默跳过）

**不要 push、不要合并 main、不要操作生产。**
