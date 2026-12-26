# 项目审查报告 — AETHER-OPS 一期（基线 `main` @ `56efbf2`）

- **日期**：2026-12-16
- **审查人**：zcode
- **审查对象**：银行研发运维一体化平台一期，9 个任务于当日全部合入，新增约 2.4 万行（含测试）
- **配套文件**：[dsh 提示词](2026-12-16-dsh-prompt.md)、[反重力提示词](2026-12-16-antigravity-prompt.md)、[接口契约](../api-contract.md)

## 审查方式

读设计规范与一期计划 → 三路只读探查（后端规范落地与安全 / 前端 / 质量门禁·部署·文档）→ 亲自复核核心文件 → 抽查高优先级结论 → 主工作区运行痕迹。

**验证情况**：审查阶段为只读，未运行测试。计划批准后在 `56efbf2` 的干净 worktree 上补跑后端全量：**483 passed，约 4 分钟**（含需要前端构建产物的 `tests/test_static_delivery.py`）。主工作区 `pytest` 缓存里记录的 3 个 `tests/test_syslog_receiver.py` 失败没有复现，属于过时记录。前端 `type-check / test / build` 与 OpenDesign 原型的浏览器渲染比对尚未执行，由反重力在 A0 中建立基线。

## 一、结论总表

| 角度 | 关键发现 | 级别 | 归属 |
|---|---|---|---|
| 发布真实性 | `live` 只打印"已预留/已触发挂钩"，`health_check: passed` 硬编码，digest 伪造；`dev` 可把流水线改成 `live` | P0 | zcode |
| 职责分离 | `/registries` 冻结与生产晋级无 SoD；签核可换掉被比对文档；`dev` 删流水线级联删发布历史 | P0 | zcode |
| 权限 | 负责人可自批；应用级 `ops` 可改负责人与三库地址；无撤销接口 | P0 | zcode |
| 数据丢失 | 上传存绝对路径、compose 无卷、备份文档不含上传目录；测试写进真实 `data/uploads` | P0 | dsh（软件包）/ zcode（架构图） |
| 凭据外泄 | Harbor 适配器向 `ops` 可改的地址发 Basic 凭据，无白名单；只拷 manifest；三库共用凭据 | P0 | dsh |
| 前端假数据 | 随机"生成演练 Digest"会提交；Digest 未知显示"严格一致"；缺省 `PASS`；写死 `@` 对象 | P0 | 反重力 |
| 密文比对 | 文档里的 `***MASKED***` 占位符被解析器吃掉星号判不一致（逼写真实口令），另有极少数写法被直接放行；`doc_value` 与围栏块原样进冻结包 | P1 | zcode |
| 信息架构 | 14 条旧路由仍挂载，8 个页面只能靠 URL 进入；6 个旧发布页未并入工作台；4 个文件是死代码 | P1 | 反重力 |
| 主题 | 未迁移页面仍用深色调色板，图表色写死，默认浅色下失效 | P1 | 反重力 |
| 状态 | 会话过期不重置应用上下文；环境切换器不驱动视图 | P1 | 反重力 |
| 规范缺口 | 无三负责人；Wiki 无版本/图片；流水线无实时日志/取消；Mermaid 为自写解析器；通知仅一类 | P1 | zcode + 反重力 |
| 测试 | 一期后端约 7.4k 行仅 20 个测试函数；Harbor 零测试；一处测试依赖未构建的前端 | P1 | dsh |
| 工程化 | 无 CI、无 lint；17 个配置项不在 `.env.example`；文档对新模块零提及 | P1 | dsh |

## 二、详细发现

### 1. 发布真实性（P0，zcode）

- `live` 模式只改日志文本：构建步骤输出"[LIVE-HOOK] 已预留 CI/CD 构建器执行挂钩"（`backend/services/visual_pipeline_service.py:486-487`）；部署步骤输出"已触发 K8s/Celery-SSH 真实部署挂钩"（`:661-665`）并写死 `"health_check": "passed"`（`:680`）。没有任何真实执行：该服务只引用标准库与内部服务，没有批量引擎、Celery、K8s 或 SSH 客户端。
- 镜像 digest 由 `_deterministic_digest` 伪造（`:407-409`），commit 为 `sim-{run_id}`（`:472,907`）。
- `execution_mode` 对应用级 `dev`/`ops` 开放（`backend/api/pipelines.py:299,365-366`）。
- 运行在请求内同步执行（`pipelines.py:438-448`），无并发控制与幂等键；无取消；回滚只改状态并补一行日志（`visual_pipeline_service.py:1092-1127`），且任意状态都可回滚（`pipelines.py:238` 只校验角色）。
- `ai_doc_audit` 步骤不调用红线引擎，只调用文档比对，且不因 `BLOCK` 失败（`visual_pipeline_service.py:535-568`）。
- 规范 §7.4 要求的步骤配置项缺失：超时、失败自动回滚、签核人/组、分批比例、健康检查端口。
- 动态变量在流水线内没有上下文，`{{IMAGE_DIGEST}}` 解析为空（`visual_pipeline_service.py:544-550,638-644`）。

### 2. 职责分离与门禁（P0，zcode）

- `POST /registries/bundles/freeze` 与 `POST /registries/promote`（prod）没有 SoD 检查（`backend/api/registries.py:149-157,252`）。一人同时持 `qa` 与 `ops`（或 admin）可独自签核并晋级生产，绕过一期计划的 Review Focus #2。
- 独立晋级到 prod 只要求冻结包，不要求运维审批记录（`registries.py:147-172`、`backend/services/registry_service.py:254-288`）。
- QA 签核可用 `change_doc` 覆盖已被比对的变更文档（`pipelines.py:63,170`、`visual_pipeline_service.py:960-965`）。
- `DELETE /pipelines/{id}` 角色仅 `dev|ops`，级联删除运行与步骤记录（`pipelines.py:395-422`、`backend/models/bank_platform.py:341`）。
- 回滚无状态前置，理由非必填（`pipelines.py:71-72,226-257`）。
- 审计只记成功路径：SoD 拒绝（`pipelines.py:162,200`）与门禁失败不落审计；流水线内部的镜像登记、晋级、冻结、公告只折叠成一行（`pipelines.py:175-183,211-222,451-459`）。`AuditLog` 无 `app_id`（`backend/models/models.py:180-191`）。

### 3. 权限与审批（P0，zcode）

- 应用负责人可审批自己的权限申请（`backend/api/permissions.py:343-348` 只校验"admin 或负责人"）。
- 应用级 `ops` 可修改负责人与三库地址（`backend/api/apps.py:487,492-502`）。与上一条组合成提权链：把自己设为负责人，再批给自己的任意角色。
- 无撤销接口，无按应用查看授权的接口（`permissions.py` 只有 5 个端点）。
- 负责人只有单一 `owner_user_id`（`bank_platform.py:28-31`），规范 §8 要求 dev/qa/ops 三负责人；新增应用向导没有负责人字段（`frontend/src/views/CmdbView.vue:46-55,136-146`）。
- 过期回收是惰性的（`permissions.py:62-81`），没有任务把过期记录置为失效。
- `tier`、`status` 无枚举校验，`code` 无格式校验（`apps.py:48-51,70`）。
- `GET /apps?scope=all` 向任意登录用户返回全部应用的负责人（`apps.py:308-310`）。
- `viewer` 可创建协同单却不能看详情（`backend/api/collaborations.py:277,362`）。
- 架构图与公告维护不含 QA，与规范权限矩阵不符（`apps.py:569,617,712`、`frontend/src/views/AppCenterView.vue:92-97`）。

### 4. 数据与存储（P0，dsh + zcode）

- 上传目录硬编码且不可配置：`apps.py:34`、`backend/api/packages.py:24`。
- 绝对路径入库：`packages.py:255`、`apps.py:645`。换路径恢复后下载一律 404（`packages.py:391-394`、`apps.py:680-682`）。
- compose 只有 `pgdata` 卷（`docker-compose.yml:9-10,206-207`），容器重建即丢文件。
- 备份文档不含 `data/uploads`（`docs/OPERATIONS.md:111-116`）。
- 测试把文件写进真实 `data/uploads`（`tests/test_collab_wiki_packages.py:209`、`tests/test_apps_and_permissions.py:292`）。主工作区该目录下已残留 9 个 svg 与 5 个 tar.gz。
- 架构图替换不删旧文件（`apps.py:637-648`）；无软件包删除接口与孤儿清理；新表没有保留策略（`backend/services/retention_service.py:39-51`）。
- 架构图只按扩展名校验，无魔数检查（`apps.py:620-626`）。
- 异步路由里的阻塞 IO：写文件（`apps.py:642`）、500MB 落盘与哈希（`packages.py:221-233`）、xlsx 解析（`backend/api/variables.py:392-410`）。
- xlsx 用非只读模式加载，10MB 上限只针对压缩后字节（`backend/services/variable_service.py:405,410`、`variables.py:35`）。

### 5. 镜像仓库适配器（P0，dsh）

- 只拷 manifest 不拷 blob（`registry_service.py:93-143`），两套物理隔离的 Harbor 之间会因 `BLOB_UNKNOWN` 失败。
- 仅 Basic 认证、无 token 流程（`:72-78`）；三库共用 `OPS_HARBOR_USER/PASSWORD`（`:155-156`）。
- 无主机白名单，凭据会被发往应用级 `ops` 可改的地址（`:146-158`、`apps.py:67-69,500-502`）。
- 目标库未返回 `Docker-Content-Digest` 时跳过校验（`:135`）；manifest 未在本地求哈希，登记的 digest 属于自述。
- 失败或被拒绝的晋级不落库，`status` 恒为 `success`（`:326`）。
- 配置绕过 `config.py`（`:148,155,156`），`.env.example`、compose、文档里都没有。
- 零测试：`tests/` 没有任何对 `HarborRegistryAdapter` 的引用。

### 6. 冻结包与二次比对（P1，zcode）

- 文档用掩码占位符代替敏感值时：解析器按 Markdown 规则把 `***MASKED***` 当粗斜体吃掉星号（解析结果为 `*MASKED*`），`release_bundle_service.py:157-158` 的 `doc_val == MASKED_SECRET` 放行分支实际几乎不可达——真实行为是判为不一致并 `BLOCK`，等于逼测试人员把真实口令写进变更文档；而一旦某写法恰好解析成 `***MASKED***`（如 7 个星号），又会被直接当相等放行。（实现时已核实并改为 `unverifiable`。）
- `missing_in_platform[].doc_value` 未脱敏（`:141-147`），并随冻结包持久化；解析器跳过的文本（围栏代码块、注释）原样存进冻结包的 `change_content.change_doc` 与运行详情。
- 冻结包与运行详情不按环境范围限定（`registries.py:288,305`、`pipelines.py:145`）。
- 没有导出或下载接口。
- 完整性哈希无密钥且与数据同表（`:286-310,313-332`），仅有应用层校验。
- `package_media` 的 `url` 未校验（`:278`）。

### 7. 前端信息架构（P1，反重力）

- 14 条旧路由全部保留并挂载原视图（`frontend/src/router/index.ts:75-158`）。只能靠 URL 进入的 8 个页面：`/audit`、`/users`、`/release-audit/{pipelines,standard-pipelines,batch-deploy,assets,knowledge,settings}`。
- 研发发布工作台没有并入旧发布页，只有一个按钮跳回旧审核页（`frontend/src/views/DevReleaseHubView.vue:342`），也未集成 `ReleaseAuditResult.vue`（一期计划 `:369` 的要求）。
- 死代码约 455 行：`components/AppHeader.vue`、`components/AppSidebar.vue`、`components/AlertDrawer.vue`、`navigation.ts`；连带孤儿样式（`styles/main.css:712-725`）与测试（`tests/appSidebar.spec.ts`、`tests/alertDrawer.spec.ts`、`tests/releaseNav.spec.ts`）。
- 重复入口：`UsersView`/`AuditView`/`ReleaseSettingsView` 既可路由又内嵌于治理页（`GovernanceView.vue:312,320,325`）；两套资产表（`CmdbView.vue:189` 与 `ReleaseAssetsView.vue:68`）、两套批量执行（`BatchView.vue:76` 与 `ReleaseBatchDeployView.vue:87`）、两套流水线；应用选择器 6 处、环境切换器 5 处。
- 导航配置有两份（`AppLayout.vue:62-87` 的 `TOP_DOMAINS` 与 `navigation.ts:30-47`）；`AppLayout.vue:77` 把不存在的 `/collaborations` 列为匹配前缀。

### 8. 前端假数据（P0，反重力）

- 演练用的 `sim://` 兜底地址被当成真实地址显示（`AppCenterView.vue:529,537,545`、`ImageRegistryView.vue:374,415,459`）。
- "生成演练 Digest"生成随机 64 位十六进制，并可经登记接口提交（`ImageRegistryView.vue:113-116,173,588-590`）；默认 tag `v2026.05.01`、commit `main-head`（`:156,158`）。
- 镜像未知时 `isDigestConsistent` 返回 true，界面显示"Digest 严格一致"（`:103`）。
- 比对结论缺省显示 `PASS`（`DevReleaseHubView.vue:794`）；完整性校验缺省视为通过（`:674,728`）。
- 快捷 `@` 写死为 `ops_bob/dev_alice/admin`（`MonitorCollabView.vue:643`）。
- 默认回滚理由与固定删除理由（`VisualPipelineBuilder.vue:495`、`VariableManagerPanel.vue:414`）；表单预填示例值（`DevReleaseHubView.vue:126,129,173-176`、`VisualPipelineBuilder.vue:129-133`）。
- 公网 LLM 端点预填在银行内网表单里（`ReleaseSettingsView.vue:17-18`）。

### 9. 主题与设计系统（P1，反重力）

- 未迁移页面仍用深色调色板（匹配行数）：`AlertsView` 19、`BatchView` 17、`DashboardView` 15、`AuditView` 12、`CmdbView` 10、`LoginView` 9。登录页标题 `text-slate-50` 压在白卡片上（`LoginView.vue:77,82`）。
- 图表色写死（`charts/options.ts:8,29`）；`components/PipelineFlow.vue:69-176` 写死十六进制。
- 设计 token `--text-*`、`--space-*`、`--shell-*` 零引用（`styles/tokens.css:32-34`）；`AppLayout.vue:222,424,520` 用任意值 px 重复定义壳层尺寸。
- 上下文条缺等级、三负责人与"全部"环境选项（`AppLayout.vue:523-531,559-576`，要求见 `docs/UI_DESIGN_V3.md:79-80`）。
- OpenDesign 原型未被逐页对照。

### 10. 状态管理（P1，反重力）

- 会话过期只调用 `auth.clearSession()`，不重置应用上下文（`main.ts:17-23`；显式登出才会重置，`AppLayout.vue:167`）。
- 环境切换器不驱动视图：`selectedEnv` 只在 `VariableManagerPanel.vue:70`、`AppCenterView.vue:315` 作为一次性默认值被读取。
- 切换应用时不清旧数据（`ImageRegistryView.vue:244-250`、`VariableManagerPanel.vue:512-519`、`DevReleaseHubView.vue:325-329`）。
- 详情加载无最新请求保护（`DevReleaseHubView.vue:248-254`、`VisualPipelineBuilder.vue:382-388`）。
- `rawFetchWithAuth` 重复实现 401 刷新且无超时（`frontend/src/api/bankPlatform.ts:33-72`）。

### 11. 规范缺口（P1，zcode + 反重力）

- Wiki：无版本表（`bank_platform.py:498-523` 只有计数器）、无图片上传、渲染器无图片与表格节点（`utils/safeMarkdown.ts:8-14`）、无代码高亮、检索为按应用 `ilike`（`backend/api/wiki.py:122-130`）、父节点成环会让页面从树里消失（`wiki.py:245-261`）、无法移回根。
- Mermaid：无 `mermaid` 依赖（`frontend/package.json:12-20`），自写正则解析画网格 SVG（`AppCenterView.vue:127-174`），无缩放与版本留存。
- 通知只创建 `mention` 一类（`collaborations.py:78` 是唯一创建点）；深链丢失协同单 id（`AppLayout.vue:160`）。
- 公告只有列表与新增（`apps.py:687-753`）；`AppServer.paas_group` 缺失（`bank_platform.py:100-107`）。
- 存量表没有 `app_id` 列，也没有批量归属入口。
- 流水线日志只有手动刷新按钮（`VisualPipelineBuilder.vue:995-1002`）。
- 总览缺"待审批发布""待测试二次比对"（`DashboardView.vue:9-14` 未引入运行列表接口）。
- "发起协同"只在 top-10 告警条里（`MonitorCollabView.vue:129-140,451-458`）。
- 权限弹窗无应用搜索、无"长期"选项（`components/PermissionRequestModal.vue:219-229,65-71`）。
- 后端已有但无界面的能力：应用档案编辑、创建后绑定服务器、"我的授权"、流水线删除。
- 审计筛选缺新模块（`AuditView.vue:221-227`）。

### 12. 测试（P1，dsh + 反重力）

- 一期后端约 7.4k 行只有 20 个测试函数，分布在 5 个文件里。
- 没有任何测试调用的路由：`PUT /apps/{id}`、`POST /apps/{id}/servers`、`GET /pipelines`、`GET|PUT|DELETE /pipelines/{id}`、`GET /collaborations`、`GET|PUT|DELETE /wiki/{id}`、`GET /packages`、`PATCH /packages/{id}/status`。
- `tests/test_static_delivery.py:21-22` 断言前端已构建，而 `README.md:112-119` 把 pytest 排在构建之前，新克隆必失败。
- 只在 SQLite 上执行，PostgreSQL 路径（含 `pg_advisory_lock`）从未运行（`tests/test_migrations.py:128-147`）。
- 前端测试是行为级的（三个新文件 0 处 `readFileSync`、13 处 `mount(`），但全部 mock 了接口层，没有 URL 与方法的一致性测试；路由与守卫无测试；环境切换、通知已读、登出重置、图片上传、流水线门禁、镜像登记与晋级均无测试。
- vitest 默认 `node` 环境、无覆盖率配置（`frontend/vitest.config.ts:12-16`）。

### 13. 工程化（P1，dsh；组件拆分归反重力）

- 没有 CI、lint、format、EditorConfig、`.gitattributes`；门禁只是 `README.md:106-120` 里的手工命令。
- `backend/core/config.py` 的 66 个环境变量里有 17 个不在 `.env.example`（含 `OPS_REDIS_URL`、`OPS_BATCH_MAX_*`、令牌时效、登录锁定）。
- compose 透传缺口：worker 缺 `OPS_BATCH_MAX_*`；scheduler 缺 `OPS_ALLOW_LOCAL_EXEC`、`OPS_BATCH_MAX_*`。
- 镜像只按 tag 固定；Python 3.11 与计划所写的 3.12 不一致（`deploy/Dockerfile:10,20`）；无资源限制；Prometheus 无数据卷。
- 依赖全部无上界、无哈希；`PyYAML` 被测试引用但未声明；`prometheus-client` 疑似未使用。
- 版本号仍是 2.6.0（`backend/core/config.py:42`、`frontend/package.json:3`）；18 个提交全部只在本地。
- 前端超大组件：`VisualPipelineBuilder.vue` 1173 行、`VariableManagerPanel.vue` 1109、`AppCenterView.vue` 922、`DevReleaseHubView.vue` 841、`MonitorCollabView.vue` 799、`CmdbView.vue` 792；手写表格 18 处，错误提示样式重复 17 处。

### 14. 文档（P1，dsh；设计文档归反重力）

- README 与 `docs/*.md` 对 8 个新接口组、5 个新服务、19 张新表零提及；README 仍写"16 个页面""10+6 张表"（`README.md:21,24,41`）。
- `docs/ARCHITECTURE.md:167` 称"多副本无状态 API"，本地磁盘上传后不再成立。
- `docs/UI_DESIGN.md` 描述已被取代的深色主题；`docs/UI_DESIGN_V3.md:66` 仍写成未来时。
- 一期计划文档约 70 行含本地绝对路径（`docs/superpowers/plans/2026-12-16-bank-unified-ops-platform.md`）。

### 做得好的部分（保持不动）

- 前端没有 `v-html`、`innerHTML`、`any`、`@ts-ignore`、`console.log`；定时器与监听器都有清理。
- 变量密文用 Fernet 加密且默认脱敏；生产环境变量修改强制填写理由并写审计。
- 上传有路径包含检查与随机文件名；SVG 以 `CSP: sandbox` 返回。
- 镜像晋级强制 preprod → prod 顺序，并校验 Digest 与冻结包完整性；`/pipelines` 三个门禁上的职责分离有效。
- 迁移框架幂等且带并发锁；新表的外键与复合索引齐全。

## 三、三方任务总表

| 执行方 | 分支 | 任务 | 级别 |
|---|---|---|---|
| zcode | `feat/zcode` | Z1 权限与审批 | P0 |
| zcode | `feat/zcode` | Z2 门禁与 SoD | P0 |
| zcode | `feat/zcode` | Z3 live 模式诚实化、执行器接口、AI 红线接入、异步运行 | P0 |
| zcode | `feat/zcode` | Z4 数据模型与规范缺口 | P1 |
| zcode | `feat/zcode` | Z5 负责文件内的健壮性 | P2 |
| zcode | `feat/zcode` | Z6 三方合并后的集成验收（需另行确认） | — |
| dsh | `feat/dsh` | D0 门禁基线 | P0 |
| dsh | `feat/dsh` | D2 共享设置（最先做） | P0 |
| dsh | `feat/dsh` | D1 上传与存储 | P0 |
| dsh | `feat/dsh` | D3 Harbor 适配器 | P0 |
| dsh | `feat/dsh` | D4 工程化 | P1 |
| dsh | `feat/dsh` | D5 运维文档 | P1 |
| 反重力 | `feat/antigravity` | A0 基线与实测 | P0 |
| 反重力 | `feat/antigravity` | A1 假数据清除 | P0 |
| 反重力 | `feat/antigravity` | A2 信息架构收口 | P1 |
| 反重力 | `feat/antigravity` | A3 主题与设计还原 | P1 |
| 反重力 | `feat/antigravity` | A4 规范缺口前端 | P1 |
| 反重力 | `feat/antigravity` | A5 状态与测试 | P1 |
| 反重力 | `feat/antigravity` | A6 结构与工具 | P2 |

## 四、文件所有权

| 执行方 | 可写范围 |
|---|---|
| zcode | `backend/api/{apps,permissions,variables,registries,pipelines,collaborations,wiki}.py`、`backend/services/{visual_pipeline_service,release_bundle_service,variable_service,bank_seed_service}.py`、`backend/models/*.py`、`backend/core/migrations.py`、`backend/main.py`、新增 `backend/services/executors/**`、上述模块的测试、`docs/handoff/**` |
| dsh | `backend/api/packages.py`、`backend/services/registry_service.py`、`backend/core/config.py`、`tests/conftest.py` 与新增测试、`deploy/**`、`docker-compose.yml`、`.env.example`、`requirements*.txt`、`pyproject.toml`、`.github/**`、`README.md`、`docs/{ARCHITECTURE,OPERATIONS,RELEASE_AUDIT}.md`、`docs/superpowers/plans/*.md` |
| 反重力 | `frontend/**`、`docs/UI_DESIGN*.md`、`docs/screenshots/**` |

未分配给任何一方的文件（`backend/services/audit_service.py`、`backend/api/audit.py`、`backend/scheduler.py`、`backend/services/retention_service.py`、`backend/core/security.py` 等）由 zcode 在需要时修改，并在提交说明里注明。

## 五、不在本次范围（二期）

在线拖拽架构图与自动拓扑发现、告警协同对接企业微信/钉钉/邮件/短信、升级包病毒扫描与基线巡检、发布效能与 SLA 报表。

## 六、zcode 分支实现进度（`feat/zcode`，按提交顺序）

| 提交 | 内容 |
|---|---|
| `8fe7c99` | Z1 权限与审批：拦截自批（含 admin）、负责人/三库地址/状态/等级仅 admin 可改、dev/qa/ops 三负责人（迁移 15 回填）、授权查看与撤销、应用成员接口、输入校验、`scope=all` 不返回负责人、viewer 不得建协同单 |
| `ce6cc59` | Z2 门禁与 SoD：独立接口禁止晋级 prod、冻结要求变更文档且比对非 BLOCK、签核不得覆盖已有变更文档、有运行记录的流水线禁止删除、回滚限已结束的运行且必须填理由、被拒绝的门禁动作写审计 |
| `f8b37e9` | Z3（一）执行器包 `backend/services/executors/**`；`live` 需平台开关且仅 admin 可设；未接入执行器按 `not_configured` 失败，删除假 live 文案与硬编码 `health_check`；步骤统一带 `executor`/`simulated` 标识；`allowed_actions`、步骤日志接口、取消接口；步骤配置白名单（模板同样校验）；演练公告标明【演练】 |
| `907e9c9` | Z3（二）`ai_doc_audit` 接红线策略 01–06（发布审核模块登记资产 + 文档声明项）与受约束 LLM 补充研判，BLOCK 即步骤失败；红线未核验如实列为 WARN；敏感值掩码占位符改 `unverifiable`；比对报告、冻结包与运行详情中的疑似敏感赋值一律脱敏（含围栏块）；修改了未分配文件 `backend/release_audit/auditor.py`（新增公共入口 `assess_with_llm`） |
| `97ad752` | Z3（三）运行改后台异步执行：触发/签核/审批立即返回，每步提交、进度可见、取消在当前步骤后生效、重启遗留 `running` 标记 `interrupted`、后台失败写审计、队列上限 503 |
| `5b4c33e` | Z3（四）真实 `batch_ssh` 批量部署：分批经现有批量引擎在主机执行、真实 TCP 健康探测、失败即停、未接入 SSH/演练镜像库/无命令一律拒绝且不先执行一部分；`deploy_command` 仅全局 admin 可配；`preprod_image_id` 触发参数 |
| `1c0e9bd` | Z4（一）`GET /system/capabilities`；冻结包导出；按环境读取（`bundle_restricted`、`target_servers`/批次主机清单需 prod 权限） |
| `bfa63f0` | Z4（二）Wiki 版本历史/恢复、图片上传与鉴权读取（SVG sandbox）、显式 `parent_id: null` 移到根、环检测、`content_size` |
| `1996089` | Z4（三）权限申请/审批结果与流水线门禁/终态站内通知；mention 通知链接改为契约路径；`AuditLog.app_id`（迁移 16）与 `/audit/logs?app_id=` 过滤；修改了未分配文件 `backend/services/audit_service.py`、`backend/api/audit.py` |
| `2a807fe` | Z5 健壮性：列表分页补齐契约 §11、架构图上传目录走 `UPLOAD_DIR` 且按文件内容校验类型、凭据 Excel 只读解析、敏感值解密缓存 |

**未做 / 留给后续**：`paas_rolling`（K8s）真实执行器（按设计保持 `not_configured`）；`live` 流水线的构建/推送阶段仍无真实执行器（需 CI 与 Harbor 接入）；多 API 进程下的运行心跳租约（当前重启标记以单 API 进程为前提）；Z6 集成验收需三方分支合并后另行确认。
