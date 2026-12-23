# 发布审核与标准化交付

> **历史快照（v3.0.0，2026-12-16）**：本文「v3.0.0 发布审计」章节保留当时分支的实测数字（516 passed、mypy 1 source file、798 处 Column 告警等），不代表当前 3.1.0 门禁现状；最新结果以 `CHANGELOG.md` 与最新 CI/pytest 门禁为准。

发布审核模块已合并进 AETHER-OPS，共用统一登录、JWT/刷新会话、RBAC、审计日志与数据库（SQLite / PostgreSQL）。模块当前包含八个独立页面，并支持按应用与投产日期隔离的 CMC 变量、可视化 PaaS 流水线、模测/生产标准流水线、投产文档审批与批量机部署。

## v3.0.0 发布审计

本节陈述 `feat/dsh` 分支上真实落盘的实现与已验证结果；未在本分支完成或仍需目标环境确认的部分单列在「已知限制与后续项」。

### 覆盖范围与风险控制

| 工作项 | 风险控制内容 | 实现/验证载体 |
| --- | --- | --- |
| **D2 共享设置** | 上传根、live 流水线开关、Registry 模式、三库独立凭据、主机白名单、CA 路径全部收进 `Settings`；非法 Registry 模式回落 `simulation` 并进 `insecure_defaults()`；`harbor` 模式白名单为空或任一环境凭据缺失均产生启动告警 | `backend/core/config.py`、`.env.example`、`docker-compose.yml`、`docs/OPERATIONS.md`、`tests/test_config_settings.py` |
| **D0 门禁基线** | `frontend/dist` 不存在时 `tests/test_static_delivery.py` 整模块 skip 并写明构建命令；README 改为先构建前端再跑后端；`.gitattributes` 固定 LF 与二进制类型 | `tests/test_static_delivery.py`、`README.md`、`.gitattributes` |
| **D1 上传存储** | 上传根按调用时读取 `settings.UPLOAD_DIR`；数据库只存相对文件名，历史绝对路径按 basename 兼容；流式读/哈希/写盘移入工作线程并以 `.part` + `os.replace` 原子落位；413/400 语义保留、失败清理、提交失败删文件；外链登记强制 64 位十六进制 SHA256；Compose 增加 `uploads` 卷，pytest 全量重定向 `UPLOAD_DIR` | `backend/api/packages.py`、`tests/conftest.py`、`tests/test_upload_storage.py`、`docker-compose.yml`、`docs/OPERATIONS.md` |
| **D3 Harbor 适配** | 主机白名单逐请求复验（空表 400 fail closed）；明文 HTTP 仅回环且须在白名单；禁止 userinfo/控制字符/query/fragment；`REGISTRY_CA_FILE` 强制证书与主机名校验；不跟随 3xx、禁用环境代理、仅幂等 GET 有限重试；源/目标各用独立凭据槽；manifest 本地 sha256 强校验；索引递归（深度上限、环检测）与子 manifest/blob 复制；blob 先试 cross-repo mount、失败回退流式复制并校验；成功/失败/拒绝晋级都落 `ImagePromotion`（`success`/`failed`/`rejected`，`mode=harbor`） | `backend/services/registry_service.py`、`tests/test_harbor_adapter.py` |
| **D4 工程化** | `pyproject.toml` 固化 Ruff(`E/F/I/B/UP`, 120)/mypy/pytest；运行时依赖全部加上界；`requirements-dev.txt` 增加 PyYAML、ruff、mypy；CI 三作业（Python 3.11/3.12 矩阵、PostgreSQL 16 迁移+登录冒烟、Node 22 前端）；Worker 与 Scheduler 健康检查（Scheduler 增加心跳文件）；API/Worker/Scheduler 透传 `OPS_BATCH_MAX_*`、`OPS_ALLOW_LOCAL_EXEC`；应用版本 `3.0.0`；`.env.example` 对齐全部 `OPS_*` | `pyproject.toml`、`requirements*.txt`、`.github/workflows/ci.yml`、`docker-compose.yml`、`deploy/schedule_healthcheck.py`、`backend/scheduler.py`、`backend/core/config.py`、`tests/test_engineering_contract.py`、`tests/test_scheduler_healthcheck.py` |
| **D5 文档** | README 补齐新路由/服务/表、八个功能域、应用级角色与 SoD、全量 `OPS_*`「平台设置」章节；ARCHITECTURE 补能力与 ER、`多副本限制`、文件存储/镜像库凭据/演练数据风险；OPERATIONS 补上传卷、>500MB body、Harbor 前置、`data/uploads` 备份、八域冒烟；计划文档去除本机绝对路径 | `README.md`、`docs/ARCHITECTURE.md`、`docs/OPERATIONS.md`、`docs/RELEASE_AUDIT.md`、`docs/superpowers/plans/2026-12-16-bank-unified-ops-platform.md` |

### 门禁命令与实测结果

```bash
# 后端（仓库根目录，激活 Python 环境后；ruff/mypy 在 .venv 未装时可用同版本二进制）
ruff check backend tests
mypy                       # 校验 pyproject.toml 的模块清单
python -m pytest tests -q

# 前端
cd frontend && npm ci && npm run type-check && npm test && npm run build
```

本分支实测：`ruff check backend tests` → `All checks passed!`；`mypy` → `Success: no issues found in 1 source file`；`pytest tests -q` → `516 passed, 17 warnings`（约 4 分 21 秒）。`mypy backend` 全树尚未通过，原因见「已知限制与后续项」。

### 已知限制

- **Harbor 非跨库事务**：失败可能已在目标库留下部分 blobs、子 manifest 或未定稿会话；平台记录失败/拒绝流水且不写目标 `ImageRecord`，但不回滚远端对象，重试依赖 Registry 对同 digest 的幂等性。
- **Harbor 校验边界**：推送后不回读目标，只信 2xx 与可选 `Docker-Content-Digest`；未做 DNS pinning，边界依赖白名单 + HTTPS + 逐 URL 复验 + 禁代理 + 不跟随重定向。blob 回退复制在 >8MB 后落临时盘，需保证临时目录容量。
- **上传一致性**：文件与 DB 非同一事务，必须成对备份恢复；旧绝对路径仅支持“仍在当前根内”或旧布局 `.../<packages|architecture>/<basename>` 回退，其它外部路径/缺失返回 404。
- **架构图上传**：`backend/api/apps.py` 按请求读取 `settings.UPLOAD_DIR` 派生 `architecture/`，新记录写相对文件名并在工作线程以 `.part` + `os.replace` 原子落位；旧绝对路径按受控 basename 兼容；单测统一使用 `tmp_path`。
- **未构建前端时的 skip 语义**：`frontend/dist` 不存在时静态交付模块整体 skip（不算通过）；已构建时 14 个断言全部执行。

### 已知限制与后续项

1. `OPS_PIPELINE_LIVE_ENABLED` 在 `backend/api/pipelines.py` 与 `backend/services/visual_pipeline_service.py` 双重门禁：默认关闭时创建/更新/触发 `live` 返回 403；仅显式开启才放行，不代表外部部署环境已具备条件。
2. `mypy backend` 全树 798 处告警全部来自 `backend/models/**` 的旧式 `Column(...)` 声明；需先把模型迁移到 `Mapped[...]`，才能把 `backend/core`、`backend/api`、`backend/services` 纳入门禁。当前 `mypy` 校验 `pyproject.toml` 配置清单。
3. `requirements.lock` 未生成：本机离线无法解析全新依赖图（uv/pip 缓存缺包），故改为全部依赖加上界；有网络的环境可用 `uv pip compile requirements.txt -o requirements.lock` 生成并纳入 CI。
4. 前端构建产物未纳入版本库；CI 后端作业先执行 `npm ci && npm run build` 生成 `frontend/dist` 再跑 pytest，本地需同样先构建以执行完整静态交付断言。

## 页面与路由

| 路由 | 功能 | 写权限 |
| --- | --- | --- |
| `/release-audit/pipelines` | 可视化 PaaS 流水线：Git 提交、构建、测试部署、发布审核、投产审批、生产部署 | operator 记录流水线 |
| `/release-audit/standard-pipelines` | 标准化流水线：模测/生产分开；手动点击部署；单独「投产文档审批」标签 | 部署 operator；创建模板/审批 admin |
| `/release-audit/batch-deploy` | 批量机部署：选择 CMDB 主机或手填主机名，逐台展示进度 | operator |
| `/release-audit/assets` | CMC/etcd、ZK、Kafka、NOS、NAS、SLB、F5、域名资产 | operator 保存，admin 删除 |
| `/release-audit/audit` | 按应用 + 投产日期上传部署/参数文档并执行审核 | operator |
| `/release-audit/history` | 历史审核摘要、Diff/Trace/报告详情 | 只读 |
| `/release-audit/knowledge` | 发布规范库、RAG 混合检索测试 | operator 新增，admin 删除 |
| `/release-audit/settings` | 发布审核 LLM 配置与 API Key 掩码管理 | admin |

## 应用与投产日期隔离（CMC 变量）

CMC 和其他测试环境资产的身份为：

`category + service_name(应用) + release_date(投产日期) + item_key`

- 资产页支持按分类、应用、投产日期筛选；新增/编辑必须填写应用和投产日期。
- 发布审核按应用 + 投产日期只加载对应资产；该日期下没有资产时直接判为证据缺失并阻断。
- 变更历史也按同一应用 + 投产日期隔离；连接池倍数、Kafka 分区等历史规则只读取同日期数据。
- 流水线与审核记录都保存 `release_date`；审核关联流水线时，流水线日期必须与审核日期一致。
- 适配旧数据：迁移 008/009 将原资产/历史复制到带日期的新表（旧记录日期为空），并为流水线与审核记录补充日期列。

## 可视化 PaaS 流水线

`/release-audit/pipelines` 的表格选择某条流水线后显示六阶段流：

1. Git 提交：显示 commit id
2. 构建打包：显示分支
3. 测试环境部署：读取 `paas_status`
4. 发布审核：匹配该流水线最近审核（PASS / WARN / BLOCK）
5. 投产审批：匹配同应用 + 日期的最近投产审批
6. 生产部署：匹配同应用 + 日期的最近生产标准流水线部署

阶段用完成、进行中、待执行、需复核、阻断五种状态展示，没有运行中的动画。

## 标准化流水线

- **模测标准流水线**：默认包含「应用变更」「中间件变更」两类，无需投产审批，operator 可直接点击「立即部署」。
- **生产标准流水线**：默认包含「应用投产」「中间件投产」两类，必须有同应用 + 同投产日期的已通过投产文档审批，且「投产审批」会作为已完成阶段出现在部署流程开头。
- 每个部署 run 记录模板快照、阶段状态、开始/完成时间、执行人、审批单号和日志。
- 进度由服务端按阶段时长和开始时间推导，前端轮询展示；不需要额外 worker，多 Worker 读取结果一致。
- 生产部署缺少审批时 API 返回 409；模测部署不受审批限制。

默认标准模板在启动时作为参考配置补齐（幂等），模测与生产严格分开，不共用同一条流水线。

## 投产文档审批

`/release-audit/standard-pipelines` 页面内有独立的 **投产文档审批** 标签：

- operator 可填写标题和投产文档内容并提交，状态为 `pending`。
- 只有 admin 可以通过或驳回；可填写审批意见。提交人与审批人可为同一管理员（单机演示可用，如企业要求双人复核可在服务层追加分离约束）。
- 审批记录包含应用、投产日期、提交人、审批人、意见和时间，并写入统一 `RELEASE` 审计日志。
- 生产标准流水线与生产批量部署只使用同应用 + 同投产日期下最新的 `approved` 记录。

## 批量机部署

`/release-audit/batch-deploy`：

- 选择应用、投产日期、模测或生产环境。
- 目标主机可从 CMDB 多选，也可手动填写主机名/IP（每行或逗号分隔）；至少一台主机。
- 模测批次直接可触发；生产批次要求同应用 + 同日期存在已通过的投产文档审批。
- 服务端按主机顺序推导状态（排队中 → 部署中 → 成功），前端轮询展示进度和逐台结果。
- 当前为集群批量编排模拟：目标主机、批次、结果、状态和审批关联均真实落库，实际主机命令执行尚未接入。

## 确定性审核与 LLM

- 审核结论以确定性 Diff、证据完整性检查和结构化红线 01-06 为底线。
- 证据缺失（应用/日期下无资产、文档为空、文档冲突）直接阻断；仅缺少一份文档时至少警告。
- 大模型只认首行精确 `[VERDICT:PASS|WARN|BLOCK]`，且必须成功调用至少一个目标应用 + 投产日期的环境核对工具；模型只能提升风险等级，不能降低确定性结论。
- LLM 调用异常、坏响应或工具步数耗尽时自动回落确定性审核。
- LLM API Key 不回显；页面留空保持原 Key，使用清除开关删除。

## RBAC 摘要

| 操作 | viewer | operator | admin |
| --- | --- | --- | --- |
| 查看资产、流水线、标准流水线、部署进度、审批、审核记录 | 允许 | 允许 | 允许 |
| 保存资产、记录流水线、新增规范、执行审核、提交投产文档 | 403 | 允许 | 允许 |
| 模测标准流水线部署、批量机部署（有生产审批时含生产批次） | 403 | 允许 | 允许 |
| 删除资产/规范、读取/修改 LLM 设置、审批投产文档、创建标准模板 | 403 | 403 | 允许 |

写操作都写入统一审计日志，模块名为 `RELEASE`。

## 主要数据表

- `release_audit_env_assets` / `release_audit_env_history`：按分类 + 应用 + 投产日期 + 配置键隔离的资产与历史
- `release_audit_pipelines`：模拟 Git/PaaS 流水线
- `release_audit_knowledge`：RAG 规范库
- `release_audit_runs`：审核结论、Diff、Trace、报告、应用、投产日期、审核人
- `release_audit_settings`：LLM 配置
- `release_standard_pipelines`：模测/生产标准流水线模板
- `release_deployment_runs`：标准流水线部署 run、阶段与日志
- `release_production_approvals`：投产文档审批
- `release_batch_deployments`：批量机部署批次与逐台结果

## API

前缀 `/api/v1/release-audit`，Bearer 鉴权：

- `GET /summary`、`GET /release-dates?service_name=`
- `GET|POST /assets`、`DELETE /assets/{id}`
- `GET|POST /pipelines`
- `GET /knowledge`、`POST /knowledge`、`DELETE /knowledge/{id}`
- `GET /rag/search?q=`
- `POST /audit`、`GET /audits`、`GET /audits/{id}`
- `GET|POST /settings`（admin）
- `GET /sample-docs`
- `GET|POST /standard-pipelines`（GET 需登录，POST 需 admin）
- `POST /standard-pipelines/{id}/deploy`、`GET /deployment-runs`、`GET /deployment-runs/{id}`
- `GET|POST /approvals`、`POST /approvals/{id}/review`（admin）
- `GET|POST /batch-deployments`、`GET /batch-deployments/{id}`

## 测试

```bash
python -m pytest tests/test_release_audit.py tests/test_release_delivery.py tests/test_migrations.py -q
cd frontend
npm run type-check && npm test && npm run build
```
