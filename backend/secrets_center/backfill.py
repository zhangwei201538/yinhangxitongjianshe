"""Explicit, idempotent one-shot backfill: existing credential sources -> ledger rows only.

Nothing here decrypts, copies, re-encrypts or mutates source tables. Source presence is
checked with raw SQL (or configuration presence) so even the ciphertext never enters the
application layer. Re-running skips any (provider, provider_ref) already present.

CLI:  python -m backend.secrets_center.backfill [--dry-run]
API:  POST /api/v1/secrets/assets/backfill  (admin only)
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.secrets_center.models import SecretsAsset
from backend.secrets_center.service import (
    SecretConflictError,
    add_access_event,
    metadata_digest,
    record_secret_audit,
)

REGISTRY_ENVIRONMENTS = ("dev", "preprod", "prod")
_KNOWN_ENVIRONMENTS = {"dev", "preprod", "prod", "production", "staging", "test"}


def _candidate(
    *,
    name: str,
    kind: str,
    environment: str,
    provider: str,
    provider_ref: str,
    source_table_ref: str,
    labels: Dict[str, str],
    owner: str = "",
) -> Dict[str, Any]:
    return {
        "name": name[:200],
        "kind": kind,
        "environment": environment[:64],
        "owner": owner[:128],
        "provider": provider[:64],
        "provider_ref": provider_ref[:256],
        "version": "1",
        "labels": labels,
        "source_table_ref": source_table_ref[:256],
    }


def _environment_from_tags(raw: Any) -> str:
    if not raw:
        return "default"
    try:
        tags = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return "default"
    if isinstance(tags, dict):
        value = str(tags.get("env") or tags.get("environment") or "").strip().lower()
        if value in _KNOWN_ENVIRONMENTS:
            return "prod" if value == "production" else value
        return "default"
    if isinstance(tags, list):
        for tag in tags:
            value = str(tag).strip().lower()
            if value.startswith(("env:", "env=")):
                value = value[4:]
            if value in _KNOWN_ENVIRONMENTS:
                return "prod" if value == "production" else value
    return "default"


def _server_asset_candidates(db: Session) -> List[Dict[str, Any]]:
    if not inspect(db.get_bind()).has_table("server_assets"):
        return []
    rows = db.execute(
        text(
            "SELECT id, hostname, ssh_user, auth_type, tags, "
            "CASE WHEN ssh_password IS NOT NULL AND ssh_password <> '' THEN 1 ELSE 0 END AS has_password, "
            "CASE WHEN ssh_key IS NOT NULL AND ssh_key <> '' THEN 1 ELSE 0 END AS has_key "
            "FROM server_assets ORDER BY id ASC"
        )
    ).fetchall()
    candidates: List[Dict[str, Any]] = []
    for row in rows:
        asset_id, hostname, ssh_user, auth_type, tags = row[0], row[1], row[2], row[3], row[4]
        has_password, has_key = int(row[5] or 0), int(row[6] or 0)
        if not has_password and not has_key:
            continue
        labels = {
            "auth_type": str(auth_type or ""),
            "ssh_user": str(ssh_user or ""),
            "verifiable": "false",
            "backfill_source": "server_assets",
        }
        candidates.append(
            _candidate(
                name=f"服务器凭据: {hostname or asset_id} ({ssh_user or '-'})",
                kind="ssh_key",
                environment=_environment_from_tags(tags),
                provider="server_assets",
                provider_ref=f"server_assets:{asset_id}",
                source_table_ref=f"server_assets:{asset_id}",
                labels=labels,
            )
        )
    return candidates


def _notification_channel_candidates(db: Session) -> List[Dict[str, Any]]:
    if not inspect(db.get_bind()).has_table("notification_channels"):
        return []
    rows = db.execute(
        text(
            "SELECT id, name, channel_type, "
            "CASE WHEN config_json IS NOT NULL AND config_json <> '' THEN 1 ELSE 0 END AS has_config "
            "FROM notification_channels ORDER BY id ASC"
        )
    ).fetchall()
    candidates: List[Dict[str, Any]] = []
    for row in rows:
        channel_id, name, channel_type, has_config = row[0], row[1], row[2], int(row[3] or 0)
        if not has_config:
            continue
        candidates.append(
            _candidate(
                name=f"通知渠道密钥: {name or channel_id}",
                kind="channel_secret",
                environment="default",
                provider="notification_channels",
                provider_ref=f"notification_channels:{channel_id}",
                source_table_ref=f"notification_channels:{channel_id}",
                labels={
                    "channel_type": str(channel_type or ""),
                    "verifiable": "false",
                    "backfill_source": "notification_channels",
                },
            )
        )
    return candidates


def _registry_candidates() -> List[Dict[str, Any]]:
    from backend.core import config as core_config

    creds_map = getattr(core_config.settings, "REGISTRY_CREDENTIALS", {}) or {}
    candidates: List[Dict[str, Any]] = []
    for env_name in REGISTRY_ENVIRONMENTS:
        raw = creds_map.get(env_name, ("", ""))
        if isinstance(raw, (tuple, list)) and len(raw) >= 2:
            username, password = raw[0], raw[1]
        else:
            username, password = "", ""
        username = str(username or "").strip()
        password = str(password or "")
        if not username and not password:
            continue
        upper = env_name.upper()
        candidates.append(
            _candidate(
                name=f"镜像库凭据（{env_name}）",
                kind="registry_credential",
                environment=env_name,
                provider="env",
                provider_ref=f"registry:{env_name}",
                source_table_ref=f"env:OPS_REGISTRY_{upper}_PASSWORD",
                owner="platform",
                labels={
                    "env_user_var": f"OPS_REGISTRY_{upper}_USER",
                    "env_password_var": f"OPS_REGISTRY_{upper}_PASSWORD",
                    "verifiable": "false",
                    "backfill_source": "registry",
                },
            )
        )
    return candidates


def _llm_key_candidates(db: Session) -> List[Dict[str, Any]]:
    if not inspect(db.get_bind()).has_table("release_audit_settings"):
        return []
    rows = db.execute(
        text("SELECT key, value FROM release_audit_settings WHERE key IN ('llm_api_key', 'llm_mode')")
    ).fetchall()
    values = {str(row[0]): ("" if row[1] is None else str(row[1])) for row in rows}
    if not values.get("llm_api_key"):
        return []
    mode = values.get("llm_mode") or "mock"
    return [
        _candidate(
            name="发布审核 LLM API Key",
            kind="api_secret",
            environment="default",
            provider="env",
            provider_ref="release_audit_settings:llm_api_key",
            source_table_ref="release_audit_settings:llm_api_key",
            owner="release_audit",
            labels={
                "verifiable": "false",
                "llm_mode": mode[:32],
                "backfill_source": "llm_key",
            },
        )
    ]


def backfill_secret_ledger(
    db: Session,
    *,
    actor: str = "system:backfill",
    dry_run: bool = False,
    client_ip: str = "127.0.0.1",
) -> Dict[str, Any]:
    """Create ledger rows for existing credentials without copying any secret material.

    Idempotent: a source row is skipped when a ledger row with the same
    ``(provider, provider_ref)`` already exists (regardless of version). Returns counts.
    """
    candidates = [
        *_server_asset_candidates(db),
        *_notification_channel_candidates(db),
        *_registry_candidates(),
        *_llm_key_candidates(db),
    ]
    created = 0
    skipped = 0
    by_source: Dict[str, int] = {
        "server_assets": 0,
        "notification_channels": 0,
        "registry": 0,
        "llm_key": 0,
    }
    now = utc_now()
    for _index, spec in enumerate(candidates):
        exists = (
            db.query(SecretsAsset.id)
            .filter(
                SecretsAsset.provider == spec["provider"],
                SecretsAsset.provider_ref == spec["provider_ref"],
            )
            .first()
        )
        if exists is not None:
            skipped += 1
            continue
        created += 1
        source = str(spec["labels"].get("backfill_source") or spec["provider"])
        by_source[source] = by_source.get(source, 0) + 1
        if dry_run:
            continue
        asset = SecretsAsset(
            name=spec["name"],
            kind=spec["kind"],
            environment=spec["environment"],
            owner=spec["owner"],
            provider=spec["provider"],
            provider_ref=spec["provider_ref"],
            version=spec["version"],
            fingerprint="",
            not_before=None,
            not_after=None,
            expires_at=None,
            rotation_days=None,
            status="active",
            last_rotated_at=None,
            last_verified_at=None,
            labels_json=json.dumps(spec["labels"], ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            source_table_ref=spec["source_table_ref"],
            public_cert_pem=None,
            created_at=now,
            updated_at=now,
        )
        db.add(asset)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise SecretConflictError("回填过程中出现并发唯一键冲突，请重试") from exc
        add_access_event(
            db,
            asset_id=asset.id,
            actor=actor,
            action="backfill",
            result="created",
            digest=metadata_digest(asset, action="backfill", extra={"source": spec["provider"]}),
            created_at=now,
        )

    if dry_run:
        return {"created": created, "skipped": skipped, "dry_run": True, "by_source": by_source}

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SecretConflictError("回填过程中出现并发唯一键冲突，请重试") from exc
    total = db.query(SecretsAsset.id).count()
    record_secret_audit(
        db,
        actor=actor,
        action="backfill",
        target="secrets_assets",
        detail=(
            f"created={created}, skipped={skipped}, ledger_total={total}, "
            f"by_source={json.dumps(by_source, sort_keys=True)}"
        ),
        client_ip=client_ip,
    )
    return {"created": created, "skipped": skipped, "dry_run": False, "by_source": by_source}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.secrets_center.backfill",
        description="D-52 凭据与证书台账一次性回填（只建台账，不复制密文、不改原表）",
    )
    parser.add_argument("--dry-run", action="store_true", help="仅统计将创建/跳过的数量，不写数据库")
    parser.add_argument("--actor", default="cli:secrets-backfill", help="事件/审计记录中的操作者标识")
    args = parser.parse_args(argv)

    from backend.core.database import SessionLocal, init_db

    init_db()
    db = SessionLocal()
    try:
        stats = backfill_secret_ledger(db, actor=args.actor, dry_run=bool(args.dry_run))
    finally:
        db.close()
    sys.stdout.write(json.dumps({"checked_at": utc_iso_z(utc_now()), "result": stats}, ensure_ascii=False))
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess in tests
    raise SystemExit(main())
