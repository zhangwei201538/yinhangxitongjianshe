"""Rotate encrypted database fields onto the current primary ``OPS_DATA_KEY``.

Run with the new key in ``OPS_DATA_KEY`` and old key(s) still available through
``OPS_DATA_KEY_PREVIOUS`` or ``OPS_DATA_KEYS``. Use ``--dry-run`` first to validate
every ciphertext and count values that need rotation. The rotation is idempotent and
commits atomically: a corrupt/undecryptable value aborts the entire run.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Iterable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from backend.core.crypto import (
    PREFIX,
    CredentialDecryptionError,
    rotate_text,
    rotation_needed,
)

# Fixed, code-owned identifiers only; no user input is interpolated into SQL.
ENCRYPTED_COLUMNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("server_assets", ("ssh_password", "ssh_key")),
    ("notification_channels", ("config_json",)),
    ("paas_integrations", ("gitea_token", "coolify_token")),
    ("app_variables", ("value_enc",)),
    ("aam_signing_keys", ("private_pem_encrypted",)),
    ("aam_mfa_credentials", ("secret_encrypted",)),
)


def _existing_targets(conn) -> Iterable[tuple[str, tuple[str, ...]]]:
    inspector = inspect(conn)
    for table, columns in ENCRYPTED_COLUMNS:
        if not inspector.has_table(table):
            continue
        available = {column["name"] for column in inspector.get_columns(table)}
        present = tuple(column for column in columns if column in available)
        if present:
            yield table, present


def rotate_database(db: Session, *, dry_run: bool = False) -> dict:
    """Re-encrypt every ciphertext not readable by the primary key.

    Returns counts only; never returns plaintext or key material.
    """
    result = {
        "dry_run": bool(dry_run),
        "scanned": 0,
        "needing_rotation": 0,
        "rotated": 0,
        "tables": {},
    }
    try:
        for table, columns in list(_existing_targets(db.get_bind())):
            column_sql = ", ".join(columns)
            rows = db.execute(
                text(f"SELECT id, {column_sql} FROM {table} ORDER BY id ASC")
            ).mappings().all()
            for row in rows:
                updates: dict[str, str] = {}
                for column in columns:
                    value = row[column]
                    if not isinstance(value, str) or not value:
                        continue
                    if value.startswith("enc:") and not value.startswith(PREFIX):
                        raise CredentialDecryptionError(
                            f"{table}.{column} 使用了不支持的密文版本前缀"
                        )
                    if not value.startswith(PREFIX):
                        continue
                    result["scanned"] += 1
                    if not rotation_needed(value):
                        continue
                    result["needing_rotation"] += 1
                    result["tables"][table] = result["tables"].get(table, 0) + 1
                    if not dry_run:
                        updates[column] = rotate_text(value)
                if updates and not dry_run:
                    assignments = ", ".join(f"{column} = :{column}" for column in updates)
                    params = dict(updates)
                    params["__row_id"] = row["id"]
                    db.execute(
                        text(f"UPDATE {table} SET {assignments} WHERE id = :__row_id"),
                        params,
                    )
                    result["rotated"] += len(updates)
        if dry_run:
            db.rollback()
        else:
            db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "使用 OPS_DATA_KEY 主密钥轮换数据库中的字段密文"
            "（历史密钥通过 OPS_DATA_KEY_PREVIOUS/OPS_DATA_KEYS 提供）"
        )
    )
    parser.add_argument("--dry-run", action="store_true", help="只校验并统计待轮换字段，不写入数据库")
    args = parser.parse_args(argv)

    from backend.core.database import SessionLocal

    db = SessionLocal()
    try:
        result = rotate_database(db, dry_run=args.dry_run)
    except CredentialDecryptionError as exc:
        print(f"字段密钥轮换中止: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI must return non-zero, not dump secrets
        print(f"字段密钥轮换失败: {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
