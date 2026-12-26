# Bandit 分诊基线

扫描命令：`bandit -q -r backend -ll`。当前基线 9 条，均为静态扫描发现，不等同于 9 个已确认漏洞。CI 使用 `bandit-baseline.json` 仅排除下列既有指纹；新文件、新规则或代码变化必须重新分诊，不能用批量 `# nosec` 替代。

| 规则 | 文件/行（生成时） | 分诊结论 |
| --- | --- | --- |
| B104 | `backend/core/config.py:575` | 对配置字符串 `0.0.0.0`/`::` 做安全告警判断，不是 bind 调用；空 CIDR 会触发明确安全告警。 |
| B608 | `backend/core/migrations.py:93,106` | `date_expr` 仅从固定列名或固定空字符串选择，没有外部输入；历史表复制使用固定表名。 |
| B608 | `backend/core/migrations.py:289` | 表名来自代码内固定元组， UPDATE 仅处理固定外键列，不接收请求参数。 |
| B608 | `backend/scripts/backup_db.py:52` | 表名由 SQLAlchemy inspector 读取并通过双引号转义；不拼接用户输入，COUNT 只用于备份核验。 |
| B608 | `backend/scripts/rotate_data_key.py:67,93` | 表/列来自固定的凭据轮换白名单；行 ID 使用绑定参数，禁止任意外部表名。 |
| B601 | `backend/services/ssh_service.py:462` | 这是受控远程执行功能；调用链保留角色、命令评估、主机指纹、超时、输出上限和审计约束，不是新增任意命令入口。 |
| B104 | `backend/services/syslog_service.py:423` | `0.0.0.0` 是 peer 信息缺失时的审计回退标记，不是监听地址；监听绑定由独立配置和 CIDR 告警控制。 |

每次减少基线时应更新 JSON 和本表。任何新增项必须写明机制分析、调用链证据与责任人，不能直接提高 `.github/quality-ratchet.json` 的数量或文件/规则允许集。
