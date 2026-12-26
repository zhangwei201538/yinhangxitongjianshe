# Changelog

## 3.1.0 — 2026-12-24

### 子系统与身份
- 交付 AAM 统一身份、应用与研发交付、发布审核与合规、基础设施与运维、可观测性与协同五个独立宿主；统一 OIDC/PKCE 登录、单点退出、角色边界与前端深链。
- 旧单体仅保留兼容 API、测试聚合与回滚参考；生产渲染默认不包含旧单体，HA 参考拓扑明确标记为 legacy-monolith。

### 数据与执行可靠性
- PostgreSQL、Redis、uploads、SSH 录像与合规归档使用显式持久卷；新增全量恢复集、逐表行数、文件成员 SHA-256 和隔离恢复演练。
- Celery 任务、pipeline lease、batch/host 结果与 watchdog 采用持久化状态、原子 claim 和恢复协议；Redis 或 broker 故障不会触发重复 live 执行或静默本地降级。
- QA 证据按 finding、应用、版本和镜像 digest 精确绑定；封网提交与生产执行共用正式紧急豁免校验。
- 告警统一规则评估、active event 幂等、逐渠道 outbox 重试与恢复通知；秘密延期、禁用和吊销会关闭旧到期事件。

### 安全与运维
- readiness 独立检查数据库和 Redis；scheduler 区分进程存活、最近尝试、最近成功及连续失败，Prometheus 覆盖 stale/absent 与自身 readiness。
- 部署备份采用受限临时文件、格式校验和原子发布；Caddy 候选配置先验证，reload 失败自动回滚；部署 readiness 聚合所有失败并支持严格 HTTPS 验证。
- 共享状态、审计链、SSH host key、SSRF/IP pinning、双人复核、下载/WS 票据和演示数据默认关闭策略保持不变。

### 工程与发布
- CI 增加真实 rendered Compose 集成、Celery batch/pipeline、共享卷 recreate、Redis 恢复与无单体备份/恢复验证。
- Playwright JSON 结果必须包含实际通过项，failed 或非预期 skipped 均使作业失败；诊断日志始终上传。
- Ruff/mypy 使用只降不升的 ratchet，Bandit 使用逐项分诊基线；测试具备单用例超时和慢用例报告。
- 文档按持久功能、所有者与发布流程组织；历史提示词归档，活动任务书与 API 契约保留。LICENSE 类型待用户明确选择。

## 3.0.0 — 2026-12-18

- 将统一平台拆分为五个独立子系统，引入 AAM OIDC/PKCE 单点登录、统一登出和本地运行器。
- 增加业务审计哈希链、演示数据精确清理、生产部署模板、Compose 健康检查与日志轮转。
- 加入 PostgreSQL、Redis、Celery、前端构建与端到端冒烟门禁，建立当前发布工程基础。
