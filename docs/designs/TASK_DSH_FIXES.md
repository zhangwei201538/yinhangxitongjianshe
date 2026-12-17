# dsh 子分支修复任务书 — 本地功能检查问题分配

- **所属分支**：`feat/subsystems-dsh`
- **工作区路径**：`E:/ops_control_center/worktrees/dsh`
- **来源**：2026-12-17 本地演示环境（反重力 + dsh 合并演练树、一次性演示库、1440×900 真实浏览器）逐页签功能检查。**基础设施与运维中心 5 个页签（CMDB 台账、主机巡检、灾备切换演练、中间件参数配置、网络与网关策略）全部通过，无需修改**；以下问题都在可观测性与协同中心。
- **范围**：只修本任务书列出的问题；不要合并 `main` / `integration/rehearsal`；不要改动反重力负责的文件（`backend/aam_portal/**`、`backend/dev_release_hub/**`、`backend/release_audit_hub/**`、`frontend/src/views/subsystems/**`、`frontend/src/components/BankSubsystemShell.vue`、`frontend/src/components/PaasGitopsPanel.vue`、`frontend/src/api/paas.ts`、`tests/test_a4_endpoints.py`）。

## 一、问题清单

### D-1（中）复盘知识库正文 Markdown 未渲染

- **位置**：`frontend/src/views/ObservabilityCollabView.vue:1032`：
  ```html
  <pre class="bank-code-block" style="font-family: var(--b-sans); ...">{{ selectedWiki.content_md || '（文档正文为空）' }}</pre>
  ```
- **现象**：正文里的 `# 标题`、`## 小节`、`- 列表`、`**加粗**` 等 Markdown 原样显示在同一个 `<pre>` 里（实测“支付清算降级与熔断预案”显示为 `# 支付清算降级与熔断预案 ## 分级策略 - L1：…`）。
- **说明**：前端已有现成的安全渲染组件与工具，不要自写 `v-html`：`frontend/src/components/SafeMarkdownView.vue`（props: `content: string`，配套 `SafeMarkdownInline.vue`、`frontend/src/utils/safeMarkdown.ts`，`WikiView.vue:539,596` 已在用）。
- **要求**：详情区正文改用 `<SafeMarkdownView :content="selectedWiki.content_md || ''" />`，空正文保留“（文档正文为空）”提示；样式与银行红黑子系统面板协调（可在 `bank-ops.css` 加少量样式覆盖，不改组件全局行为）。
- **测试**：`frontend/tests/bankSubsystems.spec.ts` 增加：渲染含 `# 标题`、`- 列表` 的 wiki 文档，断言详情区出现 `<h1>`/`<h2>` 与 `<li>`、且不再出现原始 `# ` 文本；含 `<script>`/`onerror` 的正文不产生可执行节点（XSS 安全）。

### D-2（中）“追加进展”和响应人“确认响应”成功后没有提示

- **位置**：`frontend/src/views/ObservabilityCollabView.vue`：
  - `461-468` `submitTimeline()`（成功只 `reloadIncident()`）
  - `470-476` `ackResponder()`（成功只 `reloadIncident()`）
  - `477-484` `submitResponder()`（成功只 `reloadIncident()`）
  三个函数都只有 `catch { notify(errorMessage(err), 'bad') }`。
- **现象**：对比同页其它操作（保存规则、换班、事件状态更新、沉淀 Wiki 都会 `notify(...)` 成功提示），这三个操作点击后页面无任何提示，用户无法判断成功与否（实测时间线 7→8 条、已响应 3/5→4/5 均成功）。
- **要求**：三个操作成功后分别 `notify` 成功提示（例如“处置进展已追加”“响应人已确认响应”“响应人已添加”），失败分支保持不变。
- **测试**：组件测试断言三个操作成功后出现对应提示文本。

### D-3（低）知识库计数在筛选状态下显示成“1 / 1 篇”

- **位置**：`frontend/src/views/ObservabilityCollabView.vue:999`：
  ```html
  <span class="bank-card-meta">{{ filteredWiki.length }} / {{ wikiDocs.length }} 篇</span>
  ```
  `loadWiki()`（187-196 行）把 `wikiQuery.query/category` 传给服务端，`wikiDocs` 已经是过滤后的结果（`backend/obs_collab/router.py:1121-1135` `GET /wiki` 返回过滤后的数组，无总数），所以搜索后分母也是过滤后的数量，出现 `1 / 1 篇`。
- **要求**：二选一：
  1. 另维护全量总数（如初始不带 query 拉一次或单独 `total`），显示改为“命中 X / 共 Y 篇”；
  2. 或把文案改为不暗示总数的“当前筛选 X 篇”。
  无论哪种，搜索/分类筛选后语义要清楚。
- **测试**：搜索过滤后计数显示正确（含 0 命中与恢复空筛选）。

### D-4（低）演示链路数据：子 Span 耗时大于父 Span

- **位置**：`backend/obs_collab/seed.py:57-61` `DEMO_TRACES["tr-cbs-001"]`：
  ```python
  ("span-1", "", "mobile-bank", "POST /api/v1/transfer", "error", 612, 0, ...),
  ("span-2", "span-1", "core-ledger", "ledger.transfer", "error", 590, 12, ...),
  ("span-3", "span-2", "core-ledger", "SELECT accounts FOR UPDATE", "error", 3040, 40, ...),
  ```
  `span-3`（3040ms）远大于父 `span-2`（590ms）和根 `span-1`（612ms），瀑布图上出现“子比父长”。
- **要求**：调整 `tr-cbs-001` 的时长/偏移，使每个子 span 满足 `offset + duration <= 父 span 结束`（例如把 `span-3` 改为 ~520ms，或把 `span-1/span-2` 放大到能容纳 3040ms 的值如 3200/3150；`span-4` 的 offset 与 duration 也要落在 `span-2` 范围内）。`tr-pcc-002`、`tr-dw-003` 目前满足，保持。
- **测试**：`tests/test_obs_collab.py` 增加 seed 数据校验：每条链路中任一 span 的结束时间（`offset_ms + duration_ms`）不超过其父 span 的结束时间（根 span 用 `duration_ms` 比较）；同步检查是否有测试断言依赖旧数值（前端 spec 里的 612/590 是自带 mock，不受影响，后端如有依赖请一并更新）。

## 二、验收门禁

- 后端：`E:/ops_control_center/ops_control_center/.venv/Scripts/python.exe -m pytest tests -q` 全绿（当前 508 个用例）。
- 前端：在 `frontend/` 下 `npm.cmd run type-check && npm.cmd test && npm.cmd run build` 全绿；构建产物无外部 CDN 引用。
- 每项修复（D-1～D-4）附对应回归测试；交付说明列出改动文件、测试名、门禁命令输出。
- 本分支不得修改反重力负责的文件（见文首范围）。
