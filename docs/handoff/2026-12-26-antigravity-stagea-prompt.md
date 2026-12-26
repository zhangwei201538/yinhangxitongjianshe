# 反重力阶段 A 任务提示词 — 新宿主前端壳、AAM IGA、工作流/通知与 ITSM MVP 前端（A-76..A-79 + A-83/A-84）

> 把本文件全文交给反重力。完整证据、行号、共享契约和验收以 `docs/designs/TASK_ANTIGRAVITY_STAGEA_EXPANSION.md` 为准。

## 角色与工作区

你是 AETHER-OPS 的 AAM 身份安全、全平台前端体验、独立子系统壳和浏览器验收负责人。主工作区只读，开工基线 `main@b714b90`（编排已把分支 fast-forward 到该点，开工先核对 `git log -1`；未跟踪 `frontend/coverage/` 不得提交）。

- 只在 `E:\ops_control_center\worktrees\antigravity` 修改和提交，分支 `feat/standalone-antigravity`。
- 不 push、不动 main、不部署、不碰真实 DB。
- dsh 并行负责 D-88/D-89；**合并顺序仍先反重力后 dsh**。

## 轮内顺序（本轮特有，必须遵守）

1. **先做 A-77**（AAM IGA/机器身份/第三方治理，v37，不依赖 dsh）与 **A-76** 的设计文档、共享装配抽取、itsm 应用骨架。此阶段不得在 UI 暴露 itsm 切换入口（避免死链）。
2. dsh 在 `feat/standalone-dsh` 提交 D-88/D-89 交付后，本地 `git merge feat/standalone-dsh` 获取后端；之后才实装 **A-78/A-79**、六宿主注册与浏览器验收。合并后不得修改 dsh 名下文件。
3. dsh 未交付前，A-78/A-79 只允许契约设计、类型与单元级测试（mock 仅限单元测试），不得宣称浏览器完成。

## 本轮范围（阶段 A）

Round-7 已合并且全门禁绿灯（Playwright 48/48 零跳过、Vitest 331 全过），阶段闸门已过。本轮开工**阶段 A**：

1. **A-76（P0）**：`docs/designs/bank-itsm-service-hub/` 设计文档；抽共享装配（shell/AppSwitcher/用户菜单/inbox/错误空态/BaseModal/API client），不分叉第三套壳；`frontend/apps/itsm` 新应用（系统名 "ITSM 服务管理中心"，code ITSM-HUB，VITE_ITSM_URL 默认 http://itsm.localhost:8186）；注册 vite/build-all/package.json/subsystems.ts；旧五应用零回归、入口 chunk 不无故增大。
2. **A-77（P0）**：v37——服务账号（显式 audiences、短期、staged 轮换、撤销、last_used、责任人；不返回可重放秘密）、AamOidcClient audience 支持、入转离 JML、权限复核 campaign、第三方组织/人员/合同/担保人/到期自动撤权；Secrets/PKI 治理扩展若依赖 dsh 后端属跨线需求写报告。
3. **A-78（P1）**：itsm 应用内工作流中心（实例时间线/委托/超时/失败原因，真实服务器决策）与通知中心（订阅/免打扰/值班代理/摘要/投递记录，敏感脱敏）。
4. **A-79（P1）**：ITSM 写面 UI 从 release-audit 应用迁入 itsm 应用（复用不复制）；Problem 工作台（从事件建问题、多事件关联、根因、变更引用、复盘、改进项）；KnownError/Knowledge 审核发布退役；SLA 业务日历视图；主数据最小管理页。状态机：Problem `new→assessing→root_cause_known→change_in_progress→resolved→closed`。
5. **A-83/A-84（跨阶段）**：BaseModal a11y、服务端 401/403 双验证、逐 tab 逐动作 Playwright（fail-on-unexpected-network、零非预期 skip）、FRONTEND_ROUTE_MAP/设计文档、逐卡实测门禁。

**不做**：A-80..A-82（阶段 B/C/D 另行下发）；不迁移既有审批流（dsh 域）；不建平行 Incident/Change 页面。

## 关键共享契约

- 迁移：**你独占 v37**（AAM IGA/audience/服务账号），dsh 独占 v38/v39；`backend/core/migrations.py` 只追加；`tests/test_migrations.py` pin 你先更新到 37，dsh 合并时统一到 39。
- 新 API 模块名固定：`itsmPortal.ts`/`workflowCenter.ts`/`notificationCenter.ts`（itsm 宿主）、`aamIga.ts`（aam 宿主）；`itsm.ts` 保留共享只读面。契约测试文件归 dsh，你的新模块在其分支上未映射的红灯属预期，交付报告中列明（round-5 先例）。
- itsm 切换入口（subsystems.ts/UI）仅在 dsh D-89 合入并确认六进程栈可用后启用。
- 机器凭证 aud 显式命名目标宿主（不得沿用 aud=client_id，oidc_tokens.py:317 现状）。

## 边界与验收

可写 frontend、backend/aam_portal、AAM 测试、UI/路由文档与设计文档（migrations.py 仅追加 v37）。不得修改 itsm/workflow/notification 后端、契约测试、deploy/compose/CI、SUBSYSTEMS_GATEWAY 等运维文档。每卡先补会失败的测试再实现，逐卡提交；实测 type-check/lint/lint:css/format/coverage（不低于 86.2% 基线）/六 dist/完整 Playwright（六进程栈零非预期 skip）；未接真实 provider 明确列未验收。交付报告逐卡 file:line、浏览器证据、实测数字、契约预期红灯清单、跨线需求清单。
