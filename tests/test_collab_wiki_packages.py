import hashlib
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.models import AlertEvent, AuditLog, User


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_user(username: str, password: str = "Pass1234!", role: str = "viewer") -> User:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(password),
                full_name=username,
                role=role,
                email=f"{username}@bank.local",
                is_active=True,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        return user
    finally:
        db.close()


def _create_app(client: TestClient, admin_headers: dict, suffix: str) -> int:
    resp = client.post(
        "/api/v1/apps",
        headers=admin_headers,
        json={
            "code": f"bank-app-{suffix}",
            "name": f"银行核心账务-{suffix}",
            "department": "核心银行部",
            "tier": "tier1",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _grant_app_role(
    client: TestClient,
    admin_headers: dict,
    user_headers: dict,
    app_id: int,
    role: str = "ops",
    envs: str = "dev,preprod,prod",
) -> None:
    req_resp = client.post(
        "/api/v1/permissions/requests",
        headers=user_headers,
        json={"app_id": app_id, "role": role, "envs": envs, "duration_days": 30, "reason": "task6 test"},
    )
    assert req_resp.status_code == 201, req_resp.text
    req_id = req_resp.json()["id"]
    rev_resp = client.post(
        f"/api/v1/permissions/requests/{req_id}/review",
        headers=admin_headers,
        json={"action": "approve", "comment": "approved"},
    )
    assert rev_resp.status_code == 200, rev_resp.text


def _create_alert_event(suffix: str) -> int:
    db = SessionLocal()
    try:
        ev = AlertEvent(
            rule_name=f"核心交易延迟告警-{suffix}",
            hostname=f"core-pay-node-{suffix}",
            severity="critical",
            metric="cpu_usage",
            current_value=95.6,
            threshold=90.0,
            message=f"[CRITICAL] core-pay-node-{suffix} 交易线程池耗尽导致超时",
            status="firing",
        )
        db.add(ev)
        db.commit()
        db.refresh(ev)
        return ev.id
    finally:
        db.close()


def test_alert_to_collaboration_mentions_ops_and_converts_to_wiki():
    suffix = uuid.uuid4().hex[:6]
    ops_username = f"ops_user_{suffix}"
    outsider_username = f"outsider_{suffix}"
    _create_user(ops_username, "Pass1234!", role="operator")
    _create_user(outsider_username, "Pass1234!", role="viewer")
    alert_event_id = _create_alert_event(suffix)

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        ops_headers = _login(client, ops_username, "Pass1234!")
        outsider_headers = _login(client, outsider_username, "Pass1234!")

        app_id = _create_app(client, admin_headers, suffix)
        _grant_app_role(client, admin_headers, ops_headers, app_id, role="ops")

        # 1. One-click create collaboration from alert event
        create_resp = client.post(
            "/api/v1/collaborations",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "alert_event_id": alert_event_id,
                "summary": f"生产核心账务节点出现线程池满载，请排查根因 ({suffix})",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        collab = create_resp.json()
        collab_id = collab["id"]
        assert collab["app_id"] == app_id
        assert collab["alert_event_id"] == alert_event_id
        assert collab["status"] == "open"

        # Unauthorized outsider cannot read collaboration or wiki for this app
        assert client.get(f"/api/v1/collaborations/{collab_id}", headers=outsider_headers).status_code == 403
        assert client.get(f"/api/v1/wiki?app_id={app_id}", headers=outsider_headers).status_code == 403

        # 2. Post comment mentioning @ops_user
        comment_resp = client.post(
            f"/api/v1/collaborations/{collab_id}/comments",
            headers=admin_headers,
            json={"content": f"请 @{ops_username} 立即抓取线程 dump 并核对数据库连接池配置 keyword_{suffix}"},
        )
        assert comment_resp.status_code == 201, comment_resp.text
        comment_data = comment_resp.json()
        assert ops_username in comment_data["mentions"]

        # 3. Verify ops_user receives unread Notification
        notif_resp = client.get("/api/v1/notifications", headers=ops_headers)
        assert notif_resp.status_code == 200, notif_resp.text
        notif_payload = notif_resp.json()
        assert notif_payload["unread_count"] >= 1
        matched_notifs = [
            n for n in notif_payload["items"]
            if n["category"] == "mention" and f"keyword_{suffix}" in n["content"] and not n["is_read"]
        ]
        assert len(matched_notifs) == 1
        notif_id = matched_notifs[0]["id"]

        # Mark notification read
        read_resp = client.post(f"/api/v1/notifications/{notif_id}/read", headers=ops_headers)
        assert read_resp.status_code == 200, read_resp.text
        assert read_resp.json()["is_read"] is True

        # 4. Update status to investigating, then promote to Wiki postmortem
        patch_resp = client.patch(
            f"/api/v1/collaborations/{collab_id}/status",
            headers=ops_headers,
            json={"status": "investigating"},
        )
        assert patch_resp.status_code == 200, patch_resp.text
        assert patch_resp.json()["status"] == "investigating"

        promote_resp = client.post(
            f"/api/v1/collaborations/{collab_id}/promote-to-wiki",
            headers=ops_headers,
            json={"extra_notes": f"已完成线程池扩容与连接池调优 postmortem_marker_{suffix}"},
        )
        assert promote_resp.status_code == 201, promote_resp.text
        promoted = promote_resp.json()
        wiki_page = promoted["wiki_page"]
        assert wiki_page["app_id"] == app_id
        assert wiki_page["category"] == "postmortem"
        assert promoted["promoted_wiki_id"] == wiki_page["id"]

        # 5. Full-text search Wiki via ?q= hits the promoted postmortem page
        search_resp = client.get(
            f"/api/v1/wiki?app_id={app_id}&q=postmortem_marker_{suffix}",
            headers=ops_headers,
        )
        assert search_resp.status_code == 200, search_resp.text
        search_items = search_resp.json()["items"]
        assert any(p["id"] == wiki_page["id"] for p in search_items)


def test_software_package_dual_mode_and_download_audit(monkeypatch):
    from backend.api import packages as packages_api
    from backend.models.bank_platform import SoftwareDownload

    suffix = uuid.uuid4().hex[:6]
    viewer_username = f"pkg_viewer_{suffix}"
    viewer_user = _create_user(viewer_username, "Pass1234!", role="viewer")

    payload_bytes = (f"bank-baseline-patch-content-{suffix}-" * 16).encode("utf-8")
    expected_sha256 = hashlib.sha256(payload_bytes).hexdigest()

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        viewer_headers = _login(client, viewer_username, "Pass1234!")

        # 1. Admin uploads small file -> streamed SHA256 auto-calculated
        upload_resp = client.post(
            "/api/v1/packages/upload",
            headers=admin_headers,
            data={
                "name": f"TongWeb-Patch-{suffix}",
                "category": "middleware_patch",
                "version": "7.0.4.9",
                "os_arch": "linux-x86_64",
                "is_baseline": "true",
                "release_notes": "东方通安全补丁包",
            },
            files={"file": (f"tongweb-patch-{suffix}.tar.gz", payload_bytes, "application/gzip")},
        )
        assert upload_resp.status_code == 201, upload_resp.text
        uploaded_pkg = upload_resp.json()
        assert uploaded_pkg["storage_mode"] == "upload"
        assert uploaded_pkg["sha256"] == expected_sha256
        assert uploaded_pkg["file_size"] == len(payload_bytes)
        upload_pkg_id = uploaded_pkg["id"]

        # 2. Admin registers multi-GB external NAS URL package
        ext_url = f"nas://nas.bank.local/software/dm8/dm8_2025_{suffix}.iso"
        ext_sha = hashlib.sha256(f"dm8-{suffix}".encode()).hexdigest()
        reg_resp = client.post(
            "/api/v1/packages/register",
            headers=admin_headers,
            json={
                "name": f"DM8-Enterprise-{suffix}",
                "category": "database",
                "version": "8.1.3.140",
                "os_arch": "linux-x86_64",
                "external_url": ext_url,
                "file_size": 4 * 1024 * 1024 * 1024,
                "sha256": ext_sha,
                "is_baseline": True,
                "release_notes": "达梦 DM8 数据库安装介质（NAS 内网大文件）",
            },
        )
        assert reg_resp.status_code == 201, reg_resp.text
        reg_pkg = reg_resp.json()
        assert reg_pkg["storage_mode"] == "external_url"
        assert reg_pkg["external_url"] == ext_url
        reg_pkg_id = reg_pkg["id"]

        # 3. Reject javascript: / file: illegal URLs
        for bad_url in ("javascript:alert(1)", "file:///etc/passwd", "ftp://evil.example/a.bin"):
            bad_resp = client.post(
                "/api/v1/packages/register",
                headers=admin_headers,
                json={
                    "name": f"BadPkg-{suffix}",
                    "category": "dev_tool",
                    "version": "1.0",
                    "external_url": bad_url,
                },
            )
            assert bad_resp.status_code in (400, 422), f"{bad_url} should be rejected, got {bad_resp.status_code}"

        # 4. Reject upload exceeding MAX_PACKAGE_UPLOAD_BYTES with 413 (monkeypatched to 64 bytes)
        monkeypatch.setattr(packages_api, "MAX_PACKAGE_UPLOAD_BYTES", 64)
        oversize_resp = client.post(
            "/api/v1/packages/upload",
            headers=admin_headers,
            data={
                "name": f"OversizePkg-{suffix}",
                "category": "os_patch",
                "version": "1.0",
            },
            files={"file": ("big.bin", b"X" * 128, "application/octet-stream")},
        )
        assert oversize_resp.status_code == 413, oversize_resp.text

        # Non-admin cannot upload or register
        assert (
            client.post(
                "/api/v1/packages/register",
                headers=viewer_headers,
                json={
                    "name": "NoPerm",
                    "category": "dev_tool",
                    "version": "1.0",
                    "external_url": "https://nas.bank.local/tool.zip",
                },
            ).status_code
            == 403
        )

        # 5. Regular viewer downloads BOTH upload & external_url packages -> audited in software_downloads & AuditLog
        dl_upload = client.get(f"/api/v1/packages/{upload_pkg_id}/download", headers=viewer_headers)
        assert dl_upload.status_code == 200, dl_upload.text
        assert dl_upload.content == payload_bytes

        dl_ext = client.get(f"/api/v1/packages/{reg_pkg_id}/download", headers=viewer_headers)
        assert dl_ext.status_code == 200, dl_ext.text
        dl_ext_json = dl_ext.json()
        assert dl_ext_json["download_url"] == ext_url
        assert dl_ext_json["sha256"] == ext_sha

        # Verify software_downloads records for both packages
        db = SessionLocal()
        try:
            dl_rows_upload = (
                db.query(SoftwareDownload)
                .filter(SoftwareDownload.package_id == upload_pkg_id, SoftwareDownload.user_id == viewer_user.id)
                .all()
            )
            dl_rows_ext = (
                db.query(SoftwareDownload)
                .filter(SoftwareDownload.package_id == reg_pkg_id, SoftwareDownload.user_id == viewer_user.id)
                .all()
            )
            assert len(dl_rows_upload) == 1
            assert len(dl_rows_ext) == 1

            audit_count = (
                db.query(AuditLog)
                .filter(AuditLog.username == viewer_username, AuditLog.action == "download_package")
                .count()
            )
            assert audit_count >= 2
        finally:
            db.close()

        # Admin can query download audit endpoint
        audit_resp = client.get(f"/api/v1/packages/{upload_pkg_id}/downloads", headers=admin_headers)
        assert audit_resp.status_code == 200, audit_resp.text
        assert any(item["username"] == viewer_username for item in audit_resp.json())


def test_bank_seed_service_populates_baseline_packages_and_sample_apps_idempotently():
    from backend.models.bank_platform import AppAnnouncement, Application, SoftwarePackage, WikiPage
    from backend.services.bank_seed_service import seed_bank_platform_data

    db = SessionLocal()
    try:
        seed_bank_platform_data(db)
        pkg_count_1 = db.query(SoftwarePackage).filter(SoftwarePackage.is_baseline == True).count()  # noqa: E712
        seed_bank_platform_data(db)
        pkg_count_2 = db.query(SoftwarePackage).filter(SoftwarePackage.is_baseline == True).count()  # noqa: E712

        assert pkg_count_1 >= 15
        assert pkg_count_2 == pkg_count_1

        names = " ".join(p.name for p in db.query(SoftwarePackage).all())
        for expected_kw in ("JDK 8", "JDK 17", "PyCharm", "SQLyog", "Tpdss", "Xshell", "IntelliJ IDEA", "DBeaver", "Nginx", "Tomcat", "Redis", "Kafka", "DM8", "人大金仓", "TongWeb"):
            assert expected_kw in names, f"Missing baseline package keyword: {expected_kw}"

        core_app = db.query(Application).filter(Application.code == "core-ledger").first()
        pay_app = db.query(Application).filter(Application.code == "unified-payment").first()
        assert core_app is not None and pay_app is not None
        assert db.query(WikiPage).filter(WikiPage.app_id == core_app.id).count() >= 2
        assert db.query(AppAnnouncement).filter(AppAnnouncement.app_id == pay_app.id).count() >= 1
    finally:
        db.close()
