"""Shared helpers for OIDC authorization, token, and SSO login endpoints."""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import timedelta
from typing import Dict, Optional
from urllib.parse import urlencode

from fastapi import HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from backend.aam_portal.models import AamAuthCode, AamOidcClient, AamPolicyConfig
from backend.aam_portal.service import record_aam_audit
from backend.core.time_utils import utc_now
from backend.models.models import User


def issue_auth_code(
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
    mfa_verified: bool = False,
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
        mfa_verified=mfa_verified,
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


def load_client(
    db: Session,
    client_id: str,
    redirect_uri: str,
    *,
    code_challenge: Optional[str],
    code_challenge_method: Optional[str],
) -> tuple[AamOidcClient, bool]:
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


def code_redirect(redirect_uri: str, code: str, state: Optional[str]) -> RedirectResponse:
    qs = {"code": code}
    if state:
        qs["state"] = state
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(url=f"{redirect_uri}{sep}{urlencode(qs)}", status_code=302)


def issue_code_for_user(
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
    mfa_verified: bool = False,
) -> str:
    return issue_auth_code(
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
        mfa_verified=mfa_verified,
    )


def login_page_fields(**values: Optional[str]) -> Dict[str, Optional[str]]:
    return dict(values)


def extract_basic_client(authorization: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if not authorization or not authorization.lower().startswith("basic "):
        return None, None
    raw = authorization.split(" ", 1)[1].strip()
    try:
        decoded = base64.b64decode(raw).decode("utf-8")
        cid, csec = decoded.split(":", 1)
        return cid, csec
    except Exception:
        return None, None
