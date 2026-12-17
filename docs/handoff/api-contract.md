# 接口契约 v1 — 银行研发运维一体化平台（一期补齐与加固）

- **基线**：`main` @ `56efbf2`
- **维护人**：zcode（在 `feat/zcode` 分支实现）
- **消费方**：反重力（前端按本契约对接，接口未就绪前按本契约 mock）；dsh（第 1 节的设置项由 dsh 在 `backend/core/config.py` 提供）
- **变更规则**：路由名、字段名如需变更，只能由 zcode 修改本文件，并在提交说明里标注 `API-CONTRACT`。其他两方不得单方面改契约，发现契约不合理时在报告里提出。

---

## 0. 通用约定

- 所有接口位于 `/api/v1` 下，认证沿用现有方式：`Authorization: Bearer <access_token>` + HttpOnly 刷新 Cookie。
- 错误体统一为 `{"detail": "<中文说明>"}`。权限拒绝 `403`，不存在 `404`，状态冲突 `409`，参数错误 `400`/`422`。
- 应用级角色为 `dev | qa | ops | viewer`，并带环境范围（`dev`/`preprod`/`prod`）。全局 `admin` 直通，**唯一例外是明确写了"含 admin"的规则**。
- 时间字段为 ISO-8601 UTC，以 `Z` 结尾。
- **分页约定**（沿用 `backend/core/pagination.py`）：不传 `page`/`page_size` 时返回扁平数组（兼容现有调用）；传了任一参数时返回 `{ "items": [], "page": 1, "page_size": 20, "total": 0 }`。适用于本契约标注"可分页"的列表接口。

---

## 1. 平台设置（dsh 提供，zcode 只读消费）

zcode 一律用 `getattr(settings, "<属性名>", <默认值>)` 读取，因此 dsh 的改动合并前 zcode 的分支也能独立通过测试。

| 环境变量 | `settings` 属性 | 类型 / 默认值 | 用途 |
|---|---|---|---|
| `OPS_UPLOAD_DIR` | `UPLOAD_DIR` | `Path`，默认 `<repo>/data/uploads` | 架构图、软件包、Wiki 图片的存储根目录；子目录固定为 `architecture/`、`packages/`、`wiki/` |
| `OPS_PIPELINE_LIVE_ENABLED` | `PIPELINE_LIVE_ENABLED` | `bool`，默认 `False` | 是否允许流水线使用 `execution_mode=live` |
| `OPS_REGISTRY_MODE` | `REGISTRY_MODE` | `"simulation"`（默认）/ `"harbor"` | 镜像晋级使用的适配器 |
| `OPS_REGISTRY_DEV_USER` / `OPS_REGISTRY_DEV_PASSWORD` | `REGISTRY_CREDENTIALS["dev"]` | `(user, password)` 二元组 | dev 镜像库独立凭据 |
| `OPS_REGISTRY_PREPROD_USER` / `OPS_REGISTRY_PREPROD_PASSWORD` | `REGISTRY_CREDENTIALS["preprod"]` | 同上 | preprod 镜像库独立凭据 |
| `OPS_REGISTRY_PROD_USER` / `OPS_REGISTRY_PROD_PASSWORD` | `REGISTRY_CREDENTIALS["prod"]` | 同上 | prod 镜像库独立凭据 |
| `OPS_REGISTRY_ALLOWED_HOSTS` | `REGISTRY_ALLOWED_HOSTS` | `list[str]`，默认 `[]` | 允许访问的镜像库主机名白名单；为空表示 harbor 模式不可用（失败关闭） |
| `OPS_REGISTRY_CA_FILE` | `REGISTRY_CA_FILE` | `str`，默认 `""` | 内网 CA 证书文件路径；为空用系统证书 |
| `OPS_PIPELINE_MAX_QUEUED_RUNS` | `PIPELINE_MAX_QUEUED_RUNS` | `int`，默认 `20` | 后台流水线运行排队/执行中上限；超过时触发返回 `503`（zcode 用 `getattr` 读取，缺省也可运行） |
| `OPS_PIPELINE_MAX_CONCURRENT_RUNS` | `PIPELINE_MAX_CONCURRENT_RUNS` | `int`，默认 `4` | 后台流水线执行线程数（同上，缺省可运行） |

`OPS_HARBOR_USER` / `OPS_HARBOR_PASSWORD`（三库共用一套凭据的旧变量）由 dsh 移除，不再支持。

---

## 2. 系统能力

### `GET /api/v1/system/capabilities`

任意已登录用户可调用。前端用它决定哪些入口可以出现，**不得再用写死的假值代替**。

```json
{
  "app_version": "3.0.0",
  "registry_mode": "simulation",
  "pipeline_live_enabled": false,
  "ai_audit": { "llm_mode": "mock", "block_on_fail": true },
  "executors": {
    "git_build": "not_configured",
    "push_dev_image": "not_configured",
    "ai_doc_audit": "live",
    "promote_image": "simulation",
    "qa_verify_and_freeze": "manual",
    "ops_approval": "manual",
    "paas_or_batch_deploy": { "paas_rolling": "not_configured", "batch_ssh": "live" },
    "publish_announcement": "live"
  }
}
```

- `registry_mode`：`simulation | harbor`；`harbor` 时 `executors.promote_image = "live"`。
- `ai_audit.llm_mode`：`mock`（默认或未配置 Key）`| remote`（发布审核设置启用大模型且配置了 Key）；`block_on_fail` 恒为 `true`（红线不可关闭）。
- `executors` 描述**真实执行（live）模式下**每个步骤会怎样：`simulation`（只能演练，如演练镜像库下的晋级）、`live`（真实执行）、`manual`（人工门禁）、`not_configured`（未接入，live 运行会在该步骤失败）。`paas_or_batch_deploy` 按 `deploy_mode` 细分。
- 前端约定：`registry_mode !== "simulation"` 时隐藏"生成演练 Digest"一类入口；`pipeline_live_enabled !== true` 时不提供 live 选项；某步骤 `not_configured` 时在 live 流水线编辑/详情中明确提示该步骤在真实模式下会失败。

---

## 3. 应用档案

### 3.1 新增字段（`Application`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `dev_owner_user_id` / `dev_owner_username` | `int \| null` / `string` | 开发负责人 |
| `qa_owner_user_id` / `qa_owner_username` | `int \| null` / `string` | 测试负责人 |
| `ops_owner_user_id` / `ops_owner_username` | `int \| null` / `string` | 运维负责人 |

- 迁移时用现有 `owner_user_id` 回填三个负责人；`owner_user_id` 保留，语义为"应用总负责人"。
- 出现在 `GET /apps/my`、`GET /apps/{id}`、`POST /apps`、`PUT /apps/{id}` 的响应里。
- `POST /apps` 请求可带 `dev_owner_user_id`、`qa_owner_user_id`、`ops_owner_user_id`（必须是存在的用户）。

### 3.2 字段权限

`PUT /apps/{id}` 中以下字段**仅全局 admin 可改**，应用级 `ops` 提交时返回 `403`：

`owner_user_id`、`dev_owner_user_id`、`qa_owner_user_id`、`ops_owner_user_id`、`dev_registry`、`preprod_registry`、`prod_registry`、`status`、`tier`

其余字段（`name`、`department`、`description`）应用级 `ops` 仍可改。

### 3.3 校验

- `code`：`^[a-z0-9][a-z0-9_-]{1,63}$`（不区分大小写，创建后不可改）。
- `tier`：`tier1 | tier2 | tier3`。
- `status`：`active | archived`。
- 三库地址：为空，或 `host[:port][/project]`，可带 `http://` / `https://` 前缀；不允许空白、控制字符，长度 ≤ 256。

### 3.4 列表裁剪

`GET /apps?scope=all`（权限申请弹窗使用）只返回 `id, code, name, department, tier, status`，**不再返回任何负责人字段**。

### 3.5 应用成员

### `GET /api/v1/apps/{app_id}/members`

具备该应用任一角色即可。用于 `@` 建议、指派处理人、选择负责人。

```json
[
  {
    "user_id": 7,
    "username": "ops_bob",
    "full_name": "运维-鲍",
    "roles": ["ops"],
    "envs": ["dev", "preprod", "prod"],
    "expires_at": null,
    "is_expired": false,
    "owner_roles": ["ops"],
    "is_global_admin": false
  }
]
```

- 只返回有效（未过期、未撤销）授权的成员；`owner_roles` 取 `owner | dev | qa | ops`，对应总负责人与三负责人。
- 全局 admin 不在此列表里，前端需要时单独通过 `auth.user.role === "admin"` 处理。

### 3.6 角色调整

维护架构图（`PUT /apps/{id}/architecture`、`POST /apps/{id}/architecture/upload`）与公告（`POST`、新增的 `PUT`/`DELETE`）的角色放宽为 `dev | qa | ops`，与设计规范权限矩阵一致。

---

## 4. 权限申请与审批

### 4.1 现有接口的行为变化

- `POST /permissions/requests`：不变。"长期"= 既不传 `duration_days` 也不传 `expires_at`。
- `POST /permissions/requests/{req_id}/review`：
  - **申请人不得审批自己的申请，含全局 admin**，返回 `403`。
  - 审批人范围：全局 admin，或该应用的任一负责人（总负责人 / dev / qa / ops 负责人）。
- `GET /permissions/requests/pending`：可见范围同上（admin 全部；负责人仅自己负责的应用）。

### 4.2 新增接口

### `GET /api/v1/permissions/apps/{app_id}/grants`

全局 admin 或该应用负责人可调用。可分页。返回该应用全部有效授权，供"安全与治理"展示与撤销。

```json
[
  {
    "id": 12,
    "app_id": 3,
    "app_code": "core-ledger",
    "app_name": "核心账务",
    "user_id": 7,
    "username": "ops_bob",
    "role": "ops",
    "envs": "dev,preprod,prod",
    "env_list": ["dev", "preprod", "prod"],
    "granted_by": "admin",
    "expires_at": null,
    "is_active": true,
    "is_expired": false,
    "created_at": "2026-12-16T02:00:00Z",
    "updated_at": "2026-12-16T02:00:00Z"
  }
]
```

### `POST /api/v1/permissions/grants/{grant_id}/revoke`

请求体 `{ "reason": "离岗" }`（必填，1–1000 字）。全局 admin 或该应用负责人可调用；**负责人不能撤销自己持有的授权**（`403`）。成功返回 `{ "revoked": true, "id": 12, "revoked_by": "admin" }`，并写审计 `PERMISSION / revoke_permission`。

---

## 5. 流水线

### 5.1 定义

- `POST /pipelines`、`PUT /pipelines/{id}`：
  - `execution_mode="live"` 在 `pipeline_live_enabled=false` 时返回 `400`。
  - 启用后仅全局 admin 可设 `live`；应用级角色返回 `403`（并写审计 `PIPELINE / live_mode_denied`）。
  - **`deploy_command` 只能由全局 admin 配置**：应用级角色新建或修改 stages 时若新增/改动了任何非空 `deploy_command` 返回 `403`（审计 `PIPELINE / deploy_command_denied`）；保持已配置的命令不变（改名、调序、删步骤）允许。
  - `deploy_command` 必须通过命令安全策略且不需要人工二次确认，否则 `400`。
- `DELETE /pipelines/{id}`：该流水线只要有运行记录就返回 `409`（提示改用归档），**不再级联删除运行历史**。
- `GET /pipelines/templates` 的 `step_catalog` 每项带 `config_schema`（允许的键、类型、取值/范围、默认值）与 `default_config`；前端配置抽屉据此渲染，**只能展示 `config_schema` 里有的键**。

### 5.2 运行

- `POST /pipelines/{id}/runs`：
  - 请求体新增可选 `preprod_image_id`：流水线**没有** `push_dev_image` / `promote_image` 步骤时，必须指定本应用已登记在 `preprod` 的镜像记录（用于"制品在流水线外构建、流水线只做门禁与部署"的场景）；有构建/晋级步骤时携带该字段返回 `400`。`live` 流水线既无构建步骤又未指定镜像时 `400`。
  - 成功立即返回 `201` 与运行实例（`status: "running"`，步骤均为 `pending`），执行在后台进行；触发时队列已满返回 `503`。
  - 触发角色不变（`dev | ops`，环境 `dev`）。
  - **步骤被拒绝（绕过门禁、预审 BLOCK、未接入执行器等）不再是触发请求的 HTTP 错误**：运行已创建，随后在对应步骤失败，原因写在步骤日志里。
- 运行状态：`running | waiting_qa | waiting_approval | succeeded | failed | rolled_back | cancelled`。
- 响应新增 `allowed_actions: string[]`，取值为以下子集：`qa_signoff | ops_approve | rollback | cancel`，由后端按当前用户、状态、SoD 计算，前端直接据此显示按钮。`cancel` 仅在 `running` 状态出现。
- 响应新增 `interrupted: bool`：运行因服务重启被标记为失败时为 `true`（见下）。
- 服务重启后遗留的 `running` 运行会被标记为 `failed`：执行中的步骤标为 `failed` 且 `output.interrupted = true`、日志含 `[INTERRUPTED]`；其余 `pending`/`waiting` 步骤标为 `skipped`；写审计 `PIPELINE / pipeline_run_interrupted`（当前部署为单 API 进程的前提）。
- 后台执行失败的运行写审计 `PIPELINE / pipeline_run_failed`（`status="failed"`，`detail` 含步骤名与原因）。
- `POST /runs/{id}/qa-signoff`、`POST /runs/{id}/ops-approve` 成功时同样立即返回 `status: "running"`（响应体是本次操作完成时的运行快照），其余步骤在后台继续；前端轮询运行与步骤直到状态离开 `running`。

### `GET /api/v1/pipelines/runs/{run_id}/steps`

具备该应用任一角色即可。用于前端轮询步骤进度与日志。

```json
[
  {
    "id": 91,
    "stage_index": 0,
    "step_index": 0,
    "step_type": "git_build",
    "step_name": "拉取源码并构建",
    "status": "succeeded",
    "logs": "...",
    "output": { "simulated": true },
    "simulated": true,
    "executor": "simulation",
    "actor_user_id": 5,
    "started_at": "2026-12-16T03:00:00Z",
    "finished_at": "2026-12-16T03:00:01Z"
  }
]
```

### `POST /api/v1/pipelines/runs/{run_id}/cancel`

请求体 `{ "reason": "配置有误" }`（可选，≤2000 字）。仅 `running` 可取消，其他状态返回 `409`（审计 `PIPELINE / cancel_denied`）；角色 `dev | ops`（环境 `dev`）。未开始的步骤标为 `skipped`；**正在执行的步骤不会被标成跳过**——它跑完后运行停止，其后步骤不再执行。写审计 `PIPELINE / cancel_pipeline_run`。

### 5.3 门禁

- `POST /runs/{id}/qa-signoff`：请求里的 `change_doc` **仅当运行的变更文档为空时接受**；运行已有文档时携带该字段返回 `400`。
- `POST /runs/{id}/rollback`：仅 `succeeded | failed` 可回滚，其他状态 `409`；`reason` 必填。
- `POST /runs/{id}/ops-approve`、`qa-signoff` 的职责分离规则不变，被拒绝的尝试会写入审计（`status="failed"`）。
- 处于 `running`（后台执行中）的运行不可签核/审批/回滚，返回 `400`/`409`；前端以 `allowed_actions` 为准。

### 5.4 步骤输出的诚实性

- 步骤响应新增 `executor` 与 `simulated`。`executor` 取值：
  - `"simulation"`：演练执行（`simulated: true`）；
  - `"live"`：真实执行（至少产生真实记录或真实校验，**不表示一定动了外部系统**，真实改动以 `output` 为准）；
  - `"manual"`：人工门禁（QA 签核、运维审批）；
  - `"not_configured"`：该步骤在 `live` 运行中没有可用执行器，步骤 `failed`（`output.executor_status = "not_configured"`）；
  - `""`：步骤尚未执行。
- 不再出现"已触发真实部署"文案，也不再有写死的 `health_check: "passed"`；演练部署输出不含 `health_check`。
- 演练运行生成的公告标题为 `【演练】…（未实际部署）`，正文注明未发生真实部署。
- `ai_doc_audit` 步骤输出 `output.audit`：
  ```json
  {
    "verdict": "PASS | WARN | BLOCK",
    "variable_diff": { "verdict": "...", "summary": {...}, "mismatched": [], "missing_in_platform": [], "unverifiable": [] },
    "redlines": {
      "verdict": "PASS | WARN | BLOCK",
      "evaluated": ["红线-03", "红线-06"],
      "not_evaluated": [{ "redline": "红线-02", "title": "...", "reason": "..." }],
      "findings": [{ "redline": "红线-01", "title": "...", "severity": "HIGH|MEDIUM", "category": "...", "key": "...", "doc_value": "...", "env_value": "...", "note": "..." }]
    },
    "evidence": { "asset_count": 1, "categories": ["cmc_etcd"] },
    "llm": { "mode": "disabled | remote | fallback | skipped", "verdict": "PASS | WARN | BLOCK | null", "note": "...", "model": "...", "tool_calls": 2 }
  }
  ```
  - 变量比对、红线策略（发布审核模块中该应用 `service_name = 应用 code` 名下登记的资产 + 文档自身声明的项）、大模型补充研判（仅在发布审核设置启用且配置了 Key 时调用）三者取最高结论，**只能升不能降**。
  - 红线未核验不等于通过：存在未核验项时 `redlines.verdict = "WARN"`，并逐项列出原因。
  - `verdict = "BLOCK"` 时步骤失败（无开关，红线不可关闭）；确定性结论已是 `BLOCK` 时不调用大模型（`llm.mode = "skipped"`）。
  - 大模型只会看到脱敏后的文档。

### 5.5 步骤配置键（后端按白名单校验，未知键或非法值返回 `400`；模板同样校验）

只收录引擎真正读取的键；尚未生效的配置项不在白名单里，前端也不应展示。

| 步骤类型 | 允许的配置键（类型 / 取值 / 默认） |
|---|---|
| `git_build` | `build_tool`（`docker \| tarball`，默认 `docker`）、`hotfix`（bool，默认 `false`） |
| `push_dev_image` | `target_env`（固定 `dev`） |
| `ai_doc_audit` | `target_env`（`dev \| preprod \| prod`，默认 `preprod`） |
| `promote_image` | `source_env`、`target_env`；路径只允许 `dev → preprod` 或 `preprod → prod` |
| `qa_verify_and_freeze` | `target_env`（固定 `preprod`） |
| `ops_approval` | `target_env`（固定 `prod`） |
| `paas_or_batch_deploy` | `deploy_mode`（`paas_rolling \| batch_ssh`，默认 `paas_rolling`）、`target_env`（`dev \| preprod \| prod`，默认 `prod`）、`hotfix`（bool）、`deploy_command`（≤2000 字，默认空，**仅全局 admin 可配**）、`batch_ratio`（1–100，默认 100）、`health_check_port`（1–65535 或 `null`，默认 `null`） |
| `publish_announcement` | `env`（`dev \| preprod \| prod`，默认 `prod`）、`severity`（`info \| warning \| critical`，默认 `info`） |

### 5.6 真实批量部署（`live` + `batch_ssh`）

仅当以下条件全部满足才会在主机上执行；任何一条不满足都拒绝整批（不会先执行一部分），步骤 `failed` 且 `output.refused` 说明原因：

1. 已冻结发布包，且包内镜像记录的 `registry_url` 为 `http(s)://`（来自演练镜像库 `sim://` 的记录拒绝）；
2. `deploy_command` 非空（否则 `executor = "not_configured"`）、占位符只允许 `{version}` `{image}` `{digest}`（取值须为普通标识符）、命令通过命令安全策略且无需二次确认；
3. 目标环境绑定了主机，且每台都可用：`auth_type` 为 `password`/`key` 的真实 SSH；`local` 需 `ALLOW_LOCAL_EXEC=true` 且审批人是全局 admin；`simulated` 等一律拒绝（日志指出主机名与 `未接入真实 SSH`）。

执行：按 `batch_ratio`（百分比，向上取整）分批，每批创建一个 `BatchJob`（`name` 形如 `流水线运行#<run_id>|<version>|第 i/n 批`，`operator` 为运维审批人）并同步执行；批次内任意主机失败即停止，否则配置了 `health_check_port` 时对本批每台主机做 TCP 探测，未响应即停止，剩余主机不执行。

`output` 结构：

```json
{
  "deploy_mode": "batch_ssh", "target_env": "prod",
  "command": "sh /opt/upgrade.sh --version v3.0.0",
  "batch_ratio": 50, "health_check_port": 8080,
  "batches": [{
    "index": 1, "batch_job_id": 12, "targets": 2, "success": 2, "failed": 0,
    "hosts": [{ "hostname": "h1", "ip": "10.0.0.1", "status": "success", "exit_code": 0, "error": "" }],
    "health_check": { "performed": true, "passed": true, "port": 8080, "failed_hosts": [] }
  }],
  "summary": { "targets": 4, "deployed": 2, "failed": 0, "not_run": 2 }
}
```

- 未配置 `health_check_port`：`health_check = { "performed": false, "reason": "未配置 health_check_port" }`；本批有主机失败时不再探测：`{ "performed": false, "reason": "本批有主机执行失败" }`。
- 全部成功：`executor = "live"`、`simulated = false`；否则步骤 `failed`，`output.summary` 如实报告已部署/失败/未执行数量。
- `paas_rolling`（K8s）在 `live` 模式下暂无执行器，步骤 `failed` 且 `executor = "not_configured"`。
- 批次之间会检查运行是否已被取消；已取消则停止后续批次。

---

## 6. 镜像与冻结包

- `POST /registries/promote`：`target_env="prod"` 一律返回 `403`，提示"生产晋级必须通过已审批的流水线运行"。`preprod` 晋级不变。**前端镜像仓库页的"晋级到生产"入口应改为引导走流水线。**
- `POST /registries/bundles/freeze`：`change_doc` 必填非空；比对结论为 `BLOCK` 时拒绝（现有行为）。
- 二次比对（`POST /registries/qa/secondary-diff`）：
  - 文档用掩码占位符代替敏感值（如 `DB_PASSWORD=***MASKED***`；Markdown 解析会吃掉星号，解析结果可能是 `*MASKED*`，任何星号数量都按占位符识别）时，该键归入新数组 `unverifiable`（`{key, doc_value, actual_value, var_type, source_layer, is_secret: true, reason}`），**不再计入 `matched`**，结论为 `WARN`；`summary.unverifiable_count` 给出数量。掩码不能用来掩盖非敏感变量的真实值（仍判 `mismatched` → `BLOCK`）。
  - `missing_in_platform[]` 中疑似敏感键（键名为整词的 `password|passwd|passphrase|passcode|secret|token|credential|pwd|key(s)` 等，允许 `api_key`/`access-key`/`private.key` 写法）的 `doc_value` 置为 `***MASKED***`，条目带 `doc_value_is_secret_like: true`（非敏感键为 `false`）。
  - `doc_conflicts[]` 中疑似敏感键的两个值同样掩码。
  - 冻结发布包的 `change_content.change_doc` 与运行详情返回的 `change_doc` 一律脱敏：已知敏感变量的值替换为 `***MASKED***`，且**所有疑似敏感键的赋值**（`key=value`、`key: value` 行、Markdown 表格行、行内 `key=value`）无论平台是否存在该变量都替换为 `***MASKED***`，包括解析器跳过的围栏代码块与注释。
- `GET /registries/bundles`、`GET /registries/bundles/{id}`、`GET /pipelines/runs`、`GET /pipelines/runs/{id}`：非 admin 用户需具备该应用 `preprod` 环境权限才会返回 `bundle` 内容，否则 `bundle` 为 `null` 且 `bundle_restricted: true`；生产部署步骤输出里的 `target_servers` 需 `prod` 权限，否则为 `[]`。

### `GET /api/v1/registries/bundles/{bundle_id}/export`

角色同冻结包详情。返回 JSON 附件，文件名 `bundle_{app_code}_{version_ref}_{sha256 前 8 位}.json`：

```json
{
  "exported_at": "2026-12-16T03:10:00Z",
  "app": { "id": 3, "code": "core-ledger", "name": "核心账务" },
  "integrity_valid": true,
  "bundle": { "...": "与 GET /registries/bundles/{id} 的返回一致" }
}
```

---

## 7. 业务 Wiki

### 7.1 现有接口的行为变化

- `PUT /wiki/{id}`：请求体**显式**带 `"parent_id": null` 时把页面移到根；`parent_id` 会造成环时返回 `400`。
- `WikiPageItem` 新增 `content_size`（字符数）。

### 7.2 版本历史

| 接口 | 说明 |
|---|---|
| `GET /wiki/{page_id}/versions` | 版本列表，按版本号倒序：`[{ "version": 3, "title": "...", "updated_by": "dev_alice", "created_at": "...", "content_size": 1204 }]` |
| `GET /wiki/{page_id}/versions/{version}` | 该版本的完整快照（含 `content_md`） |
| `POST /wiki/{page_id}/versions/{version}/restore` | 以该版本内容恢复为新版本（版本号 +1），角色 `dev \| qa \| ops`，写审计 |

### 7.3 图片

| 接口 | 说明 |
|---|---|
| `POST /wiki/{page_id}/images` | multipart，字段 `file`；允许 `png/jpg/jpeg/svg/webp`，≤ 5 MB；角色 `dev \| qa \| ops`。返回 `{ "url": "/api/v1/wiki/{page_id}/images/{name}", "markdown": "![](/api/v1/wiki/{page_id}/images/{name})" }` |
| `GET /wiki/{page_id}/images/{name}` | 需带认证头（前端用带 token 的 fetch 转 blob）；SVG 响应带 `Content-Security-Policy: sandbox` |

`utils/safeMarkdown.ts` 目前不渲染图片与表格节点，前端需补上这两个节点类型才能显示上传的图片。

---

## 8. 应用公告

| 接口 | 说明 |
|---|---|
| `PUT /apps/{app_id}/announcements/{ann_id}` | 可改 `title, content, planned_update_time, env, severity, is_pinned`；角色 `dev \| qa \| ops` |
| `DELETE /apps/{app_id}/announcements/{ann_id}` | 返回 `{ "deleted": true, "id": 1 }`；角色 `dev \| qa \| ops` |

---

## 9. 站内通知

- 新增类别：`permission`（申请通过 / 驳回，通知申请人）、`pipeline`（`waiting_qa` 通知应用的 qa 成员，`waiting_approval` 通知 ops 成员，终态通知触发人）。`mention`、`alert` 不变。
- `link_path` 约定（前端需能打开对应位置）：

| 类别 | `link_path` | 前端行为 |
|---|---|---|
| `mention` | `/monitor-collab?collab={collaboration_id}` | 打开监控协同并定位到该协同单 |
| `permission`（申请人） | `/dashboard?panel=permission-requests` | 打开头像菜单里的"我的权限申请"弹窗 |
| `permission`（审批人） | `/governance?tab=approve` | 打开安全与治理的审批页签 |
| `pipeline` | `/dev-release?tab=pipeline&run={run_id}` | 打开研发发布的流水线页签并定位到该运行 |

- 触发时机：权限申请提交 → 通知应用负责人（总负责人 + 三个角色负责人）与启用中的全局管理员（不含申请人）；审批通过/驳回 → 通知申请人（含审批意见）。流水线进入 `waiting_qa` → 通知该应用持有 `qa` 角色的成员（不含提交人）；进入 `waiting_approval` → 通知持有 `ops` 角色的成员（不含提交人与签核人）；`succeeded` / `failed` / `cancelled` / 服务重启中断 → 通知提交人。

- 轮询间隔维持 15 秒，本期不做实时推送。

---

## 10. 审计

- 审计行新增 `app_id`（可空），`GET /audit/logs` 的每行带 `app_id`，并支持 `?app_id=` 过滤（`/audit/export` 同样支持，CSV 末列新增 `AppID`）。流水线、镜像/冻结包、应用、权限、Wiki 的审计行都会填 `app_id`；其余模块留空。
- 新增审计动作：`PERMISSION/revoke_permission`、`PIPELINE/cancel_pipeline_run`、`PIPELINE/cancel_denied`、`PIPELINE/rollback_denied`、`PIPELINE/qa_signoff_denied`、`PIPELINE/ops_approve_denied`、`PIPELINE/live_mode_denied`、`PIPELINE/deploy_command_denied`、`PIPELINE/trigger_denied`、`PIPELINE/pipeline_run_failed`、`PIPELINE/pipeline_run_interrupted`、`REGISTRY/promote_denied`、`RELEASE_BUNDLE/export_release_bundle`、`WIKI/restore_wiki_version`、`WIKI/upload_wiki_image`、`APP/delete_announcement` 等；被拒绝的动作用 `status="failed"` 记录。
- 前端审计页的模块筛选需补上：`APP、COLLABORATION、PACKAGES、PERMISSION、PIPELINE、REGISTRY、RELEASE_BUNDLE、WIKI、VARIABLE`。

---

## 11. 可分页的列表接口

以下接口在保留扁平数组返回的同时支持 `page` / `page_size`（`page_size` 上限 200，默认 20）：

`GET /apps`、`GET /apps/{id}/servers`、`GET /apps/{id}/announcements`、`GET /apps/{id}/members`、`GET /permissions/requests/mine`、`GET /permissions/requests/pending`、`GET /permissions/apps/{id}/grants`、`GET /variables`、`GET /registries/images`、`GET /registries/promotions`、`GET /registries/bundles`、`GET /pipelines`、`GET /collaborations`、`GET /wiki`（仅 `view=list`；`view=tree` 不分页，仍返回整棵树）。

注：`GET /wiki` 在未传分页参数时保持原有 `{app_id, view, total, items}` 结构；传了分页参数时返回分页信封（信封的 `items` 为页面列表）。
