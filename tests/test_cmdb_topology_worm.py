"""D-25 regression: CMDB dependency impact graph and tamper-evident compliance bundles."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import uuid
import zipfile
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.infra_ops import DrDrill, InfraCluster
from backend.models.models import User
from backend.models.release_audit import ReleaseAuditRun
from backend.services.audit_service import record_audit, verify_audit_chain


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_cmdb_dependency_graph_returns_transitive_upstream_apps_and_highest_tier():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        admin = _login(client)
        core_code, gateway_code = f"top-core-{suffix}", f"top-gateway-{suffix}"
        core = client.post(
            "/api/v1/apps", headers=admin, json={"code": core_code, "name": f"核心支付{suffix}", "tier": "A"}
        )
        gateway = client.post(
            "/api/v1/apps", headers=admin, json={"code": gateway_code, "name": f"渠道网关{suffix}", "tier": "B"}
        )
        assert core.status_code == 201 and gateway.status_code == 201
        core_id, gateway_id = core.json()["id"], gateway.json()["id"]
        hostname = f"cmdb-db-{suffix}"

        edges = [
            {
                "source_type": "application",
                "source_id": core_id,
                "source_name": core_code,
                "target_type": "host",
                "target_id": hostname,
                "target_name": hostname,
                "relation_type": "runs_on",
                "criticality": "critical",
            },
            {
                "source_type": "application",
                "source_id": gateway_id,
                "source_name": gateway_code,
                "target_type": "application",
                "target_id": core_id,
                "target_name": core_code,
                "relation_type": "calls",
                "criticality": "high",
            },
            {
                "source_type": "application",
                "source_id": core_id,
                "source_name": core_code,
                "target_type": "middleware",
                "target_id": f"redis-{suffix}",
                "target_name": f"redis-{suffix}",
                "relation_type": "uses",
                "criticality": "high",
            },
        ]
        created_ids = []
        for edge in edges:
            resp = client.post("/api/v1/cmdb/dependencies", headers=admin, json=edge)
            assert resp.status_code == 201, resp.text
            created_ids.append(resp.json()["item"]["id"])

        listed = client.get(
            "/api/v1/cmdb/dependencies", headers=admin, params={"target_type": "application", "target_id": core_id}
        )
        assert listed.status_code == 200 and listed.json()["total"] >= 1

        host_impact = client.get(
            "/api/v1/cmdb/impact", headers=admin, params={"node_type": "host", "node_id": hostname}
        )
        assert host_impact.status_code == 200, host_impact.text
        body = host_impact.json()
        affected = {item["code"]: item for item in body["affected_applications"]}
        assert core_code in affected and gateway_code in affected
        assert affected[gateway_code]["classification"] == "important"
        assert body["highest_tier"] == "A" and body["highest_classification"] == "core"
        assert affected[gateway_code]["depth"] == 2
        assert core_code in affected[gateway_code]["path"]

        app_impact = client.get(
            "/api/v1/cmdb/impact", headers=admin, params={"node_type": "application", "node_id": core_code}
        ).json()
        assert {item["code"] for item in app_impact["affected_applications"]} >= {core_code, gateway_code}

        # Viewer can read graph, not mutate it.
        viewer_name = f"worm_viewer_{suffix}"
        with SessionLocal() as seed_db:
            seed_db.add(
                User(
                    username=viewer_name,
                    password_hash=hash_password("WormViewer-123!"),
                    full_name="归档只读审计员",
                    role="viewer",
                    email=f"{viewer_name}@bank.test",
                    is_active=True,
                )
            )
            seed_db.commit()
        with TestClient(app) as viewer_client:
            viewer = _login(viewer_client, viewer_name, "WormViewer-123!")
            assert viewer_client.get("/api/v1/cmdb/dependencies", headers=viewer).status_code == 200
            denied = viewer_client.post("/api/v1/cmdb/dependencies", headers=viewer, json=edges[0])
            assert denied.status_code == 403

        removed = client.delete(f"/api/v1/cmdb/dependencies/{created_ids[1]}", headers=admin)
        assert removed.status_code == 200
        after = client.get(
            "/api/v1/cmdb/impact", headers=admin, params={"node_type": "host", "node_id": hostname}
        ).json()
        assert {item["code"] for item in after["affected_applications"]} == {core_code}


def test_compliance_bundle_export_manifest_signature_chain_and_tamper_detection(tmp_path, monkeypatch):
    from backend.qa_gate.models import TestGateRecord  # noqa: F401 - ensure metadata
    from backend.release_audit.compliance_bundle import (
        export_compliance_bundle,
        verify_compliance_bundle,
        verify_compliance_bundle_bytes,
    )

    monkeypatch.setattr("backend.core.config.settings.COMPLIANCE_ARCHIVE_DIR", tmp_path, raising=False)
    suffix = uuid.uuid4().hex[:6]
    now = utc_now()
    start, end = now - timedelta(hours=1), now + timedelta(hours=1)
    db = SessionLocal()
    try:
        cluster = InfraCluster(code=f"worm-cluster-{suffix}", name=f"归档集群{suffix}")
        db.add(cluster)
        db.flush()
        db.add(
            DrDrill(
                code=f"DR-WORM-{suffix}",
                cluster_id=cluster.id,
                name="核心数据库切换演练",
                mode="switchover",
                status="completed",
                target_rpo_seconds=60,
                target_rto_seconds=300,
                actual_rpo_seconds=12,
                actual_rto_seconds=180,
                created_at=now,
                created_by="admin",
            )
        )
        db.add(
            ReleaseAuditRun(
                service_name=f"pay-{suffix}",
                release_date=now.strftime("%Y-%m-%d"),
                verdict="pass",
                summary="生产发布审核通过",
                diff_json="{}",
                trace_json="[]",
                report_md="# 报告",
                created_by="admin",
                created_at=now,
            )
        )
        db.commit()
    finally:
        db.close()
    with SessionLocal() as audit_db:
        audit_entry = record_audit(
            audit_db,
            username="admin",
            module="COMPLIANCE",
            action="WORM_TEST_EVENT",
            target=f"bundle-{suffix}",
            detail="归档测试审计事件",
        )
    assert audit_entry.id
    with SessionLocal() as chain_db:
        expected_chain = verify_audit_chain(chain_db)

    output = tmp_path / f"compliance-{suffix}.zip"
    manifest = export_compliance_bundle(db=None, start=start, end=end, output_path=output)
    assert output.exists()
    assert manifest["schema_version"] == 1
    assert manifest["range"]["start"] <= manifest["range"]["end"]
    assert manifest["audit_chain"] == expected_chain
    assert any(item["path"] == "data/change_requests.json" for item in manifest["files"])
    paths = {item["path"] for item in manifest["files"]}
    assert {
        "data/release_audit.json",
        "data/audit_logs.json",
        "data/audit_chain_verification.json",
        "data/dr_drills.json",
    } <= paths
    assert not (os.stat(output).st_mode & stat.S_IWUSR), "WORM bundle must be read-only"

    with zipfile.ZipFile(output) as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "manifest.sha256"} <= names
        raw_manifest = zf.read("manifest.json")
        checksum = zf.read("manifest.sha256").decode("ascii").split()[0]
        assert checksum == hashlib.sha256(raw_manifest).hexdigest()
        for entry in manifest["files"]:
            data = zf.read(entry["path"])
            assert hashlib.sha256(data).hexdigest() == entry["sha256"] and len(data) == entry["size"]
        release_records = json.loads(zf.read("data/release_audit.json"))
        assert any(r["service_name"] == f"pay-{suffix}" for r in release_records["runs"])
        audit_payload = json.loads(zf.read("data/audit_logs.json"))
        assert any(row["action"] == "WORM_TEST_EVENT" for row in audit_payload)
        drill_payload = json.loads(zf.read("data/dr_drills.json"))
        assert any(d["code"] == f"DR-WORM-{suffix}" and d["actual_rpo_seconds"] == 12 for d in drill_payload)
        assert json.loads(zf.read("data/audit_chain_verification.json")) == expected_chain

    verified = verify_compliance_bundle(output)
    assert verified["ok"] is True and verified["files_checked"] == len(manifest["files"])
    assert verify_compliance_bundle_bytes(output.read_bytes())["ok"] is True

    # Create a tampered archive: modify audit evidence but retain the original manifest/signature.
    tampered = tmp_path / f"tampered-{suffix}.zip"
    with zipfile.ZipFile(output) as src, zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "data/audit_logs.json":
                data = data.replace("归档测试审计事件".encode(), "已篡改审计事件".encode())
            dst.writestr(name, data)
    result = verify_compliance_bundle(tampered)
    assert result["ok"] is False and "sha256" in result["error"].lower()

    # Modifying manifest without updating its signed digest is also rejected.
    bad_sig = tmp_path / f"bad-signature-{suffix}.zip"
    with zipfile.ZipFile(output) as src, zipfile.ZipFile(bad_sig, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "manifest.sha256":
                data = b"0" * 64 + b"  manifest.json\n"
            dst.writestr(name, data)
    assert verify_compliance_bundle(bad_sig)["ok"] is False


def test_compliance_bundle_admin_api_exports_lists_downloads_and_verifies(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.core.config.settings.COMPLIANCE_ARCHIVE_DIR", tmp_path, raising=False)
    now = utc_now()
    with TestClient(app) as client:
        admin = _login(client)
        exported = client.post(
            "/api/v1/compliance/bundles",
            headers=admin,
            json={"start": (now - timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=1)).isoformat()},
        )
        assert exported.status_code == 201, exported.text
        item = exported.json()["item"]
        filename = item["filename"]
        archive_path = tmp_path / filename
        with zipfile.ZipFile(archive_path) as bundle:
            manifest_bytes = bundle.read("manifest.json")
        assert item["manifest_sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
        assert item["sha256"] == item["archive_sha256"] == hashlib.sha256(archive_path.read_bytes()).hexdigest()
        listed = client.get("/api/v1/compliance/bundles", headers=admin)
        assert listed.status_code == 200 and any(x["filename"] == filename for x in listed.json()["items"])
        verified = client.post(f"/api/v1/compliance/bundles/{filename}/verify", headers=admin)
        assert verified.status_code == 200 and verified.json()["ok"] is True
        download = client.get(f"/api/v1/compliance/bundles/{filename}/download", headers=admin)
        assert download.status_code == 200 and download.content[:2] == b"PK"
        bad = client.post("/api/v1/compliance/bundles/verify", headers=admin, content=b"not-a-zip")
        assert bad.status_code == 200 and bad.json()["ok"] is False
