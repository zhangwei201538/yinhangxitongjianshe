import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.main import app
from backend.services.audit_service import record_audit


def _admin(client: TestClient) -> dict:
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_audit_paging_sorting_and_csv_export_ignores_paging():
    marker = f"page-{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        for index in range(30):
            record_audit(
                db,
                username="pagination",
                module="SYSTEM",
                action=f"PAGE_ACTION_{index}",
                target=marker,
                detail=f"pagination marker {marker} #{index}",
            )
    finally:
        db.close()

    with TestClient(app) as client:
        headers = _admin(client)

        page1 = client.get(
            f"/api/v1/audit/logs?keyword={marker}&page=1&page_size=5&sort_by=created_at&sort_order=desc",
            headers=headers,
        )
        assert page1.status_code == 200
        body = page1.json()
        assert body["total"] == 30
        assert body["page"] == 1 and body["page_size"] == 5
        assert len(body["items"]) == 5

        page2 = client.get(
            f"/api/v1/audit/logs?keyword={marker}&page=2&page_size=5&sort_by=created_at&sort_order=desc",
            headers=headers,
        ).json()
        assert len(page2["items"]) == 5
        assert {item["id"] for item in page1.json()["items"]}.isdisjoint({item["id"] for item in page2["items"]})

        # Legacy list shape is preserved when no page parameters are supplied.
        legacy = client.get(f"/api/v1/audit/logs?keyword={marker}", headers=headers)
        assert isinstance(legacy.json(), list)
        assert len(legacy.json()) >= 30

        # CSV export follows filters but is not limited to the requested page.
        csv_response = client.get(f"/api/v1/audit/export?keyword={marker}&page=1&page_size=5", headers=headers)
        assert csv_response.status_code == 200
        lines = [line for line in csv_response.text.splitlines() if line.strip()]
        assert len(lines) == 31  # header + 30 rows


def test_cmdb_paging_and_sorting():
    with TestClient(app) as client:
        headers = _admin(client)
        paged = client.get(
            "/api/v1/cmdb/assets?page=1&page_size=5&sort_by=hostname&sort_order=desc",
            headers=headers,
        ).json()
        assert paged["page"] == 1 and paged["page_size"] == 5
        assert paged["total"] >= 10
        assert len(paged["items"]) == 5
        hostnames = [item["hostname"] for item in paged["items"]]
        assert hostnames == sorted(hostnames, reverse=True)

        # Unknown sort fields fall back safely instead of raising.
        fallback = client.get(
            "/api/v1/cmdb/assets?page=1&page_size=3&sort_by=; DROP TABLE users", headers=headers
        )
        assert fallback.status_code == 200
        assert len(fallback.json()["items"]) == 3

        legacy = client.get("/api/v1/cmdb/assets", headers=headers)
        assert isinstance(legacy.json(), list)
        assert len(legacy.json()) >= 10


def test_alert_events_paging():
    with TestClient(app) as client:
        headers = _admin(client)
        paged = client.get(
            "/api/v1/alerts/events?page=1&page_size=2&sort_by=fired_at&sort_order=desc",
            headers=headers,
        ).json()
        assert paged["total"] >= 3
        assert paged["page_size"] == 2
        assert len(paged["items"]) <= 2
        legacy = client.get("/api/v1/alerts/events", headers=headers)
        assert isinstance(legacy.json(), list)
