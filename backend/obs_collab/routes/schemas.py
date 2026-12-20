"""Request schemas for the observability and collaboration router."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class RuleCreate(BaseModel):
    __module__ = "backend.obs_collab.router"
    name: str = Field(..., min_length=2, max_length=160)
    target: str = Field("GLOBAL", min_length=1, max_length=64)
    metric: str = Field(..., min_length=1, max_length=128)
    operator: str = Field(">", max_length=8)
    threshold: float
    unit: str = Field("", max_length=32)
    duration_seconds: int = Field(300, ge=0, le=86400)
    severity: str = Field("P2", max_length=16)
    enabled: bool = True
    channels: list[str] = Field(default_factory=list)


class RuleUpdate(BaseModel):
    __module__ = "backend.obs_collab.router"
    name: Optional[str] = Field(None, min_length=2, max_length=160)
    target: Optional[str] = Field(None, min_length=1, max_length=64)
    metric: Optional[str] = Field(None, min_length=1, max_length=128)
    operator: Optional[str] = None
    threshold: Optional[float] = None
    unit: Optional[str] = Field(None, max_length=32)
    duration_seconds: Optional[int] = Field(None, ge=0, le=86400)
    severity: Optional[str] = None
    enabled: Optional[bool] = None
    channels: Optional[list[str]] = None


class RuleEvaluate(BaseModel):
    __module__ = "backend.obs_collab.router"
    value: float
    create_incident: bool = False


class RoutingCreate(BaseModel):
    __module__ = "backend.obs_collab.router"
    name: str = Field(..., min_length=2, max_length=160)
    match_severity: str = Field("", max_length=16)
    match_target: str = Field("", max_length=64)
    channels: list[str] = Field(default_factory=list)
    dedup_window_seconds: int = Field(300, ge=0, le=86400)
    enabled: bool = True
    description: str = Field("", max_length=512)


class RoutingUpdate(BaseModel):
    __module__ = "backend.obs_collab.router"
    name: Optional[str] = Field(None, min_length=2, max_length=160)
    match_severity: Optional[str] = Field(None, max_length=16)
    match_target: Optional[str] = Field(None, max_length=64)
    channels: Optional[list[str]] = None
    dedup_window_seconds: Optional[int] = Field(None, ge=0, le=86400)
    enabled: Optional[bool] = None
    description: Optional[str] = Field(None, max_length=512)


class LogIngest(BaseModel):
    __module__ = "backend.obs_collab.router"
    service: str = Field(..., min_length=1, max_length=96)
    level: str = Field("INFO", max_length=16)
    message: str = Field(..., min_length=1, max_length=8000)
    trace_id: str = Field("", max_length=64)
    host: str = Field("", max_length=96)


class SpanIngest(BaseModel):
    __module__ = "backend.obs_collab.router"
    trace_id: str = Field(..., min_length=1, max_length=64)
    span_id: str = Field(..., min_length=1, max_length=32)
    parent_span_id: str = Field("", max_length=32)
    service: str = Field(..., min_length=1, max_length=96)
    operation: str = Field(..., min_length=1, max_length=160)
    status: str = Field("ok", max_length=16)
    duration_ms: float = Field(0, ge=0)
    attributes: dict[str, Any] = Field(default_factory=dict)


class OncallUpdate(BaseModel):
    __module__ = "backend.obs_collab.router"
    primary_name: str = Field(..., min_length=1, max_length=64)
    secondary_name: str = Field("", max_length=64)
    manager_name: str = Field("", max_length=64)
    phone_masked: str = Field("", max_length=32)
    change_note: str = Field("", max_length=512)


class IncidentCreate(BaseModel):
    __module__ = "backend.obs_collab.router"
    title: str = Field(..., min_length=2, max_length=200)
    severity: str = Field("P2", max_length=16)
    summary: str = Field("", max_length=8000)
    commander: str = Field("", max_length=64)
    owner: str = Field("", max_length=64)
    impact: list[str] = Field(default_factory=list)
    systems: list[str] = Field(default_factory=list)
    alert_rule_id: Optional[int] = None
    responders: list[dict[str, str]] = Field(default_factory=list)


class IncidentStatusUpdate(BaseModel):
    __module__ = "backend.obs_collab.router"
    status: str = Field(..., max_length=24)
    summary: Optional[str] = Field(None, max_length=8000)


class TimelineCreate(BaseModel):
    __module__ = "backend.obs_collab.router"
    kind: str = Field("human", max_length=16)
    text: str = Field(..., min_length=1, max_length=4000)


class ResponderCreate(BaseModel):
    __module__ = "backend.obs_collab.router"
    name: str = Field(..., min_length=1, max_length=64)
    role: str = Field("处置成员", max_length=64)
    team: str = Field("", max_length=64)


class PromoteWikiBody(BaseModel):
    __module__ = "backend.obs_collab.router"
    title: Optional[str] = Field(None, max_length=200)
    extra_notes: str = Field("", max_length=8000)


class WikiCreate(BaseModel):
    __module__ = "backend.obs_collab.router"
    title: str = Field(..., min_length=2, max_length=200)
    category: str = Field("runbook", max_length=32)
    tags: list[str] = Field(default_factory=list)
    summary: str = Field("", max_length=512)
    content_md: str = Field("", max_length=100000)


class WikiUpdate(BaseModel):
    __module__ = "backend.obs_collab.router"
    title: Optional[str] = Field(None, min_length=2, max_length=200)
    category: Optional[str] = None
    tags: Optional[list[str]] = None
    summary: Optional[str] = Field(None, max_length=512)
    content_md: Optional[str] = Field(None, max_length=100000)
