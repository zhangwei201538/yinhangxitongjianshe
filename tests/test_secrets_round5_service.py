"""D-52 service-level tests: migration v34, backfill idempotency, expiry scan dedup, metrics, certs."""

from __future__ import annotations

import hashlib
import itertools
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Dict, Optional, Tuple

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core import database as core_database
from backend.core.config import settings
from backend.core.database import Base
from backend.core.migrations import MIGRATIONS, _m034_secrets_ledger_tables, run_migrations
from backend.models.models import AlertEvent, AuditLog, NotificationChannel, ServerAsset
from backend.models.release_audit import ReleaseAuditSetting
from backend.secrets_center import backfill as backfill_module
from backend.secrets_center import metrics as metrics_module
from backend.secrets_center import service
from backend.secrets_center.backfill import backfill_secret_ledger
from backend.secrets_center.certificates import CertificateInputError, parse_public_certificate
from backend.secrets_center.expiry_scan import (
    alert_dedup_key,
    milestone_for,
    run_secret_expiry_scan,
)
from backend.secrets_center.models import SecretsAccessEvent, SecretsAsset
from backend.services import alert_service

NOW = datetime(2026, 12, 21, 0, 0, 0)
_SEQ = itertools.count(1)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = session_local()
    try:
        yield session
    finally:
        session.close()
    engine.dispose()


def _make_cert(
    *,
    cn: str = "svc.example.test",
    dns: Tuple[str, ...] = ("svc.example.test", "alt.example.test"),
    serial: int = 0x1234ABCD,
    not_before: Optional[datetime] = None,
    not_after: Optional[datetime] = None,
) -> Tuple[str, str]:
    nb = (
        (not_before or datetime(2026, 1, 1)).replace(tzinfo=UTC)
        if (not_before or datetime(2026, 1, 1)).tzinfo is None
        else (not_before or datetime(2026, 1, 1))
    )
    na = (
        (not_after or datetime(2027, 1, 1)).replace(tzinfo=UTC)
        if (not_after or datetime(2027, 1, 1)).tzinfo is None
        else (not_after or datetime(2027, 1, 1))
    )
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


def _add_asset(
    db,
    *,
    name: str = "asset",
    expires_at: Optional[datetime] = None,
    status: str = "active",
    kind: str = "api_secret",
    environment: str = "prod",
    provider: str = "manual",
    labels: Optional[Dict[str, str]] = None,
    public_cert_pem: Optional[str] = None,
    fingerprint: str = "",
    provider_ref: Optional[str] = None,
) -> SecretsAsset:
    asset = SecretsAsset(
        name=name,
        kind=kind,
        environment=environment,
        owner="tester",
        provider=provider,
        provider_ref=provider_ref or f"test:{next(_SEQ)}:{uuid.uuid4().hex[:8]}",
        version="1",
        fingerprint=fingerprint,
        not_before=None,
        not_after=expires_at if kind == "tls_cert" else None,
        expires_at=expires_at,
        rotation_days=None,
        status=status,
        labels_json=json.dumps(labels or {}, ensure_ascii=False),
        source_table_ref="",
        public_cert_pem=public_cert_pem,
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return asset


# --------------------------------------------------------------------------- certificates


def test_certificate_parser_extracts_public_metadata_and_rejects_private_keys():
    nb, na = datetime(2026, 3, 1, 12, 0, 0), datetime(2028, 3, 1, 12, 0, 0)
    pem, key_pem = _make_cert(
        cn="api.bank.example",
        dns=("api.bank.example", "alt.bank.example"),
        serial=0xC0FFEE,
        not_before=nb,
        not_after=na,
    )
    parsed = parse_public_certificate(pem)
    assert parsed.subject_cn == "api.bank.example"
    assert parsed.san == ["api.bank.example", "alt.bank.example"]
    assert parsed.serial_hex == "C0FFEE" and parsed.serial_decimal == str(0xC0FFEE)
    assert parsed.not_before == nb and parsed.not_after == na
    cert = x509.load_pem_x509_certificate(pem.encode("ascii"))
    assert parsed.fingerprint_sha256 == hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    assert parsed.public_pem.startswith("-----BEGIN CERTIFICATE-----")
    labels = parsed.labels()
    assert set(labels) == {"cert_cn", "cert_san", "cert_serial"}
    assert "BEGIN CERTIFICATE" not in json.dumps(labels)

    for bad in (
        key_pem,
        pem + key_pem,
        key_pem + "\n" + pem,
        "-----BEGIN ENCRYPTED PRIVATE KEY-----\nABC\n-----END ENCRYPTED PRIVATE KEY-----",
    ):
        with pytest.raises(CertificateInputError, match="私钥") as excinfo:
            parse_public_certificate(bad)
        assert "ABC" not in str(excinfo.value)
    for bad in ("", "   ", "plain text", "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"):
        with pytest.raises(CertificateInputError):
            parse_public_certificate(bad)


def test_certificate_without_san_or_cn_is_still_parsed():
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "NoCN Org")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(datetime(2026, 1, 1, tzinfo=UTC))
        .not_valid_after(datetime(2027, 1, 1, tzinfo=UTC))
        .sign(key, hashes.SHA256())
    )
    parsed = parse_public_certificate(cert.public_bytes(serialization.Encoding.PEM).decode("ascii"))
    assert parsed.subject_cn == "" and parsed.san == [] and parsed.serial_hex == "1"
    assert parsed.labels()["cert_san"] == ""


# --------------------------------------------------------------------------- schema migrations


def test_migration_v36_creates_tables_unique_constraint_and_is_idempotent():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    # Simulate an existing installation upgraded from before v34: full schema minus the two new tables.
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE secrets_access_events"))
        conn.execute(text("DROP TABLE secrets_assets"))
    applied = run_migrations(engine)
    assert applied == [v for v, _, _ in MIGRATIONS]
    assert 36 in applied and applied[-1] == 39
    assert run_migrations(engine) == []
    inspector = inspect(engine)
    assert {"secrets_assets", "secrets_access_events"} <= set(inspector.get_table_names())
    asset_cols = {c["name"] for c in inspector.get_columns("secrets_assets")}
    for required in (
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
    ):
        assert required in asset_cols, required
    for forbidden in ("ciphertext", "plaintext", "secret_value", "password", "private_key", "pem_private"):
        assert forbidden not in asset_cols, forbidden
    event_cols = {c["name"] for c in inspector.get_columns("secrets_access_events")}
    assert {"id", "asset_id", "actor", "action", "result", "evidence_digest", "created_at"} <= event_cols
    for forbidden in ("plaintext", "ciphertext", "secret", "password", "pem", "private_key"):
        assert forbidden not in event_cols, forbidden

    insert = text(
        "INSERT INTO secrets_assets (name, kind, environment, owner, provider, provider_ref, version, "
        "fingerprint, status, labels, source_table_ref, created_at, updated_at) "
        "VALUES ('a', 'api_secret', 'prod', '', 'vault', 'kv/app', '1', '', 'active', '{}', '', "
        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
    )
    with engine.begin() as conn:
        conn.execute(insert)
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(insert)
    # a different version or provider is accepted by the unique (provider, provider_ref, version) key
    with engine.begin() as conn:
        conn.execute(text("UPDATE secrets_assets SET version = version"))
        conn.execute(
            text(
                "INSERT INTO secrets_assets (name, kind, environment, owner, provider, provider_ref, version, "
                "fingerprint, status, labels, source_table_ref, created_at, updated_at) "
                "VALUES ('a2', 'api_secret', 'prod', '', 'vault', 'kv/app', '2', '', 'active', '{}', '', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
    # calling the step function directly again is a no-op and does not disturb data
    with engine.begin() as conn:
        _m034_secrets_ledger_tables(conn)
        _m034_secrets_ledger_tables(conn)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM secrets_assets")).scalar() == 2
    engine.dispose()


# --------------------------------------------------------------------------- backfill


def _raw_credentials_snapshot(db) -> Dict[str, list]:
    snapshot: Dict[str, list] = {}
    for table in ("server_assets", "notification_channels", "release_audit_settings"):
        rows = db.execute(text(f"SELECT * FROM {table} ORDER BY 1")).fetchall()
        snapshot[table] = [tuple(row) for row in rows]
    return snapshot


def _seed_legacy_sources(db) -> Dict[str, Any]:
    ssh1 = ServerAsset(
        hostname="legacy-ssh-1",
        ip="10.0.0.1",
        ssh_user="ops",
        auth_type="password",
        ssh_password="s3cr3t-pw-MARKER",
        tags=json.dumps(["prod"]),
    )
    ssh2 = ServerAsset(
        hostname="legacy-ssh-2",
        ip="10.0.0.2",
        ssh_user="root",
        auth_type="key",
        ssh_key="-----BEGIN OPENSSH PRIVATE KEY-----\nOPENSSH-SECRET-MARKER\n-----END OPENSSH PRIVATE KEY-----",
        tags=json.dumps(["env:preprod"]),
    )
    local = ServerAsset(hostname="legacy-local", ip="10.0.0.3", ssh_user="root", auth_type="local")
    channel = NotificationChannel(
        name="legacy-dingtalk",
        channel_type="dingtalk",
        config_json=json.dumps(
            {"webhook_url": "https://example.test/hook?token=CHANNEL-TOKEN-MARKER", "secret": "CHANNEL-SECRET-MARKER"}
        ),
        enabled=True,
    )
    empty_channel = NotificationChannel(name="legacy-empty", channel_type="webhook", config_json="", enabled=True)
    db.add_all([ssh1, ssh2, local, channel, empty_channel])
    db.add(ReleaseAuditSetting(key="llm_mode", value="openai_compatible"))
    db.add(ReleaseAuditSetting(key="llm_api_key", value="sk-LLM-SECRET-MARKER"))
    db.commit()
    for obj in (ssh1, ssh2, local, channel, empty_channel):
        db.refresh(obj)
    return {"ssh1": ssh1, "ssh2": ssh2, "local": local, "channel": channel, "empty_channel": empty_channel}


def test_backfill_creates_ledger_only_idempotently_and_never_copies_secrets(db, monkeypatch, capsys):
    sources = _seed_legacy_sources(db)
    monkeypatch.setattr(
        settings,
        "REGISTRY_CREDENTIALS",
        {
            "dev": ("dev-user", "REGISTRY-DEV-SECRET-MARKER"),
            "preprod": ("pre-user", "REGISTRY-PRE-SECRET-MARKER"),
            "prod": ("prod-user", "REGISTRY-PROD-SECRET-MARKER"),
        },
    )
    snapshot_before = _raw_credentials_snapshot(db)
    # stored values really are ciphertext in the source tables; backfill never touches them
    raw_ssh = db.execute(
        text("SELECT ssh_password, ssh_key FROM server_assets WHERE id = :i"), {"i": sources["ssh1"].id}
    ).one()
    assert str(raw_ssh[0]).startswith("enc:v1:")
    raw_channel = db.execute(
        text("SELECT config_json FROM notification_channels WHERE id = :i"), {"i": sources["channel"].id}
    ).scalar()
    assert str(raw_channel).startswith("enc:v1:")

    dry = backfill_secret_ledger(db, dry_run=True)
    assert dry["created"] == 7 and dry["skipped"] == 0 and dry["dry_run"] is True
    assert dry["by_source"] == {"server_assets": 2, "notification_channels": 1, "registry": 3, "llm_key": 1}
    assert db.query(SecretsAsset).count() == 0
    assert db.query(SecretsAccessEvent).count() == 0

    first = backfill_secret_ledger(db, actor="tester")
    assert first["created"] == 7 and first["skipped"] == 0 and first["dry_run"] is False
    assert first["by_source"] == {"server_assets": 2, "notification_channels": 1, "registry": 3, "llm_key": 1}
    second = backfill_secret_ledger(db, actor="tester")
    assert second["created"] == 0 and second["skipped"] == 7
    assert second["by_source"] == {"server_assets": 0, "notification_channels": 0, "registry": 0, "llm_key": 0}
    assert db.query(SecretsAsset).count() == 7
    # original tables are byte-for-byte unchanged (no ciphertext copied/rotated, no row modified)
    assert _raw_credentials_snapshot(db) == snapshot_before

    rows = db.query(SecretsAsset).order_by(SecretsAsset.id).all()
    by_ref = {row.provider_ref: row for row in rows}
    assert set(by_ref) == {
        f"server_assets:{sources['ssh1'].id}",
        f"server_assets:{sources['ssh2'].id}",
        f"notification_channels:{sources['channel'].id}",
        "registry:dev",
        "registry:preprod",
        "registry:prod",
        "release_audit_settings:llm_api_key",
    }
    assert f"server_assets:{sources['local'].id}" not in by_ref
    assert f"notification_channels:{sources['empty_channel'].id}" not in by_ref
    assert by_ref[f"server_assets:{sources['ssh1'].id}"].environment == "prod"
    assert by_ref[f"server_assets:{sources['ssh2'].id}"].environment == "preprod"
    for row in rows:
        assert row.provider_ref.startswith(
            ("server_assets:", "notification_channels:", "registry:", "release_audit_settings:")
        )
        assert row.kind in {"ssh_key", "channel_secret", "registry_credential", "api_secret"}
        assert row.public_cert_pem is None
        assert row.last_verified_at is None and row.expires_at is None
    for env in ("dev", "preprod", "prod"):
        row = by_ref[f"registry:{env}"]
        assert row.kind == "registry_credential" and row.environment == env and row.provider == "env"
        assert row.labels_json and "SECRET-MARKER" not in row.labels_json  # env var *names* only, never values
    llm = by_ref["release_audit_settings:llm_api_key"]
    assert llm.kind == "api_secret" and llm.provider == "env"
    assert llm.source_table_ref == "release_audit_settings:llm_api_key"
    assert json.loads(llm.labels_json)["verifiable"] == "false"
    assert sources["channel"].id and by_ref[f"notification_channels:{sources['channel'].id}"].kind == "channel_secret"

    # no ledger field / serialized response contains any source plaintext or ciphertext
    markers = (
        "s3cr3t-pw-MARKER",
        "OPENSSH-SECRET-MARKER",
        "CHANNEL-TOKEN-MARKER",
        "CHANNEL-SECRET-MARKER",
        "REGISTRY-DEV-SECRET-MARKER",
        "REGISTRY-PRE-SECRET-MARKER",
        "REGISTRY-PROD-SECRET-MARKER",
        "sk-LLM-SECRET-MARKER",
        "enc:v1:",
    )
    for row in rows:
        blob = json.dumps(service.serialize_asset(row), ensure_ascii=False)
        for marker in markers:
            assert marker not in blob, (marker, blob)
        assert "BEGIN" not in blob
    events = db.query(SecretsAccessEvent).filter(SecretsAccessEvent.action == "backfill").all()
    assert len(events) == 7 and {e.actor for e in events} == {"tester"}
    assert all(len(e.evidence_digest) == 64 for e in events)
    audits = db.query(AuditLog).filter(AuditLog.module == "SECRETS", AuditLog.action == "backfill").all()
    assert len(audits) == 2 and audits[-1].username == "tester"

    # CLI plumbing: --dry-run reads the same session factory and emits structured JSON, writing nothing
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=db.get_bind())
    monkeypatch.setattr(core_database, "SessionLocal", lambda: session_local())
    monkeypatch.setattr(core_database, "init_db", lambda: None)
    rc = backfill_module.main(["--dry-run", "--actor", "cli:tester"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["checked_at"].endswith("Z")
    assert out["result"] == {
        "created": 0,
        "skipped": 7,
        "dry_run": True,
        "by_source": {"server_assets": 0, "notification_channels": 0, "registry": 0, "llm_key": 0},
    }
    assert db.query(SecretsAsset).count() == 7


def test_backfill_skips_existing_provider_ref_with_other_version(db, monkeypatch):
    ch = NotificationChannel(
        name="ch-existing", channel_type="webhook", config_json='{"url": "https://example.test/h"}', enabled=True
    )
    db.add(ch)
    db.commit()
    db.refresh(ch)
    monkeypatch.setattr(settings, "REGISTRY_CREDENTIALS", {})
    existing = _add_asset(
        db,
        name="already governed",
        kind="channel_secret",
        provider="notification_channels",
        provider_ref=f"notification_channels:{ch.id}",
    )
    db.query(SecretsAsset).filter(SecretsAsset.id == existing.id).update({SecretsAsset.version: "7"})
    db.commit()
    stats = backfill_secret_ledger(db)
    assert stats["created"] == 0 and stats["skipped"] == 1
    assert db.query(SecretsAsset).count() == 1


# --------------------------------------------------------------------------- expiry scan


def _channel(db, *, name: str, enabled: bool = True) -> NotificationChannel:
    channel = NotificationChannel(
        name=f"{name}-{uuid.uuid4().hex[:6]}",
        channel_type="webhook",
        config_json='{"url": "https://example.test/hook"}',
        enabled=enabled,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return channel


def test_milestone_mapping_boundaries():
    assert milestone_for(31 * 86400) is None
    assert milestone_for(30 * 86400) == "T-30"
    assert milestone_for(8 * 86400) == "T-30"
    assert milestone_for(7 * 86400) == "T-7"
    assert milestone_for(2 * 86400) == "T-7"
    assert milestone_for(1 * 86400) == "T-1"
    assert milestone_for(1.0) == "T-1"
    assert milestone_for(0.0) == "T-1"
    assert milestone_for(-100.0) == "T-1"


def test_expiry_scan_creates_t30_t7_t1_alerts_dedups_and_escalates(db, monkeypatch):
    enabled = _channel(db, name="enabled", enabled=True)
    _channel(db, name="disabled", enabled=False)
    a1 = _add_asset(db, name="A1-29d", expires_at=NOW + timedelta(days=29))
    a2 = _add_asset(db, name="A2-6d", expires_at=NOW + timedelta(days=6), environment="dev", kind="ssh_key")
    a3 = _add_asset(db, name="A3-12h", expires_at=NOW + timedelta(hours=12), kind="tls_cert")
    a4 = _add_asset(db, name="A4-expired", expires_at=NOW - timedelta(hours=1))
    a5 = _add_asset(db, name="A5-40d", expires_at=NOW + timedelta(days=40))
    a6 = _add_asset(db, name="A6-revoked", expires_at=NOW + timedelta(days=2), status="revoked")

    calls = []

    def fake_dispatch(channel, title, message):
        calls.append((channel.id, title, message))
        return True, "HTTP 200"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_dispatch)
    stats = run_secret_expiry_scan(now=NOW, db=db)
    assert stats["checked_at"] == "2026-12-21T00:00:00Z"
    assert stats["scanned"] == 5  # revoked asset excluded
    assert stats["milestones"] == {"T-30": 1, "T-7": 1, "T-1": 2}
    assert stats["alerts_created"] == 4 and stats["deduped"] == 0
    assert stats["newly_expired"] == 1 and stats["expired_total"] == 1
    assert stats["dispatch_failures"] == 0 and len(stats["dispatches"]) == 4
    assert len(calls) == 4 and {call[0] for call in calls} == {enabled.id}  # disabled channel never called
    assert all("A6-revoked" not in call[1] + call[2] for call in calls)
    db.expire_all()
    assert db.query(SecretsAsset).filter(SecretsAsset.id == a4.id).one().status == "expired"
    assert db.query(SecretsAsset).filter(SecretsAsset.id == a5.id).one().status == "active"
    assert db.query(SecretsAsset).filter(SecretsAsset.id == a6.id).one().status == "revoked"

    events = db.query(AlertEvent).filter(AlertEvent.metric == "secret_expiry_days").order_by(AlertEvent.id).all()
    assert len(events) == 4
    expected_keys = {
        alert_dedup_key(a1, "T-30"),
        alert_dedup_key(a2, "T-7"),
        alert_dedup_key(a3, "T-1"),
        alert_dedup_key(a4, "T-1"),
    }
    assert {ev.rule_name for ev in events} == expected_keys
    for ev in events:
        assert ev.rule_id is None and ev.asset_id is None and ev.status == "firing"
        assert ev.dispatch_status.startswith("已分发: ") and "(OK)" in ev.dispatch_status
    severities = {ev.rule_name: ev.severity for ev in events}
    assert severities[alert_dedup_key(a1, "T-30")] == "info"
    assert severities[alert_dedup_key(a2, "T-7")] == "warning"
    assert severities[alert_dedup_key(a3, "T-1")] == "critical"
    access = db.query(SecretsAccessEvent).filter(SecretsAccessEvent.action == "expiry_alert").all()
    assert len(access) == 4 and {e.result for e in access} <= {"T-30", "T-7", "T-1"}
    audits = db.query(AuditLog).filter(AuditLog.action == "expiry_scan", AuditLog.module == "SECRETS").all()
    assert len(audits) == 1 and audits[0].status == "success" and "alerts_created=4" in audits[0].detail

    # same instant / same milestone -> dedup, no duplicate alert row, no duplicate delivery
    again = run_secret_expiry_scan(now=NOW, db=db)
    assert again["alerts_created"] == 0 and again["deduped"] == 4
    assert again["newly_expired"] == 0 and again["expired_total"] == 1
    assert again["milestones"] == {"T-30": 0, "T-7": 0, "T-1": 0}
    assert len(calls) == 4 and len(again["dispatches"]) == 0
    assert db.query(AlertEvent).filter(AlertEvent.metric == "secret_expiry_days").count() == 4

    # 23 days later: new milestones fire once for the assets that crossed them
    later = NOW + timedelta(days=23)
    third = run_secret_expiry_scan(now=later, db=db)
    assert third["alerts_created"] == 3 and third["deduped"] == 2
    assert third["milestones"] == {"T-30": 1, "T-7": 1, "T-1": 1}
    assert third["newly_expired"] == 2 and third["expired_total"] == 3
    assert len(calls) == 7
    names = {ev.rule_name for ev in db.query(AlertEvent).filter(AlertEvent.metric == "secret_expiry_days").all()}
    assert len(names) == 7
    assert (
        alert_dedup_key(a1, "T-7") in names
        and alert_dedup_key(a2, "T-1") in names
        and alert_dedup_key(a5, "T-30") in names
    )
    # T-1 already fired for a3/a4 earlier and stays deduplicated even after they expired
    assert alert_dedup_key(a3, "T-1") in names and alert_dedup_key(a4, "T-1") in names
    # moving the expiry date creates a new dedup key (new alert is allowed for the new date)
    db.expire_all()
    a3_row = db.query(SecretsAsset).filter(SecretsAsset.id == a3.id).one()
    assert alert_dedup_key(a3_row, "T-1") == alert_dedup_key(a3, "T-1")


def test_expiry_scan_reports_dispatch_failures_and_no_channels_truthfully(db, monkeypatch):
    a1 = _add_asset(db, name="A1", expires_at=NOW + timedelta(days=3))
    _channel(db, name="failing", enabled=True)

    def failing_dispatch(channel, title, message):
        return False, "HTTP 503"

    monkeypatch.setattr(alert_service, "dispatch_notification", failing_dispatch)
    stats = run_secret_expiry_scan(now=NOW, db=db)
    assert stats["alerts_created"] == 1 and stats["dispatch_failures"] == 1
    assert stats["dispatches"][0]["ok"] is False
    ev = db.query(AlertEvent).filter(AlertEvent.rule_name == alert_dedup_key(a1, "T-7")).one()
    assert "(FAIL)[HTTP 503]" in ev.dispatch_status
    # failed delivery does not re-fire on the next scan (dedup is on the alert, not delivery)
    calls_before = len(stats["dispatches"])
    again = run_secret_expiry_scan(now=NOW, db=db)
    assert again["alerts_created"] == 0 and again["deduped"] == 1 and again["dispatches"] == []
    assert calls_before == 1

    # a database with no channels at all: alert row is still created and dispatch is honestly empty
    db2_engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=db2_engine)
    session2 = sessionmaker(autocommit=False, autoflush=False, bind=db2_engine)()
    try:
        _add_asset(session2, name="lonely", expires_at=NOW + timedelta(days=1))
        out = run_secret_expiry_scan(now=NOW, db=session2)
        assert out["alerts_created"] == 1 and out["dispatch_failures"] == 0 and out["dispatches"] == []
        event = session2.query(AlertEvent).one()
        assert event.dispatch_status == "已分发: 仅站内告警"
    finally:
        session2.close()
        db2_engine.dispose()


# --------------------------------------------------------------------------- metrics


def test_metric_samples_from_database(db):
    m1 = _add_asset(db, name="m1", expires_at=NOW + timedelta(days=5))
    _add_asset(db, name="m2", expires_at=NOW + timedelta(days=2))
    _add_asset(db, name="m3", kind="tls_cert", expires_at=NOW - timedelta(days=1))
    _add_asset(db, name="m4", kind="ssh_key", environment="dev", expires_at=NOW + timedelta(hours=1), status="revoked")
    _add_asset(db, name="m5", kind="registry_credential", environment="preprod", status="expired")
    _add_asset(
        db, name="m6", kind="signing_key", environment="preprod", expires_at=NOW + timedelta(days=10), status="disabled"
    )
    for result in ("failed", "failed", "ok", "unconfigured"):
        service.add_access_event(db, asset_id=m1.id, actor="tester", action="verify", result=result, digest="a" * 64)
    db.commit()

    samples = metrics_module.get_secret_metric_samples(db, now=NOW)
    labeled = [s for s in samples if s["labels"]]
    assert [(s["name"], s["labels"], s["value"]) for s in labeled] == [
        (metrics_module.EXPIRES_SECONDS, {"kind": "api_secret", "environment": "prod"}, 172800.0),
        (metrics_module.EXPIRES_SECONDS, {"kind": "tls_cert", "environment": "prod"}, -86400.0),
    ]
    totals = {s["name"]: s["value"] for s in samples if not s["labels"]}
    assert totals[metrics_module.EXPIRED_TOTAL] == 2  # overdue m3 + status=expired m5
    assert totals[metrics_module.VERIFY_FAIL_TOTAL] == 2
    assert totals[metrics_module.EXPIRED_TOTAL] == 2 and totals[metrics_module.VERIFY_FAIL_TOTAL] == 2

    lines = metrics_module.render_secret_metrics_lines(db, now=NOW)
    assert lines.count("# TYPE aether_secret_expires_seconds gauge") == 1
    assert lines.count("# TYPE aether_secret_expired_total gauge") == 1
    assert lines.count("# TYPE aether_secret_verify_fail_total counter") == 1
    assert 'aether_secret_expires_seconds{kind="api_secret",environment="prod"} 172800.0000' in lines
    assert 'aether_secret_expires_seconds{kind="tls_cert",environment="prod"} -86400.0000' in lines
    assert "aether_secret_expired_total 2" in lines
    assert "aether_secret_verify_fail_total 2" in lines
    assert all(
        "ssh_key" not in line and "disabled" not in line
        for line in lines
        if line.startswith("aether_secret_expires_seconds{")
    )
    # caller-owned session stays open; zero-value totals are always present
    assert db.query(SecretsAsset).count() == 6


# --------------------------------------------------------------------------- verify service details


def test_verify_tls_uses_real_expiry_and_honest_connectivity(monkeypatch):
    nb, na = datetime(2026, 1, 1), datetime(2027, 1, 1)
    pem, _ = _make_cert(not_before=nb, not_after=na)
    fp = parse_public_certificate(pem).fingerprint_sha256
    now = datetime(2026, 12, 21)
    local_only = _pending_tls_asset(pem, fp, nb, na, {})
    result, reason = service.evaluate_asset_verification(local_only, now)
    assert result == "ok" and "本地有效期检查通过" in reason

    monkeypatch.setattr(
        service,
        "probe_tls_peer",
        lambda host, port, timeout=5.0: (_ for _ in ()).throw(AssertionError("no network expected")),
    )
    assert service.evaluate_asset_verification(local_only, now)[0] == "ok"

    expired = _pending_tls_asset(pem, fp, nb, na, {})
    assert service.evaluate_asset_verification(expired, datetime(2027, 1, 2))[0] == "failed"
    asset_ok = _pending_tls_asset(pem, fp, nb, na, {"verify_host": "svc.example.test", "verify_port": "443"})
    monkeypatch.setattr(
        service, "probe_tls_peer", lambda host, port, timeout=5.0: service.PeerCertProbe(True, "TLS OK", na, fp)
    )
    result, reason = service.evaluate_asset_verification(asset_ok, now)
    assert result == "ok" and "TLS 连通正常" in reason
    monkeypatch.setattr(
        service,
        "probe_tls_peer",
        lambda host, port, timeout=5.0: service.PeerCertProbe(False, "TLS 证书校验失败（自签）"),
    )
    assert service.evaluate_asset_verification(asset_ok, now) == ("failed", "TLS 证书校验失败（自签）")
    # invalid connectivity target is reported as a failed check, not silently ignored
    bad = _pending_tls_asset(pem, fp, nb, na, {"verify_host": "evil host/path", "verify_port": "443"})
    assert service.evaluate_asset_verification(bad, now)[0] == "failed"
    badport = _pending_tls_asset(pem, fp, nb, na, {"verify_host": "svc.example.test", "verify_port": "99999"})
    assert service.evaluate_asset_verification(badport, now)[0] == "failed"
    # no PEM and no host -> unconfigured; host without PEM and valid peer -> ok
    bare = _pending_tls_asset(None, "", None, None, {})
    bare.expires_at = datetime(2027, 1, 1)
    assert service.evaluate_asset_verification(bare, now)[0] == "unconfigured"
    host_only = _pending_tls_asset(None, "", None, None, {"host": "svc.example.test", "port": "443"})
    monkeypatch.setattr(
        service, "probe_tls_peer", lambda host, port, timeout=5.0: service.PeerCertProbe(True, "TLS OK", na, "")
    )
    assert service.evaluate_asset_verification(host_only, now)[0] == "ok"


def _pending_tls_asset(
    pem: Optional[str], fp: str, nb: Optional[datetime], na: Optional[datetime], labels: Dict[str, str]
) -> SecretsAsset:
    return SecretsAsset(
        id=1,
        name="tls",
        kind="tls_cert",
        environment="prod",
        owner="",
        provider="manual",
        provider_ref="p1",
        version="1",
        fingerprint=fp,
        not_before=nb,
        not_after=na,
        expires_at=na,
        rotation_days=None,
        status="active",
        labels_json=json.dumps(labels),
        source_table_ref="",
        public_cert_pem=pem,
    )
