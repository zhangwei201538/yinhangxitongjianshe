# 发布流程

## 版本号

- 当前目标版本：**3.1.0**。后端来源为 `pyproject.toml` 与 `backend/core/config.py` 的 `APP_VERSION`，变更记录标题见 `CHANGELOG.md`，三处已同步。
- 前端版本来源为 `frontend/package.json` 的 `version`，当前已同步为 `3.1.0`（`package-lock.json` 一致）；发版前确认前后端一致。
- 历史版本：v3.0.0 的上一次发版记录见 `CHANGELOG.md`，其前端/后端版本号均为 `3.0.0`，仅作历史参考。

## 门禁

```bash
python -m pytest tests -q --cov=backend --cov-branch --cov-fail-under=75
cd frontend && npm ci && npm run type-check && npm test && npm run lint && npm run lint:css && npm run build
python deploy/local_subsystems.py --admin-pass '<强口令>'
python deploy/smoke_subsystems.py --local --admin-pass '<强口令>'
python -m backend.scripts.verify_audit_chain
```

- 完整前端格式化 `npm run format:check` 已在 CI 的 `frontend` 作业中实际执行（`.github/workflows/ci.yml`）。
- CI 实测 **8 个作业**：`backend`、`postgresql`、`docker-build`、`frontend`、`e2e-smoke`、`redis`、`dependency-audit`、`smoke`；逐项步骤见 [README](../README.md#工程化门禁与测试)。
- GitHub 端另有与 `.gitea/workflows/deploy.yml` 同构的离线发布门禁 `.github/workflows/release-gate.yml`（push main 与手动触发，不改部署系统、不跳过步骤）。`ci.yml` 支持手动 `workflow_dispatch` 并以 `ci-${{ github.ref }}` 对同 ref 并发取消旧运行。

## Tag 与快照

- **tag 仅在用户确认后执行**：目标版本 3.1.0 的 `git tag -a v3.1.0 -m "AETHER-OPS 3.1.0"` 由发布负责人在合并后执行；推送前由用户确认目标远端，不在自动化脚本中自行 push。
- 发布归档：从确认后的提交导出源码归档并计算 SHA-256，记录到发布说明（GitHub 发布附件使用 SHA-256）。
- 本地 Git 使用 SHA-1 对象哈希；归档同步时同时记录提交 SHA-1 与归档 SHA-256，校验下载文件：`Get-FileHash <archive>.tar.gz -Algorithm SHA256`。
- 快照 tar 不包含 `.env`、`data/`、`deploy/prod/docker-compose.prod.*.yml` 等本地/生成文件。

## 远端与发布边界

- 远端名称与同步进度不是固定发布契约。发布负责人应在每次发版前核对 `git remote -v`、目标分支和对象格式；本地检出使用 SHA-1 时，若目标远端是 SHA-256 对象格式的独立快照历史，则从确认的本地提交导出树并在目标仓库追加快照提交，不直接推送不兼容历史。
- tag、push 与生产部署均需由用户和发布负责人确认后执行；交付报告应记录实际提交、目标远端与执行结果，不使用轮次快照代替发布状态。
- 生产部署清单见 `deploy/prod/README.md`；本仓库不自行添加 LICENSE，许可证类型待用户确认。
