# 六轮修复任务书 — dsh（D-60..D-65）

- 日期：2026-12-23
- 所属分支：`feat/standalone-dsh`；工作区：`E:\ops_control_center\worktrees\dsh`
- 起点：先 `git merge main`（main @ `d88c627`，含五轮交付与集成修复），确认 worktree 干净后开工
- 背景：2026-12-23 项目静态审查（功能可触发缺陷 / 前后端契约 / 构建产物 / 文档）确认的 6 项，分配 dsh。反重力侧对应任务书 `TASK_ANTIGRAVITY_ROUND6_FIXES.md`（A-50..A-56）。
- **合并顺序：先反重力、后 dsh**（D-63 的白名单清零依赖反重力 A-53 删除死 API helper）。

## 本轮明确不派发（避免范围漂移，双方都不要顺手做）

i18n、a11y 深化、通知摘要 digest、git tag/远端 push、生产部署/生产演示数据清理、LICENSE 文件、main 工作区 `frontend/dist` 的重建、根目录旧文件与旧 worktree 清理、本地 `.env` 文件的重新生成——均不在任何一方任务内（属编排侧动作）。

## 共享契约（与反重力任务书一字不差；需调整时在交付报告提出，不得单方改动）

### C1 应用权限撤销（dsh D-62 ↔ 反重力 A-50 / A-51）

- **审核方回收**（既有接口，不变）：`POST /api/v1/permissions/grants/{grant_id}/revoke`，请求体 `{"reason": "<非空，1..1000 字符>"}` → `200 {"revoked": true, "id", "revoked_by"}`。后端 `GrantRevokeBody.reason` 必填（`backend/api/permissions.py:232-233`），空体/空串返回 422。
- **本人自助撤销**（dsh D-62 新增）：`POST /api/v1/permissions/my/{perm_id}/revoke`，请求体可选 `{"reason": "..."}`（可空，≤500）→ `200 {"revoked": true, "id"}`。
  - 仅 `grant.user_id == 当前用户` 的本人授权可撤销；非本人或不存在统一 `404`（不泄露存在性）；已撤销（`is_active=false`）→ `409`；已过期但未撤销允许正常撤销（置 `is_active=false`）。
  - 写审计：module=`PERMISSION`，action=`self_revoke_permission`，detail 含 `grant_id` 与 reason（无则 `-`）。
  - 挂载于所有挂载 `permissions.router` 的宿主（AAM/dev/audit/obs，`infra_ops` 不挂）。
- 前端 helper：`revokePermissionGrant(grantId: number, payload: { reason: string })`（改签名）；新增 `revokeMyPermission(permId: number, payload?: { reason?: string })`；删除旧 `revokePermission`（`DELETE /permissions/{permId}` 后端不存在）。

### C2 自助修改密码（dsh D-61 ↔ 反重力 A-52）

- 新增统一端点（dsh D-61）：`POST /api/v1/auth/change-password`（`auth.router`，五宿主均已挂载），请求体 `{"old_password": "...", "new_password": "..."}` → `200 {"status": "ok"}`；错误原密码/新口令不合策略 → `400` + 中文 `detail`；成功写 `AUTH/CHANGE_PASSWORD` 审计并使该用户所有会话失效（复用 `users.me/change-password` 同一业务实现，不弱化策略）。
- 既有 `POST /api/v1/users/me/change-password` 保留不动（向后兼容与既有测试依赖）。
- 前端 `ChangePasswordModal.vue` 改调 `/auth/change-password`，请求/响应字段不变；强制改密（LoginView）流程不回退。

### C3 死 API helper 清理（dsh D-63 ↔ 反重力 A-53）

- 反重力删除这些 **生产零调用** 的 helper：`revokePermission`（`frontend/src/api/platform/apps.ts:287-289`）、`listMentionCandidates`（`frontend/src/api/platform/collab.ts:53-55`）、`rollbackWikiVersion`（`frontend/src/api/platform/wiki.ts:91-93`）、`uploadWikiAttachment`（`frontend/src/api/platform/wiki.ts:104-111`），以及整个零消费者的 `frontend/src/api/platform/wiki.ts`（11 个导出全仓 0 个 `*.vue` 调用；仅 `collab.ts:3` 以 `import type` 引用 `WikiPageItem`，删除前将该类型迁移到 `platform/common.ts` 或保留纯类型导出）。
- 同步更新 `frontend/tests/apiContract.spec.ts` 的 `BANK_PLATFORM_API_CONTRACT`（移除对应 key，保持“每个导出函数恰有一项”），并从 `frontend/src/api/bankPlatform.ts` barrel 移除 `platform/wiki` 的 `export *`。
- 反重力完成后，dsh D-63 删除 `tests/test_frontend_api_contract.py` 的全部 4 条 `GAP_WHITELIST`（`:1274-1335`）并断言白名单外零漂移。

## 任务卡（按优先级顺序执行）

### D-60（P0）前端 dist 新鲜度门禁（防旧构建产物上线）

**现状问题**：`frontend/dist` 是 gitignore 的本地构建产物，`deploy/local_subsystems.py:299-309` 只检查 `dist/<app>/index.html` **存在**（`--skip-dist-check` 仅跳过存在性）。实测当前 main 的 5 套 dist 构建于 **2026-12-20 21:19**，而 Round 5 前端提交在 **2026-12-21 09:22–09:32**（`156c84c`/`5abdfcd`/`13ac9a6`/`c76b320`）；dist 里搜不到 `AamSecretsTab`、`秘钥与证书台账`、`feishu`、`变更日历` 等字符串，任何人在当前 main 上起五进程都会拿到 Round 5 之前的旧 UI。`tests/test_static_delivery.py` 也只判存在与文件类型，抓不到“dist 早于源码”。

**目标**：
- [ ] 在 `deploy/local_subsystems.py` 的存在性检查之后增加新鲜度检查（纯函数便于单测）：收集共享源码的最新 mtime（至少 `frontend/src/**`、`frontend/apps/**`、`frontend/package.json`、`frontend/vite.config.ts`），与每套 `frontend/dist/<app>/index.html` 的 mtime 比较；只要 dist 落后于最新源码即判 stale，打印 `stale: <app> (dist <时间> < 源码 <时间> <最新文件>)` 并以退出码 2 终止，提示 `cd frontend && npm ci && npm run build`。
- [ ] 提供逃生开关 `--allow-stale-dist`（只警告不失败；`--skip-dist-check` 维持原意跳过全部检查）；`--help` 文案同步。
- [ ] 不误伤：刚构建完的新鲜 dist 必须通过；`frontend/src` 不存在的极端布局按“无法判定→警告不失败”处理。
- [ ] 回归测试（新增 `tests/test_local_subsystems_dist_freshness.py` 或并入 `tests/test_deploy_config.py`）：fresh 通过 / stale 失败并列出 app / `--allow-stale-dist` 放行 / 源码为空不失败（用 tmp_path + `os.utime` 构造 mtime）。
- [ ] 交付报告说明：在合并后 main 工作区需由编排先重建 dist 再跑本地冒烟（本任务不改 main 的 dist）。

**验收**：pytest 新增用例全绿；`python deploy/local_subsystems.py --help` 可见新开关；对当前 main 的旧 dist 实测返回 stale 报错。

---

### D-61（P0）五宿主统一自助改密端点 `POST /api/v1/auth/change-password`

**现状问题**：前端 `ChangePasswordModal.vue:44-48` 调用 `POST /api/v1/users/me/change-password`，而 `users.router` 仅在 AAM 宿主完整挂载（`backend/aam_portal/main.py:191`）；`release_audit_hub/main.py:97` 是 `readonly_router(users.router)`（仅 GET），dev-release / infra-ops / obs-collab 未挂 `users.router`。反重力 A-52 恢复“已登录改密”入口后，五套子系统壳都需要可用端点；而 `auth.router` 已挂载于全部五宿主（`aam_portal/main.py:189`、`dev_release_hub/main.py:84`、`release_audit_hub/main.py:75`、`infra_ops/main.py:73`、`obs_collab/main.py:101`）。

**目标**（契约 **C2**，不新增迁移）：
- [ ] 在 `backend/api/auth.py` 新增 `POST /change-password`（完整路径 `/api/v1/auth/change-password`），请求体复用既有 `PasswordChange`（`old_password`/`new_password`）；依赖 `get_current_user`。
- [ ] 与 `backend/api/users.py:219-267` 的 `change_own_password` 抽同一业务实现（放服务层或本地共用函数均可），保证行为逐项一致：原密码错误 → 400 `原密码错误` + `AUTH/CHANGE_PASSWORD_FAILED` 审计；新口令不合策略 → 400 `detail=error` + 失败审计；成功 → 修改口令、`AUTH/CHANGE_PASSWORD` 审计、`invalidate_user_sessions`、返回 `{"status": "ok"}`。`/users/me/change-password` 保持原有路径、响应与审计不变。
- [ ] 不新增迁移；不弱化口令策略/会话失效/审计（不得为了复用删减任何校验）。
- [ ] 回归测试（新增 `tests/test_auth_change_password.py`）：成功改密后旧口令不能登录、新口令可登录且旧会话失效；错误旧密码 400；弱口令/复用策略 400；未登录 401；五宿主 OpenAPI 均含 `/api/v1/auth/change-password`（可并入 `tests/test_subsystem_route_mounts.py` 的 case）；旧 `/api/v1/users/me/change-password` 既有测试（`test_d44_password_lifecycle.py`、`test_features.py`、`test_hardening.py` 等）零回归。

**验收**：pytest 全绿；五宿主 OpenAPI 均含该路径。

---

### D-62（P1）本人应用授权自助撤销端点 `POST /api/v1/permissions/my/{perm_id}/revoke`

**现状问题**：`backend/api/permissions.py` 现有路由只有 7 个（`:302` requests、`:388 mine`、`:412 pending`、`:443 review`、`:616 /my`、`:634 /apps/{app_id}/grants`、`:665 /grants/{grant_id}/revoke`），没有本人撤销。前端旧 `PermissionRequestModal.vue:135` 调的 `DELETE /permissions/{permId}` 并不存在（白名单 `tests/test_frontend_api_contract.py:1275-1287`）；且审核方回收接口 `assert_app_reviewer` 不允许普通成员撤销自己的授权（`permissions.py:677,682-687`）。反重力 A-51 会恢复「我的授权」自助撤销 UI，需要后端契约。

**目标**（契约 **C1**，不新增迁移）：
- [ ] `backend/api/permissions.py` 新增 `POST /my/{perm_id}/revoke`（router 前缀 `/permissions`，完整路径 `/api/v1/permissions/my/{perm_id}/revoke`），请求体可选 `{"reason": "..."}`（`reason` 缺省/空串视为 `-`，≤500；DTO 风格与文件内既有模型一致）。
- [ ] 权限语义：仅 `grant.user_id == current_user.id` 可撤销；不存在或非本人 → 404 `授权记录不存在`（不泄露他人记录存在性）；`is_active=false` → 409；过期但未撤销的授权允许撤销（与 active 一样置 `is_active=false`）。
- [ ] 成功写审计：module=`PERMISSION`、action=`self_revoke_permission`、target=`app:{code}/user:{username}`、detail 含 `grant_id=...`、reason（或 `-`）、`client_ip`、`app_id`；返回 `{"revoked": true, "id": perm.id}`。无需 reviewer 权限、不得顺带允许改他人授权。
- [ ] 路由声明顺序注意与既有 `/my`、`/apps/{app_id}/grants` 无冲突；不动既有 `POST /grants/{grant_id}/revoke` 的 reason 必填与 SoD 行为（`tests/test_app_ownership_hardening.py:212-235` 保持通过）。
- [ ] 回归测试（新增 `tests/test_permissions_self_revoke.py` 或并入 `test_apps_and_permissions.py`）：本人活跃授权撤销 200 且 `/permissions/my` 不再返回；他人 perm_id → 404；重复撤销 → 409；未登录 → 401；审计行存在且含 reason；过期未撤销授权可撤；`infra_ops` 宿主不要求挂（与现状一致），AAM 宿主路径存在。

**验收**：pytest 全绿；OpenAPI 含 `/api/v1/permissions/my/{perm_id}/revoke`。

---

### D-63（P1）前后端契约门禁白名单清零（依赖反重力 A-53 合并后）

**现状问题**：`tests/test_frontend_api_contract.py:1274-1335` 的 `GAP_WHITELIST` 还登记 4 条真实缺口（`/api/v1/permissions/{param}`、`/api/v1/collaborations/mention-candidates`、`/api/v1/wiki/attachments/upload`、`/api/v1/wiki/{param}/rollback/{param}`，均 `expires=2027-03-31`）。其中 3 条对应的前端 helper 是零调用死代码（契约 C3），第 1 条对应的 `revokePermission` 同样删除。

**目标**：
- [ ] **在反重力分支合入之后**（合并到 main 后先 `git merge main` 再执行）删除全部 4 条 `GAP_WHITELIST` 条目，保留空元组 `GAP_WHITELIST: tuple[GapEntry, ...] = ()` 与类型/校验函数，更新文件头注释（说明首轮白名单已清零）。
- [ ] 跑 `pytest tests/test_frontend_api_contract.py -q` 全绿；确认 `test_gap_whitelist_is_exactly_the_current_layer1_and_layer2_gap_set` 无 missing/stale；不修改 `DYNAMIC_CALL_REGISTRY` 两条合法登记（`client.ts` 的通用传输层）与 `MODULE_HOST_MAP` / `PREFIX_HOST_MAP`（除非新增路径需要）。
- [ ] 若因合并顺序暂时无法清零：在交付报告写明阻塞点，不得放宽校验逻辑或伪造条目。

**验收**：`tests/test_frontend_api_contract.py` 全绿，`GAP_WHITELIST` 为空。

---

### D-64（P1）文档与启动脚本陈旧陈述修正 + 防回归断言

**现状问题**（全是静态可核对的陈旧陈述）：
- `README.md:148` 仍写「`frontend/package.json` 的版本字段由主分支合并方同步；当前工作线不改 `frontend/**`」——实际 `frontend/package.json:3` 已是 `3.1.0`（`d88c627` 已同步）。
- `docs/RELEASING.md:6` 仍写「本轮交付时实测仍为 `3.0.0`，由编排在合并时同步」；`:18` 仍写「`npm run format:check` …… 在合并前 CI 中保留注释步骤」，而 `.github/workflows/ci.yml:119` 已实际执行 `npm run format:check`；`:30` 仍写「本轮在 `feat/standalone-dsh` 工作区交付，不 commit/push、不动 `main`」，与 main 已合并现状不符。
- `docs/OPERATIONS.md:468` 仍写 CI 的 bandit 命令带 `-x backend/aam_portal`（Round 5 A-44 已移除豁免，实际 `.github/workflows/ci.yml:38` 为 `bandit -q -r backend -ll -iii`；`tests/test_ci_contract.py:8-10` 的 `A44_BANDIT_CLEANUP_MERGED=True`）；同段 mypy 范围描述仍是旧口径。
- `docs/RELEASE_AUDIT.md:32,45` 的实测数字为 2026-12-16 v3.0.0 快照（`516 passed`、mypy `1 source file`、798 处 Column 告警），却无“历史快照”声明（对照 `SECURITY_HANDOFF.md:1` 的写法）。
- `start.sh:7,14` 与 `start.ps1:12` 仍提示 `OPS_DEMO_MODE=true`（该变量已废弃，权威变量是 `OPS_SEED_DEMO`，见 `backend/core/config.py:175` 与 `docs/RELEASING`/`SECURITY_HANDOFF.md:154,165`）。
- `docs/OPERATIONS.md:279` 在「升级到 v3.0.0 的兼容性与回退注意」中写前端版本 3.0.0——历史章节本身可读，但需补一句“当前版本 3.1.0 见 README/CHANGELOG”，避免被当成现状。

**目标**：
- [ ] 逐条修正以上文档/脚本表述，使其与当前代码事实一致（不要改写无关历史内容；`RELEASE_AUDIT.md` 加顶部 `> **历史快照（v3.0.0，2026-12-16）……**` 声明即可）。
- [ ] `start.sh` / `start.ps1` 提示改为 `OPS_SEED_DEMO`（本地演示业务数据种子，不再提 `OPS_DEMO_MODE`）。
- [ ] 在 `tests/test_docs_consistency.py` 增补最小防回归断言：`OPS_DEMO_MODE` 不得出现在 `start.sh`/`start.ps1`；`docs/OPERATIONS.md` 不得再出现 `-x backend/aam_portal`；`docs/RELEASING.md` 不得再出现「仍为 `3.0.0`」类旧句（按最终文案写稳定断言，避免脆性）。不破坏既有 banned/required 断言。
- [ ] `CHANGELOG.md` 顶部追加 Round 6 条目（合并后版本说明由编排定稿，不自行升版本号）。

**验收**：`pytest tests/test_docs_consistency.py tests/test_engineering_contract.py tests/test_ci_contract.py -q` 全绿。

---

### D-65（P2）废弃环境变量启动告警（防旧 `.env` 静默失效）

**现状问题**：本地工作区 `.env`（未入库）仍是旧模板，含已废弃的 `OPS_DEMO_MODE=false`、`OPS_SSH_HOST_KEY_POLICY=tofu`，没有 `OPS_SEED_DEMO`/`OPS_ENV` 等新变量。`config.py` 不读取旧键，启动时无任何提示，运维会误以为演示模式/主机密钥策略仍生效（`SECURITY_HANDOFF.md:154,165` 记录 `OPS_DEMO_MODE` 由 `OPS_SEED_DEMO` 替代、`OPS_SSH_HOST_KEY_POLICY`/`OPS_KNOWN_HOSTS_FILE` 已移除）。

**目标**：
- [ ] `backend/core/config.py` 增加废弃环境变量检测（仅检查 `os.environ` 存在与否，不读取/不打印值）：至少 `OPS_DEMO_MODE` → 提示改用 `OPS_SEED_DEMO`，`OPS_SSH_HOST_KEY_POLICY`/`OPS_KNOWN_HOSTS_FILE` → 提示已移除（主机指纹由资产表 + admin 确认）。
- [ ] 通过既有启动告警通道输出（`settings.insecure_defaults()` 或同风格独立方法；五宿主与旧单体的 lifespan 已循环打印 `[SECURITY] ...`，见 `backend/aam_portal/main.py:41-42` 等），每条只出现一次、文案明确“已忽略”。
- [ ] 回归测试（`tests/test_config_settings.py` 或新增）：`monkeypatch.setenv("OPS_DEMO_MODE","true")` 时告警包含 `OPS_DEMO_MODE` 与 `OPS_SEED_DEMO`；未设置时列表不变/不出现；不新增硬失败（只是告警，不阻断启动）；不泄露变量值。

**验收**：pytest 全绿；五宿主启动日志可见告警文案。

---

## 边界（不得修改对方负责的文件）

- 不得修改：`frontend/**`、`backend/aam_portal/**`、`docs/UI_DESIGN*.md`、`docs/FRONTEND_ROUTE_MAP.md`、`docs/ui-review/**`、`docs/screenshots/**`、`docs/designs/**`、`docs/handoff/**`、`docs/AAM_INTEGRATION.md`。
- 可写：`backend/**`（除 aam_portal）、`tests/**`（除 `tests/test_aam_*.py`）、`deploy/**`、`start.sh`、`start.ps1`、`docker-compose.yml`、`.env.example`、`requirements*.txt`、`pyproject.toml`、`.github/**`、`.gitea/**`、`README.md`、`CHANGELOG.md`、`SECURITY.md`、`docs/{ARCHITECTURE,OPERATIONS,RELEASE_AUDIT,RELEASING,SUBSYSTEMS_GATEWAY,DATA_MODEL}.md`。

## 回归确认（先查 main@d88c627，不得重复实现/回退）

- Round 5 已完成：D-50 备份、D-51 自监控、D-52 secrets 台账（`/api/v1/secrets` 已挂 AAM 宿主 `backend/aam_portal/main.py:76-77`）、D-53 ITSM 扩展、D-54 冻结模型、D-55 飞书/SMS、D-56 保留策略、D-57 文档版本 3.1.0、D-58 Gitea CD/单体剔除、D-59 前端契约门禁（4 条白名单）。本任务不得回退这些行为。
- 不得改动：AAM 登录/MFA/口令生命周期、双人复核、下载/WS 票据、审计哈希链、`permissions.py` 既有 7 个路由语义与 `tests/test_app_ownership_hardening.py` 断言、`tests/test_frontend_api_contract.py` 的扫描逻辑。
- 不新增数据库迁移（复用现有 `AppPermission`/`User` 字段；本轮不占用 v35；如确需新表先停止并向编排报告）。

## 交付与门禁

- 全部工作提交在 `feat/standalone-dsh`，**不 push、不动 main、不部署**；提交规范 `type(scope): 描述`，每张任务卡至少一个独立提交。
- 工具链：venv `E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe`；Node 置 PATH：`E:\ops_control_center\.tools\node\node-v22.23.5-win-x64`。
- 门禁（交付报告给**实测**数字，不沿用本文引用值）：
  1. `ruff check backend tests` 0 error；`mypy`（pyproject 32 模块清单）0 error；
  2. 先 `cd frontend && npm ci && npm run build`（5 dists，为静态交付测试与 D-60 新鲜度校验），再 `pytest tests -q -p no:cacheprovider`（含 `tests/test_frontend_api_contract.py` 与覆盖率口径 `--cov=backend --cov-branch --cov-fail-under=75`；Round 5 交付曾引用 1086 passed / 4 skipped / 81.65%，以本机实测为准）；
  3. 每项自带回归测试通过；D-60 的新鲜度检查用当前 main 旧 dist 做一次反例实测并贴输出；
  4. 交付总结逐项列出 D-60..D-65 证据（file:line）、新增/修改测试文件、需反重力联合确认的边界事项。
