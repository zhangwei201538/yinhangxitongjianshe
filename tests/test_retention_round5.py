"""D-56 retention boundaries: new tables bounded, chain and WORM evidence excluded."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.config import settings
from backend.core.database import Base
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import InboxReadReceipt
from backend.models.models import AuditLog
from backend.models.obs_collab import ObsIncident, ObsIncidentTimeline
from backend.models.pam import PrivilegeGrant
from backend.services import audit_service as audit_module
from backend.services import retention_service
from backend.services.audit_service import record_audit, verify_audit_chain
from backend.services.storage_usage import directory_size_bytes


def _session(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'retention-round5.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False), engine


def _grant(no: str, *, status: str, expires_at: datetime) -> PrivilegeGrant:
    return PrivilegeGrant(
        request_no=no,
        applicant="alice",
        asset_id=1,
        asset_name="host",
        operation="shell",
        reason="retention-test",
        duration_minutes=60,
        high_risk=True,
        status=status,
        expires_at=expires_at,
    )


def test_retention_new_policies_and_evidence_exclusions(monkeypatch, tmp_path):
    Session, engine = _session(tmp_path)
    now = utc_now()
    archives = tmp_path / "archives"
    recordings = tmp_path / "recordings"
    archives.mkdir()
    recordings.mkdir()
    worm = archives / "bundle.zip"
    recording = recordings / "session.cast"
    worm.write_bytes(b"W" * 17)
    recording.write_bytes(b"R" * 23)
    monkeypatch.setattr(settings, "AUDIT_RETENTION_DAYS", 30)
    monkeypatch.setattr(settings, "ALERT_EVENT_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "BATCH_RESULT_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "INBOX_RECEIPT_RETENTION_DAYS", 30)
    monkeypatch.setattr(settings, "PAM_GRANT_RETENTION_DAYS", 30)
    monkeypatch.setattr(settings, "MAX_LOG_ENTRIES", 3)
    monkeypatch.setattr(settings, "COMPLIANCE_ARCHIVE_DIR", archives)
    monkeypatch.setattr(settings, "SSH_RECORDING_DIR", recordings)
    monkeypatch.setattr(retention_service, "utc_now", lambda: now)
    db = Session()
    try:
        old = now - timedelta(days=60)
        recent = now - timedelta(days=1)
        # New inbox receipts: only stale read markers are removed.
        db.add_all(
            [
                InboxReadReceipt(username="u", item_id="old", read_at=old),
                InboxReadReceipt(username="u", item_id="new", read_at=recent),
            ]
        )
        # PAM: stale terminal grants are removed; active/pending/recent rows survive.
        db.add_all(
            [
                _grant("old-expired", status="expired", expires_at=old),
                _grant("old-rejected", status="rejected", expires_at=old),
                _grant("old-revoked", status="revoked", expires_at=old),
                _grant("old-active", status="active", expires_at=old),
                _grant("old-pending", status="pending", expires_at=old),
                _grant("recent-expired", status="expired", expires_at=recent),
            ]
        )
        incident = ObsIncident(code="INC-RET-1", title="retention")
        db.add(incident)
        db.flush()
        db.add_all([ObsIncidentTimeline(incident_id=incident.id, text=f"t{i}", created_at=old) for i in range(5)])
        # Legacy unhashed rows must precede the hash chain (a chain cannot start after an
        # unhashed suffix); chain rows are never removed even when stale.
        db.add(AuditLog(username="legacy", module="OLD", action="OLD_UNHASHED", created_at=old))
        db.flush()
        monkeypatch.setattr(audit_module, "utc_now", lambda: old)
        for i in range(2):
            record_audit(db, "admin", "TEST", f"KEEP_{i}", detail=f"d{i}")
        monkeypatch.setattr(audit_module, "utc_now", lambda: now)
        db.commit()
        before_chain = verify_audit_chain(db)
        assert before_chain["ok"] is True

        result = retention_service.purge_old_data(db)
        assert result["inbox_receipts"] == 1
        assert result["pam_grants"] == 3
        assert result["obs_incident_timeline"] == 2
        assert result["audit_logs"] == 1
        assert [row.item_id for row in db.query(InboxReadReceipt).all()] == ["new"]
        assert {row.request_no for row in db.query(PrivilegeGrant).all()} == {
            "old-active",
            "old-pending",
            "recent-expired",
        }
        kept_timeline = db.query(ObsIncidentTimeline).order_by(ObsIncidentTimeline.id.asc()).all()
        assert [row.text for row in kept_timeline] == ["t2", "t3", "t4"]
        assert db.query(AuditLog).filter(AuditLog.entry_hash.isnot(None)).count() == 2
        assert verify_audit_chain(db)["ok"] is True
        # WORM archives and SSH recordings are evidence, never touched by retention.
        assert worm.read_bytes() == b"W" * 17
        assert recording.read_bytes() == b"R" * 23
        assert directory_size_bytes(archives) == 17
        assert directory_size_bytes(recordings) == 23
    finally:
        db.close()
        engine.dispose()


def test_retention_zero_disables_new_policies(monkeypatch, tmp_path):
    Session, engine = _session(tmp_path)
    now = utc_now()
    old = now - timedelta(days=999)
    monkeypatch.setattr(settings, "AUDIT_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "ALERT_EVENT_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "BATCH_RESULT_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "INBOX_RECEIPT_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "PAM_GRANT_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "MAX_LOG_ENTRIES", 0)
    monkeypatch.setattr(retention_service, "utc_now", lambda: now)
    db = Session()
    try:
        db.add(InboxReadReceipt(username="u", item_id="old", read_at=old))
        db.add(_grant("old-expired", status="expired", expires_at=old))
        incident = ObsIncident(code="INC-RET-0", title="disabled")
        db.add(incident)
        db.flush()
        db.add_all([ObsIncidentTimeline(incident_id=incident.id, text="keep", created_at=old) for _ in range(4)])
        db.commit()
        result = retention_service.purge_old_data(db)
        assert result["inbox_receipts"] == 0
        assert result["pam_grants"] == 0
        assert result["obs_incident_timeline"] == 0
        assert db.query(InboxReadReceipt).count() == 1
        assert db.query(PrivilegeGrant).count() == 1
        assert db.query(ObsIncidentTimeline).count() == 4
    finally:
        db.close()
        engine.dispose()


def test_directory_size_handles_missing_and_nested_files(tmp_path):
    assert directory_size_bytes(tmp_path / "does-not-exist") == 0
    root = tmp_path / "nested"
    (root / "a" / "b").mkdir(parents=True)
    (root / "top.bin").write_bytes(b"x" * 7)
    (root / "a" / "b" / "deep.bin").write_bytes(b"y" * 11)
    assert directory_size_bytes(root) == 18
