# AETHER-OPS 架构设计文档

> 版本 3.1（应用版本 3.1.0）｜ 面向开发者、SRE、安全评审

## 1. 目标与范围

| 能力 | 主要模块 | 说明 |
|---|---|---|
| CMDB | `api/cmdb.py` | 资产台账、分组/标签、健康探测、分页排序 |
| 可观测性 | `api/observability.py`, `services/monitor_service.py`, `log_service.py` | 指标采集、历史曲线、日志流、Prometheus 导出 |
| 告警 | `api/alerts.py`, `services/alert_service.py` | 规则、降噪、静默、多渠道通知、事件生命周期 |
| 批量运维 | `api/batch.py`, `services/batch_service.py`, `tasks/` | 并发下发，Celery 或线程池执行 |
| Web SSH + 审计 | `api/ssh.py`, `services/ssh_service.py`, `api/audit.py` | xterm.js 真终端（本机 PTY / Paramiko / 模拟），全量指令审计 |
| 认证与账号 | `api/auth.py`, `api/users.py`, `core/security.py`, `core/token_service.py` | 短期 access + 旋转 refresh、RBAC、吊销、用户生命周期 |
| 上传存储 | `api/packages.py`, `api/apps.py` | `OPS_UPLOAD_DIR` 持久化根、临时文件原子落位、相对文件名、旧绝对路径兼容 |
| 可视化流水线与研发交付 | `api/pipelines.py`, `services/visual_pipeline_service.py`, `api/variables.py`, `api/registries.py` | 点击编排、变量/冻结包、三环境镜像晋级；`live` 默认由全局开关拒绝 |
| Harbor/OCI 真实晋级 | `services/registry_service.py` | Registry v2 跨库复制，白名单/TLS/凭据隔离、digest 校验、索引递归与失败流水 |

## 2. 逻辑架构

```mermaid
flowchart LR
  subgraph Client["浏览器"]
    SPA["Vue 3 + TS SPA<br/>Vite build /static"]
  end
  subgraph Edge["FastAPI API 进程（有本地卷与后台线程约束）"]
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
    UP[("uploads 卷<br/>packages / architecture")]
    HARBOR["Harbor / OCI Registry v2<br/>dev / preprod / prod"]
    PROM["Prometheus（Bearer）"]
  end
  HOST["被管主机 / 本机 PTY"]

  SPA -->|"REST + WS ticket"| R
  R --> SEC --> SVC
  SVC --> PG
  SVC --> RD
  SVC --> UP
  SVC -->|"仅 REGISTRY_MODE=harbor<br/>HTTPS + 白名单 + 独立凭据"| HARBOR
  SCH --> PG
  SCH -->|"采集/告警/日志"| SVC
  SVC -->|"dispatch"| RD --> CEL
  SVC -->|"Redis 不可用"| TP
  CEL --> HOST
  CEL --> UP
  TP --> HOST
  SVC -->|"Paramiko / PTY"| HOST
  PROM -->|"GET /metrics + Bearer"| R
```

分层：`api`（协议与鉴权）→ `services`（业务）→ `models`（持久化）；`core` 提供配置、数据库、安全、共享状态、令牌与迁移；`schemas` 负责入参/出参校验。前端只通过 `/api/v1` 与 `/ws` 通信。

## 3. 前端工程

- **构建**：Vite 7 + Vue 3.5（`<script setup>` + TypeScript strict）+ Tailwind 3（PostCSS 构建期编译）+ Vue Router 4 + Pinia 3。依赖锁定在 `frontend/package.json` / `package-lock.json`，无任何 CDN 引用。五个子系统各有独立入口 `frontend/apps/<app>/{index.html,main.ts,App.vue,router.ts}`（`aam`、`dev-release`、`release-audit`、`infra`、`obs`），共享代码在 `frontend/src/`。
- **产物托管**：`npm run build` 通过 `frontend/scripts/build-all.mjs` 输出 `frontend/dist/<app>/` 五套产物；各子系统 FastAPI 由 `OPS_FRONTEND_DIST` 指向自己的目录并将 `/static` 映射到该目录，`/` 返回自己的 `index.html`，并对非 `/api`、`/ws`、`/metrics`、`/health`、`/docs`、`/static` 的 GET 路径做 History 模式回退，支持刷新与深链接。静态资源由应用层 gzip（level 6，≥1KB）压缩；`/static/assets/` 下的内容哈希产物返回一年 `immutable` 缓存，`index.html` 与非哈希文件返回 `no-cache`，发版后入口立即刷新。
- **路由与权限**：路由 `meta.minRole` 由全局守卫校验；viewer 不显示/不能进入 SSH、用户管理页。刷新页面时地址栏保持，前进/后退有效。
- **状态**：`auth` 保存内存中的 access token 与用户；`ui` 管理可堆叠 Toast 与 Promise 化确认框；`system` 缓存全局 KPI 并由布局层 5 秒轮询；`cmdb` 缓存全量资产供跨页选择。
- **图表**：ECharts 5 在 `charts/echarts.ts` 集中按需注册（line/bar/heatmap/graph + grid/tooltip/legend/连续 visualMap + Canvas 渲染器），不再引入完整 `echarts` 入口；统一 `animation: false` 避免轮询全量动画；`ChartPanel` 用 `ResizeObserver` + 200ms 防抖 resize；拓扑/热力图 tooltip 的所有字段经 `escapeHtml` 转义（含 `=`，防止未加引号的属性注入）。
- **启动与预取**：各应用入口 `main.ts` 并行等待 `/auth/config` 与刷新引导后再挂载；未登录停留登录页时，在空闲时机预取对应布局/页面分包及其静态依赖，登录后跳转不再等待下载。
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

上图是核心运维关系示意而非完整清单。当前 SQLAlchemy metadata 共 **101 张表**（14 个模型模块，含 AAM、五子系统、ITSM、QA、PAM、DR/BCM、服务门户与凭据台账），逐表用途、保留策略、敏感级别、D-54 冻结窗口决策及字段索引见自动校验的 [数据模型](DATA_MODEL.md)。10 张基础运维表位于 `backend/models/models.py`，其余按域位于 `backend/models/` 与各业务包。时间列统一存 naive UTC；JSON 字段以 `Text` 存储，迁移与 DDL 均可在 SQLite/PostgreSQL 上编译。

**中性默认值**：`ServerAsset` 的 `group_name` 默认 `未分组`，`region`/`os_info` 默认空字符串，`cpu_cores`/`memory_gb`/`disk_gb` 默认 0；`User` 的 `full_name`/`email` 默认空字符串。未填写的硬件信息在前端显示为 “—”，不再携带演示语义。**已有数据不做迁移、不改写**：该变更仅影响之后新插入的行（数据库列级默认值未修改，历史行保持原值）。password/key 资产 SSH 采集成功时，仅在对应字段为空/0 的情况下回填 `os_info`（`/etc/os-release` 的 `PRETTY_NAME` + `uname -m`）、`cpu_cores`（nproc）、`memory_gb`（MemTotal）、`disk_gb`（根分区总量），不覆盖人工填写的值。演示模式的资产种子数据显式传入原有分组/地域/操作系统/硬件数值，展示效果不变。

## 5. 关键流程

### 5.1 指标采集与告警
1. 仅 `OPS_RUN_COLLECTOR=true` 的进程运行 `background_monitor_loop`。Compose 中为独立 `scheduler`；本地单进程由 `start.sh` 开启；API 默认关闭，避免多 Worker 重复采集/告警。
2. 本机资产用 psutil 真实采样，Paramiko 资产做 TCP 探活，模拟资产生成漂移值；写入 `MetricSnapshot` 并更新 `ServerAsset`。每一轮的 session 生命周期、采集、演示日志入库与保留清理都在工作者线程（`asyncio.to_thread`）中执行，演示日志的 WebSocket 广播回到事件循环；`password`/`key` 资产的 TCP 探活以最多 16 个并发执行，单进程模式下几台主机不可达也不会冻结 HTTP/WS 事件循环。
   - **远程真实指标采集**（`OPS_REMOTE_METRICS_ENABLED`，默认开）：端口可达的 password/key 资产在同一个有上限线程池（`OPS_REMOTE_METRICS_CONCURRENCY`，默认 16）里经 `services/remote_metrics.py` 做 SSH 采集——连接一律走 `ssh_hostkeys.create_ssh_client`（tofu/strict 策略不变，主机密钥不匹配写 `SSH_HOST_KEY_MISMATCH` 审计并拒绝），一次 `exec_command` 执行写死的只读 POSIX sh 脚本读取 /proc/stat、/proc/meminfo、df -P /、/proc/loadavg、/proc/net/dev、/proc/diskstats、nproc，绝不拼接用户输入。CPU/网络/磁盘 IO 为速率，按 asset_id 模块级缓存上一次原始计数器做差；首次采样或计数器回绕时这些项为 None（保持旧值，不写 0 或负数）。工作线程只接收资产快照（纯 dict），不持有 DB session，结果回到主 session 统一写库；单机超时 `OPS_REMOTE_METRICS_TIMEOUT`（默认 8s），超时/认证失败/解析失败的资产状态置 `unknown` 并保留上一次指标，同一资产 10 分钟内最多记一条失败日志（不含密码/私钥）。CMDB 手动探测端点走同一采集逻辑（单资产阻塞）。
   - **unknown 状态语义**：表示“端口可达但远程采集失败”，前端 CMDB/拓扑图/大屏有独立样式与文案（紫色“未知（采集失败）”）；告警引擎对 unknown 资产跳过 cpu/mem/disk/load 规则评估（既不触发也不自动恢复，避免用旧值误报/误恢复），`offline` 规则不受影响；`/dashboard/overview` 的 KPI 新增 `unknown_nodes` 计数。
3. `evaluate_alert_rules` 支持阈值、静默、降噪窗口与多渠道分发；条件恢复时自动将 firing/acknowledged 事件置为 resolved。规则创建/更新对 `metric`/`operator`/`severity` 做枚举校验，更新接口拒绝任何显式 `null`（不修改的字段应省略）；单条规则异常会被回滚、记录带 rule id/name 的 ERROR 日志，并在 `/alerts/evaluate` 的 `skipped_rules` 中报告，不影响其他规则。
4. 通知分发仅在 HTTP 2xx（钉钉/企微 JSON `errcode=0`）时记为成功；非演示模式不再对占位/未配置渠道模拟成功；钉钉渠道配置 `secret` 时按官方算法自动加 `timestamp`/`sign`。演示模式的模拟成功仅由 `OPS_SEED_DEMO` 开启。
5. 恢复通知：事件自动恢复（或通过 `POST /alerts/events/{id}/resolve` 手动关闭）时，若规则 `notify_on_resolve=true`（默认）且该事件触发阶段 `dispatch_status` 中至少有一个渠道成功（含 `(OK)`），则复用 `dispatch_notification` 向规则绑定的**当前启用**渠道发送 `[已恢复] {rule_name} - {hostname}`，正文含指标、当前值、阈值、触发/恢复时间（UTC）、中文持续时长与关闭方式（手动关闭注明操作人）；发送结果以“恢复通知: 渠道(OK/FAIL)”追加到 `dispatch_status`，不覆盖触发阶段原文。发送异常只记日志，不影响事件变为 `resolved`。发送为同步调用，沿用触发通知的 5s 超时。
6. Syslog 接入（`OPS_SYSLOG_ENABLED`，默认关）：scheduler 进程（本地单进程由 `OPS_RUN_COLLECTOR=true` 的 API 进程）同时监听 UDP 与 TCP（换行分帧）`OPS_SYSLOG_BIND:OPS_SYSLOG_PORT`（默认 `127.0.0.1:5140`，非 root 容器不能用 514）。若显式绑定 `0.0.0.0`/`::` 且 `OPS_SYSLOG_ALLOWED_CIDRS` 为空，启动告警会标记为强安全告警，生产环境应配置来源 CIDR/防火墙或保持回环监听。解析 RFC3164/RFC5424；`PRI%8` 的 severity 0-2→CRITICAL、3→ERROR、4→WARN、其余→INFO；解析失败整行作为 message 保存。来源白名单默认只允许已纳管资产的 IP，配置 `OPS_SYSLOG_ALLOWED_CIDRS` 后按 CIDR 放行；单条报文截断到 8KB，单来源令牌桶限速（默认 200 条/秒），TCP 并发连接上限（默认 64），所有丢弃计数。解析与写库分离：接收只入内存队列，每 1 秒或攒够 500 条由工作线程批量写 `SystemLog`（自建短会话）并按 `OPS_MAX_LOG_ENTRIES` 修剪；随后广播。scheduler 与 API 不同进程：配置 Redis 时写入 `aether:logs:live` pub/sub，API 进程订阅后转发给本地 WebSocket 客户端；未配置 Redis 时不需要跨进程（本地单进程直接本进程广播），多进程部署只能看到已入库的历史日志（启动日志会明确告警）。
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
- 账号启动安全：生产不创建固定口令演示账号；管理员口令必须来自强随机 OPS_ADMIN_PASS，弱口令/缺失拒绝启动。
- 账号启动安全：生产不创建固定口令演示账号；管理员口令必须来自强随机 OPS_ADMIN_PASS，弱口令/缺失拒绝启动。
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
- `simulated`：内置诊断 shell，resize 被安全忽略。
- 回车触发逐条命令审计；审计 DB 写入通过 `asyncio.to_thread` 离开事件循环线程，同一会话内按键事件按顺序落库。关闭时审计 CLOSE。后端同时兼容旧的纯文本帧。

### 5.8 列表分页/排序
`/audit/logs`、`/cmdb/assets`、`/alerts/events` 在未传 `page`/`page_size` 时保持原有扁平列表；传入后返回 `{items, page, page_size, total}`。排序字段使用白名单映射，未知字段回退默认，杜绝注入。审计 CSV 导出忽略分页参数并流式输出当前筛选的全部记录。

### 5.9 上传存储数据流与旧路径兼容
- **运行时根目录**：`settings.UPLOAD_DIR`（`OPS_UPLOAD_DIR`）是上传卷根，本地默认 `data/uploads`；Compose 默认 `/app/data/uploads`，命名卷 `uploads` 同时挂载到 `aether-api`、`celery-worker`、`scheduler`。`upload_storage.upload_root(subdir)` 在每次调用时派生 `<UPLOAD_DIR>/packages`（软件包/升级包直传）与 `<UPLOAD_DIR>/architecture`（应用架构图），不在导入时固化根路径，因而运维改挂载前缀、测试 monkeypatch 都能即时生效。
- **软件包写入**：`POST /api/v1/packages/upload` 仅接受管理员直传，最大 500MB。API 以 `uuid4().hex + "_" + sanitize(filename)` 生成新文件名，新数据库记录的 `file_path` 只保存该相对文件名。`UploadFile.file` 的 `seek/read`、分块 SHA-256、写盘由 Starlette `run_in_threadpool` 交给工作线程（不阻塞 asyncio 事件循环）；`stream_file_to_storage` 先写同目录的隐藏 `.part` 临时文件（`atomic_temp_path` 为 `.<dest>.<uuid>.part`），边读边算 SHA-256，任何一块使总字节超过 500MB 立即抛 `UploadTooLargeError`，读到 EOF 为零字节抛 `UploadEmptyError`；只有非空且不超限才 `flush` 后 `os.replace(temp, dest)` 原子发布。异常路径清理 `.part`，目标文件不会半成品出现。API 将超限映射为 HTTP 413、空文件为 HTTP 400。数据库 `commit` 失败时回滚并删除刚 `os.replace` 的新文件；提交成功后才写上传审计。大文件仍走既有 NAS/内网 URL 登记模式。
- **架构图写入**：`POST /api/v1/apps/{id}/architecture/image` 校验 PNG/SVG/JPG 扩展名、非空、≤10MB 后生成 `app_<app_id>_<uuid><ext>`；同步写盘 `write_bytes_atomic` 同样经 `run_in_threadpool` 执行，使用独立 `.part` 文件与 `os.replace`。新记录的 `architecture_image_path` 只保存相对文件名；数据库提交失败时回滚并删除新文件。下载响应沿用存储名，SVG 响应附加 `Content-Security-Policy: sandbox`。
- **读取与安全解析**：`resolve_stored_file(file_ref, root)` 只返回当前根内存在的普通文件；空值、NUL、路径穿越、带盘符或以 `/`/`\` 开头的根外绝对引用均不直接打开。对旧绝对路径分两步：① 记录路径 `resolve()` 后仍位于当前 root 内且文件存在，则直接服务（兼容通过符号链接/原挂载路径仍有效的部署）；② 否则如果路径分段仍符合旧布局 `.../<root 名即 packages 或 architecture>/<basename>`，只取经过 `_is_safe_basename` 校验的 basename，到 `<当前 root>/<basename>` 解析，且再次确认解析结果未逃逸 root。典型旧绝对路径（无论 POSIX 还是 Windows 形式）在整体搬迁上传卷后无需改库即可命中同名文件；其它根外绝对路径或缺失文件由下载端点返回 404。
- **测试与环境隔离**：`tests/conftest.py` 的 autouse fixture 在每个测试前把 `settings.UPLOAD_DIR` 指向 `tmp_path/uploads`，结束后恢复；API 读取时动态派生根，所以测试不会接触真实上传目录，也无需重导入模块。
- **运维一致性**：数据库只保存引用与元数据，文件在卷中；两者不是同一事务。备份/恢复必须成对、先停写并保留文件名；残留 `.part` 不属于任何已提交记录，可在确认无在途上传后清理。详见 [运维手册](OPERATIONS.md)。

### 5.10 Live 流水线门禁
`settings.PIPELINE_LIVE_ENABLED`（`OPS_PIPELINE_LIVE_ENABLED`）默认 `false`，用严格布尔解析：仅大小写不敏感的 `true`/`false` 能覆盖默认值，其它值（含空白以外的拼写）回退 `false`，避免误开。
- **写入门禁**：`api/pipelines.py` 的 `_validate_execution_mode` 对 `simulation|live` 做白名单校验（非法值 400）；当值为 `live` 且 `settings.PIPELINE_LIVE_ENABLED=false` 时在写库前返回 403，创建与更新流水线均调用该函数。
- **触发门禁**：`trigger_pipeline_run` 在创建 `PipelineRun` 前再次检查 `pipeline.execution_mode == "live"` 且开关关闭则返回 403，覆盖历史 live 定义与并发修改；`simulation` 创建、更新、触发不受影响可用。
- **共享配置**：Compose 将 `OPS_PIPELINE_LIVE_ENABLED` 与上传根、Harbor 配置一起透传给 API、Celery Worker、Scheduler，任一进程派生配置一致。开启 `live` 只是放宽平台门禁，不代表平台自动具备对应外部集群/仓库条件；生产仍需按环境配置与审批链核验。

### 5.11 Harbor / OCI Registry v2 真实适配器
`services/registry_service.py` 按当前 `settings.REGISTRY_MODE` 选择适配器：`simulation`（默认）始终返回 `SimulationRegistryAdapter`，不发起网络请求并原样保持 digest；`harbor` 返回 `HarborRegistryAdapter`，**绝不静默降级**为 `sim://` 或模拟成功。除启动配置快照外，适配器选择、主机白名单、CA 与凭据均在调用时读取/校验 `settings` 当前值（测试可动态 monkeypatch）。

#### 5.11.1 入口校验、凭据隔离与传输安全
- **凭据按环境隔离**：`Settings.REGISTRY_CREDENTIALS` 按 `dev`/`preprod`/`prod` 分别读取 `OPS_REGISTRY_<ENV>_USER|PASSWORD`。晋级链固定 `dev → preprod`、`preprod → prod`；源端只使用源环境凭据和仓库端点，目标端只使用目标环境凭据和端点，两个 `_RegistryClient` 各持有独立凭据槽。代码不比较两端凭据字符串是否相同，部署必须为三库配置独立账号。缺用户名或密码、环境标识非法时明确返回 400。入口 `get_registry_adapter` 保留两参签名，晋级上下文绑定源/目标环境后从 `Settings.REGISTRY_CREDENTIALS` 取凭据。
- **URL/主机白名单**：源/目标仓库基地址仅允许 `http`/`https`；明文 `http` 只允许 `localhost`、`127.0.0.0/8`、`::1` 等回环地址的本地测试，且仍必须显式在白名单内，其它主机必须 HTTPS。禁止 URL userinfo（`user:pass@host`）、主机百分号转义、控制字符、空白/反斜杠、基地址 query/fragment；仓库路径段与镜像名/标签/`sha256:<64hex>` digest 均按白名单正则校验。`REGISTRY_ALLOWED_HOSTS` 每项是 `host` 或 `host:port`：不带端口的主机名条目匹配该 host 的任意端口；空白名单以 400 拒绝所有真实仓库请求（fail closed）。
- **逐请求复验**：不仅是源/目标基地址，每次 HTTP 请求的绝对 URL、目标返回的上传 `Location`（相对路径按目标 origin `urljoin` 解析，绝对地址保留原值）与 Bearer challenge 的 `realm` 都重新执行 scheme/userinfo/白名单校验；校验失败的 `Location`/realm 不会被访问。`Location` 的相对/绝对形态都被接受，但必须落在白名单目标内。目标跨源上传 Location 默认匿名请求，只有受信 challenge 才换取凭据。
- **认证协商**：初始请求只对与当前环境端点同源的 registry 预置 Basic；收到 `401` 时解析 `WWW-Authenticate`（Bearer 优先，其次 Basic）。Bearer 挑战的 realm 通过校验后，用**该客户端所属环境**的用户名/密码向 realm 请求 token（GET，仅接受 HTTP 200，限制响应 1MB，校验 JSON `token`/`access_token` 且不得含空白/换行），随后以 `Authorization: Bearer <token>` 重试；按 scope 缓存 token，Bearer 被拒时强制刷新，最多有限次认证重试。Basic 挑战只对当前环境同源端点重试，其它来源直接认证失败；未知认证方式明确失败，未经校验的 realm/Location 不会收到凭据。HTTP 客户端装载 `ProxyHandler({})` 禁用环境代理，`_NoRedirectHandler.redirect_request` 返回 `None`，3xx（包括令牌服务与仓库）一律拒绝自动跟随并作为错误处理。
- **TLS/CA**：HTTPS 使用 `ssl.create_default_context(cafile=REGISTRY_CA_FILE)`（配置了路径时）或系统信任库，并显式固定 `check_hostname=True`、`verify_mode=ssl.CERT_REQUIRED`。CA 文件不存在、不是文件、解析无效或上下文创建失败时明确报错（HTTP 502），不提供 `verify=False` 或跳过主机名校验的开关。纯 `http`（仅回环）请求不构建 TLS 上下文。任一 registry 端点为 HTTPS 时，适配器构造即验证 CA，保证配置错误在发起仓库网络请求前暴露。

#### 5.11.2 Manifest 拉取与 Blob 复制
- **Manifest 拉取**：源端 `GET <source_origin>/v2/<source_repo>/manifests/<digest>`，`Accept` 同时包含 Docker v2 manifest、Docker manifest list v2、OCI image manifest、OCI image index。响应只接受 HTTP 200，读取上限 8MB；对**原始响应 bytes** 本地计算 SHA-256，必须严格等于请求的 `image_digest`（规范化小写 `sha256:`），不等则 502 中止且不会向目标推送任何内容。解析 UTF-8 JSON；`Content-Type` 为空时回退声明的 `mediaType`，再回退 Docker manifest 类型并原样保留供推送。
- **Blob mount 优先**：对普通 manifest 的 `config` 与 `layers`（按 digest 去重），先向目标 `POST <target_origin>/v2/<target_repo>/blobs/uploads/?mount=<digest>&from=<source_repo>`。HTTP 201 视为 mount 成功；若返回了 `Docker-Content-Digest` 必须匹配期望 digest。网络类失败直接终止该 blobs 步骤（不把无状态码/重定向掩盖为 mount 不支持）；规范允许的其它非 2xx（如 202、权限或仓库不支持 mount）回退到普通复制。
- **流式回退复制**：回退时源端 `GET <source_origin>/v2/<source_repo>/blobs/<digest>`，分块（1MB）流式读入 `tempfile.SpooledTemporaryFile(max_size=8MB)`：不超过阈值驻留内存，超过自动落临时盘，不会把最大层整块载入内存。读的同时累计 SHA-256；读完必须严格等于 descriptor digest，否则 502 中止且不上传目标。之后在目标端 `POST /v2/<target_repo>/blobs/uploads/` 开启上传会话（200/202 时取 `Location`，经目标 origin 解析与白名单复验；201 可视为已完成）：
  1. **Monolithic PUT**：在 `Location` 上保留原查询参数并设置/替换 `digest`，携带完整流与 `Content-Length` 发送 PUT；200/201 成功，响应 `Docker-Content-Digest` 若存在必须匹配。
  2. **202 二次定稿**：若 monolithic PUT 返回 202，则按响应 `Location`（缺省复用上传 URL）再次解析、校验并附加 digest，发送零长度空 PUT 完成定稿，期望 200/201 并校验可选 digest 头。
  3. **405 回退 PATCH+PUT**：若 monolithic PUT 被 405 拒绝，先 `PATCH Location` 流式发送完整内容（接受 200/202/204，取新 `Location`），再以零长度 `PUT` 定稿，期望 200/201 并校验可选 digest 头。
  其它状态码、缺失/非法 `Location`、目标 digest 头不匹配均明确失败。

#### 5.11.3 Manifest 索引递归与推送
- **类型分类**：普通 manifest 读取 `config` 与 `layers` 的 descriptor digest；索引类型（声明/响应头为 Docker manifest list v2 或 OCI image index，或带有 `manifests` 列表）读取每个子 descriptor 的 digest 并校验格式。未知/缺失必要字段的媒体类型明确 502，不猜测复制。
- **递归顺序**：`_prepare_node` 以 `(digest, depth, ancestors)` 遍历：先检查环（当前 digest 已在祖先链即 502）与深度（根 depth=0，超过 `MAX_INDEX_DEPTH=5` 即 502，实际允许最多 5 层子嵌套）。拉取并本地校验每个节点的原始 bytes；普通 manifest 先复制其全部 config/layers blobs 后才返回；索引先递归准备每个子节点，子节点及其 blobs 全部就绪后按**子 digest** `PUT .../manifests/<child_digest>`（子内容保留其 `Content-Type`），已推子集合防重复推送。全部子节点完成后才返回索引本身。
- **顶层推送**：最后把顶层节点的**源原始 bytes** 与 `Content-Type` 以目标 tag `PUT <target_origin>/v2/<target_repo>/manifests/<tag>`；普通单 manifest 或索引均不重写/重序列化 JSON。目标只接受 200/201；若响应带 `Docker-Content-Digest` 必须等于期望 digest（源端本地校验是硬门槛，不依赖该响应头）。`copy_manifest` 重新核对传入的源/目标仓库与适配器初始化端点一致，成功返回原始 digest。推 manifest 后不回读目标校验，信任 2xx 与可选 digest 头。

#### 5.11.4 失败晋级落库与查询
- `promote_image` 在调用适配器之前先做既有前置校验（晋级环境顺序、可选 `expected_digest`、生产必须带本应用已测试签核且完整的冻结 `ReleaseBundle` 且 digest 与源镜像一致）；**这些前置校验失败保持既有行为，不写晋级流水**。
- 进入适配器选择/复制阶段后，快照 `source_image_id`、`app_id`、`source_env`、`target_env`、`image_digest`、`image_name/tag`、`bundle_id`（仅 prod 记录）、操作人与时间。若 `get_registry_adapter` 或 `copy_manifest` 抛任何异常：先 `db.rollback()` 清除部分状态，再新增 `ImagePromotion(status="failed", target_image_id=None, ...)`，`mode` 为已选适配器模式（显式 harbor 时即使构造前失败也记 `harbor`），提交后再向调用方抛错。失败**不会创建目标 `ImageRecord`**。`HTTPException` 保留适配器已脱敏的状态码与 detail；非 `HTTPException` 统一包装为 HTTP 502，detail 只带异常类型名，不回显可能含凭据/认证头/CA 细节的异常文本。
- 只有 `copy_manifest` 成功返回 digest 后，才在同一数据库事务中新增目标 `ImageRecord`（含 `source_image_id`）与 `ImagePromotion(status="success", target_image_id=目标记录)` 并提交。历史失败记录不会自动删除；重新尝试会产生新的流水。具备该应用查看权限的用户可通过 `GET /api/v1/registries/promotions?app_id=<id>` 查询成功与失败流水（按时间/id 倒序）。`POST /api/v1/registries/promote` 成功后写 `REGISTRY` 审计。
- **非事务性边界**：Registry 本身不支持跨库事务。适配器在中途失败时，目标库可能已经残留成功复制的 blobs、子 manifest 或未定稿上传会话，但平台不会产生成功流水或目标 `ImageRecord`；重试依赖 Registry 的幂等能力（同 digest blob/manifest 可复用），残留需按 Harbor 运维流程清理。实现没有回滚已复制远端对象的操作。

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
| Compose | 13 个服务：五子系统 + Traefik + PostgreSQL + Redis + 旧单体 API/Worker/Scheduler（兼容）+ Prometheus + 一次性 OIDC 客户端同步；生产渲染默认不含旧单体 | 测试/小规模生产 |
| 生产 | 统一入口反代 + API/Worker（有状态约束）+ Redis + PostgreSQL + 独立 Scheduler + 持久上传卷 + Prometheus | 按 §6 设置密钥、CORS、Metrics Token；多副本需外部共享上传卷 |

Compose 中 Redis 不发布宿主机端口且强制密码；API/Worker 共享 PostgreSQL URL、`OPS_SECRET_KEY`、`OPS_DATA_KEY`；Scheduler 是唯一采集者；Prometheus 从 `OPS_METRICS_TOKEN` 生成 `/tmp/metrics_token` 后抓取。`uploads` 命名卷挂到 API/Worker/Scheduler 的 `/app/data/uploads`。API/Worker/Scheduler 三个服务接收相同的 `OPS_UPLOAD_DIR`、`OPS_PIPELINE_LIVE_ENABLED`、`OPS_REGISTRY_MODE`、三库独立 `OPS_REGISTRY_<ENV>_USER|PASSWORD`、`OPS_REGISTRY_ALLOWED_HOSTS` 与 `OPS_REGISTRY_CA_FILE`（CA 文件本身需由部署额外只读挂载到三容器的同一路径）。

**多副本限制**：v3 使用本地磁盘上传（API/服务后台线程按 `UPLOAD_DIR` 落盘）和进程内状态/线程池执行，API 已不再是无限横向扩展的无状态服务。多副本部署必须把同一持久化 `uploads` 卷挂到每个 API/Worker/Scheduler 实例，确保请求路由到可见该卷的实例；单实例本地目录不能满足跨实例上传/下载。线程池后台任务（`batch_service` 与视觉流水线后台任务）在进程内运行，实例重启/多副本时由任务状态或调度器恢复边界管理，不能依赖单机线程池跨主机共享。Redis 负责共享票据、限流、吊销和实时日志；Redis 不可用会降级内存状态。

镜像由 `deploy/Dockerfile` 三阶段构建：Node 22 构建前端产物（`npm run build` 含 vue-tsc），Python 3.11 slim 构建 wheels 并安装运行时依赖，最终以非 root `aether`（uid 10001）运行，内置 `HEALTHCHECK` 每 30s 用 Python 标准库 GET `http://127.0.0.1:8000/health/ready`（超时 5s，start-period 20s，3 次重试），启动 uvicorn 默认端口 8000 并只信任 `OPS_FORWARDED_ALLOW_IPS` 代理头。Compose 健康检查：API 同为上述就绪探针（Compose 显式声明间隔 30s/超时 5s/start 20s/重试 3）；PostgreSQL `pg_isready`；Redis 密码 `ping` 返回 PONG；Celery Worker 在容器内用 `celery inspect --timeout 5 --destination celery@$HOSTNAME ping` 检查控制通道应答（5s 超时、不依赖 HTTP）；Scheduler 由 `deploy/schedule_healthcheck.py` 同时检查 `/proc/1` 仍是运行 `python -m backend.scheduler` 且非僵尸的进程，以及 `/tmp/aether-scheduler-heartbeat` 心跳文件新鲜度（每轮采集/广播后由 scheduler 写入），可捕捉进程存活但事件循环卡死；Prometheus 以 `wget` 访问 `/-/ready`。

工程门禁由 `pyproject.toml`、`requirements-dev.txt` 与 `.github/workflows/ci.yml` 固化：Ruff 选择 `E/F/I/B/UP`，line-length 120（少量框架/迁移规则及精确 per-file ignores 处理历史遗留）；无参数 `mypy` 校验 `pyproject.toml` 的 **32 个模块**清单（核心配置/服务、已迁移 ORM、领域服务与路由），当前 0 错误；pytest 默认 `tests`。CI 实测 **8 个作业**：`backend`（Python 3.11/3.12，Ruff、Bandit、mypy、SQLite pytest 覆盖率）、`postgresql`（PG16 迁移/认证+登录冒烟）、`docker-build`、`frontend`（Node 22 type-check/Vitest/覆盖率/lint/format/build）、`e2e-smoke`（五子系统 Playwright）、`redis`、`dependency-audit`（pip-audit/npm audit）、`smoke`（本地五进程 SSO 冒烟）。PyYAML 只在开发依赖中供 compose/工作流测试使用。完整事实与命令见 [README](../README.md)。

## 8. 可观测性自身
- `/health` 存活；`/health/ready` 校验数据库，失败 503。
- `/metrics`：默认关闭；配置 `OPS_METRICS_TOKEN` 后接受 Prometheus Bearer 或已登录用户 access token。
- 前端不再通过新标签打开 `/metrics`，改为弹窗内带 `Authorization` 拉取。

### 8.1 数据保留
`scheduler` 每 `OPS_RETENTION_EVERY_TICKS` 个采集周期执行：每主机指标保留 `OPS_MAX_METRIC_POINTS`，系统日志与 `obs_incident_timeline` 保留最新 `OPS_MAX_LOG_ENTRIES`，告警事件/批任务按各自 `OPS_ALERT_RETENTION_DAYS`/`OPS_BATCH_RETENTION_DAYS`，收件箱回执与终态 PAM 授权按 `OPS_INBOX_RECEIPT_RETENTION_DAYS`/`OPS_PAM_GRANT_RETENTION_DAYS`（各自 `0` 禁用）。`OPS_AUDIT_RETENTION_DAYS=0` 禁用审计清理；已入哈希链的审计行与 WORM 合规归档/录像证据不自动删除。

### 8.2 Schema 迁移
`create_all` 只建缺失表；`core/migrations.py` 记录已应用版本，按序执行幂等步骤（失败不记录、下次重试）。新增列/索引用 `add_column_if_missing` / `CREATE INDEX IF NOT EXISTS`，须同时兼容 SQLite 与 PostgreSQL 并补测试。

## 9. 配置项

`.env.example` 是全部变量的权威清单；下表为关键项摘要，默认值以 `backend/core/config.py` 与模板为准。

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `OPS_DATABASE_URL` | SQLite 文件 | 生产用 `postgresql+psycopg://...` |
| `OPS_SECRET_KEY` | 空 | 生产必须显式配置 ≥32 字符强随机值，缺失/占位拒绝启动 |
| `OPS_DATA_KEY` | 空 | 独立字段加密密钥；生产必须显式配置且不得与签名密钥相同 |
| `OPS_DATA_KEY_PREVIOUS` / `OPS_DATA_KEYS` | 空 | MultiFernet 历史解密密钥环（主密钥始终为 `OPS_DATA_KEY`，逗号分隔、去重）；轮换脚本 `backend/scripts/rotate_data_key.py --dry-run` 后可去除旧密钥 |
| `OPS_CSP_STRICT_STYLE` | false | true 时业务页面 CSP 输出 `style-src 'self'`；默认关闭——Mermaid 渲染时注入内联样式，严格策略下架构图不可读，改造完成前保持 false；`/docs` Swagger 策略不变 |
| `OPS_REQUIRE_CHANGE_TICKET` | false | true 时批量与 infra_ops 关键写操作必须提供有效 CR 变更单（封网窗口始终生效，不受该开关影响） |
| `OPS_SIEM_WEBHOOK_URL` / `OPS_SIEM_WEBHOOK_TOKEN` / `OPS_SIEM_EXPORT_BATCH_SIZE` | 空 / 空 / 100 | 审计哈希链单向 SIEM/Webhook 外送接口（复用 SSRF 白名单与脱敏；空 URL 标记“未配置/待接入”） |
| `OPS_SUPPLY_CHAIN_GATE_ENABLED` / `OPS_SUPPLY_CHAIN_GATE_REQUIRED` | true / false | SBOM/镜像签名验签门禁预留卡点；未接入验签器时返回 `not_configured`（未配置/待接入），不会伪造通过 |
| `OPS_ACCESS_TOKEN_MINUTES` | 30 | access token 有效期 |
| `OPS_ACCESS_TOKEN_SECONDS` | 0 | 测试/应急覆盖；>0 时以秒计，0 使用分钟配置 |
| `OPS_REFRESH_TOKEN_DAYS` | 7 | refresh Cookie 有效期 |
| `OPS_TOKEN_EXPIRE_MINUTES` | 720 | 旧版默认 TTL（兼容保留） |
| `OPS_REDIS_URL` | 空 | 共享状态；**多 Worker 必填** |
| `OPS_RUN_COLLECTOR` | false | 当前进程是否运行采集/告警循环 |
| `OPS_UPLOAD_DIR` | `data/uploads` | 上传根（`settings.UPLOAD_DIR`）；其下派生 `packages/` 与 `architecture/`。Compose 默认 `/app/data/uploads`，三个应用服务共享 `uploads` 卷；相对路径 `expanduser()` 不要求预先存在 |
| `OPS_PIPELINE_LIVE_ENABLED` | false | 可视化流水线 `live` 模式总开关；严格 `true`/`false` 解析，其它值回退默认。关闭时 API/服务对创建、更新、触发 `live` 返回 403；配置透传到 API/Worker/Scheduler，`simulation` 不受影响 |
| `OPS_REGISTRY_MODE` | `simulation` | `simulation` 不联网并保持 digest；`harbor` 调用真实 Registry v2 且不静默降级。值先 `strip().lower()`，非 `simulation`/`harbor` 回退 `simulation` 并输出启动告警（原值保留在 `REGISTRY_MODE_RAW`） |
| `OPS_REGISTRY_DEV_USER` / `OPS_REGISTRY_DEV_PASSWORD` | 空 / 空 | dev 源库独立凭据，写入 `REGISTRY_CREDENTIALS["dev"]`，不兼容旧 `OPS_HARBOR_*` |
| `OPS_REGISTRY_PREPROD_USER` / `OPS_REGISTRY_PREPROD_PASSWORD` | 空 / 空 | preprod 库独立凭据，写入 `REGISTRY_CREDENTIALS["preprod"]` |
| `OPS_REGISTRY_PROD_USER` / `OPS_REGISTRY_PROD_PASSWORD` | 空 / 空 | prod 目标库独立凭据，写入 `REGISTRY_CREDENTIALS["prod"]`，不复用低环境账号 |
| `OPS_REGISTRY_ALLOWED_HOSTS` | 空 | 逗号分隔 `host`/`host:port` 白名单，配置属性 `REGISTRY_ALLOWED_HOSTS`；空表 fail closed 并返回 400，`harbor` 模式空表会启动告警。每次请求、上传 Location、Bearer realm 重新校验；不带端口项匹配该 host 的任意端口 |
| `OPS_REGISTRY_CA_FILE` | 空（系统信任库） | HTTPS 自定义 PEM CA 路径，配置属性 `REGISTRY_CA_FILE`；缺失/无效时 harbor HTTPS 明确 502，不关闭校验；纯回环 HTTP 不构建 TLS；harbor 模式路径不存在会启动告警 |
| `OPS_METRICS_TOKEN` | 空 | Prometheus 抓取令牌；空则 /metrics 全拒绝 |
| `OPS_ADMIN_USER` | admin | 管理员用户名（非演示全新库也必须显式提供口令） |
| `OPS_ADMIN_PASS` | 空 | 非演示模式必填；演示模式缺省 admin123 |
| `OPS_SEED_DEMO` | false | 演示业务数据种子（不创建固定口令账号）；仅显式演示/测试环境启用 |
| `OPS_WS_TICKET_SECONDS` | 30 | WS 一次性票据 TTL |
| `OPS_WS_REVALIDATE_SECONDS` | 2 | WS 完整 DB 复核周期（跨 Worker 关闭上界） |
| `OPS_ALLOW_LOCAL_EXEC` | false | 本机 PTY/批量执行总开关；默认关闭，启用后仅 admin 并输出 `[SECURITY]` 告警 |
| `OPS_CORS_ORIGINS` | `http://127.0.0.1:8000` | 逗号分隔来源 allowlist；生产禁止 `*` |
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
| `OPS_SYSLOG_BIND` / `OPS_SYSLOG_PORT` | 127.0.0.1 / 5140 | 监听地址与端口；默认非 514（容器以非 root 运行无法绑定特权端口）。Compose 默认不发布该端口，启用后需取消 scheduler 的 `ports` 注释；显式 0.0.0.0 且无 CIDR 时有启动强告警 |
| `OPS_SYSLOG_ALLOWED_CIDRS` | 空 | 逗号分隔 CIDR 白名单；留空时仅接受已纳管资产的 IP |
| `OPS_SYSLOG_RATE_LIMIT_PER_SOURCE` | 200 | 单来源令牌桶限速（条/秒），超出丢弃并计数 |
| `OPS_SYSLOG_MAX_TCP_CONNECTIONS` | 64 | TCP 最大并发连接数，超出立即关闭 |
| `OPS_MAX_METRIC_POINTS` / `OPS_MAX_LOG_ENTRIES` | 300 / 2000 | 保留上限 |
| `OPS_AUDIT_RETENTION_DAYS` / `OPS_RETENTION_EVERY_TICKS` | 180 / 60 | 审计保留 / 清理频率 |
| `OPS_SMS_PROVIDER` / `OPS_SMS_API_KEY` | 空 / 空 | SMS 渠道校验与发送配置；无内置真实 provider SPI 时诚实失败 |
| `OPS_PLATFORM_SELFCHECK_INTERVAL_SECONDS` / `OPS_PLATFORM_DISK_WARN_PERCENT` | 3600 / 85 | leader-only 平台自监控周期与磁盘水位告警阈值 |
| `OPS_INBOX_RECEIPT_RETENTION_DAYS` / `OPS_PAM_GRANT_RETENTION_DAYS` | 90 / 90 | 回执/终态 PAM 授权保留天数；0 禁用该策略 |

- Compose 中 scheduler 服务显式接收采集、保留与 OPS_SEED_DEMO 等调优变量；各子系统只信任编排网段代理头。

Compose 对 `aether-api`、`celery-worker`、`scheduler` 同时透传上传、流水线 live、Registry/Harbor 配置并挂载 `uploads:/app/data/uploads`；`OPS_REGISTRY_CA_FILE` 指向的是**容器内**文件路径，仓库 Compose 不自动挂载 CA，启用时需把 CA 以只读方式挂到三个容器。正式变量名统一为 `OPS_REGISTRY_*`，旧的 `OPS_HARBOR_*` 读取已移除。

## 10. 已知风险与路线图

| 优先级 | 项 | 说明 |
|---|---|---|
| P0 | 上传文件存储 | 本地磁盘依赖持久卷；跨实例必须共享卷，备份须与数据库成对一致，否则出现 404/孤儿文件/版本错配 |
| P0 | 镜像库凭据 | 三环境独立凭据、白名单、TLS CA 与失败审计是 Harbor 真实模式的前置条件；任何配置错误显式拒绝而非降级模拟 |
| P1 | 演练数据标识 | 演示数据与生产数据共用表；演示模式/种子需严格隔离，生产库中的历史演示记录只告警并人工处置 |
| P0 | `local` 执行面 | 本机 PTY/批量等同于主机 RCE；默认关闭，开启后仅 admin，启动会输出 `[SECURITY]` 告警；生产保持 false |
| P1 | 内存状态降级 | 未配置 Redis 时多 Worker 下票据/限流/吊销不一致；启动有告警，生产必须 Redis |
| P1 | 自实现 JWT | 建议迁移 PyJWT + 非对称签名/密钥轮换（KMS/Vault） |
| P1 | 迁移工具 | 自研轻量迁移无自动生成/回滚；复杂协作可迁 Alembic |
| P2 | 命令防护范围 | 批量任务与 Web SSH 交互终端均接入基于正则的高危命令拦截；正则不是沙箱，RBAC、审计与最小权限仍是主控制 |
| P2 | 告警降采样 | 规则已支持 `for_seconds` 持续时长防抖；仍可按需补充长窗口降采样聚合 |
| P2 | CSS 内联 | A-9 已清除业务视图模板中的静态内联样式，服务端渲染的登录/改密页改为外链样式表；但 Mermaid（应用中心架构图、Wiki 图）渲染时仍注入内联 `<style>`/`style=`，需改为隔离渲染或非内联方案后才能把 `OPS_CSP_STRICT_STYLE` 设为 true（默认 false）；`/docs` 仍单独允许 Swagger 所需资源 |
| P1 | Harbor 无跨库事务 | 失败时目标可能残留已复制 blobs、子 manifest 或未定稿上传会话；无成功流水、无目标 `ImageRecord`，重试利用 Registry 幂等并人工清理残留 |
| P1 | Harbor 校验与网络边界 | 推 manifest 后不回读目标，只信 2xx 与可选 `Docker-Content-Digest`；未做 DNS 固定，安全边界依赖主机白名单、每次 URL 复验、禁用代理、不跟随重定向与强 TLS 校验。临时目录（`SpooledTemporaryFile` >8MB 落盘）需能容纳最大单层 blob |
| P1 | 上传卷与数据库一致性 | 文件与 DB 非同一事务；卷丢失/回退或 DB 回退不同步会导致 404 或孤儿文件，必须成对备份恢复并保留文件名；旧绝对路径回退仅支持 `.../<root 名>/<basename>` 且 basename 安全唯一 |
| P2 | Live 开关仅平台门禁 | `OPS_PIPELINE_LIVE_ENABLED=true` 只解除平台对 live 流水线的拒绝，不代表已配置外部集群/审批或通过真实部署验收；按环境逐步启用 |

已完成：前端 Vite/TS/Router/Pinia/Tailwind/xterm 工程化、tooltip XSS 修复、演示模式开关、共享状态、独立 scheduler、PostgreSQL/Redis 部署、/metrics 鉴权、CSP/HSTS、刷新令牌与吊销、分页排序、弹窗可访问性、时区本地化、固定口令账号消除（启动时轮换/禁用且幂等）、WebSocket 会话级主动断开与跨 Worker 撤销；v3.0 完成上传根可配置与线程池原子写入/旧绝对路径兼容、live 流水线默认门禁、Harbor/OCI v2 真实适配与安全前置、失败晋级流水脱敏落库，以及 Ruff/mypy/pytest/CI PostgreSQL 工程门禁。


## 五套独立子系统与安全语义（2026-12-18）
- 拓扑：`aam.localhost`、`dev.localhost`、`audit.localhost`、`infra.localhost`、`obs.localhost` 各自独立后端与前端 dist；本地五进程入口 `http://<host>:8181..8185`（aam=8181, dev=8182, audit=8183, infra=8184, obs=8185）。
- AAM：4 个业务子系统强制 OIDC/PKCE，`OPS_AAM_CLIENT_ID`、`OPS_AAM_CLIENT_SECRET`、`OPS_AAM_REDIRECT_URI`、授权/令牌/userinfo 端点为必填；生产缺失客户端密钥拒绝启动；`OPS_AAM_JWKS_URL` 用于 RS256 id_token/access_token 验签。
- 单点退出最终一致：AAM 登出/强制下线结束后，其他业务系统在下一次 refresh 时返回 401，最大延迟等于 access token 寿命（默认 30 分钟）。
- 生产环境（`OPS_ENV=production`）关闭 `/docs`、`/redoc`、`/openapi.json`；`OPS_SEED_DEMO` 默认 false，注册镜像库默认 `simulation`，仅显式配置才启用真实 harbor。

## 11. 双套数据模型收敛方案（D-17）

当前共享库确有四组重叠表。收敛原则：**每个业务域只有一个可写主表**，其余表先降级为兼容只读投影/缓存，经两个次版本或一个季度的弃用期后再删除重复列/表；任何阶段都不做静默丢数据迁移。

| 数据域 | 主表（唯一写源） | 兼容投影 / 短期边界 | 弃用周期与退出条件 |
|---|---|---|---|
| 主机台账 | `server_assets`（`ServerAsset`，CMDB 负责地址、凭据与**已确认 SSH 指纹**） | `infra_hosts`（`InfraHost`）保留基础设施角色、机房、容量与巡检扩展字段；其 `fingerprint`/`key_state` 为兼容镜像。目标视图 `v_infra_host_compat` = `infra_hosts LEFT JOIN server_assets ON hostname`，以主表指纹为准 | **Phase 1（本轮已落地）**：指纹确认/变更/删除/改名时，`ServerAsset` 事务内同步 `InfraHost.fingerprint` 与 `key_state`；删除主资产后镜像置空并标 `pending`。**Phase 2（≥1 次版本）**：infra-ops 读取改走统一服务/视图并输出弃用告警。**Phase 3（≥2 次版本或 1 季度）**：删除 `infra_hosts.fingerprint`/`key_state` 重复列，只保留 `asset_id` 外键或同名关联视图 |
| 告警规则/事件 | `alert_rules` / `alert_events`（`AlertRule`/`AlertEvent`，由核心告警引擎真实评估、通知与自动恢复） | `obs_alert_rules`（`ObsAlertRule`）当前是观测子系统兼容元数据；目标视图 `v_obs_alert_rules_compat` 映射 rule 的 code/name/target/metric/operator/threshold/severity/enabled/state | 新写入仅进入主表；观测路由经适配器读取主表，兼容表停止新增业务字段并标只读；至少两个次版本无消费方后删除 `obs_alert_rules`，事件统一落 `alert_events` |
| Wiki 文档 | `wiki_pages` + `wiki_page_versions`（应用权限、版本历史、附件与协作复盘沉淀的完整能力） | `obs_wiki_docs`（`ObsWikiDoc`）为观测域只读投影；目标视图 `v_obs_wiki_docs_compat` 按应用/标题映射 `WikiPage`，旧 `source_incident_id` 保留在映射表 | `obs/wiki` 写入口逐步收敛为调用 `api/wiki` 服务；兼容表只做回读与一次性迁移；连续两个次版本无外部写入并完成内容校验后删除 `obs_wiki_docs` |
| 告警协同/事件 | `alert_collaborations` + `collaboration_comments`（`AlertCollaboration`，关联应用权限、告警事件、评论与升级 Wiki） | `obs_incidents` 及其 timeline/responder 保留为观测处置扩展兼容层；目标视图 `v_obs_incidents_compat` 将 code/title/severity/status/owner/alert_rule_id 映射到主协同单 | 新建事件写主协同单并通过 `incident_links` 保存时间线；旧 `obs_incidents` 停止新增独立 incident，至少两个次版本且历史结案数据回填核对后删除，timeline/responder 若保留则改为引用主协同单外键 |

**子系统边界**：CMDB/`ServerAsset` 是主机身份与主机密钥事实源；infra-ops 只拥有基础设施编排扩展并同步镜像；告警引擎是规则/事件事实源，obs-collab 提供面向观测域的视图与交互；Wiki/协同能力属于应用治理域，obs-collab 不直接持久化第二套主数据。跨线预留：`users` 表暂不新增 `password_changed_at`/`must_change_password`；A-8 已由 AAM 侧 `AamPasswordPolicyState` 承载，未来若统一到主表须通过新的追加式迁移编号协调，本轮不改 `users`。

## 12. 二轮底座落点（D-20..D-26）

- 新业务域隔离：`backend/itsm_hub`（变更状态机/CAB/P1 报告/统一待办）、`backend/qa_gate`（门禁证据/UAT/环境锁/离线解析）、`backend/models/pam.py`（JIT 授权）；应用档案 `tier` 扩展 A/B/C 并保留 legacy 别名。
- 权威边界已收口：dev-release 只读镜像 wiki/collaborations/release-audit；release-audit 的 users 只读；AAM 继续唯一负责账号写。旧/新告警规则与协同单/事件增加统一只读视图及幂等投影服务，不删除历史表。
- 执行面：流水线后台任务持有带 fencing token 的 Redis/本地心跳租约，失活可接管；scheduler 额外负责 JIT 到期回收、失活流水线接管、告警超时升级。所有后台/请求审计共享 `X-Correlation-ID` 并进入防篡改哈希链。
- 企业边界：Vault/KMS/国密/ LDAP 都是显式契约与可注入适配器，未配置或缺少可选库保持 `unconfigured`/显式错误，不回退伪成功；WORM 归档采用只读 zip + manifest SHA-256 签名与离线校验器。

## 13. 三轮底座落点（D-32..D-37）

- **安全与审计隔离**：`users.role` 新增独立 `auditor`（兼容 `sec_admin` / `sys_admin` / 存量 `admin`）；`viewer` 与审计只读角色不再能读取 PAM 录像，拒绝写入 `RECORDING_ACCESS_DENIED` 审计。审计日志、WORM 归档列表/导出与监管快报使用审计角色边界。PBKDF2-SHA256 新建口令 600,000 次，登录成功后透明升级旧 100k 哈希；非 SQLite 引擎使用有界连接池、回收/等待超时与连接级 statement timeout。
- **合规归档**：导出同步写 `.meta.json` 侧车（bundle_id、archive_sha256、size_bytes、range、valid），列表只读侧车不再全量重哈希；下载走 `FileResponse` 流式，兼容一次性、60 秒、绑定用户与精确路径的原生下载票据；上传校验分块落盘并强制大小上限（413），zip 成员逐块校验，避免整包读入内存。
- **生产变更硬门禁**：`backend/services/prod_gate.py` 对生产环境资产或 `OPS_REQUIRE_CHANGE_TICKET=true` 下的 Web SSH、批量任务、Live 流水线统一校验 ITSM 已批准且在窗口内的变更单、封网期紧急豁免批复号、逐目标 PAM JIT 有效授权；放行/拦截均入审计链。SSH 双人复核令牌可绑定一次性 WS 票据或首帧 `auth` 握手，查询串令牌仅过渡告警；在线 SSH 会话可被 `admin/sec_admin` 强踢并关闭码 4410。堡垒机新增 base64 管道执行、下载管道执行、解释器内联与子 shell 绕过规则及审计标记。
- **高可用与持久执行**：`OPS_USE_CELERY=true` 时流水线由 Celery Worker 执行，租约随任务原子兑换 fencing token，步骤状态持久化并可从已完成步骤续跑；Broker 不可用明确日志并降级线程池。Scheduler 以 Redis 租约选主，仅 leader 采集/告警/回收；`deploy/prod/docker-compose.ha.yml` 提供 PostgreSQL 流复制、Redis 主从 + 3 Sentinel、HAProxy 主路由及 API/Worker/Scheduler 多副本参考拓扑。
- **业务连续性与服务门户**：新增 `backend/dr_bcm`（目标/Runbook/演练状态机、RTO/RPO 达标、故障注入、归档证据并进入 WORM 包 `data/dr_bcm_drills.json`）；`backend/service_portal`（状态页、维护窗口、自助目录进度与哈希链）；CMDB 递归业务影响面与可插拔 K8s/Prometheus 发现（未配置明确 `unconfigured`、人工资产不覆盖）；`obs_collab` 值班交接快照/签收、AIOps 两小时前变更/发布关联 + Wiki/Runbook 本地检索。
- **FinOps 与监管快报**：`backend/finops` 基于资产与历史指标做离线趋势/高水位预测、峰值扩容评估、低负载资产复核清单与按部门/应用成本估算；缺样本/缺费率显式 `insufficient_*`，不伪造账单。监管快报由 `MajorIncidentReport` + 可选证据生成 30 分钟快报 JSON/Markdown 与等保自评证据清单，缺失项 `pending`、自评结论保持待人工复核。

## 14. 四轮收尾：后端拆层、类型门禁与投产治理（D-45..D-49）

### 14.1 巨型模块按职责拆层

- **服务门户**：`backend/service_portal/service.py` 保留兼容导入门面；实现位于 `service_portal/services/{common,discovery,impact_nodes,maintenance,requests,status_page,topology}.py`。状态页、维护窗口、自助申请、CMDB 影响拓扑和可插拔发现彼此隔离。
- **DR/BCM 与可观测协同**：`dr_bcm/router.py` 聚合 `dr_bcm/routes/*`（targets/runbooks/executions/lifecycle/faults/compliance）；`obs_collab/router.py` 聚合 `obs_collab/routes/*`（rules/incidents/logs/oncall/overview/escalation/wiki/unified 等），原 `router` 与公共符号继续可导入。
- **ITSM 与 FinOps**：`itsm_hub/router.py` 聚合 `routes/{common,changes,incidents,inbox}.py`，保留变更审批双人复核、职责分离与审计语义；`finops/service.py` re-export `analyzers/{common,capacity,zombies,cost}.py` 的公共分析 API。
- **基础设施与应用**：`infra_ops/router.py` 聚合 `routes/*`；`api/apps.py` 聚合 `apps_parts/*`，保留 `/api/v1/apps` 路由路径、顺序与 Schema；`services/visual_pipeline_service.py` 与 `services/registry_service.py` 为兼容门面，实现分别位于 `services/pipeline/*` 与 `services/registry/*`。
- 每个拆出模块目标 ≤600 行；OpenAPI 路径/方法/响应契约由 `tests/test_openapi_contract_drift.py` 与 `tests/test_subsystem_route_mounts.py` 等回归守护，模块导入兼容由各拆层单测覆盖。

### 14.2 ORM 与静态类型门禁

- 核心 ORM 模型采用 SQLAlchemy 2.0 声明式类型：`Mapped[...]` + `mapped_column(...)`，保留原有表名、列名、默认值、索引与外键/级联语义；已由迁移 v32 等版本管理的 DDL 不因类型写法变化而漂移。
- `pyproject.toml` `[tool.mypy] files` 从最初 6 个纯工具模块扩面到 **32 个**模型、核心服务与路由模块并保持 0 错误。未迁移的 AAM 内部模块仍归 AAM 治理线；不得用伪造 `pass` 或删除门禁换取通过。

### 14.3 旧单体下线与五子系统权威路由

| 能力 | 权威子系统入口 | 旧单体兼容入口（弃用） | 备注 |
|---|---|---|---|
| 身份、MFA、角色、组织/治理与 OIDC | AAM `aether-portal` `/oauth/*`、`/api/v1/aam/*` | 旧 `aether-api` AAM 路由 | AAM 是账号与策略唯一写源 |
| 应用档案、变量、流水线、制品与镜像晋级 | `dev-release-hub` `/api/v1/apps/*`、`/variables/*`、`/pipelines/*`、`/packages/*`、`/registries/*` | 旧 `aether-api` 同名路由 | 发布评审/审核只读镜像归 audit |
| 发布审核、变更/故障快报、WORM、监管报告、PAM 记录审计 | `release-audit` `/api/v1/release-audit/*`、`/audit/*`、`/compliance/*`、`/itsm/*`、`/pam/*` | 旧 `aether-api` 同名路由 | 审计角色独立边界 |
| CMDB、批量、Web SSH/SFTP、JIT、DR/BCM、服务门户、FinOps | `infra-ops` `/api/v1/cmdb/*`、`/batch/*`、`/api/v1/ssh/{id}/sftp/*`、`/dr-bcm/*`、`/portal/*`、`/finops/*` | 旧 `aether-api` 合并视图 | WebSocket `/ws/ssh/{id}` 无 `/api/v1` 前缀 |
| 总览/告警、统一日志、值班交接、AIOps、Wiki 协同 | `obs-collab` `/api/v1/obs/*`、`/obs-collab/handovers*`、`/obs-collab/incidents/{id}/aiops-context`、`/alerts/*`、`/wiki/*` | 旧 `aether-api` 合并视图 | 只读镜像不回写主数据 |

旧单体 `backend/main.py:app` 启动时记录 `[DEPRECATION]` 告警，引导迁移至五子系统；显式设置 `OPS_LEGACY_MONOLITH=true` 时不输出该告警，仅用于回滚/本地兼容。下线路径：先确认五子系统域名/健康检查/SSO 与冒烟通过，再切走旧单体流量与采集循环，撤销旧单体调度副本，最后归档其回滚镜像；共享数据库与上传卷仍按维护窗口成对备份，不能直接删除共享数据卷。

### 14.4 投产前治理工具

- `backend/scripts/verify_compose_stack.py`：`--mode standalone|ha --dry-run` 为离线静态验收；实时模式按五子系统 health/ready → OIDC 发现 → `/metrics` 令牌门禁 → Scheduler Redis 选主 → Celery broker/worker 顺序检查，输出 PASS/FAIL/WARN/UNCONFIGURED，退出码 0/1/2，不打印凭据。
- `backend/scripts/prod_readiness_check.py`：`--format json|markdown`、`--strict`；核验生产密钥强度/独立性、合规门禁、外部 KMS/Vault/国密/LDAP/Harbor/SIEM、连接池、业务审计链与最近 WORM 归档。外部基础设施未接入一律 `unconfigured`/`warn`，绝不以模拟成功替代真实配置。
