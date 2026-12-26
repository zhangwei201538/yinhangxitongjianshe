"""D-52 secrets/certificate ledger API tests (contract C1, RBAC, redaction, TLS import, verify)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Dict, Optional, Tuple

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.config import settings
from backend.core.database import get_db
from backend.core.security import hash_password, issue_user_token
from backend.core.time_utils import utc_now
from backend.core.token_service import new_session_id
from backend.models.models import AlertEvent, AuditChainHead, AuditLog, NotificationOutbox, User
from backend.secrets_center import service
from backend.secrets_center.models import SecretsAccessEvent, SecretsAsset
from backend.secrets_center.router import router as secrets_router
from backend.secrets_center.schemas import SecretKind
from backend.secrets_center.service import PeerCertProbe, serialize_asset
from backend.services import audit_service

API = "/api/v1/secrets"
PASSWORD = "Secrets-Pass123!"
_PASSWORD_HASH = hash_password(PASSWORD)
_C1_FIELDS = {
    "id",
    "name",
    "kind",
    "environment",
    "owner",
    "provider",
    "provider_ref",
    "version",
    "fingerprint",
    "not_before",
    "not_after",
    "expires_at",
    "rotation_days",
    "status",
    "last_rotated_at",
    "last_verified_at",
    "labels",
    "source_table_ref",
}
ROLES = ("admin", "sec_admin", "auditor", "operator", "viewer")


def _make_cert(
    *,
    cn: str = "ledger.example.test",
    dns: Tuple[str, ...] = ("ledger.example.test", "alt.example.test"),
    serial: int = 0x1234ABCD,
    not_before: Optional[datetime] = None,
    not_after: Optional[datetime] = None,
) -> Tuple[str, str]:
    now = datetime.now(UTC)
    nb = not_before or (now - timedelta(days=1))
    na = not_after or (now + timedelta(days=90))
    if nb.tzinfo is None:
        nb = nb.replace(tzinfo=UTC)
    if na.tzinfo is None:
        na = na.replace(tzinfo=UTC)
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(serial)
        .not_valid_before(nb)
        .not_valid_after(na)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(d) for d in dns]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode("ascii")
    return pem, key_pem


def _cert_fingerprint(pem: str) -> str:
    cert = x509.load_pem_x509_certificate(pem.encode("ascii"))
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


@pytest.fixture
def api():
    """Lightweight isolated app: only the tables the secrets router/auth guard touch."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    for table in (
        User.__table__,
        AuditChainHead.__table__,
        AuditLog.__table__,
        AlertEvent.__table__,
        NotificationOutbox.__table__,
        SecretsAsset.__table__,
        SecretsAccessEvent.__table__,
    ):
        table.create(bind=engine, checkfirst=True)
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = session_local()
    tokens: Dict[str, Dict[str, str]] = {}
    try:
        for role in ROLES:
            username = f"sec_{role}"
            user = User(
                username=username,
                password_hash=_PASSWORD_HASH,
                full_name=f"测试{role}",
                role=role,
                email=f"{username}@bank.local",
                is_active=True,
            )
            db.add(user)
            db.flush()
            tokens[role] = {"Authorization": f"Bearer {issue_user_token(user, new_session_id())}"}
        db.commit()
    finally:
        db.close()

    def _override_get_db():
        session = session_local()
        try:
            yield session
        finally:
            session.close()

    app_obj = FastAPI()
    app_obj.include_router(secrets_router, prefix=settings.API_PREFIX)
    app_obj.dependency_overrides[get_db] = _override_get_db
    with TestClient(app_obj) as client:
        yield SimpleNamespace(
            client=client,
            session_local=session_local,
            admin=tokens["admin"],
            sec_admin=tokens["sec_admin"],
            auditor=tokens["auditor"],
            operator=tokens["operator"],
            viewer=tokens["viewer"],
        )
    engine.dispose()


def _ref() -> str:
    return f"manual:{uuid.uuid4().hex}"


def _base_payload(**overrides: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "name": "测试凭据资产",
        "kind": "api_secret",
        "environment": "prod",
        "owner": "安全团队",
        "provider": "manual",
        "provider_ref": _ref(),
        "version": "1",
    }
    payload.update(overrides)
    return payload


def _create(api, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    resp = api.client.post(f"{API}/assets", headers=headers or api.admin, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _db(api):
    return api.session_local()


# --------------------------------------------------------------------------- RBAC


def test_rbac_matrix_for_all_secrets_routes(api):
    asset = _create(api, _base_payload(kind="api_secret", provider_ref=_ref()))
    asset_id = asset["id"]

    for role in ("admin", "sec_admin", "auditor"):
        headers = getattr(api, role)
        assert api.client.get(f"{API}/assets", headers=headers).status_code == 200, role
        assert api.client.get(f"{API}/assets/{asset_id}", headers=headers).status_code == 200, role
        assert api.client.get(f"{API}/expiring", headers=headers).status_code == 200, role
    for role in ("operator", "viewer"):
        headers = getattr(api, role)
        for path in (f"{API}/assets", f"{API}/assets/{asset_id}", f"{API}/expiring"):
            resp = api.client.get(path, headers=headers)
            assert resp.status_code == 403, (role, path, resp.text)
        resp = api.client.post(f"{API}/assets", headers=headers, json=_base_payload())
        assert resp.status_code == 403, role
        resp = api.client.put(f"{API}/assets/{asset_id}", headers=headers, json={"owner": "x"})
        assert resp.status_code == 403, role
        resp = api.client.post(f"{API}/assets/{asset_id}/verify", headers=headers)
        assert resp.status_code == 403, role
        resp = api.client.post(f"{API}/assets/backfill", headers=headers)
        assert resp.status_code == 403, role

    # admin-only writes; sec_admin / auditor are read-only roles enforced by get_current_user
    for role in ("sec_admin", "auditor"):
        headers = getattr(api, role)
        assert api.client.post(f"{API}/assets", headers=headers, json=_base_payload()).status_code == 403
        assert api.client.put(f"{API}/assets/{asset_id}", headers=headers, json={"owner": "x"}).status_code == 403
        assert api.client.post(f"{API}/assets/backfill", headers=headers).status_code == 403
    # admin can create, update and backfill
    second = _create(api, _base_payload(name="第二资产"))
    assert api.client.put(f"{API}/assets/{second['id']}", headers=api.admin, json={"owner": "ops"}).status_code == 200
    backfill = api.client.post(f"{API}/assets/backfill", headers=api.admin)
    assert backfill.status_code == 200, backfill.text

    # verify: admin + sec_admin allowed; auditor is blocked by the read-only guard; operator/viewer 403
    for role in ("admin", "sec_admin"):
        resp = api.client.post(f"{API}/assets/{asset_id}/verify", headers=getattr(api, role))
        assert resp.status_code == 200, (role, resp.text)
        assert resp.json()["result"] == "unconfigured"
    assert api.client.post(f"{API}/assets/{asset_id}/verify", headers=api.auditor).status_code == 403

    # unauthenticated
    assert api.client.get(f"{API}/assets").status_code == 401
    assert api.client.post(f"{API}/assets/{asset_id}/verify").status_code == 401


def test_verify_unknown_asset_is_404(api):
    resp = api.client.post(f"{API}/assets/999999/verify", headers=api.admin)
    assert resp.status_code == 404


# --------------------------------------------------------------------------- list/filter/pagination


def test_list_filters_pagination_expiring_and_redaction(api):
    now = utc_now()

    def plus(**kw: Any) -> str:
        return (now + timedelta(**kw)).isoformat()

    a = _create(
        api,
        _base_payload(
            name="A-prod-api",
            kind="api_secret",
            environment="prod",
            expires_at=plus(days=10),
            rotation_days=30,
            labels={"team": "sec"},
            source_table_ref="manual:seed",
        ),
    )
    b = _create(
        api,
        _base_payload(name="B-dev-registry", kind="registry_credential", environment="dev", expires_at=plus(days=25)),
    )
    c = _create(
        api,
        _base_payload(
            name="C-prod-revoked", kind="ssh_key", environment="prod", expires_at=plus(days=2), status="revoked"
        ),
    )
    d = _create(api, _base_payload(name="D-prod-later", kind="tls_cert", environment="prod", expires_at=plus(days=45)))
    e = _create(api, _base_payload(name="E-no-expiry", kind="signing_key", environment="preprod"))

    for item in (a, b, c, d, e):
        assert set(item) == _C1_FIELDS, item
        assert "pem" not in item and "public_cert_pem" not in item
        for key in ("not_before", "not_after", "expires_at", "last_rotated_at", "last_verified_at"):
            if item[key] is not None:
                assert item[key].endswith("Z"), (key, item[key])
        raw = str(item)
        for forbidden in ("enc:v1:", "PRIVATE KEY", "BEGIN CERTIFICATE"):
            assert forbidden not in raw
    assert a["expires_at"] and b["expires_at"] and c["expires_at"]
    assert a["rotation_days"] == 30 and a["labels"] == {"team": "sec"} and a["source_table_ref"] == "manual:seed"

    def names(query: str) -> Tuple[list[str], int]:
        resp = api.client.get(f"{API}/assets?{query}", headers=api.auditor)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert set(body) == {"items", "total"}
        return [item["name"] for item in body["items"]], body["total"]

    got, total = names("kind=api_secret")
    assert got == ["A-prod-api"] and total == 1
    got, total = names("environment=prod&page=1&page_size=2")
    assert total == 3 and len(got) == 2
    got2, total2 = names("environment=prod&page=2&page_size=2")
    assert total2 == 3 and len(got2) == 1 and not set(got) & set(got2)
    got, total = names("status=revoked")
    assert got == ["C-prod-revoked"] and total == 1
    got, total = names("expiring_within_days=15")
    assert set(got) == {"A-prod-api"} and total == 1  # revoked/disabled excluded implicitly
    got, total = names("expiring_within_days=15&status=revoked")
    assert set(got) == {"C-prod-revoked"} and total == 1  # explicit status overrides the implicit exclusion
    assert api.client.get(f"{API}/assets?kind=not_a_kind", headers=api.admin).status_code == 422

    resp = api.client.get(f"{API}/expiring", headers=api.admin)
    assert resp.status_code == 200
    body = resp.json()
    assert [item["name"] for item in body["items"]] == ["A-prod-api", "B-dev-registry"]
    assert body["total"] == 2
    expiries = [item["expires_at"] for item in body["items"]]
    assert expiries == sorted(expiries)
    resp = api.client.get(f"{API}/expiring?within_days=5", headers=api.admin)
    assert resp.json()["items"] == [] and resp.json()["total"] == 0
    resp = api.client.get(f"{API}/expiring?within_days=5&kind=ssh_key", headers=api.admin)
    assert resp.json()["items"] == []  # revoked assets are excluded from expiring views

    # detail read is identical, records an access event, and never includes PEM/ciphertext
    resp = api.client.get(f"{API}/assets/{a['id']}", headers=api.sec_admin)
    assert resp.status_code == 200 and resp.json() == a
    db = _db(api)
    try:
        events = (
            db.query(SecretsAccessEvent)
            .filter(SecretsAccessEvent.asset_id == a["id"], SecretsAccessEvent.action == "read")
            .all()
        )
        assert len(events) == 1
        assert events[0].actor == "sec_sec_admin"
        assert len(events[0].evidence_digest) == 64
        assert "secret" not in (events[0].evidence_digest or "").lower()
        med = db.query(SecretsAsset).filter(SecretsAsset.id == a["id"]).one()
        serialized = serialize_asset(med)
        assert set(serialized) == _C1_FIELDS
    finally:
        db.close()
    assert api.client.get(f"{API}/assets/999999", headers=api.admin).status_code == 404


# --------------------------------------------------------------------------- TLS PEM import


def test_tls_cert_pem_import_and_public_metadata(api):
    before = utc_now().replace(microsecond=0)
    nb = before - timedelta(hours=2)
    na = before + timedelta(days=120)
    pem, key_pem = _make_cert(
        cn="ledger.example.test",
        dns=("ledger.example.test", "alt.example.test"),
        serial=0xAB12CD,
        not_before=nb,
        not_after=na,
    )
    payload = _base_payload(
        name="TLS 网关证书",
        kind="tls_cert",
        provider="manual",
        provider_ref=_ref(),
        pem=pem,
        labels={"team": "网关"},
    )
    created = _create(api, payload)
    expected_na = na
    assert created["kind"] == "tls_cert"
    assert created["labels"]["cert_cn"] == "ledger.example.test"
    assert "ledger.example.test" in created["labels"]["cert_san"]
    assert "alt.example.test" in created["labels"]["cert_san"]
    assert created["labels"]["cert_serial"] == "AB12CD"
    assert created["labels"]["team"] == "网关"
    assert created["fingerprint"] == _cert_fingerprint(pem)
    assert created["not_after"] == expected_na.isoformat() + "Z"
    assert created["expires_at"] == created["not_after"]
    assert created["not_before"] == nb.isoformat() + "Z"
    assert created["not_before"].endswith("Z") and created["not_after"].endswith("Z")

    # API responses never echo PEM/private key material (including raw JSON text)
    detail = api.client.get(f"{API}/assets/{created['id']}", headers=api.auditor)
    assert detail.status_code == 200
    text = detail.text
    for forbidden in ("BEGIN CERTIFICATE", "END CERTIFICATE", "PRIVATE KEY", "pem", "public_cert_pem", "enc:v1:"):
        assert forbidden not in text, forbidden
    assert detail.json() == created
    db = _db(api)
    try:
        stored = db.query(SecretsAsset).filter(SecretsAsset.id == created["id"]).one()
        assert stored.public_cert_pem and stored.public_cert_pem.startswith("-----BEGIN CERTIFICATE-----")
        assert "PRIVATE KEY" not in stored.public_cert_pem
        assert "BEGIN CERTIFICATE" not in (stored.labels_json or "")
        # access event is digest-only
        for event in db.query(SecretsAccessEvent).filter(SecretsAccessEvent.asset_id == created["id"]).all():
            assert len(event.evidence_digest) == 64
            assert "CERTIFICATE" not in event.evidence_digest
    finally:
        db.close()

    # real local expiry check: valid cert with no connectivity target -> ok
    verified = api.client.post(f"{API}/assets/{created['id']}/verify", headers=api.admin)
    assert verified.status_code == 200, verified.text
    body = verified.json()
    assert set(body) == {"result", "reason", "checked_at"}
    assert body["result"] == "ok" and "本地有效期检查通过" in body["reason"]
    assert body["checked_at"].endswith("Z")
    assert api.client.get(f"{API}/assets/{created['id']}", headers=api.admin).json()["last_verified_at"].endswith("Z")

    # PUT with a replacement certificate refreshes fingerprint/validity/CN;
    # omitting pem never exposes the stored one
    pem2, _ = _make_cert(
        cn="renewed.example.test",
        dns=("renewed.example.test",),
        serial=0x777,
        not_before=nb,
        not_after=before + timedelta(days=200),
    )
    updated = api.client.put(
        f"{API}/assets/{created['id']}", headers=api.admin, json={"pem": pem2, "owner": "平台安全"}
    )
    assert updated.status_code == 200, updated.text
    u = updated.json()
    assert "pem" not in u and "BEGIN CERTIFICATE" not in updated.text
    assert u["labels"]["cert_cn"] == "renewed.example.test"
    assert u["labels"]["cert_serial"] == "777"
    assert u["fingerprint"] == _cert_fingerprint(pem2)
    assert u["expires_at"] == (before + timedelta(days=200)).isoformat() + "Z"
    assert u["owner"] == "平台安全"
    assert "ledger.example.test" not in u["labels"]["cert_san"]
    db = _db(api)
    try:
        stored = db.query(SecretsAsset).filter(SecretsAsset.id == created["id"]).one()
        assert stored.public_cert_pem == pem2
    finally:
        db.close()

    # updating only expires_at on tls_cert keeps not_after equal; conflicting pair is rejected
    only_exp = api.client.put(
        f"{API}/assets/{created['id']}",
        headers=api.admin,
        json={"expires_at": (before + timedelta(days=30)).isoformat() + "Z"},
    )
    assert only_exp.status_code == 200, only_exp.text
    assert only_exp.json()["not_after"] == only_exp.json()["expires_at"]
    conflict = api.client.put(
        f"{API}/assets/{created['id']}",
        headers=api.admin,
        json={
            "not_after": (before + timedelta(days=10)).isoformat() + "Z",
            "expires_at": (before + timedelta(days=20)).isoformat() + "Z",
        },
    )
    assert conflict.status_code == 400 and conflict.json()["detail"]
    assert key_pem not in updated.text


def test_tls_import_rejections(api):
    pem, key_pem = _make_cert(cn="reject.example.test", serial=0x999)
    count_before = api.client.get(f"{API}/assets", headers=api.admin).json()["total"]

    # 1) private key material alone or combined with a public certificate is rejected
    for bad in (key_pem, pem + key_pem, key_pem + "\n" + pem):
        resp = api.client.post(f"{API}/assets", headers=api.admin, json=_base_payload(kind="tls_cert", pem=bad))
        assert resp.status_code == 400, resp.text
        assert "PRIVATE KEY" in resp.json()["detail"]
        assert "BEGIN PRIVATE KEY" not in resp.text  # input is never echoed
    # 2) garbage / empty / non-PEM
    for bad in ("", "not a certificate", "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"):
        resp = api.client.post(f"{API}/assets", headers=api.admin, json=_base_payload(kind="tls_cert", pem=bad))
        assert resp.status_code == 400, (bad, resp.text)
    # 3) every non-tls kind rejects a pem field
    for kind in SecretKind:
        if kind.value == "tls_cert":
            continue
        resp = api.client.post(f"{API}/assets", headers=api.admin, json=_base_payload(kind=kind.value, pem=pem))
        assert resp.status_code == 400, (kind, resp.text)
        assert "tls_cert" in resp.json()["detail"]
    # 4) conflicting expires_at/fingerprint against PEM
    resp = api.client.post(
        f"{API}/assets",
        headers=api.admin,
        json=_base_payload(kind="tls_cert", pem=pem, expires_at="2099-01-01T00:00:00Z"),
    )
    assert resp.status_code == 400
    resp = api.client.post(
        f"{API}/assets", headers=api.admin, json=_base_payload(kind="tls_cert", pem=pem, fingerprint="deadbeef")
    )
    assert resp.status_code == 400
    # 5) not_after earlier than not_before
    resp = api.client.post(
        f"{API}/assets",
        headers=api.admin,
        json=_base_payload(kind="api_secret", not_before="2027-01-02T00:00:00Z", not_after="2027-01-01T00:00:00Z"),
    )
    assert resp.status_code == 400
    # nothing was persisted by any rejection
    assert api.client.get(f"{API}/assets", headers=api.admin).json()["total"] == count_before

    # PUT: non-tls asset + pem rejected; tls cert + conflicting explicit not_after rejected
    other = _create(api, _base_payload(kind="api_secret"))
    resp = api.client.put(f"{API}/assets/{other['id']}", headers=api.admin, json={"pem": pem})
    assert resp.status_code == 400
    tls = _create(api, _base_payload(kind="tls_cert", pem=pem))
    resp = api.client.put(
        f"{API}/assets/{tls['id']}", headers=api.admin, json={"pem": pem, "not_after": "2099-01-01T00:00:00Z"}
    )
    assert resp.status_code == 400
    # changing kind from tls_cert to api_secret clears the stored public cert
    resp = api.client.put(f"{API}/assets/{tls['id']}", headers=api.admin, json={"kind": "api_secret"})
    assert resp.status_code == 200, resp.text
    db = _db(api)
    try:
        row = db.query(SecretsAsset).filter(SecretsAsset.id == tls["id"]).one()
        assert row.public_cert_pem is None
    finally:
        db.close()


# --------------------------------------------------------------------------- verify paths


def test_verify_tls_expiry_connectivity_and_honest_unconfigured(api, monkeypatch):
    now = utc_now()
    expired_pem, _ = _make_cert(
        cn="expired.example.test", not_before=now - timedelta(days=30), not_after=now - timedelta(days=1)
    )
    expired = _create(api, _base_payload(name="过期证书", kind="tls_cert", pem=expired_pem))
    resp = api.client.post(f"{API}/assets/{expired['id']}/verify", headers=api.sec_admin)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["result"] == "failed" and "已过期" in body["reason"] and body["checked_at"].endswith("Z")

    good_pem, _ = _make_cert(
        cn="gateway.example.test", not_before=now - timedelta(days=1), not_after=now + timedelta(days=60)
    )
    good = _create(
        api,
        _base_payload(
            name="网关证书",
            kind="tls_cert",
            pem=good_pem,
            labels={"verify_host": "gateway.example.test", "verify_port": "443"},
        ),
    )
    calls = []

    def fake_probe(host: str, port: int, timeout: float = 5.0) -> PeerCertProbe:
        calls.append((host, port))
        return PeerCertProbe(True, "TLS OK", now + timedelta(days=60), _cert_fingerprint(good_pem))

    monkeypatch.setattr(service, "probe_tls_peer", fake_probe)
    resp = api.client.post(f"{API}/assets/{good['id']}/verify", headers=api.admin)
    assert resp.status_code == 200 and resp.json()["result"] == "ok", resp.text
    assert "TLS 连通正常" in resp.json()["reason"] and calls == [("gateway.example.test", 443)]

    # self-signed / untrusted chain is reported honestly as failed
    monkeypatch.setattr(
        service,
        "probe_tls_peer",
        lambda host, port, timeout=5.0: PeerCertProbe(False, "TLS 证书校验失败（自签、证书链不受信任或主机名不匹配）"),
    )
    resp = api.client.post(f"{API}/assets/{good['id']}/verify", headers=api.admin)
    assert resp.json()["result"] == "failed" and "自签" in resp.json()["reason"]

    # no network / timeout
    monkeypatch.setattr(
        service,
        "probe_tls_peer",
        lambda host, port, timeout=5.0: PeerCertProbe(False, "连接超时（网络不可达或对端无响应）"),
    )
    resp = api.client.post(f"{API}/assets/{good['id']}/verify", headers=api.admin)
    assert resp.json()["result"] == "failed" and "网络不可达" in resp.json()["reason"]

    # peer certificate fingerprint differs from ledger -> failed
    monkeypatch.setattr(
        service,
        "probe_tls_peer",
        lambda host, port, timeout=5.0: PeerCertProbe(True, "TLS OK", now + timedelta(days=61), "f" * 64),
    )
    resp = api.client.post(f"{API}/assets/{good['id']}/verify", headers=api.admin)
    assert resp.json()["result"] == "failed" and "指纹" in resp.json()["reason"]

    # no PEM and no connectivity target -> unconfigured (honest)
    bare = _create(
        api, _base_payload(name="无证书目标", kind="tls_cert", expires_at=(now + timedelta(days=30)).isoformat() + "Z")
    )
    resp = api.client.post(f"{API}/assets/{bare['id']}/verify", headers=api.admin)
    assert resp.json()["result"] == "unconfigured"

    # host target without PEM performs connectivity + peer expiry check
    host_only = _create(
        api, _base_payload(name="远端证书", kind="tls_cert", labels={"host": "remote.example.test", "port": "8443"})
    )

    def host_probe(host: str, port: int, timeout: float = 5.0) -> PeerCertProbe:
        calls.append((host, port))
        return PeerCertProbe(True, "TLS OK", now + timedelta(days=20), "a" * 64)

    monkeypatch.setattr(service, "probe_tls_peer", host_probe)
    calls.clear()
    resp = api.client.post(f"{API}/assets/{host_only['id']}/verify", headers=api.admin)
    assert resp.json()["result"] == "ok" and calls == [("remote.example.test", 8443)]

    # other kinds: no implementation -> unconfigured unless ledger expiry has passed
    env_secret = _create(
        api, _base_payload(name="LLM", kind="api_secret", provider="env", provider_ref=f"env:{uuid.uuid4().hex}")
    )
    resp = api.client.post(f"{API}/assets/{env_secret['id']}/verify", headers=api.admin)
    assert resp.json()["result"] == "unconfigured" and "env" in resp.json()["reason"]
    db_secret = _create(api, _base_payload(name="DB", kind="db_credential"))
    resp = api.client.post(f"{API}/assets/{db_secret['id']}/verify", headers=api.admin)
    assert resp.json()["result"] == "unconfigured"
    expired_ssh = _create(
        api, _base_payload(name="陈旧 SSH", kind="ssh_key", expires_at=(now - timedelta(days=3)).isoformat() + "Z")
    )
    resp = api.client.post(f"{API}/assets/{expired_ssh['id']}/verify", headers=api.admin)
    assert resp.json()["result"] == "failed" and "到期时间已过" in resp.json()["reason"]

    # failures are counted from verify access events (and successes/unconfigured are not)
    db = _db(api)
    try:
        fails = (
            db.query(SecretsAccessEvent)
            .filter(SecretsAccessEvent.action == "verify", SecretsAccessEvent.result == "failed")
            .count()
        )
        # expired pem, self-signed, timeout, fingerprint mismatch, expired ssh ledger row
        assert fails == 5
        from backend.secrets_center.metrics import VERIFY_FAIL_TOTAL, get_secret_metric_samples

        samples = {s["name"]: s for s in get_secret_metric_samples(db, now=now) if not s["labels"]}
        assert samples[VERIFY_FAIL_TOTAL]["value"] == fails
        audits = db.query(AuditLog).filter(AuditLog.module == "SECRETS", AuditLog.action == "verify_asset").all()
        assert any(row.status == "failed" for row in audits)
    finally:
        db.close()


def test_forbid_unknown_fields_and_enum_validation(api):
    payload = _base_payload()
    payload["secret_value"] = "must-not-be-accepted"
    resp = api.client.post(f"{API}/assets", headers=api.admin, json=payload)
    assert resp.status_code == 422
    assert "extra_forbidden" in resp.text or "extra" in resp.text
    assert api.client.get(f"{API}/assets", headers=api.admin).json()["total"] == 0

    for bad_case in (
        {"kind": "password"},
        {"status": "online"},
        {"rotation_days": 0},
        {"rotation_days": 99999},
        {"labels": {"k": 1}},
        {"environment": "bad env!"},
        {"name": ""},
        {"pem": 123},
    ):
        resp = api.client.post(f"{API}/assets", headers=api.admin, json=_base_payload(**bad_case))
        assert resp.status_code == 422, (bad_case, resp.text)

    created = _create(api, _base_payload())
    resp = api.client.put(f"{API}/assets/{created['id']}", headers=api.admin, json={"unknown_field": "x"})
    assert resp.status_code == 422
    resp = api.client.put(f"{API}/assets/{created['id']}", headers=api.admin, json={"kind": "wrong"})
    assert resp.status_code == 422
    resp = api.client.put(f"{API}/assets/{created['id']}", headers=api.admin, json={"name": None})
    assert resp.status_code == 400 or resp.status_code == 422
    # valid partial update ignores nothing silently: only supplied field changes
    resp = api.client.put(f"{API}/assets/{created['id']}", headers=api.admin, json={"owner": "新负责人"})
    assert resp.status_code == 200 and resp.json()["owner"] == "新负责人" and resp.json()["name"] == created["name"]
    # nullable fields can be cleared explicitly
    resp = api.client.put(f"{API}/assets/{created['id']}", headers=api.admin, json={"rotation_days": 15})
    assert resp.json()["rotation_days"] == 15
    resp = api.client.put(f"{API}/assets/{created['id']}", headers=api.admin, json={"rotation_days": None})
    assert resp.status_code == 200 and resp.json()["rotation_days"] is None


def test_unique_provider_ref_version_and_audit_trail(api):
    ref = f"vault:{uuid.uuid4().hex}"
    first = _create(api, _base_payload(name="first", provider="vault", provider_ref=ref, version="1"))
    # duplicate triple -> 409
    dup = api.client.post(
        f"{API}/assets",
        headers=api.admin,
        json=_base_payload(name="dup", provider="vault", provider_ref=ref, version="1"),
    )
    assert dup.status_code == 409, dup.text
    # same ref with a new version or another provider is a distinct asset
    v2 = _create(api, _base_payload(name="v2", provider="vault", provider_ref=ref, version="2"))
    other_provider = _create(api, _base_payload(name="other", provider="manual", provider_ref=ref, version="1"))
    assert v2["id"] != first["id"] and other_provider["id"] != first["id"]
    # PUT that would collide -> 409 and leaves the row unchanged
    before = api.client.get(f"{API}/assets/{other_provider['id']}", headers=api.admin).json()
    clash = api.client.put(
        f"{API}/assets/{other_provider['id']}", headers=api.admin, json={"provider": "vault", "version": "1"}
    )
    assert clash.status_code == 409
    after = api.client.get(f"{API}/assets/{other_provider['id']}", headers=api.admin).json()
    assert after["provider"] == before["provider"] and after["version"] == before["version"]
    # updating to a free version works
    bump = api.client.put(f"{API}/assets/{v2['id']}", headers=api.admin, json={"version": "3"})
    assert bump.status_code == 200 and bump.json()["version"] == "3"

    # audit chain records mutations; access ledger rows carry only metadata + SHA-256 digest
    secret_marker = "PLAINTEXT-MUST-NOT-APPEAR"
    created = _create(api, _base_payload(name=secret_marker, kind="api_secret"))
    api.client.put(f"{API}/assets/{created['id']}", headers=api.admin, json={"owner": "audit-team"})
    api.client.post(f"{API}/assets/{created['id']}/verify", headers=api.admin)
    db = _db(api)
    try:
        audits = db.query(AuditLog).filter(AuditLog.module == "SECRETS").all()
        actions = {row.action for row in audits}
        assert {"create_asset", "update_asset", "verify_asset"} <= actions
        assert all(row.entry_hash and row.prev_hash for row in audits)
        events = db.query(SecretsAccessEvent).filter(SecretsAccessEvent.asset_id == created["id"]).all()
        assert {"create", "update", "verify"} <= {e.action for e in events}
        for event in events:
            assert event.actor == "sec_admin"
            assert event.evidence_digest and len(event.evidence_digest) == 64
            int(event.evidence_digest, 16)  # hex digest only
            assert event.action not in ("read_secret", "get_secret", "decrypt", "rotate")
        verify = audit_service.verify_audit_chain(db)
        assert verify["ok"] is True
    finally:
        db.close()


def test_real_main_app_exposes_routes_and_enforces_real_rbac():
    """Runs against the real backend.main app (router wired by root), not the test-only app."""
    from backend.core.database import SessionLocal
    from backend.main import app as main_app

    spec = main_app.openapi()["paths"]
    assert {"get", "post"} <= set(spec["/api/v1/secrets/assets"])
    assert {"get", "put"} <= set(spec["/api/v1/secrets/assets/{asset_id}"])
    assert "post" in spec["/api/v1/secrets/assets/{asset_id}/verify"]
    assert "get" in spec["/api/v1/secrets/expiring"]
    assert "post" in spec["/api/v1/secrets/assets/backfill"]
    verify_params = {p["name"] for p in spec["/api/v1/secrets/assets/{asset_id}/verify"]["post"].get("parameters", [])}
    assert "asset_id" in verify_params

    db = SessionLocal()
    tokens: Dict[str, Dict[str, str]] = {}
    try:
        for role in ("admin", "sec_admin", "auditor", "operator", "viewer"):
            username = f"main_secrets_{role}"
            user = db.query(User).filter(User.username == username).first()
            if user is None:
                user = User(
                    username=username,
                    password_hash=_PASSWORD_HASH,
                    full_name=username,
                    role=role,
                    email=f"{username}@bank.local",
                    is_active=True,
                )
                db.add(user)
                db.commit()
                db.refresh(user)
            tokens[role] = {"Authorization": f"Bearer {issue_user_token(user, new_session_id())}"}
    finally:
        db.close()

    client = TestClient(main_app)
    try:
        assert client.get(f"{API}/assets", headers=tokens["admin"]).status_code == 200
        assert client.get(f"{API}/assets", headers=tokens["auditor"]).status_code == 200
        assert client.get(f"{API}/assets", headers=tokens["sec_admin"]).status_code == 200
        assert client.get(f"{API}/assets", headers=tokens["operator"]).status_code == 403
        assert client.get(f"{API}/assets", headers=tokens["viewer"]).status_code == 403
        created = client.post(f"{API}/assets", headers=tokens["admin"], json=_base_payload(name="main-app-smoke"))
        assert created.status_code == 201, created.text
        asset_id = created.json()["id"]
        assert client.post(f"{API}/assets", headers=tokens["operator"], json=_base_payload()).status_code == 403
        assert client.get(f"{API}/assets/{asset_id}", headers=tokens["viewer"]).status_code == 403
        assert client.get(f"{API}/assets/{asset_id}", headers=tokens["sec_admin"]).status_code == 200
        assert client.get(f"{API}/expiring", headers=tokens["operator"]).status_code == 403
        assert client.get(f"{API}/expiring", headers=tokens["auditor"]).status_code == 200
        verify = client.post(f"{API}/assets/{asset_id}/verify", headers=tokens["operator"])
        assert verify.status_code == 403
        # real security.py allowlist now lets sec_admin's POST reach our admin/sec_admin-only dependency
        verify = client.post(f"{API}/assets/{asset_id}/verify", headers=tokens["sec_admin"])
        assert verify.status_code == 200, verify.text
        assert verify.json()["result"] == "unconfigured"
    finally:
        client.close()
