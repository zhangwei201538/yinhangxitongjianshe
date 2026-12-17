# AETHER-OPS 前端实测 Walkthrough 记录（A0 基线）

- **实测日期**：2026-12-16
- **后端模式**：演示模式（`OPS_DEMO_MODE=true`，`OPS_RUN_COLLECTOR=false`，独立 SQLite `./data/ui-dev.db`，端口 `8010`）
- **前端地址**：`http://localhost:5173`（Vite 代理至 `127.0.0.1:8010`）
- **测试账号**：`admin / admin123`（全局 admin）、`viewer_a0 / ViewerPass123!`（在治理页创建并授权 `core-ledger` 的 `viewer` 只读角色）
- **截图目录**：`docs/screenshots/review/`

---

## 0. 门禁基线（实测前）

- `npm run type-check`：通过（0 错误）
- `npm test`：24 个测试文件，23 通过 / 1 失败（`tests/a4_a5_behaviors.spec.ts` 中 3 项失败，总计 113 通过 / 3 失败）
- `npm run build`：通过（`vite build` 零错误，存在 `vendor` chunk 体积过大告警 `5,540.00 kB`，由 Mermaid 打包引起）

---

## 1. 发现的问题清单（按严重度排序）

### P0 / 阻断与假数据/架构偏差

1. **[P0 / A1 缺口] 缺少 `GET /api/v1/system/capabilities` 与平台能力 Store（演练/真实模式识别）**
   - **页面**：`/registries`（镜像仓库）、`/dev-release`（研发发布）
   - **现象**：前端尚未实现 `getCapabilities()` 与 `useCapabilities`（或 `capabilities` Pinia 状态），"生成演练 Digest"、"填入示例文档"、"live 挂钩模式"等入口未与 `capabilities` 联动；`/registries` 中“生成演练 Digest”按钮及未区分演练模式的表单项仍直接展示，缺失全局演练徽标规范。
   - **期望**：按契约第 2 节接入 `GET /api/v1/system/capabilities`（未就绪时按 `{ registry_mode: "simulation", pipeline_live_enabled: false }` 降级），演练入口与演练徽标严格按能力标志控制。

2. **[P0 / A2 偏差] 旧版发布页被直接删除，未按规范收拢进“旧版发布工具”折叠页签**
   - **页面**：`/dev-release`（研发发布）、`/cmdb`（基础设施）
   - **现象**：工作区中 `ReleasePipelinesView.vue`、`ReleaseStandardPipelinesView.vue`、`ReleaseBatchDeployView.vue`、`ReleaseAssetsView.vue` 等旧版视图被直接删除，而非按 A2 要求收进一个可折叠的“旧版发布工具”页签（标注“旧版，迁移完成后移除”）。
   - **期望**：恢复并收拢旧版发布流水线、标准化流水线、批量机部署、发布环境资产到可折叠“旧版发布工具”页签中，不直接删除；被嵌入的旧页面不单独挂主入口。

---

### P1 / 功能缺陷、RBAC 越权控件、接口 404 与跨应用脏状态

3. **[P1] `/governance` 调用不存在的后端接口 `GET /api/v1/permissions/active` 返回 404**
   - **页面**：`/governance`（安全与治理）
   - **主题 / 账号**：浅色 & 深色 / `admin`
   - **复现步骤**：登录 `admin` 后访问 `http://localhost:5173/governance`。
   - **实际结果**：控制台/网络面板出现 `GET /api/v1/permissions/active -> 404 Not Found`。
   - **期望结果**：改为调用契约第 4.2 节接口（如 `GET /api/v1/permissions/apps/{app_id}/grants` 与 `GET /api/v1/permissions/my`），消除 404 请求（接口未就绪时提供优雅降级与空态）。

4. **[P1] `/dev-release` 切换左侧应用后表单未清空（跨应用脏数据残留）**
   - **页面**：`/dev-release` -> `变更与测试比对` -> `测试二次比对与签核`
   - **主题 / 账号**：浅色 / `admin`
   - **复现步骤**：左侧选中 `core-ledger`，在 `发布版本号` 输入 `v9.9.9-leak-test`，随后在左侧点击 `unified-payment`。
   - **实际结果**：`version_ref` 输入框仍保留 `v9.9.9-leak-test`（`change_summary`、`change_doc`、`packageMediaDraft` 同理未随应用切换清理）。
   - **期望结果**：切换应用时清空所有未提交表单与比对报告，防止将上一应用的版本号/变更文档误提交给新应用。

5. **[P1] 只读账号（`viewer`）在 `/dev-release` 页签 1 与页签 3 仍可见写操作与触发按钮**
   - **页面**：`/dev-release`（`测试二次比对与签核`、`可视化流水线编排`）
   - **主题 / 账号**：深色 / `viewer_a0`（仅对 `core-ledger` 拥有 `viewer` 应用角色）
   - **复现步骤**：使用 `viewer_a0` 登录，在左侧选中 `core-ledger`，进入 `/dev-release`。
   - **实际结果**：`添加程序介质`、`运行测试文档二次比对`、`一键签核冻结发布包`、`新建流水线`、`模拟演练模式`、`真实 CI/CD 挂钩`、`保存编排`、`一键触发运行`、`添加阶段`、`添加步骤` 仍处于可点击/渲染状态；同时 `/monitor-collab` 中的 `发起协同` 按钮也对 `viewer` 暴露。
   - **期望结果**：`viewer` 只读角色应隐藏或禁用所有变更/签核/编排/触发/协同发起控件，并给出只读提示。

6. **[P1] 主动退出登录时触发 401 报错与“登录状态已失效”误报提示**
   - **页面**：全局壳层 -> 右上角头像菜单 -> `退出登录` -> `/login`
   - **主题 / 账号**：深色 & 浅色 / `admin`、`viewer_a0`
   - **复现步骤**：登录后在 `/dashboard` 点击头像下拉菜单中的 `退出登录`。
   - **实际结果**：退出瞬间后台轮询或未结束请求（`/api/v1/permissions/requests/pending`、`/api/v1/pipelines/runs`、`/api/v1/collaborations`、`/api/v1/auth/refresh`）返回 401，界面弹出 `"登录状态已失效，请重新登录"` 红色错误 Toast，与 `"已安全退出平台"` 同时出现。
   - **期望结果**：主动登出前先清理会话标记/终止轮询并抑制主动登出后的 401 过期提示，仅提示 `"已安全退出平台"`。

7. **[P1 / A1 缺口] 部分假数据与默认值仍待清除 / 核查**
   - **页面**：`/monitor-collab`、`/dev-release`、`/registries`、`/governance`（审核设置）
   - **复现步骤**：核对 A1 清单逐项检查。
   - **实际结果**：需进一步核查 `MonitorCollabView.vue` 的快捷 `@`（须从 `listAppMembers(appId)` 读取而非硬编码）、`VisualPipelineBuilder.vue` 与 `VariableManagerPanel.vue` 的回滚/删除理由默认值、`ReleaseSettingsView.vue` 的默认端点以及 `DevReleaseHubView.vue` 的“填入示例文档”仅演练模式可见、三态 Digest/比对/完整性徽标等。

---

### P2 / 主题、对比度、布局细节与交互一致性

8. **[P2] 顶部上下文条环境切换器（`全部 / DEV / PREPROD / PROD`）未驱动所有消费页面**
   - **页面**：`/apps`、`/dev-release`（页签 1/3/4）、`/monitor-collab`、`/cmdb`
   - **主题 / 账号**：浅色 & 深色 / `admin`
   - **现象**：切换环境后仅 `分层变量管理` 与 `镜像仓库` 响应；`/apps`（三环境镜像库卡片、关联 CMDB 服务器清单、公告）、`/cmdb`（绑定服务器）等未随环境切换即时联动或重新拉取。

9. **[P2] `/dashboard` 集群拓扑图边缘节点标签被容器裁切，且维护公告加载提示状态异常**
   - **页面**：`/dashboard`
   - **主题 / 账号**：浅色 & 深色 / `admin`
   - **现象**：底部 `集群拓扑` 图边缘节点标签（如 `k8s-worker-sh-02`、`gpu-train-bj-02`、`backup-nas-hz-01`）在容器左右边界处被裁切；深色模式下 `近期业务系统维护窗口与预计更新时间公告` 在无公告或加载后仍显示 `正在聚合各业务系统维护日历...`（参考 `docs/screenshots/review/a0-dashboard-dark.png`）。

10. **[P2] `/ssh` 左侧主机列表选中态挤压主机名为单字母 (`c...`)**
    - **页面**：`/ssh`
    - **主题 / 账号**：浅色 & 深色 / `admin`
    - **现象**：`当前选中` 徽标与主机名同处窄行且缺少 `min-w-0` / 换行布局，导致 `control-plane-local` 被截断为 `c...`。

11. **[P2] 窄列排版与按钮折行问题**
    - **页面**：`/dev-release`（发布规范库 `删除` 按钮折成两行 `删/除`）、`/cmdb`（`分组 / 区域` 列过窄折行）、`/apps`（长镜像地址 `unified-payment` 在行尾被 `break-all` 断成 `unified-paymen\nt`）。

12. **[P2] 顶栏右上角用户按钮用户名截断 & `/cmdb` 顶栏高亮闪烁**
    - **页面**：全局顶栏（`AppLayout.vue`）
    - **主题 / 账号**：浅色 & 深色 / `admin`
    - **现象**：右上角按钮中 `"首席架构师 (Admin)"` 被截断为 `"首席架构师 (Ad..."`；切换至 `/cmdb` 时偶发 `监控协同` 与 `基础设施` 同步高亮瞬态（参考 `a0-cmdb-light.png`）。

13. **[P2] 文案细节瑕疵**
    - **页面**：`/monitor-collab`（提示语原样输出反引号 `` `@` ``）、`/dev-release` 变量管理空态（对只读用户仍提示“可点击「新增变量」或通过 Excel 批量导入”）、`/governance` 深色模式空态文字对比度偏低。

---

## 2. 核心专项检查结论

- **切换左侧应用**：`/apps` 切换无残留；`/dev-release` 切换时 `version_ref` 等表单字段残留上一应用输入，需在 A5/A1 修复。
- **切换环境按钮**：目前仅驱动 `VariableManagerPanel` 与 `ImageRegistryView`，尚未驱动 `/apps` 等其他页面，需在 A5 统一响应并补 `tests/envSwitch.spec.ts`。
- **退出 / 会话过期后重登**：`appContext.reset()` 在显式退出时已清空选中的应用并回到 `全局视角`，但退出过程会触发未取消请求的 401 报错 toast；会话过期与自改密码路径需在 A5 全部验证并覆盖单测。
- **浅色 / 深色主题与只读视角**：整体已迁移为 Bank Ledger Pro v3.0 浅色金融主题，但 `AppLayout` 尺寸令牌（`--shell-*`）、`PipelineFlow` / `charts` 颜色变量重绘、`viewer` 在 `/dev-release` 的按钮隐藏以及全量页面与 OpenDesign 原型逐项对齐仍需在 A2–A5 闭环处理。

---

## 3. 实测截图清单（`docs/screenshots/review/`）

- 登录页：`a0-login-light.png`
- 总览：`a0-dashboard-light.png`、`a0-dashboard-bottom-light.png`、`a0-dashboard-dark.png`、`a0-dashboard-bottom-dark.png`
- 应用中心：`a0-apps-light.png`、`a0-apps-core-bottom-light.png`、`a0-apps-dark.png`
- 研发发布：`a0-dev-release-light.png`、`a0-dev-release-dark.png`
- 镜像仓库：`a0-registries-light.png`、`a0-registries-dark.png`
- 监控协同：`a0-monitor-light.png`、`a0-monitor-collab-dark.png`
- 基础设施：`a0-cmdb-light.png`、`a0-cmdb-dark.png`、`a0-batch-light.png`、`a0-batch-dark.png`、`a0-ssh-light.png`、`a0-ssh-dark.png`
- 业务 Wiki：`a0-wiki-light.png`、`a0-wiki-dark.png`
- 软件制品库：`a0-packages-light.png`、`a0-packages-dark.png`
- 安全与治理：`a0-governance-light.png`、`a0-governance-dark.png`

---

## 4. A1–A6 完成后的终验复测闭环（2026-12-16）

- **门禁回归**：`type-check`（含 `noUnusedLocals`/`noUnusedParameters`）、`eslint`、`stylelint`、`vitest` 与 `vite build` 全部通过（0 错误）。
- **已关闭基线问题**：
  - `[P0 #1]` 已接入 `GET /api/v1/system/capabilities` 与 `useCapabilitiesStore`（默认演练降级），“生成演练 Digest（仅演练模式）”“填入示例文档”“真实 CI/CD 挂钩”与“演练”徽标严格随能力开关显现；Digest / 二次比对 / 冻结包完整性改为三态展示；空列表成员快捷 `@` 按契约加载 `GET /apps/{app_id}/members`。
  - `[P0 #2]` 已将旧版发布流水线、标准化流水线、批量机部署、发布环境资产收拢进研发发布工作台可折叠“旧版发布工具（旧版，迁移完成后移除）”页签，旧路由全部保留深链重定向，死代码已清理。
  - `[P1 #3]` `/governance` 已切换至 `GET /permissions/apps/{app_id}/grants` 与 `GET /permissions/my`；当前主干后端若尚未实现 `/system/capabilities`、`/apps/{id}/members`、`/permissions/apps/{id}/grants` 会返回 `404`（前端已做空态/降级处理，待 `zcode` 后端接口合入后自动激活）。
  - `[P1 #4]` 实测在 `core-ledger` 的 `/dev-release` Tab 1 输入 `version_ref = v9.9.9-test` 后切换至 `unified-payment`，表单已完全清空无残留。
  - `[P1 #5]` 使用 `viewer_a0` 复测 `/dev-release` 与 `/monitor-collab`，写操作/触发/签核/冻结/阶段重排按钮已按只读角色隐藏或禁改。
  - `[P1 #6]` 复测主动点击右上角 `退出登录`，仅显示中性提示 `"已安全退出平台"`，不再误报 `"登录状态已失效"`。
  - `[P2 #8–#13]` 环境切换器已联动驱动 `ImageRegistryView`、`VariableManagerPanel` 与 `AppCenterView`（见 `tests/envSwitch.spec.ts`）；`/ssh` 主机名 `control-plane-local` 完整展示无 `c...` 截断；`/apps` 三负责人/成员/Mermaid（`theme: base`）/公告改删就绪；顶栏用户名完整显示；旧 `v-html` / `rawFetchWithAuth` / 硬编码默认值已清除。
- **终验截图目录（`docs/screenshots/v3/`）**：已更新浅色与深色最新截图（含 `v3-login-light.png`、`v3-dashboard-{light,dark}.png`、`v3-apps-{light,dark}.png`、`v3-dev-release-{light,dark}.png`、`v3-registries-light.png`、`v3-ssh-light.png`、`v3-governance-{light,dark}.png`、`v3-viewer-dev-release.png`）。
