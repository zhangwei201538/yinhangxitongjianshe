# 六子系统 Playwright E2E 冒烟套件（A-12 / A-23）

运行完整套件需要六个子系统（默认端口 8181–8186）和调度器。保留运行器默认配置，避免使用 `--no-collector`。该参数也会停用工作流超时扫描和知识发布事件处理，导致会签和超时用例失败。

## 覆盖场景

1. 未登录访问任意业务子系统（DevRelease / ReleaseAudit / InfraOps / ObsCollab / ITSM）跳转至 AAM 登录页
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
# 1) 在仓库根目录构建六个应用并启动临时环境
cd frontend
npm.cmd ci
npx.cmd playwright install chromium
npm.cmd run build
cd ..
python deploy/local_subsystems.py --port-base 8181

# 2) 在另一个终端从仓库根目录执行，使用运行器显示的本次口令
cd frontend
$env:E2E_ADMIN_PASS = "<LOCAL_ADMIN_PASS>"
npm.cmd run test:e2e
```

可通过环境变量指定各子系统地址与测试账号：

- `AAM_URL`（默认 `http://aam.localhost:8181`）
- `DEV_RELEASE_URL`（默认 `http://dev.localhost:8182`）
- `RELEASE_AUDIT_URL`（默认 `http://audit.localhost:8183`）
- `INFRA_OPS_URL`（默认 `http://infra.localhost:8184`）
- `OBS_COLLAB_URL`（默认 `http://obs.localhost:8185`）
- `ITSM_URL`（默认 `http://itsm.localhost:8186`）
- `E2E_ADMIN_USER`（默认 `admin`）和 `E2E_ADMIN_PASS`（设置为本次运行的管理员口令）

全局初始化会创建测试账号。请使用临时数据库。
