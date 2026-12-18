"""Z5 健壮性：分页约定、上传目录与内容识别、工作簿只读、敏感值脱敏随密文更新。"""
import uuid

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import Application, AppPermission
from backend.models.models import User
from backend.services.release_bundle_service import _redact_secrets_in_text, redact_change_doc

PASSWORD = "Pass1234!"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
SVG_BYTES = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"></svg>'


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


def _grant(app_id: int, user_id: int, role: str, envs: str) -> None:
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


def _create_app(client: TestClient, suffix: str) -> tuple[int, str]:
    code = f"z5-{suffix}"
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": code,
            "name": f"健壮性测试 {suffix}",
            "tier": "tier2",
            "dev_registry": f"sim://dev-harbor.bank.local/{code}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/{code}",
            "prod_registry": f"sim://prod-harbor.bank.local/{code}",
            "servers": [],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"], code


def _assert_envelope(resp, total: int | None = None):
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert isinstance(body, dict), body
    assert set(body) == {"items", "page", "page_size", "total"}
    if total is not None:
        assert body["total"] == total
    assert len(body["items"]) <= body["page_size"]


def test_list_endpoints_keep_flat_arrays_and_offer_paging():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, code = _create_app(client, suffix)
        admin = _admin(client)
        for index in range(3):
            resp = client.post(
                f"/api/v1/apps/{app_id}/announcements",
                headers=admin,
                json={"title": f"公告 {index}", "content": "x", "env": "prod", "severity": "info"},
            )
            assert resp.status_code == 201, resp.text
        member_id = _create_user(f"z5_member_{suffix}")
        _grant(app_id, member_id, "dev", "dev")
        assert client.post(
            "/api/v1/variables",
            headers=admin,
            json={"app_id": app_id, "var_type": "paas", "level": "common", "scope_type": "env", "scope_ref": "dev", "key": "JVM_XMX", "value": "2g"},
        ).status_code == 201
        assert client.post(
            "/api/v1/pipelines",
            headers=_login(client, f"z5_member_{suffix}"),
            json={"app_id": app_id, "name": "分页", "template_key": "bank_paas_standard"},
        ).status_code == 201
        assert client.post(
            "/api/v1/wiki",
            headers=_login(client, f"z5_member_{suffix}"),
            json={"app_id": app_id, "title": "分页页", "content_md": "x"},
        ).status_code == 201
        assert client.post(
            "/api/v1/registries/images",
            headers=admin,
            json={"app_id": app_id, "env": "dev", "image_name": code, "image_tag": "v1", "image_digest": "sha256:" + "ab" * 32},
        ).status_code == 201

        # Without page/page_size the flat arrays are unchanged.
        announcements = client.get(f"/api/v1/apps/{app_id}/announcements", headers=admin)
        assert announcements.status_code == 200
        assert isinstance(announcements.json(), list) and len(announcements.json()) == 3

        _assert_envelope(client.get(f"/api/v1/apps/{app_id}/announcements?page=1&page_size=2", headers=admin), 3)
        _assert_envelope(client.get(f"/api/v1/apps/{app_id}/members?page=1&page_size=1", headers=admin), 1)
        _assert_envelope(client.get(f"/api/v1/variables?app_id={app_id}&page=1&page_size=1", headers=admin), 1)
        _assert_envelope(client.get(f"/api/v1/pipelines?app_id={app_id}&page=1&page_size=1", headers=admin), 1)
        _assert_envelope(client.get(f"/api/v1/wiki?app_id={app_id}&page=1&page_size=1", headers=admin), 1)
        _assert_envelope(client.get(f"/api/v1/registries/images?app_id={app_id}&page=1&page_size=1", headers=admin), 1)
        _assert_envelope(client.get(f"/api/v1/registries/promotions?app_id={app_id}&page=1&page_size=1", headers=admin), 0)
        _assert_envelope(client.get(f"/api/v1/registries/bundles?app_id={app_id}&page=1&page_size=1", headers=admin), 0)
        _assert_envelope(client.get(f"/api/v1/collaborations?app_id={app_id}&page=1&page_size=1", headers=admin), 0)
        _assert_envelope(client.get("/api/v1/permissions/requests/mine?page=1&page_size=1", headers=admin))
        _assert_envelope(client.get("/api/v1/permissions/requests/pending?page=1&page_size=1", headers=admin))
        apps_all = client.get("/api/v1/apps", headers=admin).json()
        _assert_envelope(client.get("/api/v1/apps?page=1&page_size=1", headers=admin), len(apps_all))


def test_architecture_upload_uses_configured_dir_and_checks_content(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path / "uploads", raising=False)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, _code = _create_app(client, suffix)
        admin = _admin(client)

        good = client.post(
            f"/api/v1/apps/{app_id}/architecture/upload",
            headers=admin,
            files={"file": ("arch.png", PNG_BYTES, "image/png")},
        )
        assert good.status_code == 200, good.text
        assert good.json()["architecture_type"] == "image"

        db = SessionLocal()
        try:
            stored = db.query(Application).filter(Application.id == app_id).first().architecture_image_path
        finally:
            db.close()
        # Only the file name is stored; the directory is configuration, not data.
        assert stored and "/" not in stored and "\\" not in stored
        assert stored.endswith(".png")
        assert (tmp_path / "uploads" / "architecture" / stored).is_file()

        fetched = client.get(f"/api/v1/apps/{app_id}/architecture/image", headers=admin)
        assert fetched.status_code == 200
        assert fetched.content == PNG_BYTES

        # Content is checked against the declared type: a renamed binary is refused.
        disguised = client.post(
            f"/api/v1/apps/{app_id}/architecture/upload",
            headers=admin,
            files={"file": ("arch.png", b"%PDF-1.4 not an image", "image/png")},
        )
        assert disguised.status_code == 400, disguised.text

        # SVG is accepted on its content and served sandboxed.
        svg = client.post(
            f"/api/v1/apps/{app_id}/architecture/upload",
            headers=admin,
            files={"file": ("arch.svg", SVG_BYTES, "image/svg+xml")},
        )
        assert svg.status_code == 200, svg.text
        served = client.get(f"/api/v1/apps/{app_id}/architecture/image", headers=admin)
        assert served.status_code == 200
        assert served.headers.get("content-security-policy") == "sandbox"


def test_secret_redaction_never_uses_a_stale_value(tmp_path):
    """Decrypted secrets may be cached, but the lookup of which secrets exist is always fresh."""
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, _code = _create_app(client, suffix)
        admin = _admin(client)
        created = client.post(
            "/api/v1/variables",
            headers=admin,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "prod",
                "key": "DB_PASSWORD",
                "value": "FirstSecret#1",
                "is_secret": True,
            },
        )
        assert created.status_code == 201, created.text
        var_id = created.json()["id"]

        db = SessionLocal()
        try:
            first = _redact_secrets_in_text(db, app_id, "密码是 FirstSecret#1，请勿外传")
            assert "FirstSecret#1" not in first and "***MASKED***" in first
            # Rotate the secret: the old ciphertext must not keep masking, and the new value must be.
            updated = client.put(
                f"/api/v1/variables/{var_id}",
                headers=admin,
                json={"value": "SecondSecret#2"},
            )
            assert updated.status_code == 200, updated.text
            db.expire_all()
            second = _redact_secrets_in_text(db, app_id, "旧 SecondSecret#2 新")
            assert "SecondSecret#2" not in second and "***MASKED***" in second
            old_text = _redact_secrets_in_text(db, app_id, "旧值 FirstSecret#1 已失效")
            assert old_text == "旧值 FirstSecret#1 已失效"
            doc = redact_change_doc(db, app_id, "DB_PASSWORD=SecondSecret#2\nOTHER_TOKEN=xyz")
            assert "SecondSecret#2" not in doc and "xyz" not in doc
        finally:
            db.close()
