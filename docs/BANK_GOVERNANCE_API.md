# 银行治理中心 Python API

银行治理中心是纯 Python FastAPI 路由，复用现有数据库、RBAC、审计哈希链和迁移机制。
它面向科技治理，不处理账务余额、支付指令或客户交易。

API 前缀为 `/api/v1/bank`，当前挂载在发布审核中心、基础设施与运维中心以及旧兼容入口。

## 数据治理

- `POST /data-assets` 登记数据资产和数据分级
- `GET /data-assets` 查询数据资产台账
- `POST /data-access-requests` 发起最小权限访问申请
- `GET /data-access-requests` 查询本人或审计角色可见的申请
- `POST /data-access-requests/{id}/approve` 由管理员审批
- `POST /data-access-requests/{id}/revoke` 由系统管理员吊销

申请人不能审批自己的申请。未指定期限时默认批准 30 天，且不能超过申请期限。时间统一转换为 UTC，无时区的输入按 UTC 处理。到期后列表返回 expired，汇总剔除过期申请，审批和吊销会被拒绝。数据库保留原始决策，外部数据源授权与撤权需要另行接入。

## SOC 安全事件

- `POST /security-incidents` 创建安全事件
- `GET /security-incidents` 查询事件
- `POST /security-incidents/{id}/transition` 推进 detected、triaged、contained、resolved、closed 状态

事件解决或关闭前必须填写根因。需报送的事件关闭前须填写报送编号。已解决或关闭的事件可以重开，重开后须重新研判、遏制和填写根因。所有状态变化写入审计链。

## 第三方风险

- `POST /vendors` 登记外包和供应商
- `GET /vendors` 查询供应商风险台账
- `POST /vendors/{id}/assess` 由管理员提交固有风险、控制有效性和剩余风险

剩余风险由服务端计算。高风险项目保持 `mitigation_required`，不能由客户端直接伪造通过状态。

## 监管报送

- `POST /regulatory-reports` 创建报送任务
- `GET /regulatory-reports` 查询报送任务
- `POST /regulatory-reports/{id}/submit` 提交证据摘要和双人复核摘要

owner 必须与当前登录用户名一致，编制人不能完成最终提交。此处仅登记内部复核，不向监管机构传输报文。服务端保存证据 SHA-256 和提交摘要，提交后状态不可重复提交。

## 权限和审计

- 查看接口要求登录
- 创建和推进操作要求 operator
- 审批、风险评估和最终复核要求 admin 或 sys_admin。报送查询另允许 auditor 和 sec_admin，只读角色不能提交决策
- 吊销访问权限要求 admin
- 所有写操作记录 `BANK_GOVERNANCE` 模块审计事件
- 数据库迁移版本为 v40，旧数据库启动时会幂等创建治理表
