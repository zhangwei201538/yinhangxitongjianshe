# 银行研发运维一体化平台统一前端设计规范（UI Design v3.0）

- **设计系统代号**：Bank Ledger Pro v3.0（银行企业级金融控制台）
- **OpenDesign 本地项目**：`bank-unified-ops-platform`（项目名：`银行研发运维一体化平台`，`conversationId`: `7684ae4d-8f45-4e57-b891-1d2b3039a9e6`）
- **前端样式落地**：
  - [tokens.css](../frontend/src/styles/tokens.css)
  - [main.css](../frontend/src/styles/main.css)
  - [tailwind.config.js](../frontend/tailwind.config.js)
- **约束基线**：100% 银行内网离线构建可用（严禁引入任何外部 CDN 样式、字体或脚本）；严禁 `v-html` XSS 注入、AI 霓虹发光、玻璃拟态 `backdrop-filter` 与装饰性渐变背景。

---

## 1. OpenDesign 本地原型清单

| 序号 | OpenDesign 原型文件 | 覆盖范围与核心交互设计 |
| :---: | :--- | :--- |
| 0 | `tokens.css` | 浅色默认（`:root` / `[data-theme="light"]`）与深色值班（`[data-theme="dark"]`）完整 CSS 变量表，兼顾存量页面 `html.dark` 兼容 |
| 1 | `design-system.html` | 金融级色板、排版与等宽数字规范、主/次/危险/禁用按钮、高密度数据表、表单校验态、抽屉（Drawer）与高危二次确认弹窗（Modal） |
| 2 | `workbench-shell.html` | 双层导航壳层（左侧应用菜单 + 上方 8 大功能菜单 + 右上角头像下拉「申请应用权限/我的权限申请」+ 通知 `@` 徽标）与角色化总览工作台 |
| 3 | `dev-release-pipeline.html` | 研发发布 4 页签工作台：三维分层变量库 & Excel 导入预检 Diff、零 YAML 傻瓜式可视化流水线泳道 + 右侧配置抽屉、SoD 三权分立与测试二次比对冻结包三大件（变量修改手册 / 本次改造内容 / 程序版本包介质） |
| 4 | `app-cmdb-collab.html` | 应用中心（档案 + 离线 SVG/Mermaid 架构图 + 关联 CMDB 服务器 + 维护公告）、CMDB「+ 新增应用」纳管向导、监控告警 `@` 协同处理流（一键沉淀 Wiki）、独立业务 Wiki 目录树与统一软件/国产化升级包制品库 |

---

## 2. 视觉主题与 Design Tokens 规范

### 2.1 双主题切换机制
- **默认主题（金融浅色专业版）**：由 `:root` 与 `[data-theme="light"]` 定义，面向白天长时值守与高频表单/表格操作，采用低饱和冷灰白画布（`#f3f5f8`）、纯白信息面板（`#ffffff`）与 1px 精密分隔线（`#d8e0ea`），有效降低长时间阅读视觉疲劳。
- **可选主题（深色值班监控版）**：由 `[data-theme="dark"]` 定义（并向后兼容尚未切出老壳层的 `html.dark:not([data-theme="light"])`），面向夜间值班监控大屏与 Web SSH 终端协同。
- **向后兼容契约**：保留 `--color-bg`、`--color-surface`、`--color-surface-raised`、`--color-border`、`--color-text`、`--color-muted`、`--color-brand`、`--color-success`、`--color-warning`、`--color-danger` 及 `--bg-deep`、`--bg-panel`、`--cyan`、`--emerald`、`--amber`、`--crimson` 等历史别名，确保存量 16 个旧页面在分批重构前无样式回归。

### 2.2 核心色板与语义令牌

| 类别 | Token 变量 | 金融浅色（默认） | 值班深色（可选） | 用途说明 |
| :--- | :--- | :--- | :--- | :--- |
| 画布背景 | `--color-bg` | `#f3f5f8` | `#0b0e12` | 全局工作台底色 |
| 主面板 | `--color-surface` | `#ffffff` | `#12171f` | 卡片、表格、弹窗容器 |
| 抬升表面 | `--color-surface-raised` | `#f8fafc` | `#171e28` | 表头、筛选条、次级容器 |
| 细分隔线 | `--color-border` | `#d8e0ea` | `#2a3441` | 1px 实体边框，替代阴影堆叠 |
| 金融主锚 | `--color-brand` | `#16528e` | `#4b89cc` | 主按钮、当前导航轨、主链接 |
| 辅助锚点 | `--color-accent` | `#9a6332` | `#d08a52` | 图表辅助序列、次级分类标记 |
| 正文墨色 | `--color-text` | `#111827` | `#e6ebf1` | 高对比度主正文 |
| 合规成功 | `--color-success` | `#15803d` | `#5fbf8f` | 审核通过、在线、已签核冻结 |
| 警告待办 | `--color-warning` | `#b45309` | `#e2a03f` | 待测试二次比对、待审批 |
| 红线阻断 | `--color-danger` | `#be123c` | `#e06c75` | AI 红线阻断、P1 告警、回滚 |

### 2.3 三环境隔离徽标与等宽数据排版
- **三环境徽标**（`.env-pill`）：
  - `.env-pill-dev`：开发环境镜像与变量（钢蓝）
  - `.env-pill-preprod`：模拟生产验证环境（琥珀金）
  - `.env-pill-prod`：生产发布受控环境（深绛红，强调禁手工直推）
- **数字与 Digest 等宽**：使用 `.tabular-mono`（`font-family: var(--font-mono); font-variant-numeric: tabular-nums;`），统一用于镜像 `SHA256 Digest`、版本号、时间戳、主机 IP 与变量 Key。
- **本地离线字体栈**：`--font-sans` 采用 `'Segoe UI Variable', 'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei'` 系统字体栈；`--font-mono` 采用 `'JetBrains Mono', 'Cascadia Code', 'Fira Code', Consolas`。

### 2.4 间距、圆角与 Tailwind CSS 映射
- **圆角尺度**：`--radius-xs: 4px`（微标签）、`--radius-control: 6px`（按钮/输入框）、`--radius-card: 8px`（表格/面板）、`--radius-overlay: 12px`（抽屉/弹窗）。
- **Tailwind CSS 扩展**（`frontend/tailwind.config.js`）：
  - `brand-50..950`：银行金融深蓝主色阶
  - `copper-300..600`：克制铜棕辅助色阶
  - `surface` / `ink` / `line` / `status` / `env`：直接映射至 CSS 变量，组件使用 `bg-surface`、`text-ink`、`border-line` 即可自动响应浅/深主题切换。

---

## 3. 锁定双层导航与核心入口规范

已全面落地为当前平台前端信息架构与壳层基线（8 大核心功能域 + 安全与治理，旧路由均已收口并重定向），严格遵循以下布局骨架：

1. **上方功能菜单（Top Primary Nav，高度 `52px`）**：
   - 水平排列 **8 大核心功能域**：`总览`、`应用中心`、`研发发布`、`镜像仓库`、`监控协同`、`基础设施`、`业务 Wiki`、`软件制品库`。
   - 顶栏右侧固定放置：`安全与治理` 入口（按权限展示）、`通知 @未读数` 气泡、浅/深主题切换开关、**用户头像下拉菜单**。
2. **左侧应用菜单（Left App Rail，宽度 `240px`）**：
   - 顶部内置应用名称/编码过滤框。
   - 固定首项为 **`🌐 全局视角`**，其下仅展示 **`我的授权应用`**（带应用编码、等级与用户在该应用内的角色标牌如 `Dev` / `QA` / `Ops`）。
   - **禁止**在左侧应用菜单放置「新增应用」或「申请应用权限」按钮。
3. **新增应用入口锁定**：
   - 统一位于 **「基础设施 → CMDB」** 内的 **`+ 新增应用`** 向导；保存后自动写入应用档案并刷新左侧应用菜单。
4. **权限申请入口锁定**：
   - 统一位于 **「右上角用户头像下拉菜单」** 中的 **`申请应用权限`** 与 **`我的权限申请`**，支持选择目标业务系统、角色、环境范围、有效期与申请理由。
5. **上下文条（Context Bar，高度 `44px`）**：
   - 位于主工作区顶部，实时展示当前选中的应用名称、编码、等级、三角色负责人及环境快捷切换（`全部 / DEV / PREPROD / PROD`）。

---

## 4. 组件与业务页面落地规范

- **表格（`.table-shell`）**：单行紧凑高度，表头固定 `#f8fafc`（浅色）/ `#171e28`（深色），状态列必须使用 `.status-badge`（色点 + 文字双重语义）。
- **紧凑 KPI 摘要条（`.bank-kpi-strip`）**：4 栏等分实线分隔条，禁止使用大体积渐变卡片。
- **三维变量与 Excel 预检**：表格需清晰展示生效来源层级（`版本-节点级 > 版本-公共级 > 环境-节点级 > 环境-公共级`），导入预检弹窗逐行区分 `新增 / 修改 Diff / 跳过 ***MASKED*** / 报错行号`。
- **傻瓜式可视化流水线**：采用横向「阶段泳道 + 步骤卡片」与右侧抽屉（Drawer）纯点击参数配置，严禁要求用户手写 YAML。
- **测试二次比对冻结包三大件（`ReleaseBundle`）**：在签核详情页以三栏结构化卡片锁定展示「**① 变量修改手册**」「**② 本次改造内容**」「**③ 对应程序版本包介质**」与不可变 `SHA256 Digest`。
- **离线架构图与安全富文本渲染**：
  - [MermaidDiagram.vue](../frontend/src/components/MermaidDiagram.vue)：构建期打包 `mermaid`（零 CDN），通过路由懒加载并强制 `securityLevel: 'strict'` 与浅/深主题同步，采用 `DOMParser` 安全插入 SVG。
  - [SafeMarkdownView.vue](../frontend/src/components/SafeMarkdownView.vue) & [AuthImage.vue](../frontend/src/components/AuthImage.vue)：基于词法 Token 实现零依赖离线代码语法高亮与鉴权 Blob 图片渲染，杜绝 `v-html`。
- **共享原语与模块化目录**（[shared/](../frontend/src/components/shared/)）：
  - `SubTabs.vue`：统一子页签切换条（`.result-tabs` / `.result-tab-active`）。
  - `ErrorBanner.vue`：语义化错误与告警提示条，支持重试动作。
  - `DataTable.vue`：统一表格外框与加载态/空态占位渲染。
  - 业务拆分目录：`components/apps/`、`components/cmdb/`、`components/collab/`、`components/pipeline/`、`components/release/`、`components/variables/`。

---

## 5. 质量工程、门禁与实测截图（2026-12-16 复检）

- **静态检查与代码规范**：
  - `vue-tsc --noEmit`（TypeScript 全量类型检查）
  - ESLint（`frontend/eslint.config.mjs`，含 `vue/no-v-html: error`）
  - Stylelint（`frontend/.stylelintrc.json` + Prettier `.prettierrc.json`）
  - Vitest + V8 覆盖率（`frontend/vitest.config.ts`，输出 `text / html / json-summary`）
- **实测验收截图（1440×900，浅色 / 深色双主题）**：
  - 登录与全局工作台：[登录页（浅色）](./screenshots/v3/v3-login-light.png)、[总览（浅色）](./screenshots/v3/v3-dashboard-light.png)、[总览（深色）](./screenshots/v3/v3-dashboard-dark.png)
  - 应用与资产协同：[应用中心（浅色）](./screenshots/v3/v3-apps-light.png)、[应用中心（深色）](./screenshots/v3/v3-apps-dark.png)、[监控与协同（浅色）](./screenshots/v3/v3-monitor-collab-light.png)、[监控与协同（深色）](./screenshots/v3/v3-monitor-collab-dark.png)
  - 研发发布与知识治理：[研发发布（浅色）](./screenshots/v3/v3-dev-release-light.png)、[研发发布（深色）](./screenshots/v3/v3-dev-release-dark.png)、[业务 Wiki（浅色）](./screenshots/v3/v3-wiki-light.png)、[安全与治理（浅色）](./screenshots/v3/v3-governance-light.png)、[安全与治理（深色）](./screenshots/v3/v3-governance-dark.png)
