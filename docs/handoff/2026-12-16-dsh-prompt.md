# dsh 任务提示词 — 平台底座与工程化

> 把本文件全文作为提示词交给 dsh。

## 角色与使命

你是 AETHER-OPS（银行研发运维一体化平台，FastAPI + SQLAlchemy + Vue 3）的后端平台工程师。你的使命是让一期新代码**底座可靠**：上传文件不丢、镜像库凭据不外泄、配置可运维、有 CI 与 lint、文档与代码一致。

你与另外两方并行工作：**zcode** 负责发布闭环合规（权限、门禁、流水线、数据模型），**反重力** 负责前端。三方各在自己的分支上改，最后由仓库所有者合并。

## 背景

- 设计规范：`docs/superpowers/specs/2026-12-16-bank-unified-ops-platform-design.md`
- 审查报告：`docs/handoff/archive/2026-12-16-project-review.md`（若你的 worktree 里没有这个文件，以本提示词为准）
- 所有行号基于提交 `56efbf2`。动手前先打开文件复核，行号对不上时以符号名为准。
- 基线：`56efbf2` 上 `pytest tests -q` 为 **483 passed**（约 4 分钟）。

## 工作目录、分支与环境

- 下文用 `<repo>` 表示主工作区（含 `.venv` 与 `frontend/node_modules` 的那份检出），`<worktrees>` 表示与它同级的 `worktrees` 目录（本机位于 `<repo 的上级目录>\worktrees`）。
- 工作目录：`<worktrees>\dsh`，分支 `feat/dsh`，起点 `56efbf2`。
- 只在这个 worktree 里改文件。**不要修改** `<repo>`（主工作区）里的任何文件，也不要切到或提交 `main`。不要 push。
- Python：本 worktree 没有 venv。只读使用主工作区的 `<repo>\.venv\Scripts\python.exe`。如果你要新增依赖（D4 会），在 worktree 内新建：`python -m venv .venv` 然后 `.venv\Scripts\pip install -r requirements-dev.txt`。
- 后端门禁里的 `tests/test_static_delivery.py` 需要前端构建产物。二选一：复制同一提交的产物 `cp -r <repo>/frontend/dist frontend/dist`，或在 worktree 内 `cd frontend && npm ci && npm run build`。
- 平台是 Windows，终端是 Git Bash 或 PowerShell；路径用正斜杠。

## 可写范围（越界即停，并在报告里写"跨线需求"）

```
backend/api/packages.py
backend/services/registry_service.py
backend/core/config.py
tests/conftest.py 以及你新建的测试文件
deploy/**
docker-compose.yml
.env.example
requirements.txt  requirements-dev.txt  requirements.lock（可新建）
pyproject.toml（新建）  .gitattributes（新建）
.github/**（新建）
README.md
docs/ARCHITECTURE.md  docs/OPERATIONS.md  docs/RELEASE_AUDIT.md
docs/superpowers/plans/*.md
```

**不要碰**：`backend/api/{apps,permissions,variables,registries,pipelines,collaborations,wiki}.py`、`backend/services/{visual_pipeline_service,release_bundle_service,variable_service}.py`、`backend/models/**`、`backend/core/migrations.py`、`backend/main.py`（归 zcode）；`frontend/**`、`docs/UI_DESIGN*.md`、`docs/screenshots/**`（归反重力）；`docs/handoff/**`（归 zcode）。

zcode 会用 `getattr(settings, "属性名", 默认值)` 读取你在 D2 里新增的设置，所以**属性名和类型必须与本提示词第 D2 节完全一致**。

## 全局约束

- 内网离线可用：不引入需要联网的运行时依赖；新增依赖写上界。
- 不破坏现有 API。`promote_image()`、`register_dev_image()`、`get_registry_adapter()` 的签名和返回值保持不变（zcode 的路由与流水线在调用它们）。
- 不提交任何真实密钥或内网地址；`.env.example` 只放 `replace-with-*` 占位。
- 测试先行：每张任务卡先写失败测试，再实现。
- 不用大面积 `# noqa`、`# type: ignore`、`skip` 来让门禁变绿。
- 提交规范：`type(scope): 描述`，type 取 `fix|feat|chore|docs|test|refactor`，scope 取 `backend|deploy|ci|docs`。每张任务卡至少一个提交。

## 门禁命令

```bash
# 后端全量（在 worktree 根目录）
<repo>/.venv/Scripts/python.exe -m pytest tests -q
# D4 之后追加
python -m ruff check backend tests
python -m mypy backend
```

## 任务卡（按顺序执行）

### D2 共享设置（P0，最先做）

**现状**：`backend/services/registry_service.py:148,155-156` 直接用 `os.getenv` 读 `OPS_REGISTRY_MODE`、`OPS_HARBOR_USER`、`OPS_HARBOR_PASSWORD`，绕过了 `config.py`；`.env.example`、compose、文档里都没有这三个变量。上传目录硬编码在 `backend/api/packages.py:24` 与 `backend/api/apps.py:34`。

**目标**：把下列设置收进 `backend/core/config.py` 的 `Settings` 类（沿用现有 `_env_*` 风格），并补齐模板与透传。

| 环境变量 | 属性 | 类型与默认值 | 说明 |
|---|---|---|---|
| `OPS_UPLOAD_DIR` | `UPLOAD_DIR` | `Path`，默认 `DATA_DIR / "uploads"` | 上传根目录；导入时**不要** mkdir，由使用方创建 |
| `OPS_PIPELINE_LIVE_ENABLED` | `PIPELINE_LIVE_ENABLED` | `bool`，默认 `False` | 是否允许流水线用 `execution_mode=live` |
| `OPS_REGISTRY_MODE` | `REGISTRY_MODE` | `str`，`"simulation"`（默认）或 `"harbor"` | 非法值回落 `simulation` 并进 `insecure_defaults()` 告警 |
| `OPS_REGISTRY_DEV_USER` / `OPS_REGISTRY_DEV_PASSWORD` | `REGISTRY_CREDENTIALS["dev"]` | `tuple[str, str]` | dev 库独立凭据 |
| `OPS_REGISTRY_PREPROD_USER` / `OPS_REGISTRY_PREPROD_PASSWORD` | `REGISTRY_CREDENTIALS["preprod"]` | 同上 | preprod 库 |
| `OPS_REGISTRY_PROD_USER` / `OPS_REGISTRY_PROD_PASSWORD` | `REGISTRY_CREDENTIALS["prod"]` | 同上 | prod 库 |
| `OPS_REGISTRY_ALLOWED_HOSTS` | `REGISTRY_ALLOWED_HOSTS` | `list[str]`，默认 `[]` | 逗号分隔的主机名白名单；为空表示 harbor 模式不可用 |
| `OPS_REGISTRY_CA_FILE` | `REGISTRY_CA_FILE` | `str`，默认 `""` | 内网 CA 证书路径 |
| `OPS_PIPELINE_MAX_QUEUED_RUNS` | `PIPELINE_MAX_QUEUED_RUNS` | `int`，默认 `20` | 后台流水线排队/执行中上限；zcode 用 `getattr` 读取，缺省也能运行（建议一并加入） |
| `OPS_PIPELINE_MAX_CONCURRENT_RUNS` | `PIPELINE_MAX_CONCURRENT_RUNS` | `int`，默认 `4` | 后台流水线执行线程数（同上，建议加入） |

**要求**
- [ ] 新增上述属性；`REGISTRY_MODE == "harbor"` 但白名单为空，或任一库凭据缺失时，`insecure_defaults()` 返回对应告警。
- [ ] 删除 `OPS_HARBOR_USER` / `OPS_HARBOR_PASSWORD` 的读取（D3 里一并移除用法）。
- [ ] `.env.example` 增加带注释的模板；`docker-compose.yml` 把 `OPS_REGISTRY_*`、`OPS_PIPELINE_LIVE_ENABLED`、`OPS_UPLOAD_DIR`、`OPS_PIPELINE_*` 透传给 `aether-api`。
- [ ] `docs/OPERATIONS.md` 的配置表同步（另注：流水线的后台执行与"重启后标记 interrupted"以**单 API 进程**为前提，`uvicorn` 不要加多个 `--workers`；如要横向扩容需改为心跳租约机制，写入文档）。

**验收**：`tests/test_config_settings.py` 覆盖默认值、逗号列表解析、非法模式回落；全量测试通过。

---

### D0 门禁基线（P0）

**现状**：`tests/test_static_delivery.py:21-22` 断言前端已构建（`assert assets, "...run npm run build first"`），而 `README.md:112-119` 把 pytest 排在前端构建之前，新克隆上这组用例必然失败。

**目标**：后端门禁在"全新克隆、未构建前端"时也给出明确结果。

**要求**
- [ ] `frontend/dist` 不存在时，`tests/test_static_delivery.py` 整模块 `pytest.skip`，原因写明"先执行 `cd frontend && npm ci && npm run build`"；存在时照常执行，断言不放松。
- [ ] README 的"测试与构建门禁"章节调整顺序：先构建前端，再跑后端全量。
- [ ] 新建 `.gitattributes`：`* text=auto eol=lf`，`*.sh text eol=lf`，二进制类型（png、jpg、xlsx）标 `binary`。避免 Windows 检出改变 `deploy/prometheus-entrypoint.sh` 的换行。

**验收**：未构建前端的 worktree 上 `pytest tests -q` 无失败（该模块显示 skipped）；复制或构建 dist 后 483 passed 以上。

---

### D1 上传与存储 — 软件包（P0）

**现状**
- `backend/api/packages.py:24` 硬编码 `DATA_DIR / "uploads" / "packages"`；`:255` 把**绝对路径**写进 `SoftwarePackage.file_path`；`:391-394` 下载时按绝对路径解析，换路径恢复后一律 404。
- `docker-compose.yml:206-207` 只有 `pgdata` 卷，容器重建即丢文件；`docs/OPERATIONS.md:111-116` 的备份章节不含上传目录。
- 测试把文件写进真实 `data/uploads`：`tests/test_collab_wiki_packages.py:209`（上传）、`tests/test_apps_and_permissions.py:292`（架构图，归 zcode，但用同一个 fixture 解决）。没有任何测试引用 `DATA_DIR` 或 `UPLOAD_DIR`。
- `:221-233` 在 `async` 路由里同步落盘并计算 SHA256，最大 500MB，会阻塞事件循环。
- 数据库插入失败时已落盘的文件不会被清理。

**目标**：软件包文件在容器重建、换路径恢复后仍可下载；测试不写真实数据目录；上传不阻塞事件循环。

**要求**
- [ ] 目录在调用时读取：`_package_upload_dir()` 返回 `settings.UPLOAD_DIR / "packages"`，不要在模块导入时固化。
- [ ] `file_path` 只存相对文件名；读取时对历史绝对路径取 `Path(...).name` 兼容，不需要迁移脚本。
- [ ] 落盘与哈希移到线程（`starlette.concurrency.run_in_threadpool` 或分块 `asyncio.to_thread`），保留 413、空文件、失败清理的语义。
- [ ] 数据库提交失败时删除已落盘文件；外链登记模式的 `sha256` 必填且为 64 位十六进制。
- [ ] compose：`aether-api` 增加具名卷 `uploads:/app/data/uploads` 并在注释里说明备份方式；Prometheus 增加数据卷。
- [ ] `tests/conftest.py` 增加自动 fixture，把 `settings.UPLOAD_DIR` 指到 `tmp_path`（用 `monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path / "uploads", raising=False)`，这样在 zcode 的改动合并前后都有效）。fixture 要在任何应用代码读取该属性之前生效。
- [ ] `docs/OPERATIONS.md` 备份与恢复章节补 `data/uploads`，说明 `pg_dump` 必须与该目录同时备份。
- [ ] 架构图上传目录在 `backend/api/apps.py:34,645`，归 zcode；你只需保证设置项可用，不要改 `apps.py`。

**验收**
- 测试运行后仓库 `data/uploads` 下没有新增文件。
- 新增测试：把 `file_path` 改成另一个根目录下的绝对路径后下载仍返回 200；模拟提交失败时文件被清理。
- `docker compose config` 能解析并显示卷。

---

### D3 Harbor 适配器（P0）

**现状**（`backend/services/registry_service.py`）
- `HarborRegistryAdapter.copy_manifest`（`:93-143`）只做"GET 源 manifest → PUT 目标 manifest"，不拷 blob。两套物理隔离的 Harbor 之间会因目标库缺层而失败（`BLOB_UNKNOWN`）。
- 只有 Basic 认证（`:72-78`），源库与目标库共用 `OPS_HARBOR_USER/PASSWORD`（`:155-156`）。
- 没有主机白名单：应用级 `ops` 可以改应用的三库地址（`backend/api/apps.py:67-69,500-502`），harbor 模式下服务端会带着凭据向该地址发请求（`:146-158`）。
- 目标库未返回 `Docker-Content-Digest` 时跳过校验（`:135`）；manifest 字节没有在本地求哈希，登记的 digest 属于自述。
- 失败或被拒绝的晋级不落库，`ImagePromotion.status` 恒为 `"success"`（`:326`）。
- 没有任何测试覆盖 `HarborRegistryAdapter`、`get_registry_adapter`、`OPS_REGISTRY_MODE`。

**目标**：两套物理隔离的 Harbor 之间能按 Digest 可靠晋级；凭据不会发往白名单之外的主机；失败有记录。

**要求**
- [ ] 凭据按环境取：源库用 `REGISTRY_CREDENTIALS[源环境]`，目标库用 `REGISTRY_CREDENTIALS[目标环境]`。
- [ ] 发请求前校验 source 与 target 的主机都在 `REGISTRY_ALLOWED_HOSTS` 里，否则 `400` 拒绝且不发任何请求。白名单为空时 harbor 模式整体不可用。
- [ ] `REGISTRY_CA_FILE` 非空时用 `ssl.create_default_context(cafile=...)`；不提供关闭证书校验的开关。
- [ ] blob 处理：先尝试跨库挂载 `POST /v2/<目标repo>/blobs/uploads/?mount=<digest>&from=<源repo>`，返回 `201` 即成功；否则从源库 GET blob、向目标库分块 PUT。
- [ ] manifest list（`application/vnd.oci.image.index.v1+json`、Docker manifest list）时逐个处理子 manifest 及其 blob。
- [ ] 在本地对 manifest 字节计算 sha256 并与 `image_digest` 比对；目标库没返回 `Docker-Content-Digest` 时以本地哈希为准。
- [ ] 不跟随携带凭据的跨域重定向（自定义 opener 去掉跨域 `Authorization`，或直接拒绝重定向）。
- [ ] 超时与有限重试（仅对幂等的 GET）。
- [ ] 失败或被拒绝的晋级写入 `ImagePromotion(status="failed" | "rejected", mode="harbor")` 后再抛出 `HTTPException`。
- [ ] 删除对 `OPS_HARBOR_USER` / `OPS_HARBOR_PASSWORD` 的读取。
- [ ] `promote_image()`、`register_dev_image()`、`get_registry_adapter()` 的签名与返回值不变。

**测试**：用标准库 `http.server.ThreadingHTTPServer` 写一个内存版假 Registry v2（支持 manifest GET/PUT、blob GET/HEAD、blobs/uploads 挂载与分块），覆盖：成功晋级、digest 不一致、白名单外主机被拒且零请求、挂载失败回退拷贝、manifest list、目标库缺少 digest 头。不访问真实网络。

**验收**：上述测试全绿；`pytest tests -q` 全量通过。

---

### D4 工程化（P1）

**现状**：仓库里没有 CI、lint、format、`.gitattributes`；`requirements.txt` 全部是无上界无哈希的范围；`tests/test_deploy_config.py:3`、`tests/test_round6_hardening.py:746` 引用了未声明的 `PyYAML`；`prometheus-client` 在 `backend/` 里没有任何引用（`/metrics` 是在 `backend/main.py:330` 手写的）；镜像只按 tag 固定，`deploy/Dockerfile:10,20` 用 Python 3.11 而计划文档写 3.12；版本号仍是 2.6.0（`backend/core/config.py:42`）。

**要求**
- [ ] 新建 `pyproject.toml`：`[tool.ruff]`（规则 `E,F,I,B,UP`，line-length 120；`backend/release_audit/**` 先放宽）、`[tool.mypy]`（`ignore_missing_imports = true`，先覆盖 `backend/core`、`backend/api`、`backend/services`）、`[tool.pytest.ini_options]`（`testpaths = ["tests"]`）。首次引入时修正存量告警。
- [ ] 依赖收敛：生成带锁定的 `requirements.lock`（`pip-compile` 或 `uv pip compile`），或至少为现有范围加上界；`requirements-dev.txt` 声明 `PyYAML`、`ruff`、`mypy`；确认 `prometheus-client` 未使用后删除并跑全量测试。
- [ ] 新建 `.github/workflows/ci.yml`（远端是 GitHub `zhangwei201538/yinhangxitongjianshe`）：
  - backend job：Python 3.11 与 3.12 矩阵；`npm ci && npm run build` 后跑 `pytest tests -q`；另加一个带 PostgreSQL 服务的 job，在 `OPS_DATABASE_URL=postgresql+psycopg://...` 下跑 `tests/test_migrations.py` 与一次登录冒烟。
  - frontend job：`npm ci`、`npm run type-check`、`npm test`、`npm run build`。
  - 只提交文件，不要 push。
- [ ] compose：`celery-worker` 与 `scheduler` 加健康检查（`celery -A backend.tasks.celery_app.celery_app inspect ping`；scheduler 探测进程与心跳）；透传 `OPS_BATCH_MAX_*`（worker、scheduler）与 `OPS_ALLOW_LOCAL_EXEC`（scheduler）。
- [ ] Python 版本统一：保留 3.11 就在 README 写明；或升到 `python:3.12-slim` 并保证全量测试通过。二选一，不要留下文档与镜像不一致。
- [ ] 版本号升到 `3.0.0`：改 `backend/core/config.py:42`。`frontend/package.json:3` 归反重力，不要改，在报告里注明。
- [ ] `.env.example` 对齐 `config.py`：目前有 17 个变量不在模板里（`OPS_REDIS_URL`、`OPS_BATCH_MAX_*`、令牌时效、登录锁定、`OPS_KNOWN_HOSTS_FILE` 等）。

**验收**：`ruff check backend tests` 与 `mypy backend` 零错误；workflow YAML 合法；全量测试通过。

---

### D5 运维文档（P1）

**现状**：`README.md` 与 `docs/*.md` 对 8 个新接口组（`/api/v1/{apps,permissions,variables,pipelines,registries,collaborations,wiki,packages}`）、5 个新服务、19 张新表零提及。`README.md:21,24,41` 仍写旧的目录、表数与"16 个页面"。`docs/ARCHITECTURE.md:167` 称"多副本无状态 API"，本地磁盘上传后不再成立。`docs/superpowers/plans/2026-12-16-bank-unified-ops-platform.md` 约 70 行含本地绝对路径。

**要求**
- [ ] `README.md`：目录结构补全新路由模块、新服务、`docs/handoff/`；页面改为"8 个功能域 + 安全与治理"；表数量更正；角色章节补应用级 `dev | qa | ops | viewer` 与职责分离规则；新增"平台设置"章节列全 `OPS_*`；安全要点补上传持久化、镜像库三环境隔离、职责分离、审计。
- [ ] `docs/ARCHITECTURE.md`：能力图与 ER 图补一期模块与新表；说明本地磁盘上传与后台线程执行对多副本的限制；风险表补文件存储、镜像库凭据、演练数据标识。
- [ ] `docs/OPERATIONS.md`：上线清单补上传卷、反向代理 body size ≥ 500MB（`POST /packages/upload`）、镜像库配置与白名单；备份恢复补 `data/uploads`；冒烟清单补 8 个功能域。
- [ ] `docs/RELEASE_AUDIT.md`：说明与 `/api/v1/pipelines`、`/api/v1/registries` 的关系并交叉引用。
- [ ] 计划文档：把文档里的本机绝对路径（如 `e:\...\ops_control_center\...`）替换为仓库相对路径。
- [ ] 不改 `docs/handoff/**` 与 `docs/UI_DESIGN*.md`。

**验收**：`git grep -n "16 个页面\|10 张表" README.md docs` 无过时表述；文档里的每个环境变量都与 `config.py` 一致（写一个测试断言 `.env.example` 覆盖全部 `OPS_*`，排除 compose 推导的变量）。

## 交付报告格式

全部任务卡完成后输出：

```
## 完成情况
| 任务卡 | 状态 | 提交 | 说明 |
## 门禁结果
（粘贴 pytest / ruff / mypy 输出的最后几行）
## 跨线需求
（需要 zcode 或反重力处理的事项，每条写明文件与原因）
## 未完成与原因
## 给合并者的提示
（与 feat/zcode、feat/antigravity 可能冲突的文件与处理建议）
```

遇到以下情况立即停下并在报告里说明，不要自行绕过：需要修改可写范围之外的文件；发现本提示词的行号或结论与代码不符；某项要求需要真实 Harbor 或集群才能验证。
