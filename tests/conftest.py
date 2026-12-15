"""Test isolation: every pytest run uses its own throw-away SQLite database.

This module is imported before any test module, so setting the environment here
guarantees `backend.core.config.Settings` and `backend.core.database.engine` point
at a temporary directory instead of the real `data/ops_center.db`.

Never point tests at the production database: it contains encrypted credentials.
"""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

_TEST_DIR = Path(tempfile.mkdtemp(prefix="aether_ops_pytest_"))
_TEST_DB = _TEST_DIR / "ops_center_test.db"

os.environ["OPS_DATABASE_URL"] = f"sqlite:///{_TEST_DB.as_posix()}"
os.environ["OPS_SECRET_KEY"] = "pytest-only-secret-key-do-not-use-in-production"
os.environ["OPS_DATA_KEY"] = "pytest-only-data-key-do-not-use-in-production"
os.environ["OPS_ADMIN_USER"] = "admin"
os.environ["OPS_ADMIN_PASS"] = "admin123"
os.environ["OPS_RUN_COLLECTOR"] = "false"
os.environ["OPS_DEMO_MODE"] = "false"
# Several existing suites exercise admin batch/SSH behavior on the seeded local asset.
os.environ["OPS_ALLOW_LOCAL_EXEC"] = "true"
os.environ.pop("OPS_METRICS_TOKEN", None)
os.environ.pop("OPS_REDIS_URL", None)


def _cleanup() -> None:
    shutil.rmtree(_TEST_DIR, ignore_errors=True)


atexit.register(_cleanup)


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
    previous_demo = settings.DEMO_MODE
    settings.DEMO_MODE = True
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
        settings.DEMO_MODE = previous_demo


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

