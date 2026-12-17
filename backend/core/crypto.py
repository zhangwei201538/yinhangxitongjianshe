"""Field-level encryption for secrets at rest (SSH passwords / private keys / channel config).

Uses Fernet (AES-128-CBC + HMAC). Production requires an explicit ``OPS_DATA_KEY``;
development/test may derive a key from ``OPS_SECRET_KEY``. Ciphertext is prefixed with
``enc:v1:``; legacy plaintext rows remain readable and are encrypted by the startup
migration (and refreshed on their next write).
"""
import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.types import Text, TypeDecorator

from backend.core.config import settings

logger = logging.getLogger("uvicorn.error")

PREFIX = "enc:v1:"


def _fernet() -> Fernet:
    raw = settings.effective_data_key()
    if not raw:
        raise RuntimeError("OPS_DATA_KEY 未配置，无法加解密凭据")
    key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_text(value: str) -> str:
    if not value or value.startswith(PREFIX):
        return value
    return PREFIX + _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_text(value: str) -> str:
    if not value or not value.startswith(PREFIX):
        return value  # empty or legacy plaintext
    try:
        return _fernet().decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken:
        # Key changed or data corrupted: never leak ciphertext as a credential,
        # but this must be observable (otherwise credentials silently stop working).
        logger.warning(
            "凭据解密失败（OPS_DATA_KEY/SECRET_KEY 可能已变更或密文损坏）；已返回空值"
        )
        return ""


class EncryptedText(TypeDecorator):
    """Transparent encrypt-on-write / decrypt-on-read column type."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt_text(value) if value else value

    def process_result_value(self, value, dialect):
        return decrypt_text(value) if value else value


def encrypt_legacy_credentials(db) -> int:
    """One-off, idempotent migration: encrypt plaintext credentials already stored in the DB."""
    from sqlalchemy import text

    rows = db.execute(text("SELECT id, ssh_password, ssh_key FROM server_assets")).fetchall()
    changed = 0
    for rid, pw, key in rows:
        new_pw = encrypt_text(pw) if pw else pw
        new_key = encrypt_text(key) if key else key
        if new_pw != pw or new_key != key:
            db.execute(
                text("UPDATE server_assets SET ssh_password=:p, ssh_key=:k WHERE id=:i"),
                {"p": new_pw, "k": new_key, "i": rid},
            )
            changed += 1
    if changed:
        db.commit()
    return changed + _encrypt_channel_configs(db)


def _encrypt_channel_configs(db) -> int:
    from sqlalchemy import text

    rows = db.execute(text("SELECT id, config_json FROM notification_channels")).fetchall()
    n = 0
    for rid, cfg in rows:
        if cfg and not cfg.startswith(PREFIX):
            db.execute(
                text("UPDATE notification_channels SET config_json=:c WHERE id=:i"),
                {"c": encrypt_text(cfg), "i": rid},
            )
            n += 1
    if n:
        db.commit()
    return n
