# 反重力（Antigravity）子分支任务书

- **所属分支**：`feat/subsystems-antigravity`
- **工作区路径**：`E:/ops_control_center/worktrees/antigravity`
- **设计稿来源**：`docs/designs/bank-aam-portal/`、`docs/designs/bank-dev-release-hub/`、`docs/designs/bank-release-audit/`

## 一、实施范围

1. **Task A1：独立搭建 AAM 统一身份与认证中心 (`bank-aam-portal`)**
   - 独立 FastAPI 服务与模型（OIDC Clients、RBAC 角色矩阵、MFA/Session 策略、证书密钥轮换、登录审计）。
   - 提供标准 OIDC Discovery (`/.well-known/openid-configuration`)、Authorize (PKCE S256)、Token、JWKS、UserInfo 与会话强制下线接口，与 `docs/AAM_INTEGRATION.md` 对接。
   - 前端严格还原 `docs/designs/bank-aam-portal/` 原型（银行红 `#DC4446` 顶栏/左侧栏 + 黑色字体区分 + 左上角系统名 + 右侧行员头像 + 中间纯白 `#FFFFFF` 参数表单）。

2. **Task A2：拆分应用与研发交付中心 (`bank-dev-release-hub`)**
   - 剥离并重构应用档案、三维变量库、可视化流水线与 Gitea/Coolify GitOps 联动接口为独立子系统前后端模块。
   - 前端还原 `docs/designs/bank-dev-release-hub/` 原型并接入 AAM OIDC 登录态。

3. **Task A3：拆分发布审核与合规中心 (`bank-release-audit`)**
   - 剥离并独立实现变更单审批、差异处置、SoD 三权分立门禁、测试二次比对冻结包与 SHA256 校验、不可篡改审计留痕。
   - 前端还原 `docs/designs/bank-release-audit/` 原型并接入 AAM OIDC 登录态。

## 二、验收门禁

- 后端：`pytest tests -q` 全绿，AAM OIDC/PKCE 与 SoD 三权分立测试覆盖完整。
- 前端：`npm.cmd run type-check && npm.cmd test && npm.cmd run build` 全绿，100% 离线打包无外部 CDN 依赖。
