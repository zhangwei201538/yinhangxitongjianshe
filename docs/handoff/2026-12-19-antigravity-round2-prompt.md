# 反重力（Antigravity）二轮任务提示词 — 银行级产品体验、合规工作流与质量门禁（A-13..A-18）

> 把本文件全文作为提示词交给反重力。

## 角色与使命

你是 AETHER-OPS v3.0（五子系统独立架构：FastAPI + SQLAlchemy + Vue 3 + TypeScript + Vite + Tailwind + Pinia）的 **AAM 身份策略与全平台前端体验/测试门禁负责人**。

本轮基于银行开发、业务、产品、测试四维专家评审结果，在上一轮 A-7..A-12（当前分支 HEAD：`d735973`）基础上，完成 **6 项高价值产品与质量升级（A-13..A-18）**：**统一待办中心与全局搜索、ITSM 变更与双人复核令牌联调、QA 质量门禁/UAT 视图、管理层 DORA/合规大盘与发布全景、彻底清零内联样式与移动端值班优化、以及前端覆盖率与核心业务 E2E 门禁**。

你与 **dsh**（`feat/standalone-dsh`，负责 D-20..D-26）并行工作。严禁越界修改对方文件范围；若前后端接口尚未合入，请严格按契约定义 TypeScript 类型并在本地用 mock/Vitest 验证，待合并后联调。

## 工作目录、分支与环境

- 主工作区（只读参考，**不要在此改代码**）：`E:\ops_control_center\ops_control_center`（当前 `main`：`b09bee8`）
- 你的 worktree：`E:\ops_control_center\worktrees\antigravity`
- 你的分支：`feat/standalone-antigravity`（当前 HEAD：`d735973`；如仓库所有者已合并上轮分支到 `main`，先 `git merge main` 同步再开工）
- 只在 `worktrees\antigravity` 中修改和提交，不要切到或提交 `main`，不要 push。

## 可写范围（越界即停，并在总结里写“跨线需求”）

```text
backend/aam_portal/**
tests/test_aam_*.py 以及你新建的 AAM/双人复核令牌测试文件
frontend/**
docs/UI_DESIGN*.md
docs/FRONTEND_ROUTE_MAP.md
docs/screenshots/**
docs/ui-review/**
```

**不要碰**：
- `backend/core/**`、`backend/models/**`、`backend/itsm_hub/**`、`backend/qa_gate/**`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/release_audit/**`（归 dsh）
- `backend/api/{ssh,batch,cmdb,alerts,pipelines}.py`、`backend/scripts/**`、`deploy/**`、`docker-compose.yml`、`.github/workflows/ci.yml`（归 dsh；CI 改动请在总结中写明需要 dsh 接入的命令）
- `docs/handoff/**`

## 全局约束

- **内网离线**：禁止运行时外链 CDN/字体/脚本；新增依赖必须锁版本。
- **诚实性原则**：所有审批状态、双人复核、测试覆盖率、漏洞扫描、DORA 指标均来自后端真实返回，接口未接入/字段缺失时明确展示“未接入 / 待校验”，严禁前端写死假“通过”。
- **零内联样式与安全基线**：严禁 `v-html`、`innerHTML`、`eval()` 与静态 `style=`（含 ECharts tooltip 字符串）。
- **代码质量**：不新增 `any`、`@ts-ignore`、`console.log`；单组件尽量 ≤ 350 行。
- **提交规范**：`type(scope): 描述`，每张任务卡至少一个独立提交。

## 门禁命令

```powershell
# 后端（AAM 相关）
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m pytest tests/test_aam_sod.py tests/test_aam_password_lifecycle.py tests/test_aam_dual_control.py -q
& $PY -m ruff check backend/aam_portal tests/test_aam_*.py

# 前端
cd E:\ops_control_center\worktrees\antigravity\frontend
npm.cmd run type-check
npm.cmd run lint
npm.cmd run lint:css
npm.cmd run format:check
npm.cmd run test:coverage
npm.cmd run build
```

---

## 任务卡（按优先级顺序执行）

### A-13 统一工作台（My Inbox 待办中心）、全局搜索（Cmd+K）与跨子系统上下文透传（P0）

**背景**：拆分为 5 个独立子系统后，用户需跨域名来回切换，缺少跨系统的统一待办聚合与全局直达入口。

**目标**：
- [ ] 在公共顶栏新增 **App Switcher（子系统切换器）**，跳转时自动通过安全 query（如 `?app=<app_code>&env=<env>`）透传当前应用与环境上下文，目标子系统启动时自动恢复筛选状态。
- [ ] 新增 **统一待办抽屉 / 视图（`MyInboxDrawer.vue`）**：聚合展示“待我审批（权限/发布/变更）”“待我复核（双人复核）”“待我认领（告警/故障）”，提供未读角标与一键跳转处理（对接 dsh D-20 统一待办接口 `/api/v1/itsm/inbox`，本地缺接口时走优雅降级与类型 mock）。
- [ ] 新增 **全局快捷搜索弹窗（`GlobalCommandPalette.vue`，支持 `Ctrl+K` / `Cmd+K`）**：支持按应用名、主机 IP、变更单号（CR）、告警 ID、Wiki 标题检索与键盘上下键直达。
- [ ] 补充 Vitest 单测覆盖上下文透传、快捷键开关、待办筛选与降级态。

---

### A-14 ITSM 变更审批与重大故障前端闭环 + 双人复核令牌联调（P0）

**背景**：A-11 已构建 `DualControlModal.vue`，但尚未接入真实的后端双人复核令牌校验与银行 ITSM 变更/重大故障流程页面。

**目标**：
- [ ] **AAM 侧后端（归反重力）**：在 `backend/aam_portal/{models,service,router}.py` 实现一次性 **双人复核授权令牌** 接口：
  - `POST /api/v1/aam/dual-control/challenge`（发起复核请求，绑定 `action`、`resource_id`、`requester`、TTL）
  - `POST /api/v1/aam/dual-control/approve`（第二人验证密码/TOTP 后签发短时一次性 `approval_token`，**强制校验 `approver != requester` 并复用 A-7 SoD 引擎**，写入 `AamAuditLog` 哈希链）
  - `POST /api/v1/aam/dual-control/verify`（供业务子系统校验并原子消费 `approval_token`）
  - 补充 `tests/test_aam_dual_control.py` 覆盖自审拒绝、重放拒绝、过期拒绝、正常放行。
- [ ] **前端页面**：改造 `DualControlModal.vue` 对接上述真实令牌流；新增 **变更单管理视图（`ChangeRequestPanel.vue`）**（常规/重大/紧急分级、CAB 会签状态、影响面与回退方案必填校验、PVT 生产验证关闭）与 **重大故障（P1）快报/RCA 整改追踪卡片**（对接 dsh D-20 接口契约）。

---

### A-15 QA 质量门禁与测试管理前端视图（UAT 签字 / 扫描卡点 / 环境看板）（P1）

**背景**：研发交付与发布审核之间缺少“测试验证与准入”可视化闭环。

**目标**：
- [ ] 在研发交付/发布审核前端新增 **质量门禁面板（`QualityGatePanel.vue`）**（对接 dsh D-22 接口契约）：
  - 展示测试计划执行结果、自动化测试覆盖率、SBOM/镜像漏洞（Critical/High 数量）与 SAST 扫描状态；
  - 展示 **UAT 验收签字单**（签字人、签字时间、验收结论、附件/说明）及在线签字操作（非通过项醒目标红并阻断发布按钮）；
  - 新增 **SIT / UAT / 准生产环境占用看板**（显示当前版本基线、占用人/变更单号、锁定状态）。
- [ ] 遵循诚实性原则：未接入扫描器或未上传报告时明确显示“未配置 / 未采集”，绝不显示绿色通过。

---

### A-16 管理层度量大盘（DORA / SLA / 合规健康度）与端到端发布全景（P1）

**目标**：
- [ ] 新增 **管理层度量与合规大盘视图（`ExecutiveMetricsPanel.vue`）**：
  - DORA 四大核心指标卡片与趋势图（部署频率、变更前置时间、变更失败率、MTTR）；
  - 系统分级（核心 A / 重要 B / 一般 C）SLA 达标率与错误预算消耗；
  - 银行合规健康度雷达/指标卡（未确认 SSH 指纹主机数、超期未改密账号数、封网期状态、审计哈希链完整性）。
- [ ] 新增 **版本端到端发布全景时间线（`ReleaseJourneyTimeline.vue`）**：在一个视图串联展示单个版本的 `变更单 CR → 镜像构建 → QA/UAT 门禁 → 合规审核 → 灰度发布 → 生产指标验证`。

---

### A-17 彻底清除 ECharts Tooltip 内联样式 + 移动端值班体验优化（P1）

**现状**：上轮验收发现 `frontend/src/charts/tooltips.ts` 第 42、45、62 行仍残留 3 处 `style="..."` 字符串，阻碍全站 CSP 彻底收紧至 `style-src 'self'`。

**目标**：
- [ ] 重构 `frontend/src/charts/tooltips.ts`，消除全部内联 `style=`，改为纯 CSS 类名（样式定义在 `frontend/src/styles/` 中）或 ECharts 原生样式配置；全文正则检索 `\sstyle=` 为 0 处。
- [ ] 优化移动端值班体验（`< 768px` 视口）：为待办审批、告警确认/认领、P1 故障时间线增加移动端底部快捷操作栏（适配 `safe-area-inset-bottom`），保证单手可完成审批与告警响应且无横向溢出。

---

### A-18 前端覆盖率门槛与核心业务 Playwright E2E 扩充（P2）

**目标**：
- [ ] 在 `frontend/vitest.config.ts` 配置合理的覆盖率门槛（如语句/分支基线阈值），确保 `npm run test:coverage` 通过。
- [ ] 扩充 `frontend/e2e/subsystems-smoke.spec.ts`（或拆分业务用例），覆盖：
  1. 跨子系统 App Switcher 上下文透传；
  2. 全局 `Ctrl+K` 搜索直达；
  3. 双人复核弹窗（自审拦截提示与正常提交）；
  4. `viewer` 只读越权拦截与移动端值班视图无横向溢出。
- [ ] 在交付总结中给出可直接粘贴进 `.github/workflows/ci.yml` 的前端覆盖率与 E2E 执行步骤，交由 dsh 在 D-26 统一接入 CI。
