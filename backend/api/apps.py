"""Application archive & CMDB onboarding REST API.

``backend.api.apps`` remains the public entrypoint. It owns the prefixed router and
composes the responsibility-sliced routers from ``backend.api.apps_parts`` while
re-exporting every constant, schema, helper and endpoint that existed before the split,
so ``backend.api.apps.router`` and every direct import keep working unchanged.
"""

import os
import re
import uuid

from backend.api.apps_parts.announcements import (
    _load_announcement,
    _validate_announcement_fields,
    create_application_announcement,
    delete_application_announcement,
    list_application_announcements,
    update_application_announcement,
)
from backend.api.apps_parts.architecture import (
    ALLOWED_ARCH_EXTENSIONS,
    MAX_ARCH_UPLOAD_BYTES,
    _LEGACY_ARCH_UPLOAD_DIR,
    _arch_upload_dir,
    _detect_arch_image_type,
    get_application_architecture_image,
    update_application_architecture,
    upload_application_architecture_image,
)
from backend.api.apps_parts.bindings import (
    bind_application_servers,
    list_application_members,
    list_application_servers,
)
from backend.api.apps_parts.common import (
    ADMIN_ONLY_APP_FIELDS,
    APP_CODE_RE,
    APP_MAINTAIN_ROLES,
    APP_STATUSES,
    APP_TIERS,
    ROLE_OWNER_FIELDS,
    _REGISTRY_URL_RE,
    _apply_role_owners,
    _bind_servers_to_app,
    _client_ip,
    _get_app_or_404,
    _list_bound_servers,
    _normalize_server_items,
    _resolve_owner_user,
    _serialize_announcement,
    _serialize_app_basic,
    _serialize_app_detail,
    _validate_app_code,
    _validate_registry_url,
    _validate_status,
    _validate_tier,
)
from backend.api.apps_parts.crud import (
    create_application,
    get_application_detail,
    list_applications,
    list_my_applications,
    update_application,
)
from backend.api.apps_parts.schemas import (
    AnnouncementCreate,
    AnnouncementUpdate,
    AppServerBindItem,
    ApplicationCreate,
    ApplicationUpdate,
    ArchitectureUpdate,
    BindServersBody,
)
from backend.api.permissions import (
    APP_ENVS,
    _perm_env_set,
    assert_app_role,
    get_app_owner_roles,
    get_user_active_permissions,
    get_user_authorized_app_ids,
    is_permission_active,
    to_naive_utc,
)
from backend.core.config import (
    DATA_DIR,
    settings,
)
from backend.core.database import (
    get_db,
)
from backend.core.pagination import (
    paged_envelope,
    paginate_query,
    wants_paging,
)
from backend.core.security import (
    get_current_user,
    require_operator,
)
from backend.core.time_utils import (
    utc_iso_z,
    utc_now,
)
from backend.models.bank_platform import (
    AppAnnouncement,
    AppPermission,
    AppServer,
    Application,
)
from backend.models.models import (
    ServerAsset,
    User,
)
from backend.services.audit_service import (
    record_audit,
)
from datetime import (
    datetime,
)
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import (
    FileResponse,
)
from pathlib import (
    Path,
)
from pydantic import (
    BaseModel,
    Field,
)
from sqlalchemy import (
    or_,
)
from sqlalchemy.orm import (
    Session,
    defer,
)
from starlette.concurrency import (
    run_in_threadpool,
)
from typing import (
    Dict,
    List,
    Optional,
)

from backend.api.apps_parts import (
    announcements as _announcements,
    architecture as _architecture,
    bindings as _bindings,
    crud as _crud,
)

_APPS_TAG = "应用档案与 CMDB 纳管 (Applications)"

# The mount prefix is applied to each child router (FastAPI requires a non-empty prefix
# when a child carries the collection root routes ``""``); parent tags are inherited.
router = APIRouter(tags=[_APPS_TAG])
for _part_router in (_crud.router, _bindings.router, _architecture.router, _announcements.router):
    router.include_router(_part_router, prefix="/apps")
del _part_router

__all__ = [
    "ADMIN_ONLY_APP_FIELDS",
    "ALLOWED_ARCH_EXTENSIONS",
    "APIRouter",
    "APP_CODE_RE",
    "APP_ENVS",
    "APP_MAINTAIN_ROLES",
    "APP_STATUSES",
    "APP_TIERS",
    "AnnouncementCreate",
    "AnnouncementUpdate",
    "AppAnnouncement",
    "AppPermission",
    "AppServer",
    "AppServerBindItem",
    "Application",
    "ApplicationCreate",
    "ApplicationUpdate",
    "ArchitectureUpdate",
    "BaseModel",
    "BindServersBody",
    "DATA_DIR",
    "Depends",
    "Dict",
    "Field",
    "File",
    "FileResponse",
    "HTTPException",
    "List",
    "MAX_ARCH_UPLOAD_BYTES",
    "Optional",
    "Path",
    "Query",
    "ROLE_OWNER_FIELDS",
    "Request",
    "ServerAsset",
    "Session",
    "UploadFile",
    "User",
    "_LEGACY_ARCH_UPLOAD_DIR",
    "_REGISTRY_URL_RE",
    "_apply_role_owners",
    "_arch_upload_dir",
    "_bind_servers_to_app",
    "_client_ip",
    "_detect_arch_image_type",
    "_get_app_or_404",
    "_list_bound_servers",
    "_load_announcement",
    "_normalize_server_items",
    "_perm_env_set",
    "_resolve_owner_user",
    "_serialize_announcement",
    "_serialize_app_basic",
    "_serialize_app_detail",
    "_validate_announcement_fields",
    "_validate_app_code",
    "_validate_registry_url",
    "_validate_status",
    "_validate_tier",
    "assert_app_role",
    "bind_application_servers",
    "create_application",
    "create_application_announcement",
    "datetime",
    "defer",
    "delete_application_announcement",
    "get_app_owner_roles",
    "get_application_architecture_image",
    "get_application_detail",
    "get_current_user",
    "get_db",
    "get_user_active_permissions",
    "get_user_authorized_app_ids",
    "is_permission_active",
    "list_application_announcements",
    "list_application_members",
    "list_application_servers",
    "list_applications",
    "list_my_applications",
    "or_",
    "os",
    "paged_envelope",
    "paginate_query",
    "re",
    "record_audit",
    "require_operator",
    "router",
    "run_in_threadpool",
    "settings",
    "status",
    "to_naive_utc",
    "update_application",
    "update_application_announcement",
    "update_application_architecture",
    "upload_application_architecture_image",
    "utc_iso_z",
    "utc_now",
    "uuid",
    "wants_paging",
]
