"""Pydantic request schemas for the applications API."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class AppServerBindItem(BaseModel):
    server_id: int
    env: str = "prod"
    role_label: str = ""


class ApplicationCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    department: str = Field("", max_length=128)
    tier: str = Field("tier2", max_length=32)
    owner_user_id: Optional[int] = None
    dev_owner_user_id: Optional[int] = None
    qa_owner_user_id: Optional[int] = None
    ops_owner_user_id: Optional[int] = None
    description: str = Field("", max_length=2000)
    dev_registry: str = Field("", max_length=256)
    preprod_registry: str = Field("", max_length=256)
    prod_registry: str = Field("", max_length=256)
    gitea_repo: str = Field("", max_length=256)
    coolify_app_uuid: str = Field("", max_length=128)
    traefik_domain: str = Field("", max_length=256)
    server_ids: Optional[List[int]] = None
    servers: Optional[List[AppServerBindItem]] = None


class ApplicationUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=128)
    department: Optional[str] = Field(None, max_length=128)
    tier: Optional[str] = Field(None, max_length=32)
    owner_user_id: Optional[int] = None
    dev_owner_user_id: Optional[int] = None
    qa_owner_user_id: Optional[int] = None
    ops_owner_user_id: Optional[int] = None
    description: Optional[str] = Field(None, max_length=2000)
    dev_registry: Optional[str] = Field(None, max_length=256)
    preprod_registry: Optional[str] = Field(None, max_length=256)
    prod_registry: Optional[str] = Field(None, max_length=256)
    gitea_repo: Optional[str] = Field(None, max_length=256)
    coolify_app_uuid: Optional[str] = Field(None, max_length=128)
    traefik_domain: Optional[str] = Field(None, max_length=256)
    status: Optional[str] = Field(None, max_length=32)


class BindServersBody(BaseModel):
    server_ids: Optional[List[int]] = None
    servers: Optional[List[AppServerBindItem]] = None
    env: str = "prod"
    replace: bool = False


class ArchitectureUpdate(BaseModel):
    architecture_type: str = Field("mermaid", max_length=32)
    architecture_mermaid: Optional[str] = None
    mermaid: Optional[str] = None  # convenience alias


class AnnouncementCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field("", max_length=4000)
    planned_update_time: Optional[datetime] = None
    env: str = Field("prod", max_length=32)
    severity: str = Field("info", max_length=32)
    is_pinned: bool = False


class AnnouncementUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    content: Optional[str] = Field(None, max_length=4000)
    planned_update_time: Optional[datetime] = None
    clear_planned_update_time: bool = False
    env: Optional[str] = Field(None, max_length=32)
    severity: Optional[str] = Field(None, max_length=32)
    is_pinned: Optional[bool] = None
