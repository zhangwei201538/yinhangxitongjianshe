# 阶段 A 合并与集成验收记录

日期：2026-12-26。合并顺序为 `feat/standalone-antigravity` → `feat/standalone-dsh`，目标 `integration/rehearsal`。本文件只记录集成树实测，不沿用分支交付报告旧数字。

## 合并输入与集成修正

- 反重力合并：`d66523c`（A-76 itsm 壳 + A-77 v37 AAM IGA/机器身份/JML/复核/第三方治理，25 文件）。
- dsh 合并：`f2d8409`（D-88 工作流/outbox/通知中心/主数据/服务凭证校验 + D-89 ITSM MVP v39 + 第六宿主全量注册 + D-94..D-96 文档，117 文件）。
- 迁移冲突解决：v37（AAM IGA）+ v38（共享底座）+ v39（ITSM MVP）按 37→38→39 连续应用；`tests/test_migrations.py` pin 统一到 39（含 31 库升级链 `[32..39]`）；`tests/test_aam_session_epoch.py` 升级链同步为 `[35,36,37,38,39]`。
- **v37 IGA 挂载修复**：反重力将 `iga.router` 加入了单体也挂载的共享 `aam_api_router`，导致单体路由面漂移；改为 aam 宿主独占 `iga_router`（`backend/aam_portal/router.py`），单体 resolved 路由面恢复与 b714b90 基线零漂移。
- 前端字面量按实际路由修正 4 处：workflow decide 改 `/workflow/instances/{id}/stages/{stage}/decisions`（approve/reject 两态 + evidence）、通知摘要改 `GET/POST /notifications/digests(/run)`、主数据改 `/master-data/{organizations,vendors,service-catalog}`、SLA 改 `/itsm/sla/{trackers,policies}`。
- e2e 夹具：ITSM CAB ChangeRequest 种子改从 itsm 宿主创建并使用其宿主签发 token（`frontend/e2e/global-setup.ts`）；`SUBSYSTEMS` 增加 `itsm`（`ITSM_URL`，默认 http://itsm.localhost:8186）。
- `generate_data_model`：v37 六表补注解并重生成 → **135 张表、1748 个字段、19 个模型模块**，`--check` 通过。
- 契约测试：layer4 aam_portal 摘要检查增加计划内 IGA 前缀 `/api/v1/aam/iga/` 白名单（该前缀同时被禁止出现在其他任何宿主）。
- itsm 壳徽标更新为「后端已就位，工作台 UI 待 A-78/A-79 实装」（合并树真实状态）；`itsmHubShell.spec.ts` 断言同步。

## 已完成门禁（合并树实测）

- Ruff（backend+tests）：0；mypy（37 模块）：0；Bandit 分诊 + quality ratchet：通过（9/37/72/96 基线不升）。
- 迁移/IGA/v37 服务凭证契约/工程契约/文档一致性：43 passed。
- 前端 API 契约 + DTO 契约：24 passed（layer1-4、C3 归属、19 条 release-audit 计划移除白名单、DTO 夹具）。
- 前端 type-check、ESLint、Stylelint、Prettier：通过。
- Vitest：**71 文件 / 334 用例全部通过**。
- 六 dist 构建成功（itsm 入口 31.4KB gzip 12.4KB，视图 36KB；无外部 http(s) URL 残留）。
- 离线 Compose 检查：standalone **PASS=9 FAIL=0 WARN=1**（原有 data-init/traefik 可选探针提示）；HA **PASS=9 FAIL=0 WARN=0**。
- 全量 pytest（`-n 4 --dist loadfile --cov=backend --cov-branch`）：**1703 passed / 3 skipped / 0 failed，coverage 82%**，1:09:19。3 skip 为未配置 PostgreSQL/Redis 的既有外部 CI 用例。
- 逐宿主 resolved OpenAPI 对比（main@b714b90 → 合并树）：**main/dev/infra/obs 零漂移**；aam_portal +26（全部 `/api/v1/aam/iga/` 命名空间）；release-audit **-19 恰为计划内 ITSM 写移除**且全部存在于 itsm_hub（118 条路由）；无计划外移除。
- 真实六进程栈（8181..8186，临时 SQLite，六个 OS 进程）：smoke **85 项通过 / 0 延后 / 0 失败**——itsm SPA 检查全量执行（dsh 分支跑时因 dist 未交付为 83+1 延后）。
- 活体探针：release-audit anon POST /itsm/changes → 405（只读挂载）；itsm anon POST /itsm/changes → 401；itsm GET /itsm/inbox → 401；aam GET /aam/iga/overview → 401。

## Playwright（真实浏览器验收）

- 临时六进程栈（desktop+mobile 两项目）：**48/48 通过，0 failed、0 skipped、0 flaky**；`check_playwright_results.py` 门禁核验 `{"failed": 0, "flaky": 0, "passed": 48, "skipped": 0}`。
- 覆盖：R1 SSO cookie 不泄露 + 数值主键撤销即时失效、R2 改密使 SSO/OIDC 失效、R3 真实 TOTP、R4 交接班闭环、R5 六 dist + ECharts 6.1 + Mermaid + 零 CSP/零页面错误；subsystems-smoke 全六宿主 SSO/深链/双人复核模态 SoD 拦截/移动端无横向溢出。
- 阶段 A 跨线验证点：global-setup 的 CAB ChangeRequest 现在经 itsm 宿主自己的 SSO token 创建并 submit 成功（权威迁移后端真实可用）。

## 遗留与下一轮

- 反重力 A-78/A-79（工作流/通知中心前端 + ITSM 工作台写面迁移实装）与 itsm 切换入口（`subsystems.ts` 第六项）按轮内顺序待反重力在合并树基础上交付；届时其分支需 `git merge integration/rehearsal`（或 main 合并后 merge main）。
- 真实 PostgreSQL/Redis/Docker Compose 起栈、生产 HTTPS、备份恢复演练与容量压测未在本机执行（无 Docker/PG），CI 与后续部署验收覆盖。
- 12 处既有手工审批流本轮未迁移（引擎 adapter 与迁移候选清单见 `docs/STAGE_A_DELIVERY.md` §6）。
