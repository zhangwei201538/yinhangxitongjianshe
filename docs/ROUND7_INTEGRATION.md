# Round 7 合并与集成验收记录

日期：2026-12-25。合并顺序为 `feat/standalone-antigravity` → `feat/standalone-dsh`，目标为 `integration/rehearsal`，随后合入 `main`。本文件只记录集成树实测，不沿用分支旧数字。

## 合并输入与集成修复

- 反重力合并：`7828cb7`；dsh 合并：`9592a2a`。
- 同时保留迁移 v35（AAM 会话安全纪元/MFA 轮换）与 v36（QA/发布/预约/告警约束）；升级数据库会连续应用两者。
- 生产标准流水线与旧版批量部署表单补齐 `version`、`image_digest`，并新增两个真实组件测试验证缺失时阻断及提交 DTO。
- 告警 ack/resolve 改为显式路由；动态契约扫描增加 `api.fetchBlob`，保留运行时图片 URL 的具体合同。
- 非权威 ITSM 宿主保留共享 GET 与个人收件箱已读回执 POST，其他写操作只归 release-audit；operationId 唯一。
- E2E 的 ITSM 夹具改从 release-audit 创建，解决 AAM 宿主 405。
- 数据模型同步至 102 张表、1290 个字段；AAM 旧测试更新为 loopback 专用客户端、当前用户角色和公开会话主键。

## 已完成门禁

- Ruff：通过；mypy：36 个模块零错误；Bandit 分诊与质量 ratchet：通过（9 条基线、72 个 per-file 条目、96 个单规则豁免）。
- 前端 type-check、ESLint、Stylelint、Prettier：通过。
- Vitest：**69 个文件、331 个用例全部通过**；总覆盖率 **86.2%**。
- 五套前端 dist：全部构建成功；`npm audit --omit=dev --audit-level=moderate`：**0 vulnerabilities**。
- 五子系统 SSO smoke：**70/70 通过**。
- Playwright（临时五进程、desktop/mobile）：**48/48 通过，0 skip、0 failed**，包含真实 SSO 会话隔离、改密使 SSO/OIDC 失效、TOTP、交接班、图表和 CSP。
- Compose 离线检查：standalone `PASS=9 FAIL=0 WARN=1`（仅 data-init/Traefik 可选探针提示）；HA `PASS=9 FAIL=0 WARN=0`。
- `generate_data_model --check`：通过。
- 六宿主 resolved OpenAPI 已比对：release-audit 无路由移除；其他宿主只减少 D-81 规定的权威写路由，个人已读回执均保留。AAM 原始会话 secret 撤销路径由公开数值主键替代。

## 全量后端

最终在合并树用四个隔离 worker（`--dist loadfile`）运行：

`pytest tests -q -p no:cacheprovider -n 4 --dist loadfile --cov=backend --cov-branch --cov-fail-under=75`

结果：**1367 passed、3 skipped、0 failed，总覆盖率 81.95%**，耗时 47:54。3 个 skip 为未配置的 PostgreSQL/Redis 外部 CI 用例，不计为通过。CI backend 墙钟上限由 35 分钟调整为 75 分钟，不减少任何测试或断言。
