# 五子系统 Playwright E2E 冒烟套件（A-12）

本套件独立于离线构建流程，可在 CI 或本地启动 5 个独立子系统后按需执行。

## 覆盖场景

1. 未登录访问任意业务子系统（DevRelease / ReleaseAudit / InfraOps / ObsCollab）跳转至 AAM 登录页
2. AAM 登录一次后跨子系统免密 SSO 切换
3. 单点登出（`/oauth/logout`）后各子系统会话失效
4. `viewer` 只读角色访问写接口被拒绝（`401/403`）
5. 桌面端（1440×900）与移动端（390×844）视口无横向溢出

## 运行方式

```powershell
# 确保已安装 @playwright/test 与浏览器内核（内网环境请使用私有镜像或离线包）
cd frontend
npm.cmd run test:e2e
```

可通过环境变量指定各子系统地址与测试账号：

- `AAM_URL`（默认 `http://127.0.0.1:8001`）
- `DEV_RELEASE_URL`（默认 `http://127.0.0.1:8002`）
- `RELEASE_AUDIT_URL`（默认 `http://127.0.0.1:8003`）
- `INFRA_OPS_URL`（默认 `http://127.0.0.1:8004`）
- `OBS_COLLAB_URL`（默认 `http://127.0.0.1:8005`）
- `E2E_ADMIN_USER` / `E2E_ADMIN_PASS`
- `E2E_VIEWER_USER` / `E2E_VIEWER_PASS`
