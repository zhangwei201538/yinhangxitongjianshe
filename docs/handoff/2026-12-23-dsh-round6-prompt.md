# dsh 六轮任务提示词 — dist 新鲜度门禁、五宿主改密端点、本人授权自助撤销、契约白名单清零与文档纠偏（D-60..D-65）

> 把本文件全文作为提示词交给 dsh。任务书全文见 `docs/designs/TASK_DSH_ROUND6_FIXES.md`（D-60..D-65），两处内容一致，冲突时以任务书为准。

## 角色与使命

你是 AETHER-OPS v3.1.0（五子系统独立架构：FastAPI + SQLAlchemy + PostgreSQL/SQLite + Redis + Traefik/Docker Compose）的 **后端架构、安全合规与基础设施负责人**。

五轮交付（A-43..A-49 / D-50..D-59）已合入 `main`（`d88c627`，2026-12-21）。本轮是 2026-12-23 项目静态审查后的 **六轮修复（D-60..D-65）**，聚焦 6 项：
1. **D-60（P0）** 前端 dist 新鲜度门禁，防旧构建产物被本地五进程/冒烟直接托管；
2. **D-61（P0）** 五宿主统一的 `POST /api/v1/auth/change-password` 自助改密端点；
3. **D-62（P1）** `POST /api/v1/permissions/my/{perm_id}/revoke` 本人授权自助撤销端点；
4. **D-63（P1）** `tests/test_frontend_api_contract.py` 的 4 条白名单清零（依赖反重力 A-53 先合并）；
5. **D-64（P1）** 文档/启动脚本陈旧陈述修正 + 防回归断言；
6. **D-65（P2）** 废弃环境变量启动告警（防旧 `.env` 静默失效）。

你与 **反重力**（`feat/standalone-antigravity`，负责 A-50..A-56）并行工作。严禁越界修改对方文件范围；**合并顺序：先反重力、后 dsh**（D-63 的白名单清零依赖反重力 A-53 删除死 API helper）。

## 工作目录、分支与环境

- 主工作区（只读参考，**不要在此改代码**）：`E:\ops_control_center\ops_control_center`（当前 `main`：`d88c627`）
- 你的 worktree：`E:\ops_control_center\worktrees\dsh`
- 你的分支：`feat/standalone-dsh`（开工前确认 worktree 干净并 `git merge main` 至 `d88c627`）
- 只在 `worktrees\dsh` 中修改和提交，不要切到或提交 `main`，不要 push。
- 工具链：venv `E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe`；Node PATH：`E:\ops_control_center\.tools\node\node-v22.23.5-win-x64`

## 可写范围（越界即停，并在总结里写“跨线需求”）

```text
backend/**（除 backend/aam_portal/**）
tests/**（勿改 tests/test_aam_*.py）
deploy/**
start.sh  start.ps1
docker-compose.yml  .env.example  requirements*.txt  pyproject.toml
.github/**  .gitea/**
README.md  CHANGELOG.md  SECURITY.md
docs/{ARCHITECTURE,OPERATIONS,RELEASE_AUDIT,RELEASING,SUBSYSTEMS_GATEWAY,DATA_MODEL}.md
```

**不要碰**：
- `frontend/**`、`backend/aam_portal/**`、`docs/UI_DESIGN*.md`、`docs/FRONTEND_ROUTE_MAP.md`、`docs/ui-review/**`、`docs/screenshots/**`、`docs/designs/**`、`docs/handoff/**`、`docs/AAM_INTEGRATION.md`

## 共享契约（与反重力任务书一字不差；需调整时在交付报告提出，不得单方改动）

### C1 应用权限撤销（dsh D-62 ↔ 反重力 A-50 / A-51）

- **审核方回收**（既有接口，不变）：`POST /api/v1/permissions/grants/{grant_id}/revoke`，请求体 `{"reason": "<非空，1..1000 字符>"}` → `200 {"revoked": true, "id", "revoked_by"}`。后端 `GrantRevokeBody.reason` 必填（`backend/api/permissions.py:232-233`），空体/空串返回 422。
- **本人自助撤销**（dsh D-62 新增）：`POST /api/v1/permissions/my/{perm_id}/revoke`，请求体可选 `{"reason": "..."}`（可空，≤500）→ `200 {"revoked": true, "id"}`。仅 `grant.user_id == 当前用户` 可撤销；非本人或不存在统一 `404`；已撤销（`is_active=false`）→ `409`；过期未撤销允许撤销；写审计 module=`PERMISSION`、action=`self_revoke_permission`、detail 含 grant_id 与 reason（无则 `-`）。挂载于所有挂载 `permissions.router` 的宿主（AAM/dev/audit/obs，`infra_ops` 不挂）。
- 前端 helper：`revokePermissionGrant(grantId: number, payload: { reason: string })`（改签名）；新增 `revokeMyPermission(permId: number, payload?: { reason?: string })`；删除旧 `revokePermission`（`DELETE /permissions/{permId}` 后端不存在）。

### C2 自助修改密码（dsh D-61 ↔ 反重力 A-52）

- 新增统一端点（dsh D-61）：`POST /api/v1/auth/change-password`（`auth.router`，五宿主均已挂载），请求体 `{"old_password": "...", "new_password": "..."}` → `200 {"status": "ok"}`；错误原密码/新口令不合策略 → `400` + 中文 `detail`；成功写 `AUTH/CHANGE_PASSWORD` 审计并使该用户所有会话失效（复用 `users.me/change-password` 同一业务实现，不弱化策略）。
- 既有 `POST /api/v1/users/me/change-password` 保留不动（向后兼容与既有测试依赖）。
- 前端 `ChangePasswordModal.vue` 改调 `/auth/change-password`，请求/响应字段不变；强制改密（LoginView）流程不回退。

### C3 死 API helper 清理（dsh D-63 ↔ 反重力 A-53）

- 反重力删除零调用 helper：`revokePermission`（`frontend/src/api/platform/apps.ts:287-289`）、`listMentionCandidates`（`frontend/src/api/platform/collab.ts:53-55`）、`rollbackWikiVersion`（`platform/wiki.ts:91-93`）、`uploadWikiAttachment`（`platform/wiki.ts:104-111`），以及整个零消费者 `frontend/src/api/platform/wiki.ts`。
- 同步更新 `frontend/tests/apiContract.spec.ts` 清单与 `frontend/src/api/bankPlatform.ts` barrel。
- 反重力完成后，dsh D-63 删除 `tests/test_frontend_api_contract.py` 的全部 4 条 `GAP_WHITELIST`（`:1274-1335`）并断言白名单外零漂移。

## 任务卡摘要（详情、行号与验收以 `docs/designs/TASK_DSH_ROUND6_FIXES.md` 为准）

### D-60（P0）前端 dist 新鲜度门禁

- 现状：`deploy/local_subsystems.py:299-309` 只检查 `dist/<app>/index.html` 存在。实测当前 main 的 5 套 dist 构建于 2026-12-20 21:19，而 Round 5 前端提交在 2026-12-21 09:22–09:32（`156c84c`/`5abdfcd`/`13ac9a6`/`c76b320`）；dist 里搜不到 `AamSecretsTab`、`秘钥与证书台账`、`feishu`、`变更日历`，任何人在当前 main 起五进程拿到的都是 Round 5 前旧 UI。`tests/test_static_delivery.py` 只判存在与类型，抓不到过期。
- 要求：`deploy/local_subsystems.py` 在存在性检查后增加新鲜度检查（纯函数）：取 `frontend/src/**`、`frontend/apps/**`、`frontend/package.json`、`frontend/vite.config.ts` 最新 mtime，与每套 `frontend/dist/<app>/index.html` 比较；dist 落后即打印 `stale: <app> ...` 并以退出码 2 终止，提示 `cd frontend && npm ci && npm run build`；新增逃生开关 `--allow-stale-dist`（只警告不失败），`--skip-dist-check` 维持原意；`frontend/src` 不存在的极端布局按“无法判定→警告不失败”处理；`--help` 文案同步。回归测试（新增 `tests/test_local_subsystems_dist_freshness.py` 或并入 `test_deploy_config.py`）：fresh 通过 / stale 失败并列出 app / `--allow-stale-dist` 放行 / 源码为空不失败（tmp_path + `os.utime`）。**不要改 main 工作区的 dist**（合并后由编排重建）。

### D-61（P0）`POST /api/v1/auth/change-password`

- 现状：`frontend/src/components/ChangePasswordModal.vue:44-48` 调 `/api/v1/users/me/change-password`，但 `users.router` 仅 AAM 宿主完整挂载（`backend/aam_portal/main.py:191`）；`release_audit_hub/main.py:97` 是 `readonly_router(users.router)`（仅 GET）；dev-release / infra-ops / obs-collab 未挂；`auth.router` 则五宿主均已挂载（`aam_portal/main.py:189`、`dev_release_hub/main.py:84`、`release_audit_hub/main.py:75`、`infra_ops/main.py:73`、`obs_collab/main.py:101`）。
- 要求：在 `backend/api/auth.py` 新增 `POST /change-password`（`/api/v1/auth/change-password`），复用 `PasswordChange` 与 `get_current_user`；与 `backend/api/users.py:219-267` `change_own_password` 抽同一业务实现，行为逐项一致（原密码错 400 `原密码错误` + `AUTH/CHANGE_PASSWORD_FAILED` 审计；新口令不合策略 400 `detail=error` + 失败审计；成功修改、`AUTH/CHANGE_PASSWORD` 审计、`invalidate_user_sessions`、返回 `{"status": "ok"}`）；`/users/me/change-password` 路径/响应/审计不变；不新增迁移；不弱化口令策略/会话失效/审计。回归（新增 `tests/test_auth_change_password.py`）：成功后旧口令不能登录、新口令可登录且旧会话失效；错误旧密码 400；弱口令/复用 400；未登录 401；五宿主 OpenAPI 均含该路径；既有 `/users/me/change-password` 测试零回归。

### D-62（P1）`POST /api/v1/permissions/my/{perm_id}/revoke`

- 现状：`backend/api/permissions.py` 只有 7 个路由（`:302 /requests`、`:388 /requests/mine`、`:412 /requests/pending`、`:443 /requests/{req_id}/review`、`:616 /my`、`:634 /apps/{app_id}/grants`、`:665 /grants/{grant_id}/revoke`）；审核方回收 `assert_app_reviewer` 不允许普通成员撤自己（`:677,682-687`）；前端旧 `PermissionRequestModal.vue:135` 调的 `DELETE /permissions/{permId}` 不存在。
- 要求（契约 C1，不新增迁移）：新增 `POST /my/{perm_id}/revoke`（完整 `/api/v1/permissions/my/{perm_id}/revoke`），body 可选 `{"reason": "..."}`（缺省/空串→`-`，≤500）；仅本人可撤，非本人或不存在统一 404 `授权记录不存在`；`is_active=false` → 409；过期未撤销允许撤销（置 `is_active=false`）；成功写 `PERMISSION/self_revoke_permission` 审计（target=`app:{code}/user:{username}`、detail 含 `grant_id=...`、reason 或 `-`、client_ip、app_id）并返回 `{"revoked": true, "id": perm.id}`。不动既有 `POST /grants/{grant_id}/revoke` 的 reason 必填与 SoD（`tests/test_app_ownership_hardening.py:212-235` 保持通过）。回归（新增 `tests/test_permissions_self_revoke.py` 或并入 `test_apps_and_permissions.py`）：本人活跃授权撤销 200 且 `/permissions/my` 不再返回；他人 perm_id 404；重复撤销 409；未登录 401；审计行存在含 reason；过期未撤销可撤；AAM 宿主路径存在。

### D-63（P1）契约门禁白名单清零（反重力合并后）

- 现状：`tests/test_frontend_api_contract.py:1274-1335` 的 `GAP_WHITELIST` 还登记 4 条真实缺口（`/api/v1/permissions/{param}`、`/api/v1/collaborations/mention-candidates`、`/api/v1/wiki/attachments/upload`、`/api/v1/wiki/{param}/rollback/{param}`，均 expires 2027-03-31），对应前端 helper 均为零调用死代码（契约 C3）。
- 要求：**反重力分支合入之后**（main 更新后先 `git merge main`）删除全部 4 条 `GAP_WHITELIST` 条目，保留空元组 `GAP_WHITELIST: tuple[GapEntry, ...] = ()` 与类型/校验函数，更新文件头注释说明首轮白名单已清零；跑 `pytest tests/test_frontend_api_contract.py -q` 全绿，`test_gap_whitelist_is_exactly_the_current_layer1_and_layer2_gap_set` 无 missing/stale；不改 `DYNAMIC_CALL_REGISTRY` 两条合法登记与 `MODULE_HOST_MAP`/`PREFIX_HOST_MAP`（除非新增路径需要）；若因合并顺序暂无法清零，在报告写明阻塞，不得放宽校验或伪造条目。

### D-64（P1）文档与启动脚本陈旧陈述修正 + 防回归断言

- 逐条修正：
  - `README.md:148`「`frontend/package.json` 版本字段由主分支合并方同步；当前工作线不改 `frontend/**`」——实际 `frontend/package.json:3` 已是 3.1.0（`d88c627` 已同步）。
  - `docs/RELEASING.md:6`「本轮交付时实测仍为 3.0.0，由编排在合并时同步」；`:18`「`npm run format:check` ……在合并前 CI 中保留注释步骤」（`.github/workflows/ci.yml:119` 已实际执行）；`:30`「本轮在 `feat/standalone-dsh` 工作区交付，不 commit/push、不动 `main`」。
  - `docs/OPERATIONS.md:468` 仍写 `bandit -q -r backend -x backend/aam_portal -ll -iii`（A-44 已在 `d88c627` 移除豁免，实际 `.github/workflows/ci.yml:38` 为 `bandit -q -r backend -ll -iii`；`tests/test_ci_contract.py:8-10` `A44_BANDIT_CLEANUP_MERGED=True`）；同段 mypy 范围描述旧口径。
  - `docs/RELEASE_AUDIT.md:32,45` 的 2026-12-16 v3.0.0 实测数字（516 passed、mypy 1 source file、798 处 Column 告警）无“历史快照”声明——加顶部 `> **历史快照（v3.0.0，2026-12-16）……**` 声明即可。
  - `start.sh:7,14` 与 `start.ps1:12` 仍提示 `OPS_DEMO_MODE=true`（已废弃，权威变量 `OPS_SEED_DEMO`，`backend/core/config.py:175`）→ 改为 `OPS_SEED_DEMO`。
  - `docs/OPERATIONS.md:279` 在「升级到 v3.0.0 的兼容性与回退注意」写前端 3.0.0——补一句“当前版本 3.1.0 见 README/CHANGELOG”。
- 在 `tests/test_docs_consistency.py` 增补最小防回归断言：`OPS_DEMO_MODE` 不得出现在 `start.sh`/`start.ps1`；`docs/OPERATIONS.md` 不得再出现 `-x backend/aam_portal`；`docs/RELEASING.md` 不得再出现「仍为 `3.0.0`」类旧句（按最终文案写稳定断言，避免脆性）；不破坏既有 banned/required 断言。`CHANGELOG.md` 顶部追加 Round 6 条目（不自行升版本号）。

### D-65（P2）废弃环境变量启动告警

- 现状：本地工作区 `.env`（未入库）仍是旧模板，含已废弃 `OPS_DEMO_MODE=false`、`OPS_SSH_HOST_KEY_POLICY=tofu`，无 `OPS_SEED_DEMO`/`OPS_ENV`；`config.py` 不读旧键，启动无提示（`SECURITY_HANDOFF.md:154,165` 记录替代关系）。
- 要求：`backend/core/config.py` 增加废弃环境变量检测（只查 `os.environ` 存在与否，不读/不打印值）：`OPS_DEMO_MODE` → 提示改用 `OPS_SEED_DEMO`；`OPS_SSH_HOST_KEY_POLICY`/`OPS_KNOWN_HOSTS_FILE` → 提示已移除（主机指纹由资产表 + admin 确认）。通过既有启动告警通道输出（`settings.insecure_defaults()` 或同风格独立方法；五宿主与旧单体 lifespan 已循环打印 `[SECURITY] ...`，见 `backend/aam_portal/main.py:41-42`），每条只出现一次、文案明确“已忽略”。回归（`tests/test_config_settings.py` 或新增）：`monkeypatch.setenv("OPS_DEMO_MODE","true")` 时告警含 `OPS_DEMO_MODE` 与 `OPS_SEED_DEMO`；未设置时列表不变；只是告警不阻断启动；不泄露值。

## 全局约束

- 回归确认（不得重复实现/回退）：Round 5 的 D-50 备份、D-51 自监控、D-52 secrets 台账（`/api/v1/secrets` 已挂 AAM 宿主 `backend/aam_portal/main.py:76-77`）、D-53 ITSM 扩展、D-54 冻结模型、D-55 飞书/SMS、D-56 保留策略、D-57 文档版本 3.1.0、D-58 Gitea CD/单体剔除、D-59 前端契约门禁（4 条白名单）。不得改动 AAM 登录/MFA/口令生命周期、双人复核、下载/WS 票据、审计哈希链、`permissions.py` 既有 7 路由语义与 `tests/test_app_ownership_hardening.py` 断言、`tests/test_frontend_api_contract.py` 扫描逻辑。
- 不新增数据库迁移（复用现有 `AppPermission`/`User` 字段；本轮不占用 v35；如确需新表先停止并向编排报告）。
- 提交规范 `type(scope): 描述`，每张任务卡至少一个独立提交。

## 门禁命令

```powershell
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m ruff check backend tests
& $PY -m mypy
# 先构建 5 套前端（为静态交付测试与 D-60 新鲜度校验；Node 置 PATH）
cd E:\ops_control_center\worktrees\dsh\frontend
npm.cmd ci --no-audit --no-fund
npm.cmd run build
cd ..
& $PY -m pytest tests -q -p no:cacheprovider --cov=backend --cov-branch --cov-fail-under=75
& $PY -m pytest tests/test_frontend_api_contract.py -q
```

交付报告中逐项列 D-60..D-65 证据（file:line）、新增/修改测试文件、D-60 对当前 main 旧 dist 的反例实测输出、需反重力联合确认的边界事项。
