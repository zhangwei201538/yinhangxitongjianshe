"""AAM overview, OIDC clients, signing keys, active sessions, and test token endpoints."""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.aam_portal.models import (
    AamAuditLog,
    AamMfaCredential,
    AamOidcClient,
    AamPolicyConfig,
    AamSession,
    AamSigningKey,
)
from backend.aam_portal.routes.common import ensure_seeded, issuer_base
from backend.aam_portal.service import (
    generate_rsa_signing_key,
    get_active_signing_key,
    record_aam_audit,
    sign_rs256_jwt,
)
from backend.core.config import settings
from backend.core.database import get_db
from backend.core.security import get_current_user, hash_password, require_role
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User

router = APIRouter()


class OidcClientCreate(BaseModel):
    client_id: str = Field(..., min_length=3, max_length=96)
    client_name: str = Field(..., min_length=2, max_length=128)
    app_code: str = Field("", max_length=64)
    client_secret: Optional[str] = Field(None, min_length=8)
    redirect_uris: List[str] = Field(default_factory=list)
    scopes: str = "openid profile email roles"
    require_pkce: bool = True
    token_ttl_minutes: int = Field(30, ge=5, le=1440)
    owner: str = "安全运营部"


class OidcClientUpdate(BaseModel):
    client_name: Optional[str] = None
    app_code: Optional[str] = None
    redirect_uris: Optional[List[str]] = None
    scopes: Optional[str] = None
    require_pkce: Optional[bool] = None
    token_ttl_minutes: Optional[int] = Field(None, ge=5, le=1440)
    owner: Optional[str] = None
    status: Optional[str] = None
    rotate_secret: bool = False


class TestTokenIssueIn(BaseModel):
    client_id: str = "bank-dev-release-hub"
    username: str = "chenyu.cs"
    role: str = "operator"
    ttl_minutes: int = Field(15, ge=1, le=120)


def _serialize_client(c: AamOidcClient) -> Dict[str, Any]:
    return {
        "id": c.id,
        "client_id": c.client_id,
        "client_name": c.client_name,
        "app_code": c.app_code,
        "redirect_uris": c.redirect_uris or [],
        "grant_types": c.grant_types or [],
        "scopes": c.scopes,
        "require_pkce": c.require_pkce,
        "token_auth_method": c.token_auth_method,
        "token_ttl_minutes": c.token_ttl_minutes,
        "owner": c.owner,
        "status": c.status,
        "created_at": utc_iso_z(c.created_at),
        "updated_at": utc_iso_z(c.updated_at),
    }


@router.get("/overview")
def aam_overview(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    ensure_seeded(db)
    active_clients = db.query(AamOidcClient).filter(AamOidcClient.status == "active").count()
    active_sessions = db.query(AamSession).filter(AamSession.status == "active").count()
    blocked_events = db.query(AamAuditLog).filter(AamAuditLog.status.in_(["blocked", "failed"])).count()
    active_key = get_active_signing_key(db)
    policy = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    recent_audits = db.query(AamAuditLog).order_by(AamAuditLog.id.desc()).limit(8).all()

    seeded_sessions = db.query(AamSession).filter(AamSession.seeded_demo.is_(True)).count()
    live_sessions = db.query(AamSession).filter(AamSession.seeded_demo.is_(False)).count()
    seeded_audits = db.query(AamAuditLog).filter(AamAuditLog.seeded_demo.is_(True)).count()
    live_audits = db.query(AamAuditLog).filter(AamAuditLog.seeded_demo.is_(False)).count()
    demo_seeded = (seeded_sessions + seeded_audits) > 0
    has_live = (live_sessions + live_audits) > 0
    if demo_seeded and has_live:
        data_source = "mixed"
    elif demo_seeded:
        data_source = "seeded_demo"
    else:
        data_source = "live"

    total_users = db.query(User).count()
    mfa_enrolled_users = (
        db.query(AamMfaCredential).filter(AamMfaCredential.confirmed_at.isnot(None)).count()
    )
    mfa_unenrolled_users = max(0, total_users - mfa_enrolled_users)

    return {
        "kpis": {
            "active_clients": active_clients,
            "active_sessions": active_sessions,
            "blocked_events": blocked_events,
            "active_kid": active_key.kid,
            "mfa_required": bool(policy.mfa_required) if policy else True,
            "pkce_s256_required": bool(policy.pkce_s256_required) if policy else True,
        },
        "demo_seeded": demo_seeded,
        "data_source": data_source,
        "mfa_enrolled_users": mfa_enrolled_users,
        "mfa_unenrolled_users": mfa_unenrolled_users,
        "recent_audits": [
            {
                "id": a.id,
                "event_type": a.event_type,
                "actor": a.actor,
                "client_id": a.client_id,
                "status": a.status,
                "detail": a.detail,
                "created_at": utc_iso_z(a.created_at),
            }
            for a in recent_audits
        ],
    }


@router.get("/clients")
def list_clients(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    ensure_seeded(db)
    rows = db.query(AamOidcClient).order_by(AamOidcClient.id.asc()).all()
    return {"items": [_serialize_client(r) for r in rows]}


@router.post("/clients", status_code=status.HTTP_201_CREATED)
def create_client(
    body: OidcClientCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    ensure_seeded(db)
    if db.query(AamOidcClient).filter(AamOidcClient.client_id == body.client_id).first():
        raise HTTPException(status_code=409, detail="client_id 已存在")
    plain_secret = body.client_secret or secrets.token_urlsafe(24)
    row = AamOidcClient(
        client_id=body.client_id,
        client_name=body.client_name,
        app_code=body.app_code,
        client_secret_hash=hash_password(plain_secret),
        redirect_uris=body.redirect_uris,
        grant_types=["authorization_code", "refresh_token"],
        scopes=body.scopes,
        require_pkce=body.require_pkce,
        token_ttl_minutes=body.token_ttl_minutes,
        owner=body.owner,
        status="active",
    )
    db.add(row)
    record_aam_audit(
        db,
        event_type="OIDC_CLIENT_CREATED",
        actor=current_user.username,
        client_id=body.client_id,
        detail=f"注册 OIDC 客户端 {body.client_name}",
    )
    db.commit()
    db.refresh(row)
    data = _serialize_client(row)
    data["client_secret"] = plain_secret
    return data


@router.put("/clients/{client_id}")
def update_client(
    client_id: str,
    body: OidcClientUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    row = db.query(AamOidcClient).filter(AamOidcClient.client_id == client_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="OIDC 客户端不存在")
    editable_fields = (
        "client_name",
        "app_code",
        "redirect_uris",
        "scopes",
        "require_pkce",
        "token_ttl_minutes",
        "owner",
        "status",
    )
    for field in editable_fields:
        val = getattr(body, field)
        if val is not None:
            setattr(row, field, val)
    new_secret = None
    if body.rotate_secret:
        new_secret = secrets.token_urlsafe(24)
        row.client_secret_hash = hash_password(new_secret)
    record_aam_audit(
        db,
        event_type="OIDC_CLIENT_UPDATED",
        actor=current_user.username,
        client_id=client_id,
        detail=f"更新 OIDC 客户端配置（轮换密钥={body.rotate_secret}）",
    )
    db.commit()
    db.refresh(row)
    data = _serialize_client(row)
    if new_secret:
        data["client_secret"] = new_secret
    return data


@router.delete("/clients/{client_id}")
def delete_client(
    client_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    row = db.query(AamOidcClient).filter(AamOidcClient.client_id == client_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="OIDC 客户端不存在")
    db.delete(row)
    record_aam_audit(
        db,
        event_type="OIDC_CLIENT_DELETED",
        actor=current_user.username,
        client_id=client_id,
        detail=f"注销 OIDC 客户端 {client_id}",
    )
    db.commit()
    return {"ok": True}


@router.get("/keys")
def list_signing_keys(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    ensure_seeded(db)
    rows = db.query(AamSigningKey).order_by(AamSigningKey.id.desc()).all()
    return {
        "items": [
            {
                "id": k.id,
                "kid": k.kid,
                "algorithm": k.algorithm,
                "fingerprint_sha256": k.fingerprint_sha256,
                "public_jwk": k.public_jwk,
                "status": k.status,
                "created_at": utc_iso_z(k.created_at),
                "rotated_at": utc_iso_z(k.rotated_at),
                "expires_at": utc_iso_z(k.expires_at),
            }
            for k in rows
        ]
    }


@router.post("/keys/rotate")
def rotate_signing_key(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    ensure_seeded(db)
    new_key = generate_rsa_signing_key(db, mark_active=True)
    record_aam_audit(
        db,
        event_type="KEY_ROTATED",
        actor=current_user.username,
        detail=f"轮换 RS256 签名密钥：新 kid={new_key.kid}",
    )
    db.commit()
    return {
        "kid": new_key.kid,
        "algorithm": new_key.algorithm,
        "fingerprint_sha256": new_key.fingerprint_sha256,
        "status": new_key.status,
        "created_at": utc_iso_z(new_key.created_at),
    }


@router.get("/sessions")
def list_sessions(db: Session = Depends(get_db), _user: User = Depends(require_role("auditor"))):
    ensure_seeded(db)
    rows = db.query(AamSession).order_by(AamSession.id.desc()).limit(100).all()
    return {
        "items": [
            {
                "id": s.id,
                "session_ref": f"SESS-{s.id}",
                "subject": s.subject,
                "username": s.username,
                "display_name": s.display_name,
                "role": s.role,
                "client_id": s.client_id,
                "ip_address": s.ip_address,
                "user_agent": s.user_agent,
                "mfa_verified": s.mfa_verified,
                "status": s.status,
                "created_at": utc_iso_z(s.created_at),
                "expires_at": utc_iso_z(s.expires_at),
                "revoked_at": utc_iso_z(s.revoked_at),
                "revoked_by": s.revoked_by,
            }
            for s in rows
        ]
    }


@router.post("/sessions/{session_pk}/revoke")
def revoke_session(
    session_pk: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    sess = db.query(AamSession).filter(AamSession.id == session_pk).first()
    if sess is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    sess.status = "revoked"
    sess.revoked_at = utc_now()
    sess.revoked_by = current_user.username
    session_ref = f"SESS-{sess.id}"
    record_aam_audit(
        db,
        event_type="SESSION_FORCED_LOGOUT",
        actor=current_user.username,
        subject=sess.subject,
        client_id=sess.client_id,
        detail=f"强制下线会话 {session_ref}（用户 {sess.username}）",
    )
    db.commit()
    return {"ok": True, "id": sess.id, "session_ref": session_ref, "status": "revoked"}


@router.post("/tokens/test-issue")
def issue_test_token(
    request: Request,
    body: TestTokenIssueIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    # This endpoint exists for local console regression tests only.  It creates a
    # signed token without an interactive OIDC authorization or MFA challenge, so
    # exposing it in a production AAM instance would create an avoidable bypass.
    if settings.is_production():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="测试令牌接口未在生产环境启用")
    ensure_seeded(db)
    session_id = f"test-sess-{secrets.token_hex(6)}"
    subject = f"aam-{hashlib.sha256(body.username.encode('utf-8')).hexdigest()[:12]}"
    target_user = db.query(User).filter(User.username == body.username).first()
    sess = AamSession(
        session_id=session_id,
        subject=subject,
        username=body.username,
        display_name=body.username,
        role=body.role,
        client_id=body.client_id,
        ip_address=request.client.host if request.client else "127.0.0.1",
        user_agent="AAM-TestConsole/1.0",
        mfa_verified=False,
        user_token_version=int(getattr(target_user, "token_version", 0) or 0) if target_user else None,
        status="active",
        created_at=utc_now(),
        last_seen_at=utc_now(),
        expires_at=utc_now() + timedelta(minutes=body.ttl_minutes),
        seeded_demo=False,
    )
    db.add(sess)
    db.flush()
    session_ref = f"SESS-{sess.id}"
    token = sign_rs256_jwt(
        db,
        {
            "iss": issuer_base(request),
            "sub": subject,
            "aud": body.client_id,
            "sid": session_id,
            "preferred_username": body.username,
            "name": body.username,
            "email": f"{body.username}@bank.internal",
            "role": body.role,
            "groups": [f"bank-{body.role}"],
            "mfa_verified": False,
        },
        ttl_seconds=body.ttl_minutes * 60,
    )
    record_aam_audit(
        db,
        event_type="TEST_TOKEN_ISSUED",
        actor=current_user.username,
        subject=subject,
        client_id=body.client_id,
        detail=f"签发测试令牌 {session_ref} role={body.role}",
    )
    db.commit()
    return {"access_token": token, "id": sess.id, "session_ref": session_ref, "expires_in": body.ttl_minutes * 60}


@router.post("/tokens/revoke")
def revoke_test_token(
    session_pk: int = Query(..., alias="id"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    return revoke_session(session_pk=session_pk, db=db, current_user=current_user)
