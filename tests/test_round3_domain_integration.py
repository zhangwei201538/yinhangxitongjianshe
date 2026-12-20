"""Round-3 integration checks: domain routers mounted on the main app and compliance exports."""
from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import MajorIncidentReport
from backend.main import app
from backend.models.models import AuditLog


def _admin(client: TestClient) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_main_app_mounts_round3_domain_endpoints():
    with TestClient(app) as client:
        headers = _admin(client)
        for path in (
            "/api/v1/finops/capacity/forecast",
            "/api/v1/finops/zombie-assets",
            "/api/v1/finops/cost-allocation",
            "/api/v1/portal/status-page",
            "/api/v1/portal/maintenance-windows",
            "/api/v1/portal/service-requests",
            "/api/v1/dr-bcm/targets",
            "/api/v1/dr-bcm/runbooks",
            "/api/v1/dr-bcm/executions",
            "/api/v1/obs-collab/handovers",
            "/api/v1/cmdb/discovery/providers",
        ):
            response = client.get(path, headers=headers)
            assert response.status_code == 200, (path, response.text)
        paths = app.openapi()["paths"]
        assert "/api/v1/obs-collab/incidents/{incident_id}/aiops-context" in paths
        assert "/api/v1/compliance/major-incidents/{incident_id}/regulatory-report" in paths


def test_regulatory_report_compliance_api_exports_json_and_markdown_with_audit():
    now = utc_now()
    incident_no = f"MIR-D37-{uuid.uuid4().hex[:8].upper()}"
    db = SessionLocal()
    try:
        row = MajorIncidentReport(
            incident_no=incident_no,
            title="核心支付网关间歇性超时",
            severity="P1",
            application="core-pay",
            summary="支付网关连接池耗尽导致部分交易超时",
            impact_scope="零售支付渠道",
            status="investigating",
            detected_at=now - timedelta(minutes=10),
            created_by="admin",
            created_at=now - timedelta(minutes=12),
            updated_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        incident_id = row.id
    finally:
        db.close()
    with TestClient(app) as client:
        headers = _admin(client)
        url = f"/api/v1/compliance/major-incidents/{incident_id}/regulatory-report"
        as_json = client.get(url, headers=headers, params={"format": "json"})
        assert as_json.status_code == 200, as_json.text
        body = as_json.json()
        assert body["incident"]["incident_no"] == incident_no
        assert body["item"]["incident"]["incident_no"] == incident_no
        assert body["missing_fields"] and "occurred_at" in body["missing_fields"]
        assert len(body["mlps_evidence_checklist"]) >= 10
        assert body["self_assessment"]["conclusion"] == "pending"

        as_md = client.get(url, headers=headers, params={"format": "markdown"})
        assert as_md.status_code == 200, as_md.text
        assert as_md.headers["content-type"].startswith("text/markdown")
        assert incident_no in as_md.text and "等保" in as_md.text

        enriched = client.post(
            url,
            headers=headers,
            json={
                "format": "both",
                "evidence": {
                    "occurred_at": (now - timedelta(minutes=25)).isoformat(),
                    "submission_target": "国家金融监督管理总局",
                    "receipt_no": "REG-RECEIPT-D37",
                },
            },
        )
        assert enriched.status_code == 200, enriched.text
        assert enriched.json()["self_assessment"]["conclusion"] == "pending"
        assert client.get(url, headers={"Authorization": "Bearer invalid"}).status_code == 401
        missing = client.get(
            "/api/v1/compliance/major-incidents/99999999/regulatory-report",
            headers=headers,
        )
        assert missing.status_code == 404
    db = SessionLocal()
    try:
        audits = (
            db.query(AuditLog)
            .filter(AuditLog.action == "COMPLIANCE_REGULATORY_REPORT_EXPORT", AuditLog.target == incident_no)
            .count()
        )
        assert audits >= 3
    finally:
        db.close()


def test_compliance_bundle_includes_dr_bcm_evidence_and_sidecar(tmp_path, monkeypatch):
    from backend.release_audit.compliance_bundle import bundle_sidecar_path

    monkeypatch.setattr(settings, "COMPLIANCE_ARCHIVE_DIR", tmp_path, raising=False)
    now = utc_now()
    with TestClient(app) as client:
        headers = _admin(client)
        exported = client.post(
            "/api/v1/compliance/bundles",
            headers=headers,
            json={"start": (now - timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=1)).isoformat()},
        )
        assert exported.status_code == 201, exported.text
        item = exported.json()["item"]
        assert any(entry["path"] == "data/dr_bcm_drills.json" for entry in item["files"])
        assert bundle_sidecar_path(tmp_path / item["filename"]).is_file()
