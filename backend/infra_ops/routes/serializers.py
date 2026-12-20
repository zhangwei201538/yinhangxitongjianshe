"""JSON serializers for infrastructure & operations ORM rows."""

from __future__ import annotations

from backend.core.time_utils import utc_iso_z
from backend.models.infra_ops import (
    DrDrill,
    HostInspection,
    InfraCluster,
    InfraHost,
    MiddlewareParam,
    NetworkPolicy,
)

from .common import _loads


def _serialize_cluster(cluster: InfraCluster, host_count: int = 0, online_count: int = 0) -> dict:
    return {
        "id": cluster.id,
        "code": cluster.code,
        "name": cluster.name,
        "description": cluster.description or "",
        "region": cluster.region or "",
        "host_count": host_count,
        "online_count": online_count,
    }


def _serialize_host(host: InfraHost) -> dict:
    return {
        "id": host.id,
        "cluster_id": host.cluster_id,
        "hostname": host.hostname,
        "role": host.role or "",
        "ip": host.ip,
        "port": host.port,
        "ssh_user": host.ssh_user or "",
        "conn_timeout": host.conn_timeout,
        "tofu_policy": host.tofu_policy or "reject",
        "idc": host.idc or "",
        "env": host.env or "",
        "spec": host.spec or "",
        "os_info": host.os_info or "",
        "key_state": host.key_state or "pending",
        "fingerprint": host.fingerprint or "",
        "latency_ms": host.latency_ms,
        "status": host.status or "online",
        "cpu_usage": host.cpu_usage,
        "mem_usage": host.mem_usage,
        "disk_usage": host.disk_usage,
        "last_inspected_at": utc_iso_z(host.last_inspected_at),
        "created_at": utc_iso_z(host.created_at),
        "updated_at": utc_iso_z(host.updated_at),
    }


def _serialize_inspection(row: HostInspection) -> dict:
    return {
        "id": row.id,
        "host_id": row.host_id,
        "cluster_id": row.cluster_id,
        "hostname": row.hostname,
        "status": row.status,
        "summary": row.summary,
        "metrics": _loads(row.metrics_json, {}),
        "issues": _loads(row.issues_json, []),
        "inspected_by": row.inspected_by,
        "inspected_at": utc_iso_z(row.inspected_at),
    }


def _serialize_drill(row: DrDrill) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "cluster_id": row.cluster_id,
        "name": row.name,
        "mode": row.mode,
        "status": row.status,
        "target_rpo_seconds": row.target_rpo_seconds,
        "target_rto_seconds": row.target_rto_seconds,
        "actual_rpo_seconds": row.actual_rpo_seconds,
        "actual_rto_seconds": row.actual_rto_seconds,
        "steps": _loads(row.steps_json, []),
        "note": row.note or "",
        "created_by": row.created_by or "",
        "started_by": row.started_by or "",
        "started_at": utc_iso_z(row.started_at),
        "finished_at": utc_iso_z(row.finished_at),
        "created_at": utc_iso_z(row.created_at),
    }


def _serialize_param(row: MiddlewareParam) -> dict:
    return {
        "id": row.id,
        "cluster_id": row.cluster_id,
        "component": row.component,
        "instance": row.instance or "",
        "env": row.env or "",
        "param_key": row.param_key,
        "param_value": row.param_value,
        "unit": row.unit or "",
        "risk_level": row.risk_level or "medium",
        "description": row.description or "",
        "updated_by": row.updated_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def _serialize_policy(row: NetworkPolicy) -> dict:
    return {
        "id": row.id,
        "cluster_id": row.cluster_id,
        "name": row.name,
        "kind": row.kind,
        "source": row.source or "",
        "destination": row.destination or "",
        "port": row.port,
        "protocol": row.protocol or "TCP",
        "action": row.action or "allow",
        "priority": row.priority,
        "tls_mode": row.tls_mode or "",
        "enabled": bool(row.enabled),
        "description": row.description or "",
        "updated_by": row.updated_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }
