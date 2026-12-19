from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

from backend.core.config import settings

is_sqlite = settings.DATABASE_URL.startswith("sqlite")
connect_args = {"check_same_thread": False} if is_sqlite else {}

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
)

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
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    import backend.models.models  # noqa: F401
    import backend.models.bank_platform  # noqa: F401
    import backend.aam_portal.models  # noqa: F401
    import backend.models.infra_ops  # noqa: F401
    import backend.models.obs_collab  # noqa: F401
    import backend.itsm_hub.models  # noqa: F401
    import backend.models.pam  # noqa: F401
    import backend.qa_gate.models  # noqa: F401
    from backend.core.migrations import run_migrations

    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
