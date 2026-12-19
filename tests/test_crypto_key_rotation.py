"""D-15: MultiFernet key rotation, explicit decryption errors and rotation script."""
from __future__ import annotations

import logging

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.core.config import settings
from backend.core.crypto import (
    PREFIX,
    CredentialDecryptionError,
    decrypt_text,
    encrypt_text,
    rotate_text,
    rotation_needed,
)
from backend.scripts.rotate_data_key import rotate_database

OLD_KEY = "old-data-key-0123456789abcdef0123456789abcdef"
NEW_KEY = "new-data-key-0123456789abcdef0123456789abcdef"
SECONDARY_KEY = "secondary-key-0123456789abcdef0123456789abcdef"


def _session_with_credential_tables():
    engine = create_engine("sqlite://", future=True)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE server_assets ("
                "id INTEGER PRIMARY KEY, ssh_password TEXT, ssh_key TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE notification_channels ("
                "id INTEGER PRIMARY KEY, config_json TEXT)"
            )
        )
    return sessionmaker(bind=engine)()


def test_multi_fernet_decrypts_old_ciphertext_while_new_writes_use_primary(monkeypatch):
    monkeypatch.setattr(settings, "DATA_KEY", OLD_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    monkeypatch.setattr(settings, "DATA_KEYS", "")
    old_cipher = encrypt_text("legacy-secret")

    monkeypatch.setattr(settings, "DATA_KEY", NEW_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", OLD_KEY)
    new_cipher = encrypt_text("current-secret")

    assert old_cipher.startswith(PREFIX) and new_cipher.startswith(PREFIX)
    assert decrypt_text(old_cipher) == "legacy-secret"
    assert decrypt_text(new_cipher) == "current-secret"
    assert rotation_needed(old_cipher) is True
    assert rotation_needed(new_cipher) is False

    # A previous-key-only ring (DATA_KEYS list) also decrypts historical ciphertext.
    monkeypatch.setattr(settings, "DATA_KEY", NEW_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    monkeypatch.setattr(settings, "DATA_KEYS", f"{SECONDARY_KEY},{OLD_KEY}")
    assert decrypt_text(old_cipher) == "legacy-secret"

    # Once the old key is removed, historical ciphertext fails explicitly, never as "".
    monkeypatch.setattr(settings, "DATA_KEYS", "")
    with pytest.raises(CredentialDecryptionError):
        decrypt_text(old_cipher)


def test_invalid_ciphertext_raises_and_logs_error_without_empty_fallback(caplog):
    with caplog.at_level(logging.ERROR, logger="uvicorn.error"):
        with pytest.raises(CredentialDecryptionError) as excinfo:
            decrypt_text(PREFIX + "not-a-valid-token")
    assert "解密失败" in str(excinfo.value)
    assert any("凭据解密失败" in record.getMessage() for record in caplog.records)


def test_rotate_text_reencrypts_old_token_under_primary(monkeypatch):
    monkeypatch.setattr(settings, "DATA_KEY", OLD_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    monkeypatch.setattr(settings, "DATA_KEYS", "")
    old_cipher = encrypt_text("rotate-me")
    monkeypatch.setattr(settings, "DATA_KEY", NEW_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", OLD_KEY)

    rotated = rotate_text(old_cipher)
    assert rotated != old_cipher and rotated.startswith(PREFIX)
    assert decrypt_text(rotated) == "rotate-me"
    assert rotation_needed(rotated) is False
    assert rotate_text(rotated) == rotated

    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    with pytest.raises(CredentialDecryptionError):
        decrypt_text(old_cipher)
    assert decrypt_text(rotated) == "rotate-me"


def test_rotation_database_dry_run_apply_idempotent_and_atomic(monkeypatch):
    monkeypatch.setattr(settings, "DATA_KEY", OLD_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    monkeypatch.setattr(settings, "DATA_KEYS", "")
    old_pw = encrypt_text("pw-secret")
    old_key = encrypt_text("PEM-SECRET-MATERIAL")
    old_cfg = encrypt_text('{"token":"cfg-secret"}')

    db = _session_with_credential_tables()
    try:
        db.execute(
            text(
                "INSERT INTO server_assets (id, ssh_password, ssh_key) VALUES (1, :p, :k)"
            ),
            {"p": old_pw, "k": old_key},
        )
        db.execute(
            text("INSERT INTO notification_channels (id, config_json) VALUES (1, :c)"),
            {"c": old_cfg},
        )
        db.commit()

        monkeypatch.setattr(settings, "DATA_KEY", NEW_KEY)
        monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", OLD_KEY)

        dry = rotate_database(db, dry_run=True)
        assert dry["dry_run"] is True
        assert dry["needing_rotation"] == 3
        assert dry["rotated"] == 0
        raw = db.execute(
            text("SELECT ssh_password, ssh_key FROM server_assets WHERE id=1")
        ).one()
        assert raw[0] == old_pw and raw[1] == old_key

        applied = rotate_database(db, dry_run=False)
        assert applied["needing_rotation"] == 3
        assert applied["rotated"] == 3
        raw = db.execute(
            text("SELECT ssh_password, ssh_key FROM server_assets WHERE id=1")
        ).one()
        cfg = db.execute(
            text("SELECT config_json FROM notification_channels WHERE id=1")
        ).scalar()
        assert raw[0] != old_pw and raw[1] != old_key and cfg != old_cfg
        assert decrypt_text(raw[0]) == "pw-secret"
        assert decrypt_text(raw[1]) == "PEM-SECRET-MATERIAL"
        assert decrypt_text(cfg) == '{"token":"cfg-secret"}'

        again = rotate_database(db, dry_run=False)
        assert again["needing_rotation"] == 0 and again["rotated"] == 0
        assert db.execute(
            text("SELECT ssh_password FROM server_assets WHERE id=1")
        ).scalar() == raw[0]

        # The rotated rows unlock with the primary key alone.
        monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
        assert decrypt_text(raw[0]) == "pw-secret"
        assert decrypt_text(cfg) == '{"token":"cfg-secret"}'
        with pytest.raises(CredentialDecryptionError):
            decrypt_text(old_pw)
    finally:
        db.close()


def test_rotation_aborts_all_rows_on_undecryptable_value(monkeypatch):
    monkeypatch.setattr(settings, "DATA_KEY", OLD_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    monkeypatch.setattr(settings, "DATA_KEYS", "")
    good = encrypt_text("good-secret")
    db = _session_with_credential_tables()
    try:
        db.execute(
            text(
                "INSERT INTO server_assets (id, ssh_password, ssh_key) VALUES "
                "(1, :good, ''), (2, :bad, '')"
            ),
            {"good": good, "bad": PREFIX + "corrupted-token"},
        )
        db.commit()
        monkeypatch.setattr(settings, "DATA_KEY", NEW_KEY)
        monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", OLD_KEY)
        with pytest.raises(CredentialDecryptionError):
            rotate_database(db, dry_run=False)
        rows = db.execute(
            text("SELECT id, ssh_password FROM server_assets ORDER BY id")
        ).all()
        assert [row[1] for row in rows] == [good, PREFIX + "corrupted-token"]
    finally:
        db.close()
