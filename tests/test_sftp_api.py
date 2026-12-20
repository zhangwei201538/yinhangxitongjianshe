"""D-41 Web SFTP API regression tests using an injected fake SFTP client."""
from __future__ import annotations

import errno
import stat
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password, issue_download_ticket
from backend.main import app
from backend.models.models import AuditLog, ServerAsset, User
from backend.services import sftp_service
from backend.services.sftp_service import SftpPathError, safe_upload_name


class FakeFile:
    def __init__(self, data: bytes = b"", *, writable: bool = False) -> None:
        self.data = bytearray(data)
        self.writable = writable
        self.closed = False
        self.position = 0

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            chunk = bytes(self.data[self.position :])
            self.position = len(self.data)
            return chunk
        chunk = bytes(self.data[self.position : self.position + size])
        self.position += len(chunk)
        return chunk

    def write(self, data: bytes) -> int:
        if not self.writable:
            raise OSError("file is not writable")
        self.data.extend(data)
        return len(data)

    def close(self) -> None:
        self.closed = True


class FakeSftp:
    def __init__(self, directories: dict[str, list[str]], files: dict[str, bytes]) -> None:
        self.directories = directories
        self.files = dict(files)
        self.temp_files: dict[str, FakeFile] = {}
        self.open_files: list[FakeFile] = []
        self.created_temp: list[str] = []
        self.removed: list[str] = []
        self.renamed: list[tuple[str, str]] = []
        self.list_calls: list[str] = []
        self.list_error: Exception | None = None

    def _attrs(self, name: str, *, is_dir: bool, size: int = 0, mtime: float = 1_700_000_000.0):
        return SimpleNamespace(
            filename=name,
            st_mode=(stat.S_IFDIR | 0o755) if is_dir else (stat.S_IFREG | 0o644),
            st_size=size,
            st_mtime=mtime,
        )

    def listdir_attr(self, path: str):
        self.list_calls.append(path)
        if self.list_error is not None:
            raise self.list_error
        names = self.directories.get(path)
        if names is None:
            raise OSError(errno.ENOENT, "no such directory", path)
        attrs = []
        for name in names:
            child = f"{path.rstrip('/')}/{name}"
            if name in self.directories or child in self.directories:
                attrs.append(self._attrs(name, is_dir=True))
            elif child in self.files:
                attrs.append(self._attrs(name, is_dir=False, size=len(self.files[child])))
            else:
                attrs.append(self._attrs(name, is_dir=False, size=0))
        return attrs

    def stat(self, path: str):
        if path in self.directories:
            return self._attrs(path.rsplit("/", 1)[-1], is_dir=True)
        if path in self.files:
            return self._attrs(path.rsplit("/", 1)[-1], is_dir=False, size=len(self.files[path]))
        raise OSError(errno.ENOENT, "no such file", path)

    def open(self, path: str, mode: str):
        if mode.startswith("w"):
            file_obj = FakeFile(writable=True)
            self.temp_files[path] = file_obj
            self.created_temp.append(path)
            self.open_files.append(file_obj)
            return file_obj
        if path not in self.files:
            raise OSError(errno.ENOENT, "no such file", path)
        file_obj = FakeFile(self.files[path])
        self.open_files.append(file_obj)
        return file_obj

    def rename(self, source: str, destination: str):
        if source not in self.temp_files:
            raise OSError(errno.ENOENT, "missing temporary upload", source)
        file_obj = self.temp_files.pop(source)
        self.files[destination] = bytes(file_obj.data)
        self.renamed.append((source, destination))

    def remove(self, path: str):
        self.removed.append(path)
        self.temp_files.pop(path, None)
        self.files.pop(path, None)


class FakeSession:
    def __init__(self, fake: FakeSftp, state: dict) -> None:
        self.fake = fake
        self.state = state

    def __enter__(self):
        self.state["entered"] += 1
        return self.fake

    def __exit__(self, exc_type, exc, tb):
        self.state["exited"] += 1
        return False


def _install_fake(monkeypatch, fake: FakeSftp) -> dict:
    state = {"entered": 0, "exited": 0}
    monkeypatch.setattr(sftp_service, "open_sftp_session", lambda asset: FakeSession(fake, state))
    return state


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _ensure_user(username: str, role: str = "viewer", password: str = "Sftp-Review-Pass!42") -> None:
    db = SessionLocal()
    try:
        if db.query(User).filter(User.username == username).first() is None:
            db.add(
                User(
                    username=username,
                    password_hash=hash_password(password),
                    full_name=username,
                    role=role,
                    email=f"{username}@bank.test",
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()


def _make_asset(auth_type: str = "password", *, hostname: str | None = None) -> ServerAsset:
    db = SessionLocal()
    try:
        suffix = uuid.uuid4().hex[:8]
        asset = ServerAsset(
            hostname=hostname or f"sftp-asset-{suffix}",
            ip=f"10.251.0.{int(suffix[:2], 16) % 240 + 1}",
            port=22,
            ssh_user="ops",
            auth_type=auth_type,
            ssh_password="fake-password-value" if auth_type == "password" else "",
            ssh_host_key_fingerprint="SHA256:test-fixture-fingerprint",
            status="online",
        )
        db.add(asset)
        db.commit()
        db.refresh(asset)
        db.expunge(asset)
        return asset
    finally:
        db.close()


def _audit_rows(action: str, target_prefix: str) -> list[AuditLog]:
    db = SessionLocal()
    try:
        return (
            db.query(AuditLog)
            .filter(AuditLog.action == action, AuditLog.target.like(f"{target_prefix}%"))
            .order_by(AuditLog.id.asc())
            .all()
        )
    finally:
        db.close()


def test_sftp_list_download_upload_and_audit(monkeypatch):
    fake = FakeSftp(
        directories={"/": ["tmp"], "/tmp": ["docs", "note.txt", ".hidden"], "/tmp/docs": []},
        files={"/tmp/note.txt": b"hello sftp file content\n", "/tmp/.hidden": b"x"},
    )
    state = _install_fake(monkeypatch, fake)
    asset = _make_asset()
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        listed = client.get(f"/api/v1/ssh/{asset.id}/sftp/list", headers=admin, params={"path": "/tmp"})
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["path"] == "/tmp"
        assert fake.list_calls == ["/tmp"]
        assert [entry["name"] for entry in body["entries"]] == ["docs", ".hidden", "note.txt"]
        by_name = {entry["name"]: entry for entry in body["entries"]}
        assert by_name["docs"] == {
            "name": "docs",
            "path": "/tmp/docs",
            "is_dir": True,
            "size": 0,
            "mtime": by_name["docs"]["mtime"],
        }
        assert by_name["note.txt"]["is_dir"] is False
        assert by_name["note.txt"]["size"] == len(b"hello sftp file content\n")
        assert by_name["note.txt"]["mtime"] and by_name["note.txt"]["mtime"].endswith("Z")

        downloaded = client.get(
            f"/api/v1/ssh/{asset.id}/sftp/download", headers=admin, params={"path": "/tmp/note.txt"}
        )
        assert downloaded.status_code == 200, downloaded.text
        assert downloaded.content == b"hello sftp file content\n"
        disposition = downloaded.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert "note.txt" in disposition

        uploaded = client.post(
            f"/api/v1/ssh/{asset.id}/sftp/upload",
            headers=admin,
            data={"path": "/tmp"},
            files={"file": ("new-file.txt", b"uploaded via fake sftp", "text/plain")},
        )
        assert uploaded.status_code == 200, uploaded.text
        assert uploaded.json() == {
            "name": "new-file.txt",
            "path": "/tmp/new-file.txt",
            "size": len(b"uploaded via fake sftp"),
        }
        assert fake.files["/tmp/new-file.txt"] == b"uploaded via fake sftp"
        assert fake.renamed and fake.renamed[-1][1] == "/tmp/new-file.txt"
        source = fake.renamed[-1][0]
        assert source.startswith("/tmp/.new-file.txt.") and source.endswith(".sftp-upload")
        assert all(file_obj.closed for file_obj in fake.open_files)

    assert state == {"entered": 3, "exited": 3}
    assert _audit_rows("SFTP_LIST", asset.hostname)
    assert _audit_rows("SFTP_DOWNLOAD", asset.hostname)
    assert _audit_rows("SFTP_UPLOAD", asset.hostname)
    assert any("new-file.txt" in row.target for row in _audit_rows("SFTP_UPLOAD", asset.hostname))
    assert all("fake-password-value" not in (row.detail or "") for row in _audit_rows("SFTP_LIST", asset.hostname))


def test_sftp_download_ticket_is_single_use_and_bound_to_path(monkeypatch):
    fake = FakeSftp(directories={"/downloads": []}, files={"/downloads/report.bin": b"binary\x00payload"})
    _install_fake(monkeypatch, fake)
    asset = _make_asset()
    db = SessionLocal()
    try:
        admin_row = db.query(User).filter(User.username == "admin").first()
        path = f"/api/v1/ssh/{asset.id}/sftp/download"
        ticket, _ttl = issue_download_ticket(admin_row, path, ttl_seconds=60)
    finally:
        db.close()
    with TestClient(app) as client:
        url = f"/api/v1/ssh/{asset.id}/sftp/download"
        first = client.get(url, params={"path": "/downloads/report.bin", "ticket": ticket})
        assert first.status_code == 200, first.text
        assert first.content == b"binary\x00payload"
        replay = client.get(url, params={"path": "/downloads/report.bin", "ticket": ticket})
        assert replay.status_code == 401
    assert len(_audit_rows("SFTP_DOWNLOAD", asset.hostname)) == 1
    denied = _audit_rows("SFTP_DENIED", asset.hostname)
    assert any(row.status == "failed" and "HTTP 401" in row.detail for row in denied)


def test_sftp_role_and_asset_denials_are_audited(monkeypatch):
    fake = FakeSftp(directories={"/tmp": []}, files={})
    _install_fake(monkeypatch, fake)
    viewer_name = f"sftp_viewer_{uuid.uuid4().hex[:6]}"
    operator_name = f"sftp_operator_{uuid.uuid4().hex[:6]}"
    _ensure_user(viewer_name, "viewer")
    _ensure_user(operator_name, "operator")
    password_asset = _make_asset()
    simulated_asset = _make_asset("simulated")
    local_asset = _make_asset("local")
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        viewer = _login(client, viewer_name, "Sftp-Review-Pass!42")
        operator = _login(client, operator_name, "Sftp-Review-Pass!42")
        denied_role = client.get(f"/api/v1/ssh/{password_asset.id}/sftp/list", headers=viewer, params={"path": "/tmp"})
        assert denied_role.status_code == 403
        assert denied_role.json()["detail"]
        simulated = client.get(
            f"/api/v1/ssh/{simulated_asset.id}/sftp/list", headers=admin, params={"path": "/tmp"}
        )
        assert simulated.status_code == 400
        monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", False, raising=False)
        local_disabled = client.get(
            f"/api/v1/ssh/{local_asset.id}/sftp/list", headers=admin, params={"path": "/tmp"}
        )
        assert local_disabled.status_code == 403
        monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", True, raising=False)
        local_operator = client.get(
            f"/api/v1/ssh/{local_asset.id}/sftp/list", headers=operator, params={"path": "/tmp"}
        )
        assert local_operator.status_code == 403
        upload_denied = client.post(
            f"/api/v1/ssh/{password_asset.id}/sftp/upload",
            headers=viewer,
            data={"path": "/tmp"},
            files={"file": ("denied.txt", b"x", "text/plain")},
        )
        assert upload_denied.status_code == 403
    assert fake.list_calls == []
    for asset in (password_asset, simulated_asset, local_asset):
        rows = _audit_rows("SFTP_DENIED", asset.hostname)
        assert rows and all(row.status == "failed" for row in rows)


def test_sftp_path_validation_rejects_control_and_relative_paths(monkeypatch):
    fake = FakeSftp(directories={"/tmp": []}, files={})
    _install_fake(monkeypatch, fake)
    asset = _make_asset()
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        for bad_path in ("tmp/relative", "/tmp/\nnotice", "/tmp/\x00nul", "/tmp/\u0085"):
            response = client.get(f"/api/v1/ssh/{asset.id}/sftp/list", headers=admin, params={"path": bad_path})
            assert response.status_code in {400, 422}, (bad_path, response.text)
        traversal_name = client.post(
            f"/api/v1/ssh/{asset.id}/sftp/upload",
            headers=admin,
            data={"path": "/tmp"},
            files={"file": ("../escape.txt", b"x", "text/plain")},
        )
        assert traversal_name.status_code == 400
    assert fake.list_calls == []
    assert fake.created_temp == []
    assert _audit_rows("SFTP_DENIED", asset.hostname)
    for bad_name in ("bad\nname.txt", "bad\x00name.txt", "dir/escape.txt", "..", "a\\b.txt"):
        with pytest.raises(SftpPathError):
            safe_upload_name(bad_name)


def test_sftp_download_rejects_directory_and_unknown_path(monkeypatch):
    fake = FakeSftp(directories={"/tmp": ["docs"], "/tmp/docs": []}, files={})
    _install_fake(monkeypatch, fake)
    asset = _make_asset()
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        directory = client.get(
            f"/api/v1/ssh/{asset.id}/sftp/download", headers=admin, params={"path": "/tmp/docs"}
        )
        assert directory.status_code == 400
        missing = client.get(f"/api/v1/ssh/{asset.id}/sftp/download", headers=admin, params={"path": "/tmp/nope"})
        assert missing.status_code == 404
    assert _audit_rows("SFTP_DENIED", asset.hostname)


def test_sftp_upload_over_limit_returns_413_and_removes_temp_file(monkeypatch):
    fake = FakeSftp(directories={"/upload": []}, files={})
    _install_fake(monkeypatch, fake)
    asset = _make_asset()
    monkeypatch.setattr(settings, "SFTP_MAX_BYTES", 8, raising=False)
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        response = client.post(
            f"/api/v1/ssh/{asset.id}/sftp/upload",
            headers=admin,
            data={"path": "/upload"},
            files={"file": ("too-big.bin", b"0123456789ABCDEF", "application/octet-stream")},
        )
        assert response.status_code == 413, response.text
        assert response.json()["detail"]
    assert fake.created_temp, "upload must write to a temporary remote file first"
    assert fake.temp_files == {}
    assert fake.removed == fake.created_temp
    assert "/upload/too-big.bin" not in fake.files
    assert fake.renamed == []
    assert all(file_obj.closed for file_obj in fake.open_files)
    denied = _audit_rows("SFTP_DENIED", asset.hostname)
    assert any("TOO_LARGE" in row.detail for row in denied)


def test_sftp_list_requires_authentication(monkeypatch):
    fake = FakeSftp(directories={"/tmp": []}, files={})
    _install_fake(monkeypatch, fake)
    asset = _make_asset()
    with TestClient(app) as client:
        assert client.get(f"/api/v1/ssh/{asset.id}/sftp/list", params={"path": "/tmp"}).status_code == 401
        assert client.get(f"/api/v1/ssh/{asset.id}/sftp/download", params={"path": "/tmp/x"}).status_code == 401


@pytest.mark.parametrize("raw, expected", [("/tmp/../etc", "/etc"), ("/tmp/./a//b", "/tmp/a/b"), ("//tmp", "/tmp")])
def test_sftp_posix_path_normalization(raw, expected):
    assert sftp_service.normalize_remote_path(raw) == expected
