# 运维与上线手册（v2.6）

## 1. 上线前检查清单

- [ ] 从 `.env.example` 创建 `.env`，替换所有 `replace-with-*`：`OPS_SECRET_KEY`、`OPS_DATA_KEY`、`OPS_ADMIN_PASS`、`POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`OPS_METRICS_TOKEN`。
- [ ] `OPS_DATA_KEY` 独立于 `OPS_SECRET_KEY` 并离线备份。**丢失或更换会导致已加密 SSH/通知凭据不可解密。**
- [ ] 使用 PostgreSQL：`OPS_DATABASE_URL=postgresql+psycopg://user:pass@host/db`（`psycopg[binary]` 已在 requirements 中）。
- [ ] 配置 `OPS_REDIS_URL`。多 Worker/多副本必须使用 Redis；未配置会启动告警并降级内存。
- [ ] 采集循环只在一个进程：Docker 由 `scheduler` 服务负责；本地 `start.sh` 显式 `OPS_RUN_COLLECTOR=true`；API 保持 false。
- [ ] 设置 `OPS_METRICS_TOKEN` 并把同一值注入 Prometheus（Compose 已自动从 `.env` 写入 `/tmp/metrics_token`）。未设置时 `/metrics` 拒绝所有请求。
- [ ] 前端已执行 `npm ci && npm run build`，`frontend/dist` 存在（镜像构建会自动完成）。
- [ ] `OPS_CORS_ORIGINS` 指定真实域名，不使用 `*`。
- [ ] `OPS_DEMO_MODE=false`；非演示模式**必须**设置 `OPS_ADMIN_PASS`，否则全新库启动会被拒绝。
- [ ] 非演示首次启动是**空库**：无资产（含 `control-plane-local`）、渠道、规则、事件、日志、审计样例；监控循环也不会写入合成演示日志。登录后在 CMDB 通过“纳管新服务器”手动添加第一台；本机节点 `auth_type=local` 默认禁止，确需时显式开启 `OPS_ALLOW_LOCAL_EXEC=true` 且需要 admin 角色。
- [ ] `OPS_DEMO_MODE=true` 是“固定演示账号 + 整套演示数据”的总开关，仅用于演示；切勿在生产开启。
- [ ] 非演示模式启动已有库时若检测到演示资产/渠道/规则，只会输出 `[DEMO-DATA]` 统计数据与手动清理提示，**不会自动删除或修改**；系统日志与审计无法可靠识别，不会被自动处理。
- [ ] 已有库启动时会自动处理默认凭据：admin 仍为 `admin123` 则按 `OPS_ADMIN_PASS` 轮换；`sre_ops` 仍为 `ops123456` 则被禁用。人工改过密码的账号不会被触碰；处理幂等，重复启动不重复写审计。
- [ ] `OPS_ALLOW_LOCAL_EXEC` 默认关闭；确需在本机执行时显式设为 `true`，并确认启动日志出现对应 `[SECURITY]` 告警；`local` 资产仅 admin 可创建/修改。
- [ ] 确认 `OPS_SSH_HOST_KEY_POLICY`（默认 `tofu`）与 `OPS_KNOWN_HOSTS_FILE`（默认 `data/known_hosts`）的位置，并将 known_hosts 纳入备份；`strict` 模式需预先导入受信主机指纹。
- [ ] Compose：scheduler 已接收 `OPS_MAX_METRIC_POINTS` / `OPS_MAX_LOG_ENTRIES` / `OPS_AUDIT_RETENTION_DAYS` / `OPS_RETENTION_EVERY_TICKS` / `OPS_DEMO_MODE`，修改 `.env` 后这些值才会生效；`OPS_SSH_HOST_KEY_POLICY` 在 aether-api 与 celery-worker 必须一致。
- [ ] 容器内 known_hosts 默认 `/app/data/known_hosts`，重建即丢失。需持久化时按 `docker-compose.yml` 注释启用挂卷：tofu 可写；strict 预先导入指纹后只读挂载。**宿主机文件不存在时不要启用 bind mount**（会创建目录并导致 SSH 异常）。
- [ ] 知悉终端审计局限：精确来源为会话私有 bash history，操作人可 `unset HISTFILE` / `history -c` / `set +o history` 关闭（按键来源仍会记录这些操作本身）；进程被 SIGKILL 时 `/tmp/aops_ssh_hist_*` 可能残留，可定期清理。
- [ ] 反向代理终止 TLS，透传 `Host`（或设置 `X-Forwarded-Host`）、`X-Forwarded-Proto`、WebSocket `Upgrade`。
- [ ] 静态资源压缩/缓存由应用层负责：`/static/assets/` 下带哈希的产物返回一年 `immutable`，`index.html` 与深链接返回 `no-cache`。反代只需透传 `Accept-Encoding`、`Content-Encoding`、`Vary`，**不要**再改写这些响应头或在反代给入口页加长缓存；可用 `curl -H "Accept-Encoding: gzip" -I https://<域名>/static/assets/<hash>.js` 确认 `content-encoding: gzip` 与 `cache-control: public, max-age=31536000, immutable`。
- [ ] `OPS_FORWARDED_ALLOW_IPS` 仅包含真实代理的 IP/CIDR。**默认 `127.0.0.1`**；直连暴露 API 端口时不要改为 `*` 或宽泛网段，否则客户端可伪造审计日志来源 IP。仅当 API 位于可信反代之后时才设置为该反代地址。
- [ ] 开发模式：Vite 的 `/api`、`/health`、`/metrics` 代理不要开启 `changeOrigin`（保留浏览器 Host），否则 `localhost:5173` 下 refresh/logout 会因同源校验返回 403；`/api` 与 `/ws` 两个代理项都要设置 `ws: true`，否则 `/api/v1/observability/ws/logs` 的 Upgrade 请求会一直挂起。开发服务器 base 为 `/`，从 `http://localhost:5173/` 进入后任意前端路由可直接打开或刷新；生产构建 base 仍为 `/static/`。
- [ ] 启动日志无 `[SECURITY]` 告警；应看到 `[SCHEDULER]` 与 `[STATE]` 说明。

## 2. 启动方式

### 本地（SQLite）
```bash
.venv/Scripts/python.exe -m pip install -r requirements.txt
cd frontend && npm ci && npm run build && cd ..
export OPS_ADMIN_PASS="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')"
export OPS_RUN_COLLECTOR=true
export OPS_METRICS_TOKEN=local-scrape-token
bash start.sh
```

`start.sh` 不再自行检查并退出：它直接启动 uvicorn，账号配置错误由主程序启动校验给出中文错误。非演示全新库缺 `OPS_ADMIN_PASS` 时应用会拒绝启动；已有安全 admin 的库可省略该变量。

### Compose
```bash
cp .env.example .env
# 编辑 .env
docker compose up -d --build
docker compose ps
```
服务：`db`（PostgreSQL，仅内网）、`redis`（密码，不发布端口）、`aether-api`、`celery-worker`、`scheduler`、`prometheus`。
API 镜像以非 root（uid 10001）运行，健康检查调用 `/health/ready`；Worker/Scheduler 在 compose 中关闭 HTTP 健康检查。

## 3. 健康检查

| 端点 | 用途 | 失败表现 |
|---|---|---|
| `GET /health` | 存活 | 进程无响应 |
| `GET /health/ready` | 就绪（DB 连通） | HTTP 503 |
| `GET /metrics` | Prometheus（Bearer / UI access） | 未配置 403；凭据错误 401 |

Kubernetes 示例：
```yaml
livenessProbe:  { httpGet: { path: /health,       port: 8000 } }
readinessProbe: { httpGet: { path: /health/ready, port: 8000 } }
```

## 4. Prometheus 抓取

`deploy/prometheus.yml` 使用：
```yaml
authorization:
  type: Bearer
  credentials_file: /tmp/metrics_token
```
Compose 的 `prometheus-entrypoint.sh` 从 `OPS_METRICS_TOKEN` 写入该文件后启动。若在外部 Prometheus：
- 创建仅 root 可读的 token 文件并在配置中引用；或
- 在受控环境使用 `authorization.credentials`，但不要把真实令牌提交到版本库。

UI 侧（侧栏“指标”或可观测性页按钮）通过带 `Authorization` 的 fetch 在弹窗展示，不再打开新标签。

## 5. 常见故障排查

| 现象 | 排查 |
|---|---|
| 启动被拒绝且提示 OPS_ADMIN_PASS | 非演示全新库（或 admin 仍为默认口令）未配置 `OPS_ADMIN_PASS`；设置强随机口令，或仅演示时显式 `OPS_DEMO_MODE=true` |
| 启动日志出现 `[DEMO-DATA]` | 非演示库中仍存在按名单匹配的演示资产/渠道/规则；系统不会自动清理，请到 CMDB/告警中心手动删除并停用演示渠道 |
| 非演示首次登录后无资产/图表/规则 | 预期行为（空库）；请先手动纳管服务器，再探测生成指标 |
| `sre_ops` 突然无法登录 | 非演示启动检测到演示口令后已禁用该账号；如为真实账号，改密后由管理员重新启用 |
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

## 6. 备份与恢复

- PostgreSQL：每日 `pg_dump` 全量 + WAL 归档；恢复前先停 API/Worker/Scheduler。
- SQLite（仅本地）：停写后复制 `data/ops_center.db`；测试永远使用临时库，不会触碰该文件。
- 审计：定期 `GET /api/v1/audit/export` 导出并归档到只读存储；CSV 时间列为 UTC。
- Redis 仅存临时状态（票据/限流/吊销/refresh），不要求持久备份；恢复后用户重新登录即可。

## 7. 变更与回滚

1. 在测试环境执行后端 `pytest -q`、前端 `npm run type-check && npm test && npm run build`。
2. 表结构变更在 `core/migrations.py` 末尾追加幂等步骤，启动日志出现 `[MIGRATION] applied vN`；发布前备份数据库。
3. 镜像回滚：回退标签；向前兼容的新增列/索引无需回滚数据。
4. 前端回滚：回退镜像内的 `frontend/dist`；旧令牌因 `jti` 要求需重新登录。

## 8. 安全变更说明（升级到 v2.5）

- 所有旧 access token 因缺少 `jti`/`sid` 失效；用户需重新登录。
- 登出会吊销整个登录会话：同一浏览器的其他标签页在下一次请求时也会被登出。
- 升级后首次以非演示模式启动：admin 默认口令会自动轮换为 `OPS_ADMIN_PASS`；使用 `ops123456` 的 `sre_ops` 会被禁用。请先确认 `OPS_ADMIN_PASS` 并检查 `SECURITY_ROTATE_DEFAULT_ADMIN_PASSWORD` / `SECURITY_DISABLE_DEMO_OPERATOR` 审计。
- 非演示模式不再种子化任何业务演示数据；已有演示数据保留并仅打印 `[DEMO-DATA]` 提示。若从演示库切换到生产，请手动清理资产/渠道/规则，并自行评估系统日志与审计样例的合规处理（工具无法可靠识别）。
- 已建立的 Web SSH/日志 WebSocket 现在与会话 `sid` 绑定；登出/禁用/改密/降权会主动断开，审计记录 `SSH_SESSION_REVOKED` / `LOG_STREAM_REVOKED`。同进程立即关闭；多 Worker 最坏约 `OPS_WS_REVALIDATE_SECONDS`（默认 2s）+ 一次 DB/Redis 往返。
- 登录响应不再包含 refresh token；浏览器只保存 HttpOnly Cookie。API 客户端应使用 `POST /auth/refresh`（保留 Cookie）或重新登录。
- `/metrics` 默认关闭；Prometheus 必须配置 Bearer。
- 若从 SQLite 切 PostgreSQL：先备份 SQLite，设置 `OPS_DATABASE_URL`，首次启动自动建表/迁移；`psycopg[binary]` 需可安装。
- 多 Worker 部署必须配置 Redis，并确保仅 scheduler 运行采集循环。

## 9. 批量命令被拒绝/要求确认

- HTTP 400 `命令被安全策略拦截`：命中灾难级规则，任何角色都不能执行；审计可查 `BATCH_BLOCKED`。
- HTTP 409 `需要二次确认`：命中高危规则，确认后在请求体加 `"confirm": true`（Web 界面弹窗确认）。
- 规则位于 `backend/services/command_guard.py`，修改后同步更新 `tests/test_command_guard.py`。该护栏基于正则，不是沙箱；Web SSH 原始字符流不经过该检查。

## 10. 验收冒烟（人工）

1. 登录 → 8 页切换（dashboard/cmdb/observability/alerts/batch/ssh/audit/users）。
2. Web SSH 执行 `uname -a`，审计页应出现 `SSH_COMMAND`。
3. 批量任务下发并等待 `completed`，审计页出现 `BATCH_DISPATCH`/`BATCH_EXECUTE_DONE`。
4. 侧栏“指标”弹窗能显示 `/metrics` 内容（需配置 Token）。
5. 退出后旧 access 再调用 `/auth/me` 返回 401，刷新页面仍停留登录页。
6. 未登录直接访问 `/observability?asset_id=3`，登录后应回到该深链接并选中资产 3。

## 11. 配置 rsyslog 转发（Syslog 接收器）

AETHER-OPS 的 syslog 接收器运行在 `scheduler` 进程（本地单进程模式由 `OPS_RUN_COLLECTOR=true` 的 API 进程运行），默认关闭。

### 11.1 启用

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

### 11.2 rsyslog 客户端配置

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

### 11.3 关联主机与筛选

- 接收器按**来源 IP**匹配 `server_assets.ip`：匹配成功时 `asset_id`/`hostname` 使用资产记录；匹配不到时使用报文里的 hostname、`asset_id` 留空（可观测性页面的主机下拉会从已加载日志中补充这些主机名）。
- 日志页支持按主机、服务（TAG/APP-NAME）、级别（INFO/WARN/ERROR/CRITICAL）与关键字筛选。
- 单条报文超过 8KB 会被截断；单来源超过 `OPS_SYSLOG_RATE_LIMIT_PER_SOURCE` 条/秒会被丢弃（计数见进程停止日志）；TCP 连接超过 `OPS_SYSLOG_MAX_TCP_CONNECTIONS` 会被立即关闭。

### 11.4 实时推送与保留

- 配置了 Redis（`OPS_REDIS_URL`）时，scheduler 把日志发布到 `aether:logs:live`，各 API 进程订阅后推送到本进程的 WebSocket 客户端；未配置 Redis 时单进程模式仍实时，多进程部署只能看到已入库的历史日志（启动日志会告警）。
- 日志条数受 `OPS_MAX_LOG_ENTRIES` 约束：每批写入后都会修剪超出部分，`scheduler` 的周期性 `retention_service` 仍会继续执行。
