"""Minimal versioned schema migrations (no external dependency).

`Base.metadata.create_all` creates missing *tables* but never alters existing ones. Anything beyond
that (new columns, indexes, data fixes) must be added here as an append-only, idempotent step.
Applied versions are recorded in `schema_migrations`; each step runs in its own transaction.

Rules for adding a migration:
  * append to MIGRATIONS with the next integer version - never edit or reorder released steps;
  * make it idempotent (IF NOT EXISTS / column_exists checks) and portable across SQLite/PostgreSQL;
  * add a test in tests/test_migrations.py.
"""

import logging
import threading
from contextlib import contextmanager
from typing import Callable, List, Tuple

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from backend.core.time_utils import utc_now

logger = logging.getLogger("uvicorn.error")

# Serialize migrations inside one process and across processes. PostgreSQL uses an
# advisory lock; file-backed SQLite uses BEGIN IMMEDIATE (single-writer lock).
_MIGRATION_THREAD_LOCK = threading.Lock()
_MIGRATION_ADVISORY_KEY = 727401


def _is_memory_sqlite(engine: Engine) -> bool:
    if engine.dialect.name != "sqlite":
        return False
    database = engine.url.database
    return database in (None, "", ":memory:") or "memory" in str(engine.url.query)


@contextmanager
def migration_connection(engine: Engine):
    """Serialize DDL plus versioned migrations across every application process."""
    with _MIGRATION_THREAD_LOCK:
        if engine.dialect.name == "postgresql":
            conn = engine.connect()
            conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": _MIGRATION_ADVISORY_KEY})
            conn.commit()
            try:
                with conn.begin():
                    yield conn
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _MIGRATION_ADVISORY_KEY})
                conn.commit()
                conn.close()
            return

        if engine.dialect.name == "sqlite" and not _is_memory_sqlite(engine):
            conn = engine.connect()
            try:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                try:
                    yield conn
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            finally:
                conn.close()
            return

        with engine.begin() as conn:
            yield conn


def column_exists(conn: Connection, table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(conn).get_columns(table)}
    return column in cols


def add_column_if_missing(conn: Connection, table: str, column: str, ddl_type: str) -> None:
    if not column_exists(conn, table, column):
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))


# ---- migration steps -------------------------------------------------------------------------
def _m001_baseline(conn: Connection) -> None:
    """Baseline: schema as created by create_all at v2.4. Nothing to do."""


def _m002_metric_retention_index(conn: Connection) -> None:
    """Speeds up per-asset retention purge and history queries."""
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_metric_snapshots_asset_id_id ON metric_snapshots (asset_id, id)"))


def _m003_audit_created_index(conn: Connection) -> None:
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_audit_logs_module_created ON audit_logs (module, created_at)"))


def _m004_alert_rule_for_seconds(conn: Connection) -> None:
    if inspect(conn).has_table("alert_rules"):
        add_column_if_missing(conn, "alert_rules", "for_seconds", "INTEGER NOT NULL DEFAULT 0")


def _m005_alert_rule_notify_on_resolve(conn: Connection) -> None:
    """规则恢复通知开关：默认开启，历史规则自动获得恢复通知能力。"""
    if inspect(conn).has_table("alert_rules"):
        add_column_if_missing(conn, "alert_rules", "notify_on_resolve", "BOOLEAN NOT NULL DEFAULT TRUE")


def _m006_batch_job_result_asset_index(conn: Connection) -> None:
    """Batch results are queried/filtered by asset; add the missing FK index."""
    if inspect(conn).has_table("batch_job_results"):
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_batch_job_results_asset_id ON batch_job_results (asset_id)"))


def _m007_user_aam_subject(conn: Connection) -> None:
    """Bind AAM/OIDC identities to users by immutable subject."""
    if inspect(conn).has_table("users"):
        add_column_if_missing(conn, "users", "aam_subject", "VARCHAR(255)")
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_aam_subject ON users (aam_subject)"))


def _m008_release_audit_scoped_assets(conn: Connection) -> None:
    """Move release assets/history to release-date-aware tables (application + date + key)."""
    inspector = inspect(conn)
    if inspector.has_table("release_audit_env_assets") and inspector.has_table("release_audit_assets"):
        old_cols = {c["name"] for c in inspector.get_columns("release_audit_assets")}
        date_expr = "release_date" if "release_date" in old_cols else "''"
        conn.execute(
            text(
                "INSERT INTO release_audit_env_assets"
                "(id, category, service_name, release_date, item_key, item_value, status, updated_at) "
                f"SELECT id, category, service_name, {date_expr}, item_key, item_value, status, updated_at "
                "FROM release_audit_assets WHERE true ON CONFLICT DO NOTHING"
            )
        )
    inspector = inspect(conn)
    if inspector.has_table("release_audit_env_history") and inspector.has_table("release_audit_asset_history"):
        old_cols = {c["name"] for c in inspector.get_columns("release_audit_asset_history")}
        old_date_expr = "old_release_date" if "old_release_date" in old_cols else "''"
        new_date_expr = "new_release_date" if "new_release_date" in old_cols else "''"
        conn.execute(
            text(
                "INSERT INTO release_audit_env_history"
                "(id, asset_id, old_category, old_service_name, old_release_date, old_item_key, "
                "old_item_value, old_status, new_category, new_service_name, new_release_date, "
                "new_item_key, new_item_value, new_status, changed_at) "
                "SELECT id, asset_id, old_category, old_service_name, "
                f"{old_date_expr}, old_item_key, old_item_value, old_status, new_category, "
                f"new_service_name, {new_date_expr}, new_item_key, new_item_value, new_status, changed_at "
                "FROM release_audit_asset_history WHERE true ON CONFLICT DO NOTHING"
            )
        )


def _m009_release_date_columns(conn: Connection) -> None:
    """Add release date to existing pipelines and audit runs."""
    inspector = inspect(conn)
    if inspector.has_table("release_audit_pipelines"):
        add_column_if_missing(conn, "release_audit_pipelines", "release_date", "VARCHAR(10) NOT NULL DEFAULT ''")
    if inspector.has_table("release_audit_runs"):
        add_column_if_missing(conn, "release_audit_runs", "release_date", "VARCHAR(10) NOT NULL DEFAULT ''")


def _m010_bank_platform_app_rbac_indexes(conn: Connection) -> None:
    """Composite indexes for app-scoped RBAC lookups, permission approvals, and announcements."""
    inspector = inspect(conn)
    if inspector.has_table("app_permissions"):
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_app_permissions_user_app ON app_permissions (user_id, app_id)")
        )
    if inspector.has_table("permission_requests"):
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_permission_requests_status_app ON permission_requests (status, app_id)")
        )
    if inspector.has_table("app_announcements"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_app_announcements_app_created ON app_announcements (app_id, created_at)"
            )
        )


def _m011_bank_platform_variable_indexes(conn: Connection) -> None:
    """Composite indexes for hierarchical variable lookups and Excel import logs."""
    inspector = inspect(conn)
    if inspector.has_table("app_variables"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_app_variables_app_scope_key "
                "ON app_variables (app_id, scope_type, scope_ref, key)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_app_variables_app_type_level "
                "ON app_variables (app_id, var_type, level, target_node_id)"
            )
        )
    if inspector.has_table("variable_import_logs"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_variable_import_logs_app_created "
                "ON variable_import_logs (app_id, created_at)"
            )
        )


def _m012_bank_platform_registry_bundle_indexes(conn: Connection) -> None:
    """Composite indexes for 3-tier image registry, promotions, and frozen release bundles."""
    inspector = inspect(conn)
    if inspector.has_table("image_records"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_image_records_app_env_created ON image_records (app_id, env, created_at)"
            )
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_image_records_app_digest ON image_records (app_id, image_digest)")
        )
    if inspector.has_table("image_promotions"):
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_image_promotions_app_created ON image_promotions (app_id, created_at)")
        )
    if inspector.has_table("release_bundles"):
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_release_bundles_app_version ON release_bundles (app_id, version_ref)")
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_release_bundles_app_frozen "
                "ON release_bundles (app_id, is_frozen, created_at)"
            )
        )


def _m013_bank_platform_visual_pipeline_indexes(conn: Connection) -> None:
    """Composite indexes for visual pipelines, runs, and step execution ordering."""
    inspector = inspect(conn)
    if inspector.has_table("visual_pipelines"):
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_visual_pipelines_app_created ON visual_pipelines (app_id, created_at)")
        )
    if inspector.has_table("pipeline_runs"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_pipeline_runs_app_status_started "
                "ON pipeline_runs (app_id, status, started_at)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_pipeline_runs_pipeline_started "
                "ON pipeline_runs (pipeline_id, started_at)"
            )
        )
    if inspector.has_table("pipeline_step_runs"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_pipeline_step_runs_run_order "
                "ON pipeline_step_runs (run_id, stage_index, step_index)"
            )
        )


def _m014_bank_platform_collab_wiki_packages_indexes(conn: Connection) -> None:
    """Composite indexes for alert collaborations, notifications, app wiki, and software packages."""
    inspector = inspect(conn)
    if inspector.has_table("alert_collaborations"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_alert_collaborations_app_status_created "
                "ON alert_collaborations (app_id, status, created_at)"
            )
        )
    if inspector.has_table("collaboration_comments"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_collaboration_comments_collab_created "
                "ON collaboration_comments (collaboration_id, created_at)"
            )
        )
    if inspector.has_table("notifications"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_notifications_user_read_created "
                "ON notifications (user_id, is_read, created_at)"
            )
        )
    if inspector.has_table("wiki_pages"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_wiki_pages_app_cat_updated ON wiki_pages (app_id, category, updated_at)"
            )
        )
    if inspector.has_table("software_packages"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_software_packages_cat_status_baseline "
                "ON software_packages (category, status, is_baseline)"
            )
        )
    if inspector.has_table("software_downloads"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_software_downloads_pkg_downloaded "
                "ON software_downloads (package_id, downloaded_at)"
            )
        )


def _m016_cleanup_orphan_asset_refs(conn: Connection) -> None:
    """Clean historical orphan telemetry/event/log/batch rows referencing deleted assets."""
    inspector = inspect(conn)
    if not inspector.has_table("server_assets"):
        return
    if inspector.has_table("metric_snapshots"):
        conn.execute(
            text(
                "DELETE FROM metric_snapshots WHERE asset_id IS NULL OR asset_id NOT IN (SELECT id FROM server_assets)"
            )
        )
    for table in ("system_logs", "alert_events", "batch_job_results"):
        if inspector.has_table(table):
            conn.execute(
                text(
                    f"UPDATE {table} SET asset_id = NULL "
                    "WHERE asset_id IS NOT NULL AND asset_id NOT IN (SELECT id FROM server_assets)"
                )
            )


def _m017_bank_platform_role_owners(conn: Connection) -> None:
    """Add dev/qa/ops role owners to applications; backfill from the legacy single owner."""
    if not inspect(conn).has_table("applications"):
        return
    for role in ("dev", "qa", "ops"):
        add_column_if_missing(conn, "applications", f"{role}_owner_user_id", "INTEGER")
        add_column_if_missing(conn, "applications", f"{role}_owner_username", "VARCHAR(64) DEFAULT ''")
    # Existing installs only knew one owner: treat that person as all three role owners
    # until an admin narrows it. A NULL legacy owner stays NULL.
    conn.execute(
        text(
            "UPDATE applications SET "
            "dev_owner_user_id = owner_user_id, dev_owner_username = owner_username, "
            "qa_owner_user_id = owner_user_id, qa_owner_username = owner_username, "
            "ops_owner_user_id = owner_user_id, ops_owner_username = owner_username "
            "WHERE dev_owner_user_id IS NULL AND owner_user_id IS NOT NULL"
        )
    )


def _m018_audit_logs_app_id(conn: Connection) -> None:
    """Audit rows may name the application they concern so logs can be filtered per app."""
    if not inspect(conn).has_table("audit_logs"):
        return
    add_column_if_missing(conn, "audit_logs", "app_id", "INTEGER")
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_audit_logs_app_id ON audit_logs (app_id)"))


def _m019_p0_security_columns(conn: Connection) -> None:
    """Token invalidation version and admin-confirmed SSH host key fingerprint."""
    inspector = inspect(conn)
    if inspector.has_table("users"):
        add_column_if_missing(conn, "users", "token_version", "INTEGER NOT NULL DEFAULT 0")
    if inspector.has_table("server_assets"):
        add_column_if_missing(conn, "server_assets", "ssh_host_key_fingerprint", "VARCHAR(128) NOT NULL DEFAULT ''")


def _m020_encrypt_and_redact_legacy_security_data(conn: Connection) -> None:
    """Encrypt old plaintext credentials and scrub legacy command/audit rows in place."""
    from backend.core.crypto import PREFIX, encrypt_text
    from backend.core.redaction import redact_sensitive_text

    inspector = inspect(conn)
    if inspector.has_table("server_assets"):
        asset_cols = {c["name"] for c in inspector.get_columns("server_assets")}
        rows = (
            conn.execute(text("SELECT id, ssh_password, ssh_key FROM server_assets")).fetchall()
            if {"id", "ssh_password", "ssh_key"} <= asset_cols
            else []
        )
        for rid, password, private_key in rows:
            new_password = encrypt_text(password) if password else password
            new_key = encrypt_text(private_key) if private_key else private_key
            if new_password != password or new_key != private_key:
                conn.execute(
                    text("UPDATE server_assets SET ssh_password=:p, ssh_key=:k WHERE id=:i"),
                    {"p": new_password, "k": new_key, "i": rid},
                )
    if inspector.has_table("notification_channels"):
        channel_cols = {c["name"] for c in inspector.get_columns("notification_channels")}
        rows = (
            conn.execute(text("SELECT id, config_json FROM notification_channels")).fetchall()
            if {"id", "config_json"} <= channel_cols
            else []
        )
        for rid, config_json in rows:
            if config_json and not str(config_json).startswith(PREFIX):
                conn.execute(
                    text("UPDATE notification_channels SET config_json=:c WHERE id=:i"),
                    {"c": encrypt_text(config_json), "i": rid},
                )
    if inspector.has_table("audit_logs"):
        audit_cols = {c["name"] for c in inspector.get_columns("audit_logs")}
        rows = []
        if {"id", "target", "detail"} <= audit_cols:
            rows = conn.execute(text("SELECT id, target, detail FROM audit_logs")).fetchall()
        for rid, target, detail in rows:
            clean_target = redact_sensitive_text(target) if target else target
            clean_detail = redact_sensitive_text(detail) if detail else detail
            if clean_target != target or clean_detail != detail:
                conn.execute(
                    text("UPDATE audit_logs SET target=:t, detail=:d WHERE id=:i"),
                    {"t": clean_target, "d": clean_detail, "i": rid},
                )
    if inspector.has_table("batch_jobs"):
        job_cols = {c["name"] for c in inspector.get_columns("batch_jobs")}
        rows = (
            conn.execute(text("SELECT id, command FROM batch_jobs")).fetchall() if {"id", "command"} <= job_cols else []
        )
        for rid, command in rows:
            clean = redact_sensitive_text(command) if command else command
            if clean != command:
                conn.execute(text("UPDATE batch_jobs SET command=:c WHERE id=:i"), {"c": clean, "i": rid})
    if inspector.has_table("batch_job_results"):
        result_cols = {c["name"] for c in inspector.get_columns("batch_job_results")}
        rows = (
            conn.execute(text("SELECT id, stdout, stderr FROM batch_job_results")).fetchall()
            if {"id", "stdout", "stderr"} <= result_cols
            else []
        )
        for rid, stdout, stderr in rows:
            clean_out = redact_sensitive_text(stdout) if stdout else stdout
            clean_err = redact_sensitive_text(stderr) if stderr else stderr
            if clean_out != stdout or clean_err != stderr:
                conn.execute(
                    text("UPDATE batch_job_results SET stdout=:o, stderr=:e WHERE id=:i"),
                    {"o": clean_out, "e": clean_err, "i": rid},
                )


def _m015_paas_integration_bindings(conn: Connection) -> None:
    inspector = inspect(conn)
    if inspector.has_table("applications"):
        add_column_if_missing(conn, "applications", "gitea_repo", "VARCHAR(256) DEFAULT ''")
        add_column_if_missing(conn, "applications", "coolify_app_uuid", "VARCHAR(128) DEFAULT ''")
        add_column_if_missing(conn, "applications", "traefik_domain", "VARCHAR(256) DEFAULT ''")
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_applications_coolify_app_uuid ON applications (coolify_app_uuid)")
        )


def _m021_audit_chain(conn: Connection) -> None:
    """Tamper-evident audit hash chain columns + single-row head (legacy rows stay NULL)."""
    inspector = inspect(conn)
    if inspector.has_table("audit_logs"):
        add_column_if_missing(conn, "audit_logs", "prev_hash", "VARCHAR(64) NULL")
        add_column_if_missing(conn, "audit_logs", "entry_hash", "VARCHAR(64) NULL")
    if not inspector.has_table("audit_chain_head"):
        conn.execute(
            text(
                "CREATE TABLE audit_chain_head ("
                "id INTEGER PRIMARY KEY, last_hash VARCHAR(64) NOT NULL, last_id INTEGER NULL)"
            )
        )
    conn.execute(
        text("INSERT INTO audit_chain_head (id, last_hash, last_id) VALUES (1, :h, NULL) ON CONFLICT (id) DO NOTHING"),
        {"h": "0" * 64},
    )


def _m022_seed_lock(conn: Connection) -> None:
    """Single-row cross-process lock table for first-start seeding."""
    if not inspect(conn).has_table("ops_seed_lock"):
        conn.execute(
            text(
                "CREATE TABLE ops_seed_lock ("
                "id INTEGER PRIMARY KEY, acquired_at TIMESTAMP NULL, owner VARCHAR(128) NULL)"
            )
        )


def _m023_aam_mfa_session_policies_and_demo_marker(conn: Connection) -> None:
    """Add AAM TOTP MFA table, session last_seen_at/mfa_verified, and seeded_demo markers."""
    inspector = inspect(conn)
    if not inspector.has_table("aam_mfa_credentials"):
        conn.execute(
            text(
                "CREATE TABLE aam_mfa_credentials ("
                "id INTEGER PRIMARY KEY, "
                "username VARCHAR(64) NOT NULL UNIQUE, "
                "secret_encrypted TEXT NOT NULL, "
                "confirmed_at DATETIME, "
                "last_used_step INTEGER NOT NULL DEFAULT -1, "
                "created_at DATETIME NOT NULL)"
            )
            if conn.dialect.name == "sqlite"
            else text(
                "CREATE TABLE aam_mfa_credentials ("
                "id SERIAL PRIMARY KEY, "
                "username VARCHAR(64) NOT NULL UNIQUE, "
                "secret_encrypted TEXT NOT NULL, "
                "confirmed_at TIMESTAMP, "
                "last_used_step INTEGER NOT NULL DEFAULT -1, "
                "created_at TIMESTAMP NOT NULL)"
            )
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_aam_mfa_credentials_username ON aam_mfa_credentials (username)")
        )

    if inspector.has_table("aam_auth_codes"):
        add_column_if_missing(conn, "aam_auth_codes", "mfa_verified", "BOOLEAN NOT NULL DEFAULT FALSE")

    if inspector.has_table("aam_sessions"):
        last_seen_type = "DATETIME" if conn.dialect.name == "sqlite" else "TIMESTAMP"
        add_column_if_missing(conn, "aam_sessions", "last_seen_at", last_seen_type)
        add_column_if_missing(conn, "aam_sessions", "seeded_demo", "BOOLEAN NOT NULL DEFAULT FALSE")
        conn.execute(
            text(
                "UPDATE aam_sessions SET seeded_demo = TRUE "
                "WHERE username IN ('zhanggong', 'chenyu.cs', 'zhoumin') AND client_id LIKE 'bank-%'"
            )
        )

    if inspector.has_table("aam_audit_logs"):
        add_column_if_missing(conn, "aam_audit_logs", "seeded_demo", "BOOLEAN NOT NULL DEFAULT FALSE")
        conn.execute(
            text(
                "UPDATE aam_audit_logs SET seeded_demo = TRUE "
                "WHERE (event_type = 'AAM_BOOTSTRAP' "
                "AND detail = '初始化 AAM OIDC Discovery、RS256 签名密钥与 SoD 角色矩阵') "
                "OR (event_type = 'OIDC_TOKEN_ISSUED' "
                "AND detail = 'PKCE S256 授权码换取 RS256 ID Token 成功')"
            )
        )


def _m024_change_freeze_windows(conn: Connection) -> None:
    """Create the production change-freeze window table without touching existing data."""
    from backend.release_audit.freeze import ChangeFreezeWindow

    ChangeFreezeWindow.__table__.create(bind=conn, checkfirst=True)


def _m025_retire_auto_tofu_policy(conn: Connection) -> None:
    """Retire ``tofu_policy='auto'`` without silently trusting any existing host key.

    Rows that relied on automatic first-use trust are downgraded to the strict
    ``reject`` policy and marked ``pending`` so an administrator must explicitly
    confirm the fingerprint before the host can be trusted again.  The UPDATE is
    idempotent and uses portable SQL for both SQLite and PostgreSQL.
    """
    if not inspect(conn).has_table("infra_hosts"):
        return
    conn.execute(
        text(
            "UPDATE infra_hosts "
            "SET tofu_policy = 'reject', key_state = 'pending' "
            "WHERE tofu_policy = 'auto'"
        )
    )


def _m026_change_control_tables(conn: Connection) -> None:
    """Create change-freeze window and CR exemption ticket tables idempotently."""
    from backend.models.infra_ops import ChangeTicket, ChangeWindow

    ChangeWindow.__table__.create(bind=conn, checkfirst=True)
    ChangeTicket.__table__.create(bind=conn, checkfirst=True)


def _m027_audit_correlation_id(conn: Connection) -> None:
    """Add request correlation id to tamper-evident audit rows."""
    if not inspect(conn).has_table("audit_logs"):
        return
    add_column_if_missing(conn, "audit_logs", "correlation_id", "VARCHAR(128)")
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_audit_logs_correlation_id ON audit_logs (correlation_id)"))


def _m028_oncall_manager_and_escalation(conn: Connection) -> None:
    """Extend on-call roster with manager contact and create escalation storage."""
    if inspect(conn).has_table("obs_oncall_shifts"):
        add_column_if_missing(conn, "obs_oncall_shifts", "manager_name", "VARCHAR(64) NOT NULL DEFAULT ''")
    from backend.models.obs_collab import ObsAlertEscalationEvent, ObsAlertEscalationPolicy

    ObsAlertEscalationPolicy.__table__.create(bind=conn, checkfirst=True)
    ObsAlertEscalationEvent.__table__.create(bind=conn, checkfirst=True)


def _m029_inbox_read_receipts(conn: Connection) -> None:
    """Persist unified-inbox read receipts per user/item (idempotent on old databases)."""
    from backend.itsm_hub.models import InboxReadReceipt

    InboxReadReceipt.__table__.create(bind=conn, checkfirst=True)


def _m030_dr_bcm_tables(conn: Connection) -> None:
    """Business continuity / chaos DR center tables (targets, runbooks, executions)."""
    from backend.dr_bcm.models import DrDrillExecution, DrRunbook, DrSystemTarget

    DrSystemTarget.__table__.create(bind=conn, checkfirst=True)
    DrRunbook.__table__.create(bind=conn, checkfirst=True)
    DrDrillExecution.__table__.create(bind=conn, checkfirst=True)


def _m031_service_portal_and_handover_tables(conn: Connection) -> None:
    """Service portal catalog/maintenance and on-call shift handover tables."""
    from backend.obs_collab.handover import ShiftHandover, ShiftHandoverAuditEvent
    from backend.service_portal.models import (
        MaintenanceWindow,
        ServiceCatalogAuditEvent,
        ServiceCatalogProgressNode,
        ServiceCatalogRequest,
    )

    MaintenanceWindow.__table__.create(bind=conn, checkfirst=True)
    ServiceCatalogRequest.__table__.create(bind=conn, checkfirst=True)
    ServiceCatalogProgressNode.__table__.create(bind=conn, checkfirst=True)
    ServiceCatalogAuditEvent.__table__.create(bind=conn, checkfirst=True)
    ShiftHandover.__table__.create(bind=conn, checkfirst=True)
    ShiftHandoverAuditEvent.__table__.create(bind=conn, checkfirst=True)


def _m032_aam_governance_and_dual_control_tables(conn: Connection) -> None:
    """Create AAM governance, dual-control, profile and password-policy tables if absent."""
    from backend.aam_portal.models import (
        AamApprovalDelegation,
        AamDualControlChallenge,
        AamGovernancePolicy,
        AamPasswordPolicyState,
        AamUserProfile,
    )

    AamDualControlChallenge.__table__.create(bind=conn, checkfirst=True)
    AamPasswordPolicyState.__table__.create(bind=conn, checkfirst=True)
    AamUserProfile.__table__.create(bind=conn, checkfirst=True)
    AamApprovalDelegation.__table__.create(bind=conn, checkfirst=True)
    AamGovernancePolicy.__table__.create(bind=conn, checkfirst=True)


def _m033_itsm_change_center(conn: Connection) -> None:
    """Extend ITSM approvals for staged decisions and add execution/review/exemption storage.

    Older databases already have ``itsm_change_approvals`` for single-level CAB sign-off.
    Those rows are retained as stage ``"<level>"`` and ``admin``-only; the new columns and
    indexes are added in place without clearing audit or business history.
    """
    from backend.itsm_hub.models import (
        ChangeApproval,
        ChangeExecution,
        ChangePostReview,
        ChangeRequest,
        EmergencyExemption,
    )

    inspector = inspect(conn)
    had_requests = inspector.has_table("itsm_change_requests")
    had_approvals = inspector.has_table("itsm_change_approvals")
    if not had_requests:
        ChangeRequest.__table__.create(bind=conn, checkfirst=True)
    else:
        add_column_if_missing(
            conn, "itsm_change_requests", "approval_mode", "VARCHAR(16) NOT NULL DEFAULT 'legacy'"
        )

    if not had_approvals:
        ChangeApproval.__table__.create(bind=conn, checkfirst=True)
    else:
        had_stage = column_exists(conn, "itsm_change_approvals", "stage")
        add_column_if_missing(
            conn, "itsm_change_approvals", "stage", "VARCHAR(64) NOT NULL DEFAULT '1'"
        )
        add_column_if_missing(
            conn, "itsm_change_approvals", "required_role", "VARCHAR(32) NOT NULL DEFAULT 'admin'"
        )
        if not had_stage:
            # Preserve legacy single-level semantics: one row per level, each stage unique.
            conn.execute(
                text(
                    "UPDATE itsm_change_approvals "
                    "SET stage = CAST(level AS VARCHAR(64))"
                )
            )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_itsm_change_approvals_change_stage_reviewer "
                "ON itsm_change_approvals (change_id, stage, approver)"
            )
        )

    ChangeExecution.__table__.create(bind=conn, checkfirst=True)
    ChangePostReview.__table__.create(bind=conn, checkfirst=True)
    EmergencyExemption.__table__.create(bind=conn, checkfirst=True)


def _m034_secrets_ledger_tables(conn: Connection) -> None:
    """Create secrets-ledger tables (idempotent, additive; no existing table altered).

    ``secrets_assets`` carries the C1 catalog fields with unique
    ``(provider, provider_ref, version)``; ``secrets_access_events`` stores actor/action/
    result and a non-secret evidence digest only (never plaintext/ciphertext/key material).
    """
    from backend.secrets_center.models import SecretsAccessEvent, SecretsAsset

    SecretsAsset.__table__.create(bind=conn, checkfirst=True)
    SecretsAccessEvent.__table__.create(bind=conn, checkfirst=True)


def _m035_aam_session_epoch_and_mfa_rotation(conn: Connection) -> None:
    """Add AAM session security epoch (user_token_version) and MFA rotation staging columns.

    Pre-existing ``aam_sessions`` rows intentionally keep ``user_token_version = NULL`` so
    runtime validation fails closed and forces re-authentication after upgrading.
    """
    inspector = inspect(conn)
    if inspector.has_table("aam_sessions"):
        add_column_if_missing(conn, "aam_sessions", "user_token_version", "INTEGER")
    if inspector.has_table("aam_mfa_credentials"):
        add_column_if_missing(conn, "aam_mfa_credentials", "pending_secret_encrypted", "TEXT")
        add_column_if_missing(
            conn,
            "aam_mfa_credentials",
            "pending_created_at",
            "DATETIME" if conn.dialect.name == "sqlite" else "TIMESTAMP",
        )

def _m036_qa_release_and_reservation_constraints(conn: Connection) -> None:
    """Bind releases to immutable evidence and enforce one active QA reservation."""
    for table in ("release_deployment_runs", "release_batch_deployments"):
        if inspect(conn).has_table(table):
            add_column_if_missing(conn, table, "version", "VARCHAR(128) NOT NULL DEFAULT ''")
            add_column_if_missing(conn, table, "image_digest", "VARCHAR(160) NOT NULL DEFAULT ''")
    if inspect(conn).has_table("qa_quality_waivers"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_qa_waiver_gate_finding "
                "ON qa_quality_waivers (gate_id, vulnerability_id)"
            )
        )
    if inspect(conn).has_table("qa_test_env_reservations"):
        conn.execute(
            text(
                "UPDATE qa_test_env_reservations SET status='expired', "
                "released_at=CURRENT_TIMESTAMP, force_released=TRUE "
                "WHERE status='active' AND id NOT IN "
                "(SELECT MAX(id) FROM qa_test_env_reservations WHERE status='active' GROUP BY environment)"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_qa_active_environment "
                "ON qa_test_env_reservations (environment) WHERE status='active'"
            )
        )
    if inspect(conn).has_table("batch_jobs"):
        add_column_if_missing(conn, "batch_jobs", "claim_token", "VARCHAR(128)")
        add_column_if_missing(conn, "batch_jobs", "claimed_at", "TIMESTAMP")
    if inspect(conn).has_table("batch_job_results") and column_exists(conn, "batch_job_results", "hostname"):
        conn.execute(
            text(
                "DELETE FROM batch_job_results WHERE id NOT IN "
                "(SELECT MIN(id) FROM batch_job_results GROUP BY job_id, hostname)"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_batch_result_job_hostname "
                "ON batch_job_results (job_id, hostname)"
            )
        )
    alert_columns = (
        {column["name"] for column in inspect(conn).get_columns("alert_events")}
        if inspect(conn).has_table("alert_events")
        else set()
    )
    if {"status", "rule_id", "asset_id", "resolved_at"}.issubset(alert_columns):
        conn.execute(
            text(
                "UPDATE alert_events SET status='resolved', resolved_at=CURRENT_TIMESTAMP "
                "WHERE status IN ('firing','acknowledged') AND rule_id IS NOT NULL "
                "AND asset_id IS NOT NULL AND id NOT IN "
                "(SELECT MAX(id) FROM alert_events WHERE status IN ('firing','acknowledged') AND rule_id IS NOT NULL "
                "AND asset_id IS NOT NULL GROUP BY rule_id, asset_id)"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_alert_active_rule_asset "
                "ON alert_events (rule_id, asset_id) "
                "WHERE status IN ('firing','acknowledged') AND rule_id IS NOT NULL AND asset_id IS NOT NULL"
            )
        )
        if "hostname" in alert_columns:
            conn.execute(
                text(
                    "UPDATE alert_events SET status='resolved', resolved_at=CURRENT_TIMESTAMP "
                    "WHERE status IN ('firing','acknowledged') AND rule_id IS NOT NULL "
                    "AND asset_id IS NULL AND id NOT IN "
                    "(SELECT MAX(id) FROM alert_events WHERE status IN ('firing','acknowledged') "
                    "AND rule_id IS NOT NULL "
                    "AND asset_id IS NULL GROUP BY rule_id, hostname)"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_alert_active_manual_rule_host "
                    "ON alert_events (rule_id, hostname) "
                    "WHERE status IN ('firing','acknowledged') AND rule_id IS NOT NULL AND asset_id IS NULL"
                )
            )
        if {"rule_name", "metric"}.issubset(alert_columns):
            conn.execute(
                text(
                    "UPDATE alert_events SET status='resolved', resolved_at=CURRENT_TIMESTAMP "
                    "WHERE status IN ('firing','acknowledged') AND rule_id IS NULL "
                    "AND metric='secret_expiry_days' AND id NOT IN "
                    "(SELECT MAX(id) FROM alert_events WHERE status IN ('firing','acknowledged') AND rule_id IS NULL "
                    "AND metric='secret_expiry_days' GROUP BY rule_name)"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_alert_active_secret_expiry "
                    "ON alert_events (rule_name) "
                    "WHERE status IN ('firing','acknowledged') AND rule_id IS NULL "
                    "AND metric='secret_expiry_days'"
                )
            )
    from backend.models.models import NotificationOutbox

    NotificationOutbox.__table__.create(bind=conn, checkfirst=True)


def _m037_aam_iga_and_machine_identities(conn: Connection) -> None:
    """v37 (Antigravity): AAM OIDC audiences, service accounts, JML, recertification, third-party governance."""
    from backend.aam_portal.models import (
        AamJmlRequest,
        AamRecertCampaign,
        AamRecertItem,
        AamServiceAccount,
        AamThirdPartyAccess,
        AamThirdPartyOrg,
    )

    if inspect(conn).has_table("aam_oidc_clients"):
        add_column_if_missing(
            conn,
            "aam_oidc_clients",
            "audiences",
            "JSON NOT NULL DEFAULT '[]'",
        )

    for model in (
        AamServiceAccount,
        AamJmlRequest,
        AamRecertCampaign,
        AamRecertItem,
        AamThirdPartyOrg,
        AamThirdPartyAccess,
    ):
        model.__table__.create(bind=conn, checkfirst=True)


_STAGE_A_V38_TABLES = (
    "workflow_definitions",
    "workflow_instances",
    "workflow_instance_stages",
    "workflow_decisions",
    "workflow_delegations",
    "workflow_events",
    "domain_events_outbox",
    "domain_event_consumer_offsets",
    "domain_event_deliveries",
    "domain_event_dead_letters",
    "notification_subscriptions",
    "notification_preferences",
    "notification_oncall_agents",
    "notification_digests",
    "notification_deliveries",
    "notification_delivery_attempts",
    "master_organizations",
    "master_vendors",
    "master_service_catalog",
)

_STAGE_A_V39_TABLES = (
    "itsm_business_calendars",
    "itsm_sla_policies",
    "itsm_sla_trackers",
    "itsm_problems",
    "itsm_problem_incident_links",
    "itsm_known_errors",
    "itsm_knowledge_articles",
    "itsm_improvement_actions",
)


def _create_stage_a_tables(conn: Connection, table_names: Tuple[str, ...]) -> None:
    """Create a fixed, additive set of ORM tables in FK-safe order.

    ``MetaData.create_all(tables=...)`` sorts the requested tables by their
    declared foreign keys, so SQLite and PostgreSQL behave the same way.  The
    requested table list is explicit: an accidental change to a model's
    ``__tablename__`` fails the migration instead of silently skipping it.
    """
    # Import dependency model modules so every referenced FK is registered on
    # the shared metadata before create_all sorts the new tables.
    import backend.master_data.models  # noqa: F401
    import backend.models.bank_platform  # noqa: F401
    import backend.models.infra_ops  # noqa: F401
    import backend.models.models  # noqa: F401
    import backend.models.obs_collab  # noqa: F401
    import backend.notification_center.models  # noqa: F401
    from backend.core.database import Base

    if any(name.startswith("workflow_") for name in table_names):
        import backend.workflow.models  # noqa: F401
    if any(name.startswith(("domain_event", "master_")) for name in table_names):
        import backend.domain_events.models  # noqa: F401
    if any(name.startswith("itsm_") for name in table_names):
        import backend.itsm_hub.mvp_models  # noqa: F401

    missing = [name for name in table_names if name not in Base.metadata.tables]
    if missing:
        raise RuntimeError(f"阶段 A 迁移缺少模型表: {', '.join(missing)}")
    tables = [Base.metadata.tables[name] for name in table_names]
    Base.metadata.create_all(bind=conn, tables=tables, checkfirst=True)


def _m038_stage_a_shared_foundation(conn: Connection) -> None:
    """D-88 v38: workflow, domain-event outbox and notification/master-data."""

    _create_stage_a_tables(conn, _STAGE_A_V38_TABLES)


def _m039_itsm_mvp(conn: Connection) -> None:
    """D-89 v39: Problem, known error, SLA, knowledge and improvement tables."""

    _create_stage_a_tables(conn, _STAGE_A_V39_TABLES)


def _m040_bank_governance(conn: Connection) -> None:
    """Create bank data, SOC, vendor-risk and regulatory-report control tables."""
    from backend.bank_governance.models import (
        BankDataAccessRequest,
        BankDataAsset,
        BankRegulatoryReport,
        BankSecurityIncident,
        BankVendorRisk,
    )

    for model in (
        BankDataAsset,
        BankDataAccessRequest,
        BankSecurityIncident,
        BankVendorRisk,
        BankRegulatoryReport,
    ):
        model.__table__.create(bind=conn, checkfirst=True)


MIGRATIONS: List[Tuple[int, str, Callable[[Connection], None]]] = [
    (1, "baseline", _m001_baseline),
    (2, "metric_retention_index", _m002_metric_retention_index),
    (3, "audit_module_created_index", _m003_audit_created_index),
    (4, "alert_rule_for_seconds", _m004_alert_rule_for_seconds),
    (5, "alert_rule_notify_on_resolve", _m005_alert_rule_notify_on_resolve),
    (6, "batch_job_result_asset_index", _m006_batch_job_result_asset_index),
    (7, "user_aam_subject", _m007_user_aam_subject),
    (8, "release_audit_scoped_assets", _m008_release_audit_scoped_assets),
    (9, "release_date_columns", _m009_release_date_columns),
    (10, "bank_platform_app_rbac_indexes", _m010_bank_platform_app_rbac_indexes),
    (11, "bank_platform_variable_indexes", _m011_bank_platform_variable_indexes),
    (12, "bank_platform_registry_bundle_indexes", _m012_bank_platform_registry_bundle_indexes),
    (13, "bank_platform_visual_pipeline_indexes", _m013_bank_platform_visual_pipeline_indexes),
    (14, "bank_platform_collab_wiki_packages_indexes", _m014_bank_platform_collab_wiki_packages_indexes),
    (15, "paas_integration_bindings", _m015_paas_integration_bindings),
    (16, "cleanup_orphan_asset_refs", _m016_cleanup_orphan_asset_refs),
    (17, "bank_platform_role_owners", _m017_bank_platform_role_owners),
    (18, "audit_logs_app_id", _m018_audit_logs_app_id),
    (19, "p0_security_columns", _m019_p0_security_columns),
    (20, "encrypt_and_redact_legacy_security_data", _m020_encrypt_and_redact_legacy_security_data),
    (21, "audit_chain", _m021_audit_chain),
    (22, "seed_lock", _m022_seed_lock),
    (23, "aam_mfa_session_policies_and_demo_marker", _m023_aam_mfa_session_policies_and_demo_marker),
    (24, "change_freeze_windows", _m024_change_freeze_windows),
    (25, "retire_auto_tofu_policy", _m025_retire_auto_tofu_policy),
    (26, "change_control_tables", _m026_change_control_tables),
    (27, "audit_correlation_id", _m027_audit_correlation_id),
    (28, "oncall_manager_and_escalation", _m028_oncall_manager_and_escalation),
    (29, "inbox_read_receipts", _m029_inbox_read_receipts),
    (30, "dr_bcm_tables", _m030_dr_bcm_tables),
    (31, "service_portal_and_handover_tables", _m031_service_portal_and_handover_tables),
    (32, "aam_governance_and_dual_control_tables", _m032_aam_governance_and_dual_control_tables),
    (33, "itsm_change_center", _m033_itsm_change_center),
    (34, "secrets_ledger_tables", _m034_secrets_ledger_tables),
    (35, "aam_session_epoch_and_mfa_rotation", _m035_aam_session_epoch_and_mfa_rotation),
    (36, "qa_release_and_reservation_constraints", _m036_qa_release_and_reservation_constraints),
    (37, "aam_iga_and_machine_identities", _m037_aam_iga_and_machine_identities),
    (38, "stage_a_shared_foundation", _m038_stage_a_shared_foundation),
    (39, "itsm_mvp", _m039_itsm_mvp),
    (40, "bank_governance", _m040_bank_governance),
]


def _apply_pending(conn: Connection) -> List[int]:
    """Create the version table and apply pending steps on an open transaction."""
    conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL, applied_at VARCHAR(40) NOT NULL)"
        )
    )
    done = {row[0] for row in conn.execute(text("SELECT version FROM schema_migrations"))}

    applied: List[int] = []
    for version, name, fn in sorted(MIGRATIONS, key=lambda m: m[0]):
        if version in done:
            continue
        # Savepoint per step: a bad step only rolls itself back (the caller still
        # rolls back the outer transaction, so failed runs are retried next start).
        savepoint = conn.begin_nested()
        try:
            fn(conn)
            # Idempotent version insert: safe even if another process inserted it
            # before this transaction acquired its lock.
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name, applied_at) "
                    "VALUES (:v, :n, :t) ON CONFLICT (version) DO NOTHING"
                ),
                {"v": version, "n": name, "t": utc_now().isoformat()},
            )
        except Exception:
            savepoint.rollback()
            raise
        savepoint.commit()
        applied.append(version)
        logger.info("[MIGRATION] applied v%s %s", version, name)
    return applied


def run_migrations(engine: Engine) -> List[int]:
    """Apply pending migrations in order. Returns the list of versions applied now.

    Concurrent startup is serialized: PostgreSQL uses `pg_advisory_lock`, file-backed
    SQLite uses `BEGIN IMMEDIATE`; in-memory SQLite is per-test and needs no DB lock.
    """
    with migration_connection(engine) as conn:
        return _apply_pending(conn)
