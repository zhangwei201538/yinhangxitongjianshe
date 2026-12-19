# 性能基线报告模板（D-26）

> 在固定 CPU / 内存 / 数据库 / Python 版本的内网 runner 上，用同一参数重复至少 3 次；不同环境数字不可横向判定。

## 运行

```powershell
$PY = "E:\ops_control_center\ops_control_center\.venv\Scripts\python.exe"
& $PY -m tests.perf.load_baseline --quick
& $PY -m tests.perf.load_baseline --output tests/perf/current-baseline.json
& $PY -m tests.perf.load_baseline --baseline tests/perf/current-baseline.json
```

脚本默认使用隔离的临时 SQLite 数据库和测试签名密钥，不访问生产数据库。覆盖：受并发上限约束的批量任务调度、SQLite WAL 日志批量写入吞吐、鉴权接口 `GET /api/v1/system/capabilities` 并发延迟。

## 报告字段

| 场景 | 指标 | 基线值 | 本次值 | 允许退化 | 结论 |
|---|---|---:|---:|---:|---|
| 批量任务并发 | P50 / P95 / P99 ms；jobs/s | 待实测 | 待实测 | ≤ 20% | 待评审 |
| 日志写入吞吐 | rows/s（100 条/批） | 待实测 | 待实测 | ≥ 基线 80% | 待评审 |
| 鉴权接口延迟 | P50 / P95 / P99 ms | 待实测 | 待实测 | ≤ 20% | 待评审 |

## 判定规则

- `compare_to_baseline()` 对比批量并发与鉴权延迟的 P95/P99（允许上浮 20%）以及日志写入吞吐（允许下降 20%）。
- 先人工复核 runner 噪声，再把 `thresholds_template` 更新为团队批准的门槛；本模板不伪造历史实测值。
- 出现退化时同时检查事件循环阻塞、SQLite 锁竞争、BoundedSemaphore 并发设置和日志刷盘策略。
