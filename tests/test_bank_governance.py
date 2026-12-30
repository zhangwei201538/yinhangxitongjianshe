"""Python-only bank governance control-domain tests."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.bank_governance.router import router
from backend.core.database import SessionLocal, get_db
from backend.core.security import get_current_user, require_admin, require_auditor, require_operator
from backend.models.models import User


def test_bank_governance_domains_enforce_maker_checker_and_state_transitions():
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    db = SessionLocal()
    maker = User(username="bank_maker", role="operator")
    reviewer = User(username="bank_reviewer", role="auditor")
    admin = User(username="bank_admin", role="admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: maker
    app.dependency_overrides[require_operator] = lambda: maker
    app.dependency_overrides[require_auditor] = lambda: reviewer
    app.dependency_overrides[require_admin] = lambda: admin

    try:
        with TestClient(app) as client:
            asset = client.post(
                "/api/v1/bank/data-assets",
                json={
                    "asset_code": "CBS.CUSTOMER.MASKED",
                    "name": "客户脱敏数据集",
                    "owner_unit": "数据管理部",
                    "classification": "restricted",
                    "pii_category": "customer_identity",
                    "retention_days": 2555,
                },
            )
            assert asset.status_code == 201, asset.text
            asset_id = asset.json()["id"]

            access = client.post(
                "/api/v1/bank/data-access-requests",
                json={"asset_id": asset_id, "purpose": "监管报表核对和审计取证", "access_level": "masked_read"},
            )
            assert access.status_code == 201, access.text
            request_id = access.json()["id"]

            approved = client.post(
                f"/api/v1/bank/data-access-requests/{request_id}/approve",
                json={"comment": "已核验用途和最小权限"},
            )
            assert approved.status_code == 200, approved.text
            assert approved.json()["status"] == "approved"

            # The requester cannot approve a request they created.
            app.dependency_overrides[require_admin] = lambda: maker
            second = client.post(
                "/api/v1/bank/data-access-requests",
                json={"asset_id": asset_id, "purpose": "二次核对测试用途并验证双人审批", "access_level": "read"},
            )
            blocked = client.post(
                f"/api/v1/bank/data-access-requests/{second.json()['id']}/approve",
                json={"comment": "自批测试"},
            )
            assert blocked.status_code == 409
            app.dependency_overrides[require_admin] = lambda: admin

            incident = client.post(
                "/api/v1/bank/security-incidents",
                json={
                    "title": "供应商接口异常",
                    "severity": "P2",
                    "category": "third_party",
                    "description": "外部供应商接口连续超时，影响只读查询",
                },
            )
            assert incident.status_code == 201, incident.text
            incident_id = incident.json()["id"]
            assert (
                client.post(
                    f"/api/v1/bank/security-incidents/{incident_id}/transition",
                    json={"status": "triaged", "note": "完成初步分级"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/v1/bank/security-incidents/{incident_id}/transition",
                    json={"status": "contained", "note": "切换备用供应商"},
                ).status_code
                == 200
            )
            resolved = client.post(
                f"/api/v1/bank/security-incidents/{incident_id}/transition",
                json={"status": "resolved", "note": "服务恢复", "root_cause": "上游证书过期"},
            )
            assert resolved.status_code == 200, resolved.text
            url = f"/api/v1/bank/security-incidents/{incident_id}/transition"
            assert client.post(url, json={"status": "closed", "note": "已复核"}).status_code == 200
            reopened = client.post(url, json={"status": "reopened", "note": "异常复现"}).json()
            assert reopened["resolved_at"] is None and reopened["contained_at"] is None
            assert reopened["root_cause"] is None

            vendor = client.post(
                "/api/v1/bank/vendors",
                json={
                    "vendor_code": "VENDOR.CORE.001",
                    "name": "核心外包服务商",
                    "service": "应用托管与灾备支持",
                    "criticality": "critical",
                    "data_access": "confidential",
                    "owner": "科技管理部",
                },
            )
            assert vendor.status_code == 201, vendor.text
            assessed = client.post(
                f"/api/v1/bank/vendors/{vendor.json()['id']}/assess",
                json={"inherent_score": 80, "control_effectiveness": 50, "findings": "需要补充异地演练证据"},
            )
            assert assessed.status_code == 200, assessed.text
            assert assessed.json()["status"] == "mitigation_required"

            report = client.post(
                "/api/v1/bank/regulatory-reports",
                json={
                    "report_code": "RPT.OPS.2026Q4",
                    "report_type": "科技风险运营报告",
                    "period_start": datetime(2026, 10, 1, tzinfo=UTC).isoformat(),
                    "period_end": datetime(2026, 12, 31, tzinfo=UTC).isoformat(),
                    "owner": "bank_maker",
                },
            )
            assert report.status_code == 201, report.text
            submitted = client.post(
                f"/api/v1/bank/regulatory-reports/{report.json()['id']}/submit",
                json={"evidence_hash": "a" * 64, "note": "已完成双人复核和证据归档"},
            )
            assert submitted.status_code == 200, submitted.text
            assert submitted.json()["status"] == "submitted"
            assert len(submitted.json()["attestation_digest"]) == 64
            duplicate_period = client.post(
                "/api/v1/bank/regulatory-reports",
                json={
                    "report_code": "RPT.OPS.2026Q4.DUP",
                    "report_type": "科技风险运营报告",
                    "period_start": datetime(2026, 10, 1, tzinfo=UTC).isoformat(),
                    "period_end": datetime(2026, 12, 31, tzinfo=UTC).isoformat(),
                    "owner": "bank_maker",
                },
            )
            assert duplicate_period.status_code == 409, duplicate_period.text
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_real_roles_expiry_and_report_owner(isolated_api_factory, monkeypatch):
    from datetime import timedelta

    from backend.core.security import issue_user_token

    app, factory = isolated_api_factory(router)
    headers = {}
    with factory() as db:
        for role in ("admin", "operator", "auditor", "sys_admin"):
            u = User(username=role, role=role, password_hash="unused")
            db.add(u)
            db.flush()
            headers[role] = {"Authorization": "Bearer " + issue_user_token(u, "bank-test-" + role)}
        db.commit()

    now = datetime(2026, 12, 1)
    monkeypatch.setattr("backend.bank_governance.router.utc_now", lambda: now)
    with TestClient(app, base_url="http://testserver/api/v1/bank/") as c:
        c.headers.update(headers["admin"])
        a = c.post("data-assets", json=dict(asset_code="OPS.ABC", name="测试资产", owner_unit="运营中心"))
        assert a.status_code == 201, a.text
        data = dict(
            asset_id=a.json()["id"], purpose="测试过期自动失效与审批权限", expires_at="2026-12-01T09:00:00+08:00"
        )
        assert c.post("data-access-requests", json={**data, "expires_at": now.isoformat()}).status_code == 422
        for _ in range(2):
            assert c.post("data-access-requests", json=data).status_code == 201
        path = "data-access-requests/1/approve"
        decision = dict(comment="已核对")
        assert c.post(path, json=decision).status_code == 409
        for role in ("auditor", "operator"):
            assert c.post(path, headers=headers[role], json=decision).status_code == 403
        c.headers.update(headers["sys_admin"])
        assert c.post(path, json={**decision, "expires_at": "2027-01-01T00:00:00Z"}).status_code == 422
        assert c.post(path, json=decision).json()["expires_at"] == "2026-12-01T01:00:00Z"
        now += timedelta(hours=1)
        assert c.get("summary").json()["pending_access_requests"] == 0
        assert [item["status"] for item in c.get("data-access-requests").json()["items"]] == ["expired", "expired"]
        assert c.post("data-access-requests/2/approve", json=decision).status_code == 409
        report = dict(
            report_code="RPT.DEC",
            report_type="科技风险",
            period_start="2026-12-01T08:00:00+08:00",
            period_end="2026-12-02T00:00:00",
            owner="operator",
        )
        assert c.post("regulatory-reports", json=report).status_code == 403
        report["owner"] = "sys_admin"
        assert c.post("regulatory-reports", json=report).status_code == 201
        evidence = dict(evidence_hash="a" * 64, note="复核证据")
        assert c.post("regulatory-reports/1/submit", json=evidence).status_code == 409
        assert c.post("regulatory-reports/1/submit", headers=headers["admin"], json=evidence).status_code == 200
