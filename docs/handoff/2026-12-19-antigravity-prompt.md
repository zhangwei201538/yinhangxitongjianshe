# 反重力（Antigravity）任务提示词 — 银行合规加固（A-7..A-12）

> 把本文件全文作为提示词交给反重力。

## 角色与使命

你是 AETHER-OPS v3.0（五子系统独立架构：FastAPI + SQLAlchemy + Vue 3 + TypeScript + Vite + Tailwind + Pinia）的 **AAM 身份策略与前端体验/安全负责人**。本轮基于 `main`（`b09bee8`）完成银行合规专家审查中分派给反重力的 6 项任务：**运行时职责分离（SoD）拦截、密码生命周期强校验、清除内联样式收紧 CSP、巨石视图拆分、银行级无障碍与双人复核交互组件、以及五子系统 Playwright E2E 冒烟**。

你与 **dsh**（`feat/standalone-dsh`）并行工作。双方各自在自己的 worktree 里改代码，严禁越界触碰对方文件范围，完成后由仓库所有者合并至 `integration/rehearsal` 与 `main`。

## 工作目录、分支与环境

- 主工作区（只读参考，**不要在此改代码**）：`E:\ops_control_center\ops_control_center`（当前 `main`：`b09bee8`）
- 你的 worktree：`E:\ops_control_center\worktrees\antigravity`
- 你的分支：`feat/standalone-antigravity`（先确认并基于最新 `main` `b09bee8` 同步/rebase 或 merge）
- 只在 `worktrees\antigravity` 中修改和提交，不要切到或提交 `main`，不要 push。

同步基线命令参考：
```powershell
cd E:\ops_control_center\worktrees\antigravity
git status
git fetch origin 2>$null; git merge main
```

## 可写范围（越界即停，并在总结里写“跨线需求”）

```text
backend/aam_portal/**
tests/test_subsystem_aam_sso.py 以及你新建的 AAM/SoD/密码策略测试文件
frontend/**
docs/UI_DESIGN*.md
docs/screenshots/**
docs/ui-review/**
```

**不要碰**：
- `backend/core/{crypto,spa_static,config,migrations}.py`（归 dsh）
- `backend/models/**`、`backend/infra_ops/**`、`backend/obs_collab/**`、`backend/release_audit/**`（归 dsh）
- `backend/api/{ssh,batch,cmdb,alerts}.py`、`backend/scripts/**`、`deploy/**`、`docker-compose.yml`、`.env.example`（归 dsh）
- `docs/handoff/**`

> **跨线协作约定**：A-9 清理完前端所有 `style=` 属性后，在交付报告中明确注明“前端内联样式已清零，可通知 dsh 在 D-14 中将 `spa_static.py` 的 `style-src` 收紧为 `'self'`”。

## 全局约束

- **内网离线**：不引入任何运行时外部 CDN、字体、脚本；新依赖走 npm 并锁版本。
- **零信任与诚实性**：前端按钮隐藏仅作体验优化，所有 SoD/密码策略必须在后端强校验；界面上任何“通过/合规/已校验”均来自后端真实字段。
- **安全基线**：严禁 `v-html`、`innerHTML`、`eval()`、`new Function`；Markdown 继续走 `frontend/src/utils/safeMarkdown.ts`。
- **代码质量**：不新增 `any`、`@ts-ignore`、`console.log`；不用大面积 `# noqa` / `skip` 绕过门禁。
- **提交规范**：`type(scope): 描述`，每张任务卡至少一个独立提交。

## 门禁命令

```powershell
# 后端（使用主工作区 venv）
E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe -m pytest tests/test_subsystem_aam_sso.py -q
E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe -m ruff check backend/aam_portal tests

# 前端
cd E:\ops_control_center\worktrees\antigravity\frontend
npm.cmd run type-check
npm.cmd run lint
npm.cmd run lint:css
npm.cmd run format:check
npm.cmd test
npm.cmd run build
```

---

## 任务卡（按优先级顺序执行）

### A-7 强制 SoD（职责分离）运行时拦截（P0）

**现状**：`backend/aam_portal/models.py` 的 `AamRbacMatrix` 已有 `sod_conflicts` JSON 字段，但目前仅作静态存储，缺乏统一的运行时拦截与校验接口。

**目标**：
- [ ] 在 `backend/aam_portal/service.py` 实现统一职责分离策略引擎：`check_sod_conflicts(db, username, action_or_role, target_resource=None)`，拦截互斥角色兼任及自审自批（如 `applicant == approver`、`approver == executor`）。
- [ ] 在 `backend/aam_portal/router.py` 暴露校验与冲突查询接口（如 `POST /api/v1/aam/sod/check`），供其他子系统与前端调用。
- [ ] 每次拦截均写入 `AamAuditLog` 哈希链审计（`event_type="SOD_BLOCKED"`, `status="blocked"`），且明确返回冲突规则标识与原因。
- [ ] 新增回归测试覆盖：互斥角色绑定被拒（409/403）、自审自批被拒、非冲突角色正常放行、审计链校验通过。

---

### A-8 密码生命周期与首次登录强制改密（P1）

**现状**：`AamPolicyConfig.password_rotation_days`（默认 90 天）已建表，但 `backend/aam_portal/sso.py` 登录链路未校验密码账龄，也无强制首次改密流程。

**目标**：
- [ ] 检查用户密码修改时间字段（若 `users` 表缺字段，请在“跨线需求”中标注并先以 AAM 侧扩展表 `AamPasswordPolicyState` 承载，避免改动 `backend/models/models.py`）。
- [ ] 登录认证成功后校验 `password_rotation_days`：超过周期或标记 `must_change_password=True` 时，拒绝直接签发授权码，重定向/返回至 AAM 自包含改密页。
- [ ] 校验新口令复杂度、禁止与当前及最近 N 次历史口令重复（仅存 PBKDF2/SHA-256 哈希，绝不存明文）。
- [ ] 新增单元测试覆盖：过期拦截、改密后放行、历史口令重复被拒。

---

### A-9 清除前端内联样式以支持收紧 CSP（P1）

**现状**：独立子系统视图仍存在硬编码内联样式，阻碍后端将 `style-src` 收紧为 `'self'`：
- `frontend/src/views/subsystems/AamPortalView.vue` 第 785、795 行（`style="align-self: end"`）
- `frontend/src/views/subsystems/ReleaseAuditSubsystemView.vue` 第 387 行（`style="max-width: 480px; margin-bottom: 12px"`）

**目标**：
- [ ] 全面检索 `frontend/src/**` 下所有 `.vue` 与 `.html` 模板中的静态 `style=` 属性（保留确有必要且基于 CSS 自定义属性的动态样式外，全部迁入 CSS 类/tokens）。
- [ ] 更新 `AamPortalView.vue`、`ReleaseAuditSubsystemView.vue` 及其他命中的组件。
- [ ] 在报告中确认“业务视图静态内联样式已清零”，配合 dsh 的 D-14 收紧 CSP。

---

### A-10 巨石视图组件拆分重构（P1）

**现状**：
- `frontend/src/views/ObservabilityCollabView.vue`（约 94 KB）
- `frontend/src/views/InfraOpsView.vue`（约 66 KB）
- `frontend/src/views/subsystems/AamPortalView.vue`（约 40 KB）

体量过大，状态、表格、表单与弹窗强耦合，维护与单测成本高。

**目标**：
- [ ] 按 Tab/业务域将上述 3 个视图拆分为职责单一的子组件（建议置于对应 `components/<domain>/` 目录），主视图仅负责路由/Tab 编排与顶层状态。
- [ ] 保持现有对外行为、样式类名、API 调用契约完全不变；所有既有 Vitest 测试零回归通过。
- [ ] 确保单个拆解后的视图/子组件尽量控制在 350 行以内（特殊复杂表格可放宽至 500 行）。

---

### A-11 银行级无障碍（a11y）与高危操作交互组件（P2）

**现状**：`frontend/src/views/subsystems/` 下 3 个子系统视图检索 `aria-*` 属性为 **0 处**；同时缺乏统一的双人复核与变更单号（CR）确认弹窗组件。

**目标**：
- [ ] 为 `AamPortalView.vue`、`DevReleaseHubSubsystemView.vue`、`ReleaseAuditSubsystemView.vue` 及其子组件补齐语义化标签与 `aria-label`、`aria-describedby`、`aria-live`、`role="dialog"` / `aria-modal="true"`，弹窗支持 `Esc` 关闭与焦点管理。
- [ ] 新增两个通用组件（附带 Vitest 单测）：
  - `DualControlModal.vue`（双人复核/变更单号 CR 输入/审批意见校验）
  - `DangerConfirmModal.vue`（高危操作倒计时 + 输入目标资源名二次确认）

---

### A-12 五子系统 Playwright E2E 冒烟（P2）

**目标**：
- [ ] 在 `frontend/e2e/` 新增最小可用 Playwright E2E 测试套件（不破坏离线构建；可在 CI 按需执行），覆盖：
  1. 未登录访问任意业务子系统跳转 AAM 登录页；
  2. AAM 登录一次后跨子系统免密 SSO 切换；
  3. 单点登出后各子系统会话失效；
  4. `viewer` 只读角色访问写操作被拒；
  5. 桌面端与移动端视口无横向溢出。
- [ ] 在 `frontend/package.json` 添加 `test:e2e` 脚本与简要运行说明。
