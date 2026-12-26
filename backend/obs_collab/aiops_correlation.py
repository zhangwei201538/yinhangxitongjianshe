"""Resolve incident scope and correlate changes and releases within its time window."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z
from backend.itsm_hub.models import ChangeRequest
from backend.models.bank_platform import (
    Application,
    AppServer,
    PipelineRun,
    VisualPipeline,
)
from backend.models.infra_ops import InfraCluster, InfraHost
from backend.models.models import ServerAsset
from backend.models.obs_collab import ObsAlertRule, ObsIncident
from backend.models.release_audit import (
    ReleaseAuditPipeline,
    ReleaseBatchDeployment,
    ReleaseDeploymentRun,
)
from backend.obs_collab.aiops_common import (
    _clean_aliases,
    _loads_list,
    _matched_aliases,
    _matched_application_aliases,
    _naive_utc,
    _normalize,
)


def _resolve_scope(db: Session, incident: ObsIncident) -> dict[str, Any]:
    """Resolve affected applications, clusters and hosts from incident identifiers only."""
    tokens: list[str] = []
    for item in _loads_list(incident.systems_json):
        value = str(item or "").strip()
        if value and value not in tokens:
            tokens.append(value)
    if incident.alert_rule_id is not None:
        rule = db.get(ObsAlertRule, incident.alert_rule_id)
        if rule is not None and rule.target and _normalize(rule.target) not in {"global", "all"}:
            target = str(rule.target).strip()
            if target and target not in tokens:
                tokens.append(target)
    token_keys = {_normalize(item) for item in tokens if _normalize(item)}

    applications = db.query(Application).order_by(Application.id.asc()).all()
    clusters = db.query(InfraCluster).order_by(InfraCluster.id.asc()).all()
    infra_hosts = db.query(InfraHost).order_by(InfraHost.id.asc()).all()
    server_rows = db.query(ServerAsset.id, ServerAsset.hostname).order_by(ServerAsset.id.asc()).all()
    bindings = db.query(AppServer.app_id, AppServer.server_id).distinct().all()

    app_map = {int(row.id): row for row in applications}
    cluster_map = {int(row.id): row for row in clusters}
    selected_app_ids: set[int] = {
        int(row.id)
        for row in applications
        if _normalize(row.code) in token_keys or _normalize(row.name) in token_keys
    }
    selected_cluster_ids: set[int] = {
        int(row.id)
        for row in clusters
        if _normalize(row.code) in token_keys or _normalize(row.name) in token_keys
    }
    selected_hostnames: set[str] = {
        str(row.hostname)
        for row in infra_hosts
        if row.hostname and _normalize(row.hostname) in token_keys
    }
    selected_hostnames.update(
        str(hostname)
        for _server_id, hostname in server_rows
        if hostname and _normalize(hostname) in token_keys
    )
    server_by_hostname = {
        str(hostname): int(server_id) for server_id, hostname in server_rows if hostname
    }
    app_bindings: dict[int, set[int]] = {}
    server_bindings: dict[int, set[int]] = {}
    for raw_app_id, raw_server_id in bindings:
        app_id, server_id = int(raw_app_id), int(raw_server_id)
        app_bindings.setdefault(app_id, set()).add(server_id)
        server_bindings.setdefault(server_id, set()).add(app_id)
    host_to_clusters: dict[str, set[int]] = {}
    cluster_hostnames: dict[int, set[str]] = {}
    for row in infra_hosts:
        if not row.hostname:
            continue
        host = str(row.hostname)
        cluster_id = int(row.cluster_id)
        host_to_clusters.setdefault(host, set()).add(cluster_id)
        cluster_hostnames.setdefault(cluster_id, set()).add(host)

    # Closure: app -> bound servers/hosts -> clusters; cluster/host -> servers -> apps.
    for _ in range(6):
        before = (len(selected_app_ids), len(selected_cluster_ids), len(selected_hostnames))
        selected_server_ids: set[int] = {
            server_by_hostname[host] for host in selected_hostnames if host in server_by_hostname
        }
        for app_id in list(selected_app_ids):
            for server_id in app_bindings.get(app_id, set()):
                selected_server_ids.add(server_id)
                for hostname, mapped_id in server_by_hostname.items():
                    if mapped_id == server_id:
                        selected_hostnames.add(hostname)
        for server_id in list(selected_server_ids):
            selected_app_ids.update(server_bindings.get(server_id, set()))
        for hostname in list(selected_hostnames):
            selected_cluster_ids.update(host_to_clusters.get(hostname, set()))
        for cluster_id in list(selected_cluster_ids):
            selected_hostnames.update(cluster_hostnames.get(cluster_id, set()))
        if before == (len(selected_app_ids), len(selected_cluster_ids), len(selected_hostnames)):
            break

    apps = [app_map[item] for item in sorted(selected_app_ids) if item in app_map]
    selected_clusters = [cluster_map[item] for item in sorted(selected_cluster_ids) if item in cluster_map]
    hostnames = sorted(selected_hostnames)
    aliases = _clean_aliases(
        [
            *tokens,
            *[row.code for row in apps],
            *[row.name for row in apps],
            *[row.code for row in selected_clusters],
            *[row.name for row in selected_clusters],
            *hostnames,
        ]
    )
    return {
        "tokens": tokens,
        "applications": apps,
        "clusters": selected_clusters,
        "hostnames": hostnames,
        "aliases": aliases,
        "application_ids": set(selected_app_ids),
        "cluster_ids": set(selected_cluster_ids),
        "hostname_set": {item.lower() for item in hostnames},
    }


def _serialize_scope(scope: dict[str, Any]) -> dict[str, Any]:
    return {
        "tokens": scope["tokens"],
        "applications": [
            {
                "id": int(row.id),
                "code": row.code,
                "name": row.name,
                "department": row.department or "",
            }
            for row in scope["applications"]
        ],
        "clusters": [
            {"id": int(row.id), "code": row.code, "name": row.name}
            for row in scope["clusters"]
        ],
        "hostnames": scope["hostnames"],
    }


def _change_event_time(row: Any) -> tuple[Optional[datetime], str]:
    for field, label in (
        ("planned_start", "planned_start"),
        ("submitted_at", "submitted_at"),
        ("created_at", "created_at"),
    ):
        value = _naive_utc(getattr(row, field, None))
        if value is not None:
            return value, label
    return None, "missing"


def _serialize_change(
    row: Any, matched_at: datetime, time_basis: str, matched_by: list[str]
) -> dict[str, Any]:
    return {
        "source": "itsm_change_requests",
        "id": int(row.id),
        "change_no": row.change_no,
        "title": row.title,
        "change_type": row.change_type,
        "status": row.status,
        "application_id": row.application_id,
        "application": row.application or "",
        "system_tier": row.system_tier,
        "impact_scope": row.impact_scope or "",
        "planned_start": utc_iso_z(_naive_utc(row.planned_start)),
        "planned_end": utc_iso_z(_naive_utc(row.planned_end)),
        "submitted_at": utc_iso_z(_naive_utc(row.submitted_at)),
        "created_at": utc_iso_z(_naive_utc(row.created_at)),
        "matched_at": utc_iso_z(matched_at),
        "time_basis": time_basis,
        "matched_by": matched_by,
    }


def _find_related_changes(
    db: Session,
    scope: dict[str, Any],
    window_start: datetime,
    window_end: datetime,
) -> list[dict[str, Any]]:
    event_time = func.coalesce(
        ChangeRequest.planned_start,
        ChangeRequest.submitted_at,
        ChangeRequest.created_at,
    )
    rows = (
        db.query(ChangeRequest)
        .filter(event_time >= window_start, event_time <= window_end)
        .order_by(ChangeRequest.id.asc())
        .all()
    )
    aliases: list[str] = scope["aliases"]
    app_ids: set[int] = scope["application_ids"]
    cluster_aliases = _clean_aliases(
        [*[row.code for row in scope["clusters"]], *[row.name for row in scope["clusters"]]]
    )
    hostnames = scope["hostnames"]
    matched_items: list[dict[str, Any]] = []
    for raw_row in rows:
        row: Any = raw_row
        stamp, basis = _change_event_time(row)
        if stamp is None or not window_start <= stamp <= window_end:
            continue
        matched_by = _matched_application_aliases(
            row.application_id, row.application, app_ids, aliases
        )
        scope_text = "\n".join(
            [row.title or "", row.description or "", row.impact_scope or ""]
        )
        for alias in _matched_aliases(scope_text, aliases):
            key = f"scope_text:{alias}"
            if key not in matched_by:
                matched_by.append(key)
        # Explicit cluster/host mentions in change text count as same-cluster evidence.
        for alias in _matched_aliases(scope_text, cluster_aliases):
            key = f"cluster:{alias}"
            if key not in matched_by:
                matched_by.append(key)
        if hostnames:
            for alias in _matched_aliases(scope_text, hostnames):
                key = f"host:{alias}"
                if key not in matched_by:
                    matched_by.append(key)
        if not matched_by:
            continue
        matched_items.append(_serialize_change(row, stamp, basis, matched_by))
    matched_items.sort(key=lambda item: (item["matched_at"] or "", int(item["id"])), reverse=True)
    return matched_items


def _interval_overlap(
    started_raw: Any, finished_raw: Any, window_start: datetime, window_end: datetime
) -> tuple[bool, Optional[datetime], Optional[datetime], str]:
    started = _naive_utc(started_raw)
    finished = _naive_utc(finished_raw)
    if started is None and finished is None:
        return False, None, None, "missing"
    if started is None:
        started = finished
    if started is None:
        return False, None, None, "missing"
    if finished is None:
        # An open-ended run only counts when it started inside the incident lookback window.
        return window_start <= started <= window_end, started, None, "started_at"
    if finished < started:
        finished = started
    overlaps = started <= window_end and finished >= window_start
    basis = "finished_at" if finished >= window_start else "started_at"
    return overlaps, started, finished, basis


def _release_row(
    *,
    source: str,
    record_id: int,
    title: str,
    application: str,
    application_id: Optional[int],
    status: str,
    started: Optional[datetime],
    finished: Optional[datetime],
    matched_by: list[str],
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    matched_at = finished or started
    item: dict[str, Any] = {
        "source": source,
        "id": record_id,
        "title": title,
        "application": application,
        "application_id": application_id,
        "status": status,
        "started_at": utc_iso_z(started),
        "finished_at": utc_iso_z(finished),
        "matched_at": utc_iso_z(matched_at),
        "matched_by": matched_by,
    }
    if extra:
        item.update(extra)
    return item


def _find_related_releases(
    db: Session,
    scope: dict[str, Any],
    window_start: datetime,
    window_end: datetime,
) -> list[dict[str, Any]]:
    aliases: list[str] = scope["aliases"]
    app_ids: set[int] = scope["application_ids"]
    host_set: set[str] = scope["hostname_set"]
    records: list[dict[str, Any]] = []

    # 1) Visual pipeline runs (bank_platform.PipelineRun)
    visual_rows = (
        db.query(PipelineRun, VisualPipeline.name)
        .outerjoin(VisualPipeline, VisualPipeline.id == PipelineRun.pipeline_id)
        .filter(
            PipelineRun.started_at <= window_end,
            or_(PipelineRun.finished_at.is_(None), PipelineRun.finished_at >= window_start),
        )
        .order_by(PipelineRun.id.asc())
        .all()
    )
    for raw_row, raw_pipeline_name in visual_rows:
        row: Any = raw_row
        pipeline_name: Any = raw_pipeline_name
        overlap, started, finished, _basis = _interval_overlap(
            row.started_at, row.finished_at, window_start, window_end
        )
        if not overlap or started is None:
            continue
        matched_by = _matched_application_aliases(row.app_id, "", app_ids, aliases)
        if not matched_by:
            continue
        records.append(
            _release_row(
                source="pipeline_run",
                record_id=int(row.id),
                title=f"{pipeline_name or '可视化流水线'} / {row.version_ref}",
                application="",
                application_id=int(row.app_id),
                status=row.status,
                started=started,
                finished=finished,
                matched_by=matched_by,
                extra={
                    "pipeline_id": int(row.pipeline_id),
                    "pipeline_name": pipeline_name or "",
                    "version_ref": row.version_ref,
                    "change_summary": row.change_summary or "",
                    "execution_mode": row.execution_mode,
                },
            )
        )

    # 2) Commit/build pipelines (ReleaseAuditPipeline)
    audit_rows = (
        db.query(ReleaseAuditPipeline)
        .filter(
            ReleaseAuditPipeline.created_at >= window_start,
            ReleaseAuditPipeline.created_at <= window_end,
        )
        .order_by(ReleaseAuditPipeline.id.asc())
        .all()
    )
    for raw_row in audit_rows:
        row = raw_row
        created = _naive_utc(row.created_at)
        if created is None:
            continue
        matched_by = [
            f"service_name:{alias}"
            for alias in _matched_aliases(row.service_name or "", aliases)
        ]
        text = "\n".join([row.commit_msg or "", row.branch or ""])
        for alias in _matched_aliases(text, aliases):
            key = f"commit_text:{alias}"
            if key not in matched_by:
                matched_by.append(key)
        if not matched_by:
            continue
        records.append(
            _release_row(
                source="release_audit_pipeline",
                record_id=int(row.id),
                title=f"{row.service_name} / {row.commit_id}",
                application=row.service_name or "",
                application_id=None,
                status=row.paas_status,
                started=created,
                finished=created,
                matched_by=matched_by,
                extra={
                    "service_name": row.service_name,
                    "commit_id": row.commit_id,
                    "branch": row.branch,
                    "author": row.author,
                    "release_date": row.release_date or "",
                    "commit_msg": row.commit_msg or "",
                    "deploy_env": row.deploy_env or "",
                },
            )
        )

    # 3) Standard delivery runs (ReleaseDeploymentRun)
    deployment_rows = (
        db.query(ReleaseDeploymentRun)
        .filter(
            ReleaseDeploymentRun.started_at <= window_end,
            or_(
                ReleaseDeploymentRun.finished_at.is_(None),
                ReleaseDeploymentRun.finished_at >= window_start,
            ),
        )
        .order_by(ReleaseDeploymentRun.id.asc())
        .all()
    )
    for raw_row in deployment_rows:
        row = raw_row
        overlap, started, finished, basis = _interval_overlap(
            row.started_at, row.finished_at, window_start, window_end
        )
        if not overlap or started is None:
            continue
        matched_by = [
            f"application:{alias}"
            for alias in _matched_aliases(row.application or "", aliases)
        ]
        if not matched_by:
            continue
        records.append(
            _release_row(
                source="release_deployment_run",
                record_id=int(row.id),
                title=f"{row.pipeline_name} / {row.application}",
                application=row.application,
                application_id=None,
                status=row.status,
                started=started,
                finished=finished,
                matched_by=matched_by,
                extra={
                    "pipeline_name": row.pipeline_name,
                    "pipeline_type": row.pipeline_type,
                    "release_date": row.release_date or "",
                    "time_basis": basis,
                },
            )
        )

    # 4) Batch machine deployments (ReleaseBatchDeployment)
    batch_rows = (
        db.query(ReleaseBatchDeployment)
        .filter(
            ReleaseBatchDeployment.started_at <= window_end,
            or_(
                ReleaseBatchDeployment.finished_at.is_(None),
                ReleaseBatchDeployment.finished_at >= window_start,
            ),
        )
        .order_by(ReleaseBatchDeployment.id.asc())
        .all()
    )
    for raw_row in batch_rows:
        row = raw_row
        overlap, started, finished, basis = _interval_overlap(
            row.started_at, row.finished_at, window_start, window_end
        )
        if not overlap or started is None:
            continue
        matched_by = [
            f"application:{alias}"
            for alias in _matched_aliases(row.application or "", aliases)
        ]
        hosts = [str(item) for item in _loads_list(row.hosts_json) if isinstance(item, str)]
        if host_set:
            for host in hosts:
                if host.strip().lower() in host_set:
                    key = f"host:{host.strip()}"
                    if key not in matched_by:
                        matched_by.append(key)
        if not matched_by:
            continue
        records.append(
            _release_row(
                source="release_batch_deployment",
                record_id=int(row.id),
                title=f"{row.application} {row.environment} 批量部署",
                application=row.application,
                application_id=None,
                status=row.status,
                started=started,
                finished=finished,
                matched_by=matched_by,
                extra={
                    "environment": row.environment,
                    "release_date": row.release_date or "",
                    "hosts": hosts,
                    "total_hosts": int(row.total_hosts or 0),
                    "success_count": int(row.success_count or 0),
                    "failed_count": int(row.failed_count or 0),
                    "note": row.note or "",
                    "time_basis": basis,
                },
            )
        )

    records.sort(
        key=lambda item: (
            item["matched_at"] or "",
            str(item["source"]),
            int(item["id"]),
        ),
        reverse=True,
    )
    return records
