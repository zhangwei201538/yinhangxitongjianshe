"""D-17: confirmed CMDB host-key changes are mirrored to the matching InfraHost ledger."""
from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.infra_ops.main import app as infra_app
from backend.models.infra_ops import InfraCluster, InfraHost

FP1 = "SHA256:" + "A" * 43
FP2 = "SHA256:" + "B" * 43
FP3 = "SHA256:" + "C" * 43


def _login(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_infra_host(hostname: str) -> tuple[int, int]:
    db = SessionLocal()
    try:
        cluster = InfraCluster(code=f"SYNC-{uuid.uuid4().hex[:8]}", name="ledger sync")
        db.add(cluster)
        db.flush()
        host = InfraHost(
            cluster_id=cluster.id,
            hostname=hostname,
            ip="10.55.0.10",
            fingerprint="legacy-unconfirmed",
            key_state="trusted",
            tofu_policy="reject",
        )
        db.add(host)
        db.commit()
        return int(cluster.id), int(host.id)
    finally:
        db.close()


def _cleanup(host_id: int, cluster_id: int) -> None:
    db = SessionLocal()
    try:
        host = db.get(InfraHost, host_id)
        if host is not None:
            db.delete(host)
            db.flush()
        cluster = db.get(InfraCluster, cluster_id)
        if cluster is not None:
            db.delete(cluster)
        db.commit()
    finally:
        db.close()


def _host_row(host_id: int) -> tuple[str, str]:
    db = SessionLocal()
    try:
        host = db.get(InfraHost, host_id)
        assert host is not None
        return host.fingerprint or "", host.key_state or ""
    finally:
        db.close()


def test_confirm_change_and_delete_asset_sync_infra_host_fingerprint_and_state():
    suffix = uuid.uuid4().hex[:8]
    hostname = f"ledger-sync-{suffix}"
    cluster_id, host_id = _create_infra_host(hostname)
    with TestClient(infra_app) as client:
        headers = _login(client)
        asset_id = None
        try:
            created = client.post(
                "/api/v1/cmdb/assets",
                headers=headers,
                json={
                    "hostname": hostname,
                    "ip": "10.55.0.10",
                    "auth_type": "password",
                    "ssh_password": "s3cret-for-test",
                    "ssh_host_key_fingerprint": FP1,
                },
            )
            assert created.status_code == 200, created.text
            asset_id = created.json()["id"]
            assert _host_row(host_id) == (FP1, "trusted")

            # Change through the generic update endpoint with explicit confirmation.
            changed = client.put(
                f"/api/v1/cmdb/assets/{asset_id}",
                headers=headers,
                json={"ssh_host_key_fingerprint": FP2, "confirm_host_key_change": True},
            )
            assert changed.status_code == 200, changed.text
            assert _host_row(host_id) == (FP2, "trusted")

            # Re-running confirmation with the same fingerprint must also repair ledger drift.
            db = SessionLocal()
            try:
                row = db.get(InfraHost, host_id)
                row.fingerprint = "drifted"
                row.key_state = "pending"
                db.commit()
            finally:
                db.close()
            confirmed = client.post(
                f"/api/v1/cmdb/assets/{asset_id}/host-key/confirm",
                headers=headers,
                json={"fingerprint": FP2},
            )
            assert confirmed.status_code == 200, confirmed.text
            assert _host_row(host_id) == (FP2, "trusted")

            # Admin confirms a new rotated fingerprint.
            rotated = client.post(
                f"/api/v1/cmdb/assets/{asset_id}/host-key/confirm",
                headers=headers,
                json={"fingerprint": FP3, "confirm_change": True},
            )
            assert rotated.status_code == 200, rotated.text
            assert _host_row(host_id) == (FP3, "trusted")

            # Deleting the source asset clears the mirror and forces re-confirmation.
            deleted = client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers)
            assert deleted.status_code == 200, deleted.text
            asset_id = None
            assert _host_row(host_id) == ("", "pending")
        finally:
            if asset_id is not None:
                client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers)
            _cleanup(host_id, cluster_id)


def test_confirmed_asset_without_matching_infra_host_is_a_noop_elsewhere():
    suffix = uuid.uuid4().hex[:8]
    other_hostname = f"unrelated-ledger-{suffix}"
    cluster_id, host_id = _create_infra_host(other_hostname)
    with TestClient(infra_app) as client:
        headers = _login(client)
        asset_id = None
        try:
            created = client.post(
                "/api/v1/cmdb/assets",
                headers=headers,
                json={
                    "hostname": f"asset-only-{suffix}",
                    "ip": "10.55.0.11",
                    "auth_type": "simulated",
                    "ssh_host_key_fingerprint": FP1,
                },
            )
            assert created.status_code == 200, created.text
            asset_id = created.json()["id"]
            assert _host_row(host_id) == ("legacy-unconfirmed", "trusted")
        finally:
            if asset_id is not None:
                client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers)
            _cleanup(host_id, cluster_id)
