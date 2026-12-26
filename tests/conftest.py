"""Test isolation: every pytest run uses its own throw-away SQLite database.

This module is imported before any test module, so setting the environment here
guarantees `backend.core.config.Settings` and `backend.core.database.engine` point
at a temporary directory instead of the real `data/ops_center.db`.

Never point tests at the production database: it contains encrypted credentials.
"""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_PG_TEST_URL = os.environ.get("OPS_TEST_DATABASE_URL", "").strip()
if _PG_TEST_URL:
    _TEST_DIR = None
    os.environ["OPS_DATABASE_URL"] = _PG_TEST_URL
else:
    _TEST_DIR = Path(tempfile.mkdtemp(prefix="aether_ops_pytest_"))
    _TEST_DB = _TEST_DIR / "ops_center_test.db"
    os.environ["OPS_DATABASE_URL"] = f"sqlite:///{_TEST_DB.as_posix()}"
os.environ["OPS_ENV"] = "test"
os.environ["OPS_SECRET_KEY"] = "pytest-only-secret-key-do-not-use-in-production"
os.environ["OPS_DATA_KEY"] = "pytest-only-data-key-do-not-use-in-production"
os.environ["OPS_ADMIN_USER"] = "admin"
os.environ["OPS_ADMIN_PASS"] = "admin123"
os.environ["OPS_RUN_COLLECTOR"] = "false"
os.environ["OPS_SEED_DEMO"] = "false"
# Several existing suites exercise admin batch/SSH behavior on the seeded local asset.
os.environ["OPS_ALLOW_LOCAL_EXEC"] = "true"
os.environ.pop("OPS_METRICS_TOKEN", None)
if not os.environ.get("OPS_REDIS_URL", "").strip():
    os.environ.pop("OPS_REDIS_URL", None)


def _cleanup() -> None:
    if _TEST_DIR is not None:
        shutil.rmtree(_TEST_DIR, ignore_errors=True)


atexit.register(_cleanup)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "shared_database: explicit integration scenario that opts out of the per-test isolated database",
    )


@pytest.fixture(scope="session", autouse=True)
def seed_legacy_demo_fixtures():
    """Explicit test fixture for suites that exercise the legacy demo dataset.

    Production defaults to a zero-data non-demo install. These pre-existing tests were
    written against the demo dataset, so seed it once into the throw-away test DB with
    DEMO_MODE explicitly on. Dedicated round-4 tests use isolated databases to verify
    the non-demo empty install and the no-reseed guarantee.
    """
    from backend.core.config import settings
    from backend.core.database import SessionLocal, init_db
    from backend.services.seed_service import seed_initial_data

    init_db()
    previous_seed = settings.SEED_DEMO
    settings.SEED_DEMO = True
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
        settings.SEED_DEMO = previous_seed


def _fresh_sqlite_engine(target: Path):
    """Create an empty per-test SQLite engine with production PRAGMAs."""
    from sqlalchemy import create_engine, event

    url = f"sqlite:///{target.as_posix()}"
    engine = create_engine(url, connect_args={"check_same_thread": False}, pool_pre_ping=True)

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            # The Windows sandbox can deny SQLite's on-disk temporary files for
            # large flush/cascade operations; keep test temporaries in memory.
            cursor.execute("PRAGMA temp_store=MEMORY")
        finally:
            cursor.close()

    return engine


@pytest.fixture(autouse=True)
def _transactional_database(request, monkeypatch, tmp_path):
    """Build a fresh migrated/seeded DB per test; integration opts into sharing.

    SQLite tests get a real engine and real commits, not a long outer
    transaction.  This supports nested BEGIN/COMMIT sequences used by alert
    outbox processing and application lifespan migrations. The database is
    disposed after the test, so no committed row can leak into the next test.
    """
    if request.node.get_closest_marker("shared_database") is not None:
        yield
        return

    import backend.core.database as database

    original_session_local = database.SessionLocal
    original_config = dict(original_session_local.kw)
    original_engine = database.engine
    original_settings_url = database.settings.DATABASE_URL
    original_environment_url = os.environ["OPS_DATABASE_URL"]
    if database.is_sqlite:
        isolated_engine = _fresh_sqlite_engine(tmp_path / "isolated.db")
        connection = None
        outer_transaction = None
        monkeypatch.setenv("OPS_DATABASE_URL", str(isolated_engine.url))
        monkeypatch.setattr(database.settings, "DATABASE_URL", str(isolated_engine.url))
    else:
        # OPS_TEST_DATABASE_URL is an explicit external integration setting.
        # Keep using SAVEPOINT-capable transactions there instead of creating
        # or dropping databases on the configured server.
        isolated_engine = original_engine
        connection = original_engine.connect()
        outer_transaction = connection.begin()

    database.SessionLocal.configure(bind=isolated_engine, join_transaction_mode="conditional_savepoint")
    patched_engine_references: list[tuple[object, str]] = []
    for module in tuple(sys.modules.values()):
        if module is None:
            continue
        for name, value in tuple(vars(module).items()):
            if value is original_engine:
                monkeypatch.setattr(module, name, isolated_engine)
                patched_engine_references.append((module, name))
    try:
        if isolated_engine is not original_engine:
            from backend.services.seed_service import seed_initial_data

            previous_seed = database.settings.SEED_DEMO
            try:
                database.init_db()
                database.settings.SEED_DEMO = True
                db = database.SessionLocal()
                try:
                    seed_initial_data(db)
                finally:
                    db.close()
            finally:
                database.settings.SEED_DEMO = previous_seed
        yield
    finally:
        for module, name in patched_engine_references:
            setattr(module, name, original_engine)
        if outer_transaction is not None and outer_transaction.is_active:
            outer_transaction.rollback()
        restore_config = dict(original_config)
        restore_config.setdefault("join_transaction_mode", "conditional_savepoint")
        if database.SessionLocal is not original_session_local:
            monkeypatch.setattr(database, "SessionLocal", original_session_local)
        database.SessionLocal.configure(**restore_config)
        if connection is not None:
            connection.close()
        if isolated_engine is not original_engine:
            database.settings.DATABASE_URL = original_settings_url
            os.environ["OPS_DATABASE_URL"] = original_environment_url
            isolated_engine.dispose()


@pytest.fixture(autouse=True)
def _isolate_upload_storage(tmp_path, monkeypatch):
    """Redirect runtime uploads to each test's tmp_path before app code reads them."""
    from backend.core.config import settings

    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path / "uploads", raising=False)


@pytest.fixture(autouse=True)
def _reset_aggregate_login_limit():
    """Isolate the per-source-IP login budget between tests.

    The limiter intentionally aggregates failures across usernames (password-spray
    defense); without resetting, unrelated tests that exercise failed logins would
    consume the shared TestClient IP budget.
    """
    from backend.core.security import login_ip_limiter

    login_ip_limiter.reset("testclient")
    yield
    login_ip_limiter.reset("testclient")


@pytest.fixture(autouse=True)
def _preserve_demo_operator_state(_transactional_database):
    """Keep the legacy demo operator usable across order-dependent suites.

    The shared session test DB is seeded once with the demo fixture (sre_ops
    active). Starting any TestClient(app) context in non-demo mode runs the
    production account bootstrap, which disables sre_ops because it still uses
    the demo password. Later suites (e.g. test_paas_integration) log in as
    sre_ops without restoring it, so the full-suite result depended on file
    order. Snapshot the flag before each test and restore it afterwards: tests
    that verify the disable behavior still observe it inside their own body.
    """
    from backend.core.database import SessionLocal
    from backend.models.models import User

    db = SessionLocal()
    try:
        row = db.query(User).filter(User.username == "sre_ops").first()
        previous_active = bool(row.is_active) if row is not None else None
    finally:
        db.close()
    yield
    if previous_active is None:
        return
    db = SessionLocal()
    try:
        row = db.query(User).filter(User.username == "sre_ops").first()
        if row is not None and bool(row.is_active) != previous_active:
            row.is_active = previous_active
            db.commit()
    finally:
        db.close()


@pytest.fixture
def isolated_api_factory(tmp_path):
    """Build an in-process FastAPI app on a brand-new migrated SQLite file (never the shared DB)."""
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.api import auth
    from backend.core.config import settings
    from backend.core.database import Base, get_db
    from backend.main import app as _registered_routers  # noqa: F401 - registers every ORM model on Base

    engines = []

    def _factory(*routers):
        index = len(engines)
        db_path = tmp_path / f"isolated_api_{index}.db"
        engine = create_engine(
            f"sqlite:///{db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(bind=engine)
        session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        engines.append(engine)

        def _override_get_db():
            db = session_local()
            try:
                yield db
            finally:
                db.close()

        instance = FastAPI()
        instance.include_router(auth.router, prefix=settings.API_PREFIX)
        for router in routers:
            instance.include_router(router, prefix=settings.API_PREFIX)
        instance.dependency_overrides[get_db] = _override_get_db
        instance.state.test_session = session_local
        return instance, session_local

    yield _factory
    for engine in engines:
        engine.dispose()
