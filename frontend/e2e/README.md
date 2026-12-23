# 五子系统 Playwright E2E 冒烟套件（A-12 / A-23）

本套件独立于离线构建流程，可在 CI 或本地启动 5 个独立子系统（`deploy/local_subsystems.py`，默认端口 `8181–8185`）后执行。

## 覆盖场景

1. 未登录访问任意业务子系统（DevRelease / ReleaseAudit / InfraOps / ObsCollab）跳转至 AAM 登录页
2. AAM 登录一次后跨子系统免密 SSO 切换
3. 单点登出（`/oauth/logout`）后各子系统会话失效
4. `viewer` 只读角色访问写接口被拒绝（`401/403`）
5. 桌面端（1440×900）与移动端（390×844）视口无横向溢出
6. 跨子系统应用切换器安全透传 `app` / `env` 上下文
7. 全局 `Ctrl+K` 命令面板打开、过滤与 `Escape` 关闭
8. 双人复核弹窗拦截自审（SoD）并支持第二复核人提交
9. `viewer` 移动端视口（390×844）无横向溢出

## 运行方式

```powershell
# 1) 启动本地临时五进程栈（临时 SQLite 库，不影响生产或 data/ops_center.db）
python deploy/local_subsystems.py --port-base 8181

# 2) 安装依赖与 Playwright Chromium（内网环境请使用私有镜像或离线包）
cd frontend
npm.cmd ci
npx.cmd playwright install chromium

# 3) 运行 E2E（本地默认管理员口令示例为 admin123，viewer 口令未配置时相关用例自动 skip）
$env:E2E_ADMIN_PASS = "admin123"
# $env:E2E_VIEWER_PASS = "<viewer-password>"
npm.cmd run test:e2e
```

可通过环境变量指定各子系统地址与测试账号：

- `AAM_URL`（默认 `http://aam.localhost:8181`）
- `DEV_RELEASE_URL`（默认 `http://dev.localhost:8182`）
- `RELEASE_AUDIT_URL`（默认 `http://audit.localhost:8183`）
- `INFRA_OPS_URL`（默认 `http://infra.localhost:8184`）
- `OBS_COLLAB_URL`（默认 `http://obs.localhost:8185`）
- `E2E_ADMIN_USER`（默认 `admin`）/ `E2E_ADMIN_PASS`（本地默认栈常用 `admin123`；未设置时需登录用例跳过）
- `E2E_VIEWER_USER`（默认 `viewer`）/ `E2E_VIEWER_PASS`（未设置时 viewer RBAC 用例跳过）
