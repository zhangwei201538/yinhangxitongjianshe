"""D-51 platform self-monitoring: boundaries, honest unconfigured probes and alerts."""
from __future__ import annotations

import json
import uuid
from datetime import timedelta

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import NotificationChannel
from backend.services import platform_selfcheck as selfcheck
from backend.services.monitor_service import get_prometheus_metrics_bytes


def _channel(db, prefix: str, config: dict) -> NotificationChannel:
    row = NotificationChannel(
        name=f"{prefix}-{uuid.uuid4().hex[:8]}",
        channel_type="webhook",
        config_json=json.dumps(config),
        enabled=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_backup_freshness_threshold_boundaries_and_malformed_marker():
    now = utc_now()
    exact = utc_iso_z(now - timedelta(hours=25))
    assert selfcheck.evaluate_backup_freshness({"last_success_at": exact}, now)["status"] == "ok"
    stale = utc_iso_z(now - timedelta(hours=25, seconds=1))
    result = selfcheck.evaluate_backup_freshness({"last_success_at": stale}, now)
    assert result["status"] == "failed"
    assert "backup_stale" in result["detail"]
    assert selfcheck.evaluate_backup_freshness(None, now)["status"] == "unconfigured"
    assert selfcheck.evaluate_backup_freshness({"last_success_at": "not-a-time"}, now)["status"] == "failed"
    future = utc_iso_z(now + timedelta(minutes=10))
    assert selfcheck.evaluate_backup_freshness({"last_success_at": future}, now)["status"] == "failed"


def test_disk_watermark_boundary_uses_failed_at_or_above(monkeypatch):
    monkeypatch.setattr(
        selfcheck,
        "disk_usage_snapshot",
        lambda _path=None: {
            "used_percent": 85.0,
            "free_bytes": 100,
            "total_bytes": 1000,
            "used_bytes": 900,
            "path": "/tmp",
        },
    )
    assert selfcheck.probe_disk(85)["status"] == "failed"
    monkeypatch.setattr(
        selfcheck,
        "disk_usage_snapshot",
        lambda _path=None: {
            "used_percent": 84.9999,
            "free_bytes": 101,
            "total_bytes": 1000,
            "used_bytes": 899,
            "path": "/tmp",
        },
    )
    assert selfcheck.probe_disk(85)["status"] == "ok"
    monkeypatch.setattr(
        selfcheck,
        "disk_usage_snapshot",
        lambda _path=None: {
            "used_percent": 75.0,
            "free_bytes": 250,
            "total_bytes": 1000,
            "used_bytes": 750,
            "path": "/tmp",
        },
    )
    assert selfcheck.probe_disk(75)["status"] == "failed"


def test_unconfigured_probes_are_honest_and_do_not_fake_health(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(selfcheck, "platform_alert_channels", lambda _db: [])
    # The shared test database is deliberately tampered by unrelated audit-chain
    # suites; probe_audit has its own isolated test below.
    monkeypatch.setattr(
        selfcheck, "probe_audit", lambda _db: selfcheck._probe("ok", "isolated_stub", checked=1)
    )
    assert selfcheck.probe_redis()["status"] == "unconfigured"
    assert selfcheck.probe_lease(None)["status"] == "unconfigured"
    db = SessionLocal()
    try:
        report = selfcheck.run_platform_selfcheck(db=db, lease_ok=None)
    finally:
        db.close()
    assert report["probes"]["redis"]["status"] == "unconfigured"
    assert report["probes"]["backup"]["status"] == "unconfigured"
    assert report["probes"]["scheduler_lease"]["status"] == "unconfigured"
    assert report["probes"]["database"]["status"] == "ok"
    assert report["probes"]["audit_chain"]["status"] == "ok"
    assert report["ok"] is True
    persisted = selfcheck.read_selfcheck_state(tmp_path / "uploads" / selfcheck.SELFCHECK_STATE_FILENAME)
    assert persisted is not None and persisted["checked_at"].endswith("Z")


def test_redis_configured_but_client_unavailable_is_failed(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:6379/0")
    import backend.core.state_store as state_store

    monkeypatch.setattr(state_store, "get_redis_client", lambda: None)
    assert selfcheck.probe_redis()["status"] == "failed"


def test_platform_alerts_filter_requires_explicit_true_and_enabled():
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:8]
    rows = [
        _channel(db, f"selfcheck-on-{suffix}", {"platform_alerts": True}),
        _channel(db, f"selfcheck-false-{suffix}", {"platform_alerts": False}),
        _channel(db, f"selfcheck-missing-{suffix}", {}),
        _channel(db, f"selfcheck-string-{suffix}", {"platform_alerts": "true"}),
    ]
    disabled = _channel(db, f"selfcheck-disabled-{suffix}", {"platform_alerts": True})
    disabled.enabled = False
    db.commit()
    try:
        selected = selfcheck.platform_alert_channels(db)
        selected_ids = {row.id for row in selected}
        assert rows[0].id in selected_ids
        assert all(row.id not in selected_ids for row in (*rows[1:], disabled))
    finally:
        db.query(NotificationChannel).filter(NotificationChannel.id.in_([*[r.id for r in rows], disabled.id])).delete(
            synchronize_session=False
        )
        db.commit()
        db.close()


def test_platform_alert_dedup_recovery_and_notify_on_resolve(monkeypatch):
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:8]
    a = _channel(db, f"selfcheck-a-{suffix}", {"platform_alerts": True})
    b = _channel(
        db,
        f"selfcheck-b-{suffix}",
        {"platform_alerts": True, "notify_on_resolve": False},
    )
    c = _channel(db, f"selfcheck-c-{suffix}", {"webhook_url": "https://example.invalid/no-opt-in"})
    calls: list[tuple[str, str]] = []

    def fake_dispatch(channel, title, message):
        calls.append((channel.name, title))
        return True, "HTTP 200"

    # The channel selector is tested separately; pass only opted-in channels here.
    monkeypatch.setattr(selfcheck, "platform_alert_channels", lambda _db: [a, b])
    monkeypatch.setattr(selfcheck, "dispatch_notification", fake_dispatch)
    now = utc_now()
    failing = {
        "database": {"status": "failed", "detail": "roundtrip_failed:OperationalError"},
        "disk": {"status": "ok", "detail": "ok"},
    }
    active = selfcheck._dispatch_platform_alerts(db, failing, {}, now)
    key = "platform_selfcheck:database"
    assert set(active) == {key}
    assert len(calls) == 2
    assert all("平台告警" in title for _name, title in calls)
    assert sorted(active[key]["notified_channel_ids"]) == sorted([a.id, b.id])

    # Same uninterrupted failure is deduplicated across runs.
    active = selfcheck._dispatch_platform_alerts(db, failing, {"alerts": active}, now + timedelta(minutes=1))
    assert len(calls) == 2
    assert key in active

    healthy = {"database": {"status": "ok", "detail": "ok"}, "disk": {"status": "ok", "detail": "ok"}}
    active = selfcheck._dispatch_platform_alerts(db, healthy, {"alerts": active}, now + timedelta(minutes=2))
    assert active == {}
    # Only channel A opted into recovery notifications.
    assert len(calls) == 3
    assert calls[-1][0] == a.name and "[已恢复]" in calls[-1][1]

    # After recovery a new failure is a new incident and notifies again.
    active = selfcheck._dispatch_platform_alerts(db, failing, {"alerts": active}, now + timedelta(minutes=3))
    assert len(calls) == 5 and key in active
    db.query(NotificationChannel).filter(
        NotificationChannel.id.in_([a.id, b.id, c.id])
    ).delete(synchronize_session=False)
    db.commit()
    db.close()


def test_metrics_render_selfcheck_backup_and_evidence_directory_bytes(monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir(parents=True)
    recordings = tmp_path / "recordings"
    archives = tmp_path / "archives"
    (recordings / "nested").mkdir(parents=True)
    (archives / "nested").mkdir(parents=True)
    (recordings / "nested" / "session.cast").write_bytes(b"a" * 123)
    (archives / "nested" / "bundle.zip").write_bytes(b"b" * 45)
    monkeypatch.setattr(settings, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(settings, "SSH_RECORDING_DIR", recordings)
    monkeypatch.setattr(settings, "COMPLIANCE_ARCHIVE_DIR", archives)
    now = utc_now()
    (uploads / selfcheck.BACKUP_STATE_FILENAME).write_text(
        json.dumps({"last_success_at": utc_iso_z(now - timedelta(hours=2))}), encoding="utf-8"
    )
    monkeypatch.setattr(selfcheck, "platform_alert_channels", lambda _db: [])
    monkeypatch.setattr(
        selfcheck, "probe_audit", lambda _db: selfcheck._probe("ok", "isolated_stub", checked=1)
    )
    db = SessionLocal()
    try:
        report = selfcheck.run_platform_selfcheck(db=db, now=now, lease_ok=True)
    finally:
        db.close()
    assert report["ok"] is True
    rendered = "\n".join(selfcheck.render_platform_selfcheck_metrics(now=now))
    assert "aether_platform_selfcheck_up 1" in rendered
    assert "aether_audit_chain_ok 1" in rendered
    assert 'aether_platform_disk_free_bytes{dir="uploads"}' in rendered
    assert "aether_backup_age_seconds 7200.000" in rendered
    from backend.services.storage_usage import render_storage_dir_metrics

    storage_rendered = "\n".join(render_storage_dir_metrics())
    assert 'aether_dir_bytes{dir="ssh_recordings"} 123' in storage_rendered
    assert 'aether_dir_bytes{dir="compliance_archives"} 45' in storage_rendered
    # The shared exporter used by /metrics and every subsystem carries the same samples.
    exported = get_prometheus_metrics_bytes().decode("utf-8")
    assert "aether_platform_selfcheck_up 1" in exported
    assert 'aether_dir_bytes{dir="compliance_archives"} 45' in exported


def test_audit_probe_reuses_verifier_and_detects_tampering(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.core.database import Base
    from backend.models.models import AuditLog
    from backend.services.audit_service import record_audit

    engine = create_engine(
        f"sqlite:///{(tmp_path / 'selfcheck-audit.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = Session()
    try:
        record_audit(db, "admin", "TEST", "SELFCHECK_OK", detail="original")
        assert selfcheck.probe_audit(db)["status"] == "ok"
        row = db.query(AuditLog).filter(AuditLog.action == "SELFCHECK_OK").one()
        row.detail = "tampered"
        db.commit()
        failed = selfcheck.probe_audit(db)
        assert failed["status"] == "failed"
        assert failed["first_break_id"] == row.id
    finally:
        db.close()
        engine.dispose()
