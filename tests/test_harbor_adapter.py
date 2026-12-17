"""D3 Harbor/Registry v2 adapter tests against an in-memory local Registry."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi import HTTPException

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application, ImagePromotion, ImageRecord
from backend.models.models import User
from backend.services.registry_service import (
    HarborRegistryAdapter,
    build_ssl_context,
    get_registry_adapter,
    promote_image,
)

DOCKER_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
DOCKER_LIST = "application/vnd.docker.distribution.manifest.list.v2+json"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_INDEX = "application/vnd.oci.image.index.v1+json"

DEV_CREDS = ("dev-user", "dev-password")
PREPROD_CREDS = ("preprod-user", "preprod-password")
PROD_CREDS = ("prod-user", "prod-password")


def digest_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def basic_auth(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode("ascii")


class RegistryState:
    def __init__(self, username: str, password: str) -> None:
        self.username = username
        self.password = password
        self.port = 0
        self.blobs: dict[str, bytes] = {}
        self.manifests: dict[tuple[str, str], tuple[bytes, str]] = {}
        self.uploads: dict[str, dict] = {}
        self.requests: list[dict] = []
        self.lock = threading.RLock()
        self.omit_manifest_digest = False
        self.fail_manifest_gets = 0
        self.mount_status_override: int | None = None
        self.redirect_location: str | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def host_port(self) -> str:
        return f"127.0.0.1:{self.port}"


class RegistryHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # noqa: A002
        return

    @property
    def state(self) -> RegistryState:
        return self.server.state  # type: ignore[attr-defined]

    def _send(self, code: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length > 0 else b""

    def _authorized(self) -> bool:
        if self.headers.get("Authorization") == basic_auth(self.state.username, self.state.password):
            return True
        self._send(
            401,
            b'{"errors":[{"code":"UNAUTHORIZED"}]}',
            {"Content-Type": "application/json", "WWW-Authenticate": 'Basic realm="fake-registry"'},
        )
        return False

    def _dispatch(self, method: str) -> None:
        state = self.state
        body = self._read_body()
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query, keep_blank_values=True)
        if not path.startswith("/v2/"):
            self._send(404, b'{"errors":[{"code":"NAME_UNKNOWN"}]}')
            return
        state.requests.append(
            {
                "method": method,
                "path": path,
                "query": query,
                "authorization": self.headers.get("Authorization"),
                "body": body,
            }
        )
        if not self._authorized():
            return
        rest = path[len("/v2/"):]

        if method == "POST" and re.search(r"/blobs/uploads/?$", rest):
            repo = re.sub(r"/blobs/uploads/?$", "", rest)
            self._start_upload(repo, query)
            return

        upload_match = re.match(r"^(?P<repo>.+)/blobs/uploads/(?P<uid>[^/]+)$", rest)
        if upload_match:
            repo = upload_match.group("repo")
            uid = upload_match.group("uid")
            if method == "PATCH":
                self._patch_upload(repo, uid, body)
                return
            if method == "PUT":
                self._put_upload(repo, uid, body, query)
                return

        manifest_match = re.match(r"^(?P<repo>.+)/manifests/(?P<ref>[^/]+)$", rest)
        if manifest_match:
            repo, ref = manifest_match.group("repo"), manifest_match.group("ref")
            if method == "GET":
                self._get_manifest(repo, ref)
                return
            if method == "PUT":
                self._put_manifest(repo, ref, body)
                return

        blob_match = re.match(r"^(?P<repo>.+)/blobs/(?P<digest>[^/]+)$", rest)
        if blob_match:
            repo, digest = blob_match.group("repo"), blob_match.group("digest")
            if method in ("GET", "HEAD"):
                self._get_blob(digest)
                return
        self._send(404, b'{"errors":[{"code":"NAME_UNKNOWN"}]}')

    def _get_manifest(self, repo: str, ref: str) -> None:
        state = self.state
        if state.redirect_location:
            self._send(302, b"", {"Location": state.redirect_location})
            return
        if state.fail_manifest_gets > 0:
            state.fail_manifest_gets -= 1
            self._send(503, b'{"errors":[{"code":"UNAVAILABLE"}]}')
            return
        with state.lock:
            entry = state.manifests.get((repo, ref)) or state.manifests.get((repo, ref.lower()))
        if entry is None:
            self._send(404, b'{"errors":[{"code":"MANIFEST_UNKNOWN"}]}')
            return
        data, content_type = entry
        self._send(
            200,
            data,
            {"Content-Type": content_type, "Docker-Content-Digest": digest_bytes(data)},
        )

    def _put_manifest(self, repo: str, ref: str, body: bytes) -> None:
        state = self.state
        content_type = self.headers.get("Content-Type") or ""
        computed = digest_bytes(body)
        if ref.lower().startswith("sha256:") and ref.lower() != computed:
            self._send(400, b'{"errors":[{"code":"DIGEST_INVALID"}]}')
            return
        with state.lock:
            state.manifests[(repo, ref)] = (body, content_type)
            state.manifests[(repo, computed)] = (body, content_type)
        headers = {"Location": f"/v2/{repo}/manifests/{computed}", "Content-Type": "application/json"}
        if not state.omit_manifest_digest:
            headers["Docker-Content-Digest"] = computed
        self._send(201, b"", headers)

    def _get_blob(self, digest: str) -> None:
        with self.state.lock:
            data = self.state.blobs.get(digest)
        if data is None:
            self._send(404, b'{"errors":[{"code":"BLOB_UNKNOWN"}]}')
            return
        self._send(
            200,
            b"" if self.command == "HEAD" else data,
            {"Content-Type": "application/octet-stream", "Docker-Content-Digest": digest},
        )

    def _start_upload(self, repo: str, query: dict) -> None:
        state = self.state
        mount = (query.get("mount") or [None])[0]
        if mount:
            with state.lock:
                exists = mount in state.blobs
            status = state.mount_status_override or (201 if exists else 202)
            if status == 201:
                self._send(
                    201,
                    b"",
                    {"Location": f"/v2/{repo}/blobs/{mount}", "Docker-Content-Digest": mount},
                )
                return
            if status != 202:
                self._send(status, b'{"errors":[{"code":"UNSUPPORTED"}]}')
                return
        uid = uuid.uuid4().hex
        with state.lock:
            state.uploads[uid] = {"repo": repo, "data": bytearray()}
        self._send(
            202,
            b"",
            {
                "Location": f"/v2/{repo}/blobs/uploads/{uid}?_state=fake",
                "Docker-Upload-UUID": uid,
                "Range": "0-0",
            },
        )

    def _patch_upload(self, repo: str, uid: str, body: bytes) -> None:
        with self.state.lock:
            upload = self.state.uploads.get(uid)
            if upload is None or upload["repo"] != repo:
                upload = None
            else:
                upload["data"].extend(body)
                size = len(upload["data"])
        if upload is None:
            self._send(404, b'{"errors":[{"code":"BLOB_UPLOAD_UNKNOWN"}]}')
            return
        self._send(
            202,
            b"",
            {"Location": f"/v2/{repo}/blobs/uploads/{uid}?_state=fake", "Range": f"0-{max(size - 1, 0)}"},
        )

    def _put_upload(self, repo: str, uid: str, body: bytes, query: dict) -> None:
        digest = (query.get("digest") or [None])[0]
        with self.state.lock:
            upload = self.state.uploads.get(uid)
            if upload is None or upload["repo"] != repo:
                upload = None
            elif body:
                upload["data"].extend(body)
            data = bytes(upload["data"]) if upload is not None else b""
        if upload is None or not digest or digest_bytes(data) != digest:
            self._send(400, b'{"errors":[{"code":"DIGEST_INVALID"}]}')
            return
        with self.state.lock:
            self.state.blobs[digest] = data
            self.state.uploads.pop(uid, None)
        self._send(
            201,
            b"",
            {"Location": f"/v2/{repo}/blobs/{digest}", "Docker-Content-Digest": digest},
        )

    def do_GET(self):  # noqa: N802
        self._dispatch("GET")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self):  # noqa: N802
        self._dispatch("PUT")

    def do_PATCH(self):  # noqa: N802
        self._dispatch("PATCH")

    def do_HEAD(self):  # noqa: N802
        self._dispatch("HEAD")


class FakeRegistry:
    def __init__(self, username: str, password: str) -> None:
        self.state = RegistryState(username, password)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), RegistryHandler)
        self.httpd.daemon_threads = True
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.state.port = self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self.thread.start()

    @property
    def base_url(self) -> str:
        return self.state.base_url

    @property
    def host_port(self) -> str:
        return self.state.host_port

    @property
    def requests(self) -> list[dict]:
        return self.state.requests

    def seed_blob(self, data: bytes) -> str:
        digest = digest_bytes(data)
        self.state.blobs[digest] = data
        return digest

    def seed_manifest(self, repo: str, ref: str | None, data: bytes, content_type: str) -> str:
        digest = digest_bytes(data)
        if ref is not None:
            self.state.manifests[(repo, ref)] = (data, content_type)
        self.state.manifests[(repo, digest)] = (data, content_type)
        return digest

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def registries():
    started: list[FakeRegistry] = []

    def make(username: str, password: str) -> FakeRegistry:
        reg = FakeRegistry(username, password)
        started.append(reg)
        return reg

    yield make
    for reg in reversed(started):
        reg.close()


def configure_harbor(monkeypatch, allowed_hosts: list[str]) -> None:
    monkeypatch.setattr(settings, "REGISTRY_MODE", "harbor")
    monkeypatch.setattr(settings, "REGISTRY_ALLOWED_HOSTS", list(allowed_hosts))
    monkeypatch.setattr(
        settings,
        "REGISTRY_CREDENTIALS",
        {"dev": DEV_CREDS, "preprod": PREPROD_CREDS, "prod": PROD_CREDS},
    )
    monkeypatch.setattr(settings, "REGISTRY_CA_FILE", "")


def make_image(config: bytes, layers: list[bytes], media_type: str = OCI_MANIFEST):
    obj = {
        "schemaVersion": 2,
        "mediaType": media_type,
        "config": {
            "mediaType": "application/vnd.oci.image.config.v1+json",
            "size": len(config),
            "digest": digest_bytes(config),
        },
        "layers": [
            {"mediaType": "application/vnd.oci.image.layer.v1.tar", "size": len(layer), "digest": digest_bytes(layer)}
            for layer in layers
        ],
    }
    data = json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()
    blobs = {digest_bytes(config): config, **{digest_bytes(layer): layer for layer in layers}}
    return data, blobs


def make_index(children: list[tuple[bytes, str]], media_type: str = OCI_INDEX) -> bytes:
    obj = {
        "schemaVersion": 2,
        "mediaType": media_type,
        "manifests": [
            {"mediaType": mt, "size": len(data), "digest": digest_bytes(data)} for data, mt in children
        ],
    }
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()


def prepare_promotion(dev_registry: str, preprod_registry: str, digest: str, suffix: str):
    db = SessionLocal()
    admin = db.query(User).filter(User.username == "admin").first()
    assert admin is not None
    app_obj = Application(
        code=f"harbor-{suffix}-{uuid.uuid4().hex[:8]}",
        name=f"Harbor test {suffix}",
        department="平台工程部",
        tier="tier1",
        dev_registry=dev_registry,
        preprod_registry=preprod_registry,
        prod_registry=preprod_registry,
    )
    db.add(app_obj)
    db.commit()
    db.refresh(app_obj)
    image = ImageRecord(
        app_id=app_obj.id,
        env="dev",
        registry_url=dev_registry,
        image_name="payments/api",
        image_tag="v1.2.3",
        image_digest=digest,
        git_commit="abc1234",
        pushed_by="admin",
        created_at=utc_now(),
    )
    db.add(image)
    db.commit()
    db.refresh(image)
    return db, admin, app_obj, image


def promotions_for(db, app_id: int) -> list[ImagePromotion]:
    db.expire_all()
    return db.query(ImagePromotion).filter(ImagePromotion.app_id == app_id).all()


def test_mount_success_uses_per_environment_credentials_and_does_not_copy_blobs(registries, monkeypatch):
    source = registries(*DEV_CREDS)
    target = registries(*PREPROD_CREDS)
    configure_harbor(monkeypatch, [source.host_port, target.host_port])
    manifest, blobs = make_image(b"config", [b"layer-one", b"layer-two"])
    digest = source.seed_manifest("src/payments/api", "v1.2.3", manifest, OCI_MANIFEST)
    for blob in blobs.values():
        source.seed_blob(blob)
        target.seed_blob(blob)  # already present -> mount returns 201

    db, admin, app_obj, image = prepare_promotion(
        f"{source.base_url}/src", f"{target.base_url}/dst", digest, "mount"
    )
    try:
        promotion = promote_image(db, app_obj.id, image.id, "preprod", admin)
        assert promotion.status == "success"
        assert promotion.mode == "harbor"
        assert promotion.image_digest == digest
        assert promotion.target_image_id is not None
        assert target.state.manifests[("dst/payments/api", "v1.2.3")][0] == manifest
    finally:
        db.close()

    assert source.requests and all(r["authorization"] == basic_auth(*DEV_CREDS) for r in source.requests)
    assert target.requests and all(r["authorization"] == basic_auth(*PREPROD_CREDS) for r in target.requests)
    mount_posts = [r for r in target.requests if r["method"] == "POST" and "mount" in r["query"]]
    assert len(mount_posts) == len(blobs)
    assert not [r for r in source.requests if r["method"] == "GET" and "/blobs/" in r["path"]]
    assert not [r for r in target.requests if "/blobs/uploads/" in r["path"] and r["method"] == "PUT"]


def test_mount_202_falls_back_to_streamed_blob_copy_and_absolute_location(registries, monkeypatch):
    source = registries(*DEV_CREDS)
    target = registries(*PREPROD_CREDS)
    configure_harbor(monkeypatch, [source.host_port, target.host_port])
    manifest, blobs = make_image(b"config", [b"small-layer", b"B" * (1024 * 1024 + 17)])
    digest = source.seed_manifest("src/payments/api", "v1.2.3", manifest, DOCKER_MANIFEST)
    for blob in blobs.values():
        source.seed_blob(blob)

    db, admin, app_obj, image = prepare_promotion(
        f"{source.base_url}/src", f"{target.base_url}/dst", digest, "fallback"
    )
    try:
        promotion = promote_image(db, app_obj.id, image.id, "preprod", admin)
        assert promotion.status == "success"
    finally:
        db.close()

    for blob_digest, content in blobs.items():
        assert target.state.blobs.get(blob_digest) == content
    assert target.state.manifests[("dst/payments/api", "v1.2.3")][0] == manifest
    assert len([r for r in source.requests if r["method"] == "GET" and "/blobs/" in r["path"]]) == len(blobs)
    puts = [r for r in target.requests if r["method"] == "PUT" and "/blobs/uploads/" in r["path"]]
    assert len(puts) == len(blobs)
    assert all(r["query"].get("_state") == ["fake"] for r in puts)


def test_digest_mismatch_fails_and_records_failed_promotion(registries, monkeypatch):
    source = registries(*DEV_CREDS)
    target = registries(*PREPROD_CREDS)
    configure_harbor(monkeypatch, [source.host_port, target.host_port])
    manifest, _blobs = make_image(b"config", [b"layer"])
    claimed = digest_bytes(manifest + b"tampered")
    source.state.manifests[("src/payments/api", claimed)] = (manifest, OCI_MANIFEST)

    db, admin, app_obj, image = prepare_promotion(
        f"{source.base_url}/src", f"{target.base_url}/dst", claimed, "mismatch"
    )
    try:
        with pytest.raises(HTTPException) as exc_info:
            promote_image(db, app_obj.id, image.id, "preprod", admin)
        assert exc_info.value.status_code == 502
        promos = promotions_for(db, app_obj.id)
        assert len(promos) == 1
        assert promos[0].status == "failed"
        assert promos[0].mode == "harbor"
        assert promos[0].target_image_id is None
        assert promos[0].source_image_id == image.id
        assert not db.query(ImageRecord).filter(ImageRecord.app_id == app_obj.id, ImageRecord.env == "preprod").all()
    finally:
        db.close()
    assert target.requests == []


def test_host_outside_allowlist_rejected_before_any_request(registries, monkeypatch):
    source = registries(*DEV_CREDS)
    target = registries(*PREPROD_CREDS)
    configure_harbor(monkeypatch, ["allowed.example.test"])
    manifest, _blobs = make_image(b"config", [b"layer"])
    digest = source.seed_manifest("src/payments/api", "v1.2.3", manifest, OCI_MANIFEST)
    db, admin, app_obj, image = prepare_promotion(
        f"{source.base_url}/src", f"{target.base_url}/dst", digest, "deny"
    )
    try:
        with pytest.raises(HTTPException) as exc_info:
            promote_image(db, app_obj.id, image.id, "preprod", admin)
        assert exc_info.value.status_code == 400
        promos = promotions_for(db, app_obj.id)
        assert len(promos) == 1
        assert promos[0].status == "rejected"
        assert promos[0].mode == "harbor"
        assert promos[0].target_image_id is None
    finally:
        db.close()
    assert source.requests == []
    assert target.requests == []


def test_oci_index_and_docker_manifest_list_copy_children_and_blobs(registries, monkeypatch):
    source = registries(*DEV_CREDS)
    target = registries(*PREPROD_CREDS)
    configure_harbor(monkeypatch, [source.host_port, target.host_port])
    amd_manifest, amd_blobs = make_image(b"amd-config", [b"amd-layer"], OCI_MANIFEST)
    arm_manifest, arm_blobs = make_image(b"arm-config", [b"arm-layer"], DOCKER_MANIFEST)
    s390_manifest, s390_blobs = make_image(b"s390-config", [b"s390-layer"], OCI_MANIFEST)
    nested_list = make_index([(s390_manifest, OCI_MANIFEST)], DOCKER_LIST)
    top_index = make_index(
        [(amd_manifest, OCI_MANIFEST), (arm_manifest, DOCKER_MANIFEST), (nested_list, DOCKER_LIST)],
        OCI_INDEX,
    )
    top_digest = digest_bytes(top_index)
    all_blobs = {**amd_blobs, **arm_blobs, **s390_blobs}
    for blob in all_blobs.values():
        source.seed_blob(blob)
    source.seed_manifest("src/payments/api", "v1.2.3", top_index, OCI_INDEX)
    for data, ct in (
        (amd_manifest, OCI_MANIFEST),
        (arm_manifest, DOCKER_MANIFEST),
        (nested_list, DOCKER_LIST),
        (s390_manifest, OCI_MANIFEST),
    ):
        source.seed_manifest("src/payments/api", None, data, ct)

    db, admin, app_obj, image = prepare_promotion(
        f"{source.base_url}/src", f"{target.base_url}/dst", top_digest, "index"
    )
    try:
        promotion = promote_image(db, app_obj.id, image.id, "preprod", admin)
        assert promotion.status == "success"
    finally:
        db.close()

    repo = "dst/payments/api"
    assert target.state.manifests[(repo, "v1.2.3")] == (top_index, OCI_INDEX)
    for data, ct in (
        (amd_manifest, OCI_MANIFEST),
        (arm_manifest, DOCKER_MANIFEST),
        (nested_list, DOCKER_LIST),
        (s390_manifest, OCI_MANIFEST),
    ):
        assert target.state.manifests[(repo, digest_bytes(data))] == (data, ct)
    for blob_digest, content in all_blobs.items():
        assert target.state.blobs.get(blob_digest) == content
    put_refs = [
        r["path"].rsplit("/", 1)[-1]
        for r in target.requests
        if r["method"] == "PUT" and "/manifests/" in r["path"]
    ]
    assert put_refs[-1] == "v1.2.3"
    assert len(put_refs) == 5


def test_target_without_digest_header_uses_locally_computed_digest(registries, monkeypatch):
    source = registries(*DEV_CREDS)
    target = registries(*PREPROD_CREDS)
    target.state.omit_manifest_digest = True
    configure_harbor(monkeypatch, [source.host_port, target.host_port])
    manifest, _blobs = make_image(b"config", [b"layer"])
    digest = source.seed_manifest("src/payments/api", "v1.2.3", manifest, OCI_MANIFEST)
    for blob in _blobs.values():
        source.seed_blob(blob)
    db, admin, app_obj, image = prepare_promotion(
        f"{source.base_url}/src", f"{target.base_url}/dst", digest, "nodigest"
    )
    try:
        promotion = promote_image(db, app_obj.id, image.id, "preprod", admin)
        assert promotion.status == "success"
        assert promotion.image_digest == digest
    finally:
        db.close()
    assert target.state.manifests[("dst/payments/api", "v1.2.3")][0] == manifest


def test_get_retries_are_finite_and_only_get_is_retried(registries, monkeypatch):
    source = registries(*DEV_CREDS)
    target = registries(*PREPROD_CREDS)
    source.state.fail_manifest_gets = 1
    configure_harbor(monkeypatch, [source.host_port, target.host_port])
    manifest, blobs = make_image(b"config", [b"layer"])
    digest = source.seed_manifest("src/payments/api", "v1.2.3", manifest, OCI_MANIFEST)
    for blob in blobs.values():
        source.seed_blob(blob)
    db, admin, app_obj, image = prepare_promotion(
        f"{source.base_url}/src", f"{target.base_url}/dst", digest, "retry"
    )
    try:
        assert promote_image(db, app_obj.id, image.id, "preprod", admin).status == "success"
    finally:
        db.close()
    manifest_gets = [r for r in source.requests if r["method"] == "GET" and "/manifests/" in r["path"]]
    assert len(manifest_gets) == 2


def test_public_get_registry_adapter_keeps_two_arg_signature(registries, monkeypatch):
    source = registries(*DEV_CREDS)
    target = registries(*PREPROD_CREDS)
    configure_harbor(monkeypatch, [source.host_port, target.host_port])
    adapter = get_registry_adapter(f"{source.base_url}/src", f"{target.base_url}/dst")
    assert isinstance(adapter, HarborRegistryAdapter)
    assert adapter.mode == "harbor"
    # Without a promotion context it fails closed before touching credentials/network.
    with pytest.raises(HTTPException) as exc_info:
        adapter.copy_manifest(
            source_registry=f"{source.base_url}/src",
            target_registry=f"{target.base_url}/dst",
            image_name="x",
            image_tag="v1",
            image_digest="sha256:" + "a" * 64,
        )
    assert exc_info.value.status_code == 400
    assert source.requests == [] and target.requests == []


def test_tls_context_uses_registry_ca_file_and_never_disables_verification(monkeypatch):
    monkeypatch.setattr(settings, "REGISTRY_CA_FILE", "")
    context = build_ssl_context()
    assert context.verify_mode.name == "CERT_REQUIRED"
    assert context.check_hostname is True
    monkeypatch.setattr(settings, "REGISTRY_CA_FILE", "Z:/definitely/missing-registry-ca.pem")
    with pytest.raises(HTTPException) as exc_info:
        build_ssl_context()
    assert exc_info.value.status_code == 502
