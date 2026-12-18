# 任务书：dsh 分支 —— 安全闭环与工程门禁加固（2026-12-18）

- **所属分支**：`feat/standalone-dsh`
- **工作区路径**：`E:\ops_control_center\worktrees\dsh`
- **基线**：`main` = `cb56ed9`（当前 dsh 分支落后 main 6 个提交、领先 0 个提交）
- **开工前**：先 `git merge main` 到本分支，解决冲突后再动代码；如果合并出现与反重力分支同文件的冲突，优先保留 main 已合并版本，不重写他人实现。
- **数据安全**：只允许使用 `tests/conftest.py` 的临时 SQLite / `%TEMP%` 下的临时库；**不得**对 `E:\ops_control_center\ops_control_center\data\ops_center.db` 或生产库执行任何写操作。跑门禁前后记录该文件 mtime。
- **交付方式**：在本分支提交（commit），**不要 push、不要合并到 main**；完成后回传每项的实现位置、测试名与门禁实测数字。

---

## 一、本轮范围（dsh 负责，按顺序建议 D-1 → D-12）

### D-1【P1】依赖方 SSO 会话闭环：id_token 校验 + AAM 会话绑定 + 单点退出/强制下线生效

**现象**
- AAM 控制台“强制下线”和 AAM 登出对 dev/audit/infra/obs 四个业务系统无感；一处登出后，其他系统仍能用 7 天 refresh cookie 续期。
- 依赖方拿到 AAM 返回的令牌后只调用 userinfo，`id_token` 被完全忽略；`nonce` 生成了但从未校验。

**根因**
- `backend/services/aam_service.py:193-243` `exchange_code` 丢弃 `id_token`，只取 `access_token` + userinfo。
- `backend/core/token_service.py:35-50` refresh 记录只有 `sub/pv/tv/exp/sid`，`sid` 是**业务系统本地**会话 id，没有 AAM 会话 id。
- `backend/api/auth.py:278-343` 回调创建本地会话时没有把 AAM 会话绑定进来；`/auth/logout` 只撤本地会话（`backend/api/auth.py:371-393`）。
- AAM `/oauth/logout`（`backend/aam_portal/router.py:387-402`）只结束 `aam_sso` 与 `AamSession`，没有任何业务系统会检查它。

**要求**
1. 在 `aam_service.exchange_code` 中同时返回 `id_token`；新增 `_verify_id_token(claims, state_record, metadata)`：
   - 用 RS256 验签（JWKS 地址：优先 `OPS_AAM_JWKS_URL`，否则从 `OPS_AAM_ISSUER + /.well-known/openid-configuration` 的 `jwks_uri` 获取；JWKS 结果按进程内短缓存，失败时按错误码拒绝，**不允许**“验不了就放行”）；
   - 校验 `iss` 与配置一致、`aud` 含 `OPS_AAM_CLIENT_ID`、`exp` 未过期、`nonce` 等于 state 记录里的 nonce；
   - 从已验签的令牌中取 `sid`；AAM 的 access_token 也是同一 Claims 的 RS256 JWT，若 `id_token` 缺失则对 access_token 做同样的验签与取 `sid`，两者都没有 `sid` 时按 `aam_claims_invalid` 拒绝。
2. 新增配置（`backend/core/config.py`）：`OPS_AAM_JWKS_URL`（默认空）；`OPS_AAM_SESSION_BINDING`（默认 `true`，仅影响 AAM 登录产生的本地会话）。`.env.example` 必须同步补这两个键（`tests/test_engineering_contract.py::test_env_template_covers_all_ops_variables` 会强制校验，漏加即红）。`docker-compose.yml` 的四个 reliant-party 环境块补 `OPS_AAM_JWKS_URL: http://aam-portal:8000/.well-known/jwks.json`（dsh 负责）；生产渲染脚本 `deploy/prod/render_standalone_prod.py`（见 D-9 入仓后）补同项。
3. `create_refresh_token(user, sid, aam_sid=None)` 把 `aam_sid` 与 `aam_sid_exp` 写进 refresh 记录；`consume_refresh_token` 在 `aam_sid` 存在时查询共享库的 `AamSession`：
   - `status != "active"`、`expires_at` 已过 → 返回 401（detail 固定为“统一身份会话已结束，请重新登录”，不泄露会话细节）；
   - 查询用 `from backend.aam_portal.models import AamSession` 的**函数内导入**，避免模块级循环依赖；
   - 非 AAM 本地登录（`aam_sid` 为空）行为不变。
4. 登出链路保持现状（业务系统清本地会话 → 跳 AAM `/oauth/logout`），但 D-1 之后要保证：AAM 登出会结束 `AamSession`，因此其他系统在下一次 refresh（最多一个 access token TTL，默认 30 分钟）时得到 401 并被前端重定向；在任务文档/运维文档中写明“单点退出为最终一致，最大延迟 = access token 寿命”。
5. 不得修改 `backend/aam_portal/**`（反重力负责）；若确实需要 AAM 侧新增 `sid` 到 userinfo，记录为 A-1 的依赖项并回传，不在本分支做。

**回归测试（新增 `tests/test_aam_session_binding.py`，并扩展 `tests/test_subsystem_aam_sso.py`）**
- 伪造/篡改 `id_token` 签名 → `aam_token_failed`/`aam_claims_invalid`；
- `iss`/`aud`/`nonce`/`exp` 任一不符 → 拒绝；
- AAM 登录成功 → refresh 记录含 `aam_sid`；
- 把 `AamSession.status` 改为 `ended`/`revoked` → 该 refresh 返回 401；`expires_at` 置为过去 → 401；
- `OPS_AAM_SESSION_BINDING=false` 或非 AAM 登录 → 行为与今天一致；
- 本地 5 进程 smoke：登录后四个系统可免密进入，AAM `/oauth/logout` 后各系统 refresh 401（可在 `deploy/smoke_subsystems.py` 增加 4 个断言，见 D-4 门禁）。

**验收**
- 新增测试全绿；不破坏现有 AAM SSO 测试。

---

### D-2【P1】关闭 infra-ops / obs-collab 两个子系统的匿名 API 文档

**现象**
- 生产 `https://infra.xiaolizi.zgywz.top/docs|/redoc|/openapi.json` 匿名 200（2026-12-18 实测）；`backend/main.py` 的 `docs_enabled()` 生产禁用逻辑没有应用到 5 个子系统。

**根因**
- `backend/infra_ops/main.py:39-47`、`backend/obs_collab/main.py:39-47` 构造 `FastAPI(...)` 时未传 `docs_url/redoc_url/openapi_url`；`backend/core/config.py:297-299` 的 `docs_enabled()` 只在 `backend/main.py:115-123` 被使用。

**要求**
- 在 `backend/services/subsystem_hosting.py`（dsh 自有）加 `api_docs_kwargs()`：`settings.docs_enabled()` 为 False 时返回 `{"docs_url": None, "redoc_url": None, "openapi_url": None}`，否则返回 `{}`；两处 `FastAPI(...)` 展开该字典。
- 另外在 `install_subsystem_http` 的安全头中间件里，生产模式下对 `/docs`、`/redoc`、`/openapi.json` 直接返回 404（防御未来新增 app 漏配）。
- `aam/dev/audit` 三个入口文件（反重力负责）不在本分支修改；在回传中标注为 **A-2 依赖**，生产修复前这三个 host 仍公开。

**回归测试（新增 `tests/test_api_docs_production_gating.py`）**
- `OPS_ENV=production` 时构造 `create_infra_app()/create_obs_collab_app()`：`/docs`、`/redoc`、`/openapi.json` → 404；`/health` 仍 200；
- `OPS_ENV=development` → `/docs` 200；
- 静态断言 `install_subsystem_http` 的 404 兜底存在。

**验收**
- 不改变现有 Static delivery / SPA fallback 测试（`tests/test_static_delivery.py`、`tests/test_gateway_config.py`）。

---

### D-3【P1】移除 AAM 客户端密钥的公开默认值，生产缺失即拒绝启动

**现象**
- `dev-hub-secret-2026`、`release-audit-secret-2026`、`infra-ops-secret-2026`、`obs-collab-secret-2026` 四个“公开默认密钥”同时存在于 `docker-compose.yml`、`backend/scripts/sync_aam_clients.py`，任何人可据此注册/交换令牌（PKCE 可缓解但不能作为唯一防线）。

**根因**
- `docker-compose.yml` 4 处 `${*_AAM_CLIENT_SECRET:-dev-hub-secret-2026}` 等；`backend/scripts/sync_aam_clients.py:25-52` 的 `secret_default` 回退；RP 侧 `aam_configured()`（`backend/core/config.py:327-336`）不要求 `AAM_CLIENT_SECRET`。

**要求**
1. compose 四个依赖方环境块与 `aam-clients-sync` 一律改为 `${DEV_AAM_CLIENT_SECRET:?set DEV_AAM_CLIENT_SECRET in .env}` 形式（参考生产渲染脚本已有的 `:?...` 写法）。
2. `sync_aam_clients.py` 删除 `secret_default`，缺失时 `sys.exit(2)` 并打印明确的变量名；`redirect_default` 保留可，但生产渲染脚本必须显式传 `*_AAM_REDIRECT_URI`（现状已传）。
3. `backend/core/config.py` 的 `fatal_security_error()` 增加：`AAM_REQUIRED=true` 且 `AAM_CLIENT_SECRET` 为空 → 生产拒绝启动（AAM 自身 `AAM_REQUIRED=false`，不受影响）。
4. `deploy/local_subsystems.py` 保持现状（它已用 `secrets.token_urlsafe(24)` 生成随机密钥）；`deploy/smoke_subsystems.py` 不再依赖默认值。
5. `.env.example` 明确四个 `*_AAM_CLIENT_SECRET` 为必填（本地 runner 会自动生成，compose 必须显式）。

**回归测试（扩展 `tests/test_deploy_config.py`、`tests/test_smoke_harness.py`）**
- compose/同步脚本中不再出现 `secret-2026` 字面量，且 `*_AAM_CLIENT_SECRET` 为 `:?` 形式；
- 缺失环境变量调用 `build_client_specs({})` → 抛错/退出码非 0；
- 生产 `AAM_REQUIRED=true` + 空 secret → `fatal_security_error()` 返回错误；
- 现有 compose/env 约定测试全部保持绿色。

**验收**
- 本地 5 进程 runner 仍能启动（随机密钥路径）；`smoke_subsystems.py --local` 66/66。

---

### D-4【P1】CI 门禁补强 + 修复当前红掉的 lint（3 个文件的小范围例外）

**现象**
- `main` 上 `npm run lint` 8 warning / `--max-warnings=0` 失败（`frontend/src/views/InfraOpsView.vue:817,821,856,860`、`ObservabilityCollabView.vue:868,875,897,902`）；`npm run lint:css` 9 error（`frontend/src/styles/bank-ops.css:449-516`）；三者都不在 CI。
- `.github/workflows/ci.yml` postgres job 仍写已删除的 `OPS_DEMO_MODE`。
- CI 没有依赖审计、镜像构建、子系统 smoke。

**要求**
1. 仅允许修改以下 3 个前端文件做**纯格式修正**（不改逻辑、不改模板结构）：`frontend/src/views/InfraOpsView.vue`、`frontend/src/views/ObservabilityCollabView.vue`、`frontend/src/styles/bank-ops.css`。修完后 `npm run lint`、`npm run lint:css` 必须 0 warning/0 error。`format:check`（103 个文件）由反重力 A-3 负责执行 `npm run format`；本分支 CI **先加入** `npm run format:check` 步骤（该步骤在反重力合并前会红，合并后转绿）；若需要本分支先绿，可临时不启用该 step 并在 CI 注释中写明“等待 A-3 格式化”。
   合并顺序约定：反重力 A-3 完成后，其格式化提交与本分支的 3 文件 lint 修正会有少量 hunk 冲突，以反重力的整体格式化为准。
2. `.github/workflows/ci.yml`：
   - postgres job env：`OPS_DEMO_MODE` → `OPS_SEED_DEMO: "false"`；
   - frontend job 增加 `npm run lint`、`npm run lint:css`；
   - backend job 增加 `pytest tests -q --cov=backend --cov-branch --cov-fail-under=75`（`requirements-dev.txt` 增加 `pytest-cov`；以 2026-12-18 实测 79% 为基线，阈值 75%）；
   - 新增 `dependency-audit` job：`pip install pip-audit && pip-audit -r requirements.txt`（发现的 CVE 要么升级依赖，要么用 `--ignore-vuln` 并在同文件注释理由）；`npm audit --omit=dev --audit-level=high`（有漏洞时同样处理，不允许永久 `continue-on-error`）；
   - 新增 `smoke` job：构建前端 → `/etc/hosts` 写入 5 个 `*.localhost` → 后台启动 `python deploy/local_subsystems.py --admin-pass <strong>` → `python deploy/smoke_subsystems.py --local --admin-pass <strong>` 必须 66/66；失败时上传日志。
3. 门禁数字：后端 `pytest` ≥ 661 passed；前端 vitest 34 files / 168 tests；`vue-tsc` 0 错误；ruff clean。

**回归测试**
- CI YAML 静态断言（新增 `tests/test_ci_contract.py`）：包含 4 个上述 job/步骤、无 `OPS_DEMO_MODE`、`--cov-fail-under` 存在、lint 步骤存在；
- 本地跑一遍 `npm run lint` / `lint:css` / `type-check` / `test` 记录输出。

**验收**
- 门禁全绿；三份前端文件 diff 仅格式。

---

### D-5【P1】让 PostgreSQL / Redis / Celery 路径在 CI 真正被执行

**现象**
- 本地 venv 是 Anaconda Python 3.14 + system-site-packages，`celery/redis/psycopg` 不可导入；全量测试只跑 SQLite；`celery_app.py` 覆盖率 0%、`state_store` 69%、PG 只在 CI 跑“迁移 + 登录 smoke”。

**要求**
1. `tests/conftest.py` 支持 `OPS_TEST_DATABASE_URL`：设置时用它（PostgreSQL）而不是强制 SQLite；默认行为不变。
2. 新增 `tests/test_pg_auth.py`（`OPS_TEST_DATABASE_URL` 未设置时 skip）：在 PG 上走 login → refresh → logout → WS ticket → AAM 会话绑定查询（D-1 的 `AamSession` 读写）→ 审计写入；每个用例用独立 schema 或 `DROP/CREATE` 清理。
3. 新增 `tests/test_state_store_redis.py`（`OPS_REDIS_URL` 未设置时 skip）：set/get/pop/incr/window_count 语义、原子 pop 竞争（两线程同 ticket 只成功一次）。
4. 新增 `tests/test_celery_config.py`：导入 `backend.tasks.celery_app`，断言 broker/backend URL 来自环境、任务已注册、`OPS_USE_CELERY` 为 true 时 `batch_service` 选择 Celery 派发路径（可用 monkeypatch 记录调用，不启动 worker）。
5. `.github/workflows/ci.yml`：postgres job 跑 `pytest tests/test_migrations.py tests/test_pg_auth.py -q`；新增 `redis` service 的 job 跑 `test_state_store_redis.py` + `test_celery_config.py`；两个 job 都设置 `OPS_SECRET_KEY/OPS_DATA_KEY/OPS_ADMIN_PASS` 的 CI 专用值。
6. 不修改生产 compose 的依赖；只在测试依赖里补 `pytest-cov`（D-4）和已有 `requirements.txt` 里的 redis/celery/psycopg。

**验收**
- CI 三个新 job 在本分支的提交上能通过；本地 SQLite 全量仍 ≥661 passed。

---

### D-6【P1】业务审计防篡改：哈希链 + 校验接口 + 并发安全

**现象**
- `backend/services/audit_service.py` 无 `prev_hash/entry_hash`；发布审核宣称“不可篡改审计”，实际数据库管理员可直接改行。AAM 审计的链也没有校验器（AAM 文件归反重力，本项不碰）。

**要求**
1. 迁移 v21（`backend/core/migrations.py` 追加；注意本仓库迁移按整数版本跳过，新增编号必须是 21）：`audit_logs` 增加 `prev_hash VARCHAR(64) NULL`、`entry_hash VARCHAR(64) NULL`；新写入计算链，旧行保留 NULL 并在校验器中视为“历史前缀”。
2. `record_audit` 的 canonical 串必须包含：`prev_hash|username|module|action|target|detail|client_ip|status|created_at.isoformat()`（IP 必须在内），`entry_hash = sha256(canonical)`。
3. 并发安全：新增单行表 `audit_chain_head(id=1, last_hash, last_id)`，在同一事务里 `SELECT ... FOR UPDATE`（PG）/ SQLite 以单写者串行；写入后更新 head。禁止“读最后一行再插入”的裸链。
4. 新增 `backend/scripts/verify_audit_chain.py`（退出码 0/1，输出首断点 id）与管理员接口 `GET /api/v1/audit/verify`（admin-only，返回 `{ok, checked, legacy_prefix, first_break_id}`）。
5. 记录一次触发审计的失败路径（`_record_denied` 等）不得因链写入失败阻断鉴权，但要回滚并保底失败关闭行为不变。

**回归测试（新增 `tests/test_audit_chain.py`）**
- 3 条审计 → 校验通过；篡改 `detail` → 失败并给出 id；篡改 `client_ip` → 失败（证明 IP 在链内）；
- 迁移前后旧行（模拟 NULL）→ 校验器报告 `legacy_prefix=N` 且 `ok=true`（或按设计明确 false + 前缀计数，二选一并写死断言）；
- 两线程各写 10 条 → 20 条链完整、无重复 prev_hash；
- 非 admin 调 `/audit/verify` → 403。

**验收**
- SQLite 全量 ≥661；PG 测试（D-5）通过。

---

### D-7【P1】演示数据清理工具（dry-run 默认）+ 保护真实数据

**现象**
- 生产 2026-12-17 用 `demo_topup` 注入 10 台演示资产/4 渠道/5 规则/演示事件，与真实资产 `aws`、应用 `boke` 并存；`purge_demo_data` 不存在，启动只告警“请手动清理”。

**要求**
1. 新增 `backend/scripts/purge_demo_data.py`：
   - 默认 dry-run，打印将删除的行数（按表/按识别规则）；
   - `--yes` 才执行删除；执行前写审计 `DEMO_DATA_PURGED`（含 dry-run 结果摘要）；
   - 只按**精确识别集**删除：10 个 demo 主机名（`backend/services/seed_service.py` 的 `DEMO_ASSET_HOSTNAMES`）、4 个渠道名、5 个规则名、`[DEMO-DATA]` 日志、对应 alert_events 与 metric_snapshots；infra/obs 演示数据按 `backend/infra_ops/seed.py`、`backend/obs_collab/seed.py` 的 code/name 集删除（`--include-infra`/`--include-obs` 显式开启）；
   - 明确拒绝删除 `hostname='aws'`、`applications.code='boke'` 及任何不匹配识别集的资产；AAM 演示会话/审计（`aam_sessions`/`aam_audit_logs` 的种子行）不在本工具（A-4 依赖）。
2. 脚本从生产环境单独运行时必须显式传 `OPS_DATABASE_URL`；README/OPERATIONS 写明只允许在生产维护窗口执行、先备份。
3. **本轮不在生产执行**，只在临时库验证。

**回归测试（新增 `tests/test_purge_demo_data.py`）**
- 临时库种 demo + 插入真实 `aws`/`boke` → dry-run 不删；`--yes` 后 demo 行消失、真实行保留；
- 审计行写入且 detail 含删除计数；
- 未传 `--yes` 退出码 0 且零删除；
- 无匹配数据时幂等（第二次删除 0 行）。

---

### D-8【P1】仓库 compose 默认安全：旧单体端口回环、日志轮转

**现象**
- `docker-compose.yml:91-92` `"8000:8000"` 会把旧单体发布到所有网卡；生产是靠渲染脚本改成 `127.0.0.1` 才安全。全 compose 无 `logging` 上限，容器日志可无限增长。

**要求**
- `aether-api` ports 改为 `"127.0.0.1:8000:8000"`；为所有长期运行服务添加共享 `logging` 锚点（`driver: json-file`, `max-size: 10m`, `max-file: 3`）。
- 不添加资源 `deploy.resources`（compose 非 swarm 下无效；如需限制另开任务）。
- 更新 `deploy/prometheus` 与 `traefik` 的注释与 README 中相关段落。

**回归测试（扩展 `tests/test_deploy_config.py`）**
- 静态断言 `aether-api` 的 ports 含 `127.0.0.1:8000:8000`；所有服务（除 one-shot）含 logging 配置；`tests/test_engineering_contract.py` 不回归。

---

### D-9【P1】生产部署清单入仓（消除“仓库外唯一副本”）

**现象**
- 生产 compose（16 服务）、Caddyfile、渲染/部署/校验脚本全部在 `E:\ops_control_center\deploy-prep\host-154.217.234.188\`，不入 git；仓库 compose 是 Traefik HTTP 版本，与生产 Caddy HTTPS 不同，新环境无法仅凭仓库重建生产。

**要求**
1. 新建 `deploy/prod/`，从 `deploy-prep/host-154.217.234.188/` 迁入（保持内容、去掉任何密钥/密码/主机口令）：
   - `render_standalone_prod.py`、`Caddyfile.template`（域名用占位符 `{{SUBDOMAIN}}`）、`deploy_standalone.py`、`update_env_standalone.py`、`verify_standalone_https.py`、`demo_topup.py`、`run_demo_topup.py`、`verify_demo_data_https.py`、`README.md`（拓扑、端口、域名、回滚、备份、证书续期说明）。
   - 不提交生成的 `docker-compose.prod.*.yml` 与 `*.tar.gz`（由渲染脚本按当前仓库生成）。
2. 更新 `deploy-prep/.../README.md` 指向仓库内新路径（该目录不入库，仅作为操作者本地副本）。
3. 文档同步：`docs/OPERATIONS.md` 增加“生产重建”章节（从 `deploy/prod/README.md` 引用）。
4. 渲染脚本里的密钥 `:?` 形式保持（D-3）。

**回归测试（新增 `tests/test_prod_manifest.py`）**
- 静态检查：`deploy/prod/` 文件齐全、Caddyfile 模板 5 个 host + 旧域 301、渲染脚本不含字面量密钥、`verify_standalone_https.py` 可 `py_compile`；
- 环境变量键名与 `render_standalone_prod.py` 输出的键集合一致（不启动容器）。

---

### D-10【P2】文档一致性：移除已删除配置/账号的描述

**现象**
- `docs/ARCHITECTURE.md:103,118,119,265,266,289`、`docs/OPERATIONS.md:13,15,17,20,129,132,263` 仍写 `OPS_DEMO_MODE`、`sre_ops/ops123456`、`OPS_SSH_HOST_KEY_POLICY`、`known_hosts`。

**要求**
- 改写为 `OPS_SEED_DEMO`、无固定演示账号、主机指纹存资产表；补五子系统拓扑、8181–8185 本地入口、`OPS_AAM_*` 必填、docs 生产关闭、simulation 默认的真实语义、D-1 的单点退出最终一致性。
- `SECURITY_HANDOFF.md` 保留为历史文档，在顶部加“历史快照（数字以最新门禁为准）”注记，不改历史数字。
- `README.md` 快速启动段落与新入口核对（不要求重写全文）。

**回归测试（新增 `tests/test_docs_consistency.py`）**
- `ARCHITECTURE.md`/`OPERATIONS.md` 中不出现 `OPS_DEMO_MODE`、`sre_ops`、`ops123456`、`OPS_SSH_HOST_KEY_POLICY`、`/app/data/known_hosts`；
- `README.md` 不出现已删除的 `/subsystems/*` 入口描述（如存在需改写）。

---

### D-11【P2】CHANGELOG 与发布流程说明

**要求**
- 新增 `CHANGELOG.md`（`3.0.0` 条目含 5 子系统拆分、AAM SSO、加固轮次；日期用 2026-12-17/18）。
- 新增 `docs/RELEASING.md`：版本号来源（`pyproject.toml` 3.0.0 / `package.json` 3.0.0）、tag 流程（由用户确认后执行）、GitHub SHA-256 快照仓库与本地 SHA-1 的同步步骤、Gitea 远端现状（`e043a81` 已过时）。
- **不要**自行添加 LICENSE（许可证类型需用户决定）；在回传中列为待用户确认项。

---

### D-12【P2】演示来源标注 + 首启种子并发锁

**现象**
- obs/infra 新模块的数据全部来自 seed/手工 CRUD，但 overview 接口无法区分“演示种子 / 真实运行数据”，容易被误当真实；5 个进程空库首启可能并发执行 `seed_initial_data`。

**要求**
1. `backend/obs_collab/router.py` 与 `backend/infra_ops/router.py` 的 `overview` 增加字段：`data_source: "seeded_demo" | "mixed" | "live"`（按 seed 标记行数与真实行数判定）与 `demo_seeded: bool`；不改变已有字段（前端可忽略）。
2. `seed_initial_data` 增加跨进程锁：新增单行表 `ops_seed_lock(id=1, acquired_at, owner)`（迁移 v22），用 `SELECT ... FOR UPDATE`（PG）/SQLite 单写者实现：拿到锁的进程执行 seed，其他进程等待或直接返回；释放后置空。AAM 侧 `seed_aam_defaults` 的锁由 A-4 负责，不碰。
3. 迁移 v22 与 D-6 的 v21 编号连续；若 main 又有新迁移，按仓库规则重编号并更新迁移测试。

**回归测试（新增 `tests/test_seed_lock.py`、扩展 `tests/test_infra_ops.py`/`tests/test_obs_collab.py`）**
- 两个线程同时 `seed_initial_data`（临时库）→ 数据只有一份（资产/规则/渠道计数等于单次种子）；
- overview 在仅种子时返回 `seeded_demo`，插入一条真实行后为 `mixed`；
- 迁移版本 21/22 在同一次 `run_migrations` 中只跑一次。

---

## 二、本轮不派发（反重力范围，请勿在本分支修改）

| 编号 | 内容 | 文件归属 |
|---|---|---|
| A-1 | AAM 策略/MFA/RBAC 真正生效或 UI 降级；`mfa_verified` 硬编码；AAM 侧把 `sid` 写进 userinfo | `backend/aam_portal/**` |
| A-2 | 关闭 aam/dev/audit 三个入口的匿名 `/docs` | `backend/aam_portal/main.py`、`backend/dev_release_hub/main.py`、`backend/release_audit_hub/main.py` |
| A-3 | 前端 103 文件 Prettier、shell 按 tab 懒加载（dev-release 5.8MB / obs 6.3MB）、全局 errorHandler/错误上报、旧单 SPA 入口清理、LoginView `sre_ops` 快速填充 | `frontend/**` |
| A-4 | `seed_aam_defaults` 加 `OPS_SEED_DEMO` 门控、AAM 默认客户端弱密钥清理、AAM 审计链校验器、AAM 与业务系统会话贯通 | `backend/aam_portal/**` + 迁移 |
| A-5 | 移动端（华为 ArkWeb）真机验收、`100vh/dvh` 修正 | `frontend/**` |
| A-6 | Prometheus 覆盖 5 个子系统 /metrics、Alertmanager/Grafana、日志聚合 | 入口文件 + `deploy/` |
| A-7 | 5 个子系统 API 面收敛（apps/permissions/pipelines 等跨 host 暴露，需前端配合，架构级） | 双方入口 + 前端 |
| A-8 | LICENSE 类型确认；生产演示数据实际清理执行；生产 `/docs` 关闭后的线上复验 | 用户决策/线上操作 |

> 注意：A-7 不能靠“删除路由”速成——每个 shell 里嵌的旧视图（Dashboard/Cmdb/Wiki 等）正在调用这些跨域 API，删路由会直接打坏页面；必须与前端拆分同批设计。
>
> 与反重力并行的协调（2026-12-18 追加）：反重力本轮负责 A-1（AAM MFA/策略/审计链校验）、A-2（aam/dev/audit 三处 docs）、A-3（Prettier/懒加载/错误兜底/旧入口）、A-4（AAM 种子门控与演示清理）、A-5（移动端）、A-6（AAM capabilities）；迁移编号反重力用 v23，本分支用 v21/v22；共享 helper 各自实现（本分支 `subsystem_hosting.api_docs_kwargs`，反重力 `spa_static.api_docs_kwargs`），合并后由编排方决定是否统一；右侧 A-2 行已由反重力承担，本分支只需要完成 infra/obs 两处。

---

## 三、文件边界

- **允许修改**：`backend/services/aam_service.py`、`backend/api/auth.py`、`backend/core/token_service.py`、`backend/core/config.py`、`backend/core/security.py`、`backend/services/subsystem_hosting.py`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/services/audit_service.py`、`backend/models/models.py`（仅审计链/种子锁相关表）、`backend/core/migrations.py`、`backend/services/seed_service.py`、`backend/scripts/**`（新增/修改 `sync_aam_clients.py`）、`backend/api/audit.py`（只加 verify 端点）、`docker-compose.yml`、`.env.example`、`requirements-dev.txt`、`pyproject.toml`（仅 pytest/coverage 配置）、`.github/workflows/**`、`deploy/**`、`docs/**`、`tests/**`（只新增 dsh 文件，不改他人用例的语义）、`CHANGELOG.md`。
- **仅 D-4 例外可改**：`frontend/src/views/InfraOpsView.vue`、`frontend/src/views/ObservabilityCollabView.vue`、`frontend/src/styles/bank-ops.css`（只做格式修正）。
- **禁止修改**：`backend/aam_portal/**`（除 D-1 不碰）、`backend/dev_release_hub/**`、`backend/release_audit_hub/**`、`frontend/**`（除上列 3 文件）、`backend/main.py` 的 docs 逻辑（保持）、`data/**`、任何生产脚本以外的线上操作。

---

## 四、回归确认（开工前逐条核对，不要重复实现）

- 已合并到 main：AAM 写端点 admin-only（A-2 旧轮）、`/api/v1/system/capabilities` 共享路由（`9608334`）、relying-party 本地登录禁用 + `aam_sso`、`/oauth/logout` 白名单、`tests/test_subsystem_aam_sso.py`、`deploy/smoke_subsystems.py --local` 66/66、静态托管/缓存/安全头。
- 不要重新引入：`OPS_DEMO_MODE`、`OPS_SSH_HOST_KEY_POLICY`、`sre_ops` 账号、known_hosts 卷、固定 OIDC 默认密钥。
- 本轮新增测试的文件名不要与既有用例重名；若 main 合并后出现同名 `test_docs_consistency.py` 等，重命名并说明。

---

## 五、门禁（全部在本分支、临时库上执行）

```bash
# 0) 先对齐
git merge main
git worktree list   # 确认在 worktrees/dsh

# 1) 后端
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m pytest tests -q -p no:cacheprovider
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m ruff check backend tests
E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m mypy

# 2) 前端（不要求改动时也要跑，证明未回归）
cd frontend
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run type-check
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm test
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run lint
PATH="E:/ops_control_center/.tools/node/node-v22.23.5-win-x64:$PATH" npm run lint:css

# 3) 本地 5 进程 + SSO smoke（D-1/D-3 必跑）
python deploy/local_subsystems.py --admin-pass <12位以上强口令>
python deploy/smoke_subsystems.py --local --admin-pass <同口令>

# 4) 覆盖率基线
pytest tests -q --cov=backend --cov-branch --cov-report=term-missing
```

**验收数字**
- 后端：≥ **661 passed**（新增用例后实际数不得低于 661），0 failed；ruff/mypy 按当前配置通过。
- 前端：34 文件 / **168 tests** 通过；`vue-tsc` 0 错误；`npm run lint`、`lint:css` 0 warning/0 error。
- 覆盖率：branch ≥ **75%**（基线 79%）。
- 本地 smoke：**66/66 PASS**（D-1 之后必须重新跑，且新增“登出后其他系统 refresh 401”断言）。
- CI：本分支提交上 backend/frontend/postgresql/redis/smoke/dependency-audit 全绿（如本机无法跑 CI，至少用 `act`/静态断言 + 本地命令等价验证，并在回传中注明）。

---

## 六、回传格式

每项 D-n 提供：实现文件:行、新增/修改测试名、门禁实测数字、遗留风险/依赖（如 A-2）。最后附：
- `git log --oneline main..HEAD`（本分支新增提交）
- 临时库路径与真实库 mtime 前后对照
- 未完成项与原因（不得静默跳过）

**不要 push、不要合并 main、不要跑生产清理脚本。**
