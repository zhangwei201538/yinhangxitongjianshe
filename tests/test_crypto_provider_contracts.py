"""D-48 regression tests for fail-closed crypto configuration and provider contracts."""

from __future__ import annotations

from typing import Optional

import pytest
from cryptography.fernet import InvalidToken

from backend.core import crypto
from backend.core.config import settings

OLD_KEY = "old-rotation-contract-key-0123456789abcdef"
NEW_KEY = "new-rotation-contract-key-0123456789abcdef"


class MemoryCipher(crypto.CipherBackend):
    algorithm = "memory-test"
    available = True

    def __init__(self, name: str = "memory-cipher") -> None:
        self.name = name

    def encrypt(self, plaintext: str) -> str:
        return "mem:" + plaintext[::-1]

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext.startswith("mem:"):
            raise crypto.CredentialDecryptionError("bad memory envelope")
        return ciphertext[4:][::-1]


class MemorySecretProvider(crypto.SecretProvider):
    implemented = True

    def __init__(self, name: str = "memory-secret", value: Optional[str] = "resolved-value") -> None:
        self.name = name
        self.value = value

    @property
    def configured(self) -> bool:
        return True

    def get_secret(self, name: str) -> Optional[str]:
        return self.value if name == "known" else None


def _clear_data_keys(monkeypatch) -> None:
    monkeypatch.setattr(settings, "DATA_KEY", "")
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    monkeypatch.setattr(settings, "DATA_KEYS", "")


def test_missing_data_key_fails_closed_for_field_crypto_and_fernet(monkeypatch):
    _clear_data_keys(monkeypatch)
    monkeypatch.setattr(settings, "SECRET_KEY", "")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    fernet = crypto.get_cipher_backend("fernet")

    assert settings.effective_data_keys() == []
    assert fernet.available is False
    assert crypto.crypto_backend_status()["fernet"]["status"] == "unconfigured"
    with pytest.raises(crypto.CredentialDecryptionError, match="OPS_DATA_KEY"):
        crypto.encrypt_text("bank-secret")
    with pytest.raises(crypto.CryptoBackendUnavailable):
        fernet.encrypt("bank-secret")
    with pytest.raises(crypto.CryptoBackendUnavailable):
        fernet.decrypt(crypto.PREFIX + "token")
    with pytest.raises(crypto.CredentialDecryptionError):
        crypto.rotate_text(crypto.PREFIX + "token")


def test_rotation_is_primary_driven_and_corrupt_tokens_never_look_rotated(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DATA_KEY", OLD_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    monkeypatch.setattr(settings, "DATA_KEYS", "")
    old_cipher = crypto.encrypt_text("rotation-secret")

    monkeypatch.setattr(settings, "DATA_KEY", NEW_KEY)
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", OLD_KEY)
    assert crypto.rotation_needed(old_cipher) is True
    rotated = crypto.rotate_text(old_cipher)
    assert rotated != old_cipher
    assert crypto.decrypt_text(rotated) == "rotation-secret"
    assert crypto.rotation_needed(rotated) is False
    assert crypto.rotate_text(rotated) == rotated

    corrupt = crypto.PREFIX + "not-a-fernet-token"
    with pytest.raises(crypto.CredentialDecryptionError) as excinfo:
        crypto.rotation_needed(corrupt)
    assert isinstance(excinfo.value.__cause__, (InvalidToken, ValueError, UnicodeError))
    with pytest.raises(crypto.CredentialDecryptionError):
        crypto.rotate_text(corrupt)

    # Removing the historical key must leave the rotated token readable and the old one explicit.
    monkeypatch.setattr(settings, "DATA_KEY_PREVIOUS", "")
    assert crypto.decrypt_text(rotated) == "rotation-secret"
    with pytest.raises(crypto.CredentialDecryptionError):
        crypto.decrypt_text(old_cipher)


def test_builtin_kms_and_vault_stubs_stay_unconfigured_even_with_env_inputs(monkeypatch):
    monkeypatch.setattr(settings, "VAULT_ADDR", "https://vault.fixture")
    monkeypatch.setattr(settings, "VAULT_TOKEN", "vault-token-not-a-client")
    monkeypatch.setattr(settings, "KMS_KEY_ID", "kms-key-id-not-a-client")

    vault = crypto.get_secret_provider("vault")
    kms = crypto.get_secret_provider("kms")
    assert vault.configuration_present is True
    assert vault.implemented is False
    assert vault.configured is False
    assert vault.status()["status"] == "unconfigured"
    assert vault.status()["implemented"] is False
    with pytest.raises(crypto.SecretProviderUnavailable, match="适配桩"):
        vault.get_secret("bank/data-key")

    assert kms.configuration_present is True
    assert kms.implemented is False
    assert kms.configured is False
    assert kms.status()["status"] == "unconfigured"
    with pytest.raises(crypto.SecretProviderUnavailable, match="适配桩"):
        kms.get_secret("bank/data-key")
    status = crypto.secret_provider_status()
    assert status["vault"]["status"] == "unconfigured"
    assert status["kms"]["status"] == "unconfigured"

    env_provider = crypto.get_secret_provider("env")
    assert env_provider.configured is True and env_provider.status()["configured"] is True
    monkeypatch.setenv("OPS_TEST_CONTRACT_ALIAS", "inline-value")
    assert env_provider.get_secret("OPS_TEST_CONTRACT_ALIAS") == "inline-value"
    assert env_provider.get_secret("OPS_TEST_CONTRACT_MISSING") is None


def test_builtin_stubs_without_inputs_fail_explicitly(monkeypatch):
    monkeypatch.setattr(settings, "VAULT_ADDR", "")
    monkeypatch.setattr(settings, "VAULT_TOKEN", "")
    monkeypatch.setattr(settings, "KMS_KEY_ID", "")
    with pytest.raises(crypto.SecretProviderUnavailable, match="未配置"):
        crypto.get_secret_provider("vault").get_secret("bank/data-key")
    with pytest.raises(crypto.SecretProviderUnavailable, match="未配置"):
        crypto.get_secret_provider("kms").get_secret("bank/data-key")
    for name in ("sm3", "sm4"):
        backend = crypto.get_cipher_backend(name)
        assert backend.available is False
        with pytest.raises(crypto.CryptoBackendUnavailable, match="未启用"):
            backend.encrypt("bank-secret")


def test_registration_contract_normalizes_names_rejects_duplicates_and_replaces(monkeypatch):
    monkeypatch.setattr(crypto, "_CIPHER_BACKENDS", dict(crypto._CIPHER_BACKENDS))
    monkeypatch.setattr(crypto, "_SECRET_PROVIDERS", dict(crypto._SECRET_PROVIDERS))
    first = MemoryCipher("  CaseCipher  ")
    crypto.register_cipher_backend(first)
    assert crypto.get_cipher_backend(" casecipher ") is first
    assert crypto.list_cipher_backends()["casecipher"]["name"] == "casecipher"
    assert crypto.get_cipher_backend(" gm ") is crypto.get_cipher_backend("sm4")
    with pytest.raises(ValueError, match="已注册"):
        crypto.register_cipher_backend(MemoryCipher("CASECIPHER"))
    replacement = MemoryCipher("casecipher")
    crypto.register_cipher_backend(replacement, replace=True)
    assert crypto.get_cipher_backend("casecipher") is replacement
    assert crypto.unregister_cipher_backend("CaseCipher") is True
    with pytest.raises(KeyError):
        crypto.get_cipher_backend("casecipher")
    with pytest.raises(ValueError, match="不可注销"):
        crypto.unregister_cipher_backend(" FERNET ")
    with pytest.raises(TypeError):
        crypto.register_cipher_backend(object())
    with pytest.raises(TypeError, match="不能为空"):
        crypto.register_cipher_backend(MemoryCipher("   "))

    # Replacing a reserved GM backend is visible to readiness/status consumers.
    crypto.register_cipher_backend(MemoryCipher("sm4"), replace=True)
    assert crypto.crypto_backend_status()["sm4"]["available"] is True
    assert crypto.crypto_backend_status()["sm4"]["status"] == "available"

    provider = MemorySecretProvider("  BankProvider  ")
    crypto.register_secret_provider(provider)
    assert crypto.get_secret_provider("bankprovider") is provider
    assert crypto.get_secret_provider(" bankprovider ").get_secret("known") == "resolved-value"
    assert crypto.secret_provider_status()["bankprovider"]["status"] == "configured"
    with pytest.raises(ValueError, match="已注册"):
        crypto.register_secret_provider(MemorySecretProvider("BANKPROVIDER"))
    crypto.register_secret_provider(MemorySecretProvider("bankprovider", "replacement"), replace=True)
    assert crypto.get_secret_provider("bankprovider").get_secret("known") == "replacement"
    with pytest.raises(TypeError):
        crypto.register_secret_provider(object())
    with pytest.raises(TypeError, match="不能为空"):
        crypto.register_secret_provider(MemorySecretProvider("   "))
    with pytest.raises(KeyError):
        crypto.get_secret_provider("not-registered")


def test_provider_exceptions_propagate_unchanged_without_empty_or_fake_results(monkeypatch):
    monkeypatch.setattr(crypto, "_CIPHER_BACKENDS", dict(crypto._CIPHER_BACKENDS))
    monkeypatch.setattr(crypto, "_SECRET_PROVIDERS", dict(crypto._SECRET_PROVIDERS))

    class BackendBoom(RuntimeError):
        pass

    class BrokenCipher(MemoryCipher):
        def encrypt(self, plaintext: str) -> str:
            raise BackendBoom("cipher backend exploded")

        def decrypt(self, ciphertext: str) -> str:
            raise BackendBoom("cipher backend exploded")

    class BrokenSecret(crypto.SecretProvider):
        name = "broken-secret"

        @property
        def configured(self) -> bool:
            return True

        def get_secret(self, name: str) -> Optional[str]:
            raise BackendBoom("secret backend exploded")

    broken_cipher = BrokenCipher("broken-cipher")
    broken_secret = BrokenSecret()
    crypto.register_cipher_backend(broken_cipher)
    crypto.register_secret_provider(broken_secret)
    with pytest.raises(BackendBoom, match="cipher backend exploded"):
        crypto.get_cipher_backend("broken-cipher").encrypt("x")
    with pytest.raises(BackendBoom, match="secret backend exploded"):
        crypto.get_secret_provider("broken-secret").get_secret("x")

    # Stub adapters must not silently fall back to the environment or an empty secret.
    monkeypatch.setattr(settings, "KMS_KEY_ID", "configured-but-still-a-stub")
    with pytest.raises(crypto.SecretProviderUnavailable) as excinfo:
        crypto.get_secret_provider("kms").get_secret("any")
    assert "适配桩" in str(excinfo.value)

