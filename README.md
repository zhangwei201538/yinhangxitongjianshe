# AETHER-OPS — 软硬一体化可观测性、运维管控与发布审核中心

当前版本 **3.0.0**。一套集 **CMDB、指标与日志可观测性、告警规则引擎、批量自动化运维、Web SSH 真终端、安全审计、发布审核、研发交付与 RBAC** 于一体的运维管控系统。发布变更/文档审核系统已合并进统一登录与统一数据库，并保留独立页面；在 v2.6 的八个发布审核页面与可配置 AAM OAuth2/OIDC 登录验证之上，v3.0 增加应用档案与变量、可视化流水线、软件/升级包制品库，以及可切换的 Harbor/OCI Registry v2 真实镜像晋级（默认仍为离线模拟模式）。

## 目录结构

```text
ops_control_center/
├── backend/
│   ├── main.py                  # FastAPI 入口：REST/WS、安全头、/metrics、SPA 托管与回退
│   ├── scheduler.py             # 独立采集/告警循环进程（python -m backend.scheduler）
│   ├── core/
│   │   ├── config.py            # 环境变量配置、共享运行时开关、Harbor 凭据/白名单/CA 与不安全默认告警
│   │   ├── database.py          # SQLAlchemy 引擎（SQLite / PostgreSQL）
│   │   ├── security.py          # 口令、JWT、RBAC、WS 票据、登录限流
│   │   ├── state_store.py       # Redis/内存共享状态（票据防重放、限流、吊销）
│   │   ├── token_service.py     # 不透明刷新令牌的创建、单次轮换与吊销
│   │   ├── pagination.py        # 列表分页/排序（兼容旧列表响应）
│   │   ├── crypto.py            # 凭据字段加密（Fernet / enc:v1）
│   │   └── migrations.py        # 版本化、幂等的 SQLite/PostgreSQL 迁移
│   ├── api/                     # auth / dashboard / cmdb / observability / alerts / batch / audit / users / ssh / release_audit / apps / permissions / variables / pipelines / registries / collaborations / wiki / packages
│   ├── release_audit/           # 发布审核引擎、规则、RAG、SQLAlchemy 存储适配、演示种子
│   ├── services/aam_service.py  # AAM/OIDC 授权码 + PKCE、用户信息校验与账号映射
│   ├── models/ schemas/         # 运维基础表 + 发布审核表 + v3 应用/变量/流水线/镜像/协作/Wiki/制品表；Pydantic 契约
│   ├── services/                # 采集、告警、日志、批量、SSH、保留策略、命令护栏、变量/发布包/可视化流水线/镜像适配
│   │   ├── account_bootstrap.py # 启动时默认口令轮换/演示账号禁用（幂等）
│   │   ├── registry_service.py   # 三环境镜像晋级 + Harbor/OCI Registry v2 适配（白名单/TLS/Bearer、blob 与索引复制、失败流水）
│   │   ├── session_control.py   # 会话吊销与 WS 连接联动
│   │   ├── ws_registry.py       # 按 sid/username 索引的在线 WS 注册表
│   │   └── ws_session.py        # 每消息 O(1) 复核 + 周期 DB 复核
│   └── tasks/celery_app.py      # Celery worker（仅批量任务，无 beat 重复采集）
├── frontend/
│   ├── package.json             # 前端 package 版本为 3.0.0；dev/build/type-check/test 脚本与锁定依赖
│   ├── package-lock.json
│   ├── vite.config.ts           # base=/static/，产物输出 frontend/dist
│   ├── tailwind.config.js       # 构建期 Tailwind（无运行时 CDN）
│   ├── index.html               # Vite 入口
│   ├── src/
│   │   ├── main.ts App.vue
│   │   ├── router/              # History 模式路由与角色守卫
│   │   ├── stores/              # Pinia：auth / ui / system / cmdb
│   │   ├── views/               # 八个功能域 + 安全与治理页面（运维、发布审核、研发交付、监控协同、Wiki、制品库、设置）
│   │   ├── components/ReleaseAuditResult.vue # 发布审核 Diff/Trace/报告展示
│   │   ├── components/          # 布局、弹窗、分页、图表、Toast、确认框
│   │   ├── charts/              # ECharts 选项与已转义的 tooltip
│   │   ├── composables/         # 可见性感知轮询、过期响应保护、弹窗栈
│   │   └── utils/               # 校验、HTML 转义、时区转换、批任务退避
│   ├── tests/                   # Vitest：XSS/校验/时区/退避/图表选项/发布审核导航/AAM 登录入口
│   └── dist/                    # `npm run build` 产物，由 FastAPI 托管
├── deploy/
│   ├── Dockerfile               # 多阶段：Node 构建 → Python wheels → 非 root 运行时
│   ├── prometheus.yml           # Bearer credentials_file 抓取 /metrics
│   └── prometheus-entrypoint.sh # 从环境注入抓取令牌
├── tests/                       # pytest（独立临时 SQLite，绝不触碰 data/ops_center.db；上传目录重定向到 tmp_path）
├── .github/workflows/ci.yml     # CI：Python 3.11/3.12 矩阵、PostgreSQL 16 迁移/登录冒烟、Ruff、mypy、pytest；Node 22 前端测试与构建
├── data/uploads/                # 本地默认上传根（运行期生成；软件包 packages/ 与架构图 architecture/）
├── pyproject.toml               # 工程元数据 3.0.0 与 ruff / mypy / pytest 门禁配置
├── docs/ARCHITECTURE.md
├── docs/OPERATIONS.md
├── docs/RELEASE_AUDIT.md        # 发布审核、投产日期变量、标准化流水线、审批与批量部署说明
├── docs/AAM_INTEGRATION.md      # AAM/OIDC 登录验证配置、账号映射与错误码
├── docs/UI_DESIGN.md            # OpenDesign 设计评审落地的设计系统与页面视觉说明
├── docker-compose.yml           # PostgreSQL + Redis(密码) + API + Worker + Scheduler + Prometheus
├── .env.example                 # 部署变量模板（不含真实密钥）
├── .dockerignore
├── requirements.txt
├── requirements-dev.txt          # 测试/门禁依赖（pytest、PyYAML、ruff、mypy；仅测试需要 PyYAML）
├── docs/handoff/                 # 交接与审查记录（由发布/合规负责人维护）
├── start.ps1                     # Windows 本地单进程启动（绑定 127.0.0.1，显式开启采集循环）
└── start.sh                      # 单进程本地启动（显式开启采集循环）
```

## 快速启动

### 方式一：本地单进程（SQLite + 线程池）

#### Linux / macOS

```bash
python -m venv .venv
# 先激活刚创建的虚拟环境（按所用 shell 选择对应的 activate 脚本）
python -m pip install -r requirements.txt
cd frontend
npm ci
npm run build
cd ..
cp .env.example .env                              # 填写 OPS_SECRET_KEY / OPS_DATA_KEY / OPS_ADMIN_PASS 等占位值
export OPS_ENV=production                         # 本地调试可显式设为 development（生产模式校验更严格）
export OPS_SECRET_KEY="$(python -c 'import secrets;print(secrets.token_urlsafe(48))')"
export OPS_DATA_KEY="$(python -c 'import secrets;print(secrets.token_urlsafe(48))')"
export OPS_ADMIN_PASS="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')"
export OPS_RUN_COLLECTOR=true                     # 本地由 API 进程负责采集
export OPS_METRICS_TOKEN=change-me-scrape-token
bash start.sh
```

#### Windows (PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
cd frontend; npm ci; npm run build; cd ..
Copy-Item .env.example .env                       # 按需填写环境变量
$env:OPS_SECRET_KEY = [Convert]::ToBase64String((1..32 | ForEach-Object { Get-Random -Maximum 256 }))
$env:OPS_ADMIN_PASS = "请替换为强随机密码"
$env:OPS_METRICS_TOKEN = "change-me-scrape-token"
.\start.ps1
```

> **Windows 原生运行说明**：`start.ps1` 默认仅监听 `127.0.0.1:8000`（不暴露公网）且不打印任何默认口令。Windows 下无 Unix PTY（`fcntl`/`pty`/`termios`），应用可正常启动，远程 SSH（`password`/`key`）、批量运维、监控告警均可正常使用；但访问 `local` 本机 PTY 终端会明确返回“当前平台不支持本地 PTY”错误并关闭连接。

打开 `http://127.0.0.1:8000`。**没有默认口令，也没有默认演示数据**：管理员初始密码必须来自 `OPS_ADMIN_PASS`；生产模式还要求至少 32 字符且非占位的 `OPS_SECRET_KEY`/`OPS_DATA_KEY`、强管理员密码，缺失或弱配置直接拒绝启动。不再创建固定 `sre_ops` 账号；旧库中的该共享账号会被禁用。首次建库业务表全为空；仅显式 `OPS_SEED_DEMO=true`（非生产）才写入演示业务数据，且仍不会创建固定口令账号。本机节点 `auth_type=local` 默认关闭，确需时显式设置 `OPS_ALLOW_LOCAL_EXEC=true`，且仅 admin 可创建/修改/执行。前端必须先构建；未构建时根路径会显示构建提示。

`start.sh` / `start.ps1` 不预先判断账号配置，直接启动 uvicorn；缺失必要的 `OPS_SECRET_KEY` 或 `OPS_ADMIN_PASS` 时由应用启动过程给出中文错误并退出。

开发模式（热更新）：后端 `uvicorn backend.main:app --reload`，前端 `cd frontend && npm run dev`（Vite 将 `/api`、`/ws`、`/health`、`/metrics` 代理到 8000）。代理刻意不设置 `changeOrigin`（保留浏览器 Host），确保 `localhost:5173` 下 refresh/logout 的同源校验正常；`/api` 与 `/ws` 两个代理项都转发 WebSocket（实时日志流位于 `/api/v1/observability/ws/logs`）。开发服务器 base 为 `/`，入口是 `http://localhost:5173/`，任意前端路由可直接打开或刷新；生产构建仍使用 `/static/`。

### 方式二：Docker Compose（PostgreSQL + Redis + 上传卷 + API/Worker/Scheduler + Prometheus）

```bash
cp .env.example .env
# 编辑 .env：替换所有 replace-with-*，Redis 密码使用 A-Za-z0-9
docker compose up -d --build
```

- Web UI：`http://127.0.0.1:8000`
- Swagger：仅非生产模式且 `OPS_DOCS_ENABLED=true` 时开放 `/docs`；生产模式始终关闭。
- Prometheus：`http://127.0.0.1:9090`
- Redis 不发布宿主机端口；PostgreSQL 只在 compose 网络内可达。
- API/Worker 均使用 PostgreSQL；Scheduler 独占采集/告警循环；`aether-api`、`celery-worker`、`scheduler` 共用 `uploads` 命名卷（挂载到 `/app/data/uploads`）并接收同一组上传/流水线/Harbor 环境变量。
- Scheduler 显式接收 `OPS_MAX_METRIC_POINTS` / `OPS_MAX_LOG_ENTRIES` / `OPS_AUDIT_RETENTION_DAYS` / `OPS_RETENTION_EVERY_TICKS` / `OPS_SEED_DEMO`；API、Worker、Scheduler 统一接收 `OPS_ENV`。SSH 主机指纹保存在资产表中，由 admin 首次确认/变更确认，不再使用可写 `known_hosts` 卷。

### 能力边界、采集真实性与生产部署注意事项

- **真实采集 vs 仿真数据**：
  - `local`：通过 `psutil` 采集当前管控机真实指标（需显式 `OPS_ALLOW_LOCAL_EXEC=true` 且仅 admin 可管理/执行；Windows 下不支持本地 PTY）。
  - `password` / `key`：TCP 端口探活，并在 `OPS_REMOTE_METRICS_ENABLED=true` 时通过 Paramiko 执行只读 `/proc`、`df`、`nproc` 脚本采集真实 Linux 主机指标；采集失败时状态置为 `unknown`，不伪造数据。
  - `simulated`：纯仿真节点，用于功能演示/联调，指标随机漂移且交互终端为仿真命令行，不对应真实服务器。
- **数据库选型与单写者限制**：
  - 本地 SQLite 已启用 `PRAGMA foreign_keys=ON`、`journal_mode=WAL`、`busy_timeout=5000`，受限于 SQLite **单写者锁**，仅建议用于单 API 进程（`workers=1`）本地运行或测试；不要在 SQLite 下运行多 API Worker 或并发 Scheduler + Celery Worker 写入。
  - 容器及多进程部署请使用 PostgreSQL（`requirements.txt` 已包含 `psycopg[binary]`，通过 `OPS_DATABASE_URL` 配置）。
- **单采集者与 Celery 说明**：仅允许一个进程设置 `OPS_RUN_COLLECTOR=true`（Compose 中由 `scheduler` 独占）；Celery 仅用于批量任务异步执行，未启用 `beat` 定时巡检以避免重复采集。
- **生产必填环境变量**：`OPS_SECRET_KEY`、`OPS_DATA_KEY`（需独立备份，丢失将无法解密已存储凭据）、`OPS_ADMIN_PASS`、`OPS_METRICS_TOKEN`、`POSTGRES_PASSWORD`、`REDIS_PASSWORD`（Compose）。
- **数据保留与备份升级**：`OPS_AUDIT_RETENTION_DAYS` 控制审计日志保留天数（默认 180，设为 `0` 禁用自动删除），审计删除不可逆，请按合规要求谨慎配置。升级前请先备份数据库及 `OPS_DATA_KEY`、`data/known_hosts`；启动时自动运行幂等表结构迁移（`backend/core/migrations.py`）。

## 上传存储与共享运行时开关

- **上传根**：`OPS_UPLOAD_DIR` 指定持久化上传根，本地默认 `data/uploads`，Compose 默认 `/app/data/uploads` 并挂载命名卷 `uploads`。其下分为 `packages/`（≤ 500MB 的直传软件包/升级包）与 `architecture/`（PNG/SVG/JPG 应用架构图，最大 10MB）。`backend/api/packages.py` 的 `_package_upload_dir()` 在每次调用时从 `settings.UPLOAD_DIR` 派生目录，不缓存导入期路径。
- **新记录与流式落盘**：新上传的软件包 `file_path` 与架构图 `architecture_image_path` 只保存安全的相对文件名（例如 `uuid_sanitizedname`、`app_<id>_<uuid>.<ext>`）。软件包分块读取、SHA-256 计算与写盘通过 Starlette `run_in_threadpool` 移到工作线程；先写同目录 `.<目标>.<uuid>.part`，校验非空且不超过 500MB 后用 `os.replace` 原子落位。超限返回 413、空文件返回 400；失败清理临时文件。数据库提交失败时回滚并删除刚写入的新文件。架构图写盘同样在工作线程原子写入；外链登记模式要求 64 位十六进制 SHA256。
- **旧绝对路径兼容**：读取时若记录的绝对路径仍位于当前上传根内且文件存在，直接使用；若仍是旧布局 `.../<packages|architecture>/<basename>`，则只回退到当前对应根下的同名安全 basename。无需改写数据库即可迁移上传卷挂载前缀；保留原文件名是兼容前提。路径穿越、根外绝对路径、缺失文件一律返回 404。
- **测试隔离**：`tests/conftest.py` 的 autouse fixture 将每个测试的 `settings.UPLOAD_DIR` 指到该测试的 `tmp_path/uploads`，结束后由 `monkeypatch` 恢复，不污染本地真实上传目录。
- **Live 流水线默认关闭**：`OPS_PIPELINE_LIVE_ENABLED` 默认 `false`（仅 `true`/`false`，大小写不敏感，其它值回退默认）。关闭时创建/更新 `live` 流水线以及触发 `live` 运行均由 API/服务返回 403；`simulation` 模式保持可用，只有显式设为 `true` 才放行 `live`。Compose 将同一开关透传给 API、Worker、Scheduler。
- **Harbor 真实晋级是显式选择**：`OPS_REGISTRY_MODE` 默认 `simulation`（不联网，保持 digest）；设为 `harbor` 后调用真实 Registry v2 适配器，绝不静默降级。需同时配置：三套环境各自独立的账号——`OPS_REGISTRY_DEV_USER` / `OPS_REGISTRY_DEV_PASSWORD`、`OPS_REGISTRY_PREPROD_USER` / `OPS_REGISTRY_PREPROD_PASSWORD`、`OPS_REGISTRY_PROD_USER` / `OPS_REGISTRY_PROD_PASSWORD`；非空的 `OPS_REGISTRY_ALLOWED_HOSTS` 白名单（条目为 `host` 或 `host:port`，空表 fail closed）；HTTPS 使用系统信任库或 `OPS_REGISTRY_CA_FILE` 指向的 CA；应用的源/目标仓库地址必须是白名单内的 `https://`（仅回环地址的本地测试允许明文 `http://`）。真实模式按 digest 挂载/复制 blob 并递归复制 manifest list/index，本地校验 SHA-256；失败或被拒绝的晋级落 `failed`/`rejected` 流水。安全规则、复制流程与已知限制见 [架构设计](docs/ARCHITECTURE.md) 与 [运维手册](docs/OPERATIONS.md)。

## 平台设置

全部配置集中在 `backend/core/config.py` 的 `Settings` 类，并在 `.env.example` 提供模板项；下表按用途列全所有 `OPS_*` 变量（`POSTGRES_*`、`REDIS_PASSWORD` 等部署侧变量见 Compose）。新增设置必须同时补 `Settings`、`.env.example`、Compose 透传与本表，`tests/test_engineering_contract.py` 会断言模板覆盖率。

### 基础与存储

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `OPS_DATABASE_URL` | `sqlite:///./data/ops_center.db` | 数据库连接串；生产用 `postgresql+psycopg://` |
| `OPS_UPLOAD_DIR` | `/app/data/uploads` | 上传根：软件包 `packages/` 与架构图 `architecture/` |
| `OPS_ALLOW_LOCAL_EXEC` | `false` | 本机 PTY/批量执行总开关，默认关闭 |

### 认证与会话

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `OPS_ENV` | `production` | `production` 启用严格启动校验；`development`/`test` 仅供本地调试 |
| `OPS_SECRET_KEY` | `replace-with-at-least-32-random-bytes` | JWT 签名密钥；生产必须 ≥32 字符随机值，缺失/占位拒绝启动 |
| `OPS_DATA_KEY` | `replace-with-a-separate-random-field-encryption-key` | 独立字段加密密钥；生产必须 ≥32 字符且与签名密钥不同，丢失即无法解密旧密文 |
| `OPS_ADMIN_USER` | `admin` | 初始管理员用户名 |
| `OPS_ADMIN_PASS` | `replace-with-a-strong-initial-admin-password` | 管理员初始口令（必须来自环境变量）；生产要求 ≥12 位且至少三类字符、非弱口令 |
| `OPS_SEED_DEMO` | `false` | 仅显式 true 才写入演示业务数据；不会创建固定口令账号，生产禁止开启 |
| `OPS_CORS_ORIGINS` | `http://127.0.0.1:8000` | 逗号分隔 CORS 来源 allowlist；生产禁止 `*` |
| `OPS_DOCS_ENABLED` | `true` | 非生产是否开放 Swagger/OpenAPI；生产始终关闭 |
| `OPS_METRICS_ALLOWED_IPS` | `(空)` | `/metrics` 可选来源 IP/CIDR allowlist（空 = 仅校验令牌/管理员身份） |
| `OPS_METRICS_TOKEN` | `replace-with-a-long-random-metrics-token` | `/metrics` 独立 Bearer 令牌；为空则拒绝全部抓取 |
| `OPS_ALLOW_INSECURE_WEBHOOK_DEV` | `false` | 显式允许本地开发使用 http webhook（生产禁止，私网仍需 allowlist） |
| `OPS_WEBHOOK_ALLOWED_HOSTS` | `(空)` | 企业内网 webhook allowlist（`host` 或 `host:port`，精确匹配） |
| `OPS_SMTP_ALLOWED_HOSTS` | `(空)` | 企业内网 SMTP 主机 allowlist（`host` 或 `host:port`） |
| `OPS_SMTP_ALLOWED_PORTS` | `465,587` | SMTP 允许端口 allowlist |
| `OPS_WEBHOOK_TIMEOUT_SECONDS` | `5` | 出站 webhook/SMTP 连接超时（秒） |
| `OPS_WEBHOOK_MAX_RESPONSE_BYTES` | `65536` | webhook 响应读取上限（超过即失败） |
| `OPS_FORWARDED_ALLOW_IPS` | `127.0.0.1` | 信任 `X-Forwarded-*` 的代理 IP/CIDR |
| `OPS_TOKEN_EXPIRE_MINUTES` | `720` | 旧版 token TTL（兼容保留） |
| `OPS_ACCESS_TOKEN_MINUTES` | `30` | 短期 access token 有效期（分钟） |
| `OPS_ACCESS_TOKEN_SECONDS` | `0` | 测试/应急秒级覆盖（0 = 用分钟配置） |
| `OPS_REFRESH_TOKEN_DAYS` | `7` | refresh Cookie 有效期（天） |
| `OPS_WS_TICKET_SECONDS` | `30` | WS 一次性票据 TTL |
| `OPS_WS_REVALIDATE_SECONDS` | `2` | WS 会话全库复核周期（秒） |
| `OPS_LOGIN_MAX_FAILURES` | `5` | 单账号连续失败上限 |
| `OPS_LOGIN_IP_MAX_FAILURES` | `20` | 单来源 IP 失败上限（防口令喷洒） |
| `OPS_LOGIN_LOCK_SECONDS` | `300` | 锁定时长（秒） |

### 运行与共享状态

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `OPS_USE_CELERY` | `false` | 批量任务是否走 Celery |
| `OPS_REDIS_URL` | `(空)` | 共享票据/限流/吊销状态；多 Worker 必填 |
| `OPS_RUN_COLLECTOR` | `false` | 本进程是否运行采集/告警循环 |
| `OPS_COLLECT_INTERVAL` | `5` | 采集周期（秒） |

### 采集与保留

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `OPS_MAX_METRIC_POINTS` | `300` | 单主机指标保留条数 |
| `OPS_MAX_LOG_ENTRIES` | `2000` | 日志保留条数 |
| `OPS_AUDIT_RETENTION_DAYS` | `180` | 审计保留天数（0 = 不删） |
| `OPS_RETENTION_EVERY_TICKS` | `60` | 保留清理间隔（采集轮次） |
| `OPS_REMOTE_METRICS_ENABLED` | `true` | 是否经 SSH 采集真实指标 |
| `OPS_REMOTE_METRICS_TIMEOUT` | `8` | 单次远程采集超时（秒） |
| `OPS_REMOTE_METRICS_CONCURRENCY` | `16` | 远程采集并发上限 |

### 批量执行

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `OPS_BATCH_MAX_CONCURRENT_JOBS` | `4` | 批量任务并发上限 |
| `OPS_BATCH_MAX_CONCURRENT_HOSTS` | `16` | 单任务主机并发上限 |
| `OPS_BATCH_MAX_QUEUED_JOBS` | `100` | 排队上限（超出 503） |
| `OPS_BATCH_JOB_TIMEOUT_SECONDS` | `600` | watchdog 回收超时（0 = 关闭） |

### 流水线与镜像库

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `OPS_PIPELINE_LIVE_ENABLED` | `false` | 是否允许流水线 `execution_mode=live`（默认拒绝） |
| `OPS_REGISTRY_MODE` | `simulation` | `simulation`（默认离线）或 `harbor` |
| `OPS_REGISTRY_DEV_USER` | `replace-with-dev-registry-user` | dev 镜像库账号 |
| `OPS_REGISTRY_DEV_PASSWORD` | `replace-with-dev-registry-password` | dev 镜像库口令 |
| `OPS_REGISTRY_PREPROD_USER` | `replace-with-preprod-registry-user` | preprod 镜像库账号 |
| `OPS_REGISTRY_PREPROD_PASSWORD` | `replace-with-preprod-registry-password` | preprod 镜像库口令 |
| `OPS_REGISTRY_PROD_USER` | `replace-with-prod-registry-user` | prod 镜像库账号 |
| `OPS_REGISTRY_PROD_PASSWORD` | `replace-with-prod-registry-password` | prod 镜像库口令 |
| `OPS_REGISTRY_ALLOWED_HOSTS` | `(空)` | 逗号分隔主机白名单；空表 fail closed |
| `OPS_REGISTRY_CA_FILE` | `(空)` | 内网 CA PEM 路径（空 = 系统信任库） |

### Syslog 接收器

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `OPS_SYSLOG_ENABLED` | `false` | 是否启用 syslog UDP/TCP 接收器 |
| `OPS_SYSLOG_BIND` | `0.0.0.0` | 监听地址 |
| `OPS_SYSLOG_PORT` | `5140` | 监听端口（默认 5140，非特权） |
| `OPS_SYSLOG_ALLOWED_CIDRS` | `(空)` | 来源 CIDR 白名单 |
| `OPS_SYSLOG_RATE_LIMIT_PER_SOURCE` | `200` | 单来源限速（条/秒） |
| `OPS_SYSLOG_MAX_TCP_CONNECTIONS` | `64` | TCP 并发上限 |

### AAM 登录

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `OPS_AAM_ENABLED` | `false` | 见 `.env.example` 注释 |
| `OPS_AAM_REQUIRED` | `false` | 见 `.env.example` 注释 |
| `OPS_AAM_PROVIDER_NAME` | `AAM` | 见 `.env.example` 注释 |
| `OPS_AAM_ISSUER` | `https://aam.example.internal` | 见 `.env.example` 注释 |
| `OPS_AAM_AUTHORIZATION_URL` | `(空)` | 见 `.env.example` 注释 |
| `OPS_AAM_TOKEN_URL` | `(空)` | 见 `.env.example` 注释 |
| `OPS_AAM_USERINFO_URL` | `(空)` | 见 `.env.example` 注释 |
| `OPS_AAM_CLIENT_ID` | `replace-with-aam-client-id` | 见 `.env.example` 注释 |
| `OPS_AAM_CLIENT_SECRET` | `replace-with-aam-client-secret` | 见 `.env.example` 注释 |
| `OPS_AAM_REDIRECT_URI` | `https://ops.example.internal/api/v1/auth/aam/callback` | 见 `.env.example` 注释 |
| `OPS_AAM_SCOPES` | `openid profile email` | 见 `.env.example` 注释 |
| `OPS_AAM_USERNAME_CLAIM` | `preferred_username` | 见 `.env.example` 注释 |
| `OPS_AAM_DISPLAY_NAME_CLAIM` | `name` | 见 `.env.example` 注释 |
| `OPS_AAM_EMAIL_CLAIM` | `email` | 见 `.env.example` 注释 |
| `OPS_AAM_ALLOWED_EMAIL_DOMAINS` | `example.internal` | 见 `.env.example` 注释 |
| `OPS_AAM_ROLE_CLAIM` | `(空)` | 见 `.env.example` 注释 |
| `OPS_AAM_ROLE_MAP` | `{}` | 见 `.env.example` 注释 |
| `OPS_AAM_DEFAULT_ROLE` | `viewer` | 见 `.env.example` 注释 |
| `OPS_AAM_AUTO_CREATE_USERS` | `true` | 见 `.env.example` 注释 |
| `OPS_AAM_TOKEN_AUTH_METHOD` | `client_secret_basic` | 见 `.env.example` 注释 |
| `OPS_AAM_PKCE` | `true` | 见 `.env.example` 注释 |
| `OPS_AAM_VERIFY_TLS` | `true` | 见 `.env.example` 注释 |
| `OPS_AAM_HTTP_TIMEOUT` | `10` | 见 `.env.example` 注释 |


## 工程化门禁与测试

工程配置集中在 `pyproject.toml`：项目版本 `3.0.0`、`requires-python = ">=3.11"`；`[tool.ruff]`（目标 py311、行宽 120）选择 `E/F/I/B/UP`，少量框架/迁移规则与精确文件级豁免处理历史遗留；`[tool.mypy]` 当前门禁为 `backend/core/config.py`（`mypy` 无参即校验该清单，实测 0 错误），`mypy backend` 全树仍有 798 处历史告警，全部来自 `backend/models/**` 的 `Column(...)` 旧式 ORM 声明：读取/赋值这些属性时 mypy 看到的是 `Column[str]`/`Column[datetime]` 而非标量，需先把模型迁移到 `Mapped[...]` 才能纳入门禁（详见交付报告“跨线需求”）；`[tool.pytest.ini_options]` 设置 `testpaths = ["tests"]` 与 `addopts = "-ra"`。`requirements-dev.txt` 固定 `ruff==0.15.1`、`mypy==1.20.2`，并加入仅测试使用的 `PyYAML`（用于断言 compose 与工作流配置，运行时不依赖它）；`requirements.txt` 所有运行时依赖都有上界，未引入需联网的运行时依赖。`.gitattributes` 统一文本为 LF，二进制资产不做转换。

GitHub Actions CI（`.github/workflows/ci.yml`）包含三个作业：

- **Backend（Python 3.11 与 3.12 矩阵）**：`pip install -r requirements-dev.txt` → `npm ci && npm run build` → `ruff check backend tests` → `mypy`（校验 `pyproject.toml` 的模块清单）→ `pytest tests -q`（SQLite 测试夹具）。
- **PostgreSQL 16**：以 `OPS_DATABASE_URL=postgresql+psycopg://...` 服务执行 `pytest tests/test_migrations.py -q` 与一次登录冒烟（`/api/v1/auth/login`）。
- **Frontend（Node 22）**：在 `frontend/` 执行 `npm ci --no-audit --no-fund` → `npm test` → `npm run build`（`vue-tsc --noEmit && vite build`）。

```bash
# 测试/门禁依赖（生产镜像仅安装 requirements.txt）
python -m pip install -r requirements-dev.txt

# 先构建前端：pytest 从仓库根目录执行，静态交付测试会验证真实 frontend/dist
cd frontend
npm ci
npm run type-check
npm test
npm run build
cd ..

# 再跑后端门禁（在仓库根目录、已激活的 Python 环境中执行）
ruff check backend tests
mypy                      # 校验 pyproject.toml 中的模块清单
python -m pytest tests -q
```

**前端构建与 pytest 的关系**：`tests/test_static_delivery.py` 的静态交付断言要求 `frontend/dist`。该目录不存在时整模块以明确原因 `skip`（原因包含“先执行 `cd frontend && npm ci && npm run build`”，不当作通过）；目录存在时全部断言照常执行且不放松。全新克隆的推荐顺序就是先在 `frontend/` 执行 `npm ci && npm run build`，再从仓库根目录执行 `python -m pytest tests -q`。`tests/test_spa.py` 的 History 深链接用例仍要求构建产物，故本地运行完整后端测试前也应先完成前端构建。

## 安全要点

- **演示数据显式开关**：仅 `OPS_SEED_DEMO=true`（非生产）写入演示业务数据（10 资产及快照、4 渠道、5 规则、3 事件、8 日志、4 审计样例）；不创建固定口令账号，生产模式禁止开启。
- **告警规则与通知可靠性**：`metric`/`operator`/`severity` 由后端枚举校验；单条坏规则被隔离并在 `/alerts/evaluate` 的 `skipped_rules` 中报告；仅 HTTP 2xx（钉钉/企微 `errcode=0`）算发送成功，非演示模式不再对占位渠道模拟成功；钉钉配置 `secret` 时自动加签。
- **账号启动加固**：管理员初始密码必须来自 `OPS_ADMIN_PASS`；全新库缺少该变量直接拒绝启动；旧库仍使用已知默认口令的 admin 会按配置的强口令自动轮换（无强口令则拒绝启动）；旧版固定共享账号会被禁用，由 admin 重置口令后显式启用。生产模式拒绝短/占位 `OPS_SECRET_KEY`、`OPS_DATA_KEY`、弱管理员口令和 `OPS_SEED_DEMO`。
- **数据种子门禁**：非演示模式不执行任何业务数据种子；已有库中的演示资产/渠道/规则不会被删除或修改，启动日志按精确名单统计剩余数量并提示手动处理；系统日志与审计无可靠标识，不做猜测。
- **本机执行**：`OPS_ALLOW_LOCAL_EXEC` 默认 `false`；开启后仅 admin 可纳管/修改 `local` 资产并在管控机执行命令或打开本机 shell，启动会输出 `[SECURITY]` 告警；operator 对 `local` 资产的创建/修改一律 403 并写失败审计。
- **SSH 主机密钥与终端审计**：禁止首次自动信任。资产保存 admin 显式确认的 `SHA256:...` 指纹（首次连接/指纹变化均拒绝，只能经 admin 接口确认更新）；本机 PTY 仅继承 PATH/HOME/LANG/TERM 等白名单环境变量。终端审计记录按键还原与会话私有 bash history，并对疑似密码/密钥/令牌输入整体省略；审计、批量命令和错误摘要统一做凭据脱敏。Paramiko `allow_agent=False`、`look_for_keys=False`，支持未加密 RSA/ECDSA/Ed25519 私钥；加密私钥明确报错。
- **REST 认证**：30 分钟短期 access token + HttpOnly / SameSite=Strict 刷新 Cookie；刷新单次轮换，登出吊销 access `jti` 与会话 `sid`。用户改密、重置、禁用/启用、角色变更、删除都会通过 `token_version`/用户查库立即使旧 token 与 WS 失效。
- **WS 一次性票据**：先用 `POST /api/v1/auth/ws-ticket` 申请绑定 purpose（`ssh`/`logs`）、资产（SSH 必填）、用户、token_version 的短期不透明 ticket（默认 30s，单次使用）；URL 不接受长期 JWT。连接时查库校验用户存在、启用、角色、token_version；登出/禁用/改密/删除通过关闭码 `4410` 立即断开，跨 Worker 通过共享状态与周期性复核关闭。契约见 [SECURITY_HANDOFF.md](SECURITY_HANDOFF.md)。
- **/metrics**：未配置 `OPS_METRICS_TOKEN` 时一律拒绝；配置后 Prometheus 使用 Bearer，仅 admin 的 access token 可作等价应用内访问，受可选 `OPS_METRICS_ALLOWED_IPS` 限制。Prometheus 配置见 `deploy/prometheus.yml`（credentials_file 注入独立令牌）。
- **CORS/文档/导出**：CORS 来源由 `OPS_CORS_ORIGINS` allowlist 控制，生产禁止 `*`；生产模式始终关闭 Swagger/ReDoc/OpenAPI。审计 CSV 导出对以 `= + - @ Tab CR` 开头的单元格加单引号转义。
- **CSP/HSTS**：SPA 使用 `script-src 'self'`、同源 `connect-src`；仅 HTTPS 响应添加 HSTS。Swagger 路由单独放行 jsDelivr。
- **静态资源传输与缓存**：应用层 `GZipMiddleware`（level 6、阈值约 1KB）压缩 JS/CSS/JSON，无需在 nginx 配置 `gzip_types`；`/static/assets/` 下带内容哈希的产物返回 `Cache-Control: public, max-age=31536000, immutable`，`index.html` 及其它非哈希前端文件返回 `no-cache`，发版后浏览器立即拿到新入口。
- **共享状态**：配置 `OPS_REDIS_URL` 后 WS 票据防重放、登录限流、令牌吊销跨 Worker 一致；未配置时降级内存并启动告警。
- **采集唯一性**：API 默认不启动采集循环；Docker 由独立 `scheduler` 服务运行，本地 `start.sh` 显式开启。
- **凭据加密**：SSH 密码/私钥及通知渠道配置整体以 `enc:v1:` 密文落库；生产必须配置独立 `OPS_DATA_KEY`，旧明文由启动/迁移步骤加密。通知配置和资产 API 永不返回完整密钥，回传 `******` 或空敏感字段不会覆盖已存凭据。
- **上传与执行开关**：`OPS_PIPELINE_LIVE_ENABLED=false` 时 `live` 流水线写入/触发返回 403；上传服务不信任客户端文件名，落盘使用受控相对名并做根目录归属校验；生产启用 Harbor 前必须配置三库独立凭据、主机白名单与受信 CA，`OPS_REGISTRY_MODE=harbor` 失败会明确报错并记录失败晋级流水，不会回退模拟。

## 文档

- [架构设计](docs/ARCHITECTURE.md)
- [运维与上线手册](docs/OPERATIONS.md)
- [发布审核与 v3.0.0 发布审计](docs/RELEASE_AUDIT.md)
- [AAM 登录接入](docs/AAM_INTEGRATION.md)

## 角色与权限（摘要）

全局角色统一由后端强制校验：`viewer` 只读 dashboard/资产/指标/日志/告警事件规则/批量任务，不能写任何业务数据、查看审计或渠道配置、不能使用 Web SSH；`operator` 额外可探测、告警 ack/resolve/silence/evaluate、写日志、对 password/key/simulated 节点批量命令与 Web SSH，但不能增删改资产、改告警规则/渠道、查看/导出审计，也不能对 `auth_type=local` 执行批量命令/Web SSH；`admin` 拥有全部权限（含资产 CRUD、规则/渠道、审计、用户管理、本机执行）。v3 应用级角色 `dev | qa | ops | viewer` 继续由 `app_permissions` 管理；全局 viewer 仍受统一只读保护。职责分离（SoD）保持原有发布审批约束；角色以数据库为准，变更/禁用即时生效。完整接口契约见 [SECURITY_HANDOFF.md](SECURITY_HANDOFF.md)。

## 发布审核模块（已合并）

导航「发布审核」分组包含八个独立页面：

- `/release-audit/pipelines`：PaaS 流水线可视化流程，展示 Git 提交、测试部署、审核、投产审批与生产部署状态
- `/release-audit/standard-pipelines`：模测/生产分开的标准流水线，支持手动点击部署；页面内单独标签提供「投产文档审批」
- `/release-audit/batch-deploy`：批量机部署，多选 CMDB 主机或手填主机名，实时展示逐台进度
- `/release-audit/assets`：CMC/etcd、ZK、Kafka、NOS、NAS、SLB、F5、域名资产，按「应用 + 投产日期 + 分类 + 配置键」区分
- `/release-audit/audit`：按应用与投产日期选择对应的资产和流水线，上传部署与参数文档执行审核
- `/release-audit/history`：历史审核、Diff/Trace/报告详情
- `/release-audit/knowledge`：RAG 规范库与检索测试
- `/release-audit/settings`：LLM 配置（仅 admin）

审核结论以确定性 Diff、证据完整性、红线 01-06 为底线；大模型只能提升风险等级。只读角色可查看，operator 可执行审核、编辑资产、提交投产文档、触发模测部署和批量部署，admin 可删除资产、审批投产文档及管理设置。生产标准流水线和生产批量部署都要求当前应用 + 投产日期已存在通过的投产文档审批。详细说明见 [docs/RELEASE_AUDIT.md](docs/RELEASE_AUDIT.md)。

## AAM 登录验证

在原有本地账号/JWT/HttpOnly 刷新会话之外，新增可选的 AAM 登录：

- OAuth2 Authorization Code + PKCE + state Cookie 绑定，服务端一次性消费 state；
- 服务端换 token、调用 userinfo，按 `sub` 绑定/创建本地用户，不把 token 放进 URL；
- 支持邮箱域白名单、角色 claim 映射、自动开户开关、AAM 强制模式（禁用本地口令登录）；
- 登录成功后仍签发本系统同一套 HttpOnly 刷新 Cookie 和短期 access token；
- AAM 登录成功/失败写入统一 AUTH 审计日志；
- 启用 AAM 但配置不完整时拒绝启动；默认关闭，未配置时保持本地登录可用。

配置项、上线步骤和错误码见 [docs/AAM_INTEGRATION.md](docs/AAM_INTEGRATION.md)。`.env.example` 与 `docker-compose.yml` 已包含 AAM 变量模板。

## 五套独立子系统 + AAM 统一身份 SSO

- **5 个独立系统**：AAM 统一身份与认证中心、应用与研发交付中心（dev）、发布审核与合规中心（audit）、基础设施与运维中心（infra）、可观测性与协同中心（obs）。每个系统有独立前端构建产物 `frontend/dist/<app>/`、独立域名/入口和独立 FastAPI 后端，后端同时托管自己的 SPA 与 API；不再保留旧统一大页面入口。
- **dsh 负责的两个入口**：`backend/infra_ops/main.py`（`infra.localhost` / 本地 `:8184`，并入旧 CMDB、批量运维、Web SSH 终端与环境资产页面路由）与 `backend/obs_collab/main.py`（`obs.localhost` / 本地 `:8185`，并入旧总览、监控协同、业务 Wiki、告警与可观测页面路由），各自托管 `frontend/dist/infra`、`frontend/dist/obs`。
- **统一身份 SSO**：业务子系统强制 AAM OIDC/PKCE（禁用本地口令登录），AAM 登录一次后其它子系统免密进入；退出登录经 AAM `/oauth/logout` 清除全局 SSO 会话。AAM 未配置时浏览器访问登录入口返回 HTML 503 提示页。
- **运行方式**：`docker compose up -d --build` 启动 Traefik 与 5 套子系统（`http://aam.localhost`、`dev.localhost`、`audit.localhost`、`infra.localhost`、`obs.localhost`）；无 Docker 时使用 `python deploy/local_subsystems.py` 启动本地五进程（`:8181..:8185`），再用 `python deploy/smoke_subsystems.py --local` 做端到端 SSO 冒烟。
- 详细接口、角色矩阵、启动与冒烟说明见 [docs/SUBSYSTEMS_GATEWAY.md](docs/SUBSYSTEMS_GATEWAY.md)。

## 发布审核测试

```bash
python -m pytest tests/test_release_audit.py tests/test_aam_auth.py -q
cd frontend && npm run type-check && npm test && npm run build
```


## 生产部署与安全加固

- 生产重建、备份/回滚、Caddy HTTPS 证书续期见 `deploy/prod/README.md`；测试门禁与发布步骤见 `docs/RELEASING.md`。
- 业务子系统强制 AAM OIDC/PKCE，RS256 令牌验签与 AAM 会话绑定；单点退出在下一次 refresh 时生效（最多一个 access token 寿命）。
- 审计日志为哈希链防篡改；`OPS_SEED_DEMO` 默认 false，演示清理工具默认 dry-run 且必须显式传入 `OPS_DATABASE_URL`。

## 四轮收尾：架构、类型门禁与投产就绪（D-45..D-49）

### 统一架构与业务域

- 生产权威入口是五套独立子系统：AAM（`aam.localhost`）、应用与研发交付（`dev.localhost`）、发布审核与合规（`audit.localhost`）、基础设施与运维（`infra.localhost`）、可观测性与协同（`obs.localhost`）。旧单体 `backend/main.py` 仅作兼容/迁移参考，启动会输出 `[DEPRECATION]`；回滚时显式设置 `OPS_LEGACY_MONOLITH=true` 可保留。
- 三轮新增业务域：DR/BCM（目标、Runbook、演练状态机、RTO/RPO、归档证据）、服务门户（状态页、维护窗口、自助申请与审计链）、FinOps（容量/成本/低负载复核，缺数据明确 `insufficient_*`）、Web SFTP（列目录/流式下载/分块上传与一次性下载票据）、AIOps（变更/发布关联、值班交接与 RAG）、三权分立（`admin/sec_admin/sys_admin/auditor/operator/viewer` 与 AAM 角色映射）。缺少外部 K8s、Prometheus、Harbor、Trivy、KMS 或 LDAP 配置时继续输出 `unconfigured`/显式错误，不伪造采集或通过。

### 拆层重构与类型门禁

- `backend/service_portal/service.py` → `services/{common,discovery,impact_nodes,maintenance,requests,status_page,topology}.py`；
- `dr_bcm/router.py` → `routes/{targets,runbooks,executions,lifecycle,faults,compliance,...}.py`；`obs_collab/router.py` → `routes/{rules,incidents,logs,oncall,overview,escalation,wiki,...}.py`；
- `itsm_hub/router.py` → `routes/{common,changes,incidents,inbox}.py`；`infra_ops/router.py` → `routes/{hosts,clusters,change_control,dr_drills,middleware_params,policies,...}.py`；`finops/service.py` → `analyzers/{common,capacity,zombies,cost}.py`；
- `api/apps.py` → `apps_parts/{common,schemas,crud,bindings,architecture,announcements}.py`；`visual_pipeline_service.py` → `services/pipeline/{catalog,validation,engine,lifecycle,runtime,records,serialization,support}.py`；`registry_service.py` → `services/registry/{harbor,service,transport,blob_transfer,validation}.py`。
- 所有原入口保留薄兼容门面、`router` 与公共符号 re-export；既有模块导入、REST/WS 路径、HTTP 状态与响应 Schema 不变。79 个核心 ORM 模型迁移为 SQLAlchemy 2.0 `Mapped[...]` / `mapped_column(...)`，`pyproject.toml` 的 mypy 清单由 6 扩面至 **32 个**模型/核心服务/路由模块，门禁零报错。

### 编排验收与投产自检

```powershell
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"

# 离线静态验收：standalone 基础编排 / HA 编排
& $PY -m backend.scripts.verify_compose_stack --mode standalone --dry-run
& $PY -m backend.scripts.verify_compose_stack --mode ha --dry-run

# 实时真机验收（需要运行中的栈、Docker CLI、Redis/Celery 与 metrics 令牌）
& $PY -m backend.scripts.verify_compose_stack --mode standalone --gateway http://127.0.0.1 --metrics-token $env:OPS_METRICS_TOKEN

# 投产前安全与合规就绪报告
& $PY -m backend.scripts.prod_readiness_check --format markdown
& $PY -m backend.scripts.prod_readiness_check --format json --strict
```

- `verify_compose_stack`：静态校验环境透传/默认值一致性、健康探针、敏感默认凭证与日志轮转；实时模式按 health→OIDC 发现→`/metrics` 令牌门禁→Scheduler 选主→Celery 连通性顺序检查。退出码 0 通过、1 FAIL、2 UNCONFIGURED/不可用，缺失外部配置如实报告。
- `prod_readiness_check`：逐项核验生产密钥强度/独立性、合规门禁开关、KMS/Vault/国密/LDAP/Harbor/SIEM 状态、数据库连接池、业务审计哈希链与最近 WORM 归档；`--strict` 下任何 fail/warn/unconfigured 都返回非零。
- 详细架构边界见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)，运行手册见 [docs/OPERATIONS.md](docs/OPERATIONS.md)，网关与路由归属见 [docs/SUBSYSTEMS_GATEWAY.md](docs/SUBSYSTEMS_GATEWAY.md)。
