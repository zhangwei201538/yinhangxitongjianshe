# AETHER-OPS — 企业级软硬一体化可观测性、运维管控与发布审核中心

一套集 **CMDB、指标与日志可观测性、告警规则引擎、批量自动化运维、Web SSH 真终端、安全审计、发布审核与 RBAC** 于一体的运维管控系统。v2.6 将发布变更/文档审核系统合并进统一登录与统一数据库，并把发布流水线、标准化流水线、批量机部署、环境资产、发布审核、审核记录、规范知识库、审核设置拆成八个独立页面；同时加入可配置 AAM OAuth2/OIDC 登录验证。

## 目录结构

```text
ops_control_center/
├── backend/
│   ├── main.py                  # FastAPI 入口：REST/WS、安全头、/metrics、SPA 托管与回退
│   ├── scheduler.py             # 独立采集/告警循环进程（python -m backend.scheduler）
│   ├── core/
│   │   ├── config.py            # 环境变量配置与不安全默认告警
│   │   ├── database.py          # SQLAlchemy 引擎（SQLite / PostgreSQL）
│   │   ├── security.py          # 口令、JWT、RBAC、WS 票据、登录限流
│   │   ├── state_store.py       # Redis/内存共享状态（票据防重放、限流、吊销）
│   │   ├── token_service.py     # 不透明刷新令牌的创建、单次轮换与吊销
│   │   ├── pagination.py        # 列表分页/排序（兼容旧列表响应）
│   │   ├── crypto.py            # 凭据字段加密（Fernet / enc:v1）
│   │   └── migrations.py        # 版本化、幂等的 SQLite/PostgreSQL 迁移
│   ├── api/                     # auth / dashboard / cmdb / observability / alerts / batch / audit / users / ssh / release_audit
│   ├── release_audit/           # 发布审核引擎、规则、RAG、SQLAlchemy 存储适配、演示种子
│   ├── services/aam_service.py  # AAM/OIDC 授权码 + PKCE、用户信息校验与账号映射
│   ├── models/ schemas/         # 运维 10 张表 + 发布审核 6 张表（含 AAM subject 绑定）与 Pydantic 契约
│   ├── services/                # 采集、告警、日志、批量、SSH、保留策略、命令护栏
│   │   ├── account_bootstrap.py # 启动时默认口令轮换/演示账号禁用（幂等）
│   │   ├── session_control.py   # 会话吊销与 WS 连接联动
│   │   ├── ws_registry.py       # 按 sid/username 索引的在线 WS 注册表
│   │   └── ws_session.py        # 每消息 O(1) 复核 + 周期 DB 复核
│   └── tasks/celery_app.py      # Celery worker（仅批量任务，无 beat 重复采集）
├── frontend/
│   ├── package.json             # 锁定版本的构建依赖
│   ├── package-lock.json
│   ├── vite.config.ts           # base=/static/，产物输出 frontend/dist
│   ├── tailwind.config.js       # 构建期 Tailwind（无运行时 CDN）
│   ├── index.html               # Vite 入口
│   ├── src/
│   │   ├── main.ts App.vue
│   │   ├── router/              # History 模式路由与角色守卫
│   │   ├── stores/              # Pinia：auth / ui / system / cmdb
│   │   ├── views/               # 8 个运维页面 + 8 个发布审核/交付页面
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
├── tests/                       # pytest（独立临时 SQLite，绝不触碰 data/ops_center.db）
├── docs/ARCHITECTURE.md
├── docs/OPERATIONS.md
├── docs/RELEASE_AUDIT.md        # 发布审核、投产日期变量、标准化流水线、审批与批量部署说明
├── docs/AAM_INTEGRATION.md      # AAM/OIDC 登录验证配置、账号映射与错误码
├── docs/UI_DESIGN.md            # OpenDesign 设计评审落地的设计系统与页面视觉说明
├── docker-compose.yml           # PostgreSQL + Redis(密码) + API + Worker + Scheduler + Prometheus
├── .env.example                 # 部署变量模板（不含真实密钥）
├── .dockerignore
├── requirements.txt
├── requirements-dev.txt          # 本地测试依赖（-r requirements.txt + pytest）
└── start.sh                     # 单进程本地启动（显式开启采集循环）
```

## 快速启动

### 方式一：本地单进程（SQLite + 线程池）

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip.exe
cd frontend
npm ci
npm run build
cd ..
cp .env.example .env                              # 填写 OPS_ADMIN_PASS 等占位值
export OPS_ADMIN_PASS="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')"
export OPS_RUN_COLLECTOR=true                     # 本地由 API 进程负责采集
export OPS_METRICS_TOKEN=change-me-scrape-token
bash start.sh
```

打开 `http://127.0.0.1:8000`。**非演示模式下没有默认口令，也没有演示数据**：未设置 `OPS_ADMIN_PASS` 时启动会被拒绝；`sre_ops` 不再被创建；首次建库业务表全为空（无资产/渠道/规则/事件/日志/审计样例）。登录后可在 CMDB 手动纳管第一台服务器（本机节点 `auth_type=local` 默认关闭，确需时显式设置 `OPS_ALLOW_LOCAL_EXEC=true`，且仅 admin 可创建/修改）。仅本地演示可显式 `OPS_DEMO_MODE=true`：固定演示账号 **加** 原有整套演示数据，切勿用于生产。前端必须先构建；未构建时根路径会显示构建提示。

`start.sh` 不预先判断账号配置，直接启动 uvicorn；缺失必要的 `OPS_ADMIN_PASS` 时由应用启动过程给出中文错误并退出。

开发模式（热更新）：后端 `uvicorn backend.main:app --reload`，前端 `cd frontend && npm run dev`（Vite 将 `/api`、`/ws`、`/health`、`/metrics` 代理到 8000）。代理刻意不设置 `changeOrigin`（保留浏览器 Host），确保 `localhost:5173` 下 refresh/logout 的同源校验正常；`/api` 与 `/ws` 两个代理项都转发 WebSocket（实时日志流位于 `/api/v1/observability/ws/logs`）。开发服务器 base 为 `/`，入口是 `http://localhost:5173/`，任意前端路由可直接打开或刷新；生产构建仍使用 `/static/`。

### 方式二：Docker Compose（PostgreSQL + Redis + Scheduler + Prometheus）

```bash
cp .env.example .env
# 编辑 .env：替换所有 replace-with-*，Redis 密码使用 A-Za-z0-9
docker compose up -d --build
```

- Web UI：`http://127.0.0.1:8000`
- Swagger：`http://127.0.0.1:8000/docs`
- Prometheus：`http://127.0.0.1:9090`
- Redis 不发布宿主机端口；PostgreSQL 只在 compose 网络内可达。
- API/Worker 均使用 PostgreSQL；Scheduler 独占采集/告警循环。
- Scheduler 显式接收 `OPS_MAX_METRIC_POINTS` / `OPS_MAX_LOG_ENTRIES` / `OPS_AUDIT_RETENTION_DAYS` / `OPS_RETENTION_EVERY_TICKS` / `OPS_DEMO_MODE`；aether-api 与 celery-worker 共用 `OPS_SSH_HOST_KEY_POLICY`。known_hosts 默认 `/app/data/known_hosts`，需持久化时按 compose 注释挂卷（tofu 可写、strict 预导入后只读）。

## 测试与构建门禁

```bash
# 测试依赖（含 pytest；生产镜像仅安装 requirements.txt）
.venv/Scripts/pip.exe install -r requirements-dev.txt

# 后端（使用项目 .venv；测试自动使用临时数据库）
.venv/Scripts/python.exe -m pytest tests -q

# 前端
cd frontend
npm run type-check
npm test
npm run build
```

## 安全要点

- **演示模式完整语义**：`OPS_DEMO_MODE=true` 同时启用固定演示账号与整套演示数据（10 资产及快照、4 渠道、5 规则、3 事件、8 日志、4 审计样例）；**切勿用于生产**。
- **告警规则与通知可靠性**：`metric`/`operator`/`severity` 由后端枚举校验；单条坏规则被隔离并在 `/alerts/evaluate` 的 `skipped_rules` 中报告；仅 HTTP 2xx（钉钉/企微 `errcode=0`）算发送成功，非演示模式不再对占位渠道模拟成功；钉钉配置 `secret` 时自动加签。
- **账号启动加固**：默认（非演示）模式不创建 `sre_ops`；全新库缺少 `OPS_ADMIN_PASS` 直接拒绝启动；已存在且仍为 `admin123` 的 admin 会按 `OPS_ADMIN_PASS` 自动轮换；仍使用演示口令 `ops123456` 的 `sre_ops` 会被禁用。人工改过口令的账号绝不被触碰，处理幂等。
- **数据种子门禁**：非演示模式不执行任何业务数据种子；已有库中的演示资产/渠道/规则不会被删除或修改，启动日志按精确名单统计剩余数量并提示手动处理；系统日志与审计无可靠标识，不做猜测。
- **本机执行**：`OPS_ALLOW_LOCAL_EXEC` 默认 `false`；开启后仅 admin 可纳管/修改 `local` 资产并在管控机执行命令或打开本机 shell，启动会输出 `[SECURITY]` 告警；operator 对 `local` 资产的创建/修改一律 403 并写失败审计。
- **SSH 主机密钥与终端审计**：默认 `tofu` 首次信任并持久化到 `OPS_KNOWN_HOSTS_FILE`（默认 `data/known_hosts`），后续密钥变化拒绝连接并写 `SSH_HOST_KEY_MISMATCH` 审计；`strict` 仅接受 known_hosts 已有主机。本机 PTY 不继承 `OPS_`/数据库/Redis 等密钥环境变量（含 URL userinfo 的值也会剔除）。终端审计同时记录按键还原（五种标记 history/completion/paste/edit/untracked，只有无标记才是精确）与会话私有 bash history 精确来源；操作人可用 `unset HISTFILE`/`history -c`/`set +o history` 关闭 history 来源（按键审计仍会记录这些操作本身），SIGKILL 时临时历史文件可能残留。Paramiko 连接 `allow_agent=False, look_for_keys=False`，password 型资产只使用资产密码，需密钥认证请配为 `key` 类型。
- **REST 认证**：30 分钟短期 access token（`OPS_ACCESS_TOKEN_MINUTES`）+ HttpOnly / SameSite=Strict 的刷新 Cookie；刷新单次轮换，跨标签页用 Web Locks 串行化，登出吊销 access `jti` 与整个会话 `sid`，其他标签页下一次请求即被登出。刷新令牌不出现在 URL 或 localStorage。
- **实时连接撤销**：WebSocket 与登录会话 `sid` 绑定；登出、禁用、改密、降权会立即断开本进程内的终端/日志流，并以关闭码 `4410` 与“会话已失效”提示告知前端；其他 Worker 通过共享状态在 `OPS_WS_REVALIDATE_SECONDS`（默认 2s）内复核关闭，每条客户端消息前还会做 O(1) 的会话/安全纪元检查。
- **/metrics**：未配置 `OPS_METRICS_TOKEN` 时一律拒绝；配置后 Prometheus 使用 Bearer，已登录 UI 也可用 access token 在应用内查看。浏览器新标签无法携带请求头，因此 UI 改为弹窗内鉴权拉取。
- **CSP/HSTS**：SPA 使用 `script-src 'self'`、同源 `connect-src`；仅 HTTPS 响应添加 HSTS。Swagger 路由单独放行 jsDelivr。
- **静态资源传输与缓存**：应用层 `GZipMiddleware`（level 6、阈值约 1KB）压缩 JS/CSS/JSON，无需在 nginx 配置 `gzip_types`；`/static/assets/` 下带内容哈希的产物返回 `Cache-Control: public, max-age=31536000, immutable`，`index.html` 及其它非哈希前端文件返回 `no-cache`，发版后浏览器立即拿到新入口。
- **共享状态**：配置 `OPS_REDIS_URL` 后 WS 票据防重放、登录限流、令牌吊销跨 Worker 一致；未配置时降级内存并启动告警。
- **采集唯一性**：API 默认不启动采集循环；Docker 由独立 `scheduler` 服务运行，本地 `start.sh` 显式开启。
- **凭据加密**：SSH/通知渠道凭据以 `enc:v1:` 密文落库；密钥来自 `OPS_DATA_KEY`（未设置则由 `OPS_SECRET_KEY` 派生）。

## 文档

- [架构设计](docs/ARCHITECTURE.md)
- [运维与上线手册](docs/OPERATIONS.md)

## 角色与权限（摘要）

`viewer`（只读）< `operator`（资产/告警写操作、批量、SSH、日志写入）< `admin`（删除、本机执行、用户管理）。角色以数据库为准，降权/禁用即时生效。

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

## 发布审核测试

```bash
.venv/Scripts/python.exe -m pytest tests/test_release_audit.py tests/test_aam_auth.py -q
cd frontend && npm run type-check && npm test && npm run build
```
