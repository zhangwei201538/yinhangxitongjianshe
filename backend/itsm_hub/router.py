"""ITSM facade: shared GET mounts and the release-audit authoritative write mount."""
from __future__ import annotations

from backend.aam_portal.models import AamDualControlChallenge
from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator, role_at_least
from backend.core.time_utils import utc_iso_z, utc_now
from backend.itsm_hub.models import ChangeApproval, ChangeRequest, InboxReadReceipt, MajorIncidentReport
from backend.itsm_hub.mounts import authoritative_write_mount, readonly_mount
from backend.itsm_hub.routes import change_center, changes, inbox, incidents
from backend.itsm_hub.routes.change_center import (
    ApprovalStageIn,
    ApprovalStagesIn,
    EmergencyExemptionIn,
    ExecutionIn,
    PostReviewIn,
    StageDecisionIn,
    configure_approval_stages,
    create_change_post_review,
    create_emergency_exemption,
    decide_approval_stage,
    get_change_calendar,
    record_change_execution,
)
from backend.itsm_hub.routes.changes import (
    ChangeCreate,
    ChangeUpdate,
    DecisionIn,
    PvtIn,
    RollbackIn,
    _pending_approval_for,
    _validate_change_fields,
    approve_change,
    create_change,
    delete_change,
    execute_change,
    get_change,
    list_changes,
    reject_change,
    rollback_change,
    start_pvt,
    submit_change,
    update_change,
    verify_pvt,
)
from backend.itsm_hub.routes.common import (
    CHANGE_STATUSES,
    CHANGE_TYPES,
    INCIDENT_SEVERITIES,
    INCIDENT_STATUSES,
    TIER_ALIASES,
    TIER_LABELS,
    _as_naive_utc,
    _audit_failure,
    _client_ip,
    _commit_audit,
    _get_change,
    _get_incident,
    _is_frozen,
    _loads,
    _normalize_tier,
    _resolve_application,
    _serialize_approval,
    _serialize_change,
    _serialize_incident,
    _StrictRequest,
    _transition,
    logger,
)
from backend.itsm_hub.routes.inbox import (
    _dual_control_items,
    inbox_unread_count,
    mark_inbox_item_read,
    unified_inbox,
)
from backend.itsm_hub.routes.incidents import (
    ActionCloseIn,
    IncidentCreate,
    IncidentUpdate,
    _normalized_actions,
    close_incident_action,
    close_incident_report,
    create_incident_report,
    get_incident_report,
    list_incident_reports,
    update_incident_report,
)
from backend.models.bank_platform import Application, PermissionRequest
from backend.models.infra_ops import ChangeWindow
from backend.models.models import AlertEvent, User
from backend.models.obs_collab import ObsIncident
from backend.models.release_audit import ReleaseProductionApproval
from backend.release_audit.freeze import ChangeFreezeWindow
from backend.services.audit_service import record_audit
from backend.services.dual_control import DualControlError, verify_dual_control

_route_modules = (changes.router, incidents.router, inbox.router, change_center.router)
_mount_tags = ["ITSM 变更与重大故障"]

# Other hosts mount shared GETs plus personal inbox receipts; release-audit also mounts authoritative writes.
router = readonly_mount(_route_modules, prefix="/itsm", tags=_mount_tags)
authoritative_write_router = authoritative_write_mount(
    _route_modules, prefix="/itsm", tags=_mount_tags
)

__all__ = [
    "AamDualControlChallenge",
    "ActionCloseIn",
    "ApprovalStageIn", "ApprovalStagesIn",
    "AlertEvent",
    "Application",
    "CHANGE_STATUSES",
    "CHANGE_TYPES",
    "ChangeApproval",
    "ChangeCreate",
    "ChangeFreezeWindow",
    "ChangeRequest",
    "ChangeUpdate",
    "ChangeWindow",
    "DecisionIn",
    "DualControlError",
    "EmergencyExemptionIn",
    "ExecutionIn",
    "INCIDENT_SEVERITIES",
    "INCIDENT_STATUSES",
    "IncidentCreate",
    "IncidentUpdate",
    "InboxReadReceipt",
    "MajorIncidentReport",
    "ObsIncident",
    "PermissionRequest",
    "PostReviewIn",
    "PvtIn",
    "ReleaseProductionApproval",
    "RollbackIn",
    "StageDecisionIn",
    "TIER_ALIASES",
    "TIER_LABELS",
    "User",
    "_StrictRequest",
    "_as_naive_utc",
    "_audit_failure",
    "_client_ip",
    "_commit_audit",
    "_dual_control_items",
    "_get_change",
    "_get_incident",
    "_is_frozen",
    "_loads",
    "_normalize_tier",
    "_normalized_actions",
    "_pending_approval_for",
    "_resolve_application",
    "_serialize_approval",
    "_serialize_change",
    "_serialize_incident",
    "_transition",
    "_validate_change_fields",
    "approve_change",
    "authoritative_write_router",
    "configure_approval_stages",
    "close_incident_action",
    "close_incident_report",
    "create_change",
    "create_change_post_review",
    "create_emergency_exemption",
    "create_incident_report",
    "delete_change",
    "decide_approval_stage",
    "execute_change",
    "get_change",
    "get_change_calendar",
    "get_current_user",
    "get_db",
    "get_incident_report",
    "inbox_unread_count",
    "list_changes",
    "list_incident_reports",
    "logger",
    "mark_inbox_item_read",
    "record_audit",
    "record_change_execution",
    "reject_change",
    "require_admin",
    "require_operator",
    "role_at_least",
    "rollback_change",
    "router",
    "start_pvt",
    "submit_change",
    "unified_inbox",
    "update_change",
    "update_incident_report",
    "utc_iso_z",
    "utc_now",
    "verify_dual_control",
    "verify_pvt",
]
