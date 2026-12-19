"""Unit and integration tests for A-8 password lifecycle & forced rotation."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamOidcClient, AamPasswordPolicyState
from backend.aam_portal.service import (
    change_user_password,
    compute_s256_challenge,
    ensure_aam_essentials,
    verify_aam_audit_chain,
)
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.models.models import User


@pytest.fixture
def oidc_client_and_user():
    db = SessionLocal()
    try:
        ensure_aam_essentials(db)
        cid = f"pwd-test-{uuid.uuid4().hex[:8]}"
        redirect_uri = "http://localhost:8000/api/v1/auth/aam/callback"
        client_row = AamOidcClient(
            client_id=cid,
            client_name="密码策略测试客户端",
            app_code="PWD-TEST",
            client_secret_hash=hash_password("ClientSecret!123"),
            redirect_uris=[redirect_uri],
            grant_types=["authorization_code"],
            scopes="openid profile email",
            require_pkce=True,
            token_auth_method="client_secret_basic",
            token_ttl_minutes=30,
            owner="安全测试",
            status="active",
        )
        db.add(client_row)

        username = f"pwd_user_{uuid.uuid4().hex[:8]}"
        initial_pwd = "Initial!Pass1"
        user = User(
            username=username,
            full_name="Pwd Lifecycle User",
            email=f"{username}@bank.internal",
            password_hash=hash_password(initial_pwd),
            role="operator",
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.add(
            AamPasswordPolicyState(
                username=username,
                password_changed_at=utc_now() - timedelta(days=120),
                must_change_password=False,
                history_hashes=[],
            )
        )
        db.commit()
        return cid, redirect_uri, username, initial_pwd
    finally:
        db.close()


def test_expired_password_blocks_auth_code_and_allows_after_change(oidc_client_and_user):
    cid, redirect_uri, username, initial_pwd = oidc_client_and_user
    verifier = "v" * 48
    challenge = compute_s256_challenge(verifier)
    client = TestClient(aam_app)

    # 1. Expired password must NOT issue an authorization code.
    resp = client.post(
        "/oauth/authorize",
        data={
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid profile email",
            "state": "st-1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "username": username,
            "password": initial_pwd,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 403, resp.text
    assert "/oauth/change-password" in resp.text
    assert "Location" not in resp.headers

    # 2. Weak password rejected.
    r_weak = client.post(
        "/oauth/change-password",
        data={
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid profile email",
            "state": "st-1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "username": username,
            "current_password": initial_pwd,
            "new_password": "short",
            "confirm_password": "short",
        },
        follow_redirects=False,
    )
    assert r_weak.status_code == 400
    assert "12" in r_weak.text

    # 3. Valid new password succeeds and redirects with authorization code.
    new_pwd = "BankNew!Pass2026"
    r_ok = client.post(
        "/oauth/change-password",
        data={
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid profile email",
            "state": "st-1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "username": username,
            "current_password": initial_pwd,
            "new_password": new_pwd,
            "confirm_password": new_pwd,
        },
        follow_redirects=False,
    )
    assert r_ok.status_code == 302, r_ok.text
    assert "code=aam_code_" in r_ok.headers["location"]

    # 4. Subsequent login with the new password passes immediately.
    r_login = client.post(
        "/oauth/authorize",
        data={
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid profile email",
            "state": "st-2",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "username": username,
            "password": new_pwd,
        },
        follow_redirects=False,
    )
    assert r_login.status_code == 302, r_login.text
    assert "code=aam_code_" in r_login.headers["location"]


def test_password_history_reuse_rejected_and_hashed_only(oidc_client_and_user):
    _cid, _redirect_uri, username, initial_pwd = oidc_client_and_user
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        assert user is not None

        # Cannot reuse current password
        ok_same, err_same = change_user_password(db, user, initial_pwd)
        assert ok_same is False
        assert err_same and "当前口令" in err_same

        # Change to pwd2
        pwd2 = "Second!BankPass2"
        ok2, err2 = change_user_password(db, user, pwd2)
        assert ok2 is True, err2

        # Cannot reuse initial_pwd from history
        ok_hist, err_hist = change_user_password(db, user, initial_pwd)
        assert ok_hist is False
        assert err_hist and "历史口令" in err_hist

        # Verify history stores only PBKDF2 hashes, never plaintext
        state = db.query(AamPasswordPolicyState).filter(AamPasswordPolicyState.username == username).first()
        assert state is not None
        assert len(state.history_hashes) == 1
        assert state.history_hashes[0].startswith("pbkdf2_sha256$")
        assert initial_pwd not in state.history_hashes[0]

        db.commit()
        assert verify_aam_audit_chain(db)["ok"] is True
    finally:
        db.close()


def test_must_change_password_flag_blocks_authorize(oidc_client_and_user):
    cid, redirect_uri, username, initial_pwd = oidc_client_and_user
    db = SessionLocal()
    try:
        state = db.query(AamPasswordPolicyState).filter(AamPasswordPolicyState.username == username).first()
        assert state is not None
        state.password_changed_at = utc_now()
        state.must_change_password = True
        db.commit()
    finally:
        db.close()

    verifier = "w" * 48
    challenge = compute_s256_challenge(verifier)
    client = TestClient(aam_app)
    resp = client.post(
        "/oauth/authorize",
        data={
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid profile email",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "username": username,
            "password": initial_pwd,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 403
    assert "首次登录或管理员要求修改口令" in resp.text
