from __future__ import annotations

import hashlib
import http.client
import ssl
import tempfile
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, status

from backend.services.registry.transport import RegistryTransportError
from backend.services.registry.validation import (
    CHUNK_SIZE,
    SPOOL_MEMORY_BYTES,
    _add_query,
    _config_error,
    _resolve_location,
    _with_query_digest,
)


class BlobTransferMixin:
    """Registry v2 blob mount, streamed fallback, and upload finalization."""

    # ---- blobs ------------------------------------------------------------------------------

    def _copy_blobs(self, source_repo: str, target_repo: str, blob_digests: list[str], copied: set[str]) -> None:
        for digest in blob_digests:
            if digest in copied:
                continue
            self._copy_blob(source_repo, target_repo, digest)
            copied.add(digest)

    def _copy_blob(self, source_repo: str, target_repo: str, digest: str) -> None:
        target = self._target
        target_origin = self.target_endpoint.origin
        push_scope = f"repository:{target_repo}:pull,push"

        # 1) 尝试 cross-repo mount：201 成功；202 / 其他非成功响应回退为流式 copy。
        mount_url = _add_query(
            f"{target_origin}/v2/{quote(target_repo, safe='/')}/blobs/uploads/",
            [("mount", digest), ("from", source_repo)],
        )
        try:
            with target.request(
                "POST", mount_url, data=b"", headers={"Accept": "application/json"}, scope_hint=push_scope
            ) as resp:
                mount_status = getattr(resp, "status", 0)
                mount_digest = (resp.headers.get("Docker-Content-Digest") or "").strip().lower()
        except RegistryTransportError as exc:
            if exc.status_code is None or exc.redirect:
                raise self._fail(f"向目标镜像仓库发起 Blob mount ({digest})", exc) from exc
            # 任何非 2xx 的状态（权限/不支持 mount 等）都按规范回退到普通上传。
            mount_status = exc.status_code
            mount_digest = ""
        if mount_status == 201:
            if mount_digest and mount_digest != digest:
                raise _config_error(
                    status.HTTP_400_BAD_REQUEST,
                    f"目标镜像仓库 mount 返回的 Blob Digest ({mount_digest}) 与期望 ({digest}) 不一致",
                )
            return

        # 2) fallback：流式拉取源 Blob 到临时存储（大层落盘，不进内存），本地校验 sha256。
        spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES)
        try:
            size = self._download_blob(source_repo, digest, spool)
            self._upload_blob(target_repo, digest, spool, size)
        finally:
            try:
                spool.close()
            except Exception:
                pass

    def _download_blob(self, source_repo: str, digest: str, spool) -> int:
        source = self._source
        url = f"{self.source_endpoint.origin}/v2/{quote(source_repo, safe='/')}/blobs/{quote(digest, safe=':')}"
        scope = f"repository:{source_repo}:pull"
        hasher = hashlib.sha256()
        size = 0
        try:
            resp = source.request(
                "GET", url, headers={"Accept": "application/octet-stream"}, scope_hint=scope
            )
            with resp:
                status_code = getattr(resp, "status", 200)
                if status_code != 200:
                    raise RegistryTransportError(
                        f"源镜像仓库拉取 Blob 返回意外状态 HTTP {status_code}", status_code=status_code
                    )
                while True:
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    spool.write(chunk)
                    size += len(chunk)
        except RegistryTransportError as exc:
            raise self._fail(f"从源镜像仓库流式读取 Blob ({digest})", exc) from exc
        except (http.client.HTTPException, OSError, ValueError, ssl.SSLError) as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"从源镜像仓库读取 Blob ({digest}) 中断（{type(exc).__name__}）",
            ) from exc
        actual = "sha256:" + hasher.hexdigest()
        if actual != digest:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"源 Blob 内容本地摘要 ({actual}) 与描述符 Digest ({digest}) 不一致，上传已中止",
            )
        try:
            spool.seek(0)
        except Exception:
            pass
        return size

    def _verify_blob_digest_header(self, resp_headers: Any, digest: str) -> None:
        returned = (resp_headers.get("Docker-Content-Digest") or "").strip().lower()
        if returned and returned != digest:
            raise _config_error(
                status.HTTP_400_BAD_REQUEST,
                f"目标镜像仓库返回的 Blob Digest ({returned}) 与期望 Digest ({digest}) 不一致",
            )

    def _upload_blob(self, target_repo: str, digest: str, spool, size: int) -> None:
        target = self._target
        target_origin = self.target_endpoint.origin
        push_scope = f"repository:{target_repo}:pull,push"
        blob_headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
        }
        empty_headers = {"Content-Type": "application/octet-stream", "Content-Length": "0"}

        # 开启上传会话
        uploads_url = f"{target_origin}/v2/{quote(target_repo, safe='/')}/blobs/uploads/"
        try:
            with target.request(
                "POST", uploads_url, data=b"", headers={"Accept": "application/json"}, scope_hint=push_scope
            ) as resp:
                post_status = getattr(resp, "status", 0)
                location = resp.headers.get("Location")
        except RegistryTransportError as exc:
            raise self._fail(f"在目标镜像仓库开启 Blob 上传会话 ({digest})", exc) from exc
        if post_status == 201:
            return
        if post_status not in (200, 202):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"目标镜像仓库开启 Blob 上传会话返回意外状态 HTTP {post_status}",
            )
        upload_url = _resolve_location(target_origin, location, role="目标镜像仓库")

        # 形态 A：monolithic PUT（POST 会话后 PUT Location?digest=... 携带完整内容）
        put_url = _with_query_digest(upload_url, digest)
        try:
            with target.request("PUT", put_url, data=spool, headers=blob_headers, scope_hint=push_scope) as resp:
                put_status = getattr(resp, "status", 0)
                put_location = resp.headers.get("Location")
                self._verify_blob_digest_header(resp.headers, digest)
        except RegistryTransportError as exc:
            if exc.status_code == 405 and not exc.redirect:
                # 形态 C：某些仓库拒绝 monolithic PUT，需要 PATCH 上传内容后再 PUT 定稿。
                self._upload_blob_via_patch(
                    target_repo, digest, upload_url, spool, size, blob_headers, empty_headers, push_scope
                )
                return
            raise self._fail(f"向目标镜像仓库上传 Blob ({digest})", exc) from exc

        if put_status in (200, 201):
            return
        if put_status == 202:
            # 形态 B：PUT 返回 202，按 Location 再发送一次带 digest 的空 PUT 定稿。
            final_url = _with_query_digest(
                _resolve_location(target_origin, put_location or upload_url, role="目标镜像仓库"),
                digest,
            )
            try:
                with target.request("PUT", final_url, data=b"", headers=empty_headers, scope_hint=push_scope) as resp:
                    final_status = getattr(resp, "status", 0)
                    self._verify_blob_digest_header(resp.headers, digest)
            except RegistryTransportError as exc:
                raise self._fail(f"向目标镜像仓库定稿 Blob ({digest})", exc) from exc
            if final_status not in (200, 201):
                raise _config_error(
                    status.HTTP_502_BAD_GATEWAY,
                    f"目标镜像仓库定稿 Blob 返回意外状态 HTTP {final_status}",
                )
            return
        raise _config_error(
            status.HTTP_502_BAD_GATEWAY,
            f"目标镜像仓库上传 Blob 返回意外状态 HTTP {put_status}",
        )

    def _upload_blob_via_patch(
        self,
        target_repo: str,
        digest: str,
        upload_url: str,
        spool,
        size: int,
        blob_headers: dict[str, str],
        empty_headers: dict[str, str],
        push_scope: str,
    ) -> None:
        target = self._target
        target_origin = self.target_endpoint.origin
        try:
            with target.request("PATCH", upload_url, data=spool, headers=blob_headers, scope_hint=push_scope) as resp:
                patch_status = getattr(resp, "status", 0)
                patch_location = resp.headers.get("Location")
        except RegistryTransportError as exc:
            raise self._fail(f"向目标镜像仓库分块上传 Blob ({digest})", exc) from exc
        if patch_status not in (200, 202, 204):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"目标镜像仓库 PATCH 上传 Blob 返回意外状态 HTTP {patch_status}",
            )
        final_url = _with_query_digest(
            _resolve_location(target_origin, patch_location or upload_url, role="目标镜像仓库"),
            digest,
        )
        try:
            with target.request("PUT", final_url, data=b"", headers=empty_headers, scope_hint=push_scope) as resp:
                final_status = getattr(resp, "status", 0)
                self._verify_blob_digest_header(resp.headers, digest)
        except RegistryTransportError as exc:
            raise self._fail(f"向目标镜像仓库定稿 Blob ({digest})", exc) from exc
        if final_status not in (200, 201):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"目标镜像仓库定稿 Blob 返回意外状态 HTTP {final_status}",
            )
