"""Tests for A-77: AAM IGA, service accounts (machine identity), JML, recertification, and third-party governance."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamOidcClient, AamSession
from backend.aam_portal.services.bootstrap import ensure_aam_essentials
from backend.aam_portal.services.mfa_sessions import validate_active_aam_session
from backend.core.database import Base, get_db
from backend.core.security import create_access_token, hash_password, password_fingerprint
from backend.core.time_utils import utc_now
from backend.models.models import User


def _build_test_client():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    db = TestingSessionLocal()
    ensure_aam_essentials(db)
    for username, role in (
        ("iga_admin", "admin"),
        ("iga_admin2", "admin"),
        ("iga_operator", "operator"),
        ("iga_viewer", "viewer"),
        ("iga_target", "operator"),
        ("tp_vendor_u1", "viewer"),
    ):
        db.add(
            User(
                username=username,
                password_hash=hash_password("StrongPass!2026"),
                full_name=username,
                email=f"{username}@bank.internal",
                role=role,
                is_active=True,
                token_version=1,
            )
        )
    db.add(
        AamOidcClient(
            client_id="bank-test-client",
            client_name="Test Client",
            app_code="TEST",
            client_secret_hash=hash_password("client-secret"),
            redirect_uris=["http://test.localhost:9999/cb"],
        )
    )
    db.commit()

    def override_get_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    aam_app.dependency_overrides[get_db] = override_get_db
    client = TestClient(aam_app)
    return client, TestingSessionLocal, db


def _auth(session_factory, username: str, role: str) -> dict[str, str]:
    with session_factory() as db:
        user = db.query(User).filter(User.username == username).first()
        pv = password_fingerprint(user.password_hash) if user else ""
    token = create_access_token(
        {
            "sub": username,
            "role": role,
            "tv": 1,
            "pv": pv,
            "typ": "access",
            "jti": f"jti-{username}-{role}",
            "sid": f"sid-{username}-{role}",
        }
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def iga_env():
    client, session_factory, db = _build_test_client()
    try:
        yield client, session_factory, db
    finally:
        aam_app.dependency_overrides.clear()
        db.close()


def test_iga_rbac_and_honest_unconfigured_providers(iga_env):
    client, sf, _ = iga_env
    # Anonymous 401
    assert client.get("/api/v1/aam/iga/overview").status_code == 401
    assert client.get("/api/v1/aam/iga/service-accounts").status_code == 401
    # viewer & operator 403
    assert client.get("/api/v1/aam/iga/overview", headers=_auth(sf, "iga_viewer", "viewer")).status_code == 403
    assert client.get("/api/v1/aam/iga/overview", headers=_auth(sf, "iga_operator", "operator")).status_code == 403
    assert (
        client.post(
            "/api/v1/aam/iga/service-accounts",
            headers=_auth(sf, "iga_operator", "operator"),
            json={
                "service_account_id": "svc-op-denied",
                "name": "Denied",
                "owner": "iga_operator",
                "audiences": ["itsm_hub"],
            },
        ).status_code
        == 403
    )

    resp = client.get("/api/v1/aam/iga/overview", headers=_auth(sf, "iga_admin", "admin"))
    assert resp.status_code == 200
    data = resp.json()
    for key in ("vault", "ca", "hsm", "hr_feed", "secrets_versioning"):
        assert data["providers"][key]["status"] == "unconfigured"


def test_service_account_explicit_audience_staged_rotation_and_revoke(iga_env):
    client, sf, _ = iga_env
    admin_headers = _auth(sf, "iga_admin", "admin")

    # Reject audience == client_id
    bad = client.post(
        "/api/v1/aam/iga/service-accounts",
        headers=admin_headers,
        json={
            "service_account_id": "svc-sync-01",
            "name": "Sync Bot",
            "owner": "iga_admin",
            "audiences": ["svc-sync-01"],
            "scopes": ["itsm:read"],
        },
    )
    assert bad.status_code == 400
    assert bad.json()["detail"] == "audience_must_name_target_host"

    # Create valid service account
    created = client.post(
        "/api/v1/aam/iga/service-accounts",
        headers=admin_headers,
        json={
            "service_account_id": "svc-sync-01",
            "name": "Sync Bot",
            "owner": "iga_admin",
            "audiences": ["itsm_hub", "obs_collab"],
            "scopes": ["itsm:read", "obs:read"],
            "token_ttl_minutes": 10,
        },
    )
    assert created.status_code == 201
    secret_v1 = created.json()["one_time_secret"]
    assert secret_v1

    # List endpoint must NEVER return replayable secret
    listed = client.get("/api/v1/aam/iga/service-accounts", headers=admin_headers)
    assert listed.status_code == 200
    assert secret_v1 not in listed.text
    assert listed.json()["items"][0]["secret_fingerprint"].startswith("sha256:")

    # Issue token for explicit target audience
    tok_v1 = client.post(
        "/api/v1/aam/iga/service-accounts/svc-sync-01/token",
        json={"client_secret": secret_v1, "audience": "itsm_hub", "scopes": ["itsm:read"]},
    )
    assert tok_v1.status_code == 200
    token_v1 = tok_v1.json()["access_token"]
    assert tok_v1.json()["audience"] == "itsm_hub"

    # Introspect checks aud & scope
    assert client.post(
        "/api/v1/aam/iga/service-accounts/introspect",
        json={"token": token_v1, "expected_audience": "itsm_hub", "required_scope": "itsm:read"},
    ).json()["active"] is True
    assert client.post(
        "/api/v1/aam/iga/service-accounts/introspect",
        json={"token": token_v1, "expected_audience": "obs_collab"},
    ).json()["active"] is False
    assert client.post(
        "/api/v1/aam/iga/service-accounts/introspect",
        json={"token": token_v1, "expected_audience": "itsm_hub", "required_scope": "admin:write"},
    ).json()["active"] is False

    # Start staged rotation: old secret still works before confirm
    rot_start = client.post("/api/v1/aam/iga/service-accounts/svc-sync-01/rotate/start", headers=admin_headers)
    assert rot_start.status_code == 200
    secret_v2 = rot_start.json()["one_time_pending_secret"]
    assert rot_start.json()["item"]["rotation_pending"] is True

    still_ok = client.post(
        "/api/v1/aam/iga/service-accounts/svc-sync-01/token",
        json={"client_secret": secret_v1, "audience": "itsm_hub"},
    )
    assert still_ok.status_code == 200

    # Confirm rotation: epoch bumps -> prior token fails closed; old secret rejected; new secret works
    rot_confirm = client.post("/api/v1/aam/iga/service-accounts/svc-sync-01/rotate/confirm", headers=admin_headers)
    assert rot_confirm.status_code == 200
    assert rot_confirm.json()["item"]["secret_version"] == 2
    assert (
        client.post(
            "/api/v1/aam/iga/service-accounts/introspect",
            json={"token": token_v1, "expected_audience": "itsm_hub"},
        ).json()["active"]
        is False
    )
    assert (
        client.post(
            "/api/v1/aam/iga/service-accounts/svc-sync-01/token",
            json={"client_secret": secret_v1, "audience": "itsm_hub"},
        ).status_code
        == 401
    )
    tok_v2 = client.post(
        "/api/v1/aam/iga/service-accounts/svc-sync-01/token",
        json={"client_secret": secret_v2, "audience": "itsm_hub"},
    )
    assert tok_v2.status_code == 200
    token_v2 = tok_v2.json()["access_token"]

    # Revoke service account -> token immediately fails closed
    assert client.post("/api/v1/aam/iga/service-accounts/svc-sync-01/revoke", headers=admin_headers).status_code == 200
    assert (
        client.post(
            "/api/v1/aam/iga/service-accounts/introspect",
            json={"token": token_v2, "expected_audience": "itsm_hub"},
        ).json()["active"]
        is False
    )


def test_client_audiences_update(iga_env):
    client, sf, _ = iga_env
    admin_headers = _auth(sf, "iga_admin", "admin")
    resp = client.put(
        "/api/v1/aam/iga/clients/bank-test-client/audiences",
        headers=admin_headers,
        json={"audiences": ["itsm_hub", "release_audit_hub"]},
    )
    assert resp.status_code == 200
    assert resp.json()["audiences"] == ["itsm_hub", "release_audit_hub"]


def test_jml_sod_and_leaver_fail_closed(iga_env):
    client, session_factory, _ = iga_env
    admin1 = _auth(session_factory, "iga_admin", "admin")
    admin2 = _auth(session_factory, "iga_admin2", "admin")

    # Seed active session for iga_target
    with session_factory() as db:
        db.add(
            AamSession(
                session_id="sess-jml-target",
                subject="aam-jml",
                username="iga_target",
                display_name="iga_target",
                role="operator",
                client_id="bank-test-client",
                mfa_verified=True,
                user_token_version=1,
                status="active",
                expires_at=utc_now() + timedelta(hours=1),
            )
        )
        db.commit()

    created = client.post(
        "/api/v1/aam/iga/jml",
        headers=admin1,
        json={
            "request_type": "leaver",
            "target_username": "iga_target",
            "reason": "离职撤权",
        },
    )
    assert created.status_code == 201
    req_id = created.json()["item"]["request_id"]

    # Self-approval blocked by SoD
    assert (
        client.post(f"/api/v1/aam/iga/jml/{req_id}/decide", headers=admin1, json={"approve": True}).status_code == 403
    )
    # Second admin approves & applies
    assert (
        client.post(f"/api/v1/aam/iga/jml/{req_id}/decide", headers=admin2, json={"approve": True}).status_code == 200
    )
    applied = client.post(f"/api/v1/aam/iga/jml/{req_id}/apply", headers=admin2)
    assert applied.status_code == 200
    assert applied.json()["item"]["status"] == "applied"

    with session_factory() as db:
        u = db.query(User).filter(User.username == "iga_target").first()
        s = db.query(AamSession).filter(AamSession.session_id == "sess-jml-target").first()
        assert u is not None and u.is_active is False and u.token_version == 2
        assert s is not None and s.status == "revoked"


def test_recertification_downgrade_and_apply(iga_env):
    client, session_factory, _ = iga_env
    admin = _auth(session_factory, "iga_admin", "admin")

    due = (utc_now() + timedelta(days=7)).isoformat()
    created = client.post(
        "/api/v1/aam/iga/recertifications",
        headers=admin,
        json={
            "name": "Q4 权限复核",
            "reviewer": "iga_admin",
            "due_at": due,
            "overdue_action": "flag_only",
            "scope": {"roles": ["operator"]},
        },
    )
    assert created.status_code == 201
    campaign = created.json()["item"]
    cid = campaign["campaign_id"]
    target_item = next(i for i in campaign["items"] if i["username"] == "iga_target")

    dec = client.post(
        f"/api/v1/aam/iga/recertifications/{cid}/items/{target_item['id']}/decide",
        headers=admin,
        json={"decision": "downgrade", "target_role": "viewer", "comment": "最小权限降级"},
    )
    assert dec.status_code == 200

    assert client.post(f"/api/v1/aam/iga/recertifications/{cid}/apply", headers=admin).status_code == 200
    with session_factory() as db:
        u = db.query(User).filter(User.username == "iga_target").first()
        assert u is not None and u.role == "viewer" and u.token_version == 2


def test_third_party_contract_expiry_auto_revokes_session(iga_env):
    client, session_factory, _ = iga_env
    admin = _auth(session_factory, "iga_admin", "admin")

    org = client.post(
        "/api/v1/aam/iga/third-party/orgs",
        headers=admin,
        json={
            "org_code": "VND-001",
            "name": "Acme Security Vendor",
            "org_type": "vendor",
            "sponsor": "iga_admin",
        },
    )
    assert org.status_code == 201

    now = utc_now()
    grant = client.post(
        "/api/v1/aam/iga/third-party/access",
        headers=admin,
        json={
            "org_code": "VND-001",
            "username": "tp_vendor_u1",
            "full_name": "Vendor Engineer",
            "contract_ref": "CT-2026-001",
            "sponsor": "iga_admin",
            "owner": "iga_admin",
            "allowed_scopes": ["itsm:read"],
            "valid_from": (now - timedelta(days=10)).isoformat(),
            "contract_expires_at": (now - timedelta(minutes=5)).isoformat(),
        },
    )
    assert grant.status_code == 201

    with session_factory() as db:
        sess = AamSession(
            session_id="sess-tp-expired",
            subject="aam-tp",
            username="tp_vendor_u1",
            display_name="Vendor Engineer",
            role="viewer",
            client_id="bank-test-client",
            mfa_verified=True,
            user_token_version=1,
            status="active",
            expires_at=now + timedelta(hours=1),
        )
        db.add(sess)
        db.commit()
        # Real-time validation must fail closed on expired contract
        validated = validate_active_aam_session(db, sess, now=now)
        db.commit()
        assert validated is None
        u = db.query(User).filter(User.username == "tp_vendor_u1").first()
        s = db.query(AamSession).filter(AamSession.session_id == "sess-tp-expired").first()
        assert u is not None and u.is_active is False and u.token_version == 2
        assert s is not None and s.status == "revoked"
