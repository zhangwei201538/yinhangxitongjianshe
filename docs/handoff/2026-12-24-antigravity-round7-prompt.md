# 反重力七轮任务提示词 — AAM 安全、真实业务表单与前端契约（A-57..A-75）

> 把本文件全文交给反重力。完整证据、行号、共享契约和验收以 `docs/designs/TASK_ANTIGRAVITY_ROUND7_FIXES.md` 为准。

## 角色与工作区

你是 AETHER-OPS 的 AAM 身份安全与五子系统前端负责人。主工作区只读，基线 `main@7892aa2a6cdf89179cbcacd995a448c3de64df4a`。

- 只在 `E:\ops_control_center\worktrees\antigravity` 修改和提交，分支 `feat/standalone-antigravity`。
- 先确认状态并 `git merge main`；已有未跟踪 `frontend/coverage/` 不得提交。
- 不 push、不动 main、不部署、不碰真实 DB。dsh 并行负责 D-66..D-87；合并顺序先反重力后 dsh。

## 必须完成的任务

### P0：身份与可触发业务缺陷

1. **A-57**：`/aam/sessions` 不再向 viewer 泄露可直接 replay 的 `aam_sso`；列表和撤销使用公开主键，不给 raw session_id。
2. **A-58**：v35 安全纪元覆盖 SSO/OIDC；改密、重置、禁用、降权后旧 Cookie/token 全部失效，userinfo/introspect fail-closed。
3. **A-65**：服务门户 environment/permission/release-window 表单和状态/进度 DTO 全面对齐，消除必 422 和 live 空数据。
4. **A-66**：交接班创建、展示和指定人签收闭环，其他人无越权按钮。
5. **A-67**：DR/BCM 禁止默认 execution 1 和 step undefined，所有动作绑定当前 execution/step_index。
6. **A-68**：SSH 录像用真实 session_id 回放，修正活跃会话与 WORM digest/error 映射。
7. **A-69**：ITSM 豁免 ticket_id 用数值 ID、复盘 outcome 合法、failed 不再回退 draft，修复审批链 payload。

### P1：安全补强与剩余生产缺陷

- **A-59/A-60**：高危 MFA 在既有 SSO/强制改密统一执行；MFA 轮换需再认证且确认前不破坏旧因子。
- **A-61**：redirect_uri 强制比对、授权码原子单次兑换、跨 client 不得吊销 JTI。
- **A-63**：修复 Vitest 网络泄漏/30s 超时和 Playwright 移动场景失败、共享数据竞态及假 skip；新增 A-57/A-58 真实浏览器回归。
- **A-64**：ECharts 5.6.0 升级到已修复 6.1.0，验证 named-line tooltip 与全部图表/CSP。
- **A-70**：auditor/sec_admin/sys_admin 不再被前端降级 viewer。
- **A-71/A-72/A-73**：FinOps 响应映射；移除必失败的 TOFU auto；capabilities 错误不得假扮 simulation；inbox 深链到准确 tab/resource/action。

### P2：隔离与质量

- **A-62**：DEV_AUTO_APPROVE 仅限 loopback + 专用测试 client，保留生产拒绝。
- **A-74**：BaseModal 可访问性、dormant exports、陈旧策略/占位文案、UI_DESIGN_V3 外部会话痕迹、按域拆分 round3Subsystems、AAM RBAC N+1 和大 lazy chunk 实测。
- **A-75**：逐卡测试与提交，完整门禁和交付报告。

## 关键共享契约

- 反重力独占 v35，dsh 独占 v36；不得覆盖对方迁移。
- QA waiver 必须逐 finding ID，UAT/gate/application/version/image_digest 精确绑定；旧空值在严格模式不是通配符。
- 封网只接受正式、active、未过期、编号和 ticket_id 匹配的豁免，任意文本不得放行。
- E2E 的账号/业务数据必须确定且一次性；dsh 将 CI 设成 failed=0 且非预期 skipped=0，不能靠 skip 或 --list 通过。

## 实测基线（必须复测，不得照抄为交付结果）

- Ruff/mypy 静态通过；五套前端 build 通过。
- Vitest coverage：55 文件/286 用例通过，1 文件/1 用例超时；`dev-release-hub.test.ts:532` 单独运行通过，多 spec 有真实 localhost:3000 连接错误。
- Playwright 配 admin：24 passed / 13 skipped / 1 failed；移动场景 17 因异步 app 选项竞态在 `subsystems-smoke.spec.ts:314` 失败。
- npm audit：ECharts moderate XSS；pip-audit 无已知漏洞。

## 边界与验收

可写 `frontend/**`、`backend/aam_portal/**`、`tests/test_aam_*.py`、AAM/UI 文档；仅 A-58/A-60 可碰 `backend/core/migrations.py` 的 v35 和相应迁移测试。不得修改 dsh 的 backend/deploy/CI/tests 范围。

每张卡先补旧代码会失败的测试，再实现。最终跑 AAM pytest/ruff、前端 type-check/lint/lint:css/format/coverage/build、完整 Playwright；真实 Cookie/code/token 和图表/CSP 需要浏览器证据。交付逐项列 file:line、实际 passed/failed/skipped 和限制，未完成不得宣称完成。
