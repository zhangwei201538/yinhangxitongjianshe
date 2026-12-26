"""D-46 regression: SQLAlchemy 2.0 Mapped models keep tables, columns and defaults stable."""

from __future__ import annotations

import importlib
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session, configure_mappers
from sqlalchemy.pool import StaticPool

from backend.core.database import Base
from backend.core.time_utils import utc_now
from backend.dr_bcm.models import DrDrillExecution, DrRunbook, DrSystemTarget
from backend.itsm_hub.models import ChangeApproval, ChangeRequest, InboxReadReceipt, MajorIncidentReport
from backend.models.bank_platform import (
    AlertCollaboration,
    AppAnnouncement,
    Application,
    AppPermission,
    AppServer,
    AppVariable,
    CollaborationComment,
    ImagePromotion,
    ImageRecord,
    Notification,
    PaasIntegration,
    PermissionRequest,
    PipelineRun,
    PipelineStepRun,
    ReleaseBundle,
    SoftwareDownload,
    SoftwarePackage,
    VariableImportLog,
    VisualPipeline,
    WikiImage,
    WikiPage,
    WikiPageVersion,
)
from backend.models.infra_ops import (
    ChangeTicket,
    ChangeWindow,
    CmdbDependency,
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
    AuditChainHead,
    AuditLog,
    BatchJob,
    BatchJobResult,
    MetricSnapshot,
    NotificationChannel,
    OpsSeedLock,
    ServerAsset,
    SystemLog,
    User,
)
from backend.models.obs_collab import (
    ObsAlertEscalationEvent,
    ObsAlertEscalationPolicy,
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
from backend.models.pam import PrivilegeGrant
from backend.models.release_audit import (
    ReleaseAuditAsset,
    ReleaseAuditAssetHistory,
    ReleaseAuditKnowledge,
    ReleaseAuditPipeline,
    ReleaseAuditRun,
    ReleaseAuditSetting,
    ReleaseBatchDeployment,
    ReleaseDeploymentRun,
    ReleaseProductionApproval,
    ReleaseStandardPipeline,
)
from backend.obs_collab.handover import ShiftHandover, ShiftHandoverAuditEvent
from backend.qa_gate.models import QualityWaiver, UatSignoff
from backend.qa_gate.models import TestEnvReservation as EnvReservation
from backend.qa_gate.models import TestGateRecord as GateRecord
from backend.release_audit.freeze import ChangeFreezeWindow, freeze_window_to_dict
from backend.service_portal.models import (
    MaintenanceWindow,
    ServiceCatalogAuditEvent,
    ServiceCatalogProgressNode,
    ServiceCatalogRequest,
)

MODEL_MODULES = (
    "backend.service_portal.models",
    "backend.itsm_hub.models",
    "backend.qa_gate.models",
    "backend.models.infra_ops",
    "backend.models.obs_collab",
    "backend.models.models",
    "backend.models.release_audit",
    "backend.models.bank_platform",
    "backend.release_audit.freeze",
    "backend.obs_collab.handover",
    "backend.dr_bcm.models",
    "backend.models.pam",
    "backend.secrets_center.models",
)

# Physical schema snapshot for the 89 migrated tables. Historical Column(...) definitions and
# the Mapped[...] declarations must keep identical table names, column sets and column counts.
EXPECTED_TABLE_COLUMNS = {
    "portal_maintenance_windows": 18,
    "portal_service_request_audits": 14,
    "portal_service_progress_nodes": 14,
    "portal_service_catalog_requests": 22,
    "itsm_change_approvals": 12,
    "itsm_change_requests": 28,
    "itsm_change_executions": 8,
    "itsm_change_post_reviews": 9,
    "itsm_emergency_exemptions": 12,
    "itsm_inbox_read_receipts": 4,
    "itsm_major_incident_reports": 20,
    "qa_quality_waivers": 8,
    "qa_test_env_reservations": 14,
    "qa_test_gate_records": 19,
    "qa_uat_signoffs": 13,
    "change_tickets": 12,
    "change_windows": 9,
    "cmdb_dependencies": 13,
    "infra_dr_drills": 17,
    "infra_host_inspections": 10,
    "infra_clusters": 6,
    "infra_hosts": 23,
    "infra_middleware_params": 13,
    "infra_network_policies": 16,
    "obs_alert_escalation_events": 9,
    "obs_alert_escalation_policies": 12,
    "obs_alert_rules": 17,
    "obs_incidents": 16,
    "obs_incident_responders": 7,
    "obs_incident_timeline": 6,
    "obs_log_entries": 7,
    "obs_oncall_shifts": 12,
    "obs_routing_rules": 11,
    "obs_trace_spans": 10,
    "obs_wiki_docs": 10,
    "alert_events": 15,
    "alert_rules": 16,
    "audit_chain_head": 3,
    "audit_logs": 13,
    "batch_jobs": 15,
    "batch_job_results": 11,
    "metric_snapshots": 11,
    "notification_channels": 6,
    "alert_notification_outbox": 17,
    "ops_seed_lock": 3,
    "server_assets": 29,
    "system_logs": 8,
    "users": 11,
    "release_audit_env_assets": 10,
    "release_audit_env_history": 15,
    "release_audit_knowledge": 5,
    "release_audit_pipelines": 11,
    "release_audit_runs": 11,
    "release_audit_settings": 2,
    "release_batch_deployments": 18,
    "release_deployment_runs": 17,
    "release_production_approvals": 11,
    "release_standard_pipelines": 10,
    "alert_collaborations": 12,
    "app_announcements": 10,
    "app_permissions": 10,
    "app_servers": 6,
    "app_variables": 15,
    "applications": 28,
    "collaboration_comments": 6,
    "image_promotions": 12,
    "image_records": 11,
    "notifications": 8,
    "paas_integrations": 11,
    "permission_requests": 15,
    "pipeline_runs": 18,
    "pipeline_step_runs": 12,
    "release_bundles": 14,
    "software_downloads": 5,
    "software_packages": 16,
    "variable_import_logs": 13,
    "visual_pipelines": 10,
    "wiki_images": 9,
    "wiki_pages": 11,
    "wiki_page_versions": 9,
    "change_freeze_windows": 9,
    "obs_shift_handovers": 20,
    "obs_shift_handover_audits": 11,
    "dr_bcm_drill_executions": 37,
    "dr_bcm_runbooks": 11,
    "dr_bcm_targets": 21,
    "pam_privilege_grants": 21,
    "secrets_assets": 21,
    "secrets_access_events": 7,
}


def _mapped_classes():
    configure_mappers()
    for module_name in MODEL_MODULES:
        module = importlib.import_module(module_name)
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and issubclass(value, Base)
                and value is not Base
                and value.__module__ == module_name
            ):
                yield value


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_all_migrated_tables_and_columns_are_unchanged():
    """Every migrated model still owns the same physical table and column count."""
    actual = {}
    for cls in _mapped_classes():
        table = inspect(cls).local_table
        actual[table.name] = len(table.columns)
    assert actual == EXPECTED_TABLE_COLUMNS


def test_all_migrated_attributes_are_typed_with_mapped_annotations():
    """Columns/relationships use Mapped[...] and Optional tracks database nullability."""
    checked = 0
    for cls in _mapped_classes():
        checked += 1
        annotations = cls.__dict__.get("__annotations__", {})
        mapper = inspect(cls)
        column_attrs = {prop.key: prop for prop in mapper.column_attrs}
        relationship_keys = {rel.key for rel in mapper.relationships}
        assert set(annotations) == set(column_attrs) | relationship_keys, cls.__name__
        for key, annotation in annotations.items():
            assert isinstance(annotation, str)
            assert annotation.startswith("Mapped[") and annotation.endswith("]")
            assert "Column[" not in annotation and "relationship" not in annotation
            if key in column_attrs:
                column = column_attrs[key].columns[0]
                is_optional = annotation.startswith("Mapped[Optional[")
                assert is_optional == bool(column.nullable), f"{cls.__name__}.{key}={annotation}"
            else:
                assert annotation.startswith("Mapped[list["), f"{cls.__name__}.{key}={annotation}"
    assert checked == len(EXPECTED_TABLE_COLUMNS) == 89


def test_service_portal_defaults_and_progress_chain(db):
    now = datetime(2026, 12, 20, 10, 0, 0)
    window = MaintenanceWindow(code="MW-1", title="Patch window", starts_at=now, ends_at=now + timedelta(hours=2))
    db.add(window)
    db.flush()
    assert window.id is not None
    assert window.description == ""
    assert window.maintenance_type == "planned_downtime"
    assert window.affected_applications_json == "[]"
    assert window.affected_channels_json == "[]"
    assert window.impact_level == "medium"
    assert window.announcement == ""
    assert window.status == "scheduled"
    assert window.cancelled_at is None
    assert window.cancelled_by == "" and window.created_by == "" and window.updated_by == ""
    assert isinstance(window.created_at, datetime) and isinstance(window.updated_at, datetime)

    request = ServiceCatalogRequest(request_no="SR-1", request_type="environment", title="UAT env")
    db.add(request)
    db.flush()
    assert request.reason == "" and request.application_id is None
    assert request.application_code == "" and request.application_name == ""
    assert request.environment == "" and request.permission_name == ""
    assert request.planned_start is None and request.planned_end is None
    assert request.priority == "medium" and request.status == "pending"
    assert request.requester_user_id is None and request.requester_username == ""
    assert request.requester_role == ""
    assert request.audit_head_hash == "0" * 64 and request.audit_event_count == 0
    assert request.completed_at is None
    assert isinstance(request.created_at, datetime) and isinstance(request.updated_at, datetime)

    node = ServiceCatalogProgressNode(request_id=request.id, node_key="approve", sequence=1, name="Approval")
    db.add(node)
    db.flush()
    assert node.description == "" and node.status == "pending"
    assert node.actor_username == "" and node.actor_role == "" and node.comment == ""
    assert node.started_at is None and node.completed_at is None
    assert isinstance(node.created_at, datetime) and isinstance(node.updated_at, datetime)

    event = ServiceCatalogAuditEvent(
        request_id=request.id,
        seq=1,
        action="created",
        actor_username="alice",
        prev_hash="0" * 64,
        entry_hash="a" * 64,
    )
    db.add(event)
    db.flush()
    assert event.node_id is None and event.node_key == ""
    assert event.actor_role == "" and event.from_status == "" and event.to_status == ""
    assert event.detail == "" and isinstance(event.created_at, datetime)


def test_itsm_defaults_and_approval_relationship(db):
    change = ChangeRequest(change_no="CHG-1", title="Change one")
    db.add(change)
    db.flush()
    assert change.description == "" and change.change_type == "standard"
    assert change.application_id is None and change.application == "" and change.system_tier == "B"
    assert change.impact_scope == "" and change.rollback_plan == ""
    assert change.planned_start is None and change.planned_end is None and change.status == "draft"
    assert change.applicant == "" and change.cab_approvers_json == "[]"
    assert change.dual_approval_required is False and change.required_approvals == 1
    assert change.emergency_exemption_no == "" and change.emergency_exemption_note == ""
    assert change.pvt_result == "" and change.pvt_summary == ""
    assert change.pvt_verified_by is None and change.pvt_verified_at is None
    assert change.submitted_at is None and change.closed_at is None
    assert isinstance(change.created_at, datetime) and isinstance(change.updated_at, datetime)
    assert change.approvals == []

    approval = ChangeApproval(approver="alice", change=change)
    db.add(approval)
    db.flush()
    assert approval.level == 1 and approval.decision == "pending" and approval.comment == ""
    assert approval.approval_token is None and approval.aam_verified is False
    assert approval.decided_at is None and isinstance(approval.created_at, datetime)
    assert approval.change is change and change.approvals == [approval]

    incident = MajorIncidentReport(incident_no="INC-1", title="Major incident")
    db.add(incident)
    db.flush()
    assert incident.severity == "P1" and incident.application == ""
    assert incident.summary == "" and incident.impact_scope == ""
    assert incident.regulatory_report == "" and incident.root_cause == "" and incident.rca == ""
    assert incident.action_items_json == "[]" and incident.status == "open"
    assert incident.detected_at is None and incident.resolved_at is None
    assert incident.reported_at is None and incident.closed_at is None
    assert incident.created_by == "" and incident.closed_by is None
    assert isinstance(incident.created_at, datetime) and isinstance(incident.updated_at, datetime)

    receipt = InboxReadReceipt(username="alice", item_id="change:1")
    db.add(receipt)
    db.flush()
    assert isinstance(receipt.read_at, datetime)


def test_qa_gate_defaults_and_evidence_records(db):
    now = datetime(2026, 12, 20, 10, 0, 0)
    gate = GateRecord(application="core-app", version="1.2.3")
    db.add(gate)
    db.flush()
    assert gate.image_digest == "" and gate.test_plan == ""
    assert gate.automation_pass_rate == 0.0 and gate.coverage == 0.0
    assert gate.sast_status == "unconfigured" and gate.sast_summary_json == "{}"
    assert gate.sca_status == "unconfigured" and gate.sca_summary_json == "{}"
    assert gate.image_scan_status == "unconfigured" and gate.image_scan_summary_json == "{}"
    assert gate.sbom_attachment == "" and gate.sbom_digest == ""
    assert gate.signature_status == "unconfigured" and gate.created_by == ""
    assert isinstance(gate.created_at, datetime) and isinstance(gate.updated_at, datetime)

    waiver = QualityWaiver(gate_id=gate.id, reason="accepted risk", approved_by="risk-owner")
    db.add(waiver)
    db.flush()
    assert waiver.vulnerability_id == "" and waiver.expires_at is None
    assert waiver.revoked_at is None and isinstance(waiver.created_at, datetime)

    signoff = UatSignoff(
        application="core-app",
        version="1.2.3",
        business_owner="business",
        qa_owner="quality",
        conclusion="passed",
        signed_at=now,
        signature_hash="b" * 64,
    )
    db.add(signoff)
    db.flush()
    assert signoff.test_gate_id is None and signoff.image_digest == "" and signoff.opinion == ""
    assert signoff.created_by == "" and isinstance(signoff.created_at, datetime)

    reservation = EnvReservation(
        environment="sit",
        baseline_version="1.2.3",
        owner="tester",
        lock_token="lock-1",
        expires_at=now + timedelta(hours=1),
    )
    db.add(reservation)
    db.flush()
    assert reservation.application == "" and reservation.image_digest == ""
    assert reservation.purpose == "" and reservation.status == "active"
    assert isinstance(reservation.acquired_at, datetime) and reservation.released_at is None
    assert reservation.force_released is False and isinstance(reservation.created_at, datetime)


def test_infra_ops_defaults_and_relationships(db):
    now = datetime(2026, 12, 20, 10, 0, 0)
    cluster = InfraCluster(code="CL-1", name="Primary cluster")
    db.add(cluster)
    db.flush()
    assert cluster.description == "" and cluster.region == "张江 / 亦庄"
    assert isinstance(cluster.created_at, datetime) and cluster.hosts == []

    host = InfraHost(cluster=cluster, hostname="node-01", ip="10.0.0.1")
    db.add(host)
    db.flush()
    assert host.role == "应用节点" and host.port == 22 and host.ssh_user == "ops"
    assert host.conn_timeout == 10 and host.tofu_policy == "reject" and host.idc == "张江"
    assert host.env == "生产" and host.spec == "" and host.os_info == ""
    assert host.key_state == "trusted" and host.fingerprint == ""
    assert host.latency_ms is None and host.status == "online"
    assert host.cpu_usage is None and host.mem_usage is None and host.disk_usage is None
    assert host.last_inspected_at is None
    assert isinstance(host.created_at, datetime) and isinstance(host.updated_at, datetime)
    assert host.cluster is cluster and cluster.hosts == [host]

    inspection = HostInspection(host=host, cluster_id=cluster.id)
    db.add(inspection)
    db.flush()
    assert inspection.hostname == "" and inspection.status == "passed" and inspection.summary == ""
    assert inspection.metrics_json == "{}" and inspection.issues_json == "[]"
    assert inspection.inspected_by == "system" and isinstance(inspection.inspected_at, datetime)
    assert inspection.host is host and host.inspections == [inspection]

    drill = DrDrill(code="DR-1", cluster_id=cluster.id, name="Switchover drill")
    db.add(drill)
    db.flush()
    assert drill.mode == "switchover" and drill.status == "planned"
    assert drill.target_rpo_seconds == 0 and drill.target_rto_seconds == 300
    assert drill.actual_rpo_seconds is None and drill.actual_rto_seconds is None
    assert drill.steps_json == "[]" and drill.note == "" and drill.started_by == ""
    assert drill.started_at is None and drill.finished_at is None and drill.created_by == ""
    assert isinstance(drill.created_at, datetime)

    param = MiddlewareParam(cluster_id=cluster.id, component="Tomcat", param_key="maxThreads", param_value="200")
    db.add(param)
    db.flush()
    assert param.instance == "" and param.env == "生产" and param.unit == ""
    assert param.risk_level == "medium" and param.description == "" and param.updated_by == ""
    assert isinstance(param.created_at, datetime) and isinstance(param.updated_at, datetime)

    policy = NetworkPolicy(cluster_id=cluster.id, name="allow-app")
    db.add(policy)
    db.flush()
    assert policy.kind == "network" and policy.source == "" and policy.destination == ""
    assert policy.port is None and policy.protocol == "TCP" and policy.action == "allow"
    assert policy.priority == 100 and policy.tls_mode == "" and policy.enabled is True
    assert policy.description == "" and policy.updated_by == ""
    assert isinstance(policy.created_at, datetime) and isinstance(policy.updated_at, datetime)

    change_window = ChangeWindow(name="Freeze", starts_at=now, ends_at=now + timedelta(hours=1))
    db.add(change_window)
    db.flush()
    assert change_window.reason == "" and change_window.scope == "all" and change_window.enabled is True
    assert change_window.created_by == "" and isinstance(change_window.created_at, datetime)

    ticket = ChangeTicket(
        ticket_no="CR-1", title="Approved change", valid_from=now, valid_until=now + timedelta(hours=1)
    )
    db.add(ticket)
    db.flush()
    assert ticket.scope == "all" and ticket.status == "approved" and ticket.note == ""
    assert ticket.created_by == "" and ticket.revoked_by == "" and ticket.revoked_at is None
    assert isinstance(ticket.created_at, datetime)

    edge = CmdbDependency(source_type="application", source_id="APP-1", target_type="host", target_id="H-1")
    db.add(edge)
    db.flush()
    assert edge.source_name == "" and edge.target_name == ""
    assert edge.relation_type == "depends_on" and edge.criticality == "medium"
    assert edge.description == "" and edge.created_by == ""
    assert isinstance(edge.created_at, datetime) and isinstance(edge.updated_at, datetime)


def test_observability_collab_defaults_and_relationships(db):
    rule = ObsAlertRule(code="CPU-HIGH", name="CPU high", metric="cpu_usage", threshold=90.0)
    db.add(rule)
    db.flush()
    assert rule.target == "GLOBAL" and rule.operator == ">" and rule.unit == ""
    assert rule.duration_seconds == 300 and rule.severity == "P2"
    assert rule.enabled is True and rule.state == "ok" and rule.channels_json == "[]"
    assert rule.last_fired_at is None and rule.created_by == ""
    assert isinstance(rule.created_at, datetime) and isinstance(rule.updated_at, datetime)

    routing = ObsRoutingRule(name="route-p1")
    db.add(routing)
    db.flush()
    assert routing.match_severity == "" and routing.match_target == "" and routing.channels_json == "[]"
    assert routing.dedup_window_seconds == 300 and routing.enabled is True
    assert routing.description == "" and routing.updated_by == ""
    assert isinstance(routing.created_at, datetime) and isinstance(routing.updated_at, datetime)

    span = ObsTraceSpan(trace_id="trace-1", span_id="span-1", service="api", operation="GET /health")
    db.add(span)
    db.flush()
    assert span.parent_span_id == "" and span.status == "ok" and span.duration_ms == 0.0
    assert isinstance(span.started_at, datetime) and span.attributes_json == "{}"

    log_entry = ObsLogEntry(service="api", message="started")
    db.add(log_entry)
    db.flush()
    assert isinstance(log_entry.ts, datetime) and log_entry.level == "INFO"
    assert log_entry.trace_id == "" and log_entry.host == ""

    shift = ObsOncallShift(shift_date="2026-12-20", primary_name="alice")
    db.add(shift)
    db.flush()
    assert shift.day_label == "" and shift.secondary_name == "" and shift.manager_name == ""
    assert shift.phone_masked == "" and shift.shift_range == "09:00 – 次日 09:00"
    assert shift.changed is False and shift.change_note == "" and shift.changed_by == ""
    assert isinstance(shift.updated_at, datetime)

    incident = ObsIncident(code="OBS-INC-1", title="API latency")
    db.add(incident)
    db.flush()
    assert incident.severity == "P2" and incident.status == "open" and incident.summary == ""
    assert incident.commander == "" and incident.owner == ""
    assert incident.impact_json == "[]" and incident.systems_json == "[]"
    assert incident.alert_rule_id is None and incident.created_by == ""
    assert isinstance(incident.created_at, datetime) and isinstance(incident.updated_at, datetime)
    assert incident.resolved_at is None and incident.promoted_wiki_id is None
    assert incident.timeline == [] and incident.responders == []

    timeline = ObsIncidentTimeline(incident=incident, text="Triage started")
    responder = ObsIncidentResponder(incident=incident, name="bob")
    db.add_all([timeline, responder])
    db.flush()
    assert timeline.kind == "human" and timeline.actor == "" and isinstance(timeline.created_at, datetime)
    assert timeline.incident is incident and incident.timeline == [timeline]
    assert responder.role == "处置成员" and responder.team == "" and responder.state == "pending"
    assert responder.acked_at is None and responder.incident is incident
    assert incident.responders == [responder]

    wiki = ObsWikiDoc(title="Runbook")
    db.add(wiki)
    db.flush()
    assert wiki.category == "runbook" and wiki.tags_json == "[]" and wiki.summary == ""
    assert wiki.content_md == "" and wiki.source_incident_id is None and wiki.created_by == ""
    assert isinstance(wiki.created_at, datetime) and isinstance(wiki.updated_at, datetime)

    policy = ObsAlertEscalationPolicy(name="critical-default")
    db.add(policy)
    db.flush()
    assert policy.severity == "critical" and policy.ack_timeout_seconds == 300
    assert policy.notify_secondary is True and policy.notify_manager is True
    assert policy.secondary_target == "" and policy.manager_target == ""
    assert policy.enabled is True and policy.created_by == ""
    assert isinstance(policy.created_at, datetime) and isinstance(policy.updated_at, datetime)

    event = ObsAlertEscalationEvent(
        source_type="alert", source_id=1, policy_id=policy.id, stage="secondary", notified_to="oncall"
    )
    db.add(event)
    db.flush()
    assert event.channel == "in_app" and event.detail == "" and isinstance(event.created_at, datetime)


def test_core_platform_models_defaults_and_relationships(db):
    user = User(username="mapped-user", password_hash="hash")
    db.add(user)
    db.flush()
    assert user.full_name == "" and user.role == "viewer" and user.email == ""
    assert user.is_active is True and user.aam_subject is None and user.token_version == 0
    assert isinstance(user.created_at, datetime) and user.last_login_at is None

    asset = ServerAsset(hostname="mapped-host", ip="10.1.1.1")
    db.add(asset)
    db.flush()
    assert asset.port == 22 and asset.ssh_user == "root" and asset.auth_type == "simulated"
    assert asset.ssh_host_key_fingerprint == "" and asset.group_name == "未分组"
    assert asset.region == "" and asset.os_info == "" and asset.cpu_cores == 0
    assert asset.memory_gb == 0.0 and asset.disk_gb == 0.0 and asset.tags == "[]"
    assert asset.status == "online" and asset.cpu_usage == 0.0 and asset.mem_usage == 0.0
    assert asset.disk_usage == 0.0 and asset.disk_io_mbps == 0.0
    assert asset.net_in_kbps == 0.0 and asset.net_out_kbps == 0.0 and asset.load_avg == 0.0
    assert asset.services_json == "{}" and asset.description == ""
    assert isinstance(asset.last_heartbeat, datetime) and isinstance(asset.created_at, datetime)
    assert isinstance(asset.updated_at, datetime)

    metric = MetricSnapshot(asset_id=asset.id, hostname=asset.hostname)
    db.add(metric)
    db.flush()
    assert metric.cpu_usage == 0.0 and metric.mem_usage == 0.0 and metric.disk_usage == 0.0
    assert metric.disk_io_mbps == 0.0 and metric.net_in_kbps == 0.0 and metric.net_out_kbps == 0.0
    assert metric.load_avg == 0.0 and isinstance(metric.recorded_at, datetime)

    system_log = SystemLog(message="hello")
    db.add(system_log)
    db.flush()
    assert system_log.asset_id is None and system_log.hostname == "control-plane-01"
    assert system_log.service == "systemd" and system_log.level == "INFO"
    assert system_log.source == "/var/log/syslog" and isinstance(system_log.created_at, datetime)

    channel = NotificationChannel(name="webhook-main", channel_type="webhook")
    db.add(channel)
    db.flush()
    assert channel.enabled is True and isinstance(channel.created_at, datetime)

    rule = AlertRule(name="cpu-default", metric="cpu_usage")
    db.add(rule)
    db.flush()
    assert rule.operator == ">=" and rule.threshold == 85.0 and rule.severity == "warning"
    assert rule.target_group == "ALL" and rule.silence_minutes == 0 and rule.silenced_until is None
    assert rule.denoise_window_seconds == 180 and rule.for_seconds == 0
    assert rule.notify_on_resolve is True and rule.enabled is True and rule.channel_ids == "[]"
    assert isinstance(rule.created_at, datetime) and isinstance(rule.updated_at, datetime)

    event = AlertEvent(rule_name="cpu-default", message="CPU high")
    db.add(event)
    db.flush()
    assert event.rule_id is None and event.asset_id is None and event.hostname is None
    assert event.severity == "warning" and event.metric == "cpu_usage"
    assert event.current_value == 0.0 and event.threshold == 85.0
    assert event.status == "firing" and event.dispatch_status == ""
    assert isinstance(event.fired_at, datetime)
    assert event.acknowledged_by is None and event.resolved_at is None

    job = BatchJob(name="uptime", command="uptime")
    db.add(job)
    db.flush()
    assert job.execution_type == "command" and job.target_asset_ids == "[]" and job.status == "pending"
    assert job.total_targets == 0 and job.success_count == 0 and job.failed_count == 0
    assert job.operator == "admin" and job.duration_ms == 0 and isinstance(job.created_at, datetime)
    assert job.finished_at is None and job.results == []
    result = BatchJobResult(job=job, hostname="mapped-host", ip="10.1.1.1")
    db.add(result)
    db.flush()
    assert result.asset_id is None and result.status == "success" and result.exit_code == 0
    assert result.stdout == "" and result.stderr == "" and result.duration_ms == 0
    assert isinstance(result.executed_at, datetime)
    assert result.job is job and job.results == [result]

    audit = AuditLog(action="login")
    db.add(audit)
    db.flush()
    assert audit.username == "system" and audit.module == "SYSTEM" and audit.target == ""
    assert audit.detail == "" and audit.client_ip == "127.0.0.1" and audit.status == "success"
    assert audit.correlation_id is None and audit.prev_hash is None and audit.entry_hash is None
    assert audit.app_id is None and isinstance(audit.created_at, datetime)

    head = AuditChainHead()
    db.add(head)
    db.flush()
    assert head.last_hash == "0" * 64 and head.last_id is None

    seed_lock = OpsSeedLock()
    db.add(seed_lock)
    db.flush()
    assert seed_lock.acquired_at is None and seed_lock.owner is None


def test_release_audit_defaults(db):
    asset = ReleaseAuditAsset(category="config", service_name="svc", item_key="TIMEOUT", item_value="30")
    db.add(asset)
    db.flush()
    assert asset.release_date == "" and asset.status == "healthy"
    assert isinstance(asset.updated_at, datetime)

    history = ReleaseAuditAssetHistory(
        asset_id=asset.id,
        new_category="config",
        new_service_name="svc",
        new_item_key="TIMEOUT",
        new_item_value="60",
        new_status="healthy",
    )
    db.add(history)
    db.flush()
    assert history.asset_id == asset.id and history.new_release_date == ""
    assert history.old_category is None and history.old_service_name is None
    assert history.old_release_date is None and history.old_item_key is None
    assert history.old_item_value is None and history.old_status is None
    assert isinstance(history.changed_at, datetime)

    pipeline = ReleaseAuditPipeline(
        commit_id="abc123", branch="main", author="dev", service_name="svc", commit_msg="feat: x"
    )
    db.add(pipeline)
    db.flush()
    assert pipeline.release_date == "" and pipeline.git_diff == ""
    assert pipeline.paas_status == "DEPLOYED_TEST_SUCCESS" and pipeline.deploy_env == "test"
    assert isinstance(pipeline.created_at, datetime)

    knowledge = ReleaseAuditKnowledge(title="Checklist", category="release", content="steps")
    db.add(knowledge)
    db.flush()
    assert isinstance(knowledge.created_at, datetime)

    run = ReleaseAuditRun(
        service_name="svc",
        verdict="pass",
        summary="ok",
        diff_json="{}",
        trace_json="[]",
        report_md="# report",
    )
    db.add(run)
    db.flush()
    assert run.release_date == "" and run.pipeline_id is None and run.created_by == "system"
    assert isinstance(run.created_at, datetime)

    setting = ReleaseAuditSetting(key="feature", value="on")
    db.add(setting)
    db.flush()
    assert setting.value == "on"

    standard = ReleaseStandardPipeline(name="standard-prod", pipeline_type="production")
    db.add(standard)
    db.flush()
    assert standard.description == "" and standard.stages_json == "[]"
    assert standard.requires_approval is False and standard.enabled is True
    assert standard.created_by == "system"
    assert isinstance(standard.created_at, datetime) and isinstance(standard.updated_at, datetime)

    deployment = ReleaseDeploymentRun(pipeline_name=standard.name, pipeline_type="production", application="app")
    db.add(deployment)
    db.flush()
    assert deployment.pipeline_id is None and deployment.release_date == ""
    assert deployment.status == "running" and deployment.stages_json == "[]"
    assert deployment.logs_json == "[]" and deployment.requested_by == "system"
    assert deployment.approval_id is None and deployment.note == ""
    assert isinstance(deployment.started_at, datetime) and deployment.finished_at is None
    assert isinstance(deployment.created_at, datetime)

    approval = ReleaseProductionApproval(application="app", title="Release", document_content="doc")
    db.add(approval)
    db.flush()
    assert approval.release_date == "" and approval.status == "pending"
    assert approval.submitted_by == "system" and approval.reviewed_by is None
    assert approval.review_comment == "" and approval.reviewed_at is None
    assert isinstance(approval.created_at, datetime)

    batch = ReleaseBatchDeployment(application="app", environment="production")
    db.add(batch)
    db.flush()
    assert batch.release_date == "" and batch.hosts_json == "[]" and batch.results_json == "[]"
    assert batch.status == "running" and batch.total_hosts == 0 and batch.success_count == 0
    assert batch.failed_count == 0 and batch.requested_by == "system" and batch.approval_id is None
    assert batch.note == "" and isinstance(batch.started_at, datetime) and batch.finished_at is None
    assert isinstance(batch.created_at, datetime)


def test_freeze_window_defaults_and_activity_serializer(db):
    now = utc_now()
    window = ChangeFreezeWindow(
        name="Year-end freeze",
        starts_at=now - timedelta(minutes=1),
        ends_at=now + timedelta(hours=1),
    )
    db.add(window)
    db.flush()
    assert window.reason == "" and window.application is None and window.enabled is True
    assert window.created_by == "system" and isinstance(window.created_at, datetime)
    payload = freeze_window_to_dict(window)
    assert payload["name"] == "Year-end freeze" and payload["reason"] == ""
    assert payload["application"] is None and payload["enabled"] is True and payload["active"] is True
    assert payload["created_by"] == "system"


def test_handover_defaults(db):
    row = ShiftHandover(
        handover_no="HO-1",
        shift_date="2026-12-20",
        outgoing_operator="alice",
        incoming_operator="bob",
    )
    db.add(row)
    db.flush()
    assert row.outgoing_role == "" and row.incoming_role == "" and row.status == "pending_ack"
    assert row.notes == "" and row.summary_json == "{}"
    assert row.alerts_count == 0 and row.incidents_count == 0 and row.changes_count == 0
    assert row.ack_comment == "" and row.acknowledged_by == "" and row.acknowledged_at is None
    assert row.audit_head_hash == "0" * 64 and row.audit_event_count == 0
    assert isinstance(row.created_at, datetime) and isinstance(row.updated_at, datetime)

    event = ShiftHandoverAuditEvent(
        handover_id=row.id,
        seq=1,
        action="CREATE",
        actor_username="alice",
        prev_hash="0" * 64,
        entry_hash="c" * 64,
    )
    db.add(event)
    db.flush()
    assert event.actor_role == "" and event.detail == "" and event.snapshot_hash == ""
    assert isinstance(event.created_at, datetime)


def test_dr_bcm_and_pam_defaults(db):
    target = DrSystemTarget(code="DR-T1", application="core-app", rto_seconds=60.0, rpo_seconds=30.0)
    db.add(target)
    db.flush()
    assert target.application_name == "" and target.system_tier == "B" and target.owner == ""
    assert target.primary_datacenter == "" and target.standby_datacenter == ""
    assert target.primary_cluster == "" and target.standby_cluster == ""
    assert target.topology_json == "{}" and target.description == ""
    assert target.last_drill_status == "untested" and target.last_drill_passed is None
    assert target.last_drill_at is None and target.last_drill_id is None and target.created_by == ""
    assert isinstance(target.created_at, datetime) and isinstance(target.updated_at, datetime)

    runbook = DrRunbook(code="DR-R1", name="Switchover runbook", target_id=target.id)
    db.add(runbook)
    db.flush()
    assert runbook.mode == "switchover" and runbook.version == "1.0" and runbook.description == ""
    assert runbook.steps_json == "[]" and runbook.created_by == ""
    assert isinstance(runbook.created_at, datetime) and isinstance(runbook.updated_at, datetime)

    execution = DrDrillExecution(code="DR-E1", target_id=target.id)
    db.add(execution)
    db.flush()
    assert execution.name == "" and execution.runbook_id is None and execution.mode == "drill"
    assert execution.status == "planned" and execution.target_code_snapshot == ""
    assert execution.application_snapshot == "" and execution.application_name_snapshot == ""
    assert execution.system_tier_snapshot == ""
    assert execution.target_rto_seconds == 0.0 and execution.target_rpo_seconds == 0.0
    assert execution.actual_rto_seconds is None and execution.actual_rpo_seconds is None
    assert execution.rto_met is None and execution.rpo_met is None and execution.overall_passed is None
    assert execution.runbook_snapshot_json == "{}" and execution.step_logs_json == "[]"
    assert execution.fault_injections_json == "[]" and execution.check_results_json == "[]"
    assert execution.conclusion == "" and execution.conclusion_note == ""
    assert execution.archive_summary == "" and execution.archived is False
    assert execution.archived_at is None and execution.archived_by == ""
    assert execution.started_by == "" and execution.started_at is None
    assert execution.switched_at is None and execution.verifying_at is None
    assert execution.finished_at is None and execution.notes == "" and execution.created_by == ""
    assert isinstance(execution.created_at, datetime) and isinstance(execution.updated_at, datetime)

    grant = PrivilegeGrant(request_no="PAM-1", applicant="alice", asset_id=1, operation="restart", reason="incident")
    db.add(grant)
    db.flush()
    assert grant.asset_name == "" and grant.duration_minutes == 60 and grant.high_risk is True
    assert grant.status == "pending" and grant.approved_by is None and grant.approval_comment == ""
    assert grant.rejected_by is None and grant.approved_at is None and grant.starts_at is None
    assert grant.expires_at is None and grant.revoked_at is None and grant.revoked_by is None
    assert grant.revoke_reason == ""
    assert isinstance(grant.created_at, datetime) and isinstance(grant.updated_at, datetime)


def test_bank_platform_defaults_and_relationships(db):
    app = Application(code="APP-1", name="Core application")
    db.add(app)
    db.flush()
    assert app.department == "" and app.tier == "tier2"
    assert app.owner_user_id is None and app.owner_username == ""
    assert app.dev_owner_user_id is None and app.dev_owner_username == ""
    assert app.qa_owner_user_id is None and app.qa_owner_username == ""
    assert app.ops_owner_user_id is None and app.ops_owner_username == ""
    assert app.description == "" and app.dev_registry == "" and app.preprod_registry == ""
    assert app.prod_registry == "" and app.gitea_repo == "" and app.coolify_app_uuid == ""
    assert app.traefik_domain == "" and app.architecture_type == "mermaid"
    assert app.architecture_mermaid == "" and app.architecture_image_path == ""
    assert app.architecture_image_url == "" and app.status == "active" and app.created_by == ""
    assert isinstance(app.created_at, datetime) and isinstance(app.updated_at, datetime)
    assert app.server_bindings == [] and app.permissions == [] and app.pipeline_runs == []

    binding = AppServer(application=app, server_id=999, created_at=datetime(2026, 12, 20, 10, 0, 0))
    permission = AppPermission(application=app, user_id=42, role="dev")
    db.add_all([binding, permission])
    db.flush()
    assert binding.env == "prod" and binding.role_label == "" and binding.application is app
    assert app.server_bindings == [binding]
    assert permission.envs == "dev,preprod,prod" and permission.granted_by == ""
    assert permission.expires_at is None and permission.is_active is True
    assert isinstance(permission.created_at, datetime) and isinstance(permission.updated_at, datetime)
    assert permission.application is app and app.permissions == [permission]

    request = PermissionRequest(application=app, applicant_user_id=7, role="viewer")
    db.add(request)
    db.flush()
    assert request.applicant_username == "" and request.envs == "dev" and request.duration_days is None
    assert request.requested_expires_at is None and request.reason == "" and request.status == "pending"
    assert request.reviewer_user_id is None and request.reviewer_username == ""
    assert request.review_comment == "" and request.reviewed_at is None
    assert isinstance(request.created_at, datetime)

    announcement = AppAnnouncement(application=app, title="Maintenance")
    db.add(announcement)
    db.flush()
    assert announcement.content == "" and announcement.planned_update_time is None
    assert announcement.env == "prod" and announcement.severity == "info"
    assert announcement.is_pinned is False and announcement.created_by == ""
    assert isinstance(announcement.created_at, datetime)

    variable = AppVariable(application=app, scope_ref="dev", key="TIMEOUT", value_enc="ciphertext")
    db.add(variable)
    db.flush()
    assert variable.var_type == "paas" and variable.level == "common"
    assert variable.target_node_id is None and variable.paas_group == "" and variable.scope_type == "env"
    assert variable.is_secret is False and variable.description == "" and variable.updated_by == ""
    assert isinstance(variable.created_at, datetime) and isinstance(variable.updated_at, datetime)

    import_log = VariableImportLog(application=app)
    db.add(import_log)
    db.flush()
    assert import_log.scope_type == "env" and import_log.scope_ref == "" and import_log.filename == ""
    assert import_log.operator == "" and import_log.added_count == 0 and import_log.updated_count == 0
    assert import_log.skipped_count == 0 and import_log.error_count == 0
    assert import_log.change_reason == "" and import_log.summary_json == "{}"
    assert isinstance(import_log.created_at, datetime)

    image = ImageRecord(application=app, env="dev", image_name="nginx", image_tag="1.0", image_digest="sha256:abc")
    db.add(image)
    db.flush()
    assert image.registry_url == "" and image.git_commit == "" and image.source_image_id is None
    assert image.pushed_by == "" and isinstance(image.created_at, datetime)

    bundle = ReleaseBundle(application=app, version_ref="v1", image_digest="sha256:abc", bundle_sha256="b" * 64)
    db.add(bundle)
    db.flush()
    assert bundle.image_record_id is None and bundle.change_content_json == "{}"
    assert bundle.variable_manual_json == "{}" and bundle.artifact_media_json == "{}"
    assert bundle.qa_diff_report_json == "{}" and bundle.qa_signed_by == ""
    assert bundle.qa_signed_at is None and bundle.is_frozen is True
    assert isinstance(bundle.created_at, datetime)

    promotion = ImagePromotion(application=app, source_env="dev", target_env="prod", image_digest="sha256:abc")
    db.add(promotion)
    db.flush()
    assert promotion.source_image_id is None and promotion.target_image_id is None
    assert promotion.bundle_id is None and promotion.mode == "simulation"
    assert promotion.status == "success" and promotion.promoted_by == ""
    assert isinstance(promotion.created_at, datetime)

    pipeline = VisualPipeline(application=app, name="Deploy pipeline")
    db.add(pipeline)
    db.flush()
    assert pipeline.description == "" and pipeline.template_key == "" and pipeline.stages_json == "[]"
    assert pipeline.execution_mode == "simulation" and pipeline.created_by == ""
    assert isinstance(pipeline.created_at, datetime) and isinstance(pipeline.updated_at, datetime)
    assert pipeline.application is app and pipeline.runs == []
    run = PipelineRun(pipeline=pipeline, application=app, version_ref="v1")
    db.add(run)
    db.flush()
    assert run.change_summary == "" and run.change_doc == "" and run.status == "running"
    assert run.execution_mode == "simulation" and run.submitted_by is None
    assert run.qa_signed_by is None and run.ops_approved_by is None and run.dev_image_id is None
    assert run.preprod_image_id is None and run.prod_image_id is None and run.bundle_id is None
    assert run.announcement_id is None and isinstance(run.started_at, datetime)
    assert run.finished_at is None and pipeline.runs == [run]
    assert run.pipeline is pipeline and run.application is app
    step = PipelineStepRun(run=run, step_type="deploy", step_name="Deploy")
    db.add(step)
    db.flush()
    assert step.stage_index == 0 and step.step_index == 0 and step.status == "pending"
    assert step.logs == "" and step.output_json == "{}" and step.actor_user_id is None
    assert step.started_at is None and step.finished_at is None
    assert step.run is run and run.step_runs == [step]

    collab = AlertCollaboration(application=app, title="CPU saturation investigation")
    db.add(collab)
    db.flush()
    assert collab.alert_event_id is None and collab.severity == "warning" and collab.status == "open"
    assert collab.summary == "" and collab.assignee_user_id is None and collab.created_by == ""
    assert collab.promoted_wiki_id is None and isinstance(collab.created_at, datetime)
    assert isinstance(collab.updated_at, datetime) and collab.application is app
    assert app.collaborations == [collab]
    comment = CollaborationComment(collaboration=collab, content="Looking into it")
    db.add(comment)
    db.flush()
    assert comment.author_user_id is None and comment.mentions_json == "[]"
    assert isinstance(comment.created_at, datetime)
    assert comment.collaboration is collab and collab.comments == [comment]

    notification = Notification(user_id=42, title="Mention")
    db.add(notification)
    db.flush()
    assert notification.category == "mention" and notification.content == ""
    assert notification.link_path == "" and notification.is_read is False
    assert isinstance(notification.created_at, datetime)

    wiki = WikiPage(application=app, title="Home", slug="home")
    db.add(wiki)
    db.flush()
    assert wiki.parent_id is None and wiki.category == "overview" and wiki.content_md == ""
    assert wiki.version == 1 and wiki.updated_by == ""
    assert isinstance(wiki.created_at, datetime) and isinstance(wiki.updated_at, datetime)
    version = WikiPageVersion(page_id=wiki.id, app_id=app.id, version=1)
    db.add(version)
    db.flush()
    assert version.title == "" and version.content_md == "" and version.content_size == 0
    assert version.updated_by == "" and isinstance(version.created_at, datetime)
    image_meta = WikiImage(app_id=app.id, page_id=wiki.id, name="diagram.png")
    db.add(image_meta)
    db.flush()
    assert image_meta.original_name == "" and image_meta.content_type == ""
    assert image_meta.size == 0 and image_meta.uploaded_by == ""
    assert isinstance(image_meta.created_at, datetime)

    package = SoftwarePackage(name="jdk", version="17.0.12")
    db.add(package)
    db.flush()
    assert package.category == "runtime" and package.os_arch == "linux-x86_64"
    assert package.storage_mode == "upload" and package.file_path == ""
    assert package.external_url == "" and package.file_size == 0 and package.sha256 == ""
    assert package.is_baseline is False and package.status == "active"
    assert package.release_notes == "" and package.uploaded_by == "" and package.downloads == []
    assert isinstance(package.created_at, datetime) and isinstance(package.updated_at, datetime)
    download = SoftwareDownload(package=package, client_ip="127.0.0.1")
    db.add(download)
    db.flush()
    assert download.user_id is None and download.client_ip == "127.0.0.1"
    assert isinstance(download.downloaded_at, datetime)
    assert download.package is package and package.downloads == [download]

    integration = PaasIntegration()
    db.add(integration)
    db.flush()
    assert integration.gitea_url == "" and integration.coolify_url == ""
    assert integration.traefik_api_url == "" and integration.enabled is True
    assert integration.last_check_status == "" and integration.last_check_at is None
    assert integration.updated_by == "" and isinstance(integration.updated_at, datetime)
