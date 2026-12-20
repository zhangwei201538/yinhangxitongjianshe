# Changelog

## v3.1 收尾 — 2026-12-20（D-45..D-49）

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
