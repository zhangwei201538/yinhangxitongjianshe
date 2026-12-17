"""业务 Wiki 的版本历史、版本恢复、图片上传与目录树约束。"""
import uuid

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission
from backend.models.models import AuditLog, User

PASSWORD = "Pass1234!"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
SVG_BYTES = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>'


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _admin(client: TestClient) -> dict:
    return _login(client, "admin", "admin123")


def _create_user(username: str) -> int:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(PASSWORD),
                full_name=username,
                role="operator",
                email=f"{username}@bank.local",
                is_active=True,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        return user.id
    finally:
        db.close()


def _grant(app_id: int, user_id: int, role: str, envs: str = "dev,preprod,prod") -> None:
    db = SessionLocal()
    try:
        db.add(
            AppPermission(
                app_id=app_id, user_id=user_id, role=role, envs=envs, granted_by="admin", is_active=True
            )
        )
        db.commit()
    finally:
        db.close()


def _create_app(client: TestClient, suffix: str) -> int:
    code = f"wiki-{suffix}"
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": code,
            "name": f"Wiki 测试应用 {suffix}",
            "tier": "tier2",
            "dev_registry": f"sim://dev-harbor.bank.local/{code}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/{code}",
            "prod_registry": f"sim://prod-harbor.bank.local/{code}",
            "servers": [],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _ready(client: TestClient, suffix: str) -> dict:
    app_id = _create_app(client, suffix)
    _grant(app_id, _create_user(f"wiki_dev_{suffix}"), "dev")
    _grant(app_id, _create_user(f"wiki_view_{suffix}"), "viewer")
    return {
        "app_id": app_id,
        "dev": _login(client, f"wiki_dev_{suffix}"),
        "viewer": _login(client, f"wiki_view_{suffix}"),
    }


def _create_page(client: TestClient, headers: dict, app_id: int, title: str, content: str, parent_id: int | None = None) -> dict:
    resp = client.post(
        "/api/v1/wiki",
        headers=headers,
        json={"app_id": app_id, "title": title, "content_md": content, "parent_id": parent_id},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_page_update_keeps_a_version_history_with_content_size():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _ready(client, suffix)
        page = _create_page(client, env["dev"], env["app_id"], "上线手册", "hello")
        assert page["version"] == 1
        assert page["content_size"] == 5
        page_id = page["id"]

        updated = client.put(
            f"/api/v1/wiki/{page_id}",
            headers=env["dev"],
            json={"title": "上线手册 v2", "content_md": "hello world"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["version"] == 2
        assert updated.json()["content_size"] == 11

        versions = client.get(f"/api/v1/wiki/{page_id}/versions", headers=env["viewer"])
        assert versions.status_code == 200, versions.text
        listed = versions.json()
        assert [item["version"] for item in listed] == [2, 1]
        assert listed[0]["title"] == "上线手册 v2"
        assert listed[0]["content_size"] == 11
        assert listed[0]["updated_by"] == f"wiki_dev_{suffix}"
        assert listed[0]["created_at"].endswith("Z")
        assert "content_md" not in listed[0]

        first = client.get(f"/api/v1/wiki/{page_id}/versions/1", headers=env["viewer"]).json()
        assert first["title"] == "上线手册"
        assert first["content_md"] == "hello"
        assert first["version"] == 1
        second = client.get(f"/api/v1/wiki/{page_id}/versions/2", headers=env["viewer"]).json()
        assert second["content_md"] == "hello world"

        assert client.get(f"/api/v1/wiki/{page_id}/versions/99", headers=env["viewer"]).status_code == 404

        listed_pages = client.get(f"/api/v1/wiki?app_id={env['app_id']}", headers=env["viewer"]).json()
        assert listed_pages["items"][0]["content_size"] == 11


def test_restore_creates_a_new_version_and_is_audited():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _ready(client, suffix)
        page = _create_page(client, env["dev"], env["app_id"], "回滚手册", "v1 content")
        page_id = page["id"]
        assert client.put(
            f"/api/v1/wiki/{page_id}", headers=env["dev"], json={"content_md": "v2 content"}
        ).status_code == 200

        forbidden = client.post(f"/api/v1/wiki/{page_id}/versions/1/restore", headers=env["viewer"])
        assert forbidden.status_code == 403

        restored = client.post(f"/api/v1/wiki/{page_id}/versions/1/restore", headers=env["dev"])
        assert restored.status_code == 200, restored.text
        body = restored.json()
        assert body["version"] == 3
        assert body["content_md"] == "v1 content"
        assert body["title"] == "回滚手册"

        versions = client.get(f"/api/v1/wiki/{page_id}/versions", headers=env["dev"]).json()
        assert [item["version"] for item in versions] == [3, 2, 1]
        latest = client.get(f"/api/v1/wiki/{page_id}/versions/3", headers=env["dev"]).json()
        assert latest["content_md"] == "v1 content"

        missing = client.post(f"/api/v1/wiki/{page_id}/versions/42/restore", headers=env["dev"])
        assert missing.status_code == 404

        db = SessionLocal()
        try:
            rows = (
                db.query(AuditLog)
                .filter(
                    AuditLog.module == "WIKI",
                    AuditLog.action == "restore_wiki_version",
                    AuditLog.username == f"wiki_dev_{suffix}",
                )
                .all()
            )
        finally:
            db.close()
        assert len(rows) == 1
        assert f"page_id={page_id}" in rows[0].detail


def test_parent_cycle_is_refused_and_explicit_null_moves_to_root():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _ready(client, suffix)
        root = _create_page(client, env["dev"], env["app_id"], "根", "root")
        child = _create_page(client, env["dev"], env["app_id"], "子", "child", parent_id=root["id"])
        grandchild = _create_page(client, env["dev"], env["app_id"], "孙", "grand", parent_id=child["id"])

        # A page cannot become a descendant of itself.
        cycle = client.put(f"/api/v1/wiki/{child['id']}", headers=env["dev"], json={"parent_id": grandchild["id"]})
        assert cycle.status_code == 400, cycle.text
        self_parent = client.put(f"/api/v1/wiki/{root['id']}", headers=env["dev"], json={"parent_id": root["id"]})
        assert self_parent.status_code == 400

        # Explicit null moves the page to the root...
        moved = client.put(f"/api/v1/wiki/{grandchild['id']}", headers=env["dev"], json={"parent_id": None})
        assert moved.status_code == 200, moved.text
        assert moved.json()["parent_id"] is None
        # ...while leaving parent_id out keeps the current parent.
        renamed = client.put(f"/api/v1/wiki/{child['id']}", headers=env["dev"], json={"title": "子（改名）"})
        assert renamed.json()["parent_id"] == root["id"]

        other_app = _create_app(client, suffix + "b")
        foreign = _create_page(client, _admin(client), other_app, "别处", "x")
        rejected = client.put(f"/api/v1/wiki/{child['id']}", headers=env["dev"], json={"parent_id": foreign["id"]})
        assert rejected.status_code == 400

        tree = client.get(f"/api/v1/wiki?app_id={env['app_id']}&view=tree", headers=env["dev"]).json()
        root_nodes = {node["id"]: node for node in tree["items"]}
        assert set(root_nodes) == {root["id"], grandchild["id"]}
        assert [node["id"] for node in root_nodes[root["id"]]["children"]] == [child["id"]]


def test_wiki_image_upload_serves_authenticated_bytes(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path / "uploads", raising=False)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _ready(client, suffix)
        page = _create_page(client, env["dev"], env["app_id"], "带图的页面", "see below")
        page_id = page["id"]

        uploaded = client.post(
            f"/api/v1/wiki/{page_id}/images",
            headers=env["dev"],
            files={"file": ("diagram.png", PNG_BYTES, "image/png")},
        )
        assert uploaded.status_code == 201, uploaded.text
        body = uploaded.json()
        assert body["url"].startswith(f"/api/v1/wiki/{page_id}/images/")
        assert body["url"].endswith(".png")
        assert body["markdown"] == f"![]({body['url']})"

        fetched = client.get(f"/api/v1/wiki/{page_id}/images/{body['url'].rsplit('/', 1)[1]}", headers=env["viewer"])
        assert fetched.status_code == 200
        assert fetched.headers["content-type"].startswith("image/png")
        assert fetched.content == PNG_BYTES

        unauthorized = client.get(body["url"])
        assert unauthorized.status_code == 401

        svg = client.post(
            f"/api/v1/wiki/{page_id}/images",
            headers=env["dev"],
            files={"file": ("arch.svg", SVG_BYTES, "image/svg+xml")},
        )
        assert svg.status_code == 201, svg.text
        svg_url = svg.json()["url"]
        svg_fetched = client.get(svg_url, headers=env["viewer"])
        assert svg_fetched.status_code == 200
        assert svg_fetched.headers["content-type"].startswith("image/svg+xml")
        assert svg_fetched.headers.get("content-security-policy") == "sandbox"
        assert svg_fetched.headers.get("x-content-type-options") == "nosniff"


def test_wiki_image_upload_rejects_bad_files_and_roles(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path / "uploads", raising=False)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _ready(client, suffix)
        page = _create_page(client, env["dev"], env["app_id"], "校验页面", "x")
        page_id = page["id"]

        def upload(headers: dict, name: str, data: bytes):
            return client.post(
                f"/api/v1/wiki/{page_id}/images", headers=headers, files={"file": (name, data, "application/octet-stream")}
            )

        # The type comes from the bytes, not from the file name.
        disguised = upload(env["dev"], "evil.png", b"MZ\x90\x00this is not a png")
        assert disguised.status_code == 400, disguised.text

        too_big = upload(env["dev"], "big.png", PNG_BYTES + b"\x00" * (5 * 1024 * 1024))
        assert too_big.status_code == 413, too_big.text

        denied = upload(env["viewer"], "x.png", PNG_BYTES)
        assert denied.status_code == 403

        other_app_id = _create_app(client, suffix + "b")
        outsider_id = _create_user(f"wiki_outsider_{suffix}")
        _grant(other_app_id, outsider_id, "dev")
        outsider = _login(client, f"wiki_outsider_{suffix}")
        assert upload(outsider, "x.png", PNG_BYTES).status_code == 403

        # Path tricks never resolve to a file.
        ok = upload(env["dev"], "ok.png", PNG_BYTES)
        assert ok.status_code == 201
        traversal = client.get(f"/api/v1/wiki/{page_id}/images/..%2F..%2Fsecret.png", headers=env["dev"])
        assert traversal.status_code in (400, 404)
