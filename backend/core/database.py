import contextlib
import os
import threading
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from backend.core.config import settings

_SCHEMA_INIT_THREAD_LOCK = threading.Lock()


@contextlib.contextmanager
def _sqlite_schema_init_lock():
    """Serialize DDL without putting create_all inside BEGIN IMMEDIATE."""
    database = make_url(settings.DATABASE_URL).database
    if not database or database == ":memory:":
        yield
        return
    lock_path = Path(database).resolve().with_suffix(".schema-init.lock")
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def build_engine_options(database_url: str) -> dict:
    """Build connection-pool and timeout settings for SQLite or a networked RDBMS."""
    is_sqlite = database_url.startswith("sqlite")
    options: dict = {
        "connect_args": {"check_same_thread": False} if is_sqlite else {},
        "pool_pre_ping": True,
    }
    if not is_sqlite:
        # Production pools are bounded and recycle stale connections; every PostgreSQL
        # connection gets a statement timeout so a runaway query cannot pin a worker.
        options.update(
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_recycle=settings.DB_POOL_RECYCLE,
            pool_timeout=settings.DB_POOL_TIMEOUT,
        )
        if database_url.startswith(("postgresql", "postgres")):
            options["connect_args"] = {
                "options": f"-c statement_timeout={int(settings.DB_STATEMENT_TIMEOUT_MS)}",
            }
    return options


is_sqlite = settings.DATABASE_URL.startswith("sqlite")
engine_options = build_engine_options(settings.DATABASE_URL)
engine = create_engine(settings.DATABASE_URL, **engine_options)

if is_sqlite:

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Typed declarative base so ``Mapped[...]`` models can be statically checked."""


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    import backend.aam_portal.models  # noqa: F401
    import backend.bank_governance.models  # noqa: F401
    import backend.domain_events.models  # noqa: F401
    import backend.dr_bcm.models  # noqa: F401
    import backend.itsm_hub.models  # noqa: F401
    import backend.itsm_hub.mvp_models  # noqa: F401
    import backend.master_data.models  # noqa: F401
    import backend.models.bank_platform  # noqa: F401
    import backend.models.infra_ops  # noqa: F401
    import backend.models.models  # noqa: F401
    import backend.models.obs_collab  # noqa: F401
    import backend.models.pam  # noqa: F401
    import backend.notification_center.models  # noqa: F401
    import backend.obs_collab.handover  # noqa: F401
    import backend.qa_gate.models  # noqa: F401
    import backend.secrets_center.models  # noqa: F401
    import backend.service_portal.models  # noqa: F401
    import backend.workflow.models  # noqa: F401
    from backend.core.migrations import _apply_pending, migration_connection, run_migrations

    if engine.dialect.name == "sqlite":
        with _SCHEMA_INIT_THREAD_LOCK, _sqlite_schema_init_lock():
            Base.metadata.create_all(bind=engine)
            run_migrations(engine)
    else:
        with migration_connection(engine) as conn:
            Base.metadata.create_all(bind=conn)
            _apply_pending(conn)
