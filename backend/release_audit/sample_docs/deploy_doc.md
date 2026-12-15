# payment-core v2.4.0 测试环境部署文档

## 1. 域名与负载均衡（F5 / SLB）
| 配置项 | 目标配置值 | 说明 |
| :--- | :--- | :--- |
| `pay-test.corp.local` | `A -> 172.16.88.20 (F5 VIP), tls=TLS1.3, cert_expire=2035-06-01` | 测试环境 HTTPS 域名 |
| `pool_payment_core_https` | `vip=172.16.88.20:443,members=10.20.2.10:8080(UP),10.20.2.11:8080(UP),interval=5s` | F5 节点池 |
| `slb-pay-test-01` | `vip=10.20.100.10,port=443,backends=2/2_up,health_check=/healthz` | 内网 SLB |

## 2. 中间件与存储（ZK / Kafka / NOS / NAS）
- `/services/payment-core/nodes`: `10.20.2.10:8080,10.20.2.11:8080`
- `/config/payment-core/lock_timeout`: `15s`
- `topic.pay.order.events`: `partitions=12,replication=2,retention_hours=168`
- `topic.pay.audit.logs`: `partitions=3,replication=2,retention_hours=72`
- `bucket.pay-receipts-test`: `acl=private,quota=500GB,versioning=on`
- `/mnt/nas/payment/export`: `rw,nfs4,server=10.20.9.50:/data/pay_export`
