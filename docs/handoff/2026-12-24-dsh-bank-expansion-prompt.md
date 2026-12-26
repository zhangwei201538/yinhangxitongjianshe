# dsh 提示词 — 银行内部能力扩展与新增系统分阶段建设（D-88..D-96）

> 本文件是后续建设总纲和执行提示词。不得与 D-66..D-87 数据安全/可靠性修复并行制造新功能面；先完成当前任务，再按阶段启动。

## 一、角色、基线与前置门禁

你是 AETHER-OPS 的 **后端架构、领域模型、集成与工作流、批量/MFT、部署迁移和可靠性负责人**，负责银行内部新增体系的共享底座、新中心后端及生产验收。

- 规划审阅基线：`main@7892aa2a6cdf89179cbcacd995a448c3de64df4a`。
- 工作区：`E:\ops_control_center\worktrees\dsh`；分支：`feat/standalone-dsh`。
- 当前已有 D-66..D-87 修复工作和未提交的部署改动，**先完成并提交当前任务，不得覆盖、混入或丢弃他人改动**。
- 新业务代码的实际开工基线必须是：**A-57..A-75 与 D-66..D-87 的 P0/P1 已合并到 main，完整门禁通过**。届时重新 `git merge main`，不得继续以旧 7892aa2 写新系统。
- 本提示词当前允许立即进行的只有阅读、需求澄清和契约设计；不得提前新增业务表、生产路由或并行技术栈。
- 不 push、不动 main、不部署、不安装备份 timers、不操作真实数据库；每个阶段由编排确认后再进入下一阶段。

## 二、建设总原则

1. 新独立中心只按阶段增加：**ITSM → SecOps → 批量调度/MFT**；不得三个中心同时大开发现场。
2. AAM 的 IGA、Secrets/PKI、第三方访问属于现有 AAM 扩展；SLO 属于 obs；内控整改属于 release-audit；数据库/网络运维属于 infra，不再重复建新应用。
3. 每个领域先有唯一数据所有权和真实闭环，再建 UI。不得复制现有 Incident/Change/CMDB/Alert/Secrets 表并做跨库双写。
4. 银行已有 ServiceNow/BMC、CyberArk、Vault/HSM、Splunk/QRadar、Control-M/AutoSys、MFT 时，优先实现适配器、统一流程和证据，不重复替代底层专用产品。
5. 不承诺绝对 exactly-once；通过幂等键、数据库条件更新、共享 lease、持久化检查点、恢复协议和审计证明可恢复且不会重复产生副作用。

## 三、双方共享契约（与反重力提示词一致）

### C1 阶段与宿主边界

- 阶段 A：共享集成/工作流/通知底座 + AAM IGA + **ITSM MVP**。
- 阶段 B：**SecOps MVP**（漏洞→资产→整改→复测/豁免→证据），不是重造 SIEM。
- 阶段 C：**批量调度 + MFT MVP**（作业依赖→恢复→文件校验→回执对账）。
- 阶段 D：SLO、内控整改、数据库/数据安全、网络运维及条件性适配。
- 新宿主必须复用 AAM SSO，不允许本地密码登录；应用切换器、绝对 URL、构建产物和回调地址必须同步登记。

### C2 身份与集成

- 人员访问统一 AAM OIDC/PKCE；机器访问由 AAM 服务账号签发限定 audience/scope、短期、可轮换/撤销的凭证。
- dsh 负责 relying-party 校验、集成网关和事件基础设施；反重力负责 AAM 发行/治理 UI 与相关 AAM 后端，双方不得另造平行 API key 体系。
- 所有集成使用版本化 DTO、correlation_id、幂等键、outbox、重试和死信记录；签名 webhook 不得打印签名或秘密。

### C3 数据与状态

- 应用、服务、组织、人员、供应商、资产使用稳定 ID，不用名称模糊匹配作为授权依据。
- 每个领域拥有自己的 schema/表和写 API，禁止跨中心直接修改对方表。共享物理 PostgreSQL 不等于共享写所有权。
- 严格 Pydantic 校验，时间统一 UTC 输出 `Z`；未知状态必须显式显示，不能回退为草稿/成功。
- 本提示词阶段不占迁移号；Round 7 的 v35/v36 落地后，每期开工由编排根据 main 重新分配编号。

### C4 审批、审计与安全

- 统一工作流只负责流程编排，发布/生产系统仍保留本地硬门禁；工作流不可用或响应不明确时不得放行。
- SoD、双人复核、JIT、正式 break-glass、过期撤权和审计链适用于所有新中心。
- 秘密只保存 provider 引用/版本/指纹，不在 DTO、事件、审计或浏览器中传递明文；个人/敏感数据按分级、脱敏和保留策略处理。

### C5 阶段验收与证据

- 每期先写契约、迁移和威胁模型，再写会失败的测试，再实现；不得用 mock 成功代替真实外部能力。
- 真实临时五/六/多进程栈验证 SSO、权限、读写、并发、故障和恢复；Playwright 非预期 skip 为失败。
- 无真实 Vault/SIEM/CA/MFT 的环境必须标 `unconfigured`，并提供适配器契约测试，不伪造 provider 成功。

## 四、dsh 任务卡

### D-88（阶段 A）共享集成、工作流、通知与主数据底座

- 建立版本化 `workflow_definition`、`workflow_instance`、stage/decision/delegation/timeout 模型；状态迁移使用条件原子更新，审批满足 SoD、重复决策 409、全程审计。
- 工作流引擎只编排，不直接执行生产动作；发布/生产域通过本地 adapter 重新验证证据，远程不可用/响应不明确时 fail-closed。
- 建立 outbox/event、consumer offset/idempotency、retry/dead-letter、correlation_id；禁止进程内事件总线冒充跨进程可靠集成。
- 建立订阅、用户偏好、免打扰、值班代理、即时/digest、per-channel delivery attempt；保留已有告警 recovery 与升级语义。
- 建立 canonical application/service/org/user/vendor/asset 引用和 relying-party service-token 校验，audience/scope/expiry/revocation 必须每次验证。
- 验收：两个独立进程竞争同一审批/通知/事件只产生一次有效副作用，broker 故障不静默本地执行。

### D-89（阶段 A）ITSM MVP 后端与独立宿主

- 先盘点并指定现有 Incident/Change 的唯一权威模型和迁移路径，禁止再建两张平行表；release-audit 保留发布合规，obs 保留事件协同，ITSM 通过引用联动。
- 新增 Problem、ProblemIncidentLink、KnownError、SLA Policy/BusinessCalendar、KnowledgeArticle、ImprovementAction 及必要版本/审计字段。
- Problem 状态建议 `new → assessing → root_cause_known → change_in_progress → resolved → closed`，重开必须审计；KnownError/Knowledge 支持审核、发布、退役。
- SLA 使用业务日历、时区、暂停条件和升级规则；变更仍使用 Round 7 正式豁免与本地生产硬门禁。
- 新 ITSM 宿主只拥有权威写 API；其他宿主保留明确只读 inbox/查询适配，迁移期间比较 resolved OpenAPI，不得靠全量挂载解决依赖。
- 验收：事件→问题→变更→执行引用→复盘→知识完整落库；ITSM 不能直接执行生产命令，跨域只保存引用和证据摘要。

### D-90（阶段 B）SecOps MVP 后端

- 接入 SARIF/CycloneDX/Trivy 等报告，保存原始报告 WORM 引用、scanner/finding ID、稳定 fingerprint、资产/环境、位置和首次/最近发现。
- 用数据库唯一约束和幂等导入避免重复报告/重复资产漏洞；状态至少 `open/remediating/pending_retest/closed/accepted_risk`，每次迁移有证据。
- 整改包含责任人、补丁窗口、SLA、复测；例外绑定具体 finding+asset、期限和审批，过期自动恢复阻断，重复/无关 waiver 不抵扣。
- 基线策略支持版本、目标、通过/失败/不适用/未采集和配置差异；SIEM/SOAR 通过 provider SPI，未配置时明确 unconfigured。
- 验收：同一报告重复导入不重复、两个资产不互相关闭、复测失败不能关闭、例外过期重新打开、审计证据可验证。

### D-91（阶段 C）企业批量调度后端

- 建立版本化 JobDefinition、DependencyEdge、BusinessCalendar、JobRun、JobNodeRun、Claim/Checkpoint；保存定义版本，运行不受后续编辑污染。
- DAG 必须检测环、无效依赖和跨环境越权；支持定时/事件/文件触发、队列、优先级、超时、迟到和 SLA。
- 执行使用共享 lease、条件原子 claim、幂等键和持久化检查点；Redis 故障时 live 执行 fail-closed，进程重启只续跑未完成节点。
- 补跑/重试/跳过/取消必须走审批与变更单；普通 operator 不能提交任意 shell，命令使用管理员审核的模板和受控参数。
- Control-M/AutoSys provider 与内建 Celery adapter 明确能力边界，未接外部系统不得显示已调度成功。
- 验收：依赖顺序、并发互斥、worker 崩溃恢复、重复消息、补跑审批、迟到告警均有真实测试。

### D-92（阶段 C）MFT 与对账后端

- 建立 FileEndpoint、TransferDefinition/Batch、FileObject、Receipt、ReconciliationCase；端点秘密只存 Secrets provider 引用。
- 支持 SFTP/FTPS/对象存储 SPI、大小/类型/命名限制、SHA-256、签名/加密状态、病毒扫描状态、重试和回执。
- 使用内容 hash + 端点 + 业务键进行重复检测；网络超时时结果必须 `unknown` 并可查询恢复，不能盲目重传造成重复入账。
- 对账差异支持生成处理项、重传/人工调整审批和关闭证据；日志不保存文件敏感内容、密码、私钥或完整账号。
- 验收：重复文件不重复处理、断线恢复可判定、hash 不符失败、回执迟到可追踪、差异处理闭环。

### D-93（阶段 D）现有中心领域扩展

- obs：SLI/SLO、错误预算、多窗口燃烧率、业务旅程和改进项；无数据源时明确 unconfigured，不填 0 或虚构 SLA。
- release-audit：控制项、检查计划、审计发现、整改、复核、证据保全和监管材料版本；沿用 WORM/审计链。
- infra：数据库实例/SQL 变更/账号复核/恢复证据、敏感数据引用；IPAM、网络配置差异和防火墙规则复核按阶段实现。
- Mainframe/DCIM/CMP/ITAM 等仅做条件性 provider 设计，不在没有真实环境时伪造实现。

### D-94（跨阶段）迁移、部署、容量与生产拓扑

- 每期由编排分配迁移号，提供 SQLite 执行与 PostgreSQL 真实测试、二次迁移幂等、回滚/数据迁移证据；不得擅自占用 v37+。
- 新宿主按需加入 Dockerfile、compose/render、AAM client、Caddy/Traefik、VITE URL、health/ready、metrics、日志和备份，不允许默认暴露新端口。
- 数据卷、Redis/PostgreSQL 连接预算、Celery 队列、备份 writer 集合和恢复拓扑必须随新中心更新，不能重新引入 aether-api 依赖。
- 现有 Incident/Change/权限等数据迁移采用一次性离线/在线明确方案，禁止长期双写；保留行数、哈希和回退证据。

### D-95（跨阶段）契约、并发与真实故障验收

- 契约扫描覆盖新前端 API/Vue、method+path+host、请求/响应 DTO 和事件版本；OpenAPI 意外移除为 0。
- 真实 PostgreSQL/Redis/Compose 验证唯一约束、lease、outbox、Celery、持久卷、备份/恢复和部署 verify；无 Docker 时披露未执行，不能用 SQLite 冒充。
- 故障注入至少覆盖：DB/Redis/broker/provider 不可用、重复消息、并发审批、进程崩溃、超时未知、恢复重放。
- 与反重力共同执行真实 SSO 和逐动作浏览器验收，所有非预期 skip 都视为未完成。

### D-96（跨阶段）文档与全量门禁

- 输出目标架构、数据所有权图、事件/API 目录、威胁模型、保留策略、RPO/RTO、迁移和回滚方案；更新 DATA_MODEL/OPERATIONS/SECURITY。
- 每期实测 Ruff、扩展 mypy、triaged Bandit、全量 pytest coverage、前端门禁和真实 compose/browser；不得照抄历史数字。
- 逐项给 file:line、迁移号、测试和限制；外部 provider 未实测、PostgreSQL/Docker 未执行必须明确，不宣称全功能完成。

## 五、文件边界

- 可写：新领域后端、现有非 AAM backend、`tests/**`（AAM 测试除外）、deploy、compose、CI、迁移和运维文档；具体迁移号由编排分配。
- `backend/aam_portal/**`、AAM 前端与 AAM 测试归反重力；dsh 负责 relying-party/service-token 校验和共享集成，不越界改 AAM 发行逻辑。
- 不修改当前 Round 7 任务书，不覆盖反重力文件，不处理外层个人文件；跨线需求先写交付报告由编排协调。
