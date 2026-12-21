"""OIDC discovery, JWKS, logout, token exchange, and userinfo endpoints."""
from __future__ import annotations

import secrets
import time
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from backend.aam_portal import sso
from backend.aam_portal.governance import get_user_identity_claims, map_legacy_to_triad_role
from backend.aam_portal.models import AamAuthCode, AamOidcClient, AamSession, AamSigningKey
from backend.aam_portal.routes.common import ensure_seeded, issuer_base
from backend.aam_portal.routes.oidc_helpers import extract_basic_client
from backend.aam_portal.service import (
    enforce_max_concurrent_sessions,
    get_active_signing_key,
    get_default_policy,
    is_session_idle_expired,
    record_aam_audit,
    sign_rs256_jwt,
    verify_client_credentials,
    verify_pkce_s256,
    verify_rs256_jwt,
)
from backend.core.database import get_db
from backend.core.state_store import get_state_store
from backend.core.time_utils import utc_now

router = APIRouter()

_REVOKED_JTI_PREFIX = "aam:revoked_jti:"


def _is_jti_revoked(jti: Optional[str]) -> bool:
    if not jti:
        return False
    return get_state_store().get(f"{_REVOKED_JTI_PREFIX}{jti}") is not None


def _revoke_jti(jti: Optional[str], exp: Optional[int]) -> None:
    if not jti:
        return
    ttl = max(60, int(exp) - int(time.time())) if exp else 3600
    get_state_store().set(f"{_REVOKED_JTI_PREFIX}{jti}", "1", ttl_seconds=ttl)


def _authenticate_oidc_client(
    db: Session,
    request: Request,
    *,
    authorization: Optional[str],
    client_id: Optional[str],
    client_secret: Optional[str],
    audit_event: str = "OIDC_TOKEN_FAILED",
) -> AamOidcClient:
    basic_id, basic_secret = extract_basic_client(authorization)
    eff_client_id = client_id or basic_id
    eff_secret = client_secret or basic_secret
    ip = request.client.host if request.client else "127.0.0.1"

    if not eff_client_id:
        raise HTTPException(status_code=401, detail="invalid_client")
    client = (
        db.query(AamOidcClient)
        .filter(AamOidcClient.client_id == eff_client_id, AamOidcClient.status == "active")
        .first()
    )
    if client is None or not verify_client_credentials(client, eff_secret):
        record_aam_audit(
            db,
            event_type=audit_event,
            actor=eff_client_id or "unknown",
            client_id=eff_client_id or "",
            ip_address=ip,
            status="failed",
            detail="客户端凭据校验失败",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="invalid_client_credentials")
    return client


@router.get("/.well-known/openid-configuration")
def openid_configuration(request: Request, db: Session = Depends(get_db)):
    ensure_seeded(db)
    base = issuer_base(request)
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "userinfo_endpoint": f"{base}/oauth/userinfo",
        "introspection_endpoint": f"{base}/oauth/introspect",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "end_session_endpoint": f"{base}/oauth/logout",
        "jwks_uri": f"{base}/.well-known/jwks.json",
        "response_types_supported": ["code"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "scopes_supported": ["openid", "profile", "email", "roles"],
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "introspection_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "revocation_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "code_challenge_methods_supported": ["S256"],
        "claims_supported": [
            "sub",
            "preferred_username",
            "name",
            "email",
            "groups",
            "role",
            "triad_role",
            "department",
            "business_line",
            "mfa_verified",
            "sid",
        ],
    }


@router.get("/.well-known/jwks.json")
def jwks_endpoint(db: Session = Depends(get_db)):
    ensure_seeded(db)
    get_active_signing_key(db)
    keys = (
        db.query(AamSigningKey)
        .filter(AamSigningKey.status.in_(["active", "retired"]))
        .order_by(AamSigningKey.id.desc())
        .all()
    )
    return {"keys": [k.public_jwk for k in keys if isinstance(k.public_jwk, dict)]}


@router.get("/oauth/logout")
def logout_endpoint(
    request: Request,
    post_logout_redirect_uri: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    ip = request.client.host if request.client else "127.0.0.1"
    sso.end_sso_session(db, request, actor_ip=ip)
    if sso.is_allowed_post_logout_redirect(post_logout_redirect_uri):
        target = post_logout_redirect_uri
    else:
        target = "/login"
    response = RedirectResponse(url=target, status_code=302)
    sso.clear_sso_cookie(response, request)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/oauth/token")
def token_endpoint(
    request: Request,
    grant_type: str = Form(...),
    code: Optional[str] = Form(None),
    redirect_uri: Optional[str] = Form(None),
    client_id: Optional[str] = Form(None),
    client_secret: Optional[str] = Form(None),
    code_verifier: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    ensure_seeded(db)
    if grant_type != "authorization_code":
        raise HTTPException(status_code=400, detail="unsupported_grant_type")

    ip = request.client.host if request.client else "127.0.0.1"
    client = _authenticate_oidc_client(
        db,
        request,
        authorization=authorization,
        client_id=client_id,
        client_secret=client_secret,
        audit_event="OIDC_TOKEN_FAILED",
    )

    if not code:
        raise HTTPException(status_code=400, detail="missing_code")
    auth_code = db.query(AamAuthCode).filter(AamAuthCode.code == code).first()
    if auth_code is None or auth_code.consumed or auth_code.client_id != client.client_id:
        raise HTTPException(status_code=400, detail="invalid_grant")
    if auth_code.expires_at < utc_now():
        raise HTTPException(status_code=400, detail="expired_code")
    if redirect_uri and auth_code.redirect_uri != redirect_uri:
        raise HTTPException(status_code=400, detail="redirect_uri_mismatch")

    if auth_code.code_challenge:
        if auth_code.code_challenge_method != "S256" or not verify_pkce_s256(
            code_verifier or "", auth_code.code_challenge
        ):
            record_aam_audit(
                db,
                event_type="OIDC_PKCE_FAILED",
                actor=auth_code.username,
                subject=auth_code.subject,
                client_id=client.client_id,
                ip_address=ip,
                status="blocked",
                detail="PKCE S256 code_verifier 校验失败",
            )
            db.commit()
            raise HTTPException(status_code=400, detail="invalid_pkce_verifier")

    auth_code.consumed = True
    enforce_max_concurrent_sessions(
        db,
        auth_code.username,
        client_id=client.client_id,
        actor=auth_code.username,
        ip_address=ip,
    )
    policy = get_default_policy(db)
    client_ttl = max(5, int(client.token_ttl_minutes or 30))
    policy_ttl = (
        max(5, int(policy.session_timeout_minutes))
        if policy and policy.session_timeout_minutes
        else client_ttl
    )
    ttl_minutes = min(client_ttl, policy_ttl)
    mfa_verified = bool(auth_code.mfa_verified)
    now = utc_now()
    session_id = f"sess-{secrets.token_hex(8)}"
    session_row = AamSession(
        session_id=session_id,
        subject=auth_code.subject,
        username=auth_code.username,
        display_name=auth_code.display_name,
        role=auth_code.role,
        client_id=client.client_id,
        ip_address=ip,
        user_agent=request.headers.get("user-agent", "OIDCClient")[:250],
        mfa_verified=mfa_verified,
        status="active",
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(minutes=ttl_minutes),
        seeded_demo=False,
    )
    db.add(session_row)

    issuer = issuer_base(request)
    identity_claims = get_user_identity_claims(db, auth_code.username, auth_code.role)
    claims = {
        "iss": issuer,
        "sub": auth_code.subject,
        "aud": client.client_id,
        "sid": session_id,
        "preferred_username": auth_code.username,
        "name": auth_code.display_name,
        "email": auth_code.email,
        "role": auth_code.role,
        "triad_role": identity_claims["triad_role"],
        "department": identity_claims["department"],
        "business_line": identity_claims["business_line"],
        "groups": auth_code.groups or [f"bank-{auth_code.role}"],
        "mfa_verified": mfa_verified,
    }
    if auth_code.nonce:
        claims["nonce"] = auth_code.nonce

    ttl_seconds = ttl_minutes * 60
    access_token = sign_rs256_jwt(db, claims, ttl_seconds=ttl_seconds)
    id_token = sign_rs256_jwt(db, claims, ttl_seconds=ttl_seconds)

    record_aam_audit(
        db,
        event_type="OIDC_TOKEN_ISSUED",
        actor=auth_code.username,
        subject=auth_code.subject,
        client_id=client.client_id,
        ip_address=ip,
        status="success",
        detail=f"签发 RS256 Access/ID Token (sid={session_id})",
    )
    db.commit()

    return {
        "access_token": access_token,
        "id_token": id_token,
        "token_type": "Bearer",
        "expires_in": ttl_seconds,
        "scope": auth_code.scope,
    }


@router.get("/oauth/userinfo")
def userinfo_endpoint(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)):
    ensure_seeded(db)
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing_bearer_token")
    token = authorization.split(" ", 1)[1].strip()
    claims = verify_rs256_jwt(db, token)
    if claims is None or _is_jti_revoked(claims.get("jti")):
        raise HTTPException(status_code=401, detail="invalid_or_expired_token")

    sid = claims.get("sid")
    if sid:
        sess = db.query(AamSession).filter(AamSession.session_id == sid).first()
        if sess is not None:
            if sess.status != "active":
                raise HTTPException(status_code=401, detail="session_revoked")
            policy = get_default_policy(db)
            now = utc_now()
            if is_session_idle_expired(sess, policy, now=now):
                sess.status = "revoked"
                sess.revoked_at = now
                sess.revoked_by = "policy:idle_lock"
                db.commit()
                raise HTTPException(status_code=401, detail="session_revoked")
            sess.last_seen_at = now
            db.commit()

    return {
        "sub": claims.get("sub"),
        "preferred_username": claims.get("preferred_username"),
        "name": claims.get("name"),
        "email": claims.get("email"),
        "role": claims.get("role"),
        "triad_role": claims.get("triad_role") or map_legacy_to_triad_role(claims.get("role")),
        "department": claims.get("department", ""),
        "business_line": claims.get("business_line", ""),
        "groups": claims.get("groups", []),
        "mfa_verified": bool(claims.get("mfa_verified", False)),
    }


@router.post("/oauth/introspect")
def introspect_endpoint(
    request: Request,
    token: str = Form(...),
    token_type_hint: Optional[str] = Form(None),
    client_id: Optional[str] = Form(None),
    client_secret: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """RFC 7662 token introspection returning non-sensitive active status and metadata."""
    ensure_seeded(db)
    _authenticate_oidc_client(
        db,
        request,
        authorization=authorization,
        client_id=client_id,
        client_secret=client_secret,
        audit_event="OIDC_INTROSPECT_FAILED",
    )
    _ = token_type_hint
    claims = verify_rs256_jwt(db, (token or "").strip())
    if claims is None or _is_jti_revoked(claims.get("jti")):
        return {"active": False}

    sid = claims.get("sid")
    if sid:
        sess = db.query(AamSession).filter(AamSession.session_id == sid).first()
        if sess is None or sess.status != "active":
            return {"active": False}
        policy = get_default_policy(db)
        now = utc_now()
        if sess.expires_at < now or is_session_idle_expired(sess, policy, now=now):
            return {"active": False}

    return {
        "active": True,
        "token_type": "Bearer",
        "iss": claims.get("iss"),
        "aud": claims.get("aud"),
        "client_id": claims.get("aud"),
        "sub": claims.get("sub"),
        "sid": sid,
        "jti": claims.get("jti"),
        "iat": claims.get("iat"),
        "exp": claims.get("exp"),
        "scope": claims.get("scope", "openid profile email"),
        "mfa_verified": bool(claims.get("mfa_verified", False)),
    }


@router.post("/oauth/revoke")
def revoke_endpoint(
    request: Request,
    token: str = Form(...),
    token_type_hint: Optional[str] = Form(None),
    client_id: Optional[str] = Form(None),
    client_secret: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """RFC 7009 idempotent token revocation backed by AamSession status and jti denylist."""
    ensure_seeded(db)
    client = _authenticate_oidc_client(
        db,
        request,
        authorization=authorization,
        client_id=client_id,
        client_secret=client_secret,
        audit_event="OIDC_REVOKE_FAILED",
    )
    _ = token_type_hint
    ip = request.client.host if request.client else "127.0.0.1"
    raw = (token or "").strip()
    claims = verify_rs256_jwt(db, raw)
    if claims is None:
        return {"ok": True}

    sid = claims.get("sid")
    jti = claims.get("jti")
    exp = claims.get("exp")
    if jti:
        _revoke_jti(jti, exp)

    if sid:
        sess = db.query(AamSession).filter(AamSession.session_id == sid).first()
        if sess is not None and sess.status == "active" and sess.client_id in {client.client_id, sso.SSO_CLIENT_ID}:
            sess.status = "revoked"
            sess.revoked_at = utc_now()
            sess.revoked_by = f"client:{client.client_id}"
            record_aam_audit(
                db,
                event_type="OIDC_TOKEN_REVOKED",
                actor=client.client_id,
                subject=sess.subject,
                client_id=client.client_id,
                ip_address=ip,
                status="success",
                detail=f"经 /oauth/revoke 吊销会话 sid={sid}",
            )
            db.commit()
    return {"ok": True}
