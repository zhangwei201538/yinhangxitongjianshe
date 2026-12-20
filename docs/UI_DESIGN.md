> **已由 v3.0 取代**：本文档描述早期 Graphite Ledger 视觉方案，现已由 [UI_DESIGN_V3.md](./UI_DESIGN_V3.md)（Bank Ledger Pro v3.0，浅色默认 + 值班深色双主题）正式取代，仅保留作历史演进参考。三轮/四轮收尾验收记录见 [ui-review/2026-12-20-round4-wrapup.md](./ui-review/2026-12-20-round4-wrapup.md)。

# 界面视觉优化说明

第二轮视觉调整参考了 OpenDesign 的 `design-taste-frontend` 与 `web-design-guidelines` 资源。`design-taste-frontend` 本身声明不适用于仪表盘、数据表和复杂产品界面，因此只把其中“反 AI 套路”的原则用在登录页与品牌表面；控制台主体按企业级数据产品的克制风格处理，并继续用 `web-design-guidelines` 做可访问性与表单检查。

## 视觉方向：Graphite Ledger（石墨与铜）

第一版“深空蓝 + 青色发光”仍带有明显的通用深色科技模板感。第二版改为中性石墨底色 + 单一低饱和铜色品牌锚点：

- 背景：`#0b0e12`
- 表面：`#12171f` / 提升层 `#171e28`
- 边框：`#2a3441`
- 主文字：`#e6ebf1`、次文字：`#9aa7b6`
- 品牌铜色：`#d08a52`（主按钮配深色文字）
- 语义状态：成功 `#5fbf8f`、警告 `#e2a03f`、阻断 `#e06c75`

具体变化：

- 去掉背景径向彩色光晕，改为单一石墨渐变
- 去掉卡片渐变与玻璃拟态，改为实色面板和 1px 边框
- 去掉青色/紫色主色，全局统一为一个铜色 accent
- 主按钮改为平色，无 hover 位移、无彩色外发光
- 登录页从“左营销区 + 四张能力卡”的大幅 Hero 改为紧凑的企业登录卡
- 移除“RELEASE CONTROL / AUDIT CONFIGURATION / CONTROL PLANE”等英文装饰眉题
- 移除页面编号、装饰性大写文字与多余的大圆角标签
- 流水线概览从四张独立 KPI 卡片改为一条紧凑摘要条
- 图表改用石墨、铜、钢蓝、灰绿的克制配色，去除阴影发光和彩虹热力图
- Toast 移至右下角，避免遮挡顶部栏

## 设计系统

`frontend/src/styles/main.css` 定义语义 token：

- `--color-bg / --color-surface / --color-surface-raised / --color-border`
- `--color-text / --color-muted / --color-subtle`
- `--color-brand / --color-brand-strong / --color-brand-ink`
- `--color-success / --color-warning / --color-danger`
- `--radius-control / --radius-card / --radius-overlay`
- `--shadow-overlay / --focus-ring / --space-page`

`frontend/tailwind.config.js` 增加 `brand` 色阶。全站原有的 `cyan-*` / `indigo-*` / `sky-*` 工具类已统一迁移到 `brand-*`，紫色工具类迁移到中性 `slate-*`，避免同一页面出现多套 accent。

共享样式与组件：

- `.page-shell`、`.page-header`、`.page-title`、`.page-description`
- `.btn / .btn-primary / .btn-secondary / .btn-ghost / .btn-danger`
- `.field-label / .field-input / .field-hint`
- `.status-badge` 语义色变体
- `.table-shell`、`.info-callout`、`.code-block`
- `.auth-shell / .auth-card`
- `.audit-workbench / .doc-editor / .action-bar / .verdict-hero`
- `.result-tabs / .result-tab-active`
- `.settings-section`
- `components/PageHeader.vue`
- `components/StatusBadge.vue`
- `components/ReleaseAuditResult.vue`

## 页面改动

- **登录页**：居中品牌标识 + 420px 实色登录卡；本地登录/AAM 入口保留；无营销 Hero、无功能列表、无装饰性轨道。
- **壳层**：平色侧栏与顶栏，导航分组「运维管控 / 发布审核」，当前项 `aria-current="page"`，新增跳主内容链接。
- **发布流水线**：紧凑摘要条、表单和表格主位；PaaS 状态语义徽标。
- **发布环境资产**：筛选条、可折叠编辑表单、状态徽标；宽表格可滚动。
- **发布审核**：审核对象与文档编辑分成两步；完成审核后滚动到通栏结果，Trace 与系统报告用标签页切换。
- **审核记录**：摘要表格 + 同页详情，支持报告/Trace 切换。
- **发布规范库**：新增与检索双栏，结果区域 `aria-live`。
- **审核设置**：运行模式 / 模型连接 / 推理参数三段式；API Key 只写不读提示。
- **其他运维页面**：通过 `glass-card`、`cyber-btn`、`cyber-input`、`brand-*` 工具类和图表配色统一获得同一套石墨铜色视觉。

## 可访问性与响应式

- `color-scheme: dark` 与 `theme-color` 元信息
- 标题 `text-wrap: balance`
- 交互控件 `touch-action: manipulation`
- 表格容器可聚焦并带 `aria-label`
- 表单使用 label，错误信息与字段关联
- 焦点环 3px 铜色透明环；`prefers-reduced-motion` 下关闭过渡
- 768/1024/1280 断点下自动单列、隐藏次要信息、编辑器收缩

## 视觉截图

![登录页](screenshots/login-redesign.png)

![发布流水线](screenshots/release-pipelines-redesign.png)

![发布审核结果](screenshots/release-audit-redesign.png)

![PaaS 流水线可视化](screenshots/release-pipelines-visual.png)

![标准化流水线](screenshots/release-standard-pipelines.png)

![批量机部署](screenshots/release-batch-deploy.png)
