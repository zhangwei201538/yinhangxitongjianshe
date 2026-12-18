# 发布流程

## 版本号

- 后端版本来源：`pyproject.toml`（`version = "3.0.0"`）与 `backend/core/config.py` 的 `APP_VERSION`。
- 前端版本来源：`frontend/package.json`（`"version": "3.0.0"`）。发版前确认两处一致。

## 门禁

```bash
python -m pytest tests -q --cov=backend --cov-branch --cov-fail-under=75
cd frontend && npm ci && npm run type-check && npm test && npm run lint && npm run lint:css && npm run build
python deploy/local_subsystems.py --admin-pass '<强口令>'
python deploy/smoke_subsystems.py --local --admin-pass '<强口令>'
python -m backend.scripts.verify_audit_chain
```

- 完整前端格式化 `npm run format:check` 由反重力 A-3 格式化完成后启用；在合并前 CI 中保留注释步骤。
- CI 包含 backend、postgresql、frontend、redis、dependency-audit、smoke 六个 job。

## Tag 与快照

- **tag 仅在用户确认后执行**：`git tag -a v3.0.0 -m "AETHER-OPS 3.0.0"`，推送由用户确认目标远端后操作；不要在自动化脚本中自行 push。
- 发布归档：从确认后的提交导出源码归档并计算 SHA-256，记录到发布说明（GitHub 发布附件使用 SHA-256）。
- 本地 Git 使用 SHA-1 对象哈希；归档同步时同时记录提交 SHA-1 与归档 SHA-256，校验下载文件：`Get-FileHash <archive>.tar.gz -Algorithm SHA256`。
- 快照 tar 不包含 `.env`、`data/`、`deploy/prod/docker-compose.prod.*.yml` 等本地/生成文件。

## 远端现状（2026-12-18）

- `origin`（Gitea）`main` 当前记录为 `e043a81`，已明显落后于本地 `main`；推送前需由用户确认远端与分支策略，本文不代为 push。
- 生产部署清单见 `deploy/prod/README.md`；本仓库不自行添加 LICENSE，许可证类型待用户确认。
