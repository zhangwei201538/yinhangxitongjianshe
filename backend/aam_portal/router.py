"""OIDC/PKCE Provider endpoints and AAM Portal management APIs."""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.aam_portal.models import (
    AamAuditLog,
    AamAuthCode,
    AamOidcClient,
    AamPolicyConfig,
    AamRbacMatrix,
    AamSession,
    AamSigningKey,
)
from backend.aam_portal.service import (
    generate_rsa_signing_key,
    get_active_signing_key,
    record_aam_audit,
    seed_aam_defaults,
    sign_rs256_jwt,
    verify_client_credentials,
    verify_pkce_s256,
    verify_rs256_jwt,
)
from backend.aam_portal import sso
from backend.core.config import settings
from backend.core.database import get_db
from backend.core.security import (
    get_current_user,
    hash_password,
    login_ip_limiter,
    login_limiter,
    require_role,
)
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User

oidc_router = APIRouter(tags=["AAM OIDC Provider"])
aam_api_router = APIRouter(prefix="/api/v1/aam", tags=["AAM Portal Management"])


def _issuer_base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _ensure_seeded(db: Session) -> None:
    if db.query(AamPolicyConfig).first() is None:
        seed_aam_defaults(db)


# ---------------------------------------------------------------------------
# Standard OIDC Discovery / JWKS / Authorize / Token / UserInfo
# ---------------------------------------------------------------------------


@oidc_router.get("/.well-known/openid-configuration")
def openid_configuration(request: Request, db: Session = Depends(get_db)):
    _ensure_seeded(db)
    base = _issuer_base(request)
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "userinfo_endpoint": f"{base}/oauth/userinfo",
        "jwks_uri": f"{base}/.well-known/jwks.json",
        "response_types_supported": ["code"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "scopes_supported": ["openid", "profile", "email", "roles"],
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "code_challenge_methods_supported": ["S256"],
        "claims_supported": ["sub", "preferred_username", "name", "email", "groups", "role", "mfa_verified"],
    }


@oidc_router.get("/.well-known/jwks.json")
def jwks_endpoint(db: Session = Depends(get_db)):
    _ensure_seeded(db)
    get_active_signing_key(db)
    keys = (
        db.query(AamSigningKey)
        .filter(AamSigningKey.status.in_(["active", "retired"]))
        .order_by(AamSigningKey.id.desc())
        .all()
    )
    return {"keys": [k.public_jwk for k in keys if isinstance(k.public_jwk, dict)]}


def _issue_auth_code(
    db: Session,
    *,
    client: AamOidcClient,
    redirect_uri: str,
    username: str,
    display_name: str,
    email: str,
    role: str,
    scope: str,
    nonce: Optional[str],
    code_challenge: Optional[str],
    code_challenge_method: Optional[str],
    ip_address: str,
) -> str:
    code = f"aam_code_{secrets.token_urlsafe(24)}"
    subject = f"aam-{hashlib.sha256(username.encode('utf-8')).hexdigest()[:12]}"
    auth_code = AamAuthCode(
        code=code,
        client_id=client.client_id,
        redirect_uri=redirect_uri,
        subject=subject,
        username=username,
        display_name=display_name,
        email=email,
        role=role,
        groups=[f"bank-{role}"],
        scope=scope or "openid profile email",
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        consumed=False,
        expires_at=utc_now() + timedelta(minutes=5),
    )
    db.add(auth_code)
    record_aam_audit(
        db,
        event_type="OIDC_AUTHORIZE",
        actor=username,
        subject=subject,
        client_id=client.client_id,
        ip_address=ip_address,
        status="success",
        detail=f"签发一次性授权码（PKCE={code_challenge_method or 'none'}）",
    )
    db.commit()
    return code


def _load_client(db: Session, client_id: str, redirect_uri: str, *, code_challenge: Optional[str], code_challenge_method: Optional[str]):
    """Validate client / redirect_uri / PKCE; returns (client, require_pkce)."""
    client = (
        db.query(AamOidcClient)
        .filter(AamOidcClient.client_id == client_id, AamOidcClient.status == "active")
        .first()
    )
    if client is None:
        raise HTTPException(status_code=400, detail="invalid_client")
    if redirect_uri not in (client.redirect_uris or []):
        raise HTTPException(status_code=400, detail="invalid_redirect_uri")
    policy = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    require_pkce = bool(client.require_pkce or (policy and policy.pkce_s256_required))
    if require_pkce and (not code_challenge or code_challenge_method != "S256"):
        raise HTTPException(status_code=400, detail="pkce_s256_required")
    return client, require_pkce


def _code_redirect(redirect_uri: str, code: str, state: Optional[str]) -> RedirectResponse:
    qs = {"code": code}
    if state:
        qs["state"] = state
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(url=f"{redirect_uri}{sep}{urlencode(qs)}", status_code=302)


def _issue_code_for_user(
    db: Session,
    *,
    client: AamOidcClient,
    redirect_uri: str,
    user: User,
    scope: str,
    nonce: Optional[str],
    code_challenge: Optional[str],
    code_challenge_method: Optional[str],
    ip: str,
) -> str:
    return _issue_auth_code(
        db,
        client=client,
        redirect_uri=redirect_uri,
        username=user.username,
        display_name=user.full_name or user.username,
        email=user.email or f"{user.username}@bank.internal",
        role=user.role,
        scope=scope,
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        ip_address=ip,
    )


def _login_page_fields(**values: Optional[str]) -> Dict[str, Optional[str]]:
    return dict(values)


@oidc_router.get("/oauth/authorize")
def authorize_get(
    request: Request,
    response_type: str = Query(...),
    client_id: str = Query(...),
    redirect_uri: str = Query(...),
    scope: str = Query("openid profile email"),
    state: Optional[str] = Query(None),
    nonce: Optional[str] = Query(None),
    code_challenge: Optional[str] = Query(None),
    code_challenge_method: Optional[str] = Query(None),
    prompt: Optional[str] = Query(None),
    username: Optional[str] = Query(None),
    role: str = Query("operator"),
    auto_approve: bool = Query(False),
    db: Session = Depends(get_db),
):
    _ensure_seeded(db)
    if response_type != "code":
        raise HTTPException(status_code=400, detail="unsupported_response_type")
    client, require_pkce = _load_client(
        db, client_id, redirect_uri, code_challenge=code_challenge, code_challenge_method=code_challenge_method
    )
    ip = request.client.host if request.client else "127.0.0.1"

    # Smoke-script / test shortcut; disabled unless OPS_AAM_DEV_AUTO_APPROVE=true (never in production).
    if auto_approve and settings.AAM_DEV_AUTO_APPROVE:
        actor = (username or "chenyu.cs").strip()
        code = _issue_auth_code(
            db,
            client=client,
            redirect_uri=redirect_uri,
            username=actor,
            display_name=actor,
            email=f"{actor}@bank.internal",
            role=role,
            scope=scope,
            nonce=nonce,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            ip_address=ip,
        )
        return _code_redirect(redirect_uri, code, state)

    # Already signed in to AAM (`aam_sso` cookie): hand out a code without asking again.
    if (prompt or "").strip().lower() != "login":
        sso_user = sso.current_sso_user(db, request)
        if sso_user is not None:
            code = _issue_code_for_user(
                db,
                client=client,
                redirect_uri=redirect_uri,
                user=sso_user,
                scope=scope,
                nonce=nonce,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                ip=ip,
            )
            return _code_redirect(redirect_uri, code, state)

    if sso.wants_html(request):
        page = sso.render_login_page(
            _login_page_fields(
                client_id=client.client_id,
                redirect_uri=redirect_uri,
                response_type=response_type,
                scope=scope,
                state=state,
                nonce=nonce,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                prompt=prompt,
            ),
            client_name=client.client_name,
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    return {
        "status": "login_required",
        "client_id": client.client_id,
        "client_name": client.client_name,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "state": state,
        "pkce_required": require_pkce,
    }


@oidc_router.post("/oauth/authorize")
def authorize_post(
    request: Request,
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    username: str = Form(...),
    password: str = Form(""),
    response_type: str = Form("code"),
    scope: str = Form("openid profile email"),
    state: Optional[str] = Form(None),
    nonce: Optional[str] = Form(None),
    code_challenge: Optional[str] = Form(None),
    code_challenge_method: Optional[str] = Form(None),
    prompt: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    _ensure_seeded(db)
    try:
        client, _ = _load_client(
            db, client_id, redirect_uri, code_challenge=code_challenge, code_challenge_method=code_challenge_method
        )
    except HTTPException as exc:
        if exc.status_code == 400 and exc.detail in {"invalid_client", "invalid_redirect_uri"}:
            raise HTTPException(status_code=400, detail="invalid_client_or_redirect_uri") from exc
        raise

    ip = request.client.host if request.client else "127.0.0.1"
    actor = username.strip()
    limiter_key = f"{ip}|aam|{actor}"
    blocked = login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(ip)
    user = None if blocked else sso.authenticate_local_user(db, actor, password)
    if user is None:
        if not blocked:
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
        record_aam_audit(
            db,
            event_type="SSO_LOGIN_FAILED",
            actor=actor or "unknown",
            client_id=client.client_id,
            ip_address=ip,
            status="failed",
            detail="登录被锁定（失败次数过多）" if blocked else "用户名或密码验证失败",
        )
        db.commit()
        page = sso.render_login_page(
            _login_page_fields(
                client_id=client.client_id,
                redirect_uri=redirect_uri,
                response_type=response_type,
                scope=scope,
                state=state,
                nonce=nonce,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                prompt=prompt,
            ),
            client_name=client.client_name,
            error="登录失败次数过多，请稍后再试" if blocked else "用户名或密码错误",
            username=actor,
        )
        return HTMLResponse(page, status_code=401, headers={"Cache-Control": "no-store"})

    login_limiter.reset(limiter_key)
    cookie_value, max_age = sso.create_sso_session(db, user, request)
    record_aam_audit(
        db,
        event_type="SSO_LOGIN",
        actor=user.username,
        subject=f"aam-{hashlib.sha256(user.username.encode('utf-8')).hexdigest()[:12]}",
        client_id=client.client_id,
        ip_address=ip,
        status="success",
        detail=f"AAM 统一身份登录成功（role={user.role}）",
    )
    code = _issue_code_for_user(
        db,
        client=client,
        redirect_uri=redirect_uri,
        user=user,
        scope=scope,
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        ip=ip,
    )
    response = _code_redirect(redirect_uri, code, state)
    sso.set_sso_cookie(response, request, cookie_value, max_age)
    response.headers["Cache-Control"] = "no-store"
    return response


@oidc_router.get("/oauth/logout")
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


def _extract_basic_client(authorization: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if not authorization or not authorization.lower().startswith("basic "):
        return None, None
    raw = authorization.split(" ", 1)[1].strip()
    try:
        decoded = base64.b64decode(raw).decode("utf-8")
        cid, csec = decoded.split(":", 1)
        return cid, csec
    except Exception:
        return None, None


@oidc_router.post("/oauth/token")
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
    _ensure_seeded(db)
    if grant_type != "authorization_code":
        raise HTTPException(status_code=400, detail="unsupported_grant_type")

    basic_id, basic_secret = _extract_basic_client(authorization)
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
            event_type="OIDC_TOKEN_FAILED",
            actor=eff_client_id or "unknown",
            client_id=eff_client_id or "",
            ip_address=ip,
            status="failed",
            detail="客户端凭据校验失败",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="invalid_client_credentials")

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
    session_id = f"sess-{secrets.token_hex(8)}"
    ttl_minutes = max(5, int(client.token_ttl_minutes or 30))
    session_row = AamSession(
        session_id=session_id,
        subject=auth_code.subject,
        username=auth_code.username,
        display_name=auth_code.display_name,
        role=auth_code.role,
        client_id=client.client_id,
        ip_address=ip,
        user_agent=request.headers.get("user-agent", "OIDCClient")[:250],
        mfa_verified=True,
        status="active",
        created_at=utc_now(),
        expires_at=utc_now() + timedelta(minutes=ttl_minutes),
    )
    db.add(session_row)

    issuer = _issuer_base(request)
    claims = {
        "iss": issuer,
        "sub": auth_code.subject,
        "aud": client.client_id,
        "sid": session_id,
        "preferred_username": auth_code.username,
        "name": auth_code.display_name,
        "email": auth_code.email,
        "role": auth_code.role,
        "groups": auth_code.groups or [f"bank-{auth_code.role}"],
        "mfa_verified": True,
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


@oidc_router.get("/oauth/userinfo")
def userinfo_endpoint(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)):
    _ensure_seeded(db)
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing_bearer_token")
    token = authorization.split(" ", 1)[1].strip()
    claims = verify_rs256_jwt(db, token)
    if claims is None:
        raise HTTPException(status_code=401, detail="invalid_or_expired_token")

    sid = claims.get("sid")
    if sid:
        sess = db.query(AamSession).filter(AamSession.session_id == sid).first()
        if sess is not None and sess.status != "active":
            raise HTTPException(status_code=401, detail="session_revoked")

    return {
        "sub": claims.get("sub"),
        "preferred_username": claims.get("preferred_username"),
        "name": claims.get("name"),
        "email": claims.get("email"),
        "role": claims.get("role"),
        "groups": claims.get("groups", []),
        "mfa_verified": claims.get("mfa_verified", True),
    }


# ---------------------------------------------------------------------------
# AAM Management Portal APIs (/api/v1/aam/*)
# ---------------------------------------------------------------------------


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


class RbacMatrixItemIn(BaseModel):
    role_code: str
    role_name: str
    app_code: str = "global"
    permissions: List[str] = Field(default_factory=list)
    sod_conflicts: List[str] = Field(default_factory=list)
    description: str = ""


class RbacMatrixSaveIn(BaseModel):
    items: List[RbacMatrixItemIn]


class PolicyUpdateIn(BaseModel):
    mfa_required: bool = True
    mfa_methods: List[str] = Field(default_factory=lambda: ["totp", "usb_key"])
    pkce_s256_required: bool = True
    session_timeout_minutes: int = Field(30, ge=5, le=1440)
    idle_lock_minutes: int = Field(15, ge=1, le=240)
    max_concurrent_sessions: int = Field(3, ge=1, le=20)
    password_rotation_days: int = Field(90, ge=15, le=365)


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


@aam_api_router.get("/overview")
def aam_overview(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    active_clients = db.query(AamOidcClient).filter(AamOidcClient.status == "active").count()
    active_sessions = db.query(AamSession).filter(AamSession.status == "active").count()
    blocked_events = db.query(AamAuditLog).filter(AamAuditLog.status.in_(["blocked", "failed"])).count()
    active_key = get_active_signing_key(db)
    policy = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    recent_audits = db.query(AamAuditLog).order_by(AamAuditLog.id.desc()).limit(8).all()
    return {
        "kpis": {
            "active_clients": active_clients,
            "active_sessions": active_sessions,
            "blocked_events": blocked_events,
            "active_kid": active_key.kid,
            "mfa_required": bool(policy.mfa_required) if policy else True,
            "pkce_s256_required": bool(policy.pkce_s256_required) if policy else True,
        },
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


@aam_api_router.get("/clients")
def list_clients(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    rows = db.query(AamOidcClient).order_by(AamOidcClient.id.asc()).all()
    return {"items": [_serialize_client(r) for r in rows]}


@aam_api_router.post("/clients", status_code=status.HTTP_201_CREATED)
def create_client(
    body: OidcClientCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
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


@aam_api_router.put("/clients/{client_id}")
def update_client(
    client_id: str,
    body: OidcClientUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    row = db.query(AamOidcClient).filter(AamOidcClient.client_id == client_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="OIDC 客户端不存在")
    for field in ("client_name", "app_code", "redirect_uris", "scopes", "require_pkce", "token_ttl_minutes", "owner", "status"):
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


@aam_api_router.delete("/clients/{client_id}")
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


@aam_api_router.get("/rbac")
def get_rbac_matrix(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    rows = db.query(AamRbacMatrix).order_by(AamRbacMatrix.id.asc()).all()
    return {
        "items": [
            {
                "id": r.id,
                "role_code": r.role_code,
                "role_name": r.role_name,
                "app_code": r.app_code,
                "permissions": r.permissions or [],
                "sod_conflicts": r.sod_conflicts or [],
                "description": r.description,
                "updated_by": r.updated_by,
                "updated_at": utc_iso_z(r.updated_at),
            }
            for r in rows
        ]
    }


@aam_api_router.put("/rbac")
def save_rbac_matrix(
    body: RbacMatrixSaveIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    for item in body.items:
        row = (
            db.query(AamRbacMatrix)
            .filter(AamRbacMatrix.role_code == item.role_code, AamRbacMatrix.app_code == item.app_code)
            .first()
        )
        if row is None:
            row = AamRbacMatrix(
                role_code=item.role_code,
                role_name=item.role_name,
                app_code=item.app_code,
                permissions=item.permissions,
                sod_conflicts=item.sod_conflicts,
                description=item.description,
                updated_by=current_user.username,
            )
            db.add(row)
        else:
            row.role_name = item.role_name
            row.permissions = item.permissions
            row.sod_conflicts = item.sod_conflicts
            row.description = item.description
            row.updated_by = current_user.username
    record_aam_audit(
        db,
        event_type="RBAC_MATRIX_SAVED",
        actor=current_user.username,
        detail=f"保存 RBAC 角色权限矩阵（{len(body.items)} 条角色规则）",
    )
    db.commit()
    return get_rbac_matrix(db=db, _user=current_user)


@aam_api_router.get("/policies")
def get_policies(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    p = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    return {
        "mfa_required": p.mfa_required,
        "mfa_methods": p.mfa_methods or [],
        "pkce_s256_required": p.pkce_s256_required,
        "session_timeout_minutes": p.session_timeout_minutes,
        "idle_lock_minutes": p.idle_lock_minutes,
        "max_concurrent_sessions": p.max_concurrent_sessions,
        "password_rotation_days": p.password_rotation_days,
        "updated_by": p.updated_by,
        "updated_at": utc_iso_z(p.updated_at),
    }


@aam_api_router.put("/policies")
def update_policies(
    body: PolicyUpdateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    p = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    for field in (
        "mfa_required",
        "mfa_methods",
        "pkce_s256_required",
        "session_timeout_minutes",
        "idle_lock_minutes",
        "max_concurrent_sessions",
        "password_rotation_days",
    ):
        setattr(p, field, getattr(body, field))
    p.updated_by = current_user.username
    record_aam_audit(
        db,
        event_type="POLICY_UPDATED",
        actor=current_user.username,
        detail=f"更新 MFA 与会话策略（MFA={body.mfa_required}, 超时={body.session_timeout_minutes}m）",
    )
    db.commit()
    return get_policies(db=db, _user=current_user)


@aam_api_router.get("/keys")
def list_signing_keys(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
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


@aam_api_router.post("/keys/rotate")
def rotate_signing_key(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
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


@aam_api_router.get("/sessions")
def list_sessions(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    rows = db.query(AamSession).order_by(AamSession.id.desc()).limit(100).all()
    return {
        "items": [
            {
                "session_id": s.session_id,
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


@aam_api_router.post("/sessions/{session_id}/revoke")
def revoke_session(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    sess = db.query(AamSession).filter(AamSession.session_id == session_id).first()
    if sess is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    sess.status = "revoked"
    sess.revoked_at = utc_now()
    sess.revoked_by = current_user.username
    record_aam_audit(
        db,
        event_type="SESSION_FORCED_LOGOUT",
        actor=current_user.username,
        subject=sess.subject,
        client_id=sess.client_id,
        detail=f"强制下线会话 {session_id}（用户 {sess.username}）",
    )
    db.commit()
    return {"ok": True, "session_id": session_id, "status": "revoked"}


@aam_api_router.post("/tokens/test-issue")
def issue_test_token(
    request: Request,
    body: TestTokenIssueIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    session_id = f"test-sess-{secrets.token_hex(6)}"
    subject = f"aam-{hashlib.sha256(body.username.encode('utf-8')).hexdigest()[:12]}"
    sess = AamSession(
        session_id=session_id,
        subject=subject,
        username=body.username,
        display_name=body.username,
        role=body.role,
        client_id=body.client_id,
        ip_address=request.client.host if request.client else "127.0.0.1",
        user_agent="AAM-TestConsole/1.0",
        mfa_verified=True,
        status="active",
        created_at=utc_now(),
        expires_at=utc_now() + timedelta(minutes=body.ttl_minutes),
    )
    db.add(sess)
    token = sign_rs256_jwt(
        db,
        {
            "iss": _issuer_base(request),
            "sub": subject,
            "aud": body.client_id,
            "sid": session_id,
            "preferred_username": body.username,
            "name": body.username,
            "email": f"{body.username}@bank.internal",
            "role": body.role,
            "groups": [f"bank-{body.role}"],
            "mfa_verified": True,
        },
        ttl_seconds=body.ttl_minutes * 60,
    )
    record_aam_audit(
        db,
        event_type="TEST_TOKEN_ISSUED",
        actor=current_user.username,
        subject=subject,
        client_id=body.client_id,
        detail=f"签发测试令牌 sid={session_id} role={body.role}",
    )
    db.commit()
    return {"access_token": token, "session_id": session_id, "expires_in": body.ttl_minutes * 60}


@aam_api_router.post("/tokens/revoke")
def revoke_test_token(
    session_id: str = Query(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    return revoke_session(session_id=session_id, db=db, current_user=current_user)


@aam_api_router.get("/audit")
def list_aam_audit(
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    _ensure_seeded(db)
    q = db.query(AamAuditLog)
    if status_filter:
        q = q.filter(AamAuditLog.status == status_filter)
    rows = q.order_by(AamAuditLog.id.desc()).limit(limit).all()
    return {
        "items": [
            {
                "id": a.id,
                "event_type": a.event_type,
                "actor": a.actor,
                "subject": a.subject,
                "client_id": a.client_id,
                "ip_address": a.ip_address,
                "status": a.status,
                "detail": a.detail,
                "prev_hash": a.prev_hash,
                "entry_hash": a.entry_hash,
                "created_at": utc_iso_z(a.created_at),
            }
            for a in rows
        ]
    }
