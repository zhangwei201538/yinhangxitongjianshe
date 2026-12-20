"""Field-level encryption for secrets at rest (SSH passwords / private keys / channel config).

Uses :class:`cryptography.fernet.MultiFernet` (AES-128-CBC + HMAC). Production requires
an explicit ``OPS_DATA_KEY`` as the primary write key; ``OPS_DATA_KEY_PREVIOUS`` or the
comma-separated ``OPS_DATA_KEYS`` list can add historical decryption keys during a smooth
rotation. Ciphertext keeps the versioned ``enc:v1:`` envelope; legacy plaintext rows remain
readable and are encrypted by the startup migration. A token that no configured key can
authenticate raises :class:`CredentialDecryptionError` instead of becoming an empty
credential.
"""
import base64
import hashlib
import logging
import os
import threading
from abc import ABC, abstractmethod
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy.types import Text, TypeDecorator

from backend.core.config import settings

logger = logging.getLogger("uvicorn.error")

PREFIX = "enc:v1:"


class CredentialDecryptionError(RuntimeError):
    """Ciphertext is corrupt or no configured key version can decrypt it."""


def _derive_key(raw: str) -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())


def _fernets() -> list[Fernet]:
    raw_keys = settings.effective_data_keys()
    if not raw_keys:
        raise CredentialDecryptionError("OPS_DATA_KEY 未配置，无法加解密凭据")
    return [Fernet(_derive_key(raw)) for raw in raw_keys]


def _primary_fernet() -> Fernet:
    return _fernets()[0]


def _multi_fernet() -> MultiFernet:
    return MultiFernet(_fernets())


def is_encrypted(value: str) -> bool:
    """True for a value carrying the supported versioned ciphertext envelope."""
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt_text(value: str) -> str:
    if not value or is_encrypted(value):
        return value
    return PREFIX + _multi_fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_text(value: str) -> str:
    if not value or not is_encrypted(value):
        return value  # empty or legacy plaintext
    multi = _multi_fernet()
    try:
        return multi.decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError, ValueError) as exc:
        # Never leak ciphertext, and never return "" as if decryption succeeded.
        logger.error("凭据解密失败：密文损坏或当前密钥环未包含对应版本密钥")
        raise CredentialDecryptionError(
            "凭据解密失败：密文损坏或当前密钥环未包含对应版本密钥"
        ) from exc


def rotation_needed(value: str) -> bool:
    """Return True when a configured ciphertext is not decryptable by the primary key.

    Raises :class:`CredentialDecryptionError` for corrupt ciphertext or a key ring that
    cannot decrypt the value at all (so callers never classify it as "already rotated").
    """
    if not value or not is_encrypted(value):
        return False
    try:
        token = value[len(PREFIX):].encode("ascii")
        _primary_fernet().decrypt(token)
        return False
    except (InvalidToken, UnicodeEncodeError, ValueError):
        # Validates against the complete key ring and raises a clear error if corrupt.
        decrypt_text(value)
        return True


def rotate_text(value: str) -> str:
    """Return ``value`` re-encrypted with the primary key, or unchanged when already primary."""
    if not value or not is_encrypted(value):
        return value
    if not rotation_needed(value):
        return value
    return encrypt_text(decrypt_text(value))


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
        if cfg and not is_encrypted(cfg):
            db.execute(
                text("UPDATE notification_channels SET config_json=:c WHERE id=:i"),
                {"c": encrypt_text(cfg), "i": rid},
            )
            n += 1
    if n:
        db.commit()
    return n


# ---------------------------------------------------------------------------
# Pluggable enterprise crypto / secret providers (D-24)
# ---------------------------------------------------------------------------


class CryptoBackendUnavailable(RuntimeError):
    """A registered cipher backend exists but its library/provider is not enabled."""


class SecretProviderUnavailable(RuntimeError):
    """A secret provider is absent, unconfigured, or unreachable; never return fake secrets."""


class CipherBackend(ABC):
    """Encryption-at-rest provider contract."""

    name: str = "base"
    algorithm: str = ""

    @property
    def available(self) -> bool:
        """Whether this backend can be used now; status must never overstate readiness."""
        return False

    @abstractmethod
    def encrypt(self, plaintext: str) -> str:
        raise NotImplementedError

    @abstractmethod
    def decrypt(self, ciphertext: str) -> str:
        raise NotImplementedError

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "algorithm": self.algorithm,
            "available": bool(self.available),
            "status": "available" if self.available else "unconfigured",
        }


class FernetCipherBackend(CipherBackend):
    """Default MultiFernet implementation preserving the existing ``enc:v1:`` envelope."""

    name = "fernet"
    algorithm = "AES-128-CBC+HMAC-SHA256 (MultiFernet)"

    @property
    def available(self) -> bool:
        return bool(settings.effective_data_keys())

    def encrypt(self, plaintext: str) -> str:
        if not self.available:
            raise CryptoBackendUnavailable("OPS_DATA_KEY 未配置，Fernet 后端不可用")
        return encrypt_text(plaintext)

    def decrypt(self, ciphertext: str) -> str:
        if not self.available:
            raise CryptoBackendUnavailable("OPS_DATA_KEY 未配置，Fernet 后端不可用")
        return decrypt_text(ciphertext)


class GmCipherBackend(CipherBackend):
    """SM3/SM4 contract stub. It reports unconfigured until a reviewed GM library is plugged in."""

    algorithm = "SM3/SM4 (pluggable contract)"
    available = False

    def __init__(self, name: str) -> None:
        self.name = name

    def encrypt(self, plaintext: str) -> str:
        raise CryptoBackendUnavailable(
            "国密后端未启用（未加载经审核的 SM3/SM4 提供者）；可通过 register_cipher_backend 注入实现"
        )

    def decrypt(self, ciphertext: str) -> str:
        raise CryptoBackendUnavailable(
            "国密后端未启用（未加载经审核的 SM3/SM4 提供者）；可通过 register_cipher_backend 注入实现"
        )


class SecretProvider(ABC):
    """Dynamic secret lookup contract (e.g. Vault/KMS), separate from field cipher backends."""

    name: str = "base"
    implemented: bool = True

    @property
    def configured(self) -> bool:
        """Only a provider with a usable implementation may report configured."""
        return False

    @abstractmethod
    def get_secret(self, name: str) -> Optional[str]:
        raise NotImplementedError

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "configured": bool(self.configured),
            "implemented": bool(self.implemented),
            "status": "configured" if self.configured else "unconfigured",
        }


class EnvSecretProvider(SecretProvider):
    name = "env"

    @property
    def configured(self) -> bool:
        return True

    def get_secret(self, name: str) -> Optional[str]:
        value = os.getenv(name)
        return value if value else None


class VaultSecretProvider(SecretProvider):
    """Vault HTTP/KV adapter stub. Configuration alone never fabricates secret material."""

    name = "vault"
    implemented = False

    @property
    def configuration_present(self) -> bool:
        return bool(getattr(settings, "VAULT_ADDR", "") and getattr(settings, "VAULT_TOKEN", ""))

    @property
    def configured(self) -> bool:
        # Environment variables alone do not turn this HTTP/KV stub into a usable client.
        return False

    def get_secret(self, name: str) -> Optional[str]:
        if not self.configuration_present:
            raise SecretProviderUnavailable("Vault 未配置（OPS_VAULT_ADDR / OPS_VAULT_TOKEN）")
        raise SecretProviderUnavailable("Vault 适配桩未启用真实客户端；请注入 SecretProvider 实现")


class KmsSecretProvider(SecretProvider):
    name = "kms"
    implemented = False

    @property
    def configuration_present(self) -> bool:
        return bool(getattr(settings, "KMS_KEY_ID", ""))

    @property
    def configured(self) -> bool:
        # A key identifier is configuration input, not a working KMS client.
        return False

    def get_secret(self, name: str) -> Optional[str]:
        if not self.configuration_present:
            raise SecretProviderUnavailable("KMS 未配置（OPS_KMS_KEY_ID）")
        raise SecretProviderUnavailable("KMS 适配桩未启用真实客户端；请注入 SecretProvider 实现")


_BACKEND_LOCK = threading.RLock()
_CIPHER_BACKENDS: dict[str, CipherBackend] = {
    "fernet": FernetCipherBackend(),
    "sm3": GmCipherBackend("sm3"),
    "sm4": GmCipherBackend("sm4"),
}
_SECRET_PROVIDERS: dict[str, SecretProvider] = {
    "env": EnvSecretProvider(),
    "vault": VaultSecretProvider(),
    "kms": KmsSecretProvider(),
}


_CIPHER_ALIASES = {"gm": "sm4", "gmssl": "sm4", "guomi": "sm4"}


def _normalized_name(value: object, *, default: str | None, kind: str) -> str:
    if value is None or value == "":
        if default is not None:
            return default
        raise TypeError(f"{kind} 的 name 不能为空")
    if not isinstance(value, str):
        raise TypeError(f"{kind} name 必须是字符串")
    normalized = value.strip().lower()
    if not normalized:
        if default is not None:
            return default
        raise TypeError(f"{kind} 的 name 不能为空")
    return normalized


def _cipher_key(name: object, *, default: str | None = "fernet") -> str:
    key = _normalized_name(name, default=default, kind="cipher backend")
    return _CIPHER_ALIASES.get(key, key)


def _secret_key(name: object, *, default: str | None = "env") -> str:
    return _normalized_name(name, default=default, kind="secret provider")


def register_cipher_backend(backend: CipherBackend, *, replace: bool = False) -> None:
    if not isinstance(backend, CipherBackend) or not isinstance(getattr(backend, "name", None), str):
        raise TypeError("cipher backend 必须是带 name 的 CipherBackend 实例")
    name = _cipher_key(backend.name, default=None)
    with _BACKEND_LOCK:
        if name in _CIPHER_BACKENDS and not replace:
            raise ValueError(f"cipher backend 已注册: {name}（如确需替换请传 replace=True）")
        _CIPHER_BACKENDS[name] = backend


def unregister_cipher_backend(name: str) -> bool:
    key = _cipher_key(name)
    if key == "fernet":
        raise ValueError("默认 Fernet 后端不可注销")
    with _BACKEND_LOCK:
        return _CIPHER_BACKENDS.pop(key, None) is not None


def get_cipher_backend(name: str = "fernet") -> CipherBackend:
    key = _cipher_key(name)
    with _BACKEND_LOCK:
        backend = _CIPHER_BACKENDS.get(key)
    if backend is None:
        raise KeyError(f"未注册的 cipher backend: {name}")
    return backend


def list_cipher_backends() -> dict[str, dict[str, Any]]:
    with _BACKEND_LOCK:
        items = list(_CIPHER_BACKENDS.items())
    result: dict[str, dict[str, Any]] = {}
    for name, backend in items:
        status = dict(backend.status())
        status["name"] = name
        result[name] = status
    return result


def crypto_backend_status() -> dict[str, dict[str, Any]]:
    return list_cipher_backends()


def register_secret_provider(provider: SecretProvider, *, replace: bool = False) -> None:
    if not isinstance(provider, SecretProvider) or not isinstance(getattr(provider, "name", None), str):
        raise TypeError("secret provider 必须是带 name 的 SecretProvider 实例")
    name = _secret_key(provider.name, default=None)
    with _BACKEND_LOCK:
        if name in _SECRET_PROVIDERS and not replace:
            raise ValueError(f"secret provider 已注册: {name}（如确需替换请传 replace=True）")
        _SECRET_PROVIDERS[name] = provider


def get_secret_provider(name: str = "env") -> SecretProvider:
    key = _secret_key(name)
    with _BACKEND_LOCK:
        provider = _SECRET_PROVIDERS.get(key)
    if provider is None:
        raise KeyError(f"未注册的 secret provider: {name}")
    return provider


def secret_provider_status() -> dict[str, dict[str, Any]]:
    with _BACKEND_LOCK:
        items = list(_SECRET_PROVIDERS.items())
    result: dict[str, dict[str, Any]] = {}
    for name, provider in items:
        status = dict(provider.status())
        status["name"] = name
        result[name] = status
    return result
