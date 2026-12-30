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
| `scheduler` | `deploy/schedule_healthcheck.py` 读取 `/proc/1` 并核对 `python -m backend.scheduler` 非僵尸，同时检查最近尝试、最近成功和连续失败 | 30s / 5s / 20s / 3 | 进程死亡、事件循环卡住、持续迭代异常均失败；心跳位于共享上传卷 `scheduler_health.json` |
| `prometheus` | `wget --spider -q http://127.0.0.1:9090/-/ready` | 15s / 5s / 10s / 6 | BusyBox wget 检查 HTTP 服务与配置就绪 |

Kubernetes 示例：
```yaml
livenessProbe:  { httpGet: { path: /health,       port: 8000 } }
readinessProbe: { httpGet: { path: /health/ready, port: 8000 } }
```

## 4. Prometheus 抓取

`deploy/prometheus.yml` 在六独立宿主口径下抓取各子系统（阶段 A 新增 `itsm-hub:8000`；旧单体目标已移除，兼容单体仅按需保留）。各宿主统一通过 `install_subsystem_metrics(app)` 暴露只读 `GET /metrics`，只接受 `Authorization: Bearer <OPS_METRICS_TOKEN>`，空令牌拒绝全部请求；可选 `OPS_METRICS_ALLOWED_IPS` 按直接客户端地址做 CIDR 过滤，不信任转发头。修改 targets 后需人工重启 Prometheus。配置使用：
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

### 6.5 定时备份与每周恢复演练（D-50）

- **交付与安装**：主机自动化位于 `deploy/prod/backup/`，夜间入口 `nightly_backup.sh`（`pg_dump --format=custom` + 完整 uploads 卷 tar），演练入口 `weekly_restore_drill.sh`，安装脚本 `install_backup_timer.sh`。在主机以 root 执行 `sudo bash deploy/prod/backup/install_backup_timer.sh`；它把运行时装到 `/usr/local/lib/aether-backup`、单元装到 `/etc/systemd/system`，并仅在 `/etc/aether/backup.env` 不存在时生成 root-only 模板，随后 `daemon-reload` 并启用 `aether-backup.timer` / `aether-restore-drill.timer`。安装脚本只安装 timer，不立即备份，不改 `.env`，不存储数据库口令；本仓库任务不执行生产安装。可用 `--dry-run` 预览、`--no-enable` 只安装。两个 Python 入口与 shell 包装器均支持 `--dry-run`，只输出结构化 JSON 计划，不建目录、不取锁、不调用 Docker、不写状态标记。
- **成对快照与轮转**：夜间服务默认 `OnCalendar=daily`、`Persistent=true`、`OnFailure=aether-backup-failure@%n.service`（失败经 `logger` 记 err 并落 journal）。脚本按 §6.1 停写纪律先停 `aether-api`、`aether-celery-worker`、`aether-scheduler`（仅原先运行者，全部确认停止后）在同一窗口读库和打包整个 uploads 卷，校验可读性、大小与 SHA-256，写入 staging 后才原子改名为 `<BACKUP_ROOT>/sets/<UTC时间戳>/`，最后重启原先运行的容器。`BACKUP_ROOT` 默认 `/var/backups/aether-ops`，`BACKUP_KEEP` 默认 14（必须是 ≥1 的整数），只轮转规范且完整的已提交集合，保留最新 N 份并保护当前成功集合；`.inprogress-*` staging 是失败/崩溃残留，默认只在超过 24 小时后清理，符号链接、未知名称和正式上传文件不会被清理。备份根与集合目录为 `0700`，独立于部署源码目录。数据库密码只来自容器自身的 `POSTGRES_PASSWORD` 环境并仅在容器内赋给 `PGPASSWORD`，不进入 argv/日志。
- **状态标记（供 D-51）**：成功提交后原子写入 uploads 根的 `backup_state.json`（`0644`，无凭据）。固定顶层字段：`last_success_at`（UTC ISO 带 `Z`，仅成对备份提交成功后更新）、`last_attempt_at`、`last_status`（`success|failed`）、`size_bytes`（两文件合计）、`sha256`（`SHA256("<database.sha256>\n<uploads.sha256>\n")` 成对摘要）、`database`/`uploads` 明细（大小、哈希、文件）、`last_restore`、`last_error`、`updated_at`。失败尝试保留旧 `last_success_at` 和旧的成对信息，只记失败状态/错误；最近演练结果跨夜间备份原样保留。D-51 读取该文件并以 `last_success_at` 超过 25 小时判过期；无标记/无成功时间如实告警，不伪造成功。解析与合并纯函数见 `deploy/prod/backup/backup_lib.py`（`parse_backup_state`、`load_backup_state`、`merge_backup_record`、`merge_restore_result`、`plan_rotation`、`plan_staging_cleanup`）。
- **每周恢复演练**：`aether-restore-drill.timer` 默认 `OnCalendar=weekly`、`Persistent=true`，对应服务同样配置 `OnFailure`。演练先核对最新完整备份集的 manifest、两文件大小、SHA-256 和成对摘要，再在已运行的 `aether-api` 容器内创建唯一 `aether_restore_verify_<stamp>_<随机>` 临时库，调用既有 `backend/scripts/backup_db.py --verify --verify-url <临时恢复库>`（去密 URL 仅作为参数，密码只走派生的子进程 `PGPASSWORD` 环境），由该模块做新的 custom dump、`pg_restore --clean --if-exists --exit-on-error` 到临时库、全表行数与审计哈希链校验。`finally` 只删除本次创建的临时库（`DROP ... WITH (FORCE)`）和临时 dump，清理失败也记 `failed`；结果写入 `last_restore={result:ok|failed|not_run, checked_at(带 Z), reason, ...}`，不推进 `last_success_at`。即演练证明当前 dump/restore 链路可恢复，同时独立校验最新夜间成品完整性；它不是拿历史夜间 dump 直接回灌。数据库角色需有 `CREATEDB`/建删临时库权限，受限角色应单独授权，不能跳过校验；演练含一次在线 dump 读负载，宜在低峰执行。
- **失败处置**：先看 `systemctl status` 与 `journalctl -u aether-backup.service -u aether-backup-failure@<实例> --since today`（演练对应 `aether-restore-drill.service`）。若夜间失败，确认原先运行的 API/Worker/Scheduler 已由 `finally` 重启；仍停止时核对后用 `docker start <容器>` 并看健康检查。确认 `backup_state.json` 的 `last_status=failed`/`last_error` 且 `last_success_at` 未推进；查磁盘、Docker/`pg_restore --list`、tar 卷权限及主机锁，不手改 marker 伪装成功。SIGKILL/掉电后先确认无脚本在跑再人工清理超过 24h 的 `.inprogress-*`。演练失败时检查并清理遗留 `aether_restore_verify_*` 临时库与 `/tmp/aether_restore_drill_*.dump`，修复后手工 `systemctl start aether-restore-drill.service`，成功前保持 `failed`/旧成功时间。
- **加密与异地建议**：备份集为明文数据库业务数据与上传内容。备份根须 root-only（`0700`）并放独立于 uploads 与 `/opt/aether-ops` 源码的持久盘，建议启用主机/LUKS 盘加密；异地/对象存储副本使用独立密钥的客户端加密（如 `age` 或受管 KMS）并在恢复演练中验证解密，密钥不与加密备份同盘、不写入 uploads 卷或仓库。`.env` 与数据库口令单独加密保管，不纳入公开备份。仓库脚本当前只负责本机成对备份/演练，不自动上传异地或加密；由主机运维配置加密/复制，且恢复生产仍须按 §6.3 先停写、先恢复同一集合的 uploads、再恢复数据库并验证后放流量。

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
   当前最新版本为 **v32**（`aam_governance_and_dual_control_tables`）：用 ORM 模型 `checkfirst=True` 补建 `aam_dual_control_challenges`、`aam_password_policy_states`、`aam_user_profiles`、`aam_approval_delegations`、`aam_governance_policies`。全新库（`create_all` 已建表）与旧库（缺这些表）重复执行均无报错，不修改既有列/数据、不写种子数据；仅运行迁移而未运行 `create_all` 的部署也会补齐这 5 张表。升级后应看到启动日志 `[MIGRATION] applied v32 ...`，第二次启动不再应用该版本。
3. 镜像回滚：回退到上一版标签；向前兼容的新增列/索引通常无需回滚数据。若旧版本不能读取新版本产生的记录，必须同时恢复升级前成对备份（数据库 + 上传卷），不能只回退镜像。
4. 前端回滚：回退镜像内的 `frontend/dist` 并重建/重启；旧令牌因 `jti`/`sid` 要求按既有安全语义需重新登录。

### 升级到 v3.0.0 的兼容性与回退注意

- **新增环境变量默认兼容**：未设置 `OPS_UPLOAD_DIR` 时本地仍为 `data/uploads`、Compose 默认 `/app/data/uploads`；`OPS_PIPELINE_LIVE_ENABLED` 默认 `false`；`OPS_REGISTRY_MODE` 默认 `simulation`；白名单/三库凭据为空、CA 未设置用系统信任库。不配置这些变量升级不会自动开启 live 或联网晋级。
- **上传无需数据迁移**：旧库中的绝对上传路径无需批量改写，按 §6.4 保留卷内原文件名和布局即可兼容；新上传记录写入相对文件名。部署时确保三应用服务挂载同一个新 `uploads` 卷（不要误把空命名卷当作旧本地 `data/uploads` 的迁移结果，已有本地文件需复制进卷并核对）。
- **前端版本**：`frontend/package.json` 与 `frontend/package-lock.json` 已统一为 `3.0.0`（历史版本；当前版本为 **3.1.0**，见 README 与 CHANGELOG）；`UI_DESIGN_V3.md` 的样式链接已改为仓库相对路径。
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


## 六套独立子系统本地入口与门禁说明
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

1. 对数据库做一致性备份（见第 15 节），并把 `data/uploads` 与备份成对保存；确认所有 API/Worker/scheduler/六子系统实例使用同一密钥环配置。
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
- **强制开关**：`OPS_REQUIRE_CHANGE_TICKET=true` 时，即使没有封网窗口，批量执行和 infra_ops 关键写也必须提供有效 CR；无 CR 返回 `409` / `CHANGE_TICKET_REQUIRED` 并写 `CHANGE_TICKET_REQUIRED` 审计。开发和测试可保持 `false`，生产渲染产物与 HA 模板固定为 `true`。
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
- CI：backend 增 `bandit -q -r backend -ll -iii`（全仓扫描，已无 `aam_portal` 豁免），mypy 按 `pyproject.toml` 的 `files` 显式模块清单校验（覆盖核心、认证/权限/数据库、已迁移 ORM 模型、领域服务、服务令牌校验与路由模块；全树 `mypy backend` 仍受旧式 `Column(...)` 类型债阻塞）；frontend 同时跑 `npm test` 与 `npm run test:coverage`；`e2e-smoke` job 启六子系统并跑 `npm run test:e2e`。契约防漂移见 `tests/test_openapi_contract_drift.py`。

## 17. 高可用与持久化异步流水线（D-34）

### 17.1 能力边界

- **线程池（默认本地）**：`OPS_USE_CELERY=false` 时流水线继续由 API 进程内 `ThreadPoolExecutor` 执行，Redis 租约（`OPS_PIPELINE_LEASE_TTL_SECONDS`）与步骤级提交不变。该模式下 API 进程退出/崩溃会丢失内存中的执行，重启时对没有活跃租约的 `running` 运行标记 `failed`（`interrupted=true`）；仅适合单进程/演练。
- **Celery + 共享 Redis**：`OPS_USE_CELERY=true` 时 `dispatch_pipeline_run()` 优先把任务 `aether_ops.run_pipeline_run` 发到 Broker。Worker 在独立进程执行同一套 `_advance_pipeline_steps`：每步开始前提交 `running`，结束后提交 `succeeded/failed` 与日志，到 QA/Ops 门禁时停在 `waiting_qa/waiting_approval`，审批后再次入队继续。API 进程重启不再回收 `running` 运行；重启后的 API 只读数据库，任务继续由 Worker 推进。
- **租约与接管**：任务携带 `run:{id}` 的 Redis 租约（`SET NX PX + Lua` 比较 token/owner），`PipelineLeaseGuard` 按约 `TTL/3` 心跳。Worker 在首个副作用前调用 `LeaseManager.redeem()` **把继承的旧 token 原子兑换为新 fencing token**：同一旧 token 的重复 Celery 消息只有一个能兑换成功，其余直接放弃；继承租约已过期/已被接管时同样兑换失败并退出。Scheduler 每轮扫描租约已不存在的 `running` 运行，重新入队并把调度器刚取得的租约随 Celery 消息交给 Worker，排队期间租约一直存在，因此不会被每轮重复派发。
- **断点语义**：`succeeded/skipped` 步骤不会重放；持久化在数据库的已完成步骤和门禁结论在重启/接管后保持。**Worker 在步骤执行中死亡时该步结果是未知的**：接管会从该 `running` 步骤重新进入执行器（不是保证外部副作用 exactly-once）。生产 live 流水线的步骤/外部部署需幂等，或先在演练模式验证中断恢复；不要用删除数据库行/手工改 `succeeded` 的方式跳过未知步骤。
- **降级**：Celery/Redis 派发失败（例如本地未启动 Redis 却设置了 `OPS_USE_CELERY=true`）会记录 `[PIPELINE] Celery/Redis 派发失败 (...)，降级为本地线程池执行 run_id=...` 并回退线程池；CPU 队列槽位仅在回退时继续占用，Celery 成功派发时 API 侧预留槽位立即释放。未配置 Redis 时租约为进程内内存锁，只有单进程安全。
- **门禁与取消不变**：SoD（提交人≠QA≠Ops）、冻结发布包、QA/Ops 审批接口、取消后“在途步骤完成即停”、回滚规则均未改变；路由层 `dispatch_pipeline_run()` 签名兼容，返回 `"celery"` 或 `"threadpool"`（调用方原先忽略返回值）。

### 17.2 D-34 环境变量契约

| 环境变量 | `Settings` 属性 | 默认 | 说明 |
|---|---|---|---|
| `OPS_USE_CELERY` | `USE_CELERY` | `false`（基础 Compose 的 API/Worker/Scheduler 显式 `true`） | 流水线/批量任务优先走 Celery；流水线仅在 Redis/Celery 可用时保留重启不中断语义 |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | `redis://localhost:6379/0`、`/1` | Worker 与 API、Scheduler 必须指向同一 Broker/Backend；HA 走 `redis-router` |
| `OPS_REDIS_URL` | `REDIS_URL` | 空（进程内降级） | 共享租约/状态必需；多副本、Celery 断点接管必须配置。Compose 使用 db 2 |
| `OPS_PIPELINE_LEASE_TTL_SECONDS` | `PIPELINE_LEASE_TTL_SECONDS` | `30` | 流水线运行租约 TTL（秒）；API/Worker/Scheduler 必须一致，过短会频繁误接管 |
| `OPS_PIPELINE_MAX_QUEUED_RUNS` | `PIPELINE_MAX_QUEUED_RUNS` | `20` | 仅本地线程池 API 触发时的排队上限；Celery 队列由 Worker 并发与 Broker 限流控制 |
| `OPS_PIPELINE_MAX_CONCURRENT_RUNS` | `PIPELINE_MAX_CONCURRENT_RUNS` | `4` | 每个进程内线程池的并发运行数（降级/Scheduler 接管时生效） |
| `OPS_SCHEDULER_LEADER_NAME` | `SCHEDULER_LEADER_NAME` | `leader` | 选主租约名，Redis key 为 `aether:scheduler:<name>` |
| `OPS_SCHEDULER_LEADER_TTL_SECONDS` | `SCHEDULER_LEADER_TTL_SECONDS` | `30` | 主库租约 TTL；主失活后最长约 TTL + 备副本轮询间隔完成接管 |
| `OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS` | `SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS` | `10` | 续租周期；实现自动收敛到 `<= TTL/3`，不存在续租晚于过期的配置 |
| `OPS_DB_POOL_SIZE` / `OPS_DB_MAX_OVERFLOW` | 同名 | `10` / `20` | SQLAlchemy 连接池常驻/溢出上限（SQLite 忽略） |
| `OPS_DB_POOL_RECYCLE` / `OPS_DB_POOL_TIMEOUT` / `OPS_DB_STATEMENT_TIMEOUT_MS` | 同名 | `1800` / `30` / `30000` | 连接回收秒数、取连接等待秒数、PostgreSQL 单语句超时毫秒 |
| `OPS_SCHEDULER_HEARTBEAT_FILE` | 直接 `os.getenv` | `/tmp/aether-scheduler-heartbeat` | 存活探针读取；leader 与热备副本都会写，热备仍应显示 healthy |

基础 `docker-compose.yml` 将 DB 池、流水线租约/队列、Scheduler 选主变量透传到对应服务；Scheduler 额外获得 Broker/Result 配置，接管后的流水线重新交给 Celery 而不是在调度容器里占线程。`.env.example` 中 D-34 段落列出完整默认值。

### 17.3 Scheduler 分布式选主

- 每个 `scheduler` 副本启动 `SchedulerLeaderElector`（`namespace=aether:scheduler`，owner=`hostname:pid:随机`）。选主/续租/释放在 `backend/core/leases.py` 的 `LeaseManager` 上使用 Redis `SET NX PX`、Lua 校验 token+owner；`renew()` 返回 false 或本地有效期已到时立即 `_lose()` 清空租约，监控循环在每轮开始和步骤间检查 `is_leader`，失去租约的副本只保留心跳探针并停在热备。
- 只有 leader 执行 `_run_monitor_iteration`（指标采集/规则评估/告警通知）、JIT 回收、超时告警升级、LDAP 同步、过期流水线接管；`broadcast_log_events` 也仅在仍持租约时进行。备副本不进入这些分支，因此不会重复采集或重复告警。
- **故障切换**：主副本被 `docker kill`/进程崩溃/事件循环卡死超过 TTL，Redis key 自动过期；备副本每 `min(OPS_COLLECT_INTERVAL, renew_interval)` 秒尝试 `SET NX`，其中之一获得新 fencing token 后开始工作。无 Redis 或 Redis 运行期失联时，主副本续租失败会立即退出 leader；若 `OPS_REDIS_URL` 已配置则备副本拒绝内存租约（fail closed），不会出现两个自认为 leader 的采集者。启动时 Redis 不可达的副本保持 standby 并在日志报 `[SCHEDULER] ... Redis 选主不可用`；Redis 恢复后需重启该副本让其重新建立共享状态客户端。
- **无 Redis 单进程**：未配置 `OPS_REDIS_URL` 时 `LeaseManager` 使用进程内内存租约并在启动日志给出“选主降级为进程内租约，仅单进程部署安全”的明确告警；本地单测/`start.sh` 行为保持可用。**多副本部署必须配置 `OPS_REDIS_URL`**。
- **探针**：`deploy/schedule_healthcheck.py` 仍检查 PID 1 与心跳文件时效；热备每轮也刷新心跳，所以 Docker 不会因“未当上 leader”重启热备。`SIGTERM` 会取消监控/续租协程并主动释放租约，备副本可立即接管。
- **Syslog 注意**：`OPS_SYSLOG_ENABLED=true` 时接收器按现有逻辑随 scheduler 进程启动；多副本 HA 下应保持默认 `false`，确需启用时只部署一个接收器副本或在上游做单活分流，避免同一日志重复入库。
- 选主自检（Redis db 2）：`docker compose exec redis redis-cli -a "$REDIS_PASSWORD" -n 2 GET aether:scheduler:leader` 应只看到一个 owner；`TTL aether:scheduler:leader` 为正且随续租刷新。`docker kill aether-scheduler-1` 后观察 `scheduler-2` 日志出现 `获得分布式 leader 租约`，TTL + 轮询间隔内完成接管；`docker compose up -d scheduler-1` 后它应显示热备、不抢主。

### 17.4 高可用参考拓扑（`deploy/prod/docker-compose.ha.yml`，含 Redis Sentinel）

该文件是核心平台的可执行 Compose 参考栈（与基础单机 `docker-compose.yml` 分开部署，不替代六套独立子系统的生产渲染脚本）：

| 服务 | 数量 | 说明 / 探针 |
|---|---|---|
| `pg-primary` | 1 | PostgreSQL 16 主库，`wal_level=replica`、`max_wal_senders=10`、`wal_keep_size=256MB`、`hot_standby=on`、`max_connections` 可调；`pg_isready` 探针。入口包装脚本幂等创建复制角色并写入 `pg_hba.conf` 复制规则 |
| `pg-replica` | 1 | 首次启动用 `pg_basebackup -Fp -Xs -P -R` 从主库拉基线，之后持续流复制（只读热备）；探针同时核对 `pg_isready` 与 `pg_is_in_recovery()=t` |
| `redis-master` / `redis-replica` | 1 + 1 | Redis 7，密码认证 + `masterauth`、AOF `everysec`；主从探针 `redis-cli ping`；由 Redis Sentinel 监控与自动提升 |
| `redis-sentinel-1/2/3` | 3 | Sentinel 监听 26379，`quorum=2`，`down-after-milliseconds=5000`，`failover-timeout=60000`，`parallel-syncs=1`，带 `auth-pass`；配置持久化到各自 `/data/sentinel.conf` |
| `redis-router` | 1 | HAProxy TCP 入口：对主从节点做 `AUTH + INFO` 健康检查，只路由 `role:master`；应用 `OPS_REDIS_URL`/Celery Broker/Result 使用 `redis-router:6379`，Sentinel 提升后角色切换自动跟随 |
| `aether-api-1/2` | 2 | 无状态 API 副本，`OPS_RUN_COLLECTOR=false`、`OPS_USE_CELERY=true`；Python 标准库探针 GET `/health/ready`；上传卷共享 |
| `celery-worker-1/2` | 2 | Celery Worker，`--concurrency=${CELERY_WORKER_CONCURRENCY:-4}`；`celery inspect ... ping` 探针；挂载同一上传卷 |
| `scheduler-1/2` | 2 | 均 `OPS_RUN_COLLECTOR=true`，由 Redis 租约选主；`schedule_healthcheck.py` 探针，standby 心跳也保持新鲜 |

所有应用容器共享 `x-ha-app-env`：PostgreSQL 池参数、流水线 TTL/队列、Registry/上传/采集开关、`OPS_SECRET_KEY`/`OPS_DATA_KEY`/`OPS_REDIS_URL`/Broker；Scheduler 额外注入 leader 参数与保留策略。HA 文件只使用占位符，不在仓库保存真实密钥；没有新增 Python 运行时依赖。

### 17.5 部署与验证

```bash
cp .env.example .env.ha
# 编辑 .env.ha：替换所有 replace-with-*；补齐 POSTGRES_REPLICATION_PASSWORD、POSTGRES_PRIMARY_HOST 等
docker compose --env-file .env.ha -f deploy/prod/docker-compose.ha.yml up -d --build
docker compose --env-file .env.ha -f deploy/prod/docker-compose.ha.yml ps
```

1. 查看 `ps`：`aether-api-1/2`、`celery-worker-1/2`、`scheduler-1/2`、`pg-primary/pg-replica`、`redis-master/redis-replica`、三个 Sentinel、`redis-router` 均为 healthy（或至少两个 Sentinel healthy，quorum=2）。
2. 验证数据库复制：在主库 `psql -U $POSTGRES_USER -d $POSTGRES_DB -c "SELECT client_addr,state,sync_state,replay_lag FROM pg_stat_replication;"` 应出现 `pg-replica`；在备库 `SELECT pg_is_in_recovery();` 返回 `t`。
3. 验证 Redis 主从与 Sentinel：`docker compose ... exec redis-master redis-cli -a "$REDIS_PASSWORD" info replication` 应有 `role:master` 且 connected_slaves≥1；`... exec redis-sentinel-1 redis-cli -p 26379 sentinel get-master-addr-by-name aether-master` 应返回当前主库地址；`... exec redis-router redis-cli -a "$REDIS_PASSWORD" info replication` 应返回 `role:master`。
4. 验证选主：`GET aether:scheduler:leader` 只有一个 owner，`scheduler-1/2` 中仅一个日志出现“获得分布式 leader 租约”，另一个出现“本副本处于热备”；通过在 API 触发一条 simulation 流水线并查 `/api/v1/pipelines/runs/{id}` 确认任务由 Celery 执行且步骤日志逐条落库。

### 17.6 故障切换手册

- **API 副本故障**：负载均衡/上游摘除不健康实例即可；另一副本共享 PostgreSQL/Redis/上传卷继续服务。重启 API 后流水线不会因其重启被标记 interrupted（`USE_CELERY + 共享 Redis`）。HTTP 层会话票据/限流/吊销与 Celery 队列共用 Redis db（状态 db 2、Broker db 0、Result db 1），全走 `redis-router`。
- **Scheduler leader 故障**：
  1. `docker kill scheduler-1`（或观察其健康检查失败）；不要同时杀两个副本，否则没有活跃采集者。
  2. 等待 `SCHEDULER_LEADER_TTL_SECONDS + 轮询间隔`（默认约 30–35s）；`scheduler-2` 日志出现获得租约，Redis `aether:scheduler:leader` 的 owner 变更。
  3. 检查告警/指标/审计只出现一份：对同一规则/同一分钟核对 `alert_events`/通知去重键；若原 leader 被恢复，它应停留在热备并持续刷新心跳。
  4. 原 leader 恢复后若 `OPS_REDIS_URL` 的共享客户端已降级，重启该副本以重新加入；不要通过把备副本 `OPS_RUN_COLLECTOR` 改回 false 来掩盖选主问题。
- **Celery Worker 故障**：消息若未被确认或 Worker 中断，Scheduler 在租约 TTL 过期后调用 `recover_expired_pipeline_runs()` 重新派发；确认 `run:{id}` 租约只有一个 owner、已完成步骤在数据库中保持 `succeeded`。若 Broker 长时间不可用，Worker 数减少但 API 仍可读；恢复 Workers 后观察队列排空。**不要手工把 running 改成 succeeded**。
- **Redis 主库故障**：等待 Sentinel（`down-after=5s`、`failover-timeout=60s`，quorum 2）完成 `+switch-master`；`redis-sentinel-*` 日志与 `sentinel get-master-addr-by-name aether-master` 应指向新主；`redis-router` 在健康检查（约 4–6s）后把新主标为 active，旧主降为 replica 后作为备用。人工演练可执行 `docker compose ... exec redis-sentinel-1 redis-cli -p 26379 sentinel failover aether-master`，然后重新执行第 3 步信息核对。期间若有请求失败，API 需重试或由负载均衡重放只读请求；登录会话/票据是临时状态，Redis 故障后用户可能需重新登录。
- **PostgreSQL 主库故障**（参考 Compose 为异步流复制，RPO 为尚未复制到备库的最后事务，可能是 0 到秒级；不能宣称零数据丢失）：
  1. 停止或隔离旧主，避免双写：`docker compose ... stop aether-api-1 aether-api-2 celery-worker-1 celery-worker-2 scheduler-1 scheduler-2`（或摘除入口流量）。
  2. 在备库提升：`docker compose ... exec pg-replica gosu postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT pg_promote();"`，确认 `SELECT pg_is_in_recovery();` 变为 `f`。若备库未追上且数据不可接受，应从备份恢复而不是强推。
  3. 修改 `.env.ha` 的 `POSTGRES_PRIMARY_HOST=pg-replica`（`POSTGRES_UPSTREAM_HOST` 仍为初始化上游 `pg-primary`，不要指向备库自身），重新创建应用容器：`docker compose --env-file .env.ha -f deploy/prod/docker-compose.ha.yml up -d --force-recreate aether-api-1 aether-api-2 celery-worker-1 celery-worker-2 scheduler-1 scheduler-2`。
  4. 旧主恢复后**不得直接接回写入**：按 PostgreSQL 官方流程用 `pg_rewind` 或清空 `ha_pg_primary` 数据卷后以新主为上游重建为备库，核对 `pg_stat_replication` 与 `pg_is_in_recovery()=t`，再把拓扑切回。Compose 命名卷的“删除/重建”与 `pg_rewind` 会清空旧主本地数据，操作前确认已备份/确认切换点。
  5. 备份：HA 下数据库仍必须 `pg_dump`/WAL 归档到独立存储（本参考 Compose 不包含归档到对象存储，RPO/RTO 由外部备份方案补齐）；`ha_uploads` 与数据库须同一维护窗口成对备份。跨主机部署时 Compose 命名卷不共享，需要先把 `/app/data/uploads` 换成企业 RWX/NFS 或对象存储，否则多 API/Worker 读不到彼此产物。
- **Redis 与 PostgreSQL 连接池容量**：每进程最多持有 `OPS_DB_POOL_SIZE + OPS_DB_MAX_OVERFLOW` 个数据库连接。基础容量估算 = `(API 进程数 + Scheduler 实例数 + Celery Worker 实例数 × 每实例 prefork 子进程数) × (POOL_SIZE + MAX_OVERFLOW)`；例如 2 API + 2 Scheduler + 2 Worker × concurrency 4 = 12 个应用进程/子进程，默认 30 上限即 360，应调高 `POSTGRES_MAX_CONNECTIONS` 或降低池/Worker 并发，并为复制、监控、运维保留余量。HA 示例使用 `POSTGRES_MAX_CONNECTIONS=300`；超限时取连接会等待 `OPS_DB_POOL_TIMEOUT` 后报错。生产建议在前面加 PgBouncer 并单独核算池上限；`OPS_DB_STATEMENT_TIMEOUT_MS` 默认 30000 抑制失控查询。

### 17.7 D-34 回归清单

- `tests/test_round3_d34_ha.py`：Celery 任务注册与 JSON 参数、`USE_CELERY` 派发/槽位释放、Broker 失败明确告警并回退线程池、继承租约续租/过期拒绝、REST 触发→QA→Ops 全链路经 Celery 任务运行、共享 Redis 下 API 启动不误伤 running 运行、Scheduler 选主互斥/续租/主失联接管/旧主 fencing、无 Redis 单实例降级告警与“已配置 Redis 不可用 fail closed”、D-34 配置与基础/HA Compose 契约。
- 仍保留 `tests/test_pipeline_async_runs.py`（线程池执行、逐步可见、取消、重启 interrupted、队列上限）与 `tests/test_celery_config.py`、`tests/test_scheduler_healthcheck.py`、`tests/test_deploy_config.py`、`tests/test_config_settings.py` 作为回归基线。

## 18. 四轮收尾运行手册（D-45..D-49）

### 18.1 投产前安全就绪自检

```powershell
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
# 生成 Markdown/JSON 报告；退出码 0=无 fail，1=存在 fail；--strict 下任何 fail/warn/unconfigured 均返回 1
& $PY -m backend.scripts.prod_readiness_check --format markdown
& $PY -m backend.scripts.prod_readiness_check --format json --strict
```

检查覆盖：`OPS_SECRET_KEY`/`OPS_DATA_KEY`/`OPS_ADMIN_PASS`/`OPS_METRICS_TOKEN` 强度与密钥独立性；`OPS_REQUIRE_CHANGE_TICKET`、`OPS_SUPPLY_CHAIN_GATE_REQUIRED`、`OPS_PIPELINE_LIVE_ENABLED`、`OPS_REGISTRY_MODE`、`OPS_CSP_STRICT_STYLE`；KMS/Vault、国密 SM3/SM4、LDAP/AD、Harbor、SIEM Webhook 是否真实配置；数据库连接池；业务审计哈希链；最近 WORM 合规归档侧车。报告不打印密钥/令牌原文；外部组件未接入时显示 `unconfigured`/`warn`，按需补齐真实配置后再复测。`--strict` 用于投产签字门禁，不应在未补齐外部依赖时强行忽略失败项。

### 18.2 Compose/HA 编排验收

```powershell
# 无 Docker/无网络也可执行的离线静态检查
& $PY -m backend.scripts.verify_compose_stack --mode standalone --dry-run
& $PY -m backend.scripts.verify_compose_stack --mode ha --dry-run

# 已启动真实栈后（需要 docker CLI、运行中的容器、Redis/Celery 与 metrics 令牌）
$env:OPS_METRICS_TOKEN = "<真实令牌>"
& $PY -m backend.scripts.verify_compose_stack --mode standalone --gateway http://127.0.0.1 --aam-issuer http://aam.localhost
& $PY -m backend.scripts.verify_compose_stack --mode ha --target aam=https://aam.example.invalid
```

- 静态模式校验 standalone/HA 环境透传、有效默认值、DB/Redis/Celery 拓扑、健康探针、敏感默认凭证与 json-file 日志轮转；不启动 Docker、不发起网络请求。退出码 0=无 FAIL（可含 WARN），1=存在 FAIL，2=仅有不可用/未配置项而无 FAIL。
- 实时模式严格按序：六子系统 `/health` + `/health/ready`（database/redis=ok）→ AAM OIDC 发现/JWKS/PKCE 元数据 → 每子系统 `/metrics` 匿名/错令牌拒绝且有效令牌 200 → Scheduler 分布式选主 Redis 租约 → Celery broker PING 与 worker `celery inspect ping`。HA 参考编排不含六子系统入口时如实 `UNCONFIGURED`，需用 `--target KEY=URL` 接入真实入口。
- 错误排查顺序：先跑 `--dry-run` 修配置，再查容器健康/日志，后看 Redis 租约与 Celery Worker。任何 FAIL/UNCONFIGURED 都不得用伪造令牌、跳过探针或改报告方式掩盖。

### 18.3 旧单体下线与发布回滚

1. 投产入口固定为六子系统；旧单体 `backend/main.py` 启动日志出现 `[DEPRECATION]` 表示仍在使用兼容入口。仅在回滚或本地兼容时显式设置 `OPS_LEGACY_MONOLITH=true`，生产长期运行不应设置。
2. 切换前：确认六子系统健康/ready、AAM 登录/登出与冒烟（70/70，阶段 A 新增 itsm 项另计并披露 SPA）通过、`verify_compose_stack` 无 FAIL、`prod_readiness_check --strict` 的外部依赖缺口已由责任人签字补齐或列明风险。
3. 切换中：摘除旧单体流量，只保留六子系统权威路由；核对变更、发布、审计、PAM、CMDB、SFTP、ITSM、工作流/事件/通知与告警数据写源未分叉。共享 PostgreSQL/Redis/上传卷不可直接清空。
4. 回滚：旧镜像与数据库备份成对恢复；密钥轮换前备份 `OPS_DATA_KEY`/历史密钥配置。回滚旧单体只作为临时兼容，不重新启用已下线的重复采集/调度。

### 18.4 迁移、模型与回归门禁

- 最新迁移版本 **v36**：包含发布 version/digest 绑定、QA active reservation 唯一约束、告警 active event/outbox 幂等约束与 batch claim/host 结果约束；反重力迁移使用独立 v35。旧迁移继续幂等，启动日志出现 `[MIGRATION] applied vN` 才是实际应用。
- 门禁：`pytest tests -q`（含新增拆层 OpenAPI 兼容、Mapped、脚本、KMS/国密测试）、`pytest tests/perf tests/chaos -q`、`ruff check backend tests`、`mypy`（`pyproject.toml` 固定清单，≥25 文件零错误）。
- 拆层后排障：优先从原兼容门面（`service_portal.service`、`dr_bcm.router`、`obs_collab.router`、`itsm_hub.router`、`infra_ops.router`、`finops.service`、`api.apps`、`visual_pipeline_service`、`registry_service`）定位到子模块；避免直接修改生成/兼容门面造成双份逻辑。
- 剩余外部依赖（必须真实接入后复测）：KMS/Vault、国密 SM 后端可选库/HSM、LDAP/AD、Harbor、Trivy/external scanner、SIEM Webhook、Prometheus/K8s 发现与 WORM 外部归档；未配置应保持 `unconfigured`，不能写成已验收。

## 19. 平台自监控、到期告警与保留清理（D-51 / D-56）

### 19.1 Platform self-check（scheduler leader-only）

- `scheduler` 在持有 leader 租约时按 `OPS_PLATFORM_SELFCHECK_INTERVAL_SECONDS`（默认 3600 秒）执行自检；热备副本不执行。每次检查：DB `SELECT 1` 往返、已配置 Redis 的 `PING`、上传数据所在文件系统水位（`OPS_PLATFORM_DISK_WARN_PERCENT` 默认 85，使用率达到即失败）、复用 `verify_audit_chain` 的哈希链核验、注入的 leader 租约状态、以及 `backup_state.json` 的最近成功备份年龄（严格超过 25 小时失败；恰好 25 小时仍通过）。
- 未配置项（无 `OPS_REDIS_URL`、未注入租约状态、尚无备份标记）如实记为 `unconfigured`，不伪造成功；服务不可达、状态损坏/时间戳异常记为 `failed`。快照原子写入上传卷根的 `platform_selfcheck_state.json`（`OPS_UPLOAD_DIR`），与 `backup_state.json` 同卷，供任意 API worker 的 `/metrics` 读取。
- 平台告警复用现有通知分发与 SSRF/allowlist/超时/响应上限。**仅** `enabled=true` 且 `config.platform_alerts` 显式为 JSON `true` 的渠道会收到平台告警；未配置即不发送。连续失败以 `platform_selfcheck:<probe>` 为 dedup key 只触发一次；恢复时仅向触发阶段实际送达成功的渠道发送 `[已恢复]`（若该渠道当前仍启用且 `config.notify_on_resolve` 不为 `false`）；触发阶段无成功送达则不发恢复通知，与 alert-engine 既有契约一致。
- `/metrics` 提供 `aether_platform_selfcheck_up`、`aether_platform_selfcheck_age_seconds`、`aether_audit_chain_ok`、磁盘水位、`aether_backup_age_seconds`、`aether_backup_marker_present`、`aether_scheduler_loop_up` 与连续失败计数。Prometheus 规则覆盖目标 down、自检失败/stale/absent、调度失败、审计链破坏和备份超龄/absent，容器自身使用真实 `/-/ready` healthcheck。规则记录本身不作为投递证据；实际通知由 leader 自检和 `platform_alerts` 渠道发送，并按成功渠道去重、遵循 `notify_on_resolve`。
- 排障：先看 scheduler 日志 `[SELFCHECK]` 与 `platform_selfcheck_state.json` 各 probe 的 `status/detail`；磁盘水位用 `aether_platform_disk_used_percent`，备份年龄用 `aether_backup_age_seconds`，失败处置见 §6.5。修改渠道 `platform_alerts` 后下一次状态变化/新故障周期才重新触发；不要手工改 `last_success_at` 掩盖失败。

### 19.2 Retention 扩展与证据目录占用

- `OPS_INBOX_RECEIPT_RETENTION_DAYS`（默认 90）只删除超过保留期的 `itsm_inbox_read_receipts` 已读标记；`OPS_PAM_GRANT_RETENTION_DAYS`（默认 90）只删除同时满足“已过期（`expires_at` 早于截止点）且状态为 `expired/rejected/revoked`”的 PAM 授权，`active` 与 `pending` 行永不由此任务删除。两项设为 `0` 分别禁用对应策略；负数/非法值回退默认值。
- `obs_incident_timeline` 比照系统日志的条数上限策略，保留最新 `OPS_MAX_LOG_ENTRIES` 行；该值 `<=0` 时跳过，不采用“0 条全删”。
- 已纳链审计行（`entry_hash IS NOT NULL`）继续跳过并记录 `[AUDIT]` 警告；SSH 录像目录与 WORM 合规归档目录不参与任何自动删除，`retention_service` 只读元数据渲染 `aether_dir_bytes{dir="ssh_recordings"|"compliance_archives"}`（字节数、不跟随符号链接）。常规备份/归档/手工清理前后都要核对这两个指标。

### 19.3 证据目录手工清理 runbook（合规证据默认不自动删除）

1. **确认占用与范围**：抓取 `/metrics` 的 `aether_dir_bytes{dir=...}`，并在主机只读核对 `OPS_SSH_RECORDING_DIR`、`OPS_COMPLIANCE_ARCHIVE_DIR` 指向的真实目录。先确认无活跃 SSH 会话正在写入、无归档/下载任务占用；禁止对运行中的服务直接清空数据卷。
2. **保存与审批**：按组织证据保留期、法务保全/审计调查冻结要求确认对象可清理；为新证据与待清理对象各做一次备份并验证成对恢复演练。清理决定、范围、执行人、复核人和证据摘要写入变更/审计记录，WORM 证据未经正式审批不得删除。
3. **SSH 录像手工处理**：仅对确认超出保留要求且已归档校验的会话录像，按会话 ID/文件精确列出（不要用宽泛通配符），移入受控隔离/归档目录并核对大小与摘要，确认归档可读后再删除原文件及空会话目录；数据库中的相关业务记录按对应保留策略处理，勿直接改库或删哈希链。
4. **WORM 合规归档手工处理**：仓库内服务只追加/校验归档，不提供自动删除。仅按正式留存/销毁流程，由存储管理员把不可变归档复制到指定离线 WORM 介质并核验 `manifest.sha256`/摘要，再通过存储层生命周期或备份系统执行到期销毁；不得在原目录改写 zip/manifest，也不得把“移出目录”当作销毁完成。
5. **复核**：重新抓取 `aether_dir_bytes` 确认下降且未误删保留对象；确认 SSH/合规下载与审计链核验仍正常；若为配合清理而暂停过服务，恢复后核对 scheduler 自检、备份标记和最近一次恢复演练结果。

## 20. 阶段 A：六宿主、v38/v39 迁移与工作流/通知运维

### 20.1 拓扑、端口与 AAM 客户端

- 第六独立宿主为 ITSM 服务管理中心：本地 `http://itsm.localhost:8186`，生产 `itsm.<domain>` 回环 `127.0.0.1:8186`，入口 `backend.itsm_hub.main:app`，前端 dist `frontend/dist/itsm`。本地 runner offset=5/端口 8186；Compose 服务键 `itsm-hub`（容器 `aether-itsm-hub`）；生产 render/Caddy/Traefik/Prometheus/CI/.env 全部按六宿主同步。
- OIDC 客户端为 `bank-itsm-service-hub`，密钥 env `ITSM_AAM_CLIENT_SECRET`、回调 `ITSM_AAM_REDIRECT_URI`、前端构建参数 `VITE_ITSM_URL`；Compose 的一次性 `aam-clients-sync` 应输出共 5 个依赖方客户端。生产实施仍应人工登记并移除同步任务。
- **权威写边界**：`itsm-hub` 挂完整 ITSM 写路由以及 `/workflow`、`/domain-events`、`/notifications`、`/master-data`；`release-audit` 的 ITSM 写路由摘除属于本轮计划内迁移，发布审核、QA、WORM 等自身合规路由不变。其他宿主仍只挂 ITSM GET 深链与 `/inbox/{item_id}/read` 个人回执。
- 修改 `deploy/prometheus.yml` 的 targets 后必须**人工重启 Prometheus**（`docker compose restart prometheus` 或生产对应编排），仅在文件里加目标不会热加载；重启后核对六宿主 target 均 UP，且 `/metrics` 仍要求 `OPS_METRICS_TOKEN`。
- 若反重力线的 `frontend/dist/itsm` 尚未合入，`itsm.localhost:8186/` 与 `/static/*` 返回明确的 503 构建提示，这是诚实缺失行为；`/health`、`/health/ready` 与 API 不受影响。交付报告必须披露该 SPA 项延后状态，不能伪造页面通过。

### 20.2 迁移与启动顺序

- 本线独占新迁移 **v38**（工作流/领域事件/通知/主数据共 19 表）与 **v39**（ITSM SLA/问题/已知错误/知识/改进行动共 8 表）；反重力独占 v37。共享升级树必须连续应用 37→38→39；本分支只含 38/39，启动前仍执行 `init_db()`，日志 `[MIGRATION] applied v38` / `applied v39` 表示新表真实创建。步骤幂等、可重试，失败不记版本。
- 启动顺序：先就绪 PostgreSQL/Redis（生产），再启动 AAM 与五个业务宿主；本地 runner 自动按 AAM→dev→audit→infra→obs→itsm 串行初始化并等待六个 `/health/ready`。所有新表默认零业务数据；仅显式 `OPS_SEED_DEMO=true` 才可写入可清理的演示数据，生产拒绝该开关。
- 数据库连接预算（Compose/HA 参考）：六 web×8 + 四 prefork worker×8 + scheduler×8 + 兼容单体×8 + 16 管理连接 = 112，`max_connections=120` 尚余 8；生产禁用单体后可多 8。调整副本或池大小必须重算总和，不能只改 `max_connections` 表面数字。

### 20.3 备份、恢复与回滚

- 夜间成对备份默认停全部 6 web 写者（含 `aether-itsm-hub`）、worker 与 scheduler，确认均停止后才读取 PostgreSQL 并归档持久卷；恢复顺序仍是先停写、先恢复卷、再恢复同批数据库、最后启动验证。Redis 只存临时状态，恢复后重新登录即可；不要把不同时点的数据库/卷拼接。
- v38/v39 只前向追加表，不提供破坏性 down migration。应用回滚到不识别新表的旧镜像前，停齐写者并保留升级前同批备份；需要数据回退时从备份恢复到干净库并验证后端/数据库/卷同批，不能只删表而遗留 outbox、审计或工作流引用。具体 RPO/RTO 设计目标与未实测声明见 [阶段 A 架构说明](STAGE_A_ARCHITECTURE.md)。

### 20.4 工作流、事件与通知排障

- 工作流实例卡住/重复决策：查 `workflow_instances.status/outcome/current_stage`、`workflow_instance_stages.due_at/escalated_at`、`workflow_decisions`、`workflow_events` 与同 correlation_id 的审计；重复决定返回 409 是无副作用保护。到期扫描把 stage/instance 置 `timed_out`、outcome=`unknown`，必须先人工裁决，不能直接改库成 approved 绕过本地 adapter 的证据重验。
- Outbox/死信：`GET /api/v1/domain-events/outbox`、`/dead-letters` 查状态与最后错误；安全瞬时失败按退避重试，耗尽进 dead-letter；`unknown`（如崩溃在外部副作用后）不得盲目重放，人工确认后走受审计的处置/重投。数据库不可用直接失败；不要用手工内存脚本冒充投递。
- 通知中心：先查 `notification_subscriptions/preferences/oncall_agents` 与 `notification_deliveries/attempts/digests`；`last_error=unconfigured` 表示真实 transport 未配置，是显式失败而非成功。DND 跨午夜按用户时区计算，即时消息转摘要/延后；摘要由带 leader lease 的 scheduler 执行，本地六进程 smoke runner 无 scheduler，不把摘要当已在 smoke 中运行。
- 机器凭证：AAM/JWKS/introspection 不可达或响应异常时依赖方返回 503 fail-closed；`aud` 必须是目标宿主 client（ITSM 为 `bank-itsm-service-hub`），scope 不足/令牌过期/撤销返回 401/403。排障只读错误类别，不打印 raw token/secret。
