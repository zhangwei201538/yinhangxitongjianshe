# AETHER-OPS 架构设计文档

> 版本 2.6 ｜ 面向开发者、SRE、安全评审

## 1. 目标与范围

| 能力 | 主要模块 | 说明 |
|---|---|---|
| CMDB | `api/cmdb.py` | 资产台账、分组/标签、健康探测、分页排序 |
| 可观测性 | `api/observability.py`, `services/monitor_service.py`, `log_service.py` | 指标采集、历史曲线、日志流、Prometheus 导出 |
| 告警 | `api/alerts.py`, `services/alert_service.py` | 规则、降噪、静默、多渠道通知、事件生命周期 |
| 批量运维 | `api/batch.py`, `services/batch_service.py`, `tasks/` | 并发下发，Celery 或线程池执行 |
| Web SSH + 审计 | `api/ssh.py`, `services/ssh_service.py`, `api/audit.py` | xterm.js 真终端（本机 PTY / Paramiko / 模拟），全量指令审计 |
| 认证与账号 | `api/auth.py`, `api/users.py`, `core/security.py`, `core/token_service.py` | 短期 access + 旋转 refresh、RBAC、吊销、用户生命周期 |

## 2. 逻辑架构

```mermaid
flowchart LR
  subgraph Client["浏览器"]
    SPA["Vue 3 + TS SPA<br/>Vite build /static"]
  end
  subgraph Edge["FastAPI API 进程（无状态，可多副本）"]
    R["REST / WebSocket"]
    SEC["Auth + RBAC + CSP/HSTS"]
    SVC["业务 Services"]
  end
  subgraph Workers["异步与调度"]
    SCH["scheduler 进程<br/>唯一采集/告警循环"]
    CEL["Celery Worker<br/>批量任务（可选）"]
    TP["ThreadPool 回退"]
  end
  subgraph Infra
    PG[("PostgreSQL / SQLite")]
    RD[("Redis：票据/限流/吊销/refresh")]
    PROM["Prometheus（Bearer）"]
  end
  HOST["被管主机 / 本机 PTY"]

  SPA -->|"REST + WS ticket"| R
  R --> SEC --> SVC
  SVC --> PG
  SVC --> RD
  SCH --> PG
  SCH -->|"采集/告警/日志"| SVC
  SVC -->|"dispatch"| RD --> CEL
  SVC -->|"Redis 不可用"| TP
  CEL --> HOST
  TP --> HOST
  SVC -->|"Paramiko / PTY"| HOST
  PROM -->|"GET /metrics + Bearer"| R
```

分层：`api`（协议与鉴权）→ `services`（业务）→ `models`（持久化）；`core` 提供配置、数据库、安全、共享状态、令牌与迁移；`schemas` 负责入参/出参校验。前端只通过 `/api/v1` 与 `/ws` 通信。

## 3. 前端工程

- **构建**：Vite 7 + Vue 3.5（`<script setup>` + TypeScript strict）+ Tailwind 3（PostCSS 构建期编译）+ Vue Router 4 + Pinia 3。依赖锁定在 `frontend/package.json` / `package-lock.json`，无任何 CDN 引用。
- **产物托管**：`npm run build` 输出 `frontend/dist`；FastAPI 将 `/static` 映射到该目录，`/` 返回 `index.html`，并对非 `/api`、`/ws`、`/metrics`、`/health`、`/docs`、`/static` 的 GET 路径做 History 模式回退，支持刷新与深链接（如 `/observability?asset_id=3`）。静态资源由应用层 gzip（level 6，≥1KB）压缩；`/static/assets/` 下的内容哈希产物返回一年 `immutable` 缓存，`index.html` 与非哈希文件返回 `no-cache`，发版后入口立即刷新。
- **路由与权限**：路由 `meta.minRole` 由全局守卫校验；viewer 不显示/不能进入 SSH、用户管理页。刷新页面时地址栏保持，前进/后退有效。
- **状态**：`auth` 保存内存中的 access token 与用户；`ui` 管理可堆叠 Toast 与 Promise 化确认框；`system` 缓存全局 KPI 并由布局层 5 秒轮询；`cmdb` 缓存全量资产供跨页选择。
- **图表**：ECharts 5 在 `charts/echarts.ts` 集中按需注册（line/bar/heatmap/graph + grid/tooltip/legend/连续 visualMap + Canvas 渲染器），不再引入完整 `echarts` 入口；统一 `animation: false` 避免轮询全量动画；`ChartPanel` 用 `ResizeObserver` + 200ms 防抖 resize；拓扑/热力图 tooltip 的所有字段经 `escapeHtml` 转义（含 `=`，防止未加引号的属性注入）。
- **启动与预取**：`main.ts` 并行等待 `/auth/config` 与刷新引导后再挂载（首屏只付一个网络往返）；未登录停留登录页时，在空闲时机（`requestIdleCallback` timeout 2s，不支持则 `setTimeout`；`navigator.connection.saveData` 为真时跳过）预取 `AppLayout` / `DashboardView` 分包及其静态依赖（含图表分包），登录后跳转不再等待下载。
- **Web SSH**：xterm.js + addon-fit；输入与 resize 使用带类型 WS 帧 `{"type":"input","data":...}` / `{"type":"resize","cols":...,"rows":...}`；ANSI 原样保留，Tab/Ctrl/方向键由终端处理。
- **轮询健壮性**：`usePolling` 仅在上一请求结束后调度下一次，页面隐藏时暂停，恢复可见立即执行；列表请求用递增 token 丢弃过期响应；批量任务详情采用 1.5 倍指数退避（500ms→5s），总上限 5 分钟，离页清理。
- **可访问性**：所有弹窗使用统一 `BaseModal`（`role=dialog`、`aria-modal`、标题关联、焦点陷阱、Esc 关闭、关闭后焦点还原、弹窗栈）；为消除空闲时逐帧样式重算（实测每个无限循环动画都会让主线程每帧重算），网格背景、告警光晕、状态圆环改为静态外观，不再有无限循环动画；其余过渡遵循 `prefers-reduced-motion`；表格/图表提供 loading 骨架。
- **时区**：后端存储/传输使用 naive UTC ISO；前端 `fmtTime` 补 `Z` 后转为浏览器本地时区，表头标注 IANA 时区名，页头时钟同样标注。CSV 导出仍为 UTC 并在按钮提示中说明。

## 4. 数据模型

```mermaid
erDiagram
  USER ||--o{ AUDIT_LOG : "操作留痕(username)"
  SERVER_ASSET ||--o{ METRIC_SNAPSHOT : has
  SERVER_ASSET ||--o{ SYSTEM_LOG : emits
  SERVER_ASSET ||--o{ ALERT_EVENT : triggers
  ALERT_RULE ||--o{ ALERT_EVENT : produces
  ALERT_RULE }o--o{ NOTIFICATION_CHANNEL : "channel_ids(JSON)"
  BATCH_JOB ||--o{ BATCH_JOB_RESULT : contains
  SERVER_ASSET ||--o{ BATCH_JOB_RESULT : target
```

共 10 张表（`backend/models/models.py`）。外键使用 `CASCADE`（指标、批量结果）或 `SET NULL`（日志、告警事件）。时间列统一存 naive UTC；JSON 字段以 `Text` 存储，迁移与 DDL 均可在 SQLite/PostgreSQL 上编译（测试覆盖 PostgreSQL 方言建表检查）。

**中性默认值**：`ServerAsset` 的 `group_name` 默认 `未分组`，`region`/`os_info` 默认空字符串，`cpu_cores`/`memory_gb`/`disk_gb` 默认 0；`User` 的 `full_name`/`email` 默认空字符串。未填写的硬件信息在前端显示为 “—”，不再携带演示语义。**已有数据不做迁移、不改写**：该变更仅影响之后新插入的行（数据库列级默认值未修改，历史行保持原值）。password/key 资产 SSH 采集成功时，仅在对应字段为空/0 的情况下回填 `os_info`（`/etc/os-release` 的 `PRETTY_NAME` + `uname -m`）、`cpu_cores`（nproc）、`memory_gb`（MemTotal）、`disk_gb`（根分区总量），不覆盖人工填写的值。演示模式的资产种子数据显式传入原有分组/地域/操作系统/硬件数值，展示效果不变。

## 5. 关键流程

### 5.1 指标采集与告警
1. 仅 `OPS_RUN_COLLECTOR=true` 的进程运行 `background_monitor_loop`。Compose 中为独立 `scheduler`；本地单进程由 `start.sh` 开启；API 默认关闭，避免多 Worker 重复采集/告警。
2. 本机资产用 psutil 真实采样，Paramiko 资产做 TCP 探活，模拟资产生成漂移值；写入 `MetricSnapshot` 并更新 `ServerAsset`。每一轮的 session 生命周期、采集、演示日志入库与保留清理都在工作者线程（`asyncio.to_thread`）中执行，演示日志的 WebSocket 广播回到事件循环；`password`/`key` 资产的 TCP 探活以最多 16 个并发执行，单进程模式下几台主机不可达也不会冻结 HTTP/WS 事件循环。
   - **远程真实指标采集**（`OPS_REMOTE_METRICS_ENABLED`，默认开）：端口可达的 password/key 资产在同一个有上限线程池（`OPS_REMOTE_METRICS_CONCURRENCY`，默认 16）里经 `services/remote_metrics.py` 做 SSH 采集——连接一律走 `ssh_hostkeys.create_ssh_client`（tofu/strict 策略不变，主机密钥不匹配写 `SSH_HOST_KEY_MISMATCH` 审计并拒绝），一次 `exec_command` 执行写死的只读 POSIX sh 脚本读取 /proc/stat、/proc/meminfo、df -P /、/proc/loadavg、/proc/net/dev、/proc/diskstats、nproc，绝不拼接用户输入。CPU/网络/磁盘 IO 为速率，按 asset_id 模块级缓存上一次原始计数器做差；首次采样或计数器回绕时这些项为 None（保持旧值，不写 0 或负数）。工作线程只接收资产快照（纯 dict），不持有 DB session，结果回到主 session 统一写库；单机超时 `OPS_REMOTE_METRICS_TIMEOUT`（默认 8s），超时/认证失败/解析失败的资产状态置 `unknown` 并保留上一次指标，同一资产 10 分钟内最多记一条失败日志（不含密码/私钥）。CMDB 手动探测端点走同一采集逻辑（单资产阻塞）。
   - **unknown 状态语义**：表示“端口可达但远程采集失败”，前端 CMDB/拓扑图/大屏有独立样式与文案（紫色“未知（采集失败）”）；告警引擎对 unknown 资产跳过 cpu/mem/disk/load 规则评估（既不触发也不自动恢复，避免用旧值误报/误恢复），`offline` 规则不受影响；`/dashboard/overview` 的 KPI 新增 `unknown_nodes` 计数。
3. `evaluate_alert_rules` 支持阈值、静默、降噪窗口与多渠道分发；条件恢复时自动将 firing/acknowledged 事件置为 resolved。规则创建/更新对 `metric`/`operator`/`severity` 做枚举校验，更新接口拒绝任何显式 `null`（不修改的字段应省略）；单条规则异常会被回滚、记录带 rule id/name 的 ERROR 日志，并在 `/alerts/evaluate` 的 `skipped_rules` 中报告，不影响其他规则。
4. 通知分发仅在 HTTP 2xx（钉钉/企微 JSON `errcode=0`）时记为成功；非演示模式不再对占位/未配置渠道模拟成功；钉钉渠道配置 `secret` 时按官方算法自动加 `timestamp`/`sign`。演示模式的模拟成功仅由 `OPS_DEMO_MODE` 开启。
5. 恢复通知：事件自动恢复（或通过 `POST /alerts/events/{id}/resolve` 手动关闭）时，若规则 `notify_on_resolve=true`（默认）且该事件触发阶段 `dispatch_status` 中至少有一个渠道成功（含 `(OK)`），则复用 `dispatch_notification` 向规则绑定的**当前启用**渠道发送 `[已恢复] {rule_name} - {hostname}`，正文含指标、当前值、阈值、触发/恢复时间（UTC）、中文持续时长与关闭方式（手动关闭注明操作人）；发送结果以“恢复通知: 渠道(OK/FAIL)”追加到 `dispatch_status`，不覆盖触发阶段原文。发送异常只记日志，不影响事件变为 `resolved`。发送为同步调用，沿用触发通知的 5s 超时。
6. Syslog 接入（`OPS_SYSLOG_ENABLED`，默认关）：scheduler 进程（本地单进程由 `OPS_RUN_COLLECTOR=true` 的 API 进程）同时监听 UDP 与 TCP（换行分帧）`OPS_SYSLOG_BIND:OPS_SYSLOG_PORT`（默认 `0.0.0.0:5140`，非 root 容器不能用 514）。解析 RFC3164/RFC5424；`PRI%8` 的 severity 0-2→CRITICAL、3→ERROR、4→WARN、其余→INFO；解析失败整行作为 message 保存。来源白名单默认只允许已纳管资产的 IP，配置 `OPS_SYSLOG_ALLOWED_CIDRS` 后按 CIDR 放行；单条报文截断到 8KB，单来源令牌桶限速（默认 200 条/秒），TCP 并发连接上限（默认 64），所有丢弃计数。解析与写库分离：接收只入内存队列，每 1 秒或攒够 500 条由工作线程批量写 `SystemLog`（自建短会话）并按 `OPS_MAX_LOG_ENTRIES` 修剪；随后广播。scheduler 与 API 不同进程：配置 Redis 时写入 `aether:logs:live` pub/sub，API 进程订阅后转发给本地 WebSocket 客户端；未配置 Redis 时不需要跨进程（本地单进程直接本进程广播），多进程部署只能看到已入库的历史日志（启动日志会明确告警）。
5. `/metrics` 在请求时直接读取数据库当前资产值渲染 Prometheus 文本，因此不依赖采集进程的本地内存，多个 API Worker 输出一致。

### 5.2 认证、刷新与吊销
1. `POST /auth/login` 校验口令与登录限流，生成会话 `sid`，签发 30 分钟 access token（含 `typ=access`、`pv`、`jti`、`sid`）和 7 天不透明 refresh token；refresh 原始值仅写入 `HttpOnly; SameSite=Strict; Path=/api/v1/auth` Cookie，服务端只保存其 SHA-256 哈希与 `sid`。
2. `POST /auth/refresh` 从 Cookie 读取、**原子删除后**签发新 refresh（轮换），旧 refresh 立即失效；校验用户仍启用且 `pv` 未变化。刷新令牌不出现在响应体、URL 或 localStorage。
3. `POST /auth/logout` 删除 refresh 记录、把 access `jti` 写入吊销集合，并吊销整个登录会话 `sid`（同一 Cookie 派生出的所有标签页/刷新令牌共享 `sid`），随后清除 Cookie。登出后其他标签页的下一次请求立即 401；其 refresh 也已失效。
4. 多标签页并发 401 时，前端用 Web Locks（无该 API 时退回 localStorage 互斥）把刷新串行化；服务端对已消费/重放的 refresh 只返回 401、**不删除 Cookie**，避免失败响应清掉另一标签页刚轮换的新 Cookie。
5. CSRF：写操作只接受 `Authorization` 头（浏览器不会自动附带），因此不受 CSRF 影响；仅 refresh/logout 使用 Cookie，依赖 SameSite=Strict，并额外校验 `Origin` 与 `Host`/`X-Forwarded-Host` 一致。
6. 改密/重置密码改变 `pv`，使旧 access 与 refresh 同时失效；降权/禁用从数据库即时生效。

### 5.3 账号启动加固（非演示默认）
`bootstrap_account_security` 在每次启动时执行且幂等：
- 非演示：不创建 `sre_ops`；admin 不存在时必须显式 `OPS_ADMIN_PASS`，缺失则抛错中止启动；admin 若仍验证通过 `admin123`，用 `OPS_ADMIN_PASS` 轮换（配置口令与默认相同则只告警不落审计）；`sre_ops` 若仍验证通过 `ops123456` 则禁用。两者密码已人工修改则绝不触碰。
- 演示（`OPS_DEMO_MODE=true`）：空库按旧行为创建 admin（口令取 `OPS_ADMIN_PASS`，缺省 `admin123`）与 `sre_ops/ops123456`，启动告警明确“切勿用于生产”。
- 轮换/禁用写 `SECURITY_ROTATE_DEFAULT_ADMIN_PASSWORD` / `SECURITY_DISABLE_DEMO_OPERATOR` 审计；重复启动不重复写审计。
- **业务数据种子**：`seed_initial_data` 在非演示模式立即返回（不因表为空补种）；已有演示资产/渠道/规则按精确名单统计并告警，绝不删除/修改，日志与审计不做识别。演示模式保持原有 10 资产+快照、4 渠道、5 规则、3 事件、8 日志、4 审计样例。
- **合成日志流**：监控循环中的样例实时日志仅在演示模式写入；非演示零资产采集只执行真实探测/告警评估，不产生虚构日志。

### 5.4 WebSocket 会话生命周期
- WS ticket 携带 access token 的 `sid`；握手时校验会话未吊销、用户启用、`pv` 一致，并记录 `sid`、`pv`、`epoch`、所需角色与 local 资产属性。
- 在线连接由进程内注册表按 `sid` / `username` 索引。登出、禁用、改密、降权会：写共享吊销/安全纪元 → 立即唤醒本进程连接 → 由连接自己的接收任务取消等待，发送 `{"type":"ws_control","event":"session_revoked",...}` 控制帧后以 `4410` 关闭。
- 每条客户端消息处理前做 O(1) 检查（共享 store 的 sid 吊销 + 用户安全纪元），不查数据库；后台任务每 `OPS_WS_REVALIDATE_SECONDS`（默认 2s）做一次完整 DB 复核（启用状态、`pv`、角色、local 的 admin/全局开关），覆盖带外数据库变更。
- 同进程关闭为毫秒级；多 Worker 下连接所在进程通过共享状态在约 2s（加上一次 DB 查询与 Redis 往返）内关闭。未配置 Redis 的多 Worker 不受支持（启动告警）。
- 握手阶段拒绝（无效/过期票据 `4401`，角色不足或本机 PTY 禁用/非 admin `4403`）必须先 `accept()` 再 `close(code, reason)`；否则 uvicorn 对未 accept 的握手直接返回 HTTP 403，浏览器只看到 onerror/1006，收不到业务关闭码。身份已知的 `4403` 拒绝写 `SSH_SESSION_DENIED` 失败审计（区分“角色不足”与“本机 PTY 未启用/仅 admin 可用”）；未知票据不写库，仅 `logger.warning` 记录 path 与 client_ip。
- 关闭审计：SSH 写 `SSH_SESSION_REVOKED`，日志流写 `LOG_STREAM_REVOKED`。前端对 `4410` 显示“会话已失效（已在别处登出或权限变更）”，且不对 4410/4401/4403 自动重连。

### 5.5 共享状态
`core/state_store.py` 提供统一接口：
- 配置 `OPS_REDIS_URL` 时使用 Redis（`SET NX EX`、sorted-set 滑动窗口、DELETE 原子消费）；WS 票据防重放、登录限流、access 吊销、refresh 记录跨 Worker 共享。
- 未配置或连接失败时降级进程内内存，并在启动输出 `[SECURITY]` 告警；仅适用于单进程。

### 5.6 批量任务
`POST /batch/jobs` → RBAC/本机限制 → 命令安全评估 → 队列上限检查（异步池的排队+运行任务达到 `OPS_BATCH_MAX_QUEUED_JOBS` 时返回 503 并写 `BATCH_REJECTED` 审计，不创建 Job）→ 写 Job + 审计 → Celery 或线程池执行。线程池拆分为两个独立池：任务池（`OPS_BATCH_MAX_CONCURRENT_JOBS`，默认 4）只运行 `execute_batch_job_sync`；主机池（`OPS_BATCH_MAX_CONCURRENT_HOSTS`，默认 16）只运行单机执行，慢主机不会占满任务池。任务执行采用短会话：读取 Job/资产快照、置 `running` 并提交后立即归还数据库连接，等待主机期间不持有连接；全部结束后再用新会话写 `BatchJobResult`、终态计数与审计。单台主机异常记为 `failed` 结果（`stderr` 写异常摘要）并继续其余主机；任务级异常兜底把 Job 置为 `failed` 并写 `BATCH_EXECUTE_FAILED` 审计。状态集合固定为 `pending / running / completed / partial_failed / failed`；前端持续轮询至终态。每主机有独立执行超时（本机子进程 20s、SSH `exec_command` 20s），`scheduler` 每轮采集后还会执行 `reap_stale_batch_jobs`（`OPS_BATCH_JOB_TIMEOUT_SECONDS`，默认 600s，0 关闭），将超时的 `pending`/`running` 任务自动回收为 `failed` 并写 `BATCH_JOB_TIMEOUT` 审计。

### 5.7 Web SSH
`/ws/ssh/{asset_id}?ticket=`：一次性票据（`jti` 原子消费）→ 数据库复核角色 → 审计 OPEN → 按 `auth_type` 分派：
- `local`：POSIX 本机 PTY（`pty.openpty` + `TIOCSWINSZ`），仅 admin 且 `OPS_ALLOW_LOCAL_EXEC=true`；Windows 无 POSIX PTY 时退回模拟会话。子 shell 环境由 `build_pty_env` 剔除 `OPS_`/`CELERY_`/`POSTGRES_`/`REDIS_` 前缀、名称含 SECRET/PASSWORD/PASSWD/PWD/TOKEN/KEY/CREDENTIAL 的变量，以及值形如 `scheme://user:password@host` 的 URL（覆盖 DATABASE_URL/代理 URL），保留 PATH/HOME/LANG；`Popen` 使用 `start_new_session=True`。会话收尾在专用工作线程异步执行（`asyncio.to_thread`，不 await，避免阻塞事件循环；默认执行器在进程退出时会被 join）：停止并 join history 读取线程 → 进程组 SIGTERM→SIGKILL 并 `wait()` → 关闭 slave/master fd → `read_new(final=True)` 补记最后完整条目 → 删除临时历史文件；任一步失败只记日志。命令审计同时记录两个来源：按键流（跟踪光标，退格/Delete/方向键/Home/End/Ctrl-U/K 等确定性编辑不加标记；无法从字节流确定时标 history/completion/paste/edit/untracked，只有无标记才是 `exact`）与 `HISTFILE` 私有临时文件经 `PROMPT_COMMAND='history -a'` 产生的 bash history（`#epoch` 分隔多行；读取器只在后续 `#epoch` 出现后提交上一块，尾部条目在进程终止后 final 刷新，避免把一条多行命令拆成多条审计），两者各自标注来源、不做去重。已知局限：操作人可在 shell 内 `unset HISTFILE`、`history -c` 或 `set +o history` 关闭 history 来源（按键来源会记录这些操作本身）；进程被 SIGKILL 时临时历史文件可能残留。
- `password` / `key`：Paramiko `invoke_shell(term=xterm-256color)`，resize 调用 `resize_pty`；连接显式 `allow_agent=False, look_for_keys=False`，只使用资产上配置的密码或私钥（password 型资产不会尝试 SSH agent 或 `~/.ssh/id_*`；需要密钥认证请把资产配成 `key`）。主机密钥按 `OPS_SSH_HOST_KEY_POLICY` 校验：`tofu`（默认）首次信任并将 `host`/`[host]:port` 条目追加到 `OPS_KNOWN_HOSTS_FILE`，后续同主机密钥变化由 `BadHostKeyException` 拒绝；`strict` 仅接受 known_hosts 已有主机（`RejectPolicy`）。首次信任写 `SSH_HOST_KEY_LEARNED`，不匹配写 `SSH_HOST_KEY_MISMATCH`（含期望/实际 SHA256 指纹）；Web SSH 归属操作人，批量执行归属 `job.operator`（无值时回退 `system`）。
- `simulated`：内置诊断 shell，resize 被安全忽略。
- 回车触发逐条命令审计；审计 DB 写入通过 `asyncio.to_thread` 离开事件循环线程，同一会话内按键事件按顺序落库。关闭时审计 CLOSE。后端同时兼容旧的纯文本帧。

### 5.8 列表分页/排序
`/audit/logs`、`/cmdb/assets`、`/alerts/events` 在未传 `page`/`page_size` 时保持原有扁平列表；传入后返回 `{items, page, page_size, total}`。排序字段使用白名单映射，未知字段回退默认，杜绝注入。审计 CSV 导出忽略分页参数并流式输出当前筛选的全部记录。

## 6. 安全设计

### 6.1 认证与 RBAC
- 自实现 HS256 JWT；口令 PBKDF2-SHA256（100k 次、随机盐）。
- 角色 `viewer < operator < admin`，以数据库为准。REST 越权 403；WS 越权 close 4403。
- 登录限流：同 `IP|用户名` 在窗口内失败达到阈值返回 429；状态存于共享 store。
- 旧版无 `jti` 的 access token 升级后一律拒绝，用户需重新登录。

### 6.2 传输与响应头
- CSP：SPA `default-src 'self'`、`script-src 'self'`、`connect-src 'self' + 同源 ws/wss`、`frame-ancestors 'none'`；Swagger/ReDoc 路由单独允许 jsDelivr。
- HSTS 仅在请求为 HTTPS（含 `X-Forwarded-Proto: https`）时下发；另有 `nosniff`、`DENY`、`Referrer-Policy`。
- CORS 默认 `*` 仅为本地便利；生产必须设置 `OPS_CORS_ORIGINS`。

### 6.3 凭据加密
`EncryptedText` 使用 Fernet 透明加密 `ssh_password`、`ssh_key`、通知渠道配置，前缀 `enc:v1:`；启动时幂等迁移历史明文。密钥来自 `OPS_DATA_KEY`，缺省由 `OPS_SECRET_KEY` 派生；更换密钥会导致旧密文不可解密。

### 6.4 审计与保留
认证、用户管理、CMDB、告警、批量、SSH（逐条命令）写入 `audit_logs`；CSV 导出防公式注入。保留策略见 §8.1。

## 7. 部署拓扑

| 模式 | 组件 | 适用 |
|---|---|---|
| 单机 | uvicorn（`OPS_RUN_COLLECTOR=true`）+ SQLite + 线程池 | 开发/演示 |
| Compose | API + Worker + Scheduler + PostgreSQL + Redis + Prometheus | 测试/小规模生产 |
| 生产 | 多副本无状态 API + Redis + PostgreSQL + 独立 Scheduler + 反代 TLS | 按 §6 设置密钥、CORS、Metrics Token |

Compose 中 Redis 不发布宿主机端口且强制密码；API/Worker 共享 PostgreSQL URL、`OPS_SECRET_KEY`、`OPS_DATA_KEY`；Scheduler 是唯一采集者；Prometheus 从 `OPS_METRICS_TOKEN` 生成 `/tmp/metrics_token` 后抓取。镜像多阶段构建、非 root（uid 10001）、`HEALTHCHECK` 探 `/health/ready`。

## 8. 可观测性自身
- `/health` 存活；`/health/ready` 校验数据库，失败 503。
- `/metrics`：默认关闭；配置 `OPS_METRICS_TOKEN` 后接受 Prometheus Bearer 或已登录用户 access token。
- 前端不再通过新标签打开 `/metrics`，改为弹窗内带 `Authorization` 拉取。

### 8.1 数据保留
`scheduler` 每 `OPS_RETENTION_EVERY_TICKS` 个采集周期执行：每主机指标保留 `OPS_MAX_METRIC_POINTS`，日志保留 `OPS_MAX_LOG_ENTRIES`，审计删除早于 `OPS_AUDIT_RETENTION_DAYS` 的记录（0 表示不删）。

### 8.2 Schema 迁移
`create_all` 只建缺失表；`core/migrations.py` 记录已应用版本，按序执行幂等步骤（失败不记录、下次重试）。新增列/索引用 `add_column_if_missing` / `CREATE INDEX IF NOT EXISTS`，须同时兼容 SQLite 与 PostgreSQL 并补测试。

## 9. 配置项

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `OPS_DATABASE_URL` | SQLite 文件 | 生产用 `postgresql+psycopg://...` |
| `OPS_SECRET_KEY` | 内置默认 | **必须修改** |
| `OPS_DATA_KEY` | 空 | 字段加密密钥；空则派生自 SECRET_KEY |
| `OPS_ACCESS_TOKEN_MINUTES` | 30 | access token 有效期 |
| `OPS_ACCESS_TOKEN_SECONDS` | 0 | 测试/应急覆盖；>0 时以秒计，0 使用分钟配置 |
| `OPS_REFRESH_TOKEN_DAYS` | 7 | refresh Cookie 有效期 |
| `OPS_TOKEN_EXPIRE_MINUTES` | 720 | 旧版默认 TTL（兼容保留） |
| `OPS_REDIS_URL` | 空 | 共享状态；**多 Worker 必填** |
| `OPS_RUN_COLLECTOR` | false | 当前进程是否运行采集/告警循环 |
| `OPS_METRICS_TOKEN` | 空 | Prometheus 抓取令牌；空则 /metrics 全拒绝 |
| `OPS_SSH_HOST_KEY_POLICY` | tofu | SSH 主机密钥策略：tofu 首次信任并持久化；strict 仅接受 known_hosts 已有主机；非法值回退 tofu 并告警。aether-api（Web SSH）与 celery-worker（批量 SSH）必须一致 |
| `OPS_KNOWN_HOSTS_FILE` | `data/known_hosts` | known_hosts 文件路径（非 22 端口使用 `[host]:port`）；建议纳入备份。容器内默认 `/app/data/known_hosts`，不挂卷则容器重建后丢失 |
| `OPS_ADMIN_USER` | admin | 管理员用户名（非演示全新库也必须显式提供口令） |
| `OPS_ADMIN_PASS` | 空 | 非演示模式必填；演示模式缺省 admin123 |
| `OPS_DEMO_MODE` | false | 演示模式：固定账号/口令与快速填充；**切勿用于生产** |
| `OPS_WS_TICKET_SECONDS` | 30 | WS 一次性票据 TTL |
| `OPS_WS_REVALIDATE_SECONDS` | 2 | WS 完整 DB 复核周期（跨 Worker 关闭上界） |
| `OPS_ALLOW_LOCAL_EXEC` | false | 本机 PTY/批量执行总开关；默认关闭，启用后仅 admin 并输出 `[SECURITY]` 告警 |
| `OPS_CORS_ORIGINS` | `*` | 逗号分隔来源 |
| `OPS_FORWARDED_ALLOW_IPS` | 127.0.0.1 | 仅这些代理 IP/CIDR 的 `X-Forwarded-*` 被信任；禁止 `*` |
| `OPS_LOGIN_MAX_FAILURES` / `OPS_LOGIN_LOCK_SECONDS` | 5 / 300 | 登录限流 |
| `OPS_USE_CELERY` 等 | false / redis | 异步执行 |
| `OPS_BATCH_MAX_CONCURRENT_JOBS` / `OPS_BATCH_MAX_CONCURRENT_HOSTS` | 4 / 16 | 线程池任务池 / 主机执行池并发上限；非法或非正数回退默认 |
| `OPS_BATCH_MAX_QUEUED_JOBS` | 100 | 异步池排队+运行任务上限；超出时 `POST /batch/jobs` 返回 503 |
| `OPS_BATCH_JOB_TIMEOUT_SECONDS` | 600 | `scheduler` 批量任务 watchdog 超时回收阈值（秒，0 表示关闭） |
| `OPS_COLLECT_INTERVAL` | 5 | 采集周期（秒） |
| `OPS_REMOTE_METRICS_ENABLED` | true | 对 TCP 可达的 password/key 资产经 SSH 采集真实指标（只读 /proc 脚本）；关闭后回退为仅 TCP 探活，指标保持旧值不伪造 |
| `OPS_REMOTE_METRICS_TIMEOUT` | 8 | 单次远程 SSH 连接 + 脚本执行的总超时（秒） |
| `OPS_REMOTE_METRICS_CONCURRENCY` | 16 | 一轮采集中远程 SSH 采集的线程池并发上限 |
| `OPS_SYSLOG_ENABLED` | false | 在 scheduler 进程（本地单进程为 `OPS_RUN_COLLECTOR=true` 的 API 进程）启用 syslog UDP/TCP 接收器 |
| `OPS_SYSLOG_BIND` / `OPS_SYSLOG_PORT` | 0.0.0.0 / 5140 | 监听地址与端口；默认非 514（容器以非 root 运行无法绑定特权端口）。Compose 默认不发布该端口，启用后需取消 scheduler 的 `ports` 注释 |
| `OPS_SYSLOG_ALLOWED_CIDRS` | 空 | 逗号分隔 CIDR 白名单；留空时仅接受已纳管资产的 IP |
| `OPS_SYSLOG_RATE_LIMIT_PER_SOURCE` | 200 | 单来源令牌桶限速（条/秒），超出丢弃并计数 |
| `OPS_SYSLOG_MAX_TCP_CONNECTIONS` | 64 | TCP 最大并发连接数，超出立即关闭 |
| `OPS_MAX_METRIC_POINTS` / `OPS_MAX_LOG_ENTRIES` | 300 / 2000 | 保留上限 |
| `OPS_AUDIT_RETENTION_DAYS` / `OPS_RETENTION_EVERY_TICKS` | 180 / 60 | 审计保留 / 清理频率 |

Compose 中 scheduler 服务显式接收 `OPS_COLLECT_INTERVAL`、`OPS_MAX_METRIC_POINTS`、`OPS_MAX_LOG_ENTRIES`、`OPS_AUDIT_RETENTION_DAYS`、`OPS_RETENTION_EVERY_TICKS` 与 `OPS_DEMO_MODE`；aether-api 与 celery-worker 都接收 `OPS_SSH_HOST_KEY_POLICY`。known_hosts 默认 `/app/data/known_hosts`，容器重建会丢失；需要持久化时按 compose 中的注释挂卷：tofu 需可写，strict 建议预先导入指纹后只读挂载。

## 10. 已知风险与路线图

| 优先级 | 项 | 说明 |
|---|---|---|
| P0 | `local` 执行面 | 本机 PTY/批量等同于主机 RCE；默认关闭，开启后仅 admin，启动会输出 `[SECURITY]` 告警；生产保持 false |
| P1 | 内存状态降级 | 未配置 Redis 时多 Worker 下票据/限流/吊销不一致；启动有告警，生产必须 Redis |
| P1 | 自实现 JWT | 建议迁移 PyJWT + 非对称签名/密钥轮换（KMS/Vault） |
| P1 | 迁移工具 | 自研轻量迁移无自动生成/回滚；复杂协作可迁 Alembic |
| P2 | 命令防护范围 | 仅批量任务且基于正则；Web SSH 原始流不拦截，靠 RBAC 与审计 |
| P2 | 告警降采样 | 规则已支持 `for_seconds` 持续时长防抖；仍可按需补充长窗口降采样聚合 |
| P2 | CSS 内联 | CSP 为 ECharts/Vue 内联样式保留 `style-src 'unsafe-inline'`；目标迁移 nonce/hash |

已完成：前端 Vite/TS/Router/Pinia/Tailwind/xterm 工程化、tooltip XSS 修复、演示模式开关、共享状态、独立 scheduler、PostgreSQL/Redis 部署、/metrics 鉴权、CSP/HSTS、刷新令牌与吊销、分页排序、弹窗可访问性、时区本地化、固定口令账号消除（启动时轮换/禁用且幂等）、WebSocket 会话级主动断开与跨 Worker 撤销。
