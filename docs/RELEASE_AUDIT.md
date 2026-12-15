# 发布审核与标准化交付

发布审核模块已合并进 AETHER-OPS，共用统一登录、JWT/刷新会话、RBAC、审计日志与数据库（SQLite / PostgreSQL）。模块当前包含八个独立页面，并支持按应用与投产日期隔离的 CMC 变量、可视化 PaaS 流水线、模测/生产标准流水线、投产文档审批与批量机部署。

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
.venv/Scripts/python.exe -m pytest tests/test_release_audit.py tests/test_release_delivery.py tests/test_migrations.py -q
cd frontend
npm run type-check && npm test && npm run build
```
