# 生产部署清单（5 套独立子系统）

本目录把原先只在运维机保存的生产部署脚本纳入版本控制，全部脚本已去除真实主机地址、域名与密钥；变量通过 `--domain`/环境变量或服务器 `.env` 注入。

## 拓扑与入口

| 子系统 | 公网域名（示例） | 本机回环端口 | 后端入口 |
| --- | --- | --- | --- |
| AAM 统一身份 | `aam.<domain>` | `127.0.0.1:8181` | `backend.aam_portal.main:app` |
| 应用与研发交付 | `dev.<domain>` | `127.0.0.1:8182` | `backend.dev_release_hub.main:app` |
| 发布审核与合规 | `audit.<domain>` | `127.0.0.1:8183` | `backend.release_audit_hub.main:app` |
| 基础设施与运维 | `infra.<domain>` | `127.0.0.1:8184` | `backend.infra_ops.main:app` |
| 可观测性与协同 | `obs.<domain>` | `127.0.0.1:8185` | `backend.obs_collab.main:app` |

旧统一平台根域 301 跳转到 `https://aam.<domain>`。Caddy 负责自动 HTTPS（ACME），证书自动续期；回环端口只在本机监听，公网仅开放 80/443 与受控 SSH。生产 compose 不含 Traefik（由 Caddy 反向代理），旧单体端口 `127.0.0.1:8000` 仅本机可访问。

## 文件

- `render_standalone_prod.py`：从仓库 `docker-compose.yml` 渲染生产 compose（移除 Traefik、回环端口、production 环境、AAM JWKS、`${VAR:?}` 密钥占位）与 `Caddyfile.new`。
- `Caddyfile.template`：域名占位符 `{{SUBDOMAIN}}`，5 个子域反代 + 根域 301。
- `deploy_standalone.py`、`update_env_standalone.py`、`verify_standalone_https.py`：部署/更新/HTTPS 校验辅助脚本（主机与域名需按实际环境通过参数或环境变量提供）。
- `demo_topup.py`、`run_demo_topup.py`、`verify_demo_data_https.py`：仅在单独授权的演示环境使用；**生产不执行演示数据注入**。清理演示数据请使用 `python -m backend.scripts.purge_demo_data`（默认 dry-run，先备份，显式设置 `OPS_DATABASE_URL`）。

生成的 `docker-compose.prod.<sha>.yml`、`Caddyfile.new`、源码 tar 包不提交到仓库。

## 渲染与上线

```bash
python deploy/prod/render_standalone_prod.py --domain example.invalid --sha <short-sha> --out deploy/prod
# 在上线前将渲染结果复制到服务器受控目录（例如 /opt/aether-ops），不要在仓库提交生成物
```

生产 `.env` 必须在服务器上生成并保持 `root:root 0600`，至少包含强随机 `OPS_SECRET_KEY`、`OPS_DATA_KEY`、`OPS_ADMIN_PASS`、`POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`OPS_METRICS_TOKEN`、4 个 `*_AAM_CLIENT_SECRET`；`OPS_ENV=production`、`OPS_SEED_DEMO=false`、`OPS_AAM_DEV_AUTO_APPROVE=false`、`OPS_AAM_REQUIRED=true`、`OPS_AAM_ALLOWED_EMAIL_DOMAINS` 限定为企业域。AAM 未启用自动同意。

## 备份与回滚

1. 发布前备份 PostgreSQL（`pg_dump` 或卷快照）、服务器 `.env`、当前 compose 与 Caddyfile；确认备份可恢复。
2. 保留上一版镜像与 compose 文件；升级失败时停止新栈，恢复上一版 compose/env 并 `docker compose up -d`。
3. 数据迁移只向前幂等；回滚应用版本前先评估新迁移列兼容性，必要时通过数据库备份恢复。
4. 证书续期：Caddy 自动管理 ACME；观察 `docker logs caddy` 或 systemd journal，确保 80/443 可达且域名解析稳定，不为测试方便关闭 HTTPS。

## 生产维护注意

- 仅在维护窗口执行数据清理，先备份；`purge_demo_data` 默认 dry-run，只删除精确识别集，真实资产（如 `aws`、`boke`）不在识别集。
- 单点退出/强制下线为最终一致：AAM 结束后其他系统在下一次 refresh 返回 401，最大延迟为 access token 寿命（默认 30 分钟）。
- 生产匿名访问 `/docs`、`/redoc`、`/openapi.json` 必须为 404。
