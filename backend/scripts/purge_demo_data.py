"""Safely inspect/purge recognized demo fixtures (dry-run by default; requires --yes)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from sqlalchemy.orm import Session

DEMO_ONCALL_PHONES = {
    "138****2210",
    "139****6612",
    "137****4098",
    "136****7731",
    "135****9022",
    "133****1187",
    "132****5540",
}


def _ids(db: Session, model, column, values) -> list[int]:
    if not values:
        return []
    return [row[0] for row in db.query(model.id).filter(column.in_(list(values))).all()]


def collect_demo_counts(db: Session, *, include_infra: bool = False, include_obs: bool = False) -> dict[str, int]:
    from backend.infra_ops.seed import DEMO_CLUSTERS, DEMO_DRILLS, DEMO_HOSTS, DEMO_MW_PARAMS, DEMO_POLICIES
    from backend.models.infra_ops import (
        DrDrill,
        HostInspection,
        InfraCluster,
        InfraHost,
        MiddlewareParam,
        NetworkPolicy,
    )
    from backend.models.models import (
        AlertEvent,
        AlertRule,
        MetricSnapshot,
        NotificationChannel,
        ServerAsset,
        SystemLog,
    )
    from backend.models.obs_collab import (
        ObsAlertRule,
        ObsIncident,
        ObsIncidentResponder,
        ObsIncidentTimeline,
        ObsLogEntry,
        ObsOncallShift,
        ObsRoutingRule,
        ObsTraceSpan,
        ObsWikiDoc,
    )
    from backend.obs_collab.seed import DEMO_LOGS, DEMO_ROUTING, DEMO_RULES, DEMO_TRACES, DEMO_WIKI
    from backend.services.seed_service import DEMO_ASSET_HOSTNAMES, DEMO_CHANNEL_NAMES, DEMO_RULE_NAMES

    counts: dict[str, int] = {}
    asset_ids = _ids(db, ServerAsset, ServerAsset.hostname, DEMO_ASSET_HOSTNAMES)
    rule_ids = _ids(db, AlertRule, AlertRule.name, DEMO_RULE_NAMES)
    counts["server_assets"] = len(asset_ids)
    counts["notification_channels"] = (
        db.query(NotificationChannel).filter(NotificationChannel.name.in_(DEMO_CHANNEL_NAMES)).count()
    )
    counts["alert_rules"] = len(rule_ids)
    counts["alert_events"] = (
        db.query(AlertEvent)
        .filter(
            AlertEvent.rule_id.in_(rule_ids)
            | AlertEvent.rule_name.in_(DEMO_RULE_NAMES)
            | AlertEvent.hostname.in_(DEMO_ASSET_HOSTNAMES)
            if rule_ids
            else (AlertEvent.rule_name.in_(DEMO_RULE_NAMES) | AlertEvent.hostname.in_(DEMO_ASSET_HOSTNAMES))
        )
        .count()
    )
    counts["metric_snapshots"] = (
        db.query(MetricSnapshot)
        .filter(
            MetricSnapshot.asset_id.in_(asset_ids) | MetricSnapshot.hostname.in_(DEMO_ASSET_HOSTNAMES)
            if asset_ids
            else MetricSnapshot.hostname.in_(DEMO_ASSET_HOSTNAMES)
        )
        .count()
    )
    counts["system_logs"] = db.query(SystemLog).filter(SystemLog.message.like("%[DEMO-DATA]%")).count()

    if include_infra:
        cluster_codes = {row[0] for row in DEMO_CLUSTERS}
        cluster_ids = _ids(db, InfraCluster, InfraCluster.code, cluster_codes)
        host_names = [row[0] for row in DEMO_HOSTS]
        host_ids = _ids(db, InfraHost, InfraHost.hostname, host_names)
        mw_keys = {(row[0], row[1], row[2], row[4], row[5]) for row in DEMO_MW_PARAMS}
        params = []
        if cluster_ids:
            clusters = {c.id: c.code for c in db.query(InfraCluster).filter(InfraCluster.id.in_(cluster_ids)).all()}
            for row in db.query(MiddlewareParam).filter(MiddlewareParam.cluster_id.in_(cluster_ids)).all():
                if (
                    clusters.get(row.cluster_id),
                    row.component,
                    row.instance,
                    row.param_key,
                    row.param_value,
                ) in mw_keys:
                    params.append(row.id)
        counts["infra_clusters"] = len(cluster_ids)
        counts["infra_hosts"] = len(host_ids)
        counts["infra_host_inspections"] = (
            db.query(HostInspection).filter(HostInspection.host_id.in_(host_ids)).count() if host_ids else 0
        )
        counts["infra_middleware_params"] = len(params)
        counts["infra_network_policies"] = (
            db.query(NetworkPolicy).filter(NetworkPolicy.name.in_([row[1] for row in DEMO_POLICIES])).count()
        )
        drill_names = {row["name"] for row in DEMO_DRILLS}
        counts["infra_dr_drills"] = (
            db.query(DrDrill)
            .filter((DrDrill.name.in_(drill_names)) | (DrDrill.code.in_(["DR-2026-001", "DR-2026-002"])))
            .count()
        )
    if include_obs:
        rule_codes = {row[0] for row in DEMO_RULES}
        obs_rule_ids = _ids(db, ObsAlertRule, ObsAlertRule.code, rule_codes)
        incident_ids = _ids(db, ObsIncident, ObsIncident.code, {"INC-DEMO-014"})
        wiki_titles = {row["title"] for row in DEMO_WIKI}
        wiki_ids = [
            row[0]
            for row in db.query(ObsWikiDoc.id)
            .filter(
                ObsWikiDoc.title.in_(wiki_titles) | ObsWikiDoc.source_incident_id.in_(incident_ids)
                if incident_ids
                else ObsWikiDoc.title.in_(wiki_titles)
            )
            .all()
        ]
        counts["obs_alert_rules"] = len(obs_rule_ids)
        counts["obs_routing_rules"] = (
            db.query(ObsRoutingRule).filter(ObsRoutingRule.name.in_([row[0] for row in DEMO_ROUTING])).count()
        )
        demo_log_keys = {(row[0], row[2], row[3]) for row in DEMO_LOGS}
        log_count = 0
        for row in db.query(ObsLogEntry.service, ObsLogEntry.message, ObsLogEntry.trace_id).all():
            if row in demo_log_keys:
                log_count += 1
        counts["obs_log_entries"] = log_count
        counts["obs_trace_spans"] = db.query(ObsTraceSpan).filter(ObsTraceSpan.trace_id.in_(list(DEMO_TRACES))).count()
        counts["obs_oncall_shifts"] = (
            db.query(ObsOncallShift).filter(ObsOncallShift.phone_masked.in_(DEMO_ONCALL_PHONES)).count()
        )
        counts["obs_incidents"] = len(incident_ids)
        counts["obs_incident_timeline"] = (
            db.query(ObsIncidentTimeline).filter(ObsIncidentTimeline.incident_id.in_(incident_ids)).count()
            if incident_ids
            else 0
        )
        counts["obs_incident_responders"] = (
            db.query(ObsIncidentResponder).filter(ObsIncidentResponder.incident_id.in_(incident_ids)).count()
            if incident_ids
            else 0
        )
        counts["obs_wiki_docs"] = len(wiki_ids)
    return counts


def purge_demo_data(
    db: Session, *, include_infra: bool = False, include_obs: bool = False, execute: bool = False
) -> dict[str, Any]:
    """Return planned counts; when execute=True, delete only exact demo fixtures and audit it."""
    counts = collect_demo_counts(db, include_infra=include_infra, include_obs=include_obs)
    if not execute:
        return {"dry_run": True, "counts": counts, "total": sum(counts.values())}
    from backend.infra_ops.seed import DEMO_CLUSTERS, DEMO_DRILLS, DEMO_HOSTS, DEMO_MW_PARAMS, DEMO_POLICIES
    from backend.models.infra_ops import (
        DrDrill,
        HostInspection,
        InfraCluster,
        InfraHost,
        MiddlewareParam,
        NetworkPolicy,
    )
    from backend.models.models import (
        AlertEvent,
        AlertRule,
        MetricSnapshot,
        NotificationChannel,
        ServerAsset,
        SystemLog,
    )
    from backend.models.obs_collab import (
        ObsAlertRule,
        ObsIncident,
        ObsIncidentResponder,
        ObsIncidentTimeline,
        ObsLogEntry,
        ObsOncallShift,
        ObsRoutingRule,
        ObsTraceSpan,
        ObsWikiDoc,
    )
    from backend.obs_collab.seed import DEMO_LOGS, DEMO_ROUTING, DEMO_RULES, DEMO_TRACES, DEMO_WIKI
    from backend.services.audit_service import record_audit
    from backend.services.seed_service import DEMO_ASSET_HOSTNAMES, DEMO_CHANNEL_NAMES, DEMO_RULE_NAMES

    record_audit(
        db,
        username="system",
        module="SYSTEM",
        action="DEMO_DATA_PURGED",
        target="demo-cleanup",
        detail=json.dumps(counts, ensure_ascii=False),
        status="success",
    )
    asset_ids = _ids(db, ServerAsset, ServerAsset.hostname, DEMO_ASSET_HOSTNAMES)
    rule_ids = _ids(db, AlertRule, AlertRule.name, DEMO_RULE_NAMES)
    (
        db.query(MetricSnapshot)
        .filter(
            MetricSnapshot.asset_id.in_(asset_ids) | MetricSnapshot.hostname.in_(DEMO_ASSET_HOSTNAMES)
            if asset_ids
            else MetricSnapshot.hostname.in_(DEMO_ASSET_HOSTNAMES)
        )
        .delete(synchronize_session=False)
    )
    (
        db.query(AlertEvent)
        .filter(
            AlertEvent.rule_id.in_(rule_ids)
            | AlertEvent.rule_name.in_(DEMO_RULE_NAMES)
            | AlertEvent.hostname.in_(DEMO_ASSET_HOSTNAMES)
            if rule_ids
            else (AlertEvent.rule_name.in_(DEMO_RULE_NAMES) | AlertEvent.hostname.in_(DEMO_ASSET_HOSTNAMES))
        )
        .delete(synchronize_session=False)
    )
    db.query(SystemLog).filter(SystemLog.message.like("%[DEMO-DATA]%")).delete(synchronize_session=False)
    db.query(AlertRule).filter(AlertRule.name.in_(DEMO_RULE_NAMES)).delete(synchronize_session=False)
    db.query(NotificationChannel).filter(NotificationChannel.name.in_(DEMO_CHANNEL_NAMES)).delete(
        synchronize_session=False
    )
    db.query(ServerAsset).filter(ServerAsset.hostname.in_(DEMO_ASSET_HOSTNAMES)).delete(synchronize_session=False)
    if include_infra:
        cluster_codes = {row[0] for row in DEMO_CLUSTERS}
        cluster_ids = _ids(db, InfraCluster, InfraCluster.code, cluster_codes)
        host_names = [row[0] for row in DEMO_HOSTS]
        host_ids = _ids(db, InfraHost, InfraHost.hostname, host_names)
        if host_ids:
            db.query(HostInspection).filter(HostInspection.host_id.in_(host_ids)).delete(synchronize_session=False)
        if cluster_ids:
            clusters = {c.id: c.code for c in db.query(InfraCluster).filter(InfraCluster.id.in_(cluster_ids)).all()}
            mw_keys = {(row[0], row[1], row[2], row[4], row[5]) for row in DEMO_MW_PARAMS}
            param_ids = [
                row.id
                for row in db.query(MiddlewareParam).filter(MiddlewareParam.cluster_id.in_(cluster_ids)).all()
                if (clusters.get(row.cluster_id), row.component, row.instance, row.param_key, row.param_value)
                in mw_keys
            ]
            if param_ids:
                db.query(MiddlewareParam).filter(MiddlewareParam.id.in_(param_ids)).delete(synchronize_session=False)
        db.query(NetworkPolicy).filter(NetworkPolicy.name.in_([row[1] for row in DEMO_POLICIES])).delete(
            synchronize_session=False
        )
        db.query(DrDrill).filter(
            DrDrill.name.in_({row["name"] for row in DEMO_DRILLS}) | DrDrill.code.in_(["DR-2026-001", "DR-2026-002"])
        ).delete(synchronize_session=False)
        db.query(InfraHost).filter(InfraHost.hostname.in_(host_names)).delete(synchronize_session=False)
        for cid in cluster_ids:
            remaining = (
                db.query(InfraHost).filter(InfraHost.cluster_id == cid).count()
                + db.query(MiddlewareParam).filter(MiddlewareParam.cluster_id == cid).count()
                + db.query(NetworkPolicy).filter(NetworkPolicy.cluster_id == cid).count()
                + db.query(DrDrill).filter(DrDrill.cluster_id == cid).count()
            )
            if remaining == 0:
                db.query(InfraCluster).filter(InfraCluster.id == cid).delete(synchronize_session=False)
    if include_obs:
        rule_codes = {row[0] for row in DEMO_RULES}
        obs_rule_ids = _ids(db, ObsAlertRule, ObsAlertRule.code, rule_codes)
        incident_ids = _ids(db, ObsIncident, ObsIncident.code, {"INC-DEMO-014"})
        wiki_ids = [
            row[0]
            for row in db.query(ObsWikiDoc.id)
            .filter(
                ObsWikiDoc.title.in_({row["title"] for row in DEMO_WIKI})
                | ObsWikiDoc.source_incident_id.in_(incident_ids)
                if incident_ids
                else ObsWikiDoc.title.in_({row["title"] for row in DEMO_WIKI})
            )
            .all()
        ]
        db.query(ObsIncidentTimeline).filter(ObsIncidentTimeline.incident_id.in_(incident_ids)).delete(
            synchronize_session=False
        ) if incident_ids else None
        db.query(ObsIncidentResponder).filter(ObsIncidentResponder.incident_id.in_(incident_ids)).delete(
            synchronize_session=False
        ) if incident_ids else None
        db.query(ObsIncident).filter(ObsIncident.code == "INC-DEMO-014").delete(synchronize_session=False)
        db.query(ObsWikiDoc).filter(ObsWikiDoc.id.in_(wiki_ids)).delete(synchronize_session=False) if wiki_ids else None
        db.query(ObsTraceSpan).filter(ObsTraceSpan.trace_id.in_(list(DEMO_TRACES))).delete(synchronize_session=False)
        demo_log_keys = {(row[0], row[2], row[3]) for row in DEMO_LOGS}
        for row in db.query(ObsLogEntry).all():
            if (row.service, row.message, row.trace_id) in demo_log_keys:
                db.delete(row)
        db.query(ObsRoutingRule).filter(ObsRoutingRule.name.in_([row[0] for row in DEMO_ROUTING])).delete(
            synchronize_session=False
        )
        if obs_rule_ids:
            db.query(ObsAlertRule).filter(ObsAlertRule.id.in_(obs_rule_ids)).delete(synchronize_session=False)
        db.query(ObsOncallShift).filter(ObsOncallShift.phone_masked.in_(DEMO_ONCALL_PHONES)).delete(
            synchronize_session=False
        )
    db.commit()
    return {"dry_run": False, "counts": counts, "total": sum(counts.values())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dry-run by default; purge only recognized demo fixtures with --yes")
    parser.add_argument("--yes", action="store_true", help="actually delete rows (default is dry-run)")
    parser.add_argument("--include-infra", action="store_true", help="also purge recognized infra_ops demo rows")
    parser.add_argument("--include-obs", action="store_true", help="also purge recognized obs_collab demo rows")
    args = parser.parse_args(argv)
    if not os.getenv("OPS_DATABASE_URL", "").strip():
        print("必须显式设置 OPS_DATABASE_URL（仅允许临时库或已备份的维护窗口目标库）", file=sys.stderr)
        return 2
    from backend.core.database import SessionLocal

    db = SessionLocal()
    try:
        result = purge_demo_data(db, include_infra=args.include_infra, include_obs=args.include_obs, execute=args.yes)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        print(f"demo purge failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
