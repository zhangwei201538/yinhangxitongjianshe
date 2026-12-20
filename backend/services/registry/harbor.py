from __future__ import annotations

import hashlib
import http.client
import json
import ssl
from typing import Optional
from urllib.parse import quote

from fastapi import HTTPException, status

from backend.core.config import settings
from backend.services.registry.blob_transfer import BlobTransferMixin
from backend.services.registry.transport import RegistryTransportError, _RegistryClient
from backend.services.registry.validation import (
    _IMAGE_TAG_RE,
    DEFAULT_TIMEOUT,
    INDEX_MEDIA_TYPES,
    MANIFEST_ACCEPT_HEADER,
    MANIFEST_MEDIA_TYPES,
    MAX_INDEX_DEPTH,
    MAX_MANIFEST_BYTES,
    MEDIA_TYPE_DOCKER_MANIFEST,
    VALID_ENVS,
    _config_error,
    _repo_path,
    normalize_digest,
    validate_image_name,
    validate_registry_base,
)


class HarborRegistryAdapter(BlobTransferMixin):
    """Harbor / OCI Registry v2 真实复制：校验摘要、跨库 mount/流式回退复制、多级索引与 Bearer 认证。"""

    mode = "harbor"

    def __init__(
        self,
        *,
        source_registry: str,
        target_registry: str,
        source_env: Optional[str] = None,
        target_env: Optional[str] = None,
        source_credentials: Optional[tuple[str, str]] = None,
        target_credentials: Optional[tuple[str, str]] = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.source_endpoint = validate_registry_base(source_registry, role="源")
        self.target_endpoint = validate_registry_base(target_registry, role="目标")
        self.source_env = (source_env or "").strip().lower()
        self.target_env = (target_env or "").strip().lower()
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        # Unbound adapters still validate URLs/allowlist/CA immediately, but defer
        # credential binding until copy_manifest receives an environment context.
        self._source = _RegistryClient(
            self.source_endpoint,
            env=self.source_env,
            username="",
            password="",
            timeout=self.timeout,
            ssl_context_provider=self._ssl_context,
            label="源镜像仓库",
        )
        self._target = _RegistryClient(
            self.target_endpoint,
            env=self.target_env,
            username="",
            password="",
            timeout=self.timeout,
            ssl_context_provider=self._ssl_context,
            label="目标镜像仓库",
        )
        if source_env is not None or target_env is not None:
            self._bind(
                self.source_env,
                self.target_env,
                source_credentials,
                target_credentials,
            )
        # 任一端点为 HTTPS 时立即验证 CA 配置，让配置错误在发起任何网络请求前失败。
        if self.source_endpoint.scheme == "https" or self.target_endpoint.scheme == "https":
            self._ssl_context()

    @classmethod
    def unbound(cls, source_registry: str, target_registry: str, timeout: float = DEFAULT_TIMEOUT):
        """Create an adapter whose environment/credential pair is bound at copy time."""
        return cls(
            source_registry=source_registry,
            target_registry=target_registry,
            timeout=timeout,
        )

    def _bind(
        self,
        source_env: str,
        target_env: str,
        source_credentials: Optional[tuple[str, str]],
        target_credentials: Optional[tuple[str, str]],
    ) -> None:
        for env_name, role in ((source_env, "源"), (target_env, "目标")):
            if env_name not in ("dev", "preprod", "prod"):
                raise _config_error(
                    status.HTTP_400_BAD_REQUEST,
                    f"Harbor 适配器需要合法的{role}环境标识 (dev/preprod/prod)，当前: {env_name!r}",
                )
        creds_map = getattr(settings, "REGISTRY_CREDENTIALS", {}) or {}
        if source_credentials is None:
            source_credentials = tuple(creds_map.get(source_env, ("", "")))
        if target_credentials is None:
            target_credentials = tuple(creds_map.get(target_env, ("", "")))
        for env_name, creds, role in (
            (source_env, source_credentials, "源"),
            (target_env, target_credentials, "目标"),
        ):
            if len(creds) != 2 or not str(creds[0] or "").strip() or not str(creds[1] or ""):
                raise _config_error(
                    status.HTTP_400_BAD_REQUEST,
                    f"缺少{role}环境 {env_name} 的 Harbor 凭据（用户名/密码）",
                )
        self.source_env = source_env
        self.target_env = target_env
        self._source = _RegistryClient(
            self.source_endpoint,
            env=source_env,
            username=str(source_credentials[0]),
            password=str(source_credentials[1]),
            timeout=self.timeout,
            ssl_context_provider=self._ssl_context,
            label="源镜像仓库",
        )
        self._target = _RegistryClient(
            self.target_endpoint,
            env=target_env,
            username=str(target_credentials[0]),
            password=str(target_credentials[1]),
            timeout=self.timeout,
            ssl_context_provider=self._ssl_context,
            label="目标镜像仓库",
        )

    def _ensure_bound(self) -> None:
        if self.source_env in VALID_ENVS and self.target_env in VALID_ENVS:
            return
        from backend.services import registry_service as facade

        envs = facade._PROMOTION_CONTEXT.get()
        if envs is None:
            raise _config_error(
                status.HTTP_400_BAD_REQUEST,
                "Harbor 复制缺少源/目标环境上下文；请通过 promote_image 执行晋级",
            )
        self._bind(envs[0], envs[1], None, None)

    def _ssl_context(self) -> ssl.SSLContext:
        """HTTPS 请求使用的 TLS 上下文（每次按当前 settings 构建，便于测试动态切换 CA）。"""
        from backend.services import registry_service as facade

        return facade.build_ssl_context()

    @staticmethod
    def _fail(stage: str, exc: RegistryTransportError) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{stage}失败：{exc.message}",
        )

    def _verify_endpoints(self, source_registry: str, target_registry: str) -> None:
        src = validate_registry_base(source_registry, role="源")
        tgt = validate_registry_base(target_registry, role="目标")
        if (src.scheme, src.host, src.port, src.project_prefix) != (
            self.source_endpoint.scheme,
            self.source_endpoint.host,
            self.source_endpoint.port,
            self.source_endpoint.project_prefix,
        ) or (tgt.scheme, tgt.host, tgt.port, tgt.project_prefix) != (
            self.target_endpoint.scheme,
            self.target_endpoint.host,
            self.target_endpoint.port,
            self.target_endpoint.project_prefix,
        ):
            raise _config_error(
                status.HTTP_400_BAD_REQUEST,
                "copy_manifest 的仓库地址与适配器初始化时的源/目标地址不一致",
            )

    # ---- manifest fetch / parse ------------------------------------------------------------

    def _fetch_manifest(self, digest: str) -> tuple[bytes, str]:
        repo = self._source_repo
        url = f"{self.source_endpoint.origin}/v2/{quote(repo, safe='/')}/manifests/{quote(digest, safe=':')}"
        headers = {"Accept": MANIFEST_ACCEPT_HEADER}
        scope = f"repository:{repo}:pull"
        try:
            with self._source.request("GET", url, headers=headers, scope_hint=scope) as resp:
                status_code = getattr(resp, "status", 200)
                if status_code != 200:
                    raise RegistryTransportError(
                        f"源镜像仓库拉取 Manifest 返回意外状态 HTTP {status_code}",
                        status_code=status_code,
                    )
                data = resp.read(MAX_MANIFEST_BYTES + 1)
                raw_ct = resp.headers.get("Content-Type") or ""
        except RegistryTransportError as exc:
            raise self._fail("从源镜像仓库拉取 Manifest", exc) from exc
        except (http.client.HTTPException, OSError, ValueError, ssl.SSLError) as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"从源镜像仓库读取 Manifest 失败（{type(exc).__name__}）",
            ) from exc
        if len(data) > MAX_MANIFEST_BYTES:
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "源 Manifest 大小超过安全上限，已中止")
        actual = "sha256:" + hashlib.sha256(data).hexdigest()
        if actual != digest:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"源 Manifest 内容本地摘要 ({actual}) 与请求 Digest ({digest}) 不一致，晋级已中止",
            )
        content_type = raw_ct.strip()
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "源 Manifest 不是合法的 UTF-8 JSON") from exc
        if not isinstance(parsed, dict):
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "源 Manifest JSON 顶层必须为对象")
        if not content_type:
            declared = str(parsed.get("mediaType") or "").split(";")[0].strip()
            content_type = declared or MEDIA_TYPE_DOCKER_MANIFEST
        return data, content_type

    @staticmethod
    def _classify_manifest(data: bytes, content_type: str) -> tuple[bool, list[str], list[str]]:
        """返回 (是否索引, blob digests, 子 manifest digests)。"""
        try:
            obj = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest 内容不是合法 JSON") from exc
        if not isinstance(obj, dict):
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest JSON 顶层必须为对象")
        declared = str(obj.get("mediaType") or "").split(";")[0].strip().lower()
        ct_media = (content_type or "").split(";")[0].strip().lower()
        if declared and declared not in INDEX_MEDIA_TYPES and declared not in MANIFEST_MEDIA_TYPES:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"不支持的 Manifest 媒体类型: {declared}",
            )
        manifests_field = obj.get("manifests")
        is_index = (
            declared in INDEX_MEDIA_TYPES
            or (not declared and ct_media in INDEX_MEDIA_TYPES)
            or isinstance(manifests_field, list)
        )
        if is_index:
            if not isinstance(manifests_field, list):
                raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest 索引缺少 manifests 列表")
            children: list[str] = []
            for idx, descriptor in enumerate(manifests_field):
                if not isinstance(descriptor, dict):
                    raise _config_error(
                        status.HTTP_502_BAD_GATEWAY, f"Manifest 索引第 {idx} 个 descriptor 无效"
                    )
                try:
                    child_digest = normalize_digest(str(descriptor.get("digest") or ""), "子 Manifest Digest")
                except HTTPException as exc:
                    raise _config_error(
                        status.HTTP_502_BAD_GATEWAY,
                        f"Manifest 索引第 {idx} 个 descriptor 摘要无效: {exc.detail}",
                    ) from exc
                children.append(child_digest)
            return True, [], children

        if not (
            declared in MANIFEST_MEDIA_TYPES
            or (not declared and ct_media in MANIFEST_MEDIA_TYPES)
            or isinstance(obj.get("config"), dict)
            or isinstance(obj.get("layers"), list)
        ):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"不支持的 Manifest 类型（mediaType={declared or '空'}）",
            )
        blobs: list[str] = []
        config = obj.get("config")
        if config is not None:
            if not isinstance(config, dict):
                raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest 的 config descriptor 无效")
            try:
                blobs.append(normalize_digest(str(config.get("digest") or ""), "config Blob Digest"))
            except HTTPException as exc:
                raise _config_error(status.HTTP_502_BAD_GATEWAY, f"Manifest config 摘要无效: {exc.detail}") from exc
        layers = obj.get("layers", [])
        if not isinstance(layers, list):
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest 的 layers 字段必须为列表")
        for idx, layer in enumerate(layers):
            if not isinstance(layer, dict):
                raise _config_error(status.HTTP_502_BAD_GATEWAY, f"Manifest 第 {idx} 个 layer descriptor 无效")
            try:
                blobs.append(normalize_digest(str(layer.get("digest") or ""), "layer Blob Digest"))
            except HTTPException as exc:
                raise _config_error(
                    status.HTTP_502_BAD_GATEWAY, f"Manifest 第 {idx} 个 layer 摘要无效: {exc.detail}"
                ) from exc
        return False, blobs, []

    # ---- manifest push / recursive copy ------------------------------------------------------

    def _push_manifest(self, reference: str, expected_digest: str, data: bytes, content_type: str) -> None:
        target_repo = self._target_repo
        url = (
            f"{self.target_endpoint.origin}/v2/{quote(target_repo, safe='/')}/manifests/"
            f"{quote(reference, safe=':')}"
        )
        headers = {
            "Content-Type": content_type or MEDIA_TYPE_DOCKER_MANIFEST,
            "Content-Length": str(len(data)),
        }
        scope = f"repository:{target_repo}:pull,push"
        try:
            with self._target.request("PUT", url, data=data, headers=headers, scope_hint=scope) as resp:
                pushed_status = getattr(resp, "status", 0)
                returned_digest = (resp.headers.get("Docker-Content-Digest") or "").strip().lower()
        except RegistryTransportError as exc:
            raise self._fail(f"向目标镜像仓库推送 Manifest ({reference})", exc) from exc
        if pushed_status not in (200, 201):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"目标镜像仓库推送 Manifest ({reference}) 返回意外状态 HTTP {pushed_status}",
            )
        if returned_digest and returned_digest != expected_digest.lower():
            raise _config_error(
                status.HTTP_400_BAD_REQUEST,
                f"目标镜像仓库返回的 SHA256 Digest ({returned_digest}) "
                f"与期望 Digest ({expected_digest}) 不一致，晋级已中止",
            )

    def _prepare_node(
        self,
        digest: str,
        *,
        depth: int,
        ancestors: tuple[str, ...],
        copied_blobs: set[str],
        pushed_children: set[str],
    ) -> tuple[bytes, str]:
        """拉取并校验节点；递归复制子节点及其 blobs，并把子 manifest 按 digest 推送到目标库。

        本函数不推送当前节点本身，由调用方决定按 tag（顶层）或按 digest（子节点）推送。
        """
        if digest in ancestors:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"Manifest 索引存在循环引用（digest={digest}），已中止",
            )
        if depth > MAX_INDEX_DEPTH:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"Manifest 索引嵌套深度超过上限 {MAX_INDEX_DEPTH}，已中止",
            )
        data, content_type = self._fetch_manifest(digest)
        is_index, blob_digests, children = self._classify_manifest(data, content_type)
        if not is_index:
            self._copy_blobs(self._source_repo, self._target_repo, blob_digests, copied_blobs)
            return data, content_type
        next_ancestors = ancestors + (digest,)
        for child_digest in children:
            child_data, child_ct = self._prepare_node(
                child_digest,
                depth=depth + 1,
                ancestors=next_ancestors,
                copied_blobs=copied_blobs,
                pushed_children=pushed_children,
            )
            if child_digest not in pushed_children:
                self._push_manifest(child_digest, child_digest, child_data, child_ct)
                pushed_children.add(child_digest)
        return data, content_type

    def copy_manifest(
        self,
        *,
        source_registry: str,
        target_registry: str,
        image_name: str,
        image_tag: str,
        image_digest: str,
    ) -> str:
        self._ensure_bound()
        self._verify_endpoints(source_registry, target_registry)
        name = validate_image_name(image_name)
        tag = (image_tag or "").strip()
        if not tag or not _IMAGE_TAG_RE.match(tag):
            raise _config_error(status.HTTP_400_BAD_REQUEST, f"无效的镜像标签: {image_tag!r}")
        digest = normalize_digest(image_digest, "镜像 Digest")
        self._source_repo = _repo_path(self.source_endpoint, name)
        self._target_repo = _repo_path(self.target_endpoint, name)

        copied_blobs: set[str] = set()
        pushed_children: set[str] = set()
        top_bytes, top_content_type = self._prepare_node(
            digest, depth=0, ancestors=(), copied_blobs=copied_blobs, pushed_children=pushed_children
        )
        # 顶层 index/manifest 始终保持源原始 bytes 与 Content-Type，按目标 tag 推送。
        self._push_manifest(tag, digest, top_bytes, top_content_type)
        return digest
