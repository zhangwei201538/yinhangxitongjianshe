"""Unified production-change hard gate for SSH, batch execution and live pipelines.

The gate is intentionally fail-closed: production targets (or the global
``OPS_REQUIRE_CHANGE_TICKET`` switch) require an approved ITSM change inside its
planned window, a valid emergency exemption during a freeze, and a currently active
PAM JIT grant for every target asset. Every decision is written to the hash-chained audit log.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import ChangeRequest
from backend.models.infra_ops import ChangeWindow
from backend.models.models import ServerAsset
from backend.models.pam import PrivilegeGrant
from backend.release_audit.freeze import ChangeFreezeWindow
from backend.services.audit_service import record_audit
from backend.services.privilege_grants import check_active_grant, effective_grant

_PROD_TOKENS = {"prod", "production", "prd"}
_PROD_ZH = "生产"
_PROD_ZH_NEG_PREFIXES = frozenset({"非", "未", "不", "准", "预"})
_ASCII_TOKEN_RE = re.compile(r"[^a-z0-9]+")
_APPROVED_STATUSES = {"approved", "executing"}
_BYPASS_EXEMPTION_RE = ("TODO", "TBD", "N/A", "NONE", "PLACEHOLDER")


class ProdGateError(Exception):
    """A production change prerequisite was absent, expired or mismatched."""

    def __init__(self, code: str, message: str, *, http_status: int = 409, details: Optional[dict] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


@dataclass(frozen=True)
class ProdGateDecision:
    evaluated: bool
    change_no: Optional[str] = None
    grant_request_nos: tuple[str, ...] = ()
    freeze_exemption_no: Optional[str] = None
    reason: str = ""

    @property
    def required(self) -> bool:
        return self.evaluated


def prod_label_match(text: object) -> bool:
    """Match C1 prod labels without relying on bare substring checks."""
    if text is None:
        return False
    normalized = str(text).lower()
    if not normalized:
        return False
    if any(token in _PROD_TOKENS for token in _ASCII_TOKEN_RE.split(normalized)):
        return True
    start = 0
    while True:
        index = normalized.find(_PROD_ZH, start)
        if index < 0:
            return False
        if index == 0 or normalized[index - 1] not in _PROD_ZH_NEG_PREFIXES:
            return True
        start = index + len(_PROD_ZH)


_contains_prod = prod_label_match


def is_prod_asset(asset: ServerAsset) -> bool:
    """Infer target environment from explicit tags, group, region or description."""
    for column in (asset.group_name, asset.region, asset.hostname):
        if prod_label_match(column):
            return True
    raw_tags = asset.tags or ""
    try:
        parsed = json.loads(raw_tags) if isinstance(raw_tags, str) else raw_tags
    except (TypeError, ValueError):
        parsed = [raw_tags]
    if isinstance(parsed, dict):
        for key in ("env", "environment", "stage", "tier"):
            if _contains_prod(parsed.get(key)):
                return True
        return any(_contains_prod(item) for item in parsed.values())
    if isinstance(parsed, (list, tuple, set)):
        for item in parsed:
            if isinstance(item, dict):
                if any(_contains_prod(item.get(key)) for key in ("env", "environment", "stage", "tier")):
                    return True
            elif _contains_prod(item):
                return True
        return False
    return _contains_prod(parsed)


def _active_release_freeze(db: Session, application: str, now: datetime) -> Optional[ChangeFreezeWindow]:
    scope = ChangeFreezeWindow.application.is_(None) | (ChangeFreezeWindow.application == "")
    if application.strip():
        scope = scope | (ChangeFreezeWindow.application == application.strip())
    return (
        db.query(ChangeFreezeWindow)
        .filter(
            ChangeFreezeWindow.enabled == True,  # noqa: E712
            ChangeFreezeWindow.starts_at <= now,
            ChangeFreezeWindow.ends_at > now,
            scope,
        )
        .order_by(ChangeFreezeWindow.id.desc())
        .first()
    )


def _active_legacy_freeze(db: Session, now: datetime) -> Optional[ChangeWindow]:
    return (
        db.query(ChangeWindow)
        .filter(
            ChangeWindow.enabled == True,  # noqa: E712
            ChangeWindow.starts_at <= now,
            ChangeWindow.ends_at >= now,
        )
        .order_by(ChangeWindow.id.desc())
        .first()
    )


def _freeze_label(release_freeze: Optional[ChangeFreezeWindow], legacy_freeze: Optional[ChangeWindow]) -> str:
    if release_freeze is not None:
        return f"封网窗口 #{release_freeze.id}（{release_freeze.name}）"
    if legacy_freeze is not None:
        return f"基础设施冻结窗口 #{legacy_freeze.id}（{legacy_freeze.name}）"
    return ""


def _valid_exemption(value: Optional[str]) -> bool:
    clean = (value or "").strip()
    if len(clean) < 2:
        return False
    return not any(clean.upper().startswith(token) for token in _BYPASS_EXEMPTION_RE)


def _operation_family_match(granted: str, requested: str) -> bool:
    granted_norm = (granted or "").strip()
    requested_norm = (requested or "").strip()
    if not granted_norm or not requested_norm:
        return False
    if granted_norm in {"*", requested_norm}:
        return True
    if granted_norm.endswith(".*") and requested_norm.startswith(granted_norm[:-1]):
        return True
    # Existing grants use operation families (e.g. ssh.sudo vs ssh.connect). A valid
    # JIT grant for the same family and asset is accepted while auditing the exact action.
    def family(op: str) -> str:
        prefix = op.split(".", 1)[0]
        return "release" if prefix in {"pipeline", "deploy", "release"} else prefix

    granted_family = family(granted_norm)
    return granted_family == family(requested_norm)


def _active_grant_for_operation(
    db: Session,
    *,
    username: str,
    asset_id: int,
    operation: str,
    now: datetime,
) -> Optional[PrivilegeGrant]:
    canonical = check_active_grant(db, username=username, asset_id=asset_id, operation=operation)
    if canonical is not None:
        return canonical
    # check_active_grant also reaps expired rows and commits. Wide-format wildcard
    # grants are already handled there; here we only match a same-family operation.
    candidates = (
        db.query(PrivilegeGrant)
        .filter(
            PrivilegeGrant.applicant == username,
            PrivilegeGrant.status == "active",
            PrivilegeGrant.asset_id == asset_id,
        )
        .order_by(PrivilegeGrant.expires_at.asc())
        .all()
    )
    for grant in candidates:
        if effective_grant(grant, now) and _operation_family_match(grant.operation, operation):
            return grant
    return None


def _active_any_family_grant(db: Session, *, username: str, operation: str, now: datetime) -> Optional[PrivilegeGrant]:
    candidates = (
        db.query(PrivilegeGrant)
        .filter(PrivilegeGrant.applicant == username, PrivilegeGrant.status == "active")
        .order_by(PrivilegeGrant.expires_at.asc())
        .all()
    )
    for grant in candidates:
        if effective_grant(grant, now) and _operation_family_match(grant.operation, operation):
            return grant
    return None


def _deny(
    db: Session,
    *,
    username: str,
    client_ip: str,
    operation: str,
    target: str,
    exc: ProdGateError,
) -> None:
    try:
        record_audit(
            db,
            username=username,
            module="PROD_GATE",
            action="PROD_GATE_DENIED",
            target=f"{operation}:{target}"[:256],
            detail=f"code={exc.code} reason={exc.message}",
            client_ip=client_ip,
            status="failed",
            commit=True,
        )
    except Exception:
        db.rollback()
        raise
    raise exc


def evaluate_prod_gate(
    db: Session,
    *,
    username: str,
    operation: str,
    change_ticket: Optional[str] = None,
    asset_ids: Iterable[int] = (),
    application: str = "",
    target_label: str = "",
    client_ip: str = "127.0.0.1",
    force_required: Optional[bool] = None,
    require_any_grant: bool = False,
    now: Optional[datetime] = None,
) -> ProdGateDecision:
    """Evaluate and audit the production gate; returns an unevaluated decision for dev/test targets."""
    current = now or utc_now()
    ids = sorted({int(a) for a in asset_ids})
    assets = db.query(ServerAsset).filter(ServerAsset.id.in_(ids)).all() if ids else []
    prod_assets = [asset for asset in assets if is_prod_asset(asset)]
    required = (
        bool(force_required)
        if force_required is not None
        else bool(getattr(settings, "REQUIRE_CHANGE_TICKET", False)) or bool(prod_assets)
    )
    label = target_label or ",".join(asset.hostname for asset in assets) or application or "prod-target"
    if not required:
        return ProdGateDecision(evaluated=False, reason="non-production target and global hard gate disabled")

    ticket_no = (change_ticket or "").strip()
    if not ticket_no:
        _deny(
            db,
            username=username,
            client_ip=client_ip,
            operation=operation,
            target=label,
            exc=ProdGateError(
                "CHANGE_TICKET_REQUIRED",
                "生产变更硬门禁：必须提供已审批且在计划窗口内的 ITSM 变更单号（change_ticket）",
            ),
        )

    change = db.query(ChangeRequest).filter(ChangeRequest.change_no == ticket_no).first()
    if change is None and ticket_no.isdigit():
        change = db.get(ChangeRequest, int(ticket_no))
    if change is None:
        _deny(
            db,
            username=username,
            client_ip=client_ip,
            operation=operation,
            target=label,
            exc=ProdGateError("ITSM_CHANGE_NOT_FOUND", f"ITSM 变更单 {ticket_no} 不存在"),
        )
    assert change is not None
    if change.status not in _APPROVED_STATUSES:
        _deny(
            db,
            username=username,
            client_ip=client_ip,
            operation=operation,
            target=label,
            exc=ProdGateError(
                "ITSM_CHANGE_NOT_APPROVED",
                f"ITSM 变更单 {change.change_no} 当前状态为 {change.status}，必须已通过 CAB 审批且未关闭",
            ),
        )
    if change.planned_start is None or change.planned_end is None:
        _deny(
            db,
            username=username,
            client_ip=client_ip,
            operation=operation,
            target=label,
            exc=ProdGateError("ITSM_CHANGE_WINDOW_MISSING", f"ITSM 变更单 {change.change_no} 缺少计划实施窗口"),
        )
    if not (change.planned_start <= current <= change.planned_end):
        _deny(
            db,
            username=username,
            client_ip=client_ip,
            operation=operation,
            target=label,
            exc=ProdGateError(
                "ITSM_CHANGE_OUT_OF_WINDOW",
                f"当前时间不在 ITSM 变更单 {change.change_no} 的计划窗口内",
            ),
        )

    release_freeze = _active_release_freeze(db, application or change.application or "", current)
    legacy_freeze = _active_legacy_freeze(db, current)
    exemption_no: Optional[str] = None
    if release_freeze is not None or legacy_freeze is not None:
        exemption_no = (change.emergency_exemption_no or "").strip()
        if change.change_type != "emergency" or not _valid_exemption(exemption_no):
            _deny(
                db,
                username=username,
                client_ip=client_ip,
                operation=operation,
                target=label,
                exc=ProdGateError(
                    "CHANGE_FREEZE_EXEMPTION_REQUIRED",
                    f"{_freeze_label(release_freeze, legacy_freeze)} 生效中：仅紧急变更且带有效豁免批复号可通过",
                ),
            )

    grant_nos: list[str] = []
    for asset_id in ids:
        grant = _active_grant_for_operation(
            db,
            username=username,
            asset_id=asset_id,
            operation=operation,
            now=current,
        )
        if grant is None:
            _deny(
                db,
                username=username,
                client_ip=client_ip,
                operation=operation,
                target=label,
                exc=ProdGateError(
                    "PAM_JIT_GRANT_REQUIRED",
                    f"生产变更硬门禁：缺少资产 #{asset_id} 的有效 PAM JIT 临时授权（operation={operation}）",
                    details={"asset_id": asset_id, "operation": operation},
                ),
            )
        assert grant is not None
        grant_nos.append(grant.request_no)

    if require_any_grant and not ids:
        any_grant = _active_any_family_grant(db, username=username, operation=operation, now=current)
        if any_grant is None:
            _deny(
                db,
                username=username,
                client_ip=client_ip,
                operation=operation,
                target=label,
                exc=ProdGateError(
                    "PAM_JIT_GRANT_REQUIRED",
                    f"生产变更硬门禁：缺少有效的 PAM JIT 临时授权（operation={operation}）",
                    details={"operation": operation},
                ),
            )
        assert any_grant is not None
        grant_nos.append(any_grant.request_no)

    decision = ProdGateDecision(
        evaluated=True,
        change_no=change.change_no,
        grant_request_nos=tuple(grant_nos),
        freeze_exemption_no=exemption_no,
        reason="approved ITSM change, window, freeze exemption and PAM JIT grant verified",
    )
    try:
        record_audit(
            db,
            username=username,
            module="PROD_GATE",
            action="PROD_GATE_ALLOWED",
            target=f"{operation}:{label}"[:256],
            detail=(
                f"生产硬门禁放行 change={change.change_no} grants={','.join(grant_nos)} "
                f"exemption={exemption_no or '-'}"
            ),
            client_ip=client_ip,
            status="success",
            commit=True,
        )
    except Exception:
        db.rollback()
        raise
    return decision
