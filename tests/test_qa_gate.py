"""D-22 regression: QA admission, offline report parsers, UAT seals and environment locks."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.models import User
from backend.qa_gate.parsers import parse_cyclonedx, parse_sarif, parse_trivy


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _ensure_user(username: str, role: str = "admin") -> None:
    db = SessionLocal()
    try:
        if db.query(User).filter(User.username == username).first() is None:
            db.add(
                User(
                    username=username,
                    password_hash=hash_password("QaPass-123!"),
                    full_name=username,
                    role=role,
                    email=f"{username}@bank.test",
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()


def _create_app(client: TestClient, headers: dict, tier: str = "tier1") -> str:
    code = f"qa-app-{uuid.uuid4().hex[:8]}"
    resp = client.post("/api/v1/apps", headers=headers, json={"code": code, "name": f"QA应用{code}", "tier": tier})
    assert resp.status_code == 201, resp.text
    return code


def _gate_payload(**overrides) -> dict:
    digest = "sha256:" + "a" * 64
    payload = {
        "application": "placeholder",
        "version": "2026.12.1",
        "image_digest": digest,
        "test_plan": "回归 + 性能 + 安全基线",
        "automation_pass_rate": 98.5,
        "coverage": 86.0,
        "sast_status": "passed",
        "sast_summary": {"critical": 0, "high": 0, "medium": 2},
        "sca_status": "passed",
        "sca_summary": {"critical": 0, "high": 0, "medium": 1},
        "image_scan_status": "passed",
        "image_scan_summary": {"critical": 0, "high": 0, "medium": 0},
        "sbom_attachment": "bom.cdx.json",
        "sbom_digest": "sha256:" + hashlib.sha256(b"bom").hexdigest(),
        "signature_status": "signed",
    }
    payload.update(overrides)
    return payload


def _create_signed_uat(
    client: TestClient,
    headers: dict,
    application: str,
    version: str,
    gate_id: int | None = None,
    image_digest: str = "",
):
    if gate_id is not None and not image_digest:
        from backend.qa_gate.models import TestGateRecord

        db = SessionLocal()
        try:
            gate = db.get(TestGateRecord, gate_id)
            image_digest = gate.image_digest if gate is not None else ""
        finally:
            db.close()
    resp = client.post(
        "/api/v1/qa/uat-signoffs",
        headers=headers,
        json={
            "application": application,
            "version": version,
            "test_gate_id": gate_id,
            "image_digest": image_digest,
            "business_owner": "业务验收负责人-零售部",
            "qa_owner": "质量负责人-测试中心",
            "conclusion": "passed",
            "opinion": "业务验收通过，同意进入生产发布评审",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["item"]


def test_offline_parsers_for_sarif_cyclonedx_and_trivy():
    sarif = {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {"driver": {"name": "bank-sast"}},
                "results": [
                    {"ruleId": "R1", "level": "error", "message": {"text": "SQL injection"}},
                    {"ruleId": "R2", "level": "warning", "message": {"text": "weak hash"}},
                    {"ruleId": "R3", "level": "note", "message": {"text": "info"}},
                    {"ruleId": "R4", "level": "error", "properties": {"security-severity": "9.8"}},
                ],
            }
        ],
    }
    s = parse_sarif(json.dumps(sarif))
    assert s["format"] == "sarif"
    assert s["summary"]["total"] == 4
    assert s["summary"]["critical"] == 1
    assert s["summary"]["high"] == 1
    assert s["summary"]["medium"] == 1
    assert s["summary"]["low"] == 1
    assert {item["rule_id"] for item in s["findings"]} >= {"R1", "R2", "R3", "R4"}

    cdx = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": {"name": "core-pay", "version": "1.0"}},
        "components": [
            {"bom-ref": "pkg:pypi/fastapi@0.165.0", "name": "fastapi", "version": "0.165.0", "type": "library"},
            {"bom-ref": "pkg:pypi/cryptography@49.0.0", "name": "cryptography", "version": "49.0.0", "type": "library"},
        ],
        "dependencies": [{"ref": "pkg:pypi/fastapi@0.165.0", "dependsOn": ["pkg:pypi/cryptography@49.0.0"]}],
    }
    c = parse_cyclonedx(json.dumps(cdx))
    assert c["format"] == "cyclonedx"
    assert c["spec_version"] == "1.5"
    assert c["component_count"] == 2
    assert c["dependency_count"] == 1
    assert c["components"][0]["name"] == "fastapi"

    trivy = {
        "SchemaVersion": 2,
        "ArtifactName": "core-pay:1.0",
        "Results": [
            {
                "Target": "core-pay:1.0 (debian)",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "CVE-2026-0001",
                        "PkgName": "openssl",
                        "Severity": "CRITICAL",
                        "FixedVersion": "3.0.9",
                    },
                    {"VulnerabilityID": "CVE-2026-0002", "PkgName": "curl", "Severity": "HIGH"},
                    {"VulnerabilityID": "CVE-2026-0003", "PkgName": "zlib", "Severity": "MEDIUM"},
                ],
            }
        ],
    }
    t = parse_trivy(json.dumps(trivy))
    assert t["format"] == "trivy"
    assert t["summary"] == {"critical": 1, "high": 1, "medium": 1, "low": 0, "unknown": 0, "total": 3}
    assert t["vulnerabilities"][0]["id"] == "CVE-2026-0001"


def test_gate_uat_waiver_and_unconfigured_never_faked():
    _ensure_user("qa_admin_reviewer")
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        application = _create_app(client, admin)
        payload = _gate_payload(application=application)
        gate_resp = client.post("/api/v1/qa/gates", headers=admin, json=payload)
        assert gate_resp.status_code == 201, gate_resp.text
        gate = gate_resp.json()["item"]
        gate_id = gate["id"]

        # Signed UAT is mandatory before the gate can pass.
        no_uat = client.get(
            f"/api/v1/qa/gates/evaluate?application={application}&version={payload['version']}", headers=admin
        )
        assert no_uat.status_code == 200, no_uat.text
        assert no_uat.json()["result"]["status"] == "failed"
        assert no_uat.json()["result"]["checks"]["uat"]["status"] == "failed"

        uat = _create_signed_uat(client, admin, application, payload["version"], gate_id)
        signed = client.get(
            f"/api/v1/qa/gates/evaluate?application={application}&version={payload['version']}", headers=admin
        ).json()["result"]
        assert signed["status"] == "passed", signed
        assert signed["checks"]["uat"]["verified"] is True

        # Tampered UAT evidence is detected and blocks the gate.
        db = SessionLocal()
        try:
            from backend.qa_gate.models import UatSignoff

            row = db.get(UatSignoff, uat["id"])
            original = row.opinion
            row.opinion = "被篡改的意见"
            db.commit()
        finally:
            db.close()
        verify = client.get(f"/api/v1/qa/uat-signoffs/{uat['id']}/verify", headers=admin)
        assert verify.status_code == 200 and verify.json()["valid"] is False
        tampered = client.get(
            f"/api/v1/qa/gates/evaluate?application={application}&version={payload['version']}", headers=admin
        ).json()["result"]
        assert tampered["status"] == "failed"
        db = SessionLocal()
        try:
            row = db.get(UatSignoff, uat["id"])
            row.opinion = original
            db.commit()
        finally:
            db.close()

        # Unconfigured external scanner stays explicit; strict blocks, warn reports a warning.
        unconfigured = _gate_payload(
            application=application, version="2026.12.2", sca_status="unconfigured", sca_summary={}
        )
        resp = client.post("/api/v1/qa/gates", headers=admin, json=unconfigured)
        assert resp.status_code == 201, resp.text
        _create_signed_uat(client, admin, application, "2026.12.2", resp.json()["item"]["id"])
        strict = client.get(
            "/api/v1/qa/gates/evaluate",
            headers=admin,
            params={"application": application, "version": "2026.12.2", "mode": "strict"},
        ).json()["result"]
        assert strict["status"] == "unconfigured"
        assert strict["checks"]["sca"]["status"] == "unconfigured"
        assert strict["allowed"] is False
        warn = client.get(
            "/api/v1/qa/gates/evaluate",
            headers=admin,
            params={"application": application, "version": "2026.12.2", "mode": "warn"},
        ).json()["result"]
        assert warn["status"] == "unconfigured"
        assert warn["allowed"] is True
        assert any("告警" in w for w in warn["warnings"])

        # Critical findings require a separately approved, reasoned waiver.
        critical = _gate_payload(
            application=application,
            version="2026.12.3",
            image_scan_summary={
                "critical": 1,
                "high": 0,
                "medium": 0,
                "vulnerabilities": [{"id": "CVE-2026-0001", "severity": "critical"}],
            },
        )
        crit_gate = client.post("/api/v1/qa/gates", headers=admin, json=critical).json()["item"]
        _create_signed_uat(client, admin, application, "2026.12.3", crit_gate["id"])
        blocked = client.get(
            "/api/v1/qa/gates/evaluate", headers=admin, params={"application": application, "version": "2026.12.3"}
        ).json()["result"]
        assert blocked["status"] == "failed"
        assert blocked["checks"]["critical_vulnerabilities"]["unwaived"] == 1
        waive = client.post(
            f"/api/v1/qa/gates/{crit_gate['id']}/waivers",
            headers=admin,
            json={
                "vulnerability_id": "CVE-2026-0001",
                "reason": "受影响组件仅用于离线管理面，已启用虚拟补丁并登记例外审批",
                "expires_at": (utc_now() + timedelta(days=7)).isoformat(),
            },
        )
        assert waive.status_code == 201, waive.text
        passed = client.get(
            "/api/v1/qa/gates/evaluate", headers=admin, params={"application": application, "version": "2026.12.3"}
        ).json()["result"]
        assert passed["status"] == "passed", passed


def test_test_environment_reservation_prevents_parallel_baseline_conflict():
    env_name = f"SIT-{uuid.uuid4().hex[:5]}"
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        first = client.post(
            "/api/v1/qa/environments/reserve",
            headers=admin,
            json={
                "environment": env_name,
                "application": "core-pay",
                "baseline_version": "v2026.12.1",
                "image_digest": "sha256:" + "b" * 64,
                "purpose": "SIT 回归",
                "ttl_minutes": 30,
            },
        )
        assert first.status_code == 201, first.text
        reservation = first.json()["item"]
        rid = reservation["id"]
        assert reservation["status"] == "active" and reservation["lock_token"]

        conflict = client.post(
            "/api/v1/qa/environments/reserve",
            headers=admin,
            json={
                "environment": env_name,
                "application": "core-pay",
                "baseline_version": "v2026.12.2",
                "ttl_minutes": 30,
            },
        )
        assert conflict.status_code == 409, conflict.text
        same = client.post(
            "/api/v1/qa/environments/reserve",
            headers=admin,
            json={
                "environment": env_name,
                "application": "core-pay",
                "baseline_version": "v2026.12.1",
                "image_digest": "sha256:" + "b" * 64,
                "ttl_minutes": 30,
            },
        )
        assert same.status_code == 200
        assert same.json()["item"]["id"] == rid
        assert same.json()["item"]["lock_token"] == reservation["lock_token"]

        listed = client.get("/api/v1/qa/environments", headers=admin, params={"environment": env_name})
        assert listed.status_code == 200, listed.text
        listed_item = next(item for item in listed.json()["items"] if item["id"] == rid)
        assert "lock_token" not in listed_item

        released = client.post(
            f"/api/v1/qa/environments/{rid}/release", headers=admin, json={"lock_token": reservation["lock_token"]}
        )
        assert released.status_code == 200 and released.json()["item"]["status"] == "released"
        assert "lock_token" not in released.json()["item"]
        next_res = client.post(
            "/api/v1/qa/environments/reserve",
            headers=admin,
            json={
                "environment": env_name,
                "application": "core-pay",
                "baseline_version": "v2026.12.2",
                "ttl_minutes": 30,
            },
        )
        assert next_res.status_code == 201, next_res.text

        db = SessionLocal()
        try:
            from backend.qa_gate.models import TestEnvReservation

            row = db.get(TestEnvReservation, next_res.json()["item"]["id"])
            row.expires_at = utc_now() - timedelta(seconds=1)
            db.commit()
        finally:
            db.close()
        reclaimed = client.post(
            "/api/v1/qa/environments/reserve",
            headers=admin,
            json={
                "environment": env_name,
                "application": "core-pay",
                "baseline_version": "v2026.12.3",
                "ttl_minutes": 30,
            },
        )
        assert reclaimed.status_code == 201, reclaimed.text


def test_production_release_blocks_core_app_until_qa_gate_passes():
    _ensure_user("qa_release_admin")
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        reviewer = _login(client, "qa_release_admin", "QaPass-123!")
        application = _create_app(client, admin, tier="tier1")
        version = "2026.12.9"
        image_digest = "sha256:" + "a" * 64
        date_value = "2031-09-09"
        pipelines = client.get("/api/v1/release-audit/standard-pipelines", headers=admin).json()["items"]
        prod = next(p for p in pipelines if p["pipeline_type"] == "production")
        approval = client.post(
            "/api/v1/release-audit/approvals",
            headers=admin,
            json={
                "application": application,
                "release_date": date_value,
                "title": "投产方案",
                "document_content": "完整方案",
            },
        ).json()["item"]
        reviewed = client.post(
            f"/api/v1/release-audit/approvals/{approval['id']}/review",
            headers=reviewer,
            json={"decision": "approved", "comment": "同意"},
        )
        assert reviewed.status_code == 200, reviewed.text
        body = {
            "application": application,
            "release_date": date_value,
            "version": version,
            "image_digest": image_digest,
            "note": version,
        }
        before = client.post(f"/api/v1/release-audit/standard-pipelines/{prod['id']}/deploy", headers=admin, json=body)
        assert before.status_code == 409, before.text
        assert "质量门禁" in str(before.json()["detail"]) or "QA" in str(before.json()["detail"])

        gate = client.post(
            "/api/v1/qa/gates",
            headers=admin,
            json=_gate_payload(application=application, version=version, image_digest=image_digest),
        )
        assert gate.status_code == 201, gate.text
        _create_signed_uat(client, admin, application, version, gate.json()["item"]["id"])
        after = client.post(f"/api/v1/release-audit/standard-pipelines/{prod['id']}/deploy", headers=admin, json=body)
        assert after.status_code == 200, after.text
        assert after.json()["run"]["status"] in {"running", "success"}
