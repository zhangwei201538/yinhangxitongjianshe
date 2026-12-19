# 运维与上线手册（v3.0）

## 1. 上线前检查清单

- [ ] 从 `.env.example` 创建 `.env`，替换所有 `replace-with-*`：`OPS_SECRET_KEY`、`OPS_DATA_KEY`、`OPS_ADMIN_PASS`、`POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`OPS_METRICS_TOKEN`。
- [ ] `OPS_DATA_KEY` 独立于 `OPS_SECRET_KEY` 并离线备份。**丢失或更换会导致已加密 SSH/通知凭据不可解密。**
- [ ] 使用 PostgreSQL：`OPS_DATABASE_URL=postgresql+psycopg://user:pass@host/db`（`psycopg[binary]` 已在 requirements 中）。
- [ ] 配置 `OPS_REDIS_URL`。多 Worker/多副本必须使用 Redis；未配置会启动告警并降级内存。
- [ ] 采集循环只在一个进程：Docker 由 `scheduler` 服务负责；本地 `start.sh` 显式 `OPS_RUN_COLLECTOR=true`；API 保持 false。
- [ ] 设置 `OPS_METRICS_TOKEN` 并把同一值注入 Prometheus（Compose 已自动从 `.env` 写入 `/tmp/metrics_token`）。未设置时 `/metrics` 拒绝所有请求。
- [ ] 前端已执行 `npm ci && npm run build`，`frontend/dist` 存在（镜像构建会自动完成）。
- [ ] `OPS_CORS_ORIGINS` 指定真实域名，不使用 `*`。
- [ ] 非演示首次启动是**空库**：无资产（含 `control-plane-local`）、渠道、规则、事件、日志、审计样例；监控循环也不会写入合成演示日志。登录后在 CMDB 通过“纳管新服务器”手动添加第一台；本机节点 `auth_type=local` 默认禁止，确需时显式开启 `OPS_ALLOW_LOCAL_EXEC=true` 且需要 admin 角色。
- [ ] 非演示模式启动已有库时若检测到演示资产/渠道/规则，只会输出 `[DEMO-DATA]` 统计数据与手动清理提示，**不会自动删除或修改**；系统日志与审计无法可靠识别，不会被自动处理。
- [ ] `OPS_ALLOW_LOCAL_EXEC` 默认关闭；确需在本机执行时显式设为 `true`，并确认启动日志出现对应 `[SECURITY]` 告警；`local` 资产仅 admin 可创建/修改。
- [ ] 知悉终端审计局限：精确来源为会话私有 bash history，操作人可 `unset HISTFILE` / `history -c` / `set +o history` 关闭（按键来源仍会记录这些操作本身）；进程被 SIGKILL 时 `/tmp/aops_ssh_hist_*` 可能残留，可定期清理。
- [ ] 反向代理终止 TLS，透传 `Host`（或设置 `X-Forwarded-Host`）、`X-Forwarded-Proto`、WebSocket `Upgrade`；`/api/v1/packages/upload` 的 `client_max_body_size` 至少 500MB（给 multipart 留出开销），并配置足够的上传超时。
- [ ] 静态资源压缩/缓存由应用层负责：`/static/assets/` 下带哈希的产物返回一年 `immutable`，`index.html` 与深链接返回 `no-cache`。反代只需透传 `Accept-Encoding`、`Content-Encoding`、`Vary`，**不要**再改写这些响应头或在反代给入口页加长缓存；可用 `curl -H "Accept-Encoding: gzip" -I https://<域名>/static/assets/<hash>.js` 确认 `content-encoding: gzip` 与 `cache-control: public, max-age=31536000, immutable`。
- [ ] `OPS_FORWARDED_ALLOW_IPS` 仅包含真实代理的 IP/CIDR。**默认 `127.0.0.1`**；直连暴露 API 端口时不要改为 `*` 或宽泛网段，否则客户端可伪造审计日志来源 IP。仅当 API 位于可信反代之后时才设置为该反代地址。
- [ ] 开发模式：Vite 的 `/api`、`/health`、`/metrics` 代理不要开启 `changeOrigin`（保留浏览器 Host），否则 `localhost:5173` 下 refresh/logout 会因同源校验返回 403；`/api` 与 `/ws` 两个代理项都要设置 `ws: true`，否则 `/api/v1/observability/ws/logs` 的 Upgrade 请求会一直挂起。开发服务器 base 为 `/`，从 `http://localhost:5173/` 进入后任意前端路由可直接打开或刷新；生产构建 base 仍为 `/static/`。
- [ ] 启动日志无 `[SECURITY]` 告警；应看到 `[SCHEDULER]` 与 `[STATE]` 说明。
- [ ] **上传存储**：确认 `OPS_UPLOAD_DIR` 指向持久化上传卷根（Compose 默认 `/app/data/uploads`，本地默认 `data/uploads`）；`aether-api`、`celery-worker`、`scheduler` 都挂载同一个 `uploads` 卷且环境变量一致。卷下将包含 `packages/`（≤500MB 直传软件包/升级包）与 `architecture/`（架构图）；容器以 uid 10001 运行，需保证卷对 `aether` 用户可读写。把 `uploads` 卷纳入与数据库同批次的备份。
- [ ] **Live 流水线开关**：`OPS_PIPELINE_LIVE_ENABLED` 默认 `false`，此时创建/更新 `live` 流水线以及触发 live 运行都会返回 403，仅 `simulation` 可用。确需启用时显式设为 `true` 并同步到 API/Worker/Scheduler；仅接受 `true`/`false`（忽略大小写），其它值回退默认。不要把它当成外部部署已配置完成的证明。
- [ ] **Harbor 模式前置**：默认 `OPS_REGISTRY_MODE=simulation`（不联网）。切换 `harbor` 前，逐项核对：应用档案的源/目标仓库是真实 `https://`（或仅回环测试的 `http://`）地址；`OPS_REGISTRY_ALLOWED_HOSTS` 非空且覆盖每一个源/目标主机（非默认端口写 `host:port`）；`OPS_REGISTRY_DEV_*`、`OPS_REGISTRY_PREPROD_*`、`OPS_REGISTRY_PROD_*` 是三套独立账号且具备对应拉取/推送权限；HTTPS CA 已只读挂载到三个容器，`OPS_REGISTRY_CA_FILE` 填容器内路径（不配置则用系统信任库）。`harbor` 请求失败不会静默降级为模拟成功。
- [ ] **测试/门禁依赖**：开发与 CI 安装 `requirements-dev.txt`，其中包含 `pytest`、仅测试使用的 `PyYAML`（compose/工作流断言）、`ruff==0.15.1`、`mypy==1.20.2`；生产镜像只安装 `requirements.txt`。工程配置以 `pyproject.toml` 为准，后端交付前执行 `ruff check backend tests`、`mypy`（配置清单；全树 `mypy backend` 仍受模型层 `Column(...)` 类型债阻塞）、`python -m pytest tests -q`；完整 SPA/静态交付验证前先构建 `frontend/dist`，否则相关用例会明确 skip。

### 1.1 平台共享设置（`backend/core/config.py`）

| 环境变量 | `Settings` 属性 | 类型 / 默认值 | 说明 |
|---|---|---|---|
| `OPS_UPLOAD_DIR` | `UPLOAD_DIR` | `Path` / `DATA_DIR / "uploads"` | 上传根；导入配置时不创建目录，由上传使用方创建子目录 |
| `OPS_PIPELINE_LIVE_ENABLED` | `PIPELINE_LIVE_ENABLED` | `bool` / `false` | 是否允许流水线 `execution_mode=live`；仅 `true`/`false` 生效 |
| `OPS_REGISTRY_MODE` | `REGISTRY_MODE` | `str` / `simulation` | `simulation` 或 `harbor`；非法值回落 `simulation` 并计入启动告警 |
| `OPS_REGISTRY_DEV_USER` / `OPS_REGISTRY_DEV_PASSWORD` | `REGISTRY_CREDENTIALS["dev"]` | `tuple[str, str]` / `("", "")` | dev 镜像库独立凭据 |
| `OPS_REGISTRY_PREPROD_USER` / `OPS_REGISTRY_PREPROD_PASSWORD` | `REGISTRY_CREDENTIALS["preprod"]` | `tuple[str, str]` / `("", "")` | preprod 镜像库独立凭据 |
| `OPS_REGISTRY_PROD_USER` / `OPS_REGISTRY_PROD_PASSWORD` | `REGISTRY_CREDENTIALS["prod"]` | `tuple[str, str]` / `("", "")` | prod 镜像库独立凭据 |
| `OPS_REGISTRY_ALLOWED_HOSTS` | `REGISTRY_ALLOWED_HOSTS` | `list[str]` / `[]` | 逗号分隔主机白名单；为空时 harbor 模式不可用（fail closed） |
| `OPS_REGISTRY_CA_FILE` | `REGISTRY_CA_FILE` | `str` / `""` | 企业内网 CA PEM 路径；非空时启用校验证书链，不提供关闭校验开关 |

`harbor` 模式但白名单为空、任一环境凭据缺失、模式值非法或配置的 CA 文件不存在时，`settings.insecure_defaults()` 会返回对应告警。Compose 将上述变量透传到 `aether-api`（同步到 `celery-worker`、`scheduler`）。

## 2. 启动方式

### 本地（SQLite 单进程）
```bash
python -m pip install -r requirements.txt
cd frontend && npm ci && npm run build && cd ..
export OPS_SECRET_KEY="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
export OPS_ADMIN_PASS="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')"
export OPS_RUN_COLLECTOR=true
export OPS_METRICS_TOKEN=local-scrape-token
# 可选：OPS_UPLOAD_DIR 默认 data/uploads（相对当前仓库），通常无需显式设置
bash start.sh
```

Windows PowerShell：
```powershell
.venv\Scripts\pip.exe install -r requirements.txt
cd frontend; npm ci; npm run build; cd ..
$env:OPS_SECRET_KEY = [Convert]::ToBase64String((1..32 | ForEach-Object { Get-Random -Maximum 256 }))
$env:OPS_ADMIN_PASS = "请替换为强随机密码"
$env:OPS_METRICS_TOKEN = "local-scrape-token"
.\start.ps1
```
Windows 原生不支持 Unix PTY（`local` 资产交互终端将返回“当前平台不支持本地 PTY”错误）。SQLite 启用了 `WAL` 与 `busy_timeout=5000`，受限于单写者锁，仅限单进程模式使用。
请先激活所选 Python 虚拟环境。`start.sh` 不再自行检查并退出：它直接启动 uvicorn，账号配置错误由主程序启动校验给出中文错误。非演示全新库缺 `OPS_ADMIN_PASS` 时应用会拒绝启动；已有安全 admin 的库可省略该变量。本地默认上传根为 `data/uploads`，`OPS_PIPELINE_LIVE_ENABLED=false`、`OPS_REGISTRY_MODE=simulation`。


### Compose
```bash
cp .env.example .env
# 编辑 .env
docker compose up -d --build
docker compose ps
```
服务：`db`（PostgreSQL，仅内网）、`redis`（密码，不发布端口）、`aether-api`、`celery-worker`、`scheduler`、`prometheus`。
`aether-api`、`celery-worker`、`scheduler` 共享 `uploads` 命名卷（容器内 `/app/data/uploads`）及上传/共享开关/Harbor 环境变量。镜像由 Node 22 构建前端、Python 3.11 slim 构建 wheels，运行时以非 root `aether`（uid 10001）执行；API 默认命令在 8000 端口运行 uvicorn。Compose 为六个服务都配置了实际可执行的健康检查（见 §3）；`aether-api` 与 `celery-worker` 通过 `depends_on` 等待 `db`/`redis` 健康，`prometheus` 与 `scheduler` 等待 `aether-api` 健康后再启动。

## 3. 健康检查

| 端点 | 用途 | 失败表现 |
|---|---|---|
| `GET /health` | 存活 | 进程无响应 |
| `GET /health/ready` | 就绪（DB 连通；配置 Redis 时追加短超时 PING） | HTTP 503（响应 `components` 仅含状态，不含凭据/堆栈） |
| `GET /metrics` | Prometheus（Bearer；单体内亦支持 UI access） | 未配置 403；凭据错误 401 |

镜像与 Compose 的进程/容器探针（与当前 `deploy/Dockerfile`、`docker-compose.yml` 一致）：

| 对象 | 探针 | 间隔 / 超时 / 启动宽限 / 重试 | 说明 |
|---|---|---|---|
| API 镜像（`HEALTHCHECK`） | `python -c` 用标准库 `urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)` | 30s / 5s / 20s / 3 | 依赖数据库就绪；非 2xx 或超时使探针失败。slim 镜像未装 curl/wget，故用标准库 |
| `aether-api`（Compose） | 同上的 Python 标准库 GET `/health/ready` | 30s / 5s / 20s / 3 | 与 Dockerfile 一致；`depends_on` 的 `service_healthy` 等待此探针 |
| `db` | `pg_isready -U $POSTGRES_USER -d $POSTGRES_DB` | 10s / 5s / — / 10 | PostgreSQL 16 Alpine |
| `redis` | `redis-cli -a "$REDIS_PASSWORD" ping \| grep PONG` | 10s / 5s / — / 10 | 校验密码认证后的 PONG |
| `celery-worker` | `celery -A backend.tasks.celery_app.celery_app inspect --timeout 5 --destination celery@$HOSTNAME ping` | 30s / 10s / 30s / 3 | 经 Redis 控制通道向本容器节点名发 ping，5s 内无应答则非零；Worker 不提供 HTTP |
| `scheduler` | `deploy/schedule_healthcheck.py` 读取 `/proc/1` 并核对 `python -m backend.scheduler` 非僵尸，同时读取 scheduler 每轮写入的最近心跳文件 | 30s / 5s / 20s / 3 | 进程死亡、PID 1 被替换或事件循环卡住导致心跳过期都会失败；心跳位于容器 `/tmp`，不是业务数据 |
| `prometheus` | `wget -q -O /dev/null http://127.0.0.1:9090/-/ready` | 30s / 5s / 15s / 3 | BusyBox wget 检查 HTTP 服务与配置就绪 |

Kubernetes 示例：
```yaml
livenessProbe:  { httpGet: { path: /health,       port: 8000 } }
readinessProbe: { httpGet: { path: /health/ready, port: 8000 } }
```

## 4. Prometheus 抓取

`deploy/prometheus.yml` 抓取单体 `aether-api:8000` 与五个独立子系统。`infra-ops`、`obs-collab` 已通过共享 `install_subsystem_metrics(app)` 暴露只读 `GET /metrics`；`aam-portal`、`dev-release-hub`、`release-audit` 的目标已在配置中预留，待反重力侧在各自 `create_*_app` 中完成同样的一行挂载后即可抓取。五个子系统统一只接受 `Authorization: Bearer <OPS_METRICS_TOKEN>`，空令牌拒绝全部请求；可选 `OPS_METRICS_ALLOWED_IPS` 按直接客户端地址做 CIDR 过滤，不信任转发头。配置使用：
```yaml
authorization:
  type: Bearer
  credentials_file: /tmp/metrics_token
```
Compose 的 `prometheus-entrypoint.sh` 从 `OPS_METRICS_TOKEN` 写入该文件后启动。若在外部 Prometheus：
- 创建仅 root 可读的 token 文件并在配置中引用；或
- 在受控环境使用 `authorization.credentials`，但不要把真实令牌提交到版本库。

UI 侧（侧栏“指标”或可观测性页按钮）通过带 `Authorization` 的 fetch 在弹窗展示，不再打开新标签。

反重力侧复用接口（无副作用，仅注册路由；每次抓取时经现有指标服务读取数据库）：
```python
from backend.services.subsystem_hosting import install_subsystem_metrics

instance = FastAPI(...)
install_subsystem_http(instance)       # 既有调用
install_subsystem_metrics(instance)    # 一行挂载只读 GET /metrics
# ... include routers / install_subsystem_frontend(instance, ...) 保持原顺序
```

### 4.1 审计链留存与事务边界（DSH-4）

- `purge_old_data()` 默认只清理未纳链（`entry_hash IS NULL`）的过期历史行；`entry_hash IS NOT NULL` 的行即使超期也跳过并输出 `[AUDIT]` 告警。哈希链不能删中段；如需长期归档，导出并保存校验锚点后才能运行独立的归档/裁剪流程，常规保留任务不删除链内行。
- 新审计写入采用 `v2` 规范 JSON（版本标记、排序键、紧凑分隔符），字段中的 `|` 不再造成歧义；`verify_audit_chain()` 对历史 `v1` 管道格式向后兼容，并按主键游标每批 500 行流式校验（可用 `batch_size` 调整），不会全量加载审计表。
- `record_audit(..., commit=True)` 默认在同一次提交中落审计行并推进链头；`commit=False` 时写入和链头推进留在调用方事务中并已 flush（返回对象带 id），由调用方统一提交/回滚。进程内并发写入继续使用默认 `commit=True`；`commit=False` 仅用于调用方已串行化的事务（PostgreSQL 的链头行锁会保持到外层提交）。

### 4.2 发布审批 SoD 与封板窗口（DSH-3）

- `POST /api/v1/release-audit/approvals` 提交投产文档；`POST /api/v1/release-audit/approvals/{id}/review` 仅管理员可审，提交人自审返回 `403` 并写失败审计 `RELEASE_APPROVAL_SOD_DENIED`。审批使用 PostgreSQL 行锁与通用条件更新（仅 `status='pending'` 可更新），并发只有一方成功，其余为 `400`。
- 封板窗口：`GET /api/v1/release-audit/freeze-windows`（可按 `application`、`active_only` 筛选）；`GET /api/v1/release-audit/freeze-windows/current?application=...` 返回 `{frozen, window}`；管理员用 `POST /api/v1/release-audit/freeze-windows` 创建（`name/reason/application/starts_at/ends_at`，时间为 ISO 8601，`application` 空表示全局），用 `POST /api/v1/release-audit/freeze-windows/{id}/disable` 提前解除。生产标准流水线部署与生产批量部署命中生效封板窗口时返回 `409`，mock/test 发布不拦截。迁移版本 `v24` 创建该表。

## 5. 常见故障排查

| 现象 | 排查 |
|---|---|
| 启动被拒绝且提示 OPS_ADMIN_PASS | 非演示全新库或弱口令未配置强 OPS_ADMIN_PASS；设置强随机口令，或仅演示时设置 OPS_SEED_DEMO=true |
| 启动日志出现 `[DEMO-DATA]` | 非演示库中仍存在按名单匹配的演示资产/渠道/规则；系统不会自动清理，请到 CMDB/告警中心手动删除并停用演示渠道 |
| 非演示首次登录后无资产/图表/规则 | 预期行为（空库）；请先手动纳管服务器，再探测生成指标 |
| WS 关闭码 4410 / 提示“会话已失效” | 该会话已登出、账号被禁用、密码或角色已变更；本进程立即关闭，其他 Worker 默认 2 秒内关闭 |
| 日志流/终端反复重连 | 4410/4401/4403 不自动重连；若仍反复，检查是否被其他错误码（如网络 1006）触发 |
| 登录 429 | 登录限流；等待 `OPS_LOGIN_LOCK_SECONDS`，或确认 Redis 中 `login:fails:*` 状态 |
| 刷新返回 401 | refresh Cookie 缺失/过期/已轮换；检查 `Secure`（HTTPS）与 `SameSite=Strict`，确认浏览器未阻止 Cookie |
| 刷新返回 403 | 跨站 Origin 或代理未透传 `Host`/`X-Forwarded-Host` |
| 审计来源 IP 全是容器网关 | `OPS_FORWARDED_ALLOW_IPS` 未包含真实反代地址；按需设置该代理的 IP/CIDR，**不要设为 `*`** |
| 登出后旧 token 仍可用 | 未配置 Redis 且请求落在另一 Worker；配置 `OPS_REDIS_URL` |
| `/metrics` 403 | `OPS_METRICS_TOKEN` 未配置（安全默认） |
| `/metrics` 401 | Prometheus Bearer 不匹配；检查 entrypoint 写入的 `/tmp/metrics_token` |
| 渠道测试发送失败或返回 `errcode` 非 0 | 非演示模式下占位 URL/未配置 `smtp_host` 不再模拟成功；按返回的 HTTP 状态/`errcode`/`errmsg` 检查真实 webhook、钉钉加签（`config.secret`）与 SMTP 配置 |
| 某条告警规则失效但其他规则仍触发 | 查看 `/api/v1/alerts/evaluate` 的 `skipped_rules` 与含 rule id/name 的 ERROR 日志；修正该规则的指标/操作符/阈值。指标仅支持 `cpu_usage`/`mem_usage`/`disk_usage`/`load_avg`/`offline` |
| 指标不更新 | `scheduler` 是否运行、`OPS_RUN_COLLECTOR` 是否为 true；API 默认不采集 |
| 多 Worker 指标重复/告警重复 | API 进程误开 `OPS_RUN_COLLECTOR`；只允许 scheduler/单进程开启 |
| 批量任务长期 running | 执行异常会由兜底置 `failed` 并写 `BATCH_EXECUTE_FAILED`；若进程崩溃，`scheduler` 会在超过 `OPS_BATCH_JOB_TIMEOUT_SECONDS`（默认 600s）后自动回收为 `failed` 并写 `BATCH_JOB_TIMEOUT` 审计，前端 5 分钟后停止轮询。队列满时 `POST /batch/jobs` 返回 503（`BATCH_REJECTED`）；并发受 `OPS_BATCH_MAX_CONCURRENT_JOBS` / `OPS_BATCH_MAX_CONCURRENT_HOSTS` 控制 |
| WS 立即断开 4401/4403 | 票据无效/已用/过期；角色不足或本机执行被禁用 |
| SSH 主机密钥不匹配 / 未知主机 (strict) | 先核对 Web SSH 错误或 `SSH_HOST_KEY_MISMATCH` 审计中的期望/实际 SHA256 指纹。确认是合法密钥轮换后，从 known_hosts 删除对应的 `host` 或 `[host]:port` 行并重新首次信任；strict 模式需导入新指纹。批量任务会将该主机记为 failed |
| 批量 SSH 密码认证失败但手工 ssh 正常 | 连接显式 `allow_agent/look_for_keys=False`，只使用资产上配置的凭据，不会尝试服务账号的 SSH agent 或 `~/.ssh/id_*`；需要密钥认证请把资产 `auth_type` 配为 `key` |
| `/docs` 样式丢失 | 反向代理是否放行 jsDelivr（该路由 CSP 单独放行） |
| 页面刷新 404 | 反代未把非 API 路径回源到 FastAPI（SPA History 回退由 FastAPI 负责） |
| 发版后仍加载旧 JS/CSS | `/static/assets/*` 应为 `immutable`、`index.html` 应为 `no-cache`；若反代自加长缓存或覆盖 `Cache-Control`，入口页会被缓存并继续引用旧哈希文件 |
| 大 JS/CSS 下载慢、响应未压缩 | 客户端需发送 `Accept-Encoding: gzip`，反代不得剥离该请求头或改写 `Content-Encoding`/`Vary`；应用层阈值约 1KB，`/health` 等小响应本就不压缩 |
| 创建/更新/触发流水线返回 403 且提示 live 被全局关闭 | `OPS_PIPELINE_LIVE_ENABLED=false`（或设了非 `true`/`false` 值回退默认）；改用 `simulation`，或确认外部部署条件后显式设 `true` 并重启 API/Worker/Scheduler |
| 软件包下载或架构图读取 404 | 先确认上传卷已挂载且 `OPS_UPLOAD_DIR` 指向卷根、文件仍在 `packages/`/`architecture/`。旧绝对路径只有在原路径仍在当前根内，或旧路径倒数第二段与当前子目录同名且保留安全 basename 时才能回退；迁移时保留原文件名，勿手工拼路径或破坏卷结构。确认非在途上传后可清理隐藏 `*.part` 临时文件 |
| 上传返回 413/400 | 直传软件包上限 500MB（超限用 NAS/内网 URL 登记模式）；架构图仅 PNG/SVG/JPG、非空且 ≤10MB。400 还可能是空文件或非法文件名/分类 |

## 6. 备份与恢复（数据库 + 上传卷）

### 6.1 备份对象与一致性

- **数据库**：PostgreSQL 每日 `pg_dump` 全量 + WAL 归档；SQLite（仅本地）使用 `data/ops_center.db`（测试永远用临时库，不触碰该文件）。数据库包含上传记录的元数据、相对文件名/旧绝对路径引用、SHA-256、上传/下载审计等。
- **上传卷**：`uploads` 命名卷（Compose 挂载到 `/app/data/uploads`），或本地 `OPS_UPLOAD_DIR`（默认 `data/uploads`）。卷中 `packages/` 保存 ≤500MB 直传的软件包/升级包（真实存储名为 `uuid_sanitizedname`），`architecture/` 保存 PNG/SVG/JPG 应用架构图（`app_<id>_<uuid>.<ext>`）。数据库不存文件字节，文件卷也不存业务元数据，**任何一方单独备份都不足以恢复可用的上传/下载能力**。
- **成对一致快照**：把一次数据库备份与同一时刻边界上的完整上传卷归档绑定为同一个备份集（记录备份 ID、时间、应用版本/镜像标签，并最好记录校验和）。文件复制与数据库导出都不与在线上传/提交事务共享原子快照；若在写入期间分别复制两份，可能出现“数据库有记录但卷里没有文件”或“卷里有新文件但数据库仍指向旧版/无引用”。推荐在维护窗口先停写；无法停写时，应使用能提供同一时点一致的数据库+文件系统/卷快照机制，并演练验证恢复结果，不能简单把不同时间的 `pg_dump` 与卷备份拼在一起。
- **Redis**：仅存临时状态（票据/限流/吊销/refresh），不要求持久备份；恢复后用户重新登录即可。
- **审计导出**：除数据库备份外，可定期 `GET /api/v1/audit/export` 导出并归档到只读存储；CSV 时间列为 UTC。

### 6.2 备份步骤

1. 选择维护窗口并暂停上传/晋级等写操作；确认没有正在进行的数据库提交与上传会话。
2. 停止 `aether-api`、`celery-worker`、`scheduler`（Compose 可先 `docker compose stop aether-api celery-worker scheduler`）。PostgreSQL 可保持运行以执行一致性逻辑备份，或使用其原生备份/快照。
3. 导出数据库（PostgreSQL `pg_dump` 自定义/归档格式或与 WAL 对应的基础备份；SQLite 在停写后复制 `data/ops_center.db`）。不要只备份 `pgdata` 运行中文件而忽略崩溃一致性。
4. 在停写窗口内归档整个上传卷，保留目录结构、原文件名、大小写与权限；例如从本地默认根打包 `data/uploads`，或对 Compose 命名卷 `uploads` 做停机文件系统/卷快照或只读归档。不要只复制 `packages/` 而漏掉 `architecture/`，也不要给文件改名。成功的正式文件中不应有隐藏 `.part`；如卷内存在残留可在确认无在途上传后排除。
5. 将数据库备份与上传卷归档以同一备份集保存到受控介质，并按需保存版本/环境配置（`.env` 单独加密保管，勿与公开备份混放）。确认备份文件可读、校验和匹配后再解除停写、启动服务。

### 6.3 恢复顺序

1. **先停写**：停止 `aether-api`、`celery-worker`、`scheduler`（若数据库也要重挂/还原，按数据库自身要求停数据库；恢复期间不得有采集、上传或晋级写入）。
2. **先恢复/挂载上传卷**：把备份集中的上传卷恢复到当前部署使用的持久卷，保留原有目录（`packages/`、`architecture/`）和原文件名；确认挂载点为卷根，`OPS_UPLOAD_DIR` 指向该卷根（Compose 默认 `/app/data/uploads`，不是 `/app/data/uploads/packages`），三个应用服务都挂同一个卷，且文件对 uid 10001 可读、需要继续上传时目录可写。
3. **再恢复数据库**：用同一备份集的数据库快照恢复 PostgreSQL（到干净目标库/实例）或 SQLite 文件，确保上传记录的引用与刚恢复的卷属于同一时点。核对上传记录、SHA-256、应用架构图路径与审计记录。
4. **最后启动并验证**：启动 API/Worker/Scheduler（以及所需数据库/Redis/Prometheus），等待健康检查通过；用实际账号验证软件包可下载且 SHA-256 与页面/数据库记录一致、应用架构图可打开（SVG 响应带 sandbox CSP）、历史审计可查询，再恢复新流量。

### 6.4 旧绝对路径兼容、`.part` 清理与一致性注意

- **无需数据迁移**：新记录只存相对文件名；历史记录的绝对路径由 `resolve_stored_file` 兼容读取。若记录的绝对路径仍在当前 root 内且文件存在则直接使用；若已随卷搬到新前缀/新机器（含旧 POSIX 或 Windows 绝对路径），只要旧路径形如 `.../<packages 或 architecture>/<basename>`，会回退到**当前对应 root** 下同名且通过安全校验的 basename。因而恢复时保留原文件名是兼容关键，不要重命名；回退只支持这种旧布局，其它外部绝对路径、路径穿越或缺失文件返回 404。
- **`.part` 不是正式文件**：上传先写同目录隐藏 `.<目标名>.<uuid>.part`，完整校验后 `os.replace` 原子落位为正式名；数据库只引用正式文件。崩溃/强杀可能留下 `.part`，但未提交的临时文件没有业务引用。仅在确认所有写入进程已停止/无在途上传后清理残留 `.part`，不要在运行中批量删除；正式文件则必须随卷保留。
- **孤儿与缺失**：数据库提交失败会回滚并删除刚写入的新文件；但人工替换卷、恢复错配或外部删除仍可能留下无引用的孤儿文件或使记录缺失（下载/读取 404）。孤儿文件不会被数据库自动暴露，也不会自动清理，应按备份集整体恢复并用校验和核对。
- **不要跨时点拼接**：切忌“数据库回滚到昨天、上传卷保留今天”或只恢复其中一方；可能表现为新旧图片混乱、下载记录指向不存在/被覆盖的文件。恢复后若需回退应用版本，也应让代码、数据库与上传卷属于可相互解释的同一发布批次。
- **测试边界**：pytest 的 autouse fixture 把 `settings.UPLOAD_DIR` 指到每测试 `tmp_path/uploads`，不会读写真实上传卷；不要把测试临时目录纳入生产备份或手工清理真实卷来“清理测试数据”。

## 7. Harbor 真实模式启用与故障排查

### 7.1 配置 `.env`（先 simulation，后 harbor）

1. 初始保持默认 `OPS_REGISTRY_MODE=simulation`：不发起任何仓库网络请求，镜像晋级按原 digest 模拟成功，适合离线演练。`OPS_REGISTRY_MODE` 仅接受 `simulation`/`harbor`（忽略首尾空白和大小写）；其它值会回退 `simulation` 并在启动日志告警，因此切换后要检查启动告警。
2. 在 `.env` 为主机准备独立凭据和白名单，示例（主机、账号、口令、项目名均为占位，替换为真实值）：
   ```ini
   OPS_REGISTRY_MODE=harbor
   OPS_REGISTRY_DEV_USER=robot-dev
   OPS_REGISTRY_DEV_PASSWORD=replace-with-dev-robot-token
   OPS_REGISTRY_PREPROD_USER=robot-preprod
   OPS_REGISTRY_PREPROD_PASSWORD=replace-with-preprod-robot-token
   OPS_REGISTRY_PROD_USER=robot-prod
   OPS_REGISTRY_PROD_PASSWORD=replace-with-prod-robot-token
   OPS_REGISTRY_ALLOWED_HOSTS=harbor-dev.example.internal,harbor-preprod.example.internal:8443,harbor-prod.example.internal
   OPS_REGISTRY_CA_FILE=/etc/aether/harbor/ca.pem
   ```
   Compose 把上述变量透传到 `aether-api`、`celery-worker`、`scheduler`。正式变量名以本节和 `.env.example` 为准；旧的 `OPS_HARBOR_*` 变量读取已移除。
3. 三库凭据按晋级方向各用各的：`dev → preprod` 从源端读取 DEV 账号并向目标端使用 PREPROD 账号；`preprod → prod` 源端使用 PREPROD、目标端使用 PROD。代码为源/目标构造独立客户端并分别取用凭据，不会把 DEV 账号发给 PROD；它也不替你判断两个配置值是否恰好相同，请在 Harbor 中创建三个独立 Robot 账号并按最小权限授权（源库 pull，目标库 pull/push），不要三库复用同一账号。
4. 在每个应用的档案中显式配置 `dev_registry`、`preprod_registry`、`prod_registry` 为实际仓库基地址，例如 `https://harbor-dev.example.internal/bank-dev`、`https://harbor-preprod.example.internal:8443/bank-preprod`、`https://harbor-prod.example.internal/bank-prod`（含项目前缀时镜像仓库路径为 `<项目前缀>/<image_name>`）。仅允许 `https://`；明文 `http://` 仅限 `localhost`/`127.0.0.0/8`/`::1` 本地假仓库测试且仍须在白名单。带 `user:pass@`、查询串/片段、非法路径的地址会被拒绝；`harbor` 模式下遗留的 `sim://...` 默认地址不是合法 HTTP(S) 端点，会明确失败，绝不静默改用模拟适配器。
5. 白名单 `OPS_REGISTRY_ALLOWED_HOSTS` 逗号分隔，每项 `host` 或 `host:port`。写 `harbor.example.internal` 时匹配该 host 的任意端口；也可以限定为 `harbor.example.internal:8443`。空白名单 fail closed，所有真实请求被拒；Harbor 返回的上传 `Location`、Bearer `realm` 也必须匹配同一白名单，否则中止且不向其发送凭据。

### 7.2 CA 只读挂载到容器

- `OPS_REGISTRY_CA_FILE` 是**容器内**路径，不是宿主机路径。把企业/自签 Harbor CA 的 PEM 文件以只读方式挂载到 `aether-api`、`celery-worker`、`scheduler` 的同一容器路径，并确保运行用户 uid 10001 可读。例如将 CA 放到部署目录 `./certs/harbor-ca.pem`（占位名），在三个服务现有 `volumes:` 列表中各追加一项（保留原有 `uploads:/app/data/uploads`，不要整段覆盖）：
  ```yaml
  volumes:
    - uploads:/app/data/uploads
    - ./certs/harbor-ca.pem:/etc/aether/harbor/ca.pem:ro
  ```
  同时在 `.env` 设置 `OPS_REGISTRY_CA_FILE=/etc/aether/harbor/ca.pem`，重建/重启三个应用服务。仓库自带 Compose 不自动挂载 CA，只配置变量而容器内无文件会导致 TLS 初始化明确失败（502）。
- CA 文件为空/未配置时使用系统信任库（由基础镜像 CA 包提供，企业代理签发证书需自行注入受信 CA）。CA 不存在或内容无效时 Harbor HTTPS 明确报错，不会关闭证书或主机名校验；纯回环 `http://` 测试地址不构建 TLS 上下文。修改 CA 后重启服务，并用 HTTPS 主机名验证证书链与 SAN 匹配。

### 7.3 验证、失败流水与排查

- 重启后先看启动告警：`OPS_REGISTRY_MODE=harbor` 但白名单为空会告警；`OPS_REGISTRY_CA_FILE` 指向文件不存在也会告警；模式拼错则回退 `simulation`。随后通过平台发起一次可回滚的 `dev → preprod` 晋级，检查目标 Harbor 中对应 digest 的镜像可查询、目标 tag 指向同一 digest；`prod` 还需本应用同 digest 的已签核冻结发布包。
- 成功时 `promote_image` 在同一事务里写入目标 `ImageRecord` 与 `status=success` 的 `ImagePromotion`，并返回流水；具备该应用查看权限的用户可查询 `GET /api/v1/registries/promotions?app_id=<APP_ID>`（Bearer 登录或页面上的晋级记录）。失败时接口返回 4xx/502，同时在数据库中可查到 `status=failed`、`mode=harbor`、`target_image_id=null`，保留 `source_image_id/app_id/source_env/target_env/image_digest`、`bundle_id`（仅生产）、操作人和时间；**不会创建目标 `ImageRecord`**。环境顺序、`expected_digest`、冻结发布包等前置校验失败不写流水。
- `harbor` 模式无静默降级：白名单不匹配、凭据缺失、CA 无效、`sim://` 地址、认证/网络/复制失败都以明确错误结束并在适配器阶段失败时记录失败流水。适配器抛出的 `HTTPException` 保留脱敏后的状态码与 detail；非 `HTTPException` 的异常统一包装为 502，只向 API 调用方暴露异常类型名，不回显可能含口令/Authorization 的原始异常。失败重试会产生新流水；排查时应以失败流水的时间、源/目标环境和 digest 对应到本轮日志与目标库状态。

| 失败现象/状态 | 可能原因与处理 |
|---|---|
| 启动告警说模式非法并回退 simulation | `OPS_REGISTRY_MODE` 不是 `simulation`/`harbor`（例如拼写错误）；改为 `harbor` 后重启并确认无该告警 |
| HTTP 403：白名单为空或主机不在白名单 | 设置非空 `OPS_REGISTRY_ALLOWED_HOSTS`，逐项核对源仓库、目标仓库与上传 `Location`/令牌 realm 的主机和有效端口；非默认端口写 `host:port`。明文 HTTP 非回环地址必须改 HTTPS |
| HTTP 400：仓库地址/环境/凭据配置错误 | 检查应用三环境地址是否 HTTP(S)、无 userinfo/query/fragment，镜像名/标签/digest 合法；晋级只支持目标 `preprod`/`prod`，源须为上一环境；确认源、目标环境的用户名与密码均非空 |
| HTTP 502：CA 文件不存在/无效或 TLS 失败 | 核对容器内 `OPS_REGISTRY_CA_FILE` 实际存在、可读、是正确 PEM CA；核对挂载到三个容器且主机名/SAN 匹配；未配置 CA 时确认系统信任库包含签发链。不要以跳过校验代替修复证书 |
| HTTP 401/403（来自 Harbor/令牌服务）或 502：认证失败 | 核对对应环境的 Robot 账号口令、项目/仓库对源 pull 与目标 pull,push 权限、令牌 realm 是否已列入白名单；检查未自动跟随 3xx 或受环境代理影响（适配器已禁用代理）。不要把三库账号混用 |
| 502：摘要不一致/不支持的 Manifest/格式错误 | 源端 Manifest 原始 bytes 或 Blob 流本地 SHA-256 与 descriptor/请求 digest 不符，或媒体类型/JSON/descriptor 非法；确认源库内容未被篡改、digest 正确。适配器会在校验源内容后中止，不把不匹配内容推到目标 |
| 502：Blob 上传/定稿或 Manifest 推送失败 | 查看目标 Harbor 可达性、上传会话状态、`Location` 是否在白名单内、目标是否返回意外状态/不匹配 digest 头。确认 Worker/调度所在容器临时目录可写且能容纳最大单层 Blob（>8MB 的 Blob 会从内存落临时盘） |
| 失败后目标库已有部分对象、平台无成功记录 | Registry 无跨库事务：失败可能残留已复制的 blobs、子 manifest 或未定稿会话；这是预期边界，按 Harbor 清理流程处理残留后用同一 digest 重试（Registry 对同 digest 对象幂等） |
| 重试/重新晋级前的核对 | 查 `GET /api/v1/registries/promotions?app_id=<APP_ID>` 的失败记录与原因；修正配置后发新请求，成功后应同时出现 `success` 流水与目标 `ImageRecord`。不要在未确认时删除失败流水或手工登记目标镜像绕过校验 |

补充边界：Manifest 推送后不回读目标，只信 2xx 与可选 `Docker-Content-Digest`；未做 DNS 固定，依赖白名单、逐 URL 校验、禁止重定向与禁用代理。若故障无法解释，先保持 `OPS_REGISTRY_MODE=simulation` 或暂停晋级，核对 CA/白名单/凭据/目标库，不要通过放宽白名单到任意主机或关闭 TLS 校验来绕过。

## 8. 变更与回滚

1. 在测试环境执行后端门禁 `ruff check backend tests`、`mypy`（按 `pyproject.toml` 清单）、`python -m pytest tests -q`，再执行前端 `cd frontend && npm ci && npm test && npm run build`（`build` 已含 `vue-tsc --noEmit`；需要完整 SPA 静态交付断言时先完成构建再跑 pytest）。
2. 表结构变更在 `core/migrations.py` 末尾追加幂等步骤，启动日志出现 `[MIGRATION] applied vN`；发布前按 §6 成对备份数据库与上传卷（升级前快照）。
3. 镜像回滚：回退到上一版标签；向前兼容的新增列/索引通常无需回滚数据。若旧版本不能读取新版本产生的记录，必须同时恢复升级前成对备份（数据库 + 上传卷），不能只回退镜像。
4. 前端回滚：回退镜像内的 `frontend/dist` 并重建/重启；旧令牌因 `jti`/`sid` 要求按既有安全语义需重新登录。

### 升级到 v3.0.0 的兼容性与回退注意

- **新增环境变量默认兼容**：未设置 `OPS_UPLOAD_DIR` 时本地仍为 `data/uploads`、Compose 默认 `/app/data/uploads`；`OPS_PIPELINE_LIVE_ENABLED` 默认 `false`；`OPS_REGISTRY_MODE` 默认 `simulation`；白名单/三库凭据为空、CA 未设置用系统信任库。不配置这些变量升级不会自动开启 live 或联网晋级。
- **上传无需数据迁移**：旧库中的绝对上传路径无需批量改写，按 §6.4 保留卷内原文件名和布局即可兼容；新上传记录写入相对文件名。部署时确保三应用服务挂载同一个新 `uploads` 卷（不要误把空命名卷当作旧本地 `data/uploads` 的迁移结果，已有本地文件需复制进卷并核对）。
- **前端版本**：`frontend/package.json` 与 `frontend/package-lock.json` 已统一为 `3.0.0`；`UI_DESIGN_V3.md` 的样式链接已改为仓库相对路径。
- **回退到旧应用版本**：v3 新写入的相对文件名记录不被更早版本按绝对路径直接读取（旧实现可能把相对值解析到错误位置或拒绝），因此“仅回退镜像、保留 v3 数据库与卷”可能导致新上传的软件包/架构图无法访问；请优先前滚修复，或按同一备份集恢复升级前的数据库与上传卷。仅回退代码、保留 v3 环境变量通常无害，旧版本忽略不认识的新变量；`OPS_REGISTRY_MODE=harbor` 等新开关不会被旧版本消费，需按旧版能力重新评估。
- **回滚期间的一致性**：还原后清除/重新登录浏览器与 Redis 临时会话并按 §6 验证下载、架构图与审计；不要在回滚窗口继续上传，避免在旧代码不认识的新记录/文件上产生新的不一致。

## 9. 安全变更说明（升级到 v2.5）

- 所有旧 access token 因缺少 `jti`/`sid` 失效；用户需重新登录。
- 登出会吊销整个登录会话：同一浏览器的其他标签页在下一次请求时也会被登出。
- 非演示模式不再种子化任何业务演示数据；已有演示数据保留并仅打印 `[DEMO-DATA]` 提示。若从演示库切换到生产，请手动清理资产/渠道/规则，并自行评估系统日志与审计样例的合规处理（工具无法可靠识别）。
- 已建立的 Web SSH/日志 WebSocket 现在与会话 `sid` 绑定；登出/禁用/改密/降权会主动断开，审计记录 `SSH_SESSION_REVOKED` / `LOG_STREAM_REVOKED`。同进程立即关闭；多 Worker 最坏约 `OPS_WS_REVALIDATE_SECONDS`（默认 2s）+ 一次 DB/Redis 往返。
- 登录响应不再包含 refresh token；浏览器只保存 HttpOnly Cookie。API 客户端应使用 `POST /auth/refresh`（保留 Cookie）或重新登录。
- `/metrics` 默认关闭；Prometheus 必须配置 Bearer。
- 若从 SQLite 切 PostgreSQL：先备份 SQLite，设置 `OPS_DATABASE_URL`，首次启动自动建表/迁移；`psycopg[binary]` 需可安装。
- 多 Worker 部署必须配置 Redis，并确保仅 scheduler 运行采集循环。

## 10. 批量命令被拒绝/要求确认

- HTTP 400 `命令被安全策略拦截`：命中灾难级规则，任何角色都不能执行；审计可查 `BATCH_BLOCKED`。
- HTTP 409 `需要二次确认`：命中高危规则，确认后在请求体加 `"confirm": true`（Web 界面弹窗确认）。
- 规则位于 `backend/services/command_guard.py`，修改后同步更新 `tests/test_command_guard.py`。该护栏基于正则，不是沙箱；Web SSH 原始字符流不经过该检查。

## 11. 验收冒烟（人工）

1. 登录后按权限逐项验证八个功能域：**应用中心**（创建/查看应用与架构图）、**权限与职责**、**变量与发布包**、**流水线**（默认 simulation；live 门禁以合并后的代码为准）、**镜像仓库**（simulation 晋级与失败流水）、**协作**（公告/审批/评论）、**Wiki**（跨应用隔离）、**软件包**（上传、校验 SHA256、下载；大文件走外链/NAS）。
2. 运维辅助域补验：CMDB 资产、可观测性（指标/日志/实时 WS）、告警规则与通知、批量任务、Web SSH 与审计、系统设置/用户；每域至少校验一次权限边界或越权拒绝。
3. 软件包上传后在卷中可见，容器重建后同一 `id` 仍可下载且内容一致；反向代理必须放行 `/api/v1/packages/upload` 的 ≥500MB body；备份恢复按 §6 演练数据库 + `data/uploads` 成对恢复。

## 12. 配置 rsyslog 转发（Syslog 接收器）

AETHER-OPS 的 syslog 接收器运行在 `scheduler` 进程（本地单进程模式由 `OPS_RUN_COLLECTOR=true` 的 API 进程运行），默认关闭。

### 12.1 启用

1. 在 `.env` 中设置：
   ```ini
   OPS_SYSLOG_ENABLED=true
   OPS_SYSLOG_PORT=5140
   # 推荐显式收敛来源网段；留空时仅接受 CMDB 中已纳管资产的 IP。
   OPS_SYSLOG_ALLOWED_CIDRS=10.20.0.0/16
   ```
2. Compose 部署默认**不发布** syslog 端口（接收器关闭时不额外暴露 5140）。启用后需在 `docker-compose.yml` 的 `scheduler` 服务中取消对应 `ports` 注释（UDP/TCP 各一行）；如改端口，保持 `.env` 的 `OPS_SYSLOG_PORT` 与两行端口映射使用同一变量插值。
3. 生产环境请在防火墙/安全组只放行实际日志源网段；非 root 容器无法绑定 514，因此默认使用 5140。
4. 启用后启动日志会出现 `[SYSLOG] 接收器已启动 ...`；同时 `[SECURITY]` 段会提示确认白名单与防火墙。

### 12.2 rsyslog 客户端配置

在需要转发的服务器上创建 `/etc/rsyslog.d/90-aether.conf`（`AETHER_OPS_HOST` 替换为管控中心地址）：

```conf
# /etc/rsyslog.d/90-aether.conf
# TCP 转发：接收器按换行分帧，必须使用 traditional 帧格式（不要用 octet-counted）。
*.* action(type="omfwd"
          target="AETHER_OPS_HOST"
          port="5140"
          protocol="tcp"
          TCP_Framing="traditional"
          action.resumeRetryCount="10"
          queue.type="linkedList"
          queue.size="10000")
```

UDP 方式（有丢包风险，适合低价值日志）：

```conf
# /etc/rsyslog.d/90-aether.conf
*.* @AETHER_OPS_HOST:5140
```

改完后执行 `systemctl restart rsyslog`，用 `logger -t aether-test "hello from $(hostname)"` 验证：可观测性页面的日志列表应出现该主机、服务 `aether-test`、级别 `INFO`。

### 12.3 关联主机与筛选

- 接收器按**来源 IP**匹配 `server_assets.ip`：匹配成功时 `asset_id`/`hostname` 使用资产记录；匹配不到时使用报文里的 hostname、`asset_id` 留空（可观测性页面的主机下拉会从已加载日志中补充这些主机名）。
- 日志页支持按主机、服务（TAG/APP-NAME）、级别（INFO/WARN/ERROR/CRITICAL）与关键字筛选。
- 单条报文超过 8KB 会被截断；单来源超过 `OPS_SYSLOG_RATE_LIMIT_PER_SOURCE` 条/秒会被丢弃（计数见进程停止日志）；TCP 连接超过 `OPS_SYSLOG_MAX_TCP_CONNECTIONS` 会被立即关闭。

### 12.4 实时推送与保留

- 配置了 Redis（`OPS_REDIS_URL`）时，scheduler 把日志发布到 `aether:logs:live`，各 API 进程订阅后推送到本进程的 WebSocket 客户端；未配置 Redis 时单进程模式仍实时，多进程部署只能看到已入库的历史日志（启动日志会告警）。
- 日志条数受 `OPS_MAX_LOG_ENTRIES` 约束：每批写入后都会修剪超出部分，`scheduler` 的周期性 `retention_service` 仍会继续执行。


## 五套独立子系统本地入口与门禁说明
- 本地无 Docker 运行器：`python deploy/local_subsystems.py` 启动 AAM `http://aam.localhost:8181`、dev `:8182`、audit `:8183`、infra `:8184`、obs `:8185`；演示种子默认仅本地开启 `OPS_SEED_DEMO=true`，生产保持 false。
- AAM 必填：`OPS_AAM_ENABLED=true`、`OPS_AAM_REQUIRED=true`、`OPS_AAM_CLIENT_ID`、`OPS_AAM_CLIENT_SECRET`、`OPS_AAM_REDIRECT_URI`、授权/令牌/userinfo 端点与 `OPS_AAM_JWKS_URL`；AAM 生产缺客户端密钥拒绝启动。
- 单点退出最终一致：AAM `/oauth/logout` 或强制下线结束后，其他系统在下一次 refresh（最多一个 access token 寿命，默认 30 分钟）返回 401“统一身份会话已结束，请重新登录”。
- 生产 `OPS_ENV=production` 自动关闭 `/docs`、`/redoc`、`/openapi.json`；镜像库默认 `simulation`，不会假装真实推送。
- 审计链校验：`python -m backend.scripts.verify_audit_chain` 与管理员接口 `GET /api/v1/audit/verify`。
- 演示数据清理：仅在已备份的维护窗口、显式设置 `OPS_DATABASE_URL` 后使用 `python -m backend.scripts.purge_demo_data`（默认 dry-run，追加 `--yes --include-infra --include-obs` 才删除精确演示集）；本轮不在生产执行，详见 `deploy/prod/README.md`。

## 生产重建
生产容器拓扑、Caddy HTTPS 入口、备份/回滚与证书续期以 `deploy/prod/README.md` 为准；渲染脚本 `deploy/prod/render_standalone_prod.py` 从仓库 `docker-compose.yml` 生成生产 compose，密钥均保留 `${VAR:?}` 占位，不提交生成文件。

## 13. 字段加密密钥轮换演练（D-15）

字段加密使用 `MultiFernet` 密钥环，密文继续保留版本前缀 `enc:v1:`（外层格式稳定，密钥版本由环内 Fernet 令牌标识）。`OPS_DATA_KEY` 永远是新的主写入密钥；历史密钥按顺序放入 `OPS_DATA_KEY_PREVIOUS` 或逗号分隔的 `OPS_DATA_KEYS`。`decrypt_text()` 在任何已配置密钥都无法验证密文时抛出 `CredentialDecryptionError` 并写 ERROR 日志，绝不把空串当作正常凭据继续使用。

演练步骤（先在临时库/恢复库执行，禁止直接在未备份生产库演练）：

1. 对数据库做一致性备份（见第 15 节），并把 `data/uploads` 与备份成对保存；确认所有 API/Worker/scheduler/五子系统实例使用同一密钥环配置。
2. 生成新主密钥 `NEW_KEY`。先在所有实例配置 `OPS_DATA_KEY=NEW_KEY` 且将旧密钥放入 `OPS_DATA_KEY_PREVIOUS`（已有多个历史密钥则升级为 `OPS_DATA_KEYS=OLD_KEY1,OLD_KEY2`），滚动重启；此阶段新写入已由新密钥加密，旧密文仍可读。
3. Dry-run 校验并统计待轮换字段：
   ```powershell
   python -m backend.scripts.rotate_data_key --dry-run
   ```
   输出只包含计数（`scanned`/`needing_rotation`/`rotated`/`tables`），不输出明文或密钥。若任一密文损坏或缺少历史密钥，脚本以非零退出并整体不写入。
4. 在维护窗口执行实际轮换（幂等、单事务提交全部字段，失败整批回滚）：
   ```powershell
   python -m backend.scripts.rotate_data_key
   python -m backend.scripts.rotate_data_key --dry-run   # 应显示 needing_rotation=0
   ```
5. 轮换覆盖 `server_assets`、`notification_channels`、`paas_integrations`、`app_variables`、`aam_signing_keys`、`aam_mfa_credentials` 的已加密列。确认业务读写、SSH/通知/变量解密正常后，才从 `OPS_DATA_KEY_PREVIOUS`/`OPS_DATA_KEYS` 移除旧密钥；若仍需回滚到旧密文，则保留旧密钥并同时保留新密钥环。
6. 回滚方案：应用回滚不改变数据库密文；若必须恢复数据库，使用演练前备份并恢复旧密钥环。任何时候都不要删除旧密钥后再尝试读取旧备份。

国密/KMS/Vault 演进接口设计（本轮为接口规划，不伪造实现）：

- **KeyProvider**：`get_primary()` / `get_decryption_ring()` / `rewrap(ciphertext)`；本地 env 密钥、Vault Transit、KMS 或 HSM 都实现同一契约，主密钥材料不下发业务进程（远程 encrypt/decrypt）。
- **Envelope 格式**：未来引入 `enc:v2:<key_id>:<nonce>:<ciphertext>` 时保持对 `enc:v1:` 只读兼容；`key_id` 用于审计与轮换定位，不存密钥本身。
- **算法套件**：在 `FieldCipher` 接口后增加 `SM4-GCM`（国密合规场景）与现有 AES-GCM/Fernet 套件标识，分别定义 nonce 长度、AAD（表名/列名/记录 id）和认证标签校验；SM4 可用性取决于离线依赖，不能用自实现密码学替代。

## 14. 变更窗口/CR 校验与堡垒机审计（D-18）

- **冻结窗口**：管理员通过 `POST /api/v1/infra/change-windows` 创建（`name/reason/scope=all|batch|infra/starts_at/ends_at`），`GET /api/v1/infra/change-windows?active_only=true` 查询，`POST /api/v1/infra/change-windows/{id}/disable` 解除。只要存在生效且作用域匹配的窗口，`batch.execute` 与 infra_ops 关键写（主机、中间件参数、网络/网关策略、灾备演练创建/执行/回切）无有效 CR 时返回 `409`，错误码 `CHANGE_FREEZE_ACTIVE`，写 `CHANGE_FREEZE_BLOCKED` 失败审计。
- **CR 变更单豁免**：管理员经 `POST /api/v1/infra/change-tickets` 登记经审批的 `ticket_no/title/scope/valid_from/valid_until`；`POST /api/v1/infra/change-tickets/{id}/revoke` 撤销。校验状态必须 `approved`、未过期且 scope 匹配。批量请求体传 `change_ticket`；infra_ops 写请求可在 JSON 中传 `change_ticket` 或使用 `X-Change-Ticket` 请求头（删除/执行/回切可用同名查询参数）。每次放行写 `CHANGE_CONTROL_ALLOWED`，无效/未知/撤销/过期写 `CHANGE_TICKET_REJECTED`。
- **强制开关**：`OPS_REQUIRE_CHANGE_TICKET=true` 时，即使没有封网窗口，批量执行和 infra_ops 关键写也必须提供有效 CR；无 CR 返回 `409` / `CHANGE_TICKET_REQUIRED` 并写 `CHANGE_TICKET_REQUIRED` 审计。默认 `false` 保持兼容，生产建议按变更窗口逐步强制。
- **堡垒机命令拦截**：Web SSH 交互终端在输入到达本地 PTY/Paramiko/模拟 shell 前，以 `TerminalInputGuard` 还原命令行并匹配高风险规则（`rm -rf`/`mkfs`/`dd` 写块设备/关机重启/防火墙清空/下载即执行等）；命中后把回车替换为 Ctrl-C 使该行不执行，并写 `SSH_COMMAND_BLOCKED` 审计，记录规则编号（如 `SSH-BLOCK-01`）与会话 `session_id`，绝不记录密码、令牌或原始命令文本。RBAC 与会话吊销仍是主控制，正则拦截不是沙箱。

## 15. 备份恢复校验、SIEM 外送与 SBOM 门禁预留（D-19）

- **SQLite 在线备份与校验**（使用在线 `.backup` API，WAL 下也是事务一致快照）：
  ```powershell
  python -m backend.scripts.backup_db --output data/backups/ops_$(Get-Date -Format yyyyMMdd_HHmmss).db --verify
  ```
  `--verify` 会重新打开备份做 `PRAGMA integrity_check`、逐表比较源库与恢复副本行数、并在恢复副本上校验审计哈希链；任一不一致返回非零。备份同时应成对保存 `data/uploads`。
- **PostgreSQL pg_dump 封装**：脚本默认使用 `OPS_DATABASE_URL`，`--output` 生成 custom-format dump，`pg_dump` 通过 `PGPASSWORD` 环境变量接收密码（密码不进入 argv）。恢复校验要求显式提供独立临时恢复库 `--verify-url`，脚本拒绝与源库相同的地址；流程为 `pg_restore --clean --if-exists --exit-on-error` 到该临时库，再比对各表行数并验证恢复库审计链。示例：
  ```powershell
  python -m backend.scripts.backup_db --output data/backups/aether_ops.dump --verify --verify-url "postgresql+psycopg://user:pass@db:5432/aether_ops_restore_verify"
  ```
  验证库必须是空库/一次性库，禁止指向生产库；演练后删除临时库。
- **SIEM/Webhook 单向外送适配**：`backend/release_audit/siem_export.py` 提供 `WebhookSiemAdapter` 与 `export_pending_audit_events(db, adapter, after_id, limit)`。仅推送带 `prev_hash`/`entry_hash` 的哈希链行，事件字段再次经 `redact_sensitive_text` 脱敏；外送前复用 `_validate_webhook_url` 的 HTTPS/公网地址/显式 allowlist SSRF 防护，固定已验证 IP 且不跟随重定向，只在 2xx 时推进游标。配置 `OPS_SIEM_WEBHOOK_URL`/`OPS_SIEM_WEBHOOK_TOKEN`/`OPS_SIEM_EXPORT_BATCH_SIZE` 后可用 `export_pending_to_configured_siem(db, after_id)`；内部 SIEM 必须加入 `OPS_WEBHOOK_ALLOWED_HOSTS` 显式白名单。该入口为单向推送，不接收外部指令；空 URL 返回“未配置/待接入”，不伪造成功。
- **SBOM/镜像签名门禁预留**：`backend/release_audit/supply_chain_gate.py` 提供 `evaluate_supply_chain_gate(artifact, digest, sbom=..., verifier=...)` / `enforce_supply_chain_gate(...)`。`OPS_SUPPLY_CHAIN_GATE_ENABLED` 默认 true；未注入真实 `SupplyChainVerifier` 时返回 `status=not_configured`、`passed=false` 与“未配置/待接入”，只有 SBOM 存在且签名验签同时通过才返回 `passed=true`。`OPS_SUPPLY_CHAIN_GATE_REQUIRED=true` 时 `enforce_*` 对未配置/失败结果抛出 `SupplyChainGateError`；后续发布流水线在投产门禁处调用即可，不将预留状态当作通过结论。

## 16. 二轮银行级底座运行手册（D-20..D-26）

### 16.1 ITSM 变更、CAB 与重大故障

- `POST /api/v1/itsm/changes` 创建草稿；`.../{id}/submit` 进入 `pending_cab`，`approve/reject` 会签，`execute → start-pvt → pvt` 闭环，失败可 `rollback`。`major` 或 `A/tier1` 核心系统强制回退方案和两名不同 CAB 会签，申请人不得审批本人单据。
- 封网检查同时覆盖 infra `change_windows` 与 release-audit `ChangeFreezeWindow`；仅 `emergency` 且填有 `emergency_exemption_no` 的变更可在封网期提交，拒绝/放行均写 ITSM 审计链。
- `MajorIncidentReport` 记录监管快报、RCA 与整改 Action Item；`POST /api/v1/itsm/incidents/{id}/actions/{index}/close` 闭环行动项，P1 报告有未闭环项、缺 RCA/监管快报时 `close` 返回 409。
- `GET /api/v1/itsm/inbox` 聚合当前用户 CAB 待签、AAM 权限待审、投产审批、未确认告警与未认领故障，返回 `counts` 与统一 `items`；供 AAM/前端待办面板消费。

### 16.2 PAM 录像、JIT 与双人复核

- Web SSH 会话将输入/输出写为 asciicast v2 文件（`OPS_SSH_RECORDING_DIR`，默认 `data/recordings/ssh`）。密码提示后的输入只落固定掩码，敏感赋值/CLI 凭据经 `redact_sensitive_text` 脱敏，回声行抑制；文件 0600 追加写。
- 管理员/审计员（viewer 只读）访问 `GET /api/v1/pam/sessions` 检索（会话、用户、资产、起止时间），`.../{sid}/replay` 返回事件回放，`.../{sid}/download` 取原始 `.cast`；operator 查询返回 403。
- `POST /api/v1/pam/grants` 申请 JIT（强制原因，1..120 分钟，默认 60），管理员审批且审批人≠申请人；`GET /api/v1/pam/grants/check?asset_id=&operation=` 每次校验并自动回收到期项。`scheduler` 每轮也调用 `expire_privilege_grants()`，到期记录 `JIT_GRANT_EXPIRED`。
- `OPS_DUAL_CONTROL_REQUIRED=false` 时批量危险命令仅在携带 `dual_control_token` 时调用 AAM 契约 `/api/v1/aam/dual-control/verify`；设为 true 后无令牌 409，AAM 不可达/超时熔断 503，均失败关闭。SSH 确认级命令须以 WS 查询参数 `dual_control_token` 验证通过才允许；灾难级规则永不放行。本地单测可 `set_dual_control_verifier()` 注入。

### 16.3 QA 准入、UAT、环境锁

- `/api/v1/qa/gates` 保存版本/镜像 digest、测试通过率、覆盖率、SAST/SCA/镜像扫描摘要、SBOM 与验签状态；`/api/v1/qa/uat-signoffs` 写 SHA-256 自封签字单，`.../{id}/verify` 检测篡改；`/api/v1/qa/environments/reserve` 对 SIT/UAT/准生产基线持锁，冲突版本 409，可释放/到期回收。
- `GET /api/v1/qa/gates/evaluate?application=&version=&mode=strict|warn`：UAT 无效/缺失、覆盖率<80%、自动化通过率<95%、未豁免/过期豁免的 Critical、High 超过 0、SBOM/签名失败均 `failed`；外部扫描器为 `unconfigured/skipped` 时总体 `unconfigured`，严格模式阻断、warn 模式仅对该状态放行。阈值用 `OPS_QA_*` 调整。
- 已登记的 `A/B`（含旧 `tier1/tier2`）应用经 `/api/v1/release-audit/standard-pipelines/{id}/deploy` 或 `/batch-deployments` 进入 production 时调用同一评估器；未登记应用保持既有交付兼容。`QualityWaiver` 仅管理员可批，写 `QA_WAIVER_APPROVE` 哈希链审计。
- `/api/v1/qa/reports/parse/{sarif|cyclonedx|trivy}` 与 `backend.qa_gate.parsers` 提供纯离线解析，无网络依赖。

### 16.4 路由归属、流水线租约与关联 ID

- **路由权威**：`bank-dev-release-hub` 仅以 GET-only 镜像保留 wiki/collaborations/release-audit 查询，写入口分别在 obs/release-audit；`bank-release-audit` 的 `/users` 仅 GET，建号/改密/提权只在 AAM。
- **流水线租约**：`backend/core/leases.py` 使用 Redis `SET NX PX + Lua` 比较 token/owner 续期与释放；无 Redis/运行期异常降级进程内 RLock 并告警。`PipelineLeaseGuard` 在后台线程按 TTL/3 心跳，失去 fencing token 后下一副作用前停止；`recover_expired_pipeline_runs()` 由 scheduler 每轮扫描，Redis NX 保证仅一个 Worker 接管，已成功步骤不重放。`OPS_PIPELINE_LEASE_TTL_SECONDS` 默认 30。
- **Correlation ID**：纯 ASGI 中间件读取校验 `X-Correlation-ID`（不合法则生成 32 位 UUID），写入响应头、ContextVar、`aether.correlation` 结构化日志与审计 `audit_logs.correlation_id`；带关联 ID 的审计使用 v3 canonical（包含 correlation_id）入哈希链，历史 v1/v2 继续可验。AAM/Paas/SIEM/LLM/Webhook/双人复核出站客户端带同一头。保持 GZip 小响应不压缩阈值。迁移版本 v27。
- **双模型**：`GET /api/v1/obs/unified/alert-rules` 与 `/unified/incidents` 统一返回 legacy/obs 规则和协同单/事件；`POST /unified/sync/alert-rules` 以 `[OBS:<code>] name` 幂等投影到 `alert_rules`，`POST /unified/sync/incidents` 以 `COLLAB-<id>` 幂等同步协同单到 `obs_incidents` 并追加时间线。

### 16.5 企业密码、目录、分级与升级

- `backend/core/crypto.py` 的 `CipherBackend` 默认仍为 MultiFernet；`register_cipher_backend()`/`get_cipher_backend()` 支持注入国密实现，内置 `sm3/sm4` 在未注入审阅库前 `available=false` 且调用显式抛 `CryptoBackendUnavailable`。`SecretProvider` 的 env 提供者可用，Vault/KMS 桩未注入真实客户端时只报 `unconfigured`/`SecretProviderUnavailable`。
- `backend/services/directory_sync.py` 默认 `unconfigured`；配置 `OPS_LDAP_*` 并注入/安装可选 `ldap3` 后可同步。禁用/离职账号自动 `is_active=false`、`token_version+1`、调用会话失效并写 `DIRECTORY_USER_DISABLED`；已停用本地账号不会因目录同步自动复活，异常不吞。接口 `GET /api/v1/directory/status`、`POST /api/v1/directory/sync`（管理员）。scheduler 可按 `OPS_LDAP_SYNC_INTERVAL_SECONDS` 接入。
- `Application.tier` 接受 `A/B/C`（核心/重要/一般）并兼容 `tier1/tier2/tier3` 别名；ITSM 双签与 QA 准入使用同一分类规则。
- 告警升级策略 `/api/v1/obs/escalation-policies`、记录 `/api/v1/obs/escalations`、手动评估 `POST /api/v1/obs/escalations/evaluate`；未 ACK 的 legacy `AlertEvent` 或存在 pending responder 的 `ObsIncident` 超过策略超时，按当前值班表 `secondary_name/manager_name`（或策略指定目标）幂等生成 secondary/manager 升级通知，站内账号存在时写 `Notification`，事件追加时间线。scheduler 每轮自动评估。`oncall` 新增 `manager_name`；迁移 v28。

### 16.6 CMDB 拓扑与 WORM

- `POST/GET/DELETE /api/v1/cmdb/dependencies` 管理有向边“source 依赖 target”（应用→应用/中间件/主机/集群），`GET /api/v1/cmdb/impact?node_type=&node_id=` 或 `/impact/{type}/{id}` 逆边 BFS 返回全部受影响上游应用、路径、深度、最高等级，环安全。
- `python -m backend.scripts.export_compliance_bundle --start ISO --end ISO --output bundle.zip`（或管理员 `POST /api/v1/compliance/bundles`）打包范围内变更单、发布审核/部署、审计日志及整链校验报告、灾备演练 RPO/RTO。`manifest.json` 列每个文件 SHA-256/大小，`manifest.sha256` 是 manifest 的 SHA-256 签名；zip 写后置只读且拒绝覆盖。
- 校验：`... --verify bundle.zip`、`POST /api/v1/compliance/bundles/{filename}/verify` 或 `POST /api/v1/compliance/bundles/verify`（原始字节）。逐项核对签名、成员清单、路径穿越/重复项、大小与摘要；篡改返回 `ok=false` 与非零 CLI。归档只读性靠文件权限/不覆盖实现，持久 WORM 介质由部署层对象锁/只读卷提供。

### 16.7 D-26 质量门禁与故障演练

- 离线压测：`python -m tests.perf.load_baseline --quick`（完整检查去 `--quick`，`--output` 存 JSON，`--baseline` 对比）；覆盖批量并发 P95/P99、SQLite WAL 日志吞吐、鉴权接口延迟。CLI 使用隔离临时库；模板见 `tests/perf/BASELINE_TEMPLATE.md`。
- 混沌回归：`tests/chaos/test_resilience.py` 注入 Redis 连接失败与恢复、AAM 双人复核超时/熔断/半开恢复、Webhook 超时熔断。Redis 状态与租约在故障期间本地降级，恢复后回主通道；下游调用失败关闭，不伪造成功。
- CI：backend 增 `bandit -q -r backend -x backend/aam_portal -ll -iii`，mypy 范围扩至纯核心模块与离线解析器（配置见 `pyproject.toml`，`pam.py` 新模型已迁移 `Mapped`）；frontend 同时跑 `npm test` 与 `npm run test:coverage`；新增 `e2e-smoke` job 启五子系统并跑 `npm run test:e2e`。契约防漂移见 `tests/test_openapi_contract_drift.py`。
