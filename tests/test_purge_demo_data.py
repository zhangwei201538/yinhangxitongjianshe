"""D-7: demo purge tool dry-run/execute protection and idempotency (temp SQLite only)."""

import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.config import settings
from backend.core.database import Base
from backend.models.bank_platform import Application
from backend.models.models import AlertRule, AuditLog, NotificationChannel, ServerAsset, SystemLog
from backend.scripts import purge_demo_data
from backend.services.seed_service import DEMO_ASSET_HOSTNAMES, seed_initial_data


def _seeded_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'purge.db').as_posix()}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = Session()
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    seed_initial_data(db)
    db.add_all(
        [
            ServerAsset(
                hostname="aws", ip="10.250.0.9", port=22, ssh_user="ops", auth_type="simulated", group_name="真实资产"
            ),
            Application(code="boke", name="博科真实应用", created_by="admin"),
            AlertRule(name="真实生产规则", metric="cpu_usage", operator=">=", threshold=99),
            SystemLog(
                hostname="aws", service="real", level="INFO", message="[DEMO-DATA] demo marker row", source="test"
            ),
            SystemLog(hostname="aws", service="real", level="INFO", message="真实业务日志", source="test"),
        ]
    )
    db.commit()
    return db, Session


def test_dry_run_keeps_everything_and_execute_removes_only_demo_rows(tmp_path, monkeypatch):
    db, Session = _seeded_db(tmp_path, monkeypatch)
    try:
        before_assets = db.query(ServerAsset).count()
        dry = purge_demo_data.purge_demo_data(db, include_infra=True, include_obs=True, execute=False)
        assert dry["dry_run"] is True and dry["total"] > 0
        assert db.query(ServerAsset).count() == before_assets
        assert db.query(ServerAsset).filter(ServerAsset.hostname.in_(DEMO_ASSET_HOSTNAMES)).count() == 10
        result = purge_demo_data.purge_demo_data(db, include_infra=True, include_obs=True, execute=True)
        assert result["dry_run"] is False
        assert db.query(ServerAsset).filter(ServerAsset.hostname.in_(DEMO_ASSET_HOSTNAMES)).count() == 0
        assert db.query(ServerAsset).filter(ServerAsset.hostname == "aws").count() == 1
        assert db.query(Application).filter(Application.code == "boke").count() == 1
        assert db.query(NotificationChannel).count() == 0
        assert db.query(AlertRule).filter(AlertRule.name == "真实生产规则").count() == 1
        assert db.query(AlertRule).count() == 1
        assert db.query(SystemLog).filter(SystemLog.message.like("%[DEMO-DATA]%")).count() == 0
        assert db.query(SystemLog).filter(SystemLog.message == "真实业务日志").count() == 1
        audit = db.query(AuditLog).filter(AuditLog.action == "DEMO_DATA_PURGED").order_by(AuditLog.id.desc()).first()
        assert audit is not None
        detail = json.loads(audit.detail)
        assert detail["server_assets"] == 10 and detail["infra_hosts"] > 0 and detail["obs_alert_rules"] > 0
        # Second run is idempotent: all counts are zero and real data remains.
        second = purge_demo_data.purge_demo_data(db, include_infra=True, include_obs=True, execute=True)
        assert second["total"] == 0
        assert db.query(ServerAsset).filter(ServerAsset.hostname == "aws").count() == 1
        assert db.query(Application).filter(Application.code == "boke").count() == 1
    finally:
        db.close()


def test_cli_requires_database_url_dry_run_default_and_yes_flag(tmp_path, monkeypatch):
    db, Session = _seeded_db(tmp_path, monkeypatch)
    try:
        before = db.query(ServerAsset).count()
        monkeypatch.setenv("OPS_DATABASE_URL", "sqlite:///explicit-temp.db")
        import backend.core.database as database

        monkeypatch.setattr(database, "SessionLocal", lambda: Session())
        assert purge_demo_data.main([]) == 0
        check = Session()
        try:
            assert check.query(ServerAsset).count() == before
        finally:
            check.close()
        monkeypatch.delenv("OPS_DATABASE_URL", raising=False)
        assert purge_demo_data.main([]) == 2
    finally:
        db.close()
