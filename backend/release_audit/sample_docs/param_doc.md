# payment-core v2.4.0 CMC / etcd 参数变更文档

| 参数名 | 变更后目标值 | 备注 |
| :--- | :--- | :--- |
| `db.pool.max_connections` | `500` | 扩容连接池（注：测试环境当前还是 200，用于演示 Diff 拦截） |
| `http.timeout.ms` | `3000` | 保持不变 |
| `feature.ai_risk_check` | `true` | 开启 AI 风控校验 |
| `redis.cluster.nodes` | `10.20.1.11:6379,10.20.1.12:6379` | Redis 集群地址 |
| `log.level` | `INFO` | 要求调整为 INFO（测试环境当前仍为 DEBUG，用于演示红线拦截） |
