# 生产部署清单（6 套独立子系统）

本目录把原先只在运维机保存的生产部署脚本纳入版本控制，全部脚本已去除真实主机地址、域名与密钥；变量通过 `--domain`/环境变量或服务器 `.env` 注入。

## 拓扑与入口

| 子系统 | 公网域名（示例） | 本机回环端口 | 后端入口 |
| --- | --- | --- | --- |
| AAM 统一身份 | `aam.<domain>` | `127.0.0.1:8181` | `backend.aam_portal.main:app` |
| 应用与研发交付 | `dev.<domain>` | `127.0.0.1:8182` | `backend.dev_release_hub.main:app` |
| 发布审核与合规 | `audit.<domain>` | `127.0.0.1:8183` | `backend.release_audit_hub.main:app` |
| 基础设施与运维 | `infra.<domain>` | `127.0.0.1:8184` | `backend.infra_ops.main:app` |
| 可观测性与协同 | `obs.<domain>` | `127.0.0.1:8185` | `backend.obs_collab.main:app` |
| ITSM 服务管理 | `itsm.<domain>` | `127.0.0.1:8186` | `backend.itsm_hub.main:app` |

旧统一平台根域 301 跳转到 `https://aam.<domain>`。Caddy 负责自动 HTTPS（ACME），证书自动续期；回环端口只在本机监听，公网仅开放 80/443 与受控 SSH。生产 compose 不含 Traefik（由 Caddy 反向代理）。新渲染默认剔除已弃用的 `aether-api` 单体：不再有 `127.0.0.1:8000` 端口，所有指向它的 `depends_on` 一并移除，`scheduler` 改为直接等待 `db`/`redis` 健康。只有显式传入 `--include-monolith` 逃生开关时才会保留单体（仅用于兼容排障，不通过新渲染投产验收）。

`deploy/prod/docker-compose.ha.yml` 标记为 **legacy-monolith** 高可用参考模板，使用 `aether-api-1`/`aether-api-2` 多副本与 `celery-worker-*`/`scheduler-*`。它不走 standalone 渲染器，不属于 default no-monolith render，也不代表六子系统 HA 已完成；默认生产渲染仍不包含 `aether-api`。

根目录 `start.sh` 与 `start.ps1` 是直接启动 `backend.main:app` 的 **legacy-monolith 本地兼容入口**，与生产 Compose 渲染是两条独立路径。它们用于兼容排障，不通过生产渲染验收，也不会改变默认生产渲染的无单体结果；六子系统本地验证使用 `deploy/local_subsystems.py`。

## 文件

- `render_standalone_prod.py`：从仓库 `docker-compose.yml` 渲染生产 compose（移除 Traefik 与弃用的 `aether-api`、回环端口、production 环境、AAM JWKS、`${VAR:?}` 密钥占位）与 `Caddyfile.new`。默认无单体；`--include-monolith` 是唯一保留开关。
- `Caddyfile.template`：域名占位符 `{{SUBDOMAIN}}`，6 个子域反代 + 根域 301。
- `deploy_standalone.py`、`update_env_standalone.py`、`verify_standalone_https.py`：部署/更新/HTTPS 校验辅助脚本（主机与域名需按实际环境通过参数或环境变量提供）。
- `demo_topup.py`、`run_demo_topup.py`、`verify_demo_data_https.py`：仅在单独授权的演示环境使用；**生产不执行演示数据注入**。清理演示数据请使用 `python -m backend.scripts.purge_demo_data`（默认 dry-run，先备份，显式设置 `OPS_DATABASE_URL`）。

生成的 `docker-compose.prod.<sha>.yml`、`Caddyfile.new`、源码 tar 包不提交到仓库。

## 渲染与上线

```bash
python deploy/prod/render_standalone_prod.py --domain example.invalid --sha <short-sha> --out deploy/prod
# 在上线前将渲染结果复制到服务器受控目录（例如 /opt/aether-ops），不要在仓库提交生成物
# 仅兼容排障时显式保留弃用单体（非默认，不通过生产渲染验收）：
# python deploy/prod/render_standalone_prod.py --domain example.invalid --sha <short-sha> --out deploy/prod --include-monolith
```

### 离线发布门禁（Gitea Actions）

`.gitea/workflows/deploy.yml` 在 push `main`（或手动触发）时执行真实可跑的离线验收，不触发 Coolify，也不执行远端部署：

1. `python -m backend.scripts.verify_compose_stack --mode standalone --dry-run` 校验仓库原始 compose/HA 契约；
2. `python deploy/prod/render_standalone_prod.py --domain ci.example.invalid --sha offline-acceptance --out deploy/prod` 生成默认无单体的生产 compose；
3. `python -m backend.scripts.prod_readiness_check --compose deploy/prod/docker-compose.prod.offline-acceptance.yml --format markdown` 对渲染结果做静态验收（YAML 可加载、无 `aether-api`、必需服务/回环端口/production 与 `OPS_SEED_DEMO=false`、敏感值无硬编码默认、依赖图可解析）。

安装依赖、校验、渲染与 readiness 任一步失败或缺少工具都会使作业返回非零，没有 secrets 判断、跳过分支或吞错。离线 readiness 没有生产数据库时，演示残留项明确输出 `unconfigured`；检查真实生产库或 `--strict` 阻断需在生产主机上执行不带 `--compose` 的检查。

### 演示数据残留自检

`python -m backend.scripts.prod_readiness_check --format markdown` 在原有 19 项检查之外输出 `demo_residue`（JSON 字段；Markdown 为「演示数据残留」小节）。它不删除数据，只在运行时惰性导入并调用 `purge_demo_data.collect_demo_counts(include_infra=True, include_obs=True)`，复用同一套精确识别集，覆盖核心、`infra_ops`、`obs_collab` 的演示样本；阶段 A 将 v38 工作流/事件/通知/主数据与 v39 ITSM MVP 的全部新表加入就绪检查表集合，缺失任一新表时明确输出 `unconfigured`，不会以不完整表集宣称通过；真实业务数据不在识别集。

- 检测到残留：状态 `warn`，报告列出总数与各识别集条数；非 strict 退出码仍只由硬失败决定，但报告明确标记“未就绪”，`--strict` 返回 1。
- 没有残留：状态 `pass`；检测执行异常：状态 `fail` 并阻断。
- 离线 `--compose` 验收或仅含审计表的测试库不会伪造结论：分别如实输出 `unconfigured` / `not_applicable`。
- 清理前先备份，维护窗口先 dry-run：`python -m backend.scripts.purge_demo_data --include-infra --include-obs`，核对计数后再显式加 `--yes` 精确删除。

生产 `.env` 必须在服务器上生成并保持 `root:root 0600`，至少包含强随机 `OPS_SECRET_KEY`、`OPS_DATA_KEY`、`OPS_ADMIN_PASS`、`POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`OPS_METRICS_TOKEN`、5 个依赖方 `*_AAM_CLIENT_SECRET`（含 `ITSM_AAM_CLIENT_SECRET`）；`OPS_ENV=production`、`OPS_SEED_DEMO=false`、`OPS_AAM_DEV_AUTO_APPROVE=false`、`OPS_AAM_REQUIRED=true`、`OPS_AAM_ALLOWED_EMAIL_DOMAINS` 限定为企业域。AAM 未启用自动同意。`update_env_standalone.py` 会为旧安装幂等补齐缺失的 `ITSM_AAM_CLIENT_SECRET`，并重建包含 `itsm` 的 CORS、登出回跳 origin 列表。

## 备份与回滚

1. 发布前备份 PostgreSQL（`pg_dump` 或卷快照）、服务器 `.env`、当前 compose 与 Caddyfile；确认备份可恢复。
2. 保留上一版镜像、compose 与旧 bundle；**回滚=使用旧 bundle 的 compose**（旧 bundle 自带的镜像、compose、env 与 Caddyfile），不要用新渲染脚本重建旧版本。新渲染默认不含 `aether-api` 只影响新 bundle，不影响旧 bundle 按原样回滚。升级失败时停止新栈，恢复旧 bundle 的 compose/env 并 `docker compose up -d`。
3. 数据迁移只向前幂等；回滚应用版本前先评估新迁移列兼容性，必要时通过数据库备份恢复。
4. 证书续期：Caddy 自动管理 ACME；观察 `docker logs caddy` 或 systemd journal，确保 80/443 可达且域名解析稳定，不为测试方便关闭 HTTPS。

## 生产维护注意

- 仅在维护窗口执行数据清理，先备份；`purge_demo_data` 默认 dry-run，只删除精确识别集，真实资产（如 `aws`、`boke`）不在识别集。
- 单点退出/强制下线为最终一致：AAM 结束后其他系统在下一次 refresh 返回 401，最大延迟为 access token 寿命（默认 30 分钟）。
- 生产匿名访问 `/docs`、`/redoc`、`/openapi.json` 必须为 404。
- **Prometheus targets 更新必须手动重启**：`deploy/prometheus.yml` 已从五个增加到六个静态目标（新增 `itsm-hub:8000`）。仅重新渲染或覆盖文件不会让运行中的 Prometheus 自动重载；在目标主机确认配置后执行 `docker compose -f /opt/aether-ops/docker-compose.yml restart prometheus`（或重启实际托管的外部 Prometheus 服务），再检查 `/api/v1/targets` 中六个子系统目标均为 `up`。这是 2026-12-19 生产变更中漏重启导致新 target 未采样的固化运维步骤。
- 生产回环端口固定为 `8181..8186`；`itsm-hub` 只绑定 `127.0.0.1:8186:8000`，公共入口仅由 Caddy 的 `itsm.<domain>` 转发。`verify_standalone_https.py` 与就绪循环均严格检查第六端口；反重力 ITSM dist 未交付前，ITSM 首页真实 HTTPS 验收会如实失败，构建并交付 `frontend/dist/itsm` 后再上线验收。
