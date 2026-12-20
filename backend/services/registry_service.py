"""兼容门面：Harbor / OCI Registry v2 真实适配层。

实现按职责拆分在 :mod:`backend.services.registry`：
``validation``（白名单、URL 与 TLS 校验及共享常量）、``transport``（无重定向 HTTP 与认证协商）、
``blob_transfer``（Blob mount/流式上传混入）、``harbor``（Manifest/索引复制适配器）与
``service``（模拟适配器、晋级流程与序列化）。

本模块保留原有导入路径与 ``__all__`` 契约，并显式 re-export 全部既有常量、类、函数及兼容用私有符号。
"""
from __future__ import annotations

from backend.core.config import settings as settings
from backend.services.registry.harbor import HarborRegistryAdapter
from backend.services.registry.service import (
    SimulationRegistryAdapter,
    get_registry_adapter,
    normalize_and_validate_digest,
    promote_image,
    register_dev_image,
    serialize_image_promotion,
    serialize_image_record,
)
from backend.services.registry.service import (
    _current_registry_mode as _current_registry_mode,
)
from backend.services.registry.service import (
    _make_harbor_adapter as _make_harbor_adapter,
)
from backend.services.registry.service import (
    _registry_url_for_env as _registry_url_for_env,
)
from backend.services.registry.transport import (
    RegistryTransportError as RegistryTransportError,
)
from backend.services.registry.transport import (
    _NoRedirectHandler as _NoRedirectHandler,
)
from backend.services.registry.transport import (
    _parse_auth_params as _parse_auth_params,
)
from backend.services.registry.transport import (
    _RegistryClient as _RegistryClient,
)
from backend.services.registry.transport import (
    _safe_network_reason as _safe_network_reason,
)
from backend.services.registry.transport import (
    parse_www_authenticate as parse_www_authenticate,
)
from backend.services.registry.validation import (
    _AUTH_PARAM_RE as _AUTH_PARAM_RE,
)
from backend.services.registry.validation import (
    _DIGEST_RE as _DIGEST_RE,
)
from backend.services.registry.validation import (
    _IMAGE_NAME_RE as _IMAGE_NAME_RE,
)
from backend.services.registry.validation import (
    _IMAGE_TAG_RE as _IMAGE_TAG_RE,
)
from backend.services.registry.validation import (
    _PROMOTION_CONTEXT as _PROMOTION_CONTEXT,
)
from backend.services.registry.validation import (
    _REPO_SEGMENT_RE as _REPO_SEGMENT_RE,
)
from backend.services.registry.validation import (
    CHUNK_SIZE as CHUNK_SIZE,
)
from backend.services.registry.validation import (
    DEFAULT_TIMEOUT as DEFAULT_TIMEOUT,
)
from backend.services.registry.validation import (
    INDEX_MEDIA_TYPES as INDEX_MEDIA_TYPES,
)
from backend.services.registry.validation import (
    MANIFEST_ACCEPT_HEADER as MANIFEST_ACCEPT_HEADER,
)
from backend.services.registry.validation import (
    MANIFEST_MEDIA_TYPES as MANIFEST_MEDIA_TYPES,
)
from backend.services.registry.validation import (
    MAX_INDEX_DEPTH as MAX_INDEX_DEPTH,
)
from backend.services.registry.validation import (
    MAX_MANIFEST_BYTES as MAX_MANIFEST_BYTES,
)
from backend.services.registry.validation import (
    MAX_TOKEN_RESPONSE_BYTES as MAX_TOKEN_RESPONSE_BYTES,
)
from backend.services.registry.validation import (
    MEDIA_TYPE_DOCKER_MANIFEST as MEDIA_TYPE_DOCKER_MANIFEST,
)
from backend.services.registry.validation import (
    MEDIA_TYPE_DOCKER_MANIFEST_LIST as MEDIA_TYPE_DOCKER_MANIFEST_LIST,
)
from backend.services.registry.validation import (
    MEDIA_TYPE_OCI_INDEX as MEDIA_TYPE_OCI_INDEX,
)
from backend.services.registry.validation import (
    MEDIA_TYPE_OCI_MANIFEST as MEDIA_TYPE_OCI_MANIFEST,
)
from backend.services.registry.validation import (
    SPOOL_MEMORY_BYTES as SPOOL_MEMORY_BYTES,
)
from backend.services.registry.validation import (
    VALID_ENVS,
    build_ssl_context,
)
from backend.services.registry.validation import (
    RegistryEndpoint as RegistryEndpoint,
)
from backend.services.registry.validation import (
    _add_query as _add_query,
)
from backend.services.registry.validation import (
    _allowed_host_entries as _allowed_host_entries,
)
from backend.services.registry.validation import (
    _check_allowlist as _check_allowlist,
)
from backend.services.registry.validation import (
    _config_error as _config_error,
)
from backend.services.registry.validation import (
    _default_port as _default_port,
)
from backend.services.registry.validation import (
    _format_origin as _format_origin,
)
from backend.services.registry.validation import (
    _has_forbidden_url_chars as _has_forbidden_url_chars,
)
from backend.services.registry.validation import (
    _is_loopback_host as _is_loopback_host,
)
from backend.services.registry.validation import (
    _normalize_allow_entry as _normalize_allow_entry,
)
from backend.services.registry.validation import (
    _repo_path as _repo_path,
)
from backend.services.registry.validation import (
    _resolve_location as _resolve_location,
)
from backend.services.registry.validation import (
    _validate_scheme_host as _validate_scheme_host,
)
from backend.services.registry.validation import (
    _with_query_digest as _with_query_digest,
)
from backend.services.registry.validation import (
    normalize_digest as normalize_digest,
)
from backend.services.registry.validation import (
    validate_image_name as validate_image_name,
)
from backend.services.registry.validation import (
    validate_registry_base as validate_registry_base,
)
from backend.services.registry.validation import (
    validate_request_url as validate_request_url,
)
from backend.services.release_bundle_service import verify_bundle_integrity as verify_bundle_integrity

__all__ = [
    "HarborRegistryAdapter",
    "SimulationRegistryAdapter",
    "VALID_ENVS",
    "build_ssl_context",
    "get_registry_adapter",
    "normalize_and_validate_digest",
    "promote_image",
    "register_dev_image",
    "serialize_image_promotion",
    "serialize_image_record",
]
