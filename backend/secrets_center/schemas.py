"""Request/response schemas for the D-52 secrets ledger API (contract C1).

Every inbound model uses ``extra="forbid"`` so typos and unknown fields are rejected with 422.
Response models whitelist the C1 fields and never include secret material or the stored PEM.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SecretKind(StrEnum):
    tls_cert = "tls_cert"
    ssh_key = "ssh_key"
    db_credential = "db_credential"
    api_secret = "api_secret"
    channel_secret = "channel_secret"
    registry_credential = "registry_credential"
    signing_key = "signing_key"


class SecretStatus(StrEnum):
    active = "active"
    expired = "expired"
    revoked = "revoked"
    disabled = "disabled"


VERIFY_RESULTS = ("ok", "failed", "unconfigured")

_STRICT = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _clean_labels(labels: Dict[str, str]) -> Dict[str, str]:
    if len(labels) > 32:
        raise ValueError("labels 最多允许 32 个键")
    cleaned: Dict[str, str] = {}
    for key, value in labels.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("labels 的键和值必须是字符串")
        k = key.strip()
        v = value.strip()
        if not k or len(k) > 64:
            raise ValueError("labels 键名长度必须在 1..64 之间")
        if len(v) > 512:
            raise ValueError("labels 值长度不能超过 512")
        cleaned[k] = v
    return cleaned


class SecretAssetCreate(BaseModel):
    model_config = _STRICT

    name: str = Field(..., min_length=1, max_length=200)
    kind: SecretKind
    environment: str = Field("default", min_length=1, max_length=64)
    owner: str = Field("", max_length=128)
    provider: str = Field("manual", min_length=1, max_length=64)
    provider_ref: Optional[str] = Field(None, min_length=1, max_length=256)
    version: str = Field("1", min_length=1, max_length=64)
    fingerprint: Optional[str] = Field(None, max_length=256)
    not_before: Optional[datetime] = None
    not_after: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    rotation_days: Optional[int] = Field(None, ge=1, le=3650)
    status: SecretStatus = SecretStatus.active
    last_rotated_at: Optional[datetime] = None
    labels: Dict[str, str] = Field(default_factory=dict)
    source_table_ref: str = Field("", max_length=256)
    # Public X.509 certificate PEM, accepted for kind=tls_cert only. Never returned by the API.
    pem: Optional[str] = Field(None, max_length=65536)

    @field_validator("labels")
    @classmethod
    def _validate_labels(cls, value: Dict[str, str]) -> Dict[str, str]:
        return _clean_labels(value)

    @field_validator("environment")
    @classmethod
    def _validate_environment(cls, value: str) -> str:
        allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.:")
        if not value or any(ch not in allowed for ch in value):
            raise ValueError("environment 仅允许字母、数字、下划线、点、冒号和连字符")
        return value


class SecretAssetUpdate(BaseModel):
    """Partial update; only fields present in the request body are applied."""

    model_config = _STRICT

    name: Optional[str] = Field(None, min_length=1, max_length=200)
    kind: Optional[SecretKind] = None
    environment: Optional[str] = Field(None, min_length=1, max_length=64)
    owner: Optional[str] = Field(None, max_length=128)
    provider: Optional[str] = Field(None, min_length=1, max_length=64)
    provider_ref: Optional[str] = Field(None, min_length=1, max_length=256)
    version: Optional[str] = Field(None, min_length=1, max_length=64)
    fingerprint: Optional[str] = Field(None, max_length=256)
    not_before: Optional[datetime] = None
    not_after: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    rotation_days: Optional[int] = Field(None, ge=1, le=3650)
    status: Optional[SecretStatus] = None
    last_rotated_at: Optional[datetime] = None
    labels: Optional[Dict[str, str]] = None
    source_table_ref: Optional[str] = Field(None, max_length=256)
    pem: Optional[str] = Field(None, max_length=65536)

    @field_validator("labels")
    @classmethod
    def _validate_labels(cls, value: Optional[Dict[str, str]]) -> Optional[Dict[str, str]]:
        return None if value is None else _clean_labels(value)

    @field_validator("environment")
    @classmethod
    def _validate_environment(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.:")
        if not value or any(ch not in allowed for ch in value):
            raise ValueError("environment 仅允许字母、数字、下划线、点、冒号和连字符")
        return value


class SecretAssetOut(BaseModel):
    """C1 list/detail item. Deliberately excludes PEM, ciphertext, plaintext and private keys."""

    id: int
    name: str
    kind: str
    environment: str
    owner: str
    provider: str
    provider_ref: str
    version: str
    fingerprint: str
    not_before: Optional[str]
    not_after: Optional[str]
    expires_at: Optional[str]
    rotation_days: Optional[int]
    status: str
    last_rotated_at: Optional[str]
    last_verified_at: Optional[str]
    labels: Dict[str, str]
    source_table_ref: str


class SecretAssetListOut(BaseModel):
    items: List[SecretAssetOut]
    total: int


class SecretVerifyOut(BaseModel):
    result: str
    reason: str
    checked_at: str


class SecretBackfillOut(BaseModel):
    created: int
    skipped: int
    dry_run: bool
    by_source: Dict[str, int]
