# Changelog

## 3.0.0 — 2026-12-18

### 五子系统拆分与统一身份
- 将统一平台拆分为 5 个独立子系统（AAM、应用与研发交付、发布审核与合规、基础设施与运维、可观测性与协同），各自拥有独立前端构建产物、域名与 FastAPI 后端。
- 新增 AAM OIDC/PKCE 单点登录、统一登出、业务子系统强制 SSO 与本地五进程运行器（`:8181..:8185`）及 66 项端到端冒烟。

### 安全与工程加固（2026-12-18 轮次）
- 依赖方 RS256 `id_token`/`access_token` JWKS 验签（issuer/audience/nonce/expiry/sid）与 AAM 会话绑定刷新校验，单点退出最终一致。
- infra-ops/obs-collab 生产环境关闭匿名 API 文档；AAM 客户端密钥移除公开默认值，生产缺失即拒绝启动。
- CI 增加 lint、lint:css、覆盖率门槛、PostgreSQL/Redis/Celery 实测、依赖审计与五子系统 smoke；修复前端 lint 与 CSS 弃用关键字。
- 业务审计哈希链（迁移 v21）、管理员校验接口与独立校验脚本；演示数据清理工具默认 dry-run，精确识别演示集并保护真实资产。
- Compose 旧单体端口仅绑定回环、所有长期服务日志轮转；生产部署清单入仓 `deploy/prod/`。
- 首启种子并发锁（迁移 v22）与 infra/obs overview 演示来源标注（`seeded_demo`/`mixed`/`live`）。

### 文档
- 更新架构/运维/子系统网关文档，新增生产重建、发布流程与演示清理维护说明；许可证类型待用户确认。
