import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy import create_engine, text

from backend.core import migrations
from backend.core.migrations import add_column_if_missing, column_exists, run_migrations

ROOT = Path(__file__).resolve().parent.parent


def test_concurrent_process_initialization_is_serialized(tmp_path):
    database = tmp_path / "init-race.db"
    env = {
        **os.environ,
        "OPS_DATABASE_URL": f"sqlite:///{database.as_posix()}",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    command = [sys.executable, "-c", "from backend.core.database import init_db; init_db()"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: subprocess.run(command, cwd=ROOT, env=env, capture_output=True), range(2)))
    assert [result.returncode for result in results] == [0, 0], [
        (result.stdout, result.stderr) for result in results
    ]
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT MAX(version) FROM schema_migrations")).scalar_one() == 40


def _engine():
    # StaticPool-less in-memory SQLite needs a single shared connection
    from sqlalchemy.pool import StaticPool

    return create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})


def _prepare(engine):
    with engine.begin() as c:
        c.execute(text("CREATE TABLE metric_snapshots (id INTEGER PRIMARY KEY, asset_id INTEGER)"))
        c.execute(text("CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, module VARCHAR(32), created_at DATETIME)"))
        c.execute(text("CREATE TABLE alert_rules (id INTEGER PRIMARY KEY, name VARCHAR(128))"))


def test_migrations_apply_once_and_are_idempotent():
    eng = _engine()
    _prepare(eng)
    first = run_migrations(eng)
    assert first == [v for v, _, _ in migrations.MIGRATIONS]
    assert first[-1] == 40
    assert len(first) == 40
    assert run_migrations(eng) == []  # nothing pending the second time
    with eng.connect() as c:
        idx = {r[0] for r in c.execute(text("SELECT name FROM sqlite_master WHERE type='index'"))}
        assert "ix_metric_snapshots_asset_id_id" in idx
        assert column_exists(c, "alert_rules", "for_seconds")
        assert c.execute(text("SELECT COUNT(*) FROM schema_migrations")).scalar() == len(migrations.MIGRATIONS)


def test_release_audit_scope_migrations_copy_legacy_rows():
    eng = _engine()
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE release_audit_assets ("
                "id INTEGER PRIMARY KEY, category VARCHAR(32), service_name VARCHAR(128), "
                "item_key VARCHAR(256), item_value TEXT, status VARCHAR(32), updated_at DATETIME)"
            )
        )
        c.execute(
            text(
                "CREATE TABLE release_audit_asset_history ("
                "id INTEGER PRIMARY KEY, asset_id INTEGER, old_category VARCHAR(32), "
                "old_service_name VARCHAR(128), old_item_key VARCHAR(256), old_item_value TEXT, "
                "old_status VARCHAR(32), new_category VARCHAR(32), new_service_name VARCHAR(128), "
                "new_item_key VARCHAR(256), new_item_value TEXT, new_status VARCHAR(32), changed_at DATETIME)"
            )
        )
        c.execute(
            text(
                "CREATE TABLE release_audit_env_assets (id INTEGER PRIMARY KEY, category VARCHAR(32), "
                "service_name VARCHAR(128), release_date VARCHAR(10), item_key VARCHAR(256), "
                "item_value TEXT, status VARCHAR(32), updated_at DATETIME)"
            )
        )
        c.execute(
            text(
                "CREATE TABLE release_audit_env_history (id INTEGER PRIMARY KEY, asset_id INTEGER, "
                "old_category VARCHAR(32), old_service_name VARCHAR(128), old_release_date VARCHAR(10), "
                "old_item_key VARCHAR(256), old_item_value TEXT, old_status VARCHAR(32), "
                "new_category VARCHAR(32), new_service_name VARCHAR(128), new_release_date VARCHAR(10), "
                "new_item_key VARCHAR(256), new_item_value TEXT, new_status VARCHAR(32), changed_at DATETIME)"
            )
        )
        c.execute(text("CREATE TABLE release_audit_pipelines (id INTEGER PRIMARY KEY, commit_id VARCHAR(64))"))
        c.execute(text("CREATE TABLE release_audit_runs (id INTEGER PRIMARY KEY, service_name VARCHAR(128))"))
        c.execute(
            text(
                "INSERT INTO release_audit_assets VALUES "
                "(1, 'cmc_etcd', 'legacy-app', 'some.key', '1', 'healthy', '2026-01-01 00:00:00')"
            )
        )
        c.execute(
            text(
                "INSERT INTO release_audit_asset_history VALUES "
                "(1, 1, 'cmc_etcd', 'legacy-app', 'some.key', '0', 'healthy', "
                "'cmc_etcd', 'legacy-app', 'some.key', '1', 'healthy', '2026-01-01 00:00:00')"
            )
        )
        migrations._m008_release_audit_scoped_assets(c)
        migrations._m009_release_date_columns(c)
        assert c.execute(text("SELECT COUNT(*) FROM release_audit_env_assets")).scalar() == 1
        assert c.execute(text("SELECT release_date FROM release_audit_env_assets")).scalar() == ""
        assert c.execute(text("SELECT COUNT(*) FROM release_audit_env_history")).scalar() == 1
        assert column_exists(c, "release_audit_pipelines", "release_date")
        assert column_exists(c, "release_audit_runs", "release_date")


def test_v32_aam_governance_tables_are_created_when_missing():
    eng = _engine()
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE schema_migrations ("
                "version INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL, applied_at VARCHAR(40) NOT NULL)"
            )
        )
        for version in range(1, 32):
            c.execute(
                text("INSERT INTO schema_migrations (version, name, applied_at) VALUES (:v, :n, :t)"),
                {"v": version, "n": f"preexisting_{version}", "t": "2026-01-01T00:00:00+00:00"},
            )

    expected_tables = {
        "aam_dual_control_challenges",
        "aam_password_policy_states",
        "aam_user_profiles",
        "aam_approval_delegations",
        "aam_governance_policies",
    }
    with eng.connect() as c:
        inspector = migrations.inspect(c)
        assert all(not inspector.has_table(table) for table in expected_tables)

    applied = run_migrations(eng)
    # A database already at v31 now receives the complete pending suffix.
    assert applied == [32, 33, 34, 35, 36, 37, 38, 39, 40]

    with eng.connect() as c:
        inspector = migrations.inspect(c)
        assert all(inspector.has_table(table) for table in expected_tables)
        assert c.execute(text("SELECT COUNT(*) FROM schema_migrations WHERE version=32")).scalar() == 1
        # The step creates missing tables only; it does not seed demo/business data.
        assert c.execute(text("SELECT COUNT(*) FROM aam_governance_policies")).scalar() == 0
    assert run_migrations(eng) == []  # re-running on a fully populated database is a no-op


def test_v32_aam_governance_tables_are_idempotent_when_tables_exist():
    eng = _engine()
    _prepare(eng)
    run_migrations(eng)
    with eng.begin() as c:
        migrations._m032_aam_governance_and_dual_control_tables(c)
        migrations._m032_aam_governance_and_dual_control_tables(c)


def test_failed_migration_is_not_recorded_and_is_retried(monkeypatch):
    eng = _engine()
    _prepare(eng)

    def boom(conn):
        conn.execute(text("CREATE TABLE half_done (x INTEGER)"))
        raise RuntimeError("fail")

    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS + [(99, "boom", boom)])
    try:
        run_migrations(eng)
        raise AssertionError("expected failure")
    except RuntimeError:
        pass
    with eng.connect() as c:
        # the failed step must not be recorded, so it is retried on next start
        assert c.execute(text("SELECT COUNT(*) FROM schema_migrations WHERE version=99")).scalar() == 0


def test_batch_job_result_asset_index_is_created_idempotently():
    eng = _engine()
    _prepare(eng)
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE batch_job_results ("
                "id INTEGER PRIMARY KEY, job_id INTEGER, asset_id INTEGER)"
            )
        )
        c.execute(text("CREATE INDEX ix_batch_job_results_asset_id ON batch_job_results (asset_id)"))
    run_migrations(eng)
    # Re-running the step against an existing index must not fail.
    with eng.begin() as c:
        migrations._m006_batch_job_result_asset_index(c)
    with eng.connect() as c:
        idx = {r[0] for r in c.execute(text("SELECT name FROM sqlite_master WHERE type='index'"))}
        assert "ix_batch_job_results_asset_id" in idx


def test_add_column_if_missing_helper():
    eng = _engine()
    _prepare(eng)
    with eng.begin() as c:
        assert not column_exists(c, "audit_logs", "extra")
        add_column_if_missing(c, "audit_logs", "extra", "VARCHAR(10)")
        add_column_if_missing(c, "audit_logs", "extra", "VARCHAR(10)")  # idempotent
        assert column_exists(c, "audit_logs", "extra")


def test_schema_and_migrations_compile_for_postgresql():
    """Static portability check: every ORM table compiles under the PostgreSQL dialect."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable

    import backend.models.models  # noqa: F401 - populate metadata
    from backend.core.database import Base

    dialect = postgresql.dialect()
    ddl = "\n".join(str(CreateTable(table).compile(dialect=dialect)) for table in Base.metadata.sorted_tables)
    assert "AUTOINCREMENT" not in ddl.upper()
    assert "SERIAL" in ddl.upper()  # primary keys use the portable Postgres identity form

    # Migration steps are plain SQL text; none may use SQLite-only PRAGMA/AUTOINCREMENT statements.
    import inspect

    for _version, _name, fn in migrations.MIGRATIONS:
        source = inspect.getsource(fn).upper()
        assert "PRAGMA" not in source
        assert "AUTOINCREMENT" not in source


def test_audit_logs_app_id_migration_is_idempotent():
    eng = _engine()
    _prepare(eng)
    run_migrations(eng)
    with eng.connect() as c:
        assert column_exists(c, "audit_logs", "app_id")
        idx = {r[0] for r in c.execute(text("SELECT name FROM sqlite_master WHERE type='index'"))}
        assert "ix_audit_logs_app_id" in idx
    # Running the step again on an already-migrated table is a no-op, not an error.
    with eng.begin() as c:
        migrations._m018_audit_logs_app_id(c)


def test_change_freeze_window_migration_is_idempotent():
    eng = _engine()
    _prepare(eng)
    versions = run_migrations(eng)
    assert 24 in versions
    with eng.connect() as c:
        assert migrations.inspect(c).has_table("change_freeze_windows")
        cols = {col["name"] for col in migrations.inspect(c).get_columns("change_freeze_windows")}
        assert {"name", "reason", "application", "starts_at", "ends_at", "enabled", "created_by"} <= cols
    # Re-running the step on an already-migrated schema is a no-op.
    with eng.begin() as c:
        migrations._m024_change_freeze_windows(c)


def test_v38_v39_create_all_stage_a_tables_empty_and_idempotently():
    eng = _engine()
    _prepare(eng)
    applied = run_migrations(eng)
    assert 38 in applied and 39 in applied and 40 in applied and applied[-1] == 40
    expected = set(migrations._STAGE_A_V38_TABLES) | set(migrations._STAGE_A_V39_TABLES)
    assert len(expected) == 27
    with eng.connect() as c:
        inspector = migrations.inspect(c)
        present = set(inspector.get_table_names())
        assert expected <= present
        # No demo/business rows are fabricated by a schema migration.
        for table in expected:
            assert c.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() == 0
    # Re-executing both migration callables on existing tables is a no-op.
    with eng.begin() as c:
        migrations._m038_stage_a_shared_foundation(c)
        migrations._m039_itsm_mvp(c)
    assert run_migrations(eng) == []


def test_stage_a_v38_v39_chain_applies_after_partial_upgrade():
    """A database stopped at v36 receives 38 then 39; no v37 owned by this line."""
    eng = _engine()
    _prepare(eng)
    with eng.begin() as c:
        migrations._apply_pending(c)
        c.execute(text("DELETE FROM schema_migrations WHERE version IN (38, 39, 40)"))
        for table in migrations._STAGE_A_V39_TABLES:
            c.execute(text(f"DROP TABLE {table}"))
        for table in migrations._STAGE_A_V38_TABLES:
            c.execute(text(f"DROP TABLE {table}"))
    applied = run_migrations(eng)
    assert applied == [38, 39, 40]
    with eng.connect() as c:
        present = set(migrations.inspect(c).get_table_names())
        assert set(migrations._STAGE_A_V38_TABLES) <= present
        assert set(migrations._STAGE_A_V39_TABLES) <= present
