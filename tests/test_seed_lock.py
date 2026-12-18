"""D-12: first-start seed lock, migration numbering and demo data_source fields."""

import threading

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from backend.core.config import settings
from backend.core.database import Base
from backend.core.migrations import run_migrations
from backend.infra_ops.router import infra_overview
from backend.infra_ops.seed import seed_infra_demo
from backend.models.infra_ops import InfraCluster, InfraHost
from backend.models.models import AlertRule, NotificationChannel, ServerAsset
from backend.models.obs_collab import ObsAlertRule
from backend.obs_collab.router import obs_overview
from backend.obs_collab.seed import seed_obs_demo
from backend.services.seed_service import seed_initial_data


def _engine(tmp_path, name="seed.db", threaded=False):
    kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}} if threaded else {}
    engine = create_engine(f"sqlite:///{(tmp_path / name).as_posix()}", **kwargs)
    Base.metadata.create_all(engine)
    return engine


def test_two_threads_seed_initial_data_produce_exactly_one_dataset(tmp_path, monkeypatch):
    engine = _engine(tmp_path, threaded=True)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    errors = []
    barrier = threading.Barrier(2)

    def worker():
        db = Session()
        try:
            barrier.wait()
            seed_initial_data(db)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    db = Session()
    try:
        assert db.query(ServerAsset).count() == 10
        assert db.query(NotificationChannel).count() == 4
        assert db.query(AlertRule).count() == 5
        assert db.query(InfraHost).count() == 18
        assert db.query(ObsAlertRule).count() == 8
    finally:
        db.close()


def test_migrations_21_and_22_are_applied_once_and_add_columns(tmp_path):
    engine = _engine(tmp_path, "mig.db")
    first = run_migrations(engine)
    assert 21 in first and 22 in first
    assert [v for v in first if v in (21, 22)] == [21, 22]
    second = run_migrations(engine)
    assert second == []
    cols = {c["name"] for c in inspect(engine).get_columns("audit_logs")}
    assert {"prev_hash", "entry_hash"} <= cols
    assert inspect(engine).has_table("audit_chain_head") and inspect(engine).has_table("ops_seed_lock")


def test_overview_data_source_seeded_demo_then_mixed(tmp_path):
    engine = _engine(tmp_path, "overview.db")
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = Session()
    try:
        infra = infra_overview(cluster_id=None, db=db, _user=None)
        assert infra["data_source"] == "live" and infra["demo_seeded"] is False
        seed_infra_demo(db)
        infra = infra_overview(cluster_id=None, db=db, _user=None)
        assert infra["data_source"] == "seeded_demo" and infra["demo_seeded"] is True
        cluster = db.query(InfraCluster).filter(InfraCluster.code == "CL-CORE").first()
        db.add(InfraHost(cluster_id=cluster.id, hostname="real-production-01", ip="10.88.0.1", port=22))
        db.commit()
        infra = infra_overview(cluster_id=None, db=db, _user=None)
        assert infra["data_source"] == "mixed" and infra["demo_seeded"] is True
        obs = obs_overview(db=db, _user=None)
        assert obs["data_source"] == "live" and obs["demo_seeded"] is False
        seed_obs_demo(db)
        obs = obs_overview(db=db, _user=None)
        assert obs["data_source"] == "seeded_demo" and obs["demo_seeded"] is True
        db.add(ObsAlertRule(code="R-REAL-001", name="真实生产规则", target="CBS", metric="cpu", threshold=90))
        db.commit()
        obs = obs_overview(db=db, _user=None)
        assert obs["data_source"] == "mixed" and obs["demo_seeded"] is True
    finally:
        db.close()
