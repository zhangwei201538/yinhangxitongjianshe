# AETHER-OPS — 软硬一体化可观测性、运维管控与发布审核中心

当前版本 **3.1.0**。平台以 **6 套独立子系统 + AAM 统一身份 SSO** 为标准交付形态，覆盖统一身份与治理、应用与研发交付、发布审核与合规、基础设施与运维、可观测性与协同、ITSM 服务管理。后端基于 FastAPI + SQLAlchemy，前端基于 Vue 3 + TypeScript + Vite，支持 SQLite 本地单进程、Compose/PostgreSQL/Redis/Celery 编排与生产加固模板。

旧单体 `backend/main.py` 仅保留 API 兼容、测试聚合与回滚参考，默认启动输出 `[DEPRECATION]`；它不是生产页面入口。

## 六套独立子系统

| 子系统 | Compose 域名 | 本地六进程入口 | 前端产物与源码入口 | 后端入口 |
| --- | --- | --- | --- | --- |
| AAM 统一身份与认证中心 | `http://aam.localhost` | `http://aam.localhost:8181` | `frontend/dist/aam/`；`frontend/apps/aam/main.ts` | `backend.aam_portal.main:app` |
| 应用与研发交付中心 | `http://dev.localhost` | `http://dev.localhost:8182` | `frontend/dist/dev-release/`；`frontend/apps/dev-release/main.ts` | `backend.dev_release_hub.main:app` |
| 发布审核与合规中心 | `http://audit.localhost` | `http://audit.localhost:8183` | `frontend/dist/release-audit/`；`frontend/apps/release-audit/main.ts` | `backend.release_audit_hub.main:app` |
| 基础设施与运维中心 | `http://infra.localhost` | `http://infra.localhost:8184` | `frontend/dist/infra/`；`frontend/apps/infra/main.ts` | `backend.infra_ops.main:app` |
| 可观测性与协同中心 | `http://obs.localhost` | `http://obs.localhost:8185` | `frontend/dist/obs/`；`frontend/apps/obs/main.ts` | `backend.obs_collab.main:app` |
| ITSM 服务管理中心 | `http://itsm.localhost` | `http://itsm.localhost:8186` | `frontend/dist/itsm/`；`frontend/apps/itsm/main.ts`（反重力线交付） | `backend.itsm_hub.main:app` |

每个子系统后端独立托管自己的 SPA、REST/WS、`/health`、`/metrics` 与登录回调；前端切换系统使用构建期绝对地址。业务子系统强制走 AAM OIDC/PKCE（无本地口令登录页），AAM 作为身份提供方自身不通过自身 SSO 登录。ITSM 宿主是 ITSM 领域唯一权威写入口，并承载阶段 A 共享工作流、领域事件 outbox、通知中心与主数据登记表；`release-audit` 仅保留 ITSM 只读深链/个人回执与自身发布合规域。完整拓扑、OIDC 客户端、退出与排障见 [子系统网关说明](docs/SUBSYSTEMS_GATEWAY.md)。

银行生产治理新增纯 Python API，覆盖数据资产与访问审批、SOC 安全事件、第三方供应商风险和监管报送。接口挂载在 `/api/v1/bank`，复用现有 RBAC、双人复核、审计哈希链和数据库迁移，详见 [银行治理中心 API](docs/BANK_GOVERNANCE_API.md)。

## 目录结构

```text
ops_control_center/
├── backend/
│   ├── main.py                    # 旧单体兼容/测试聚合入口；新交付走六子系统
│   ├── aam_portal/                # AAM OIDC Provider、账号/MFA/治理
│   ├── dev_release_hub/           # 应用、变量、流水线、制品、Registry
│   ├── release_audit_hub/         # 发布审核、合规归档、监管报告
│   ├── infra_ops/                 # CMDB、批量、SSH/SFTP、变更控制、DR/服务门户/FinOps
│   ├── obs_collab/                # 总览、告警/日志、事件协同、值班交接、Wiki
│   ├── itsm_hub/                  # 第六独立宿主；ITSM MVP + 权威写（8186）
│   ├── workflow/ domain_events/ notification_center/ master_data/  # v38 共享底座
│   ├── qa_gate/ dr_bcm/ service_portal/ finops/ secrets_center/
│   ├── api/                       # 核心 REST 路由模块；见下方接口清单
│   ├── core/                      # 配置、数据库、安全、迁移、租约、共享状态
│   ├── models/ schemas/ services/ # ORM、Pydantic 契约、业务与执行器
│   ├── scheduler.py               # 独立采集/告警/回收循环（python -m backend.scheduler）
│   ├── scripts/                   # 数据字典生成、备份恢复、自检、清理与验证工具
│   └── tasks/celery_app.py        # Celery worker（批量/持久流水线执行）
├── frontend/
│   ├── package.json               # dev/build/type-check/test/lint/e2e 脚本与锁定依赖
│   ├── package-lock.json
│   ├── vite.config.ts             # 每个 app 独立 root，输出 frontend/dist/<app>/，生产 base=/static/
│   ├── scripts/build-all.mjs      # 顺序构建 6 个子系统 dist（含反重力负责的 itsm）
│   ├── apps/
│   │   ├── aam/                   # index.html、main.ts、App.vue、router.ts
│   │   ├── dev-release/
│   │   ├── release-audit/
│   │   ├── infra/
│   │   └── obs/
│   ├── src/                       # 共享 api/components/views/stores/composables/styles 等
│   ├── tests/ e2e/                # Vitest 与 Playwright
│   └── dist/<app>/                # `npm run build` 生成的 6 套产物，由各后端托管
├── deploy/                        # Dockerfile、Prometheus、Traefik、本地六进程/冒烟/自检与 prod/ 模板
├── docs/                          # 架构、数据模型、运维、发布、网关、路由映射等
├── tests/                         # pytest（独立临时 SQLite，隔离上传目录）
├── .github/workflows/ci.yml       # CI 定义（作业清单见“工程化门禁”）
├── .github/workflows/release-gate.yml # GitHub 离线发布门禁（镜像 .gitea/workflows/deploy.yml）
├── .env.example                   # 全部环境变量的完整模板（不含真实密钥）
├── docker-compose.yml             # 共 **15 个服务**：db、redis、data-init、aether-api、celery-worker、scheduler、prometheus、traefik、aam-portal、dev-release-hub、release-audit、infra-ops、obs-collab、itsm-hub、aam-clients-sync（一次性）
├── pyproject.toml                 # 工程元数据 3.1.0、Ruff、mypy 模块清单与 pytest
├── requirements.txt requirements-dev.txt
├── SECURITY.md                    # 漏洞报告、支持范围与响应时限
├── CHANGELOG.md
└── start.ps1 start.sh             # 旧单体兼容启动脚本（非六子系统/生产入口）
```

`backend/api/` 的 API 路由模块（24 个）：`alerts`、`apps`、`audit`、`auth`、`batch`、`cmdb`、`collaborations`、`compliance`、`dashboard`、`directory`、`metrics`、`observability`、`paas`、`packages`、`pam`、`permissions`、`pipelines`、`registries`、`release_audit`、`ssh`、`system`、`users`、`variables`、`wiki`。
`itsm`/`workflow`/`domain-events`/`notifications`/`master-data`、`qa`、`dr-bcm`、`service-portal`、`finops`、`obs`/`obs-collab`、`infra`、`secrets` 等业务域路由分别在 `backend/itsm_hub/`、`backend/workflow/`、`backend/domain_events/`、`backend/notification_center/`、`backend/master_data/`、`backend/qa_gate/`、`backend/dr_bcm/`、`backend/service_portal/`、`backend/finops/`、`backend/obs_collab/`、`backend/infra_ops/`、`backend/secrets_center/` 中定义并挂载到相应宿主。旧单体聚合入口的挂载全集见 `backend/main.py`；前端实际视图与宿主对应关系见 [前端路由映射](docs/FRONTEND_ROUTE_MAP.md)。

## 快速启动

### 方式一：Docker Compose（推荐，接近部署拓扑）

```bash
cp .env.example .env
# 编辑 .env：至少替换所有 replace-with-*，设置强随机 OPS_SECRET_KEY / OPS_DATA_KEY /
# OPS_ADMIN_PASS / OPS_METRICS_TOKEN、POSTGRES_PASSWORD、REDIS_PASSWORD 及 5 个
# *_AAM_CLIENT_SECRET；保持 OPS_AAM_DEV_AUTO_APPROVE=false
docker compose up -d --build
docker compose ps
```

访问 `http://aam.localhost`、`http://dev.localhost`、`http://audit.localhost`、`http://infra.localhost`、`http://obs.localhost`、`http://itsm.localhost`。Compose 包含数据库、Redis、数据初始化、旧单体 API/Worker/Scheduler、Prometheus、Traefik、六套子系统及一次性 OIDC 客户端同步任务；生产渲染与默认剔除旧单体的说明见 [生产部署](deploy/prod/README.md) 与 [发布流程](docs/RELEASING.md)。

### 方式二：本地无 Docker 六进程

```bash
cd frontend
npm ci
npm run build          # 生成 frontend/dist/{aam,dev-release,release-audit,infra,obs,itsm}
cd ..
python deploy/local_subsystems.py --admin-pass '<本地强口令>'
python deploy/smoke_subsystems.py --local --admin-pass '<同一口令>'
```

运行器在系统临时目录创建全新 SQLite（不触碰仓库 `data/`），先启动 AAM `:8181` 并自动登记 5 个本地 OIDC 客户端，再串行初始化并启动 dev/audit/infra/obs/itsm `:8182..:8186`；可选采集由恰好一个受监督 scheduler 执行。Ctrl+C 统一退出并清理，`--keep-data` 可保留排障。若反重力 `frontend/dist/itsm` 未交付，ITSM `/` 会明确返回 503 构建提示，health/API 仍可用并须在交付报告披露 SPA 延后。建议通过 `--admin-pass` 或 `OPS_ADMIN_PASS` 提供管理员口令，省略时运行器会生成只在本次进程中显示的一次性随机口令，不再使用固定弱口令。各变量与开关见 `.env.example` 及 [子系统网关说明](docs/SUBSYSTEMS_GATEWAY.md)。

### 本地开发与旧单体兼容说明

- 前端开发：`cd frontend && npm run dev`（默认 AAM 应用，端口 5173；代理 `/api`、`/ws`、`/health`、`/metrics` 到后端）。按需使用 `APP=infra` 或 `npm run build:infra` 等脚本切换子应用；多子系统联调优先使用本地六进程运行器。
- 后端热更新：`uvicorn backend.aam_portal.main:app --reload`（或其他子系统入口）。六进程/Compose 的跨域 SSO 需对应端口与 OIDC 回调一致，直接单起某个业务入口并设置 `OPS_AAM_REQUIRED=false` 仅适合局部调试。
- `start.sh` / `start.ps1` 只启动旧单体 `backend.main:app` 并显式打开采集循环；仅用于兼容/回滚/局部 API 调试。旧单体请求 `frontend/dist/index.html`，当前六应用构建不再生成该根入口，因此其网页根路径显示构建提示属预期，标准页面请使用上面的六子系统入口。
- 生产环境（`OPS_ENV=production`）拒绝弱/缺失 `OPS_SECRET_KEY`、`OPS_DATA_KEY`、`OPS_ADMIN_PASS`，拒绝 `OPS_SEED_DEMO=true`、通配 CORS 与 `OPS_AAM_DEV_AUTO_APPROVE=true`；`OPS_ALLOW_INSECURE_WEBHOOK_DEV=true` 仅允许开发/测试模式。首次无演示库仅通过环境变量初始化管理员，没有固定默认口令。

## 环境变量：分域摘要

`.env.example` 是全部环境变量的**完整清单**（含生产必填项、默认值、危险默认值说明及 Compose/HA 专用项）；`backend/core/config.py` 的 `Settings` 与各宿主启动/脚本代码定义实际读取项。本 README 只做分域摘要，不复制整张变量表；新增变量须同时更新 `Settings`、`.env.example`、Compose 透传与工程契约测试。当前模板共 192 个赋值项，其中 `OPS_*` 162 个（以脚本实测为准，模板注释中的密码学/协议示例不作为运行时密钥）。

| 分域 | 关键变量与语义（非全集） |
| --- | --- |
| 运行环境与核心安全 | `OPS_ENV`、`OPS_SECRET_KEY`、`OPS_DATA_KEY`、`OPS_DATA_KEY_PREVIOUS`/`OPS_DATA_KEYS`（MultiFernet 历史解密环）、`OPS_ADMIN_USER`/`OPS_ADMIN_PASS`、`OPS_SEED_DEMO`、`OPS_CORS_ORIGINS`、`OPS_DOCS_ENABLED`、`OPS_CSP_STRICT_STYLE`、`OPS_FORWARDED_ALLOW_IPS`、`OPS_ALLOW_LOCAL_EXEC`、`OPS_REQUIRE_CHANGE_TICKET` |
| 数据库、Redis 与连接池 | `OPS_DATABASE_URL`、`OPS_REDIS_URL`、`OPS_DB_POOL_SIZE`、`OPS_DB_MAX_OVERFLOW`、`OPS_DB_POOL_RECYCLE`、`OPS_DB_POOL_TIMEOUT`、`OPS_DB_STATEMENT_TIMEOUT_MS`、`OPS_PASSWORD_HASH_ITERATIONS`、`OPS_PASSWORD_HASH_LEGACY_ITERATIONS` |
| 调度、自监控与批量 | `OPS_USE_CELERY`、`OPS_RUN_COLLECTOR`、`OPS_COLLECT_INTERVAL`、`OPS_SCHEDULER_LEADER_NAME`/`_TTL_SECONDS`/`_RENEW_INTERVAL_SECONDS`、`OPS_PLATFORM_SELFCHECK_INTERVAL_SECONDS`（默认 3600，leader-only 平台自检）、`OPS_PLATFORM_DISK_WARN_PERCENT`（默认 85）、`OPS_BATCH_MAX_CONCURRENT_JOBS`/`_HOSTS`/`_QUEUED_JOBS`、`OPS_BATCH_JOB_TIMEOUT_SECONDS` |
| 认证、会话与 AAM/SSO | `OPS_TOKEN_EXPIRE_MINUTES`、`OPS_ACCESS_TOKEN_MINUTES`、`OPS_ACCESS_TOKEN_SECONDS`、`OPS_REFRESH_TOKEN_DAYS`、`OPS_WS_TICKET_SECONDS`、`OPS_WS_REVALIDATE_SECONDS`、`OPS_LOGIN_MAX_FAILURES`、`OPS_LOGIN_IP_MAX_FAILURES`、`OPS_LOGIN_LOCK_SECONDS`、`OPS_AAM_*`（Issuer/端点/客户端/Claims/角色映射/RS256 JWKS/会话绑定/登出回跳/开发自动同意）、`OPS_DOWNLOAD_TICKET_SECONDS`、`OPS_DUAL_CONTROL_*` |
| 通知、外连与平台告警 | `OPS_METRICS_TOKEN`、`OPS_METRICS_ALLOWED_IPS`、`OPS_ALLOW_INSECURE_WEBHOOK_DEV`、`OPS_WEBHOOK_ALLOWED_HOSTS`、`OPS_SMTP_ALLOWED_HOSTS`、`OPS_SMTP_ALLOWED_PORTS`、`OPS_WEBHOOK_TIMEOUT_SECONDS`、`OPS_WEBHOOK_MAX_RESPONSE_BYTES`、`OPS_WEBHOOK_CIRCUIT_*`；**`OPS_SMS_PROVIDER` 与 `OPS_SMS_API_KEY`**（SMS 诚实验证/发送要求，二者或 provider SPI 缺失时明确失败，不伪造成功）。渠道类型扩展 `feishu`（webhook URL/可选签名 secret）与 `sms`（provider/phone/template）；`feishu` 渠道配置存数据库，不新增同名的必需环境变量。 |
| 审计外送、供应链与平台自检 | `OPS_SIEM_WEBHOOK_URL`/`OPS_SIEM_WEBHOOK_TOKEN`/`OPS_SIEM_EXPORT_BATCH_SIZE`、`OPS_SUPPLY_CHAIN_GATE_ENABLED`/`OPS_SUPPLY_CHAIN_GATE_REQUIRED`；自监控变量见“调度、自监控与批量”，告警仅分发至渠道配置 `platform_alerts: true` 的渠道，默认不发送。 |
| 采集、Syslog、远程指标与保留 | `OPS_MAX_METRIC_POINTS`、`OPS_MAX_LOG_ENTRIES`、`OPS_RETENTION_EVERY_TICKS`、`OPS_AUDIT_RETENTION_DAYS`（默认 180；0 禁用，已入哈希链审计永不自动删除）、`OPS_ALERT_RETENTION_DAYS`、`OPS_BATCH_RETENTION_DAYS`、**`OPS_INBOX_RECEIPT_RETENTION_DAYS`**（默认 90；0 禁用）、**`OPS_PAM_GRANT_RETENTION_DAYS`**（默认 90；0 禁用，仅过期/拒绝/吊销且非活跃授权）、`OPS_REMOTE_METRICS_ENABLED`/`_TIMEOUT`/`_CONCURRENCY`、`OPS_SYSLOG_*`；`obs_incident_timeline` 沿用 `OPS_MAX_LOG_ENTRIES` 条数上限，审计链/WORM 合规归档不自动删除。 |
| 上传、软件包、流水线与镜像库 | `OPS_UPLOAD_DIR`、`OPS_MAX_BUNDLE_BYTES`、`OPS_SFTP_MAX_BYTES`、`OPS_PIPELINE_LIVE_ENABLED`、`OPS_PIPELINE_LEASE_TTL_SECONDS`、`OPS_PIPELINE_MAX_QUEUED_RUNS`/`_CONCURRENT_RUNS`、`OPS_REGISTRY_MODE`、`OPS_REGISTRY_{DEV,PREPROD,PROD}_{USER,PASSWORD}`、`OPS_REGISTRY_ALLOWED_HOSTS`、`OPS_REGISTRY_CA_FILE` |
| 证据目录、QA、密钥治理与外部接入 | `OPS_SSH_RECORDING_DIR`、`OPS_COMPLIANCE_ARCHIVE_DIR`、`OPS_QA_GATE_MODE`、`OPS_QA_MIN_COVERAGE_PERCENT`、`OPS_QA_MIN_AUTOMATION_PASS_RATE`、`OPS_QA_MAX_HIGH_VULNERABILITIES`、`OPS_SECRET_EXPIRY_SCAN_INTERVAL_SECONDS`（默认 3600，leader-only 凭据/证书到期扫描频率）、`OPS_VAULT_ADDR`/`OPS_VAULT_TOKEN`、`OPS_KMS_KEY_ID`、`OPS_LDAP_*`、`OPS_ALERT_ESCALATION_INTERVAL_SECONDS`、`OPS_K8S_DISCOVERY_*`、`OPS_PROMETHEUS_DISCOVERY_*`、`OPS_GITEA_*`、`OPS_COOLIFY_*`、`OPS_TRAEFIK_API_URL` |
| Compose、Traefik 与部署侧 | `POSTGRES_USER`/`POSTGRES_DB`/`POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`GATEWAY_HTTP_PORT`、`GATEWAY_DASHBOARD_PORT`、`OPS_COMPOSE_NETWORK`、`OPS_COMPOSE_SUBNET`、`OPS_AAM_POST_LOGOUT_REDIRECTS`、`VITE_{AAM,DEV_RELEASE,AUDIT,INFRA,OBS,ITSM}_URL`、`{DEV,AUDIT,INFRA,OBS}_AAM_CLIENT_SECRET`/`_AAM_REDIRECT_URI`、`ITSM_AAM_CLIENT_SECRET`/`ITSM_AAM_REDIRECT_URI`（`bank-itsm-service-hub`）；HA 变量 `POSTGRES_REPLICATION_*`、`POSTGRES_PRIMARY_HOST`、`POSTGRES_UPSTREAM_HOST`、`POSTGRES_MAX_CONNECTIONS`、`HA_API1_PORT`、`HA_API2_PORT` |

补充约束：

- `.env` 不提交版本库；`OPS_SECRET_KEY` 与 `OPS_DATA_KEY` 必须独立强随机，`OPS_DATA_KEY` 丢失将导致历史密文不可解密。Compose 会自动注入若干内部值（如 `OPS_FRONTEND_DIST`、`AAM_INTERNAL_URL`、`CELERY_BROKER_URL`、`CELERY_RESULT_BACKEND`），其定义见 `docker-compose.yml` 与 `.env.example`。
- 生产 Harbor 与 registry 凭据按环境三套隔离；`OPS_REGISTRY_ALLOWED_HOSTS` 为空时真实模式 fail closed；未配置 Vault/KMS/LDAP/外部发现/供应链验签器时相关能力保持 `unconfigured`/明确失败，不伪造成功。
- 通知出站复用 SSRF/私网回环白名单、元数据地址阻断、超时/响应上限，不因演示模式绕过占位地址拒绝。
- **飞书**（`channel_type=feishu`）：`config.webhook_url` 必填，`config.secret` 可选；按飞书签名规范在请求体附 `timestamp`/`sign`，POST `{"msg_type":"text","content":{"text":...}}`，仅 HTTP 2xx 记为成功；占位 URL 拒绝且不走 demo 模拟。
- **SMS**（`channel_type=sms`）：`config.provider`/`phone`/`template` 必填，回传时手机号掩码；`OPS_SMS_PROVIDER` 与 `OPS_SMS_API_KEY` 任一缺失，或 `config.provider` 与环境不一致时，配置校验与 dispatch 均明确失败。即便环境齐全也只允许保存配置，真实发送还必须注册 `register_sms_provider` SPI；仓库未内置真实供应商，未注册时诚实返回失败、不走演示成功。

## 工程化门禁与测试

工程配置集中在 `pyproject.toml`：项目版本 **3.1.0**、`requires-python = ">=3.11"`；Ruff 目标 `py311`、行宽 120，选择 `E/F/I/B/UP` 并保留精确的 per-file ignores；`[tool.pytest.ini_options]` 设置 `testpaths = ["tests"]`、单测超时与慢用例报告。`[tool.mypy]` 按 `files` 显式门禁 **37 个模块**（阶段 A 新增 `backend/core/service_tokens.py`），`mypy` 无参即检查该清单；未列入模块仍会被导入分析类型信息，但自身历史诊断不纳入门禁。`requirements-dev.txt` 固定 Ruff/mypy 等门禁工具并包含仅测试使用的 PyYAML；`requirements.txt` 的运行时依赖均有上界。

GitHub Actions CI（`.github/workflows/ci.yml`）定义 **9 个作业**：

| 作业 | 主要步骤 |
| --- | --- |
| `backend` | Python 3.11/3.12 矩阵；安装依赖并构建 6 个前端 dist（含反重力 itsm）；Ruff、Bandit（medium+ 与分诊基线）、无参 mypy、`pytest --cov=backend --cov-branch --cov-fail-under=75` |
| `postgresql` | PostgreSQL 16 服务；迁移与 PostgreSQL 认证/会话测试（`test_migrations.py`、`test_pg_auth.py`），再对旧单体登录做 200 冒烟 |
| `docker-build` | 本地构建 `deploy/Dockerfile` 镜像并 `docker image inspect`，不推送仓库 |
| `rendered-compose-integration` | CI 专属临时拓扑；readiness、共享卷 recreate、Celery batch/pipeline、Redis 恢复、无单体备份与隔离恢复演练 |
| `frontend` | Node 22；`npm ci`、type-check、Vitest、覆盖率、ESLint、Stylelint、Prettier check 与 6 应用构建 |
| `e2e-smoke` | 构建 6 应用，启动本地六进程，解析 Playwright 实际结果；failed 或非预期 skipped 均失败，日志始终上传 |
| `redis` | Redis 7 服务；状态存储/Celery 配置回归测试 |
| `dependency-audit` | `pip-audit -r requirements.txt` 与生产 npm 依赖高危审计 |
| `smoke` | 启动本地六进程并运行 `deploy/smoke_subsystems.py --local` SSO/网关冒烟；itsm SPA 缺失时按任务书披露延后 |

## 版本与发布一致性

- 当前统一版本：`pyproject.toml`、`backend/core/config.py` 的 `APP_VERSION`、`frontend/package.json`、`CHANGELOG.md` 标题与本 README 均为 **3.1.0**。
- `frontend/package.json`（及 `package-lock.json`）已随合并同步为 `3.1.0`；发版前仍应核对前后端版本一致。
- 版本号契约由 `tests/test_engineering_contract.py` 校验；Compose 服务数、CI 作业数、mypy 模块清单、`.env.example` 覆盖、API 模块清单、文档与数据字典同步也在该测试与专门回归测试中核对。
- git tag、远端 push 与生产部署不由仓库脚本自动执行；LICENSE 类型待用户明确选择，当前不虚构许可证文件。流程见 [发布流程](docs/RELEASING.md)。

## 安全要点

- **身份与会话**：业务子系统强制 AAM OIDC/PKCE + state Cookie 绑定；AAM 签发 RS256 令牌并通过 JWKS 校验；本地角色三权分立与 SoD 由后端强制。短期 access token + 旋转 refresh Cookie + 一次性 WS/下载票据，用户角色/口令变化即时使旧会话失效。阶段 A 机器凭据在 `backend/core/service_tokens.py` 每请求验证 RS256、显式目标 aud/scope/exp/iss、JWKS 与 `/oauth/introspect` 撤销；依赖不可达或不明 fail-closed，不沿用调用方 client_id 冒充受众。
- **阶段 A 工作流、事件与通知**：v38 工作流版本定义只读、会签/或签/委托/超时 unknown、数据库条件原子决定；通用领域事件 outbox + 幂等消费/租约/死信不盲目重试不明副作用；通知中心保留告警 outbox 恢复/升级语义并支持订阅/偏好/DND/值班代理/摘要（scheduler leader-only）。v39 ITSM Problem/KnownError/Knowledge/SLA/ImprovementAction 只经 ITSM 宿主写入，知识审核/发布/退役由工作流 adapter 重验证据后生效，不执行生产命令。
- **凭据与执行**：`OPS_DATA_KEY` 加密资产/渠道等敏感字段；生产强制独立强密钥。本机 `local` 执行默认关闭，仅显式开启且 admin 可用；SSH 主机密钥必须 admin 确认指纹，禁止首次自动信任。批量/SSH/流水线执行经过门禁、命令护栏、审计与可选的 PAM JIT。
- **冻结与变更门禁**：统一发布冻结 `change_freeze_windows` 与基础设施封网 `change_windows` 的有效读模型；任一来源的全局冻结同时阻断生产发布与 infra/batch 高影响写，应用/操作域定向窗口不越界，统一 `[starts_at, ends_at)`；CR 豁免仅按 `change_tickets` 对 infra/batch 生效，发布封板不接受该豁免。详见 [数据模型](docs/DATA_MODEL.md)。
- **审计与证据**：业务审计/AAM 审计为哈希链，导出注意脱敏；保留策略不自动删除已入链审计、WORM 归档与录像证据，目录占用与手工清理要求见 [数据模型](docs/DATA_MODEL.md) 与 [运维手册](docs/OPERATIONS.md)。
- **上传与出站**：上传采用安全相对名、原子落盘和大小上限；webhook/SMTP/SIEM/发现源等出站受 SSRF 白名单、TLS/超时/响应上限与最小权限约束。生产关闭 API 文档/CORS 通配并启用安全头。
- **漏洞报告**：详见 [SECURITY.md](SECURITY.md)（联系方式与 PGP 指纹为待替换占位）。

## 子系统边界、测试与投产后自检

- **本地六进程冒烟**：`python deploy/smoke_subsystems.py --local --admin-pass '<口令>'` 验证六系统健康、独立静态资源、未登录拒绝、AAM HTML 登录、五业务域免密、篡改 state/code、登出收敛等；Compose 网关模式用 `--gateway http://127.0.0.1`。反重力 `dist/itsm` 未交付前 ITSM SPA 项明确延后并披露。
- **针对性测试**：`pytest tests/test_engineering_contract.py tests/test_freeze_model_consistency.py tests/test_gateway_config.py tests/test_subsystem_aam_sso.py tests/test_stagea_host.py tests/test_migrations.py -q`。完整门禁先构建六个前端 dist，再运行 `pytest tests -q --cov=backend --cov-branch --cov-fail-under=75`；前端命令为 `cd frontend && npm run type-check && npm test && npm run lint && npm run lint:css && npm run format:check && npm run build`。
- **编排离线/实时验收**：`python -m backend.scripts.verify_compose_stack --mode standalone --dry-run` 与 `--mode ha --dry-run` 校验环境透传、探针、弱默认值与日志轮转；去掉 `--dry-run` 后检查六子系统健康、AAM OIDC 发现、`/metrics` 令牌门禁、Scheduler 选主与 Celery 连通性。退出码 0 通过、1 FAIL、2 UNCONFIGURED，缺失外部配置如实报告。
- **投产自检**：`python -m backend.scripts.prod_readiness_check --format markdown`（或 `--format json --strict`）核验生产密钥、门禁开关、KMS/Vault/LDAP/Harbor/SIEM 状态、数据库池、审计哈希链与最近 WORM 归档，未接入项显示 `unconfigured`/`warn`。
- **Prometheus 自身监控**：`deploy/prometheus.yml` 配置 **6 个子系统宿主抓取目标**（AAM、dev、audit、infra、obs、itsm；已移除退役单体目标避免误告警），挂载 `deploy/prometheus-rules.yml` 最小规则集并沿用 `/metrics` 独立 Bearer 令牌与 Prometheus 凭据文件注入。阶段 A 新增 itsm target 后须人工重启 Prometheus，文件写入本身不会热加载。
- **环境变量与保留**：变量全集只看 [`.env.example`](.env.example)，生产上线、备份/恢复与应急步骤只看 [运维手册](docs/OPERATIONS.md)，子系统路由与 SSO 只看 [网关说明](docs/SUBSYSTEMS_GATEWAY.md)，数据字典与保留口径只看 [数据模型](docs/DATA_MODEL.md)。

## 文档索引

- [架构设计](docs/ARCHITECTURE.md)
- [数据模型与冻结窗口决策](docs/DATA_MODEL.md)
- [运维与上线手册](docs/OPERATIONS.md)
- [发布流程](docs/RELEASING.md)
- [子系统网关与 SSO](docs/SUBSYSTEMS_GATEWAY.md)
- [阶段 A 架构、威胁模型与 RPO/RTO](docs/STAGE_A_ARCHITECTURE.md)
- [阶段 A 交付与门禁实测报告](docs/STAGE_A_DELIVERY.md)
- [银行生产准入清单](docs/BANK_PRODUCTION_READINESS.md)
- [银行治理中心 Python API](docs/BANK_GOVERNANCE_API.md)
- [前端路由映射](docs/FRONTEND_ROUTE_MAP.md)
- [AAM 登录接入](docs/AAM_INTEGRATION.md)
- [安全策略](SECURITY.md)
- [仓库维护与处置边界](docs/REPOSITORY_MAINTENANCE.md)
- [Bandit 分诊基线](docs/BANDIT_BASELINE.md)
- [变更记录](CHANGELOG.md)
- [v3.0.0 历史发布审计](docs/RELEASE_AUDIT.md)
