"""IGA, machine identity (service accounts), JML, recertification, and third-party governance."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.aam_portal.governance import (
    assign_triad_role,
    get_user_identity_claims,
    map_legacy_to_triad_role,
)
from backend.aam_portal.models import (
    AamJmlRequest,
    AamOidcClient,
    AamRecertCampaign,
    AamRecertItem,
    AamServiceAccount,
    AamThirdPartyAccess,
    AamThirdPartyOrg,
    AamUserProfile,
)
from backend.aam_portal.services.crypto_audit import (
    record_aam_audit,
    sign_rs256_jwt,
    verify_rs256_jwt,
)
from backend.aam_portal.services.mfa_sessions import revoke_user_aam_sessions
from backend.core.security import hash_password, verify_password
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User

VALID_JML_TYPES = {"joiner", "mover", "leaver"}
VALID_LEGACY_ROLES = {"viewer", "operator", "admin"}
VALID_RECERT_DECISIONS = {"keep", "revoke", "downgrade"}
VALID_ORG_TYPES = {"vendor", "outsourcing", "partner"}
VALID_OVERDUE_ACTIONS = {"flag_only", "revoke_on_overdue"}


def _secret_fingerprint(raw_secret: str) -> str:
    return f"sha256:{hashlib.sha256(raw_secret.encode('utf-8')).hexdigest()[:16]}"


def _normalize_str_list(values: Optional[List[str]]) -> List[str]:
    if not values:
        return []
    out: List[str] = []
    seen = set()
    for item in values:
        val = str(item or "").strip()
        if not val or val in seen:
            continue
        seen.add(val)
        out.append(val)
    return out


def _normalize_dt(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.replace(tzinfo=None)
    return value


def get_iga_provider_status() -> Dict[str, Any]:
    """Return honest provider integration status without faking external success."""
    return {
        "vault": {"status": "unconfigured", "note": "未接入外部 Vault provider，秘密仅保存指纹与哈希"},
        "ca": {"status": "unconfigured", "note": "未接入外部 CA 签发机构"},
        "hsm": {"status": "unconfigured", "note": "未接入硬件密码机 (HSM)，当前使用软件 RSA 密钥"},
        "hr_feed": {"status": "unconfigured", "note": "未接入 HR 人事主数据，入转离 (JML) 以人工申请驱动"},
        "secrets_versioning": {
            "status": "unconfigured",
            "note": "依赖跨线 secrets_center 版本化后端（候选版本/受控提升/观察期/吊销）",
        },
    }


def serialize_service_account(row: AamServiceAccount) -> Dict[str, Any]:
    """Never return plaintext or replayable secrets — only references, versions, and fingerprints."""
    return {
        "id": row.id,
        "service_account_id": row.service_account_id,
        "name": row.name,
        "description": row.description,
        "owner": row.owner,
        "audiences": list(row.audiences or []),
        "scopes": list(row.scopes or []),
        "token_ttl_minutes": row.token_ttl_minutes,
        "secret_fingerprint": row.secret_fingerprint,
        "secret_version": row.secret_version,
        "rotation_pending": bool(row.pending_secret_hash),
        "pending_secret_fingerprint": row.pending_secret_fingerprint,
        "pending_secret_version": row.pending_secret_version,
        "pending_created_at": utc_iso_z(row.pending_created_at) if row.pending_created_at else None,
        "revocation_epoch": row.revocation_epoch,
        "status": row.status,
        "last_used_at": utc_iso_z(row.last_used_at) if row.last_used_at else None,
        "expires_at": utc_iso_z(row.expires_at) if row.expires_at else None,
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
        "revoked_at": utc_iso_z(row.revoked_at) if row.revoked_at else None,
        "revoked_by": row.revoked_by,
    }


def create_service_account(
    db: Session,
    *,
    service_account_id: str,
    name: str,
    owner: str,
    audiences: List[str],
    scopes: List[str],
    token_ttl_minutes: int,
    actor: str,
    description: str = "",
    expires_at: Optional[datetime] = None,
    ip_address: str = "127.0.0.1",
) -> tuple[AamServiceAccount, str]:
    clean_id = service_account_id.strip()
    clean_owner = owner.strip()
    clean_auds = _normalize_str_list(audiences)
    clean_scopes = _normalize_str_list(scopes)
    if not clean_id:
        raise ValueError("service_account_id_required")
    if not clean_owner:
        raise ValueError("owner_required")
    if not clean_auds:
        raise ValueError("explicit_audiences_required")
    if any(aud == clean_id for aud in clean_auds):
        raise ValueError("audience_must_name_target_host")
    if db.query(AamServiceAccount).filter(AamServiceAccount.service_account_id == clean_id).first():
        raise ValueError("service_account_exists")
    ttl = max(1, min(60, int(token_ttl_minutes)))
    raw_secret = f"sa_{secrets.token_urlsafe(32)}"
    now = utc_now()
    row = AamServiceAccount(
        service_account_id=clean_id,
        name=name.strip() or clean_id,
        description=description.strip(),
        owner=clean_owner,
        audiences=clean_auds,
        scopes=clean_scopes,
        token_ttl_minutes=ttl,
        secret_hash=hash_password(raw_secret),
        secret_fingerprint=_secret_fingerprint(raw_secret),
        secret_version=1,
        revocation_epoch=1,
        status="active",
        expires_at=_normalize_dt(expires_at),
        created_by=actor,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    record_aam_audit(
        db,
        event_type="SERVICE_ACCOUNT_CREATED",
        actor=actor,
        subject=f"svc:{clean_id}",
        client_id=clean_id,
        ip_address=ip_address,
        status="success",
        detail=f"创建服务账号 {clean_id} (owner={clean_owner}, aud={','.join(clean_auds)}, ttl={ttl}m)",
    )
    db.commit()
    db.refresh(row)
    return row, raw_secret


def start_service_account_rotation(
    db: Session,
    *,
    service_account_id: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> tuple[AamServiceAccount, str]:
    """Stage a new secret without invalidating the active secret until confirmed."""
    row = db.query(AamServiceAccount).filter(AamServiceAccount.service_account_id == service_account_id).first()
    if row is None:
        raise LookupError("service_account_not_found")
    if row.status != "active":
        raise ValueError("service_account_not_active")
    raw_secret = f"sa_{secrets.token_urlsafe(32)}"
    next_version = int(row.secret_version or 1) + 1
    row.pending_secret_hash = hash_password(raw_secret)
    row.pending_secret_fingerprint = _secret_fingerprint(raw_secret)
    row.pending_secret_version = next_version
    row.pending_created_at = utc_now()
    record_aam_audit(
        db,
        event_type="SERVICE_ACCOUNT_ROTATION_STAGED",
        actor=actor,
        subject=f"svc:{row.service_account_id}",
        client_id=row.service_account_id,
        ip_address=ip_address,
        status="success",
        detail=f"生成候选轮换凭证 v{next_version} (旧凭证 v{row.secret_version} 保持有效)",
    )
    db.commit()
    db.refresh(row)
    return row, raw_secret


def confirm_service_account_rotation(
    db: Session,
    *,
    service_account_id: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamServiceAccount:
    """Promote pending secret to active and bump revocation_epoch so prior tokens fail closed."""
    row = db.query(AamServiceAccount).filter(AamServiceAccount.service_account_id == service_account_id).first()
    if row is None:
        raise LookupError("service_account_not_found")
    if row.status != "active":
        raise ValueError("service_account_not_active")
    if not row.pending_secret_hash or not row.pending_secret_version:
        raise ValueError("no_pending_rotation")
    old_version = row.secret_version
    row.secret_hash = row.pending_secret_hash
    row.secret_fingerprint = row.pending_secret_fingerprint or ""
    row.secret_version = row.pending_secret_version
    row.pending_secret_hash = None
    row.pending_secret_fingerprint = None
    row.pending_secret_version = None
    row.pending_created_at = None
    row.revocation_epoch = int(row.revocation_epoch or 1) + 1
    record_aam_audit(
        db,
        event_type="SERVICE_ACCOUNT_ROTATION_CONFIRMED",
        actor=actor,
        subject=f"svc:{row.service_account_id}",
        client_id=row.service_account_id,
        ip_address=ip_address,
        status="success",
        detail=f"确认轮换 v{old_version}->v{row.secret_version}，epoch={row.revocation_epoch}",
    )
    db.commit()
    db.refresh(row)
    return row


def cancel_service_account_rotation(
    db: Session,
    *,
    service_account_id: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamServiceAccount:
    row = db.query(AamServiceAccount).filter(AamServiceAccount.service_account_id == service_account_id).first()
    if row is None:
        raise LookupError("service_account_not_found")
    if not row.pending_secret_hash:
        raise ValueError("no_pending_rotation")
    cancelled_ver = row.pending_secret_version
    row.pending_secret_hash = None
    row.pending_secret_fingerprint = None
    row.pending_secret_version = None
    row.pending_created_at = None
    record_aam_audit(
        db,
        event_type="SERVICE_ACCOUNT_ROTATION_CANCELLED",
        actor=actor,
        subject=f"svc:{row.service_account_id}",
        client_id=row.service_account_id,
        ip_address=ip_address,
        status="success",
        detail=f"取消候选轮换凭证 v{cancelled_ver}",
    )
    db.commit()
    db.refresh(row)
    return row


def revoke_service_account(
    db: Session,
    *,
    service_account_id: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamServiceAccount:
    row = db.query(AamServiceAccount).filter(AamServiceAccount.service_account_id == service_account_id).first()
    if row is None:
        raise LookupError("service_account_not_found")
    row.status = "revoked"
    row.pending_secret_hash = None
    row.pending_secret_fingerprint = None
    row.pending_secret_version = None
    row.pending_created_at = None
    row.revocation_epoch = int(row.revocation_epoch or 1) + 1
    row.revoked_at = utc_now()
    row.revoked_by = actor
    record_aam_audit(
        db,
        event_type="SERVICE_ACCOUNT_REVOKED",
        actor=actor,
        subject=f"svc:{row.service_account_id}",
        client_id=row.service_account_id,
        ip_address=ip_address,
        status="success",
        detail=f"撤销服务账号 {row.service_account_id}，epoch={row.revocation_epoch}",
    )
    db.commit()
    db.refresh(row)
    return row


def issue_service_account_token(
    db: Session,
    *,
    service_account_id: str,
    client_secret: str,
    audience: str,
    scopes: Optional[List[str]],
    issuer: str,
    ip_address: str = "127.0.0.1",
) -> Dict[str, Any]:
    """Issue a short-lived RS256 machine token with explicit target-host audience."""
    row = db.query(AamServiceAccount).filter(AamServiceAccount.service_account_id == service_account_id).first()
    now = utc_now()
    if row is None or row.status != "active":
        raise PermissionError("invalid_or_revoked_service_account")
    if row.expires_at is not None and row.expires_at <= now:
        row.status = "revoked"
        row.revocation_epoch = int(row.revocation_epoch or 1) + 1
        row.revoked_at = now
        row.revoked_by = "policy:expired"
        db.commit()
        raise PermissionError("service_account_expired")

    matched_version: Optional[int] = None
    if verify_password(client_secret, row.secret_hash):
        matched_version = row.secret_version
    elif row.pending_secret_hash and verify_password(client_secret, row.pending_secret_hash):
        matched_version = row.pending_secret_version
    if matched_version is None:
        record_aam_audit(
            db,
            event_type="SERVICE_ACCOUNT_TOKEN_DENIED",
            actor=f"svc:{service_account_id}",
            subject=f"svc:{service_account_id}",
            client_id=service_account_id,
            ip_address=ip_address,
            status="blocked",
            detail="无效的服务账号凭证",
        )
        db.commit()
        raise PermissionError("invalid_service_account_secret")

    target_aud = (audience or "").strip()
    allowed_auds = list(row.audiences or [])
    if not target_aud or target_aud == service_account_id or target_aud not in allowed_auds:
        raise ValueError("audience_not_allowed")

    allowed_scopes = set(row.scopes or [])
    req_scopes = _normalize_str_list(scopes) if scopes else list(row.scopes or [])
    if not set(req_scopes).issubset(allowed_scopes):
        raise ValueError("scope_not_allowed")

    ttl_seconds = max(60, min(3600, int(row.token_ttl_minutes or 15) * 60))
    claims = {
        "iss": issuer,
        "sub": f"svc:{row.service_account_id}",
        "aud": target_aud,
        "token_use": "service_account",
        "owner": row.owner,
        "scope": " ".join(req_scopes),
        "sa_epoch": int(row.revocation_epoch or 1),
        "sv": int(matched_version),
    }
    token = sign_rs256_jwt(db, claims, ttl_seconds=ttl_seconds)
    row.last_used_at = now
    record_aam_audit(
        db,
        event_type="SERVICE_ACCOUNT_TOKEN_ISSUED",
        actor=f"svc:{row.service_account_id}",
        subject=f"svc:{row.service_account_id}",
        client_id=row.service_account_id,
        ip_address=ip_address,
        status="success",
        detail=f"签发机器令牌 aud={target_aud} sv={matched_version} epoch={row.revocation_epoch}",
    )
    db.commit()
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": ttl_seconds,
        "audience": target_aud,
        "scope": " ".join(req_scopes),
        "secret_version": matched_version,
        "revocation_epoch": row.revocation_epoch,
    }


def introspect_service_account_token(
    db: Session,
    *,
    token: str,
    expected_audience: Optional[str] = None,
    required_scope: Optional[str] = None,
) -> Dict[str, Any]:
    """Fail-closed introspection for machine tokens."""
    claims = verify_rs256_jwt(db, token)
    if not claims or claims.get("token_use") != "service_account":
        return {"active": False, "reason": "invalid_or_expired_token"}
    sub = str(claims.get("sub") or "")
    if not sub.startswith("svc:"):
        return {"active": False, "reason": "invalid_subject"}
    sa_id = sub[4:]
    row = db.query(AamServiceAccount).filter(AamServiceAccount.service_account_id == sa_id).first()
    if row is None or row.status != "active":
        return {"active": False, "reason": "service_account_revoked"}
    if row.expires_at is not None and row.expires_at <= utc_now():
        return {"active": False, "reason": "service_account_expired"}
    try:
        token_epoch = int(claims.get("sa_epoch"))
    except (TypeError, ValueError):
        return {"active": False, "reason": "missing_revocation_epoch"}
    if token_epoch != int(row.revocation_epoch or 1):
        return {"active": False, "reason": "revocation_epoch_mismatch"}
    aud = str(claims.get("aud") or "")
    if not aud or aud == sa_id or aud not in (row.audiences or []):
        return {"active": False, "reason": "audience_invalid"}
    if expected_audience and aud != expected_audience.strip():
        return {"active": False, "reason": "audience_mismatch"}
    token_scopes = set(str(claims.get("scope") or "").split())
    if required_scope and required_scope not in token_scopes:
        return {"active": False, "reason": "scope_insufficient"}
    return {
        "active": True,
        "sub": sub,
        "service_account_id": sa_id,
        "aud": aud,
        "scope": " ".join(sorted(token_scopes)),
        "sa_epoch": token_epoch,
        "exp": claims.get("exp"),
        "owner": row.owner,
    }


def update_client_audiences(
    db: Session,
    *,
    client_id: str,
    audiences: List[str],
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamOidcClient:
    client = db.query(AamOidcClient).filter(AamOidcClient.client_id == client_id).first()
    if client is None:
        raise LookupError("client_not_found")
    clean_auds = _normalize_str_list(audiences)
    client.audiences = clean_auds
    record_aam_audit(
        db,
        event_type="OIDC_CLIENT_AUDIENCES_UPDATED",
        actor=actor,
        subject=client_id,
        client_id=client_id,
        ip_address=ip_address,
        status="success",
        detail=f"更新客户端 {client_id} audiences={','.join(clean_auds) or '(default client_id)'}",
    )
    db.commit()
    db.refresh(client)
    return client


def serialize_jml(row: AamJmlRequest) -> Dict[str, Any]:
    return {
        "id": row.id,
        "request_id": row.request_id,
        "request_type": row.request_type,
        "target_username": row.target_username,
        "display_name": row.display_name,
        "email": row.email,
        "department": row.department,
        "business_line": row.business_line,
        "requested_role": row.requested_role,
        "requested_triad_role": row.requested_triad_role,
        "reason": row.reason,
        "source": row.source,
        "status": row.status,
        "requester": row.requester,
        "approver": row.approver,
        "approver_comment": row.approver_comment,
        "approved_at": utc_iso_z(row.approved_at) if row.approved_at else None,
        "applied_at": utc_iso_z(row.applied_at) if row.applied_at else None,
        "applied_by": row.applied_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def create_jml_request(
    db: Session,
    *,
    request_type: str,
    target_username: str,
    display_name: str,
    email: str,
    department: str,
    business_line: str,
    requested_role: str,
    requested_triad_role: str,
    reason: str,
    requester: str,
    ip_address: str = "127.0.0.1",
) -> AamJmlRequest:
    req_type = request_type.strip().lower()
    if req_type not in VALID_JML_TYPES:
        raise ValueError("invalid_jml_type")
    role = requested_role.strip().lower() or "viewer"
    if role not in VALID_LEGACY_ROLES:
        raise ValueError("invalid_role")
    username = target_username.strip()
    if not username:
        raise ValueError("target_username_required")
    req_id = f"jml-{secrets.token_hex(6)}"
    row = AamJmlRequest(
        request_id=req_id,
        request_type=req_type,
        target_username=username,
        display_name=display_name.strip() or username,
        email=email.strip() or f"{username}@bank.internal",
        department=department.strip(),
        business_line=business_line.strip(),
        requested_role=role,
        requested_triad_role=requested_triad_role.strip().lower() or map_legacy_to_triad_role(role),
        reason=reason.strip(),
        source="manual_request",
        status="pending",
        requester=requester,
    )
    db.add(row)
    record_aam_audit(
        db,
        event_type="JML_REQUEST_CREATED",
        actor=requester,
        subject=username,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"提交 {req_type} 申请 {req_id} -> {username}",
    )
    db.commit()
    db.refresh(row)
    return row


def decide_jml_request(
    db: Session,
    *,
    request_id: str,
    approve: bool,
    approver: str,
    comment: str = "",
    ip_address: str = "127.0.0.1",
) -> AamJmlRequest:
    row = db.query(AamJmlRequest).filter(AamJmlRequest.request_id == request_id).first()
    if row is None:
        raise LookupError("jml_request_not_found")
    if row.status != "pending":
        raise RuntimeError("jml_request_not_pending")
    if row.requester == approver:
        raise PermissionError("sod_self_approval_forbidden")
    row.status = "approved" if approve else "rejected"
    row.approver = approver
    row.approver_comment = comment.strip()
    row.approved_at = utc_now()
    record_aam_audit(
        db,
        event_type="JML_REQUEST_DECIDED",
        actor=approver,
        subject=row.target_username,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"审批 {row.request_id} -> {row.status}",
    )
    db.commit()
    db.refresh(row)
    return row


def apply_jml_request(
    db: Session,
    *,
    request_id: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamJmlRequest:
    """Apply an approved JML request directly against users / profiles / sessions (fail-closed)."""
    row = db.query(AamJmlRequest).filter(AamJmlRequest.request_id == request_id).first()
    if row is None:
        raise LookupError("jml_request_not_found")
    if row.status != "approved":
        raise RuntimeError("jml_request_not_approved")

    user = db.query(User).filter(User.username == row.target_username).first()
    if row.request_type == "joiner":
        if user is None:
            random_pw = f"Init!{secrets.token_urlsafe(18)}"
            user = User(
                username=row.target_username,
                password_hash=hash_password(random_pw),
                full_name=row.display_name or row.target_username,
                email=row.email or f"{row.target_username}@bank.internal",
                role=row.requested_role,
                is_active=True,
                token_version=1,
            )
            db.add(user)
            db.flush()
        else:
            user.is_active = True
            user.role = row.requested_role
            user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
        assign_triad_role(
            db,
            username=row.target_username,
            triad_role=row.requested_triad_role,
            department=row.department,
            business_line=row.business_line,
            assigned_by=actor,
        )
    elif row.request_type == "mover":
        if user is None:
            raise LookupError("target_user_not_found")
        user.role = row.requested_role
        user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
        assign_triad_role(
            db,
            username=row.target_username,
            triad_role=row.requested_triad_role,
            department=row.department,
            business_line=row.business_line,
            assigned_by=actor,
        )
        revoke_user_aam_sessions(db, row.target_username, reason="jml_mover", actor=actor, ip_address=ip_address)
    elif row.request_type == "leaver":
        if user is None:
            raise LookupError("target_user_not_found")
        user.is_active = False
        user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
        revoke_user_aam_sessions(db, row.target_username, reason="jml_leaver", actor=actor, ip_address=ip_address)

    row.status = "applied"
    row.applied_at = utc_now()
    row.applied_by = actor
    record_aam_audit(
        db,
        event_type="JML_REQUEST_APPLIED",
        actor=actor,
        subject=row.target_username,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"生效 {row.request_type} 申请 {row.request_id}",
    )
    db.commit()
    db.refresh(row)
    return row


def serialize_recert_campaign(db: Session, row: AamRecertCampaign) -> Dict[str, Any]:
    items = (
        db.query(AamRecertItem)
        .filter(AamRecertItem.campaign_id == row.campaign_id)
        .order_by(AamRecertItem.id.asc())
        .all()
    )
    return {
        "id": row.id,
        "campaign_id": row.campaign_id,
        "name": row.name,
        "scope": dict(row.scope or {}),
        "reviewer": row.reviewer,
        "due_at": utc_iso_z(row.due_at),
        "overdue_action": row.overdue_action,
        "status": row.status,
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
        "completed_at": utc_iso_z(row.completed_at) if row.completed_at else None,
        "items": [
            {
                "id": item.id,
                "username": item.username,
                "current_role": item.current_role,
                "current_triad_role": item.current_triad_role,
                "department": item.department,
                "decision": item.decision,
                "target_role": item.target_role,
                "comment": item.comment,
                "decided_by": item.decided_by,
                "decided_at": utc_iso_z(item.decided_at) if item.decided_at else None,
                "applied_at": utc_iso_z(item.applied_at) if item.applied_at else None,
            }
            for item in items
        ],
    }


def create_recert_campaign(
    db: Session,
    *,
    name: str,
    reviewer: str,
    due_at: datetime,
    overdue_action: str,
    scope: Dict[str, Any],
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamRecertCampaign:
    if overdue_action not in VALID_OVERDUE_ACTIONS:
        raise ValueError("invalid_overdue_action")
    campaign_id = f"recert-{secrets.token_hex(6)}"
    row = AamRecertCampaign(
        campaign_id=campaign_id,
        name=name.strip(),
        scope=dict(scope or {}),
        reviewer=reviewer.strip(),
        due_at=_normalize_dt(due_at) or (utc_now() + timedelta(days=14)),
        overdue_action=overdue_action,
        status="open",
        created_by=actor,
    )
    db.add(row)
    db.flush()

    roles_filter = set(_normalize_str_list(scope.get("roles") if isinstance(scope, dict) else None))
    dept_filter = set(_normalize_str_list(scope.get("departments") if isinstance(scope, dict) else None))
    users = db.query(User).filter(User.is_active.is_(True)).order_by(User.id.asc()).all()
    for u in users:
        if roles_filter and (u.role or "").lower() not in {r.lower() for r in roles_filter}:
            continue
        claims = get_user_identity_claims(db, u.username, u.role)
        if dept_filter and claims["department"] not in dept_filter:
            continue
        db.add(
            AamRecertItem(
                campaign_id=campaign_id,
                username=u.username,
                current_role=u.role,
                current_triad_role=claims["triad_role"],
                department=claims["department"],
                decision="pending",
            )
        )
    record_aam_audit(
        db,
        event_type="RECERT_CAMPAIGN_CREATED",
        actor=actor,
        subject=campaign_id,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"创建权限复核活动 {name} ({campaign_id}), reviewer={reviewer}",
    )
    db.commit()
    db.refresh(row)
    return row


def decide_recert_item(
    db: Session,
    *,
    campaign_id: str,
    item_id: int,
    decision: str,
    target_role: Optional[str],
    comment: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamRecertItem:
    dec = decision.strip().lower()
    if dec not in VALID_RECERT_DECISIONS:
        raise ValueError("invalid_recert_decision")
    if dec == "downgrade" and (not target_role or target_role.strip().lower() not in VALID_LEGACY_ROLES):
        raise ValueError("invalid_target_role")
    campaign = db.query(AamRecertCampaign).filter(AamRecertCampaign.campaign_id == campaign_id).first()
    if campaign is None:
        raise LookupError("campaign_not_found")
    if campaign.status not in {"open", "overdue"}:
        raise RuntimeError("campaign_closed")
    item = (
        db.query(AamRecertItem)
        .filter(AamRecertItem.campaign_id == campaign_id, AamRecertItem.id == item_id)
        .first()
    )
    if item is None:
        raise LookupError("recert_item_not_found")
    item.decision = dec
    item.target_role = target_role.strip().lower() if dec == "downgrade" and target_role else None
    item.comment = comment.strip()
    item.decided_by = actor
    item.decided_at = utc_now()
    record_aam_audit(
        db,
        event_type="RECERT_ITEM_DECIDED",
        actor=actor,
        subject=item.username,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"复核活动 {campaign_id} 决定 {item.username}={dec}",
    )
    db.commit()
    db.refresh(item)
    return item


def apply_recert_campaign(
    db: Session,
    *,
    campaign_id: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamRecertCampaign:
    campaign = db.query(AamRecertCampaign).filter(AamRecertCampaign.campaign_id == campaign_id).first()
    if campaign is None:
        raise LookupError("campaign_not_found")
    items = db.query(AamRecertItem).filter(AamRecertItem.campaign_id == campaign_id).all()
    now = utc_now()
    for item in items:
        if item.applied_at is not None or item.decision == "pending":
            continue
        user = db.query(User).filter(User.username == item.username).first()
        if user is not None:
            if item.decision == "revoke":
                user.is_active = False
                user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
                revoke_user_aam_sessions(db, user.username, reason="recert_revoke", actor=actor, ip_address=ip_address)
            elif item.decision == "downgrade" and item.target_role:
                user.role = item.target_role
                user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
                profile = db.query(AamUserProfile).filter(AamUserProfile.username == user.username).first()
                if profile is not None:
                    profile.triad_role = map_legacy_to_triad_role(item.target_role)
                revoke_user_aam_sessions(
                    db, user.username, reason="recert_downgrade", actor=actor, ip_address=ip_address
                )
        item.applied_at = now
    remaining = any(i.decision == "pending" for i in items)
    if not remaining:
        campaign.status = "completed"
        campaign.completed_at = now
    record_aam_audit(
        db,
        event_type="RECERT_CAMPAIGN_APPLIED",
        actor=actor,
        subject=campaign_id,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"应用权限复核活动 {campaign_id}，status={campaign.status}",
    )
    db.commit()
    db.refresh(campaign)
    return campaign


def sweep_overdue_recert_campaigns(
    db: Session,
    *,
    actor: str = "system",
    now: Optional[datetime] = None,
) -> List[str]:
    ref = now or utc_now()
    rows = db.query(AamRecertCampaign).filter(AamRecertCampaign.status == "open", AamRecertCampaign.due_at <= ref).all()
    affected: List[str] = []
    for campaign in rows:
        campaign.status = "overdue"
        affected.append(campaign.campaign_id)
        if campaign.overdue_action == "revoke_on_overdue":
            items = (
                db.query(AamRecertItem)
                .filter(AamRecertItem.campaign_id == campaign.campaign_id, AamRecertItem.decision == "pending")
                .all()
            )
            for item in items:
                item.decision = "revoke"
                item.comment = "逾期未复核自动撤权"
                item.decided_by = actor
                item.decided_at = ref
                user = db.query(User).filter(User.username == item.username).first()
                if user is not None:
                    user.is_active = False
                    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
                    revoke_user_aam_sessions(db, user.username, reason="recert_overdue_revoke", actor=actor)
                item.applied_at = ref
    if affected:
        db.commit()
    return affected


def serialize_third_party_org(row: AamThirdPartyOrg) -> Dict[str, Any]:
    return {
        "id": row.id,
        "org_code": row.org_code,
        "name": row.name,
        "org_type": row.org_type,
        "sponsor": row.sponsor,
        "contact_name": row.contact_name,
        "contact_email": row.contact_email,
        "status": row.status,
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def serialize_third_party_access(row: AamThirdPartyAccess) -> Dict[str, Any]:
    return {
        "id": row.id,
        "access_id": row.access_id,
        "org_code": row.org_code,
        "username": row.username,
        "full_name": row.full_name,
        "email": row.email,
        "contract_ref": row.contract_ref,
        "sponsor": row.sponsor,
        "owner": row.owner,
        "allowed_scopes": list(row.allowed_scopes or []),
        "valid_from": utc_iso_z(row.valid_from),
        "contract_expires_at": utc_iso_z(row.contract_expires_at),
        "status": row.status,
        "auto_revoked_at": utc_iso_z(row.auto_revoked_at) if row.auto_revoked_at else None,
        "revoked_by": row.revoked_by,
        "revoke_reason": row.revoke_reason,
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def create_third_party_org(
    db: Session,
    *,
    org_code: str,
    name: str,
    org_type: str,
    sponsor: str,
    contact_name: str,
    contact_email: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamThirdPartyOrg:
    code = org_code.strip()
    if not code or not sponsor.strip():
        raise ValueError("org_code_and_sponsor_required")
    if org_type not in VALID_ORG_TYPES:
        raise ValueError("invalid_org_type")
    if db.query(AamThirdPartyOrg).filter(AamThirdPartyOrg.org_code == code).first():
        raise ValueError("third_party_org_exists")
    row = AamThirdPartyOrg(
        org_code=code,
        name=name.strip() or code,
        org_type=org_type,
        sponsor=sponsor.strip(),
        contact_name=contact_name.strip(),
        contact_email=contact_email.strip(),
        status="active",
        created_by=actor,
    )
    db.add(row)
    record_aam_audit(
        db,
        event_type="THIRD_PARTY_ORG_CREATED",
        actor=actor,
        subject=code,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"登记第三方组织 {name} ({code}), sponsor={sponsor}",
    )
    db.commit()
    db.refresh(row)
    return row


def create_third_party_access(
    db: Session,
    *,
    org_code: str,
    username: str,
    full_name: str,
    email: str,
    contract_ref: str,
    sponsor: str,
    owner: str,
    allowed_scopes: List[str],
    valid_from: Optional[datetime],
    contract_expires_at: datetime,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> AamThirdPartyAccess:
    if not sponsor.strip() or not owner.strip():
        raise ValueError("sponsor_and_owner_required")
    if not db.query(AamThirdPartyOrg).filter(AamThirdPartyOrg.org_code == org_code.strip()).first():
        raise LookupError("third_party_org_not_found")
    exp = _normalize_dt(contract_expires_at)
    if exp is None:
        raise ValueError("contract_expiry_required")
    start = _normalize_dt(valid_from) or utc_now()
    if exp <= start:
        raise ValueError("contract_expiry_must_be_after_start")
    access_id = f"tp-{secrets.token_hex(6)}"
    row = AamThirdPartyAccess(
        access_id=access_id,
        org_code=org_code.strip(),
        username=username.strip(),
        full_name=full_name.strip() or username.strip(),
        email=email.strip(),
        contract_ref=contract_ref.strip(),
        sponsor=sponsor.strip(),
        owner=owner.strip(),
        allowed_scopes=_normalize_str_list(allowed_scopes),
        valid_from=start,
        contract_expires_at=exp,
        status="active",
        created_by=actor,
    )
    db.add(row)
    record_aam_audit(
        db,
        event_type="THIRD_PARTY_ACCESS_GRANTED",
        actor=actor,
        subject=username.strip(),
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"授权第三方账号 {username} ({org_code}), contract={contract_ref}, expires={utc_iso_z(exp)}",
    )
    db.commit()
    db.refresh(row)
    return row


def revoke_third_party_access(
    db: Session,
    *,
    access_id: str,
    reason: str,
    actor: str,
    ip_address: str = "127.0.0.1",
    expired: bool = False,
) -> AamThirdPartyAccess:
    row = db.query(AamThirdPartyAccess).filter(AamThirdPartyAccess.access_id == access_id).first()
    if row is None:
        raise LookupError("third_party_access_not_found")
    now = utc_now()
    row.status = "expired" if expired else "revoked"
    if expired:
        row.auto_revoked_at = now
    row.revoked_by = actor
    row.revoke_reason = reason.strip()
    user = db.query(User).filter(User.username == row.username).first()
    if user is not None:
        user.is_active = False
        user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    revoke_user_aam_sessions(
        db,
        row.username,
        reason="third_party_contract_expired" if expired else "third_party_revoked",
        actor=actor,
        ip_address=ip_address,
    )
    record_aam_audit(
        db,
        event_type="THIRD_PARTY_ACCESS_REVOKED",
        actor=actor,
        subject=row.username,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"{'合同到期自动撤权' if expired else '手动撤销'} {row.access_id} ({row.username})",
    )
    db.commit()
    db.refresh(row)
    return row


def sweep_expired_third_party_access(
    db: Session,
    *,
    actor: str = "policy:contract_expiry",
    now: Optional[datetime] = None,
) -> List[str]:
    """Expire active third-party grants whose contract window elapsed and revoke sessions immediately."""
    ref = now or utc_now()
    rows = (
        db.query(AamThirdPartyAccess)
        .filter(AamThirdPartyAccess.status == "active", AamThirdPartyAccess.contract_expires_at <= ref)
        .all()
    )
    revoked_ids: List[str] = []
    for row in rows:
        revoke_third_party_access(
            db,
            access_id=row.access_id,
            reason="合同到期自动撤权",
            actor=actor,
            expired=True,
        )
        revoked_ids.append(row.access_id)
    return revoked_ids
