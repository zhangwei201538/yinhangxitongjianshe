"""Request schemas for the notification-center API (strict, no transport secrets)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SubscriptionCreate(StrictRequest):
    username: Optional[str] = Field(default=None, max_length=64)
    event_type: str = Field(max_length=64)
    min_severity: str = "info"
    channels: list[str] = Field(
        default_factory=lambda: ["inbox"],
        validation_alias=AliasChoices("channels", "channels_json"),
    )
    delivery_mode: str = "immediate"
    enabled: bool = True


class SubscriptionUpdate(StrictRequest):
    username: Optional[str] = Field(default=None, max_length=64)
    event_type: Optional[str] = Field(default=None, max_length=64)
    min_severity: Optional[str] = None
    channels: Optional[list[str]] = Field(
        default=None,
        validation_alias=AliasChoices("channels", "channels_json"),
    )
    delivery_mode: Optional[str] = None
    enabled: Optional[bool] = None


class PreferenceUpdate(StrictRequest):
    timezone: Optional[str] = Field(default=None, max_length=64)
    dnd_enabled: Optional[bool] = None
    dnd_start: Optional[str] = Field(default=None, max_length=5)
    dnd_end: Optional[str] = Field(default=None, max_length=5)
    digest_enabled: Optional[bool] = None
    digest_frequency: Optional[str] = None
    digest_hour: Optional[int] = None
    digest_minute: Optional[int] = None


class OncallCreate(StrictRequest):
    principal_username: str = Field(max_length=64)
    agent_username: str = Field(max_length=64)
    starts_at: datetime
    ends_at: datetime
    enabled: bool = True


class OncallUpdate(StrictRequest):
    principal_username: Optional[str] = Field(default=None, max_length=64)
    agent_username: Optional[str] = Field(default=None, max_length=64)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    enabled: Optional[bool] = None


class DigestRunRequest(StrictRequest):
    now: Optional[datetime] = None


__all__ = [
    "DigestRunRequest",
    "OncallCreate",
    "OncallUpdate",
    "PreferenceUpdate",
    "SubscriptionCreate",
    "SubscriptionUpdate",
]
