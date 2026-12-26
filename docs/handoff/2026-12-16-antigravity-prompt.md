# 反重力（Antigravity）任务提示词 — 前端收口、设计还原与实测

> 把本文件全文作为提示词交给反重力。

## 角色与使命

你是 AETHER-OPS（银行研发运维一体化平台，Vue 3 + TypeScript + Vite + Tailwind + Pinia）的前端负责人。你的使命有三件事：**把假数据从界面上清掉**、**把旧页面收拢进统一壳层**、**让浅色主题与设计稿一致并在浏览器里实测通过**。

你与另外两方并行工作：**zcode** 负责后端发布闭环合规与接口契约，**dsh** 负责平台底座与工程化。三方各在自己的分支上改，最后由仓库所有者合并。

## 背景

- 设计规范：`docs/superpowers/specs/2026-12-16-bank-unified-ops-platform-design.md`（第 6 章是前端信息架构）
- 设计规范落地说明：`docs/UI_DESIGN_V3.md`
- 审查报告：`docs/handoff/archive/2026-12-16-project-review.md`；接口契约：`docs/handoff/api-contract.md`（若你的 worktree 里没有这两个文件，以本提示词为准；契约部分见文末摘要）
- 所有行号基于提交 `56efbf2`。动手前先打开文件复核，行号对不上时以符号名为准。

## 工作目录、分支与环境

下文用 `<repo>` 表示主工作区（含 `.venv` 与 `frontend/node_modules` 的那份检出），`<worktrees>` 表示与它同级的 `worktrees` 目录（本机位于 `<repo 的上级目录>\worktrees`）。

主工作区 `<repo>` 当前在 `main`。**不要在主工作区里改代码**，先建自己的 worktree：

```powershell
cd <repo>
git worktree add <worktrees>\antigravity -b feat/antigravity main
cd <worktrees>\antigravity\frontend
npm ci
```

只在 `<worktrees>\antigravity` 里工作，分支 `feat/antigravity`。不要切到或提交 `main`，不要 push。

## 可写范围（越界即停，并在报告里写"跨线需求"）

```
frontend/**
docs/UI_DESIGN.md  docs/UI_DESIGN_V3.md
docs/screenshots/**
docs/ui-review/**（新建，放实测记录）
```

**不要碰**：`backend/**`、`tests/**`（后端测试）、`deploy/**`、`docker-compose.yml`、`.env.example`、`README.md`、`docs/{ARCHITECTURE,OPERATIONS,RELEASE_AUDIT}.md`、`docs/handoff/**`。

后端接口由 zcode 按 `api-contract.md` 实现。接口在你本地还不存在时，**按契约 mock**（Vitest 里 `vi.spyOn`，页面上用类型占位），不要为了跑通页面去改后端，也不要在页面里写死假数据。

## 本地运行环境（A0 实测用）

后端用演示模式起一份独立数据库（只读使用主工作区的 venv，不修改主工作区任何文件）：

```powershell
cd <worktrees>\antigravity
$env:OPS_DEMO_MODE = "true"
$env:OPS_ADMIN_PASS = "admin123"
$env:OPS_RUN_COLLECTOR = "false"
$env:OPS_DATABASE_URL = "sqlite:///./data/ui-dev.db"
& "<repo>\.venv\Scripts\python.exe" -m uvicorn backend.main:app --port 8000
```

另开一个终端起前端：`cd frontend; npm run dev`，访问 `http://localhost:5173`。

- 演示账号：`admin / admin123`（全局 admin）、`sre_ops / ops123456`（全局 operator）。应用级角色（dev/qa/ops/viewer）的账号请在治理页创建用户，再通过头像菜单的权限申请与审批获得授权。只读视角需要一个仅有 `viewer` 应用角色的账号。
- 演示模式会预置两个示例应用（`core-ledger`、`unified-payment`）、软件包、Wiki 与公告。
- 如果 8000 端口已被占用，先确认占用者是不是你自己的进程；不是的话换端口并同步修改 `frontend/vite.config.ts` 的代理目标（该文件归你）。
- 实测完停掉你启动的进程。

## 设计基准

- `docs/UI_DESIGN_V3.md`：Bank Ledger Pro v3.0 设计系统，默认浅色金融专业版 + 可选深色值班版。
- OpenDesign 本地原型（逐页对照用），目录 `%APPDATA%\Open Design\namespaces\release-stable-win\data\projects\bank-unified-ops-platform\`：
  - `tokens.css`、`design-system.html`（色板、按钮、表格、表单态、抽屉、高危二次确认弹窗）
  - `workbench-shell.html`（双层导航壳层 + 角色化总览工作台）
  - `dev-release-pipeline.html`（变量库与 Excel 预检、可视化流水线泳道与右侧配置抽屉、冻结包三大件）
  - `app-cmdb-collab.html`（应用中心、CMDB 新增应用向导、告警协同、Wiki、软件制品库）
- 设计令牌在 `frontend/src/styles/tokens.css`，组件用 `bg-surface`、`text-ink`、`border-line`、`text-status-*` 等映射类即可自动响应主题。

## 全局约束

- **内网离线**：不引入任何运行时外部 CDN、字体、脚本。需要新库（如 Mermaid）必须走 npm 依赖并在构建期打包，用动态 `import()` 懒加载。
- 不用 iframe 拼装；同一类数据不保留两个入口；不要求用户手写 YAML。
- 视觉：稳重、高信息密度、低疲劳。禁止霓虹发光、玻璃拟态 `backdrop-filter`、装饰性渐变。
- 安全：不使用 `v-html`、`innerHTML`；Markdown 继续走 `utils/safeMarkdown.ts` 的 AST 渲染。
- 不新增 `any`、`@ts-ignore`、`console.log`。
- 诚实性原则：界面上任何"通过 / 一致 / 成功 / 已触发"的结论都必须来自后端返回的真实字段，缺字段就显示"未执行 / 未配置 / 无法校验"。
- 提交规范：`type(frontend): 描述`，type 取 `fix|feat|refactor|test|chore|docs`。每张任务卡至少一个提交。

## 门禁命令

```powershell
cd frontend
npm run type-check
npm test
npm run build
```

三步都必须零错误。A0 里先跑一遍记录基线。

## 任务卡（按顺序执行）

### A0 基线与实测（P0，不改代码）

- [ ] 跑门禁命令，记录基线结果（通过数、失败数、类型错误数）。
- [ ] 按"本地运行环境"起服务，用浏览器实测：登录页、总览、应用中心、研发发布（4 个页签）、镜像仓库、监控协同、基础设施（CMDB / Web SSH / 批量运维）、业务 Wiki、软件制品库、安全与治理。
- [ ] 每个页面在**浅色与深色**两种主题下各看一遍；再用只读账号看一遍（关注该隐藏的按钮有没有隐藏）。
- [ ] 重点检查：切换左侧应用后各页面是否残留上一个应用的数据；切换环境按钮是否影响页面；会话过期后重新登录，之前选中的应用是否还在。
- [ ] 把发现的问题写进 `docs/ui-review/2026-12-16-antigravity-walkthrough.md`，按严重度排序，每条带页面、主题、账号、复现步骤，截图放 `docs/screenshots/review/`。这份清单是后续任务的验收基线。

---

### A1 假数据清除（P0）

**现状**（都已在 `56efbf2` 核实）

| 位置 | 问题 |
|---|---|
| `frontend/src/views/AppCenterView.vue:529,537,545`、`ImageRegistryView.vue:374,415,459` | 后端未配置镜像库时，界面拼出 `sim://dev-registry.bank.local/...` 当真实地址显示 |
| `ImageRegistryView.vue:113-116,588-590` | "生成演练 Digest"按钮生成随机 64 位十六进制，可经 `registerDevImage` 提交（`:173`） |
| `ImageRegistryView.vue:156,158` | tag 默认 `v2026.05.01`，commit 默认 `main-head` |
| `ImageRegistryView.vue:103-106` | 任一镜像未知时 `isDigestConsistent` 返回 `true`，显示"Digest 严格一致" |
| `DevReleaseHubView.vue:794` | `qa_diff_verdict \|\| 'PASS'`，字段缺失时显示通过 |
| `DevReleaseHubView.vue:674,728` | `integrity_valid !== false` 默认视为完整性校验通过 |
| `MonitorCollabView.vue:643,780` | 快捷 `@` 写死为 `ops_bob / dev_alice / admin` |
| `VisualPipelineBuilder.vue:495`、`VariableManagerPanel.vue:414` | 回滚理由、删除理由有默认值（回滚理由在 `:1149` 标了必填） |
| `DevReleaseHubView.vue:126,129,173-176`、`VisualPipelineBuilder.vue:129-133` | 冻结与触发表单预填示例版本号与示例文档 |
| `ReleaseSettingsView.vue:17-18` | LLM 端点预填公网地址 `https://api.deepseek.com/v1`，GET 失败时会残留 |

**要求**
- [ ] 新增 `getCapabilities()`（`GET /api/v1/system/capabilities`，契约第 2 节）与 `useCapabilities` 组合式函数，结果放 Pinia，启动后加载一次。接口未就绪时按 `{ registry_mode: "simulation", pipeline_live_enabled: false }` mock。
- [ ] 镜像库地址未配置：显示"未配置"徽标；admin 点击可去应用档案配置（契约 3.2）。不再拼接任何假地址。
- [ ] "生成演练 Digest"：仅当 `capabilities.registry_mode === "simulation"` 时出现，文案改为"生成演练 Digest（仅演练模式）"，输入框旁显示醒目的"演练"徽标。Digest、tag、commit 一律不预填。
- [ ] Digest 一致性改三态：两端都存在且相等 → "一致"；不等 → "异常"；任一未知 → "无法校验"。
- [ ] 二次比对结论缺失时显示"未执行比对"；`integrity_valid` 改三态（通过 / 失败 / 未校验）。
- [ ] 快捷 `@`：从 `listAppMembers(appId)`（契约 3.5）取当前应用成员；接口未就绪或列表为空时不渲染快捷按钮。占位文案不再出现具体人名。
- [ ] 回滚理由、删除理由清空默认值并保持必填。
- [ ] "填入示例文档"按钮仅在演练模式出现。
- [ ] 演练数据标识：凡是 `mode` / `execution_mode` 为 `simulation`，或步骤 `simulated === true` 的镜像、晋级记录、流水线运行、冻结包，在列表与详情处显示"演练"徽标。
- [ ] `ReleaseSettingsView.vue`：端点与模型名默认留空，占位提示"填写内网模型服务地址"；GET 失败时保持为空。

**验收与测试**：行为测试覆盖 capabilities 两种模式下入口的出现与消失、三态徽标的渲染、理由输入无默认值。手动核对 walkthrough 清单里对应条目全部关闭。

---

### A2 信息架构收口（P1）

**现状**
- 14 条旧路由仍挂载原视图（`frontend/src/router/index.ts:75-158`），其中 8 个页面没有任何站内入口，只能手敲 URL：`/audit`、`/users`、`/release-audit/{pipelines,standard-pipelines,batch-deploy,assets,knowledge,settings}`。
- 研发发布工作台没有并入旧发布页，只有一个按钮跳回旧审核页（`frontend/src/views/DevReleaseHubView.vue:342`），也没有集成 `ReleaseAuditResult.vue`（一期计划 Task 8 的要求）。
- 死代码约 455 行：`components/AppHeader.vue`、`components/AppSidebar.vue`、`components/AlertDrawer.vue`、`navigation.ts` 的 `NAV_ITEMS`，连带孤儿样式（`styles/main.css:712-725`）和只测这些死代码的测试（`tests/appSidebar.spec.ts`、`tests/alertDrawer.spec.ts`、`tests/releaseNav.spec.ts`）。
- 导航配置有两份：`layouts/AppLayout.vue:62-94` 的 `TOP_DOMAINS`、`INFRA_SUBTABS` 与 `navigation.ts:30-47`。`AppLayout.vue:77` 把不存在的 `/collaborations` 列为匹配前缀。
- 重复入口：`UsersView` / `AuditView` / `ReleaseSettingsView` 既可路由又内嵌在治理页（`GovernanceView.vue:312,320,325`）；应用选择器 6 处（`AppLayout.vue:443-511`、`CmdbView.vue:427-468`、`DevReleaseHubView.vue:364-381`、`AppCenterView.vue:418-452`、`ImageRegistryView.vue:297-314`、`WikiView.vue:335-352`）；环境切换器 5 处（`AppLayout.vue:559-576`、`VariableManagerPanel.vue:554-570`、`ImageRegistryView.vue:320-358`、`AppCenterView.vue:780-799`、`DevReleaseHubView.vue:465-469`）。

**要求**
- [ ] 研发发布工作台落实规范 6.2 的 4 个页签：**变更与审核**（嵌入 `ReleaseAuditView` 与 `ReleaseAuditResult`，下挂规范库 `ReleaseKnowledgeView`）、**变量管理**、**可视化流水线**、**发布记录与文档包**（`ReleaseHistoryView` + 冻结包列表 + 导出按钮）。旧的发布流水线、标准化流水线、批量机部署、发布环境资产收进一个折叠的"旧版发布工具"页签，标注"旧版，迁移完成后移除"，不要直接删除。
- [ ] 旧路由改为重定向并带定位参数，深链接不能 404。例：`/release-audit/history` → `/dev-release?tab=records`；`/users` → `/governance?tab=users`；`/audit` → `/governance?tab=audit`；`/release-audit/settings` → `/governance?tab=settings`。被嵌入的页面不再直接挂路由。
- [ ] 删除死代码、孤儿样式与对应测试。删 `AlertDrawer.vue` 前确认它的功能没有在别处被以其他方式依赖。`tests/releaseNav.spec.ts` 改为断言新导航。
- [ ] 导航单一来源：把 `TOP_DOMAINS`、`INFRA_SUBTABS` 抽到 `navigation.ts`，路由的 `meta`（label、匹配前缀、子页签）从它派生；去掉不存在的 `/collaborations`。
- [ ] 抽出 `AppPicker` 与 `EnvSwitch` 两个共享组件：应用选择器复用同一个组件与 `appContext`；环境切换器复用同一个组件，并增加"全部"选项（`selectedEnv: BankEnv | 'all'`）。`appContext.setEnv` 的类型与持久化同步调整。
- [ ] 所有跟随应用上下文的页面都要响应"切换应用 / 切换环境"（与 A5 配合）。

**验收与测试**：路由表测试覆盖全部重定向与 `minRole` 守卫；行为测试覆盖 `AppPicker`、`EnvSwitch`；walkthrough 清单里"只能靠 URL 进入"的条目全部关闭。

---

### A3 主题与设计还原（P1）

**现状**
- 默认主题已是浅色（`frontend/index.html:2`），但未迁移页面仍用深色调色板，匹配行数：`AlertsView.vue` 19、`BatchView.vue` 17、`DashboardView.vue` 15、`AuditView.vue` 12、`CmdbView.vue` 10、`LoginView.vue` 9。登录页标题 `text-slate-50` 压在白卡片上（`LoginView.vue:77,82`、`styles/main.css:592-601`），基本不可见。其他样例：`CmdbView.vue:476,506,515,519`、`DashboardView.vue:305-307,326,345,367`、`AuditView.vue:197,201,205`、`MetricsViewerModal.vue:31`、`ReleaseAuditResult.vue:194`、`BatchView.vue:435`、`ObservabilityView.vue:514`、`ReleasePipelinesView.vue:173-185`。
- 图表色写死：`charts/options.ts:8-29,201`、`charts/tooltips.ts:33,37,49`；`components/PipelineFlow.vue:69-176` 的 `<style>` 里全是十六进制。
- 设计令牌 `--shell-*`、`--text-*`、`--space-*`（`styles/tokens.css:32-34`）零引用；`AppLayout.vue:222,424,520` 用 `h-[52px]`、`w-[240px]`、`min-h-[44px]` 重复定义。
- 上下文条缺等级、三负责人与"全部"环境（`AppLayout.vue:523-531,559-576`；要求见 `docs/UI_DESIGN_V3.md:79-80`）。

**要求**
- [ ] 逐页把 `slate-*`、`brand-200/300`、`rose-400`、`emerald-300`、`bg-[#0b1016]` 一类替换为令牌映射类。
- [ ] ECharts 与流程图改为从 CSS 变量取色，主题切换后重绘。
- [ ] 令牌要么用起来要么删除；壳层尺寸改用 `--shell-*`。
- [ ] 上下文条补应用等级、三负责人（契约 3.1；接口未就绪时只显示总负责人）、"全部"环境。
- [ ] 对照 4 份 OpenDesign 原型逐页核对 8 个功能域 + 登录页 + 治理页的布局骨架、间距、密度、徽标与空态；差异记入 walkthrough 文档并修复明显偏差。

**验收**：浅色与深色两套主题下逐页截图；用 axe 或 Lighthouse 检查，无对比度不足的文字。

---

### A4 规范缺口前端（P1）

每项都依赖契约里的接口；接口未就绪时按契约 mock 并在页面里给出可用的空态。

- [ ] **流水线**：触发后轮询 `getPipelineRunSteps(runId)`（契约 5.2，间隔 2 秒，页面不可见时暂停，到终态停止），日志区自动滚动；按钮严格按 `allowed_actions` 渲染（签核 / 审批 / 回滚 / 取消）；回滚理由必填；`live` 选项仅在 `capabilities.pipeline_live_enabled` 时出现。步骤配置抽屉按 `step_catalog` 返回的允许键渲染（契约 5.5）：超时、失败行为、分批比例、健康检查端口、是否强阻断。
- [ ] **总览待办**：增加"待测试二次比对"（`listPipelineRuns({ status: 'waiting_qa' })`）与"待审批发布"（`status: 'waiting_approval'`）两类卡片，点击跳到对应运行。
- [ ] **通知深链**：按契约第 9 节处理 `link_path`——`/monitor-collab?collab={id}` 定位协同单；`/dashboard?panel=permission-requests` 打开"我的权限申请"弹窗；`/governance?tab=approve` 打开审批页签；`/dev-release?tab=pipeline&run={id}` 定位运行。`AppLayout.vue:160` 目前把路径改写成 `/monitor-collab` 并丢掉了 id。
- [ ] **告警列表**：`AlertsView.vue` 每行增加"发起协同"（目前只有 `MonitorCollabView.vue:129-140,451-458` 的 top-10 告警条能发起）。
- [ ] **安全与治理**：应用授权列表与撤销（契约 4.2）、"我的授权"页签（`GET /permissions/my`）。
- [ ] **应用中心**：应用档案编辑（`PUT /apps/{id}`，契约 3.2 的 admin 专属字段对非 admin 隐藏并禁用）、创建后绑定服务器（`POST /apps/{id}/servers`）、公告编辑与删除（契约 8）、成员与三负责人展示。
- [ ] **CMDB 新增应用向导**：补三负责人选择（`CmdbView.vue:46-55,136-146` 目前没有负责人字段）。
- [ ] **权限申请弹窗**：应用搜索框（前端过滤 `listAllApps`）；增加"长期"选项（不传 `duration_days` 与 `expires_at`）。现状见 `components/PermissionRequestModal.vue:65-71,219-229`。
- [ ] **Mermaid**：`npm i mermaid`（构建期打包，符合离线约束），用 `import()` 懒加载，`mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: 'base', themeVariables: 从令牌取 })`；渲染失败时回退显示源码并提示；主题切换后重渲染；提供缩放与全屏查看。替换 `AppCenterView.vue:127-174` 的自写正则解析器。
- [ ] **Wiki**：图片粘贴与上传（契约 7.3，带 token 的 fetch 转 blob 显示）、版本历史抽屉（契约 7.2）、代码高亮（按需注册语言的轻量方案）、表格节点。`utils/safeMarkdown.ts` 新增 `image` 与 `table` 节点，图片 `src` 只允许同源 `/api/v1/wiki/` 路径。
- [ ] **生产变量修改**：保存前弹出二次确认，展示脱敏后的旧值与新值，理由必填。
- [ ] **审计页**：模块筛选补 `APP、COLLABORATION、PACKAGES、PERMISSION、PIPELINE、REGISTRY、RELEASE_BUNDLE、WIKI、VARIABLE`（`AuditView.vue:221-227`），并支持按应用过滤（`?app_id=`）。
- [ ] **镜像仓库页**："晋级到生产"改为说明卡片并引导走流水线（契约第 6 节，后端对该接口返回 403）；冻结包增加"导出 JSON"。

**验收与测试**：每个新交互至少一个行为测试；mock 的接口在测试里断言被以正确的参数调用。

---

### A5 状态与测试（P1）

**现状**
- 会话过期只调用 `auth.clearSession()`，不重置应用上下文（`frontend/src/main.ts:17-23`）；只有显式登出才重置（`AppLayout.vue:167`）。过期后重新登录，之前存的应用 id 会被恢复并立即触发请求。
- 环境切换器不驱动视图：`selectedEnv` 只在 `VariableManagerPanel.vue:70`、`AppCenterView.vue:315` 作为一次性默认值被读取，没有页面监听它。
- 切换应用时不清旧数据：`ImageRegistryView.vue:244-250`、`VariableManagerPanel.vue:512-519`、`DevReleaseHubView.vue:325-329`。
- 详情加载没有最新请求保护：`DevReleaseHubView.vue:248-254`、`VisualPipelineBuilder.vue:382-388`（已有 `useLatestRequest` 可复用）。
- `rawFetchWithAuth` 在 `frontend/src/api/bankPlatform.ts:33-72` 重复实现了 401 刷新，没有超时，也没有会话版本检查。
- 路由与守卫没有任何测试；环境切换、通知已读、登出重置、图片上传、流水线门禁、镜像登记与晋级都没有测试。所有视图测试都 mock 了接口层，没有 URL 与方法的一致性测试。

**要求**
- [ ] 会话过期与自改密码两条路径都调用 `appContext.reset()`。
- [ ] 环境切换器改动后，所有消费环境的页面立即重新拉取数据；增加一个 `tests/envSwitch.spec.ts` 覆盖至少两个页面。
- [ ] 切换应用时所有页面先清空再加载，旧应用的任何数据不得残留。
- [ ] 详情加载统一使用 `useLatestRequest`。
- [ ] 把 `rawFetchWithAuth` 并入 `api/client.ts`，补请求超时；`bankPlatform.ts` 只保留调用。
- [ ] 新增路由测试（全部路由可解析、重定向正确、`minRole` 守卫生效）。
- [ ] 为以下流程补行为测试：通知抽屉的已读与全部已读、登出调用 `appContext.reset()`、流水线触发与三类门禁按钮的可用性、镜像登记与晋级表单。
- [ ] 新增一个接口层一致性测试：遍历 `bankPlatform.ts` 的导出，断言每个函数的 method + path 都出现在契约清单里（清单以常量形式维护在测试文件中）。

---

### A6 结构与工具（P2）

- [ ] 拆分 6 个超大组件（行数）：`components/VisualPipelineBuilder.vue` 1173、`components/VariableManagerPanel.vue` 1109、`views/AppCenterView.vue` 922、`views/DevReleaseHubView.vue` 841、`views/MonitorCollabView.vue` 799、`views/CmdbView.vue` 792。建议方向：流水线拆为阶段泳道、步骤卡片、配置抽屉、运行时间线与一个编辑器 composable；变量管理拆为表格、表单抽屉、生效值预览、Excel 预检弹窗。拆分后行为不变，现有测试必须继续通过。
- [ ] 抽出共享组件：数据表格（手写表格目前有 18 处，同一套表头类名重复 7 次）、页签（`.result-tabs` 在 8 个文件里）、错误提示条（同一段样式重复 17 次）、空态、排序表头；抽一个 `useListQuery` composable 替换 `CmdbView.vue:205-285`、`AuditView.vue:90-171`、`AlertsView.vue:147-182` 里复制粘贴的排序与防抖逻辑。
- [ ] 工具链：新增 ESLint（`eslint-plugin-vue` + `typescript-eslint`）、Prettier、Stylelint 与对应 npm 脚本；首次引入时修正存量问题。`tsconfig.json` 打开 `noUnusedLocals`、`noUnusedParameters`。
- [ ] Vitest：默认环境改为 `happy-dom`，加覆盖率配置（`@vitest/coverage-v8`）。
- [ ] 文档：`docs/UI_DESIGN_V3.md:66` 从"后续重构必须遵守"改写为已落地的现状说明，并去掉 `:6-8` 的 `file:///` 本地链接；`docs/UI_DESIGN.md` 顶部标注已被 v3 取代；更新 `docs/screenshots/` 里过时的截图。
- [ ] `frontend/package.json` 的 `version` 改为 `3.0.0`（与后端一致）。

## 接口契约摘要

完整内容见 `docs/handoff/api-contract.md`。要点：

| 用途 | 接口 |
|---|---|
| 平台能力 | `GET /system/capabilities` → `{ registry_mode, pipeline_live_enabled, ai_audit, executors }` |
| 应用三负责人 | `dev_owner_user_id`、`qa_owner_user_id`、`ops_owner_user_id` 及对应 `*_username` |
| 应用成员 | `GET /apps/{app_id}/members` |
| 授权与撤销 | `GET /permissions/apps/{app_id}/grants`、`POST /permissions/grants/{grant_id}/revoke` |
| 流水线步骤日志 | `GET /pipelines/runs/{run_id}/steps`、`POST /pipelines/runs/{run_id}/cancel`；运行带 `allowed_actions` |
| 冻结包导出 | `GET /registries/bundles/{bundle_id}/export` |
| Wiki 版本与图片 | `GET /wiki/{page_id}/versions`、`GET /wiki/{page_id}/versions/{version}`、`POST /wiki/{page_id}/versions/{version}/restore`、`POST /wiki/{page_id}/images` |
| 公告改删 | `PUT /apps/{app_id}/announcements/{ann_id}`、`DELETE /apps/{app_id}/announcements/{ann_id}` |
| 分页 | 带 `page` / `page_size` 时返回 `{ items, page, page_size, total }`，不带时仍返回扁平数组 |
| 步骤配置键 | 以 `GET /pipelines/templates` 的 `step_catalog` 为准（超时、失败行为、分批比例、健康检查端口、强阻断） |

## 交付报告格式

```
## 完成情况
| 任务卡 | 状态 | 提交 | 说明 |
## 门禁结果
（粘贴 type-check / test / build 输出的最后几行）
## 实测结果
（walkthrough 文档的链接；浅色与深色截图存放位置；仍未关闭的问题）
## 跨线需求
（需要 zcode 或 dsh 处理的事项，每条写明接口或文件与原因）
## 未完成与原因
## 给合并者的提示
（与 feat/zcode、feat/dsh 可能冲突的文件与处理建议）
```

遇到以下情况立即停下并在报告里说明，不要自行绕过：需要修改 `frontend/**`、`docs/UI_DESIGN*.md`、`docs/screenshots/**` 之外的文件；契约里的接口行为与页面需要不一致；某个设计要求与 OpenDesign 原型冲突。
