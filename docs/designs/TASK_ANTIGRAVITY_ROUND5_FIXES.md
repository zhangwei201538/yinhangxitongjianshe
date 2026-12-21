# 五轮修复与补齐任务书 — 反重力（A-43..A-49）

- 日期：2026-12-21
- 所属分支：`feat/standalone-antigravity`；工作区：`E:\ops_control_center\worktrees\antigravity`
- 起点：先 `git merge main`（main @ `0fa0571`，含四轮收尾与集成修复 `64a3cbd`/`0fa0571`），再开工
- 背景：2026-12-21 全项目多角度缺口审查（功能完整性 / 集成真实性 / 安全 / 可运维性 / 前端 / 契约），本书记录分配给反重力的 7 项。dsh 侧对应任务书 `TASK_DSH_ROUND5_FIXES.md`（D-50..D-59）。
- **合并顺序：先反重力、后 dsh**（dsh D-58 的 Bandit 豁免移除依赖本侧 A-44）。

## 本轮明确不派发（避免范围漂移，双方都不要顺手做）

通知摘要 digest、i18n、a11y 深化、威胁模型文档、生产演示数据实际清理（编排侧动作）、git tag 打标、LICENSE 文件（类型待用户确认）、服务器 root 密钥化——均不在任何一方任务内。

## 共享契约（与 dsh 任务书一字不差；需调整时在交付报告提出，不得单方改动）

### C1 秘钥与证书台账（dsh D-52 ↔ A-45）

- 前缀 `/api/v1/secrets`；`expires_at` 为到期扫描权威字段（tls_cert 时等于 `not_after`）；时间一律 UTC、输出带 `Z`。
- `GET /assets?kind=&environment=&status=&expiring_within_days=&page=&page_size=` → `{"items":[{id,name,kind,environment,owner,provider,provider_ref,version,fingerprint,not_before,not_after,expires_at,rotation_days,status,last_rotated_at,last_verified_at,labels,source_table_ref}],"total"}`——**永不包含密文/明文/私钥材料**。
- `POST /assets`、`PUT /assets/{id}`（admin）；`GET /assets/{id}`（admin/sec_admin/auditor，脱敏）。
- `GET /expiring?within_days=30`（按到期升序）；`POST /assets/{id}/verify`（admin/sec_admin）→ `{"result":"ok|failed|unconfigured","reason","checked_at"}`。
- kind 枚举：`tls_cert|ssh_key|db_credential|api_secret|channel_secret|registry_credential|signing_key`。
- 指标：`aether_secret_expires_seconds{kind,environment}`、`aether_secret_expired_total`、`aether_secret_verify_fail_total`。
- P1 只读台账：不做轮换执行、不迁移现有密文、不新增任何"取值"路径。

### C2 ITSM 变更中心扩展（dsh D-53 ↔ A-46）

- `POST /itsm/changes/{id}/approvals`（admin，配置阶段 `[{stage,required_role}]`）。
- `POST /itsm/changes/{id}/approvals/{stage}/decide` body `{decision:"approved|rejected",comment}` → `200 {item}`；已决策 `409`（条件更新防并发双签）；自提自批 `403` + 审计 `ITSM_APPROVAL_SOD_DENIED`。变更对象新增 `approvals:[{stage,required_role,reviewer,decision,comment,decided_at}]`。
- `GET /itsm/calendar?application=&from=&to=` → `{freeze_windows:[...],changes:[...],capacity_conflicts:[...]}`。
- `POST /itsm/changes/{id}/executions` body `{center:"release|pipeline|manual",external_run_ref,result,evidence_digest}` → `201`。
- `POST /itsm/changes/{id}/post-review` body `{outcome,incident_ref,lesson,action_items}` → `201`；failed/rolled_back 且未复盘的变更置 `closed` → `409`。
- `POST /itsm/emergency-exemptions` body `{ticket_id,reason,expires_at,reviewer}`（admin；审计；到期自动失效；强制关联复盘）。
- `GET /itsm/changes/metrics` → `{active_freeze_windows,avg_approval_hours,change_success_rate,rollback_rate,unreviewed_count}`。
- 前端一律经 `frontend/src/api/itsm.ts` 适配层消费；无 fabricated fallback；未就绪/404 时诚实空态（延续 A-20 规则）。

### C3 通知通道扩展（dsh D-55 ↔ A-49）

- `channel_type` 新增 `feishu`（必填 `webhook_url`、可选 `secret`；HTTP 2xx 视为发送成功）与 `sms`（`provider/phone/template`；未配置 `OPS_SMS_PROVIDER` 时校验与 dispatch 双双诚实失败，不伪造成功）。
- 前端表单字段按类型切换可见性；掩码回传遵循既有 masked 契约（`******`/空敏感字段不覆盖已存值）；类型枚举文案与后端一致。

### C4 前后端契约测试约束（dsh D-59 ↔ 反重力 API 层）

- dsh 在 `tests/test_frontend_api_contract.py` 扫描 `frontend/src/api/**/*.ts` 中的 `/api/v1/...` 路径字面量（含模板串），按宿主映射断言存在于对应宿主的 OpenAPI。
- 反重力约束：新增 API 调用必须以完整路径字面量出现在 `frontend/src/api/**` 模块（模板串可含 `{id}` 段）；不得只靠运行时拼接构造路径；确需动态段（ws、下载等）以可扫描常量定义并在映射表登记。

## A-43（P0）AAM 控制台登录 MFA 与口令治理收口

- 现象：`backend/aam_portal/main.py:79` 控制台登录直接 `sso.create_sso_session(db, user, request, mfa_verified=False)`——已登记 TOTP 且策略要求 MFA 的用户仅凭口令即可获得 AAM 控制台会话（SSO 发码路径已在 `535dd42` 收口，**控制台面仍开**）；控制台登录也不检查 `password_change_required` 与口令老化。
- 要求：
  1. 控制台登录与 `authorize` 路径使用**同一策略判定函数**（复用 `backend/aam_portal/routes/oidc_authorize.py` 的既有判定与 `mfa_sessions`/`password_lifecycle` 模块，不得另写一份判定逻辑）：策略要求 MFA + 用户已登记 TOTP → 必须完成 TOTP 才发控制台会话；失败 TOTP 计入 login limiter（复用 SSO 侧既有计数口径）。
  2. 控制台登录纳入 `password_change_required` 与口令轮换策略（复用现有 change-password 门禁流与 `/users/me/change-password` 联动，不得另起炉灶）。
  3. AAM 登录页（前端）补 TOTP 输入步骤与强制改密跳转（沿用现有 forced-password modal 流程与 `forcedPasswordChange` spec 契约）。
- 回归测试：`tests/test_aam_*` 新增——TOTP 必走、错误 TOTP 限流、口令过期拒绝直登、未启用 MFA 的用户不受影响；前端 vitest 覆盖登录页新步骤。
- 验收：pytest 全绿（≥合并后基线 1086 passed / 4 skipped / 81.65%）；vitest 全绿（≥53 文件/283 用例）。

## A-44（P0）aam_portal Bandit 清洗

- 现象：`.github/workflows/ci.yml:38` `bandit -q -r backend -x backend/aam_portal -ll -iii`——最敏感的 IdP 代码不在 SAST 范围。
- 要求：对 `backend/aam_portal` 运行同一命令（去掉 `-x`），修复全部 medium+ severity / high confidence 发现（逐条修复，正确性优先；`# nosec` 仅允许逐行且带注释说明理由，禁止整文件豁免）。**不得为过 Bandit 而削弱安全行为**（不得移除随机性/比较函数/审计）。
- 验收：`bandit -q -r backend/aam_portal -ll -iii` 0 finding（实测输出贴交付报告）；dsh D-58 将据此移除 CI 豁免（依赖本项，故本轮先合反重力）。

## A-45（P1）AAM 秘钥与证书台账 UI（只读）

- 契约 **C1**（dsh D-52 提供后端）。
- 要求：AAM 控制台新增「秘钥与证书」tab：
  1. 列表（kind/环境/状态/到期徽章 T-30/T-7/T-1 过期配色）、过滤（kind/环境/到期窗口）、详情抽屉（脱敏元数据）。
  2. admin/sec_admin 可触发"验活"（`POST /assets/{id}/verify`），结果诚实渲染 `ok|failed|unconfigured` 与原因；auditor 只读；其余角色整 tab 隐藏。
  3. 无任何明文/密文展示路径；空态诚实（"未登记"）；接口 404/未就绪时不得编造数据。
- 回归测试：vitest——权限显隐、徽章阈值边界、空态、验活三种结果渲染、404 降级诚实。
- 验收：vitest 全绿；`npm run build` 5 dists 成功且 aam 产物体积不劣化（±10% 内说明原因）。

## A-46（P1）ITSM 变更日历与审批链 UI

- 契约 **C2**（dsh D-53 提供后端）。
- 要求：`ChangeRequestPanel` 及相关视图扩展：
  1. 多阶段审批链视图：阶段状态流、每阶段决策操作（带 comment）、自批禁用 + 409/403 错误提示。
  2. 变更日历视图：冻结窗口/变更单/容量冲突着色展示（按 `GET /itsm/calendar` 聚合）。
  3. 执行登记表单、复盘表单（失败/回滚后引导必填）、紧急豁免录入（必填字段齐全、到期提示）。
  4. 全部走 `frontend/src/api/itsm.ts` 适配层（DTO 映射；无 fabricated fallback——延续 A-20 契约：未就绪/404 诚实空态）。
- 回归测试：vitest——阶段渲染、决策交互（409/403 路径）、日历聚合渲染、复盘/豁免表单校验。
- 验收：vitest 全绿；type-check/lint/lint:css/format clean。

## A-47（P1）OIDC introspect/revoke 端点与 JWKS 轮换支持

- 现象：生产复核（2026-12-18）发现 discovery 无 introspection/revocation 端点，`/oauth/introspect`、`/oauth/revoke` 404；签名密钥无 kid 版本化与轮换机制。
- 要求：
  1. 实现 `POST /oauth/introspect`（RFC 7662 形状：client 认证；返回 `active`/`exp`/`sid` 等，不返回敏感 claims）与 `POST /oauth/revoke`（RFC 7009 形状：按 sid/jti 吊销 AamSession；幂等 200）。
  2. discovery 增补 `introspection_endpoint`、`revocation_endpoint`。
  3. JWKS 支持 `kid` + 双密钥并存发布（轮换窗口内新旧同列、旧 token 仍可验签）；密钥生成/轮换提供显式运维入口（脚本放在 `backend/aam_portal/scripts/`，**不使用 dsh 的 `backend/scripts/` 目录**）；轮换是显式运维动作，不做自动轮换。
  4. 轮换流程写入 `docs/AAM_INTEGRATION.md`（本文件本轮归反重力可写）。
  5. 优先不新增迁移（复用 AamSession 状态）；确需新表取 **v35** 并在交付报告声明（dsh 本轮占用 v33/v34）。
- 回归测试：introspect active/inactive、revoke 幂等与吊销后 SSO 会话失效、kid 双密钥验签兼容（新旧 token 均可验）、discovery 字段、client 认证失败 401。
- 验收：pytest/vitest 全绿。

## A-48（P2）前端死代码清理

- 现象：`frontend/src/views/WikiView.vue` 与 `frontend/src/views/CmdbView.vue` 当前 **0 个生产引用**（A-38 拆分后遗留）；可能仍有其它零引用组件/工具与孤儿测试。
- 要求：
  1. 以 import 图为准（构建工具或脚本验证，证据贴交付报告）删除确认无生产引用的视图/组件/工具及其孤儿测试；`docs/FRONTEND_ROUTE_MAP.md` 如引用则同步更正。
  2. 只删"构建图中确证不可达"的文件；有疑问的保留并在报告列"待议"清单。
  3. dist 产物体积不增（obs/dev-release 若有显著变化需说明）。
- 验收：vitest 全绿、type-check/build clean、5 dists 体积不增。

## A-49（P2）渠道类型前端表单（飞书/SMS）

- 契约 **C3**（dsh D-55 提供后端）。
- 要求：通知渠道表单扩展：
  1. 类型字段可见性契约新增 `feishu`（`webhook_url`、可选 `secret`）与 `sms`（provider、手机号、模板）；掩码遵循既有 masked-form 契约（回传 `******`/空敏感字段不覆盖已存值）。
  2. 类型枚举与校验文案与后端一致；旧渠道编辑兼容；类型切换时的清空/保留行为与现有类型一致。
- 回归测试：vitest——字段显隐、掩码回填、类型切换行为。
- 验收：vitest 全绿。

## 迁移编号约定

- 本轮优先不新增迁移（A-47 复用 `AamSession` 状态）；确需时取 **v35** 并在交付报告声明（dsh 本轮占用 v33/v34）。

## 边界（不得修改对方负责的文件）

- 不得修改：`backend/**`（除 `backend/aam_portal/**`）、`backend/core/migrations.py`（除声明的 v35）、`deploy/**`、`docker-compose.yml`、`.env.example`、`requirements*.txt`、`pyproject.toml`、`.github/**`、`.gitea/**`、`README.md`、`tests/**` 既有文件（可为 AAM 新功能**新增** `tests/test_aam_*.py`）。
- 可写：`frontend/**`、`backend/aam_portal/**`、`docs/UI_DESIGN*.md`、`docs/AAM_INTEGRATION.md`（A-47 文档）、`frontend/e2e/**`。
- 与 dsh 文件零重叠预期；C1–C4 契约需调整时在交付报告提出，不得单方改动。

## 回归确认（先查 main@0fa0571，不得重复实现）

- SSO 发码路径的 MFA 判定已在 `535dd42`（`backend/aam_portal/routes/oidc_authorize.py`）——A-43 **复用**该判定函数，不得另写一份。
- forced-password 前端流（`0fa0571` 的 forcedPasswordChange spec，`runExclusiveRefresh` 用 `vi.waitFor`）已存在——A-43 复用。
- WS 票据 `purpose/asset_id` 契约（`c38e579`，`frontend/src/api/client.ts` openWs 推断）不得回退。
- 渠道 masked-form / old-based merge / 类型字段可见性契约（channel-config 既有约定）不得削弱。
- 双人复核（DualControlModal/AamDualControlVerifier）与下载票据契约不得改动。

## 交付与门禁

- 全部工作提交在 `feat/standalone-antigravity`，**不 push、不动 main、不部署**。
- 工具链：venv `E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe`；Node 置 PATH：`.tools\node\node-v22.23.5-win-x64`。
- 门禁（交付报告给**实测**数字，不沿用本文引用值）：
  1. 前端：`npm run type-check && npm test && npm run lint && npm run lint:css && npm run format:check && npm run build`（5 dists）+ `npm run test:e2e -- --list`（≥32 项）；
  2. 后端（aam_portal 相关）：`pytest tests -q -p no:cacheprovider` 全绿（基线 1086 passed / 4 skipped / 81.65%，合并 main 后实测为准）；
  3. 每项自带回归测试通过。
