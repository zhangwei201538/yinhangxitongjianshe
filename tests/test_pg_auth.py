"""D-5: PostgreSQL path (CI only; skipped without OPS_TEST_DATABASE_URL)."""

import os
import time
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(
    not os.getenv("OPS_TEST_DATABASE_URL"), reason="OPS_TEST_DATABASE_URL 未设置（PostgreSQL CI job）"
)


def test_postgres_login_refresh_logout_ws_ticket_aam_binding_and_audit():
    from backend.aam_portal.models import AamSession
    from backend.core.database import SessionLocal
    from backend.core.time_utils import utc_now
    from backend.core.token_service import AAMSessionEndedError, consume_refresh_token, create_refresh_token
    from backend.main import app
    from backend.models.models import User

    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
        assert client.post("/api/v1/auth/refresh").status_code == 200
        ws_ticket = client.post("/api/v1/auth/ws-ticket", headers=headers, json={"purpose": "logs"})
        assert ws_ticket.status_code == 200 and ws_ticket.json().get("ticket")
        audit = client.get("/api/v1/audit/verify", headers=headers)
        assert audit.status_code == 200 and audit.json()["ok"] is True
        assert audit.json()["checked"] >= 1
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.username == "admin").first()
            sid = "pg-bind-" + uuid.uuid4().hex[:10]
            row = AamSession(
                session_id=sid,
                subject="pg-sub",
                username="admin",
                display_name="Admin",
                role="admin",
                client_id="bank-infra-ops",
                ip_address="127.0.0.1",
                user_agent="pytest",
                mfa_verified=True,
                status="active",
                created_at=utc_now(),
                expires_at=utc_now() + timedelta(minutes=30),
            )
            db.add(row)
            db.commit()
            raw, _ = create_refresh_token(user, "pg-local-" + sid, aam_sid=sid, aam_sid_exp=int(time.time()) + 300)
            assert consume_refresh_token(raw, db)[0].username == "admin"
            raw2, _ = create_refresh_token(user, "pg-local2-" + sid, aam_sid=sid)
            row.status = "revoked"
            db.commit()
            with pytest.raises(AAMSessionEndedError):
                consume_refresh_token(raw2, db)
            db.delete(row)
            db.commit()
        finally:
            db.close()
        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
