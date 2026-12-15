import json
from collections import defaultdict

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session, defer

from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import AlertEvent, AuditLog, BatchJob, MetricSnapshot, ServerAsset, User

router = APIRouter(prefix="/dashboard", tags=["全局监控大屏"])


@router.get("/overview")
def get_dashboard_overview(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    # Read-only dashboard: never fetch/decrypt SSH credentials.
    assets = (
        db.query(ServerAsset)
        .options(defer(ServerAsset.ssh_password), defer(ServerAsset.ssh_key))
        .order_by(ServerAsset.id.asc())
        .all()
    )
    total_nodes = len(assets)
    online_nodes = sum(1 for a in assets if a.status == "online")
    warning_nodes = sum(1 for a in assets if a.status == "warning")
    critical_nodes = sum(1 for a in assets if a.status == "critical")
    offline_nodes = sum(1 for a in assets if a.status == "offline")
    # unknown = 远程采集失败（认证/超时/主机密钥不匹配），指标为旧值，单独统计避免误读
    unknown_nodes = sum(1 for a in assets if a.status == "unknown")

    # Averages over nodes with trustworthy telemetry: offline nodes have stale
    # values and unknown nodes failed remote collection (their values are old
    # placeholders), so both are excluded from average utilization.
    rated_assets = [a for a in assets if a.status not in ("offline", "unknown")]
    avg_cpu = round(sum(a.cpu_usage for a in rated_assets) / len(rated_assets), 1) if rated_assets else 0.0
    avg_mem = round(sum(a.mem_usage for a in rated_assets) / len(rated_assets), 1) if rated_assets else 0.0
    known_assets = [a for a in assets if a.status != "unknown"]
    avg_disk = round(sum(a.disk_usage for a in known_assets) / len(known_assets), 1) if known_assets else 0.0
    total_net_in = round(sum(a.net_in_kbps for a in rated_assets) / 1024.0, 2)  # MB/s
    total_net_out = round(sum(a.net_out_kbps for a in rated_assets) / 1024.0, 2)

    # Separate count: the `.limit(15)` below only bounds the preview list and must
    # never truncate the KPI (previously it reported at most 15 firing alerts).
    firing_alerts_count = db.query(AlertEvent).filter(AlertEvent.status == "firing").count()
    firing_alerts = (
        db.query(AlertEvent)
        .filter(AlertEvent.status == "firing")
        .order_by(AlertEvent.fired_at.desc())
        .limit(15)
        .all()
    )
    total_jobs = db.query(BatchJob).count()
    total_audits = db.query(AuditLog).count()

    # 1. Real-time cluster time-series (aggregated by last 20 timestamps)
    recent_snaps = (
        db.query(MetricSnapshot)
        .order_by(MetricSnapshot.recorded_at.desc())
        .limit(max(total_nodes * 20, 200))
        .all()
    )
    buckets = defaultdict(lambda: {"cpu": [], "mem": [], "io": [], "net": []})
    for s in recent_snaps:
        # Full UTC ISO timestamp: the SPA converts it to the browser's local timezone.
        key = s.recorded_at.isoformat(timespec="seconds") + "Z"
        buckets[key]["cpu"].append(s.cpu_usage)
        buckets[key]["mem"].append(s.mem_usage)
        buckets[key]["io"].append(s.disk_io_mbps)
        buckets[key]["net"].append((s.net_in_kbps + s.net_out_kbps) / 1024.0)

    sorted_times = sorted(buckets.keys())[-20:]
    timeseries = {
        "timestamps": sorted_times,
        "avg_cpu": [round(sum(buckets[t]["cpu"]) / len(buckets[t]["cpu"]), 1) for t in sorted_times],
        "avg_mem": [round(sum(buckets[t]["mem"]) / len(buckets[t]["mem"]), 1) for t in sorted_times],
        "total_io_mbps": [round(sum(buckets[t]["io"]), 1) for t in sorted_times],
        "total_net_mbps": [round(sum(buckets[t]["net"]), 1) for t in sorted_times],
    }

    # 2. Cluster health topology graph (Core -> Groups -> Nodes)
    topo_nodes = [
        {
            "id": "CORE_HUB",
            "name": "AETHER-OPS 核心管控",
            "category": 0,
            "symbolSize": 52,
            "status": "online",
            "value": f"{total_nodes} 节点",
        }
    ]
    topo_links = []
    groups = sorted(list({a.group_name for a in assets}))
    for g in groups:
        gid = f"GRP_{g}"
        g_assets = [a for a in assets if a.group_name == g]
        g_status = "online"
        if any(a.status in ("critical", "offline") for a in g_assets):
            g_status = "critical"
        elif any(a.status == "warning" for a in g_assets):
            g_status = "warning"
        topo_nodes.append(
            {
                "id": gid,
                "name": g,
                "category": 1,
                "symbolSize": 34,
                "status": g_status,
                "value": f"{len(g_assets)} 台",
            }
        )
        topo_links.append({"source": "CORE_HUB", "target": gid})

    for a in assets:
        nid = f"NODE_{a.id}"
        topo_nodes.append(
            {
                "id": nid,
                "name": a.hostname,
                "category": 2,
                "symbolSize": 22,
                "status": a.status,
                "ip": a.ip,
                "cpu": a.cpu_usage,
                "mem": a.mem_usage,
                "value": f"CPU {a.cpu_usage}% / MEM {a.mem_usage}%",
            }
        )
        topo_links.append({"source": f"GRP_{a.group_name}", "target": nid})

    # 3. Resource utilization heatmap (Nodes x [CPU, MEM, DISK, LOAD%])
    heatmap_hosts = [a.hostname for a in assets]
    heatmap_metrics = ["CPU %", "内存 %", "磁盘 %", "负载指数"]
    heatmap_data = []
    for y_idx, a in enumerate(assets):
        load_pct = min(100.0, round(a.load_avg * 10.0, 1))
        vals = [a.cpu_usage, a.mem_usage, a.disk_usage, load_pct]
        for x_idx, v in enumerate(vals):
            heatmap_data.append([x_idx, y_idx, round(v, 1)])

    return {
        "kpis": {
            "total_nodes": total_nodes,
            "online_nodes": online_nodes,
            "warning_nodes": warning_nodes,
            "critical_nodes": critical_nodes,
            "offline_nodes": offline_nodes,
            "unknown_nodes": unknown_nodes,
            "health_score": round(((online_nodes + warning_nodes * 0.6) / total_nodes) * 100, 1) if total_nodes else 100.0,
            "avg_cpu": avg_cpu,
            "avg_mem": avg_mem,
            "avg_disk": avg_disk,
            "total_net_in_mbps": total_net_in,
            "total_net_out_mbps": total_net_out,
            "firing_alerts_count": firing_alerts_count,
            "total_batch_jobs": total_jobs,
            "total_audit_logs": total_audits,
        },
        # 与前端约定的 stats 别名：firing 总数取真实 count（不受预览列表 limit 影响）。
        "stats": {"firing_alerts_count": firing_alerts_count},
        "timeseries": timeseries,
        "topology": {"nodes": topo_nodes, "links": topo_links},
        "heatmap": {
            "hosts": heatmap_hosts,
            "metrics": heatmap_metrics,
            "data": heatmap_data,
        },
        "firing_alerts": [
            {
                "id": e.id,
                "rule_name": e.rule_name,
                "hostname": e.hostname,
                "severity": e.severity,
                "metric": e.metric,
                "current_value": e.current_value,
                "threshold": e.threshold,
                "message": e.message,
                "status": e.status,
                "fired_at": utc_iso_z(e.fired_at),
                "dispatch_status": e.dispatch_status,
            }
            for e in firing_alerts
        ],
        "server_time": utc_now().isoformat(timespec="seconds") + "Z",
    }
