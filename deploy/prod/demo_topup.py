#!/usr/bin/env python3
"""One-off: top up the base demo dataset (10 nodes + snapshots + 3 events) into an existing DB
that already contains real user rows (a user-created ServerAsset with metric snapshots and an
app_servers binding).

The demo asset block inside ``seed_initial_data`` only runs when ``server_assets`` is empty, so
we temporarily move the pre-existing asset rows (and every row that references them) into
in-database backup tables, run ``seed_initial_data`` in demo mode, then restore the original
rows with their original ids untouched.
"""
from __future__ import annotations

import sys

from sqlalchemy import text

from backend.core.database import SessionLocal, init_db
from backend.services.seed_service import DEMO_ASSET_HOSTNAMES, seed_initial_data

PREFIX = "_topup_bak_"


def main() -> int:
    init_db()
    db = SessionLocal()
    try:
        existing = [r[0] for r in db.execute(text("SELECT hostname FROM server_assets ORDER BY id")).all()]
        print("existing server_assets:", existing)
        if all(h in existing for h in DEMO_ASSET_HOSTNAMES):
            print("demo assets already present; nothing to do")
            return 0
        asset_ids = [r[0] for r in db.execute(text("SELECT id FROM server_assets ORDER BY id")).all()]

        # Every column that can point at a server asset: FK constraints + conventional names.
        fk_cols = set(
            db.execute(
                text(
                    "SELECT c.conrelid::regclass::text AS tbl, a.attname AS col "
                    "FROM pg_constraint c "
                    "JOIN unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord) ON true "
                    "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum "
                    "WHERE c.contype = 'f' AND c.confrelid = 'server_assets'::regclass"
                )
            ).all()
        )
        named_cols = set(
            db.execute(
                text(
                    "SELECT table_name::text, column_name::text FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name <> 'server_assets' "
                    "AND column_name IN ('asset_id', 'server_id', 'server_asset_id')"
                )
            ).all()
        )

        refs: list[tuple[str, str]] = []  # (table, column) with rows to move aside
        for tbl, col in sorted(fk_cols | named_cols):
            if not asset_ids:
                break
            cnt = db.execute(
                text(f'SELECT count(*) FROM "{tbl}" WHERE "{col}" = ANY(:ids)'),
                {"ids": asset_ids},
            ).scalar()
            if cnt:
                refs.append((tbl, col))
        print("referencing rows to move aside:", refs)

        # Clean stale backup tables from any previous aborted attempt.
        stale = db.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE :p"),
            {"p": PREFIX + "%"},
        ).scalar()
        while stale:
            db.execute(text(f'DROP TABLE IF EXISTS "{stale}" CASCADE'))
            db.commit()
            stale = db.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE :p LIMIT 1"),
                {"p": PREFIX + "%"},
            ).scalar()

        backups: list[str] = []
        db.execute(text(f"CREATE TABLE {PREFIX}server_assets AS TABLE server_assets"))
        backups.append("server_assets")
        for tbl, col in refs:
            bak = f"{PREFIX}{tbl}"
            db.execute(
                text(f'CREATE TABLE "{bak}" AS SELECT * FROM "{tbl}" WHERE "{col}" = ANY(:ids)'),
                {"ids": asset_ids},
            )
            backups.append(tbl)
        db.commit()

        def restore() -> None:
            if "server_assets" in backups_live():
                db.execute(text(f'INSERT INTO server_assets SELECT * FROM "{PREFIX}server_assets"'))
            for tbl, col in refs:
                bak = f"{PREFIX}{tbl}"
                if tbl in backups_live():
                    db.execute(text(f'INSERT INTO "{tbl}" SELECT * FROM "{bak}"'))
            db.commit()

        def backups_live() -> set[str]:
            rows = db.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE :p"),
                {"p": PREFIX + "%"},
            ).scalars().all()
            return {name[len(PREFIX):] for name in rows}

        try:
            for tbl, col in refs:
                db.execute(text(f'DELETE FROM "{tbl}" WHERE "{col}" = ANY(:ids)'), {"ids": asset_ids})
            db.execute(text("DELETE FROM server_assets"))
            db.commit()
            seed_initial_data(db)
        except Exception:
            db.rollback()
            restore()
            for name in backups_live():
                db.execute(text(f'DROP TABLE IF EXISTS "{PREFIX}{name}"'))
            db.commit()
            raise

        restore()
        for name in backups_live():
            db.execute(text(f'DROP TABLE IF EXISTS "{PREFIX}{name}"'))
        db.commit()

        after = [r[0] for r in db.execute(text("SELECT hostname FROM server_assets ORDER BY id")).all()]
        print("assets after topup:", after)
        for table in (
            "server_assets",
            "metric_snapshots",
            "alert_events",
            "alert_rules",
            "system_logs",
            "notification_channels",
            "app_servers",
            "applications",
        ):
            print(table, db.execute(text(f"SELECT count(*) FROM {table}")).scalar())
        print(
            "restored asset rows:",
            [tuple(r) for r in db.execute(text("SELECT id, hostname, auth_type FROM server_assets WHERE id = 1")).all()],
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())

