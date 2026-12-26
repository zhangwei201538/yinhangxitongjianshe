"""A-74 regression: saving AAM RBAC matrix must batch-prefetch rows without N+1 SELECTs."""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import event

from backend.aam_portal.main import app as aam_app
from backend.core import database as db_mod


def _login_admin(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_save_rbac_matrix_avoids_n_plus_one_selects():
    with TestClient(aam_app) as client:
        headers = _login_admin(client)
        warm = client.get("/api/v1/aam/rbac", headers=headers)
        assert warm.status_code == 200

        items = [
            {
                "role_code": f"role_batch_{idx}",
                "role_name": f"批量角色 {idx}",
                "app_code": "global",
                "permissions": ["read:metrics"],
                "sod_conflicts": [],
                "description": f"batch rule {idx}",
            }
            for idx in range(15)
        ]

        select_statements: list[str] = []

        def _on_before_cursor_execute(_conn, _cursor, statement, _parameters, _context, _executemany):
            normalized = " ".join(str(statement).strip().lower().split())
            if normalized.startswith("select") and "aam_rbac_matrix" in normalized:
                select_statements.append(normalized)

        engine = db_mod.engine
        event.listen(engine, "before_cursor_execute", _on_before_cursor_execute)
        try:
            resp = client.put("/api/v1/aam/rbac", json={"items": items}, headers=headers)
        finally:
            event.remove(engine, "before_cursor_execute", _on_before_cursor_execute)

        assert resp.status_code == 200, resp.text
        saved_codes = {row["role_code"] for row in resp.json()["items"]}
        assert "role_batch_0" in saved_codes
        assert "role_batch_14" in saved_codes
        # Constant SELECT count (ensure_seeded + single batch prefetch + final read), never O(N).
        assert len(select_statements) <= 4, (
            f"N+1 detected: {len(select_statements)} SELECTs on aam_rbac_matrix for 15 items"
        )
