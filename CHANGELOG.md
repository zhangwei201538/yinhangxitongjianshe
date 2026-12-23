# Changelog

## 3.1.0 — 2026-12-21

### 六轮修复（2026-12-23，A-50..A-56 / D-60..D-65）
- **A-50 回收授权原因必填**：`revokePermissionGrant(grantId, { reason })` 发送非空去空白 `reason`；
  `PermissionRevokeModal.vue`（`mode="admin"`）空/纯空白禁用确认并原样呈现 422/403/409 `detail`。
- **A-51 应用权限申请入口与我的授权自助撤销**：`GovernanceView.vue` 在权限审批/我的授权页签挂「申请应用权限」
  与 403 非审批人引导并挂载 `PermissionRequestModal.vue`（`initialTab="apply"`）；新增 `revokeMyPermission`
  调 `POST /permissions/my/{perm_id}/revoke`；新增无负责人字段的 `AppBasicItem` 对齐 `scope=all` DTO。
- **A-52 五子系统壳修改密码入口**：`ChangePasswordModal.vue` 改调 `POST /api/v1/auth/change-password`；
  `BankUserMenu.vue` / `BankOpsShell.vue` 恢复「修改密码」菜单项并挂载弹窗，`@saved` 后清理会话并走 AAM 登出。
- **A-53 前端死代码第二轮清理**：删除 7 个生产不可达文件（`AppLayout.vue`、`AuditChainStatusCard.vue`、
  `ChangeFreezeBanner.vue`、`DangerConfirmModal.vue`、`shared/DataTable.vue`、`utils/prefetch.ts`、
  `api/platform/wiki.ts`）、2 个孤儿测试与零调用 helper；`frontend/src` 219 → 213 文件。
- **A-54 Playwright E2E 扩充**：新增权限申请、我的授权自助撤销、五子系统壳改密入口用例（17..19），
  `test:e2e --list` 32 → 38；同时把 E2E 默认主机名与 `local_subsystems.py` 的 `*.localhost` 对齐。
- **A-55/A-56 文档与门禁**：更新 `docs/FRONTEND_ROUTE_MAP.md`、新增 `docs/ui-review/2026-12-23-round6.md`。
- **D-60 前端 dist 新鲜度门禁**：`deploy/local_subsystems.py` 在存在性检查后比较
  `frontend/src/**`、`frontend/apps/**`、`frontend/package.json`、`frontend/vite.config.ts` 的最新 mtime
  与每套 `frontend/dist/<app>/index.html`；落后即列出 `stale: <app> (...)` 并以退出码 2 终止，
  新增 `--allow-stale-dist` 逃生开关（只警告不失败），`--skip-dist-check` 跳过全部 dist 检查。
- **D-61 统一自助改密**：新增 `POST /api/v1/auth/change-password`（五宿主均挂载 `auth.router`），
  与既有 `POST /api/v1/users/me/change-password` 共用同一业务实现（策略/历史复用/审计/会话失效一致）。
- **D-62 本人应用授权自助撤销**：新增 `POST /api/v1/permissions/my/{perm_id}/revoke`（`reason` 可选 ≤500），
  仅本人可撤、非本人/不存在统一 404、重复撤销 409、过期未撤销可撤，写 `PERMISSION/self_revoke_permission` 审计。
- **D-64 文档/脚本纠偏**：修正 README、`docs/RELEASING.md`、`docs/OPERATIONS.md`、`docs/RELEASE_AUDIT.md`
  （加 v3.0.0 历史快照声明）与 `start.sh`/`start.ps1`（改用 `OPS_SEED_DEMO`）的陈旧陈述，并增加防回归断言。
- **D-65 废弃环境变量启动告警**：`config.py` 检测仍存在的 `OPS_DEMO_MODE`、`OPS_SSH_HOST_KEY_POLICY`、
  `OPS_KNOWN_HOSTS_FILE`，通过 `insecure_defaults()` 启动告警明确提示“已废弃/已移除并已忽略”，不读取也不打印值。
- **D-63 契约白名单清零**：A-53 合入后删除 `tests/test_frontend_api_contract.py` 的全部 4 条 `GAP_WHITELIST`
  条目，白名单为空元组且零漂移（合并演练收尾，随六轮合并进入 main）。
- **GitHub 流水线**：`.github/workflows/ci.yml` 增加手动触发 `workflow_dispatch` 与按 ref 并发取消（`concurrency: ci-${{ github.ref }}`）；新增 `.github/workflows/release-gate.yml` 作为 `.gitea/workflows/deploy.yml` 的 GitHub 同构离线发布门禁（push main / 手动触发，不跳过步骤）。

### 五轮集成修复（合并演练发现）
- 秘钥台账宿主挂载：`secrets_router` 此前仅挂载于弃用单体，五独立宿主 `/api/v1/secrets/*` 全部 404，
  AAM 控制台「秘钥与证书」不可用——现挂载到 AAM 宿主（`backend/aam_portal/main.py`），
  D-59 契约测试补 `frontend/src/api/secrets.ts → aam_portal` 归属映射（该门禁在合并树上抓到并收口了这一缺陷）。
- Bandit 豁免移除：A-44（aam_portal Bandit 清洗）已随五轮交付合并，CI 恢复全仓扫描
  （移除 `-x backend/aam_portal`），`test_ci_contract` 的合并状态开关翻为 merged；README 同步。
- 版本收口：`frontend/package.json` / `package-lock.json` 同步 3.1.0（按边界约定由合并方执行）；
  反重力侧 `tests/test_aam_mfa.py` 一处 import 顺序修正。

### 五轮修复：文档、数据模型与冻结门禁一致性（D-54、D-57）
- D-54：确认发布表 `change_freeze_windows`（v24）与基础设施表 `change_windows`（v26）均为冻结窗口而非排期表；
  保持既有两张物理表与 CRUD，不改迁移/ORM，以统一有效读模型让任一表的全局冻结同时约束生产发布与 infra/batch 写操作，
  保留应用/操作域定向作用域，并统一 `[starts_at, ends_at)` 边界。新增
  `tests/test_freeze_model_consistency.py` 覆盖活跃、禁用、未来、过期、精确 end 边界、作用域与 CR 豁免。
- D-57：项目元数据、运行版本与本文统一为 **3.1.0**；README 按当前 Compose/CI/mypy/五子系统入口与环境变量重新对齐，
  `.env.example` 作为完整变量权威清单。新增 `SECURITY.md`、`docs/DATA_MODEL.md` 与可校验的
  `backend/scripts/generate_data_model.py`（字段/模块由 SQLAlchemy metadata 生成，人工注解用途、保留策略与敏感级别）。
- 前端 `frontend/package.json` 的版本不在本工作线修改，仍由主分支合并方同步为 `3.1.0`。

### 五轮修复：运维、治理、接口与契约门禁（D-50..D-53、D-55、D-56、D-58、D-59）
- **D-50 备份**：新增生产夜间成对备份（`pg_dump` 自定义格式 + uploads 卷 tar）、默认保留 14 份轮转、
  每周恢复演练、systemd timer/失败日志模板与上传卷根 `backup_state.json`；`--dry-run` 输出结构化 JSON 计划，
  真实安装与生产执行由下一次部署完成。
- **D-51 自监控**：scheduler leader 按小时自检 DB、Redis（若配置）、数据盘水位、审计链、租约与备份新鲜度；
  未配置项诚实输出 `unconfigured`；仅 `platform_alerts: true` 的通知渠道接收去重告警与恢复通知；
  `/metrics` 增加平台/磁盘/备份/审计指标，Prometheus 挂载最小规则集并只抓取五个权威宿主。
- **D-52 秘钥台账**：迁移 v34 新增 `secrets_assets` / `secrets_access_events`；按 C1 提供筛选、脱敏详情、
  到期列表、只读验活、显式幂等回填与 admin/sec_admin RBAC；TLS 仅导入公共证书并拒绝私钥；
  到期扫描覆盖 T-30/T-7/T-1 去重告警，Prometheus 暴露秘钥到期/过期/核验失败指标。
- **D-53 ITSM**：迁移 v33 扩展多阶段审批（条件更新防双签、自提自批 403 + 审计）、日历聚合、执行登记、
  失败/回滚/紧急豁免复盘门禁、到期豁免与变更时效指标；旧单级 approve/reject 保持兼容。
- **D-55 通知**：新增飞书 webhook 文本渠道（可选签名、复用 SSRF/allowlist/超时/响应上限）与 SMS 诚实 SPI 桩
  （缺配置/未注册供应商时校验与 dispatch 均明确失败，掩码不覆盖已存敏感值）。
- **D-56 保留与证据可见性**：新增待办已读收据、终态过期 PAM 授权保留策略，`obs_incident_timeline` 按日志条数上限裁剪；
  0 禁用对应策略；审计哈希链与 WORM 合规归档/录像不自动删除，`/metrics` 暴露 `aether_dir_bytes{dir}`，
  OPERATIONS 增补手工清理 runbook。
- **D-58 交付现实化**：Gitea CD 改为可失败的离线渲染/Compose 校验/readiness 验收并移除 Coolify；
  生产渲染默认剔除旧单体 `aether-api` 并清理悬空依赖，保留 `--include-monolith` 逃生开关；readiness 复用演示残留识别并支持 `--strict`。
- **D-59 契约门禁**：新增前端 API TS 到六宿主真实 OpenAPI 的两层扫描断言，覆盖显式 `/api/v1` 字面量与解析后的相对调用；
  当前 4 条真实缺口全部带到期日、原因与清理计划登记白名单，动态传输调用单独登记。

### 四轮收尾 — 2026-12-20（D-45..D-49）

### 架构与类型门禁
- 后端 9 个千行级核心模块按职责拆层：`service_portal/service.py`、`dr_bcm/router.py`、`obs_collab/router.py`、`itsm_hub/router.py`、`infra_ops/router.py`、`finops/service.py`、`api/apps.py`、`services/visual_pipeline_service.py`、`services/registry_service.py`；原入口保留兼容 `router` 与公共符号 re-export，拆出模块均控制在 600 行以内，REST/WS/OpenAPI 契约不变。
- 79 个核心 ORM 模型迁移到 SQLAlchemy 2.0 `Mapped[...]` / `mapped_column(...)`（83 张表元数据零差异），`mypy` 门禁由 6 个基础模块扩面到 **32 个**核心模型、服务与路由模块零错误；清理 7 个冗余 Ruff per-file ignore 条目并收窄 4 个条目。

### 评测与投产自检工具
- 新增 `backend/scripts/verify_compose_stack.py`：`--mode standalone|ha --dry-run` 离线校验 Compose/HA 环境透传、健康探针、弱默认值与日志轮转；实时模式按顺序验收五子系统健康、AAM OIDC、`/metrics` 令牌门禁、Scheduler 选主租约与 Celery 队列/Worker 连通性。
- 新增 `backend/scripts/prod_readiness_check.py`：`--format json|markdown`、`--strict`；逐项检查生产密钥强度/独立性、合规门禁、KMS/Vault/国密/LDAP/Harbor/SIEM 真实配置状态、数据库连接池、业务审计哈希链与最近 WORM 归档，未接入项如实输出 `unconfigured`/`warn`。
- 加固 `SecretProvider` / `CipherBackend` 注册、缺失配置、密钥轮换与异常传播契约，未配置外部 KMS/国密后端不回退伪成功。
- 旧单体 `aether-api` 启动时输出弃用迁移告警；显式设置 `OPS_LEGACY_MONOLITH=true` 仅供回滚/本地兼容时保留，五子系统为权威投产入口。

### 文档与验证
- 同步 README、架构、运维与子系统网关文档，补充五子系统权威路由映射、DR/BCM、服务门户、FinOps、SFTP、AIOps、三权分立与四轮工具用法。
- 复验全量 pytest、perf、chaos、Ruff 与 mypy；四轮收尾延续第三轮 migration v32 与 D-38..D-45 的治理、SFTP、口令、拓扑和部署修复。

## 3.0.0 — 2026-12-18

### 五子系统拆分与统一身份
- 将统一平台拆分为 5 个独立子系统（AAM、应用与研发交付、发布审核与合规、基础设施与运维、可观测性与协同），各自拥有独立前端构建产物、域名与 FastAPI 后端。
- 新增 AAM OIDC/PKCE 单点登录、统一登出、业务子系统强制 SSO 与本地五进程运行器（`:8181..:8185`）及 66 项端到端冒烟。

### 安全与工程加固（2026-12-18 轮次）
- 依赖方 RS256 `id_token`/`access_token` JWKS 验签（issuer/audience/nonce/expiry/sid）与 AAM 会话绑定刷新校验，单点退出最终一致。
- infra-ops/obs-collab 生产环境关闭匿名 API 文档；AAM 客户端密钥移除公开默认值，生产缺失即拒绝启动。
- CI 增加 lint、lint:css、覆盖率门槛、PostgreSQL/Redis/Celery 实测、依赖审计与五子系统 smoke；修复前端 lint 与 CSS 弃用关键字。
- 业务审计哈希链（迁移 v21）、管理员校验接口与独立校验脚本；演示数据清理工具默认 dry-run，精确识别演示集并保护真实资产。
- Compose 旧单体端口仅绑定回环、所有长期服务日志轮转；生产部署清单入仓 `deploy/prod/`。
- 首启种子并发锁（迁移 v22）与 infra/obs overview 演示来源标注（`seeded_demo`/`mixed`/`live`）。

### 文档
- 更新架构/运维/子系统网关文档，新增生产重建、发布流程与演示清理维护说明；许可证类型待用户确认。
