"""D1: persistent, portable upload storage for software packages."""
from __future__ import annotations

import asyncio
import hashlib
import threading
import time
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.core.config import DATA_DIR, settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.bank_platform import SoftwarePackage


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _insert_package(file_path: str, label: str) -> int:
    db = SessionLocal()
    try:
        now = utc_now()
        pkg = SoftwarePackage(
            name=f"storage-test-{label}-{uuid.uuid4().hex[:8]}",
            category="runtime",
            version="1.0.0",
            os_arch="linux-x86_64",
            storage_mode="upload",
            file_path=file_path,
            external_url="",
            file_size=0,
            sha256="",
            is_baseline=False,
            status="active",
            release_notes="test fixture",
            uploaded_by="admin",
            created_at=now,
            updated_at=now,
        )
        db.add(pkg)
        db.commit()
        db.refresh(pkg)
        return pkg.id
    finally:
        db.close()


def _package_count() -> int:
    db = SessionLocal()
    try:
        return db.query(SoftwarePackage).count()
    finally:
        db.close()


def _real_upload_files() -> set[str]:
    root = DATA_DIR / "uploads"
    if not root.exists():
        return set()
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


def test_auto_fixture_redirects_upload_root_to_tmp_path(tmp_path):
    assert settings.UPLOAD_DIR == tmp_path / "uploads"
    assert not Path(settings.UPLOAD_DIR).is_relative_to(DATA_DIR / "uploads")


def test_upload_uses_runtime_root_relative_path_hash_atomic_write_and_download(tmp_path):
    from backend.api import packages as packages_api

    assert packages_api._package_upload_dir() == tmp_path / "uploads" / "packages"
    before_real = _real_upload_files()
    payload = (bytes(range(256)) * 4100) + b"tail-marker"
    expected_sha = hashlib.sha256(payload).hexdigest()
    suffix = uuid.uuid4().hex[:8]
    pkg_root = tmp_path / "uploads" / "packages"

    with TestClient(app) as client:
        headers = _login(client)
        resp = client.post(
            "/api/v1/packages/upload",
            headers=headers,
            data={
                "name": f"StoragePkg-{suffix}",
                "category": "middleware_patch",
                "version": "1.2.3",
                "os_arch": "linux-x86_64",
                "release_notes": "upload storage contract",
            },
            files={"file": (f"patch-{suffix}.bin", payload, "application/octet-stream")},
        )
        assert resp.status_code == 201, resp.text
        uploaded = resp.json()
        pkg_id = uploaded["id"]
        stored_name = uploaded["file_path"]
        assert stored_name and stored_name == Path(stored_name).name
        assert "/" not in stored_name and "\\" not in stored_name and ":" not in stored_name
        assert not Path(stored_name).is_absolute()
        assert stored_name.endswith(f"_patch-{suffix}.bin")
        assert uploaded["sha256"] == expected_sha
        assert uploaded["file_size"] == len(payload)

        db = SessionLocal()
        try:
            pkg = db.get(SoftwarePackage, pkg_id)
            assert pkg is not None
            assert pkg.file_path == stored_name
            assert pkg.file_path == Path(pkg.file_path).name
            assert pkg.sha256 == expected_sha
            assert int(pkg.file_size) == len(payload)
        finally:
            db.close()

        stored_file = pkg_root / stored_name
        assert stored_file.is_file()
        assert stored_file.read_bytes() == payload
        assert [p.name for p in pkg_root.iterdir()] == [stored_name]
        assert not (DATA_DIR / "uploads" / "packages" / stored_name).exists()
        assert _real_upload_files() == before_real

        download = client.get(f"/api/v1/packages/{pkg_id}/download", headers=headers)
        assert download.status_code == 200, download.text
        assert download.content == payload
        assert hashlib.sha256(download.content).hexdigest() == expected_sha
    assert [p.name for p in pkg_root.iterdir()] == [stored_name]
    assert _real_upload_files() == before_real


def test_runtime_root_changes_take_effect_without_reimport(tmp_path, monkeypatch):
    from backend.api import packages as packages_api

    relocated = tmp_path / "mounted-volume"
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(relocated))
    assert packages_api._package_upload_dir() == relocated / "packages"

    payload = b"relocated-volume-payload-" + uuid.uuid4().hex.encode()
    with TestClient(app) as client:
        headers = _login(client)
        resp = client.post(
            "/api/v1/packages/upload",
            headers=headers,
            data={"name": "RelocatedPkg", "category": "runtime", "version": "2.0.0"},
            files={"file": ("relocated.bin", payload, "application/octet-stream")},
        )
        assert resp.status_code == 201, resp.text
        stored_name = resp.json()["file_path"]
        assert (relocated / "packages" / stored_name).read_bytes() == payload
        assert not (tmp_path / "uploads" / "packages" / stored_name).exists()
        download = client.get(f"/api/v1/packages/{resp.json()['id']}/download", headers=headers)
        assert download.status_code == 200 and download.content == payload


@pytest.mark.parametrize(
    "legacy_ref_factory",
    [
        lambda name: f"/opt/old/deploy/uploads/packages/{name}",
        lambda name: rf"D:\old\deploy\uploads\packages\{name}",
    ],
)
def test_legacy_absolute_path_downloads_from_new_root_by_basename(tmp_path, legacy_ref_factory):
    pkg_root = tmp_path / "uploads" / "packages"
    pkg_root.mkdir(parents=True)
    name = f"{uuid.uuid4().hex}_legacy-{uuid.uuid4().hex[:6]}.bin"
    payload = b"legacy-absolute-path-payload-" + name.encode()
    (pkg_root / name).write_bytes(payload)
    pkg_id = _insert_package(legacy_ref_factory(name), "legacy")

    with TestClient(app) as client:
        headers = _login(client)
        resp = client.get(f"/api/v1/packages/{pkg_id}/download", headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.content == payload


def test_download_rejects_traversal_and_missing_external_absolute(tmp_path):
    uploads = tmp_path / "uploads"
    pkg_root = uploads / "packages"
    pkg_root.mkdir(parents=True)
    secret = uploads / "escape.bin"
    secret.write_bytes(b"OUTSIDE-PACKAGES-SECRET")
    external = tmp_path / "other" / "packages" / "not-in-current-root.bin"
    external.parent.mkdir(parents=True)
    external.write_bytes(b"EXTERNAL-SECRET")
    ids = [
        _insert_package("../escape.bin", "traversal-slash"),
        _insert_package(r"..\escape.bin", "traversal-backslash"),
        _insert_package(str(external), "external"),
        _insert_package("missing.bin", "missing"),
    ]
    with TestClient(app) as client:
        headers = _login(client)
        for pkg_id in ids:
            resp = client.get(f"/api/v1/packages/{pkg_id}/download", headers=headers)
            assert resp.status_code == 404
            assert b"SECRET" not in resp.content


def test_db_commit_failure_removes_new_file_and_row(tmp_path, monkeypatch):
    from backend.api import packages as packages_api

    pkg_root = tmp_path / "uploads" / "packages"
    before_count = _package_count()
    real_commit = Session.commit

    def failing_commit(self):
        if any(isinstance(obj, SoftwarePackage) for obj in self.new):
            raise RuntimeError("simulated commit failure")
        return real_commit(self)

    with TestClient(app, raise_server_exceptions=False) as client:
        headers = _login(client)
        monkeypatch.setattr(Session, "commit", failing_commit)
        resp = client.post(
            "/api/v1/packages/upload",
            headers=headers,
            data={"name": "CommitFailPkg", "category": "runtime", "version": "1.0"},
            files={"file": ("commit-fail.bin", b"will-be-rolled-back", "application/octet-stream")},
        )
        assert resp.status_code == 500

    assert _package_count() == before_count
    assert not pkg_root.exists() or list(pkg_root.iterdir()) == []
    assert packages_api._resolve_package_file is not None


def test_oversize_empty_and_boundary_leave_no_residue(tmp_path, monkeypatch):
    from backend.api import packages as packages_api

    monkeypatch.setattr(packages_api, "MAX_PACKAGE_UPLOAD_BYTES", 64)
    pkg_root = tmp_path / "uploads" / "packages"
    suffix = uuid.uuid4().hex[:8]
    with TestClient(app) as client:
        headers = _login(client)
        before = _package_count()

        def upload(content: bytes):
            return client.post(
                "/api/v1/packages/upload",
                headers=headers,
                data={"name": f"LimitPkg-{suffix}", "category": "os_patch", "version": "1.0.0"},
                files={"file": ("limit.bin", content, "application/octet-stream")},
            )

        oversize = upload(b"X" * 65)
        assert oversize.status_code == 413, oversize.text
        assert "上限" in oversize.json()["detail"]
        assert not pkg_root.exists() or list(pkg_root.iterdir()) == []
        assert _package_count() == before

        empty = upload(b"")
        assert empty.status_code == 400, empty.text
        assert "不能为空" in empty.json()["detail"]
        assert _package_count() == before

        exact = bytes(range(64))
        accepted = upload(exact)
        assert accepted.status_code == 201, accepted.text
        data = accepted.json()
        assert data["file_size"] == 64
        assert data["sha256"] == hashlib.sha256(exact).hexdigest()
        assert _package_count() == before + 1
        assert [p.name for p in pkg_root.iterdir()] == [data["file_path"]]
        assert not any(p.name.endswith(".part") for p in pkg_root.iterdir())

        assert upload(b"Y" * 100).status_code == 413
        assert [p.name for p in pkg_root.iterdir()] == [data["file_path"]]
        assert _package_count() == before + 1


def test_upload_disk_io_runs_in_worker_thread_and_loop_stays_responsive(tmp_path, monkeypatch):
    from backend.api import packages as packages_api

    original = packages_api._stream_upload_to_disk
    observed: dict = {}

    def spy(src, temp_path, dest_path, max_bytes, chunk_size):
        observed["thread"] = threading.get_ident()
        observed["temp"] = Path(temp_path).name
        time.sleep(0.08)
        return original(src, temp_path, dest_path, max_bytes, chunk_size)

    monkeypatch.setattr(packages_api, "_stream_upload_to_disk", spy)
    payload = (b"event-loop-probe-" * 4096) + b"tail"

    async def scenario():
        loop_thread = threading.get_ident()
        state = {"ticks": 0, "stop": False}

        async def ticker():
            while not state["stop"]:
                await asyncio.sleep(0.01)
                state["ticks"] += 1

        tick_task = asyncio.create_task(ticker())
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                login = await client.post(
                    "/api/v1/auth/login", json={"username": "admin", "password": "admin123"}
                )
                assert login.status_code == 200, login.text
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
                resp = await client.post(
                    "/api/v1/packages/upload",
                    headers=headers,
                    data={"name": "AsyncPkg", "category": "runtime", "version": "1.0.0"},
                    files={"file": ("async.bin", payload, "application/octet-stream")},
                )
                assert resp.status_code == 201, resp.text
                return resp.json(), loop_thread, state["ticks"]
        finally:
            state["stop"] = True
            await tick_task

    uploaded, loop_thread, ticks = asyncio.run(scenario())
    assert observed["thread"] != loop_thread
    assert ticks >= 2
    assert observed["temp"].startswith(".") and observed["temp"].endswith(".part")
    assert uploaded["sha256"] == hashlib.sha256(payload).hexdigest()
    pkg_root = tmp_path / "uploads" / "packages"
    assert [p.name for p in pkg_root.iterdir()] == [uploaded["file_path"]]


def test_external_registration_requires_sha256_hex():
    good_sha = "A" * 64
    base = {
        "name": "ExternalPkg",
        "category": "database",
        "version": "8.1.3",
        "os_arch": "linux-x86_64",
        "external_url": "https://nas.example.test/dm8.iso",
        "file_size": 4096,
    }
    with TestClient(app) as client:
        headers = _login(client)
        missing = client.post("/api/v1/packages/register", headers=headers, json=base)
        assert missing.status_code == 422, missing.text
        short = client.post(
            "/api/v1/packages/register", headers=headers, json={**base, "sha256": "abc123"}
        )
        assert short.status_code == 422, short.text
        non_hex = client.post(
            "/api/v1/packages/register", headers=headers, json={**base, "sha256": "z" * 64}
        )
        assert non_hex.status_code == 422, non_hex.text
        valid = client.post(
            "/api/v1/packages/register", headers=headers, json={**base, "sha256": good_sha}
        )
        assert valid.status_code == 201, valid.text
        assert valid.json()["sha256"] == good_sha.lower()
        assert valid.json()["storage_mode"] == "external_url"
