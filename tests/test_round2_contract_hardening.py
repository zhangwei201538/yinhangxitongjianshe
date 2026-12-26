"""D-30: ITSM/QA request contracts reject unknown fields and canonicalize UAT conclusions."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.itsm_hub.router import (
    ActionCloseIn,
    ChangeCreate,
    ChangeUpdate,
    DecisionIn,
    IncidentCreate,
    IncidentUpdate,
    PvtIn,
    RollbackIn,
)
from backend.itsm_hub.router import authoritative_write_router as itsm_write_router
from backend.itsm_hub.router import (
    router as itsm_router,
)
from backend.models.models import User
from backend.qa_gate.gate import compute_uat_signature, verify_uat_signature
from backend.qa_gate.router import (
    GateCreate,
    ReleaseIn,
    ReserveIn,
    UatCreate,
    WaiverCreate,
)
from backend.qa_gate.router import (
    router as qa_router,
)


@pytest.mark.parametrize(
    "model",
    [
        ChangeCreate,
        ChangeUpdate,
        DecisionIn,
        PvtIn,
        RollbackIn,
        IncidentCreate,
        IncidentUpdate,
        ActionCloseIn,
        GateCreate,
        WaiverCreate,
        UatCreate,
        ReserveIn,
        ReleaseIn,
    ],
)
def test_all_itsm_and_qa_request_models_forbid_extra_fields(model):
    assert model.model_config.get("extra") == "forbid"


def _isolated_client(isolated_api_factory) -> TestClient:
    app_obj, session_local = isolated_api_factory(itsm_router, itsm_write_router, qa_router)
    db = session_local()
    try:
        db.add(
            User(
                username="admin",
                password_hash=hash_password("Hardening-123!"),
                role="admin",
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()
    client = TestClient(app_obj)
    login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Hardening-123!"})
    assert login.status_code == 200, login.text
    client.headers.update({"Authorization": f"Bearer {login.json()['access_token']}"})
    return client


def test_itsm_change_rejects_legacy_frontend_field_names(isolated_api_factory):
    with _isolated_client(isolated_api_factory) as client:
        response = client.post(
            "/api/v1/itsm/changes",
            json={"title": "核心变更", "cr_number": "CR-1", "app_code": "CBS", "change_level": "major"},
        )
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        assert isinstance(detail, list)
        assert {"cr_number", "app_code", "change_level"} <= {
            str(entry.get("loc", [])[-1]) for entry in detail if entry.get("type") == "extra_forbidden"
        }


@pytest.mark.parametrize("conclusion", ["passed", "APPROVED", " Pass ", "accepted"])
def test_uat_accept_conclusions_are_normalized_to_passed(isolated_api_factory, conclusion):
    with _isolated_client(isolated_api_factory) as client:
        response = client.post(
            "/api/v1/qa/uat-signoffs",
            json={
                "application": "core-pay",
                "version": "2026.12.19",
                "business_owner": "业务负责人",
                "qa_owner": "测试负责人",
                "conclusion": conclusion,
                "opinion": "同意发布",
            },
        )
        assert response.status_code == 201, response.text
        item = response.json()["item"]
        assert item["conclusion"] == "passed"
        verify = client.get(f"/api/v1/qa/uat-signoffs/{item['id']}/verify")
        assert verify.status_code == 200 and verify.json()["valid"] is True


@pytest.mark.parametrize("conclusion", ["failed", "REJECTED", " fail ", "declined"])
def test_uat_decline_conclusions_are_normalized_to_rejected(isolated_api_factory, conclusion):
    with _isolated_client(isolated_api_factory) as client:
        response = client.post(
            "/api/v1/qa/uat-signoffs",
            json={
                "application": "core-pay",
                "version": "2026.12.19",
                "business_owner": "业务负责人",
                "qa_owner": "测试负责人",
                "conclusion": conclusion,
                "opinion": "退回整改",
            },
        )
        assert response.status_code == 201, response.text
        assert response.json()["item"]["conclusion"] == "rejected"


def test_uat_rejects_unknown_fields_and_invalid_conclusion(isolated_api_factory):
    with _isolated_client(isolated_api_factory) as client:
        base = {
            "application": "core-pay",
            "version": "2026.12.19",
            "business_owner": "业务负责人",
            "qa_owner": "测试负责人",
            "conclusion": "passed",
            "opinion": "同意发布",
        }
        unknown = client.post("/api/v1/qa/uat-signoffs", json={**base, "unexpected": True})
        assert unknown.status_code == 422, unknown.text
        assert any(entry.get("type") == "extra_forbidden" for entry in unknown.json()["detail"])
        invalid = client.post("/api/v1/qa/uat-signoffs", json={**base, "conclusion": "looks-good"})
        assert invalid.status_code == 422, invalid.text
        assert any(
            entry.get("loc", [])[-1:] == ["conclusion"] for entry in invalid.json()["detail"]
        )


@pytest.mark.parametrize("conclusion", ["passed", "approved"])
def test_uat_signature_verifies_new_and_historical_pass_conclusions(conclusion):
    now = utc_now()
    row = SimpleNamespace(
        application="core-pay",
        version="2026.12.19",
        image_digest="sha256:" + "a" * 64,
        test_gate_id=None,
        business_owner="业务负责人",
        qa_owner="测试负责人",
        conclusion=conclusion,
        opinion="同意发布",
        signed_at=now,
        created_by="admin",
        signature_hash="",
    )
    row.signature_hash = compute_uat_signature(row)
    assert verify_uat_signature(row) is True


def test_uat_create_model_normalizes_and_rejects_direct_input():
    parsed = UatCreate(
        application="core-pay",
        version="1.0",
        business_owner="业务",
        qa_owner="测试",
        conclusion="  APPROVED ",
    )
    assert parsed.conclusion == "passed"
    rejected = UatCreate(
        application="core-pay",
        version="1.0",
        business_owner="业务",
        qa_owner="测试",
        conclusion="DECLINED",
    )
    assert rejected.conclusion == "rejected"
    with pytest.raises(ValueError):
        UatCreate(
            application="core-pay",
            version="1.0",
            business_owner="业务",
            qa_owner="测试",
            conclusion="maybe",
        )


def test_environment_reservation_token_only_returned_on_reserve(isolated_api_factory):
    with _isolated_client(isolated_api_factory) as client:
        env_name = "SIT-HARDEN"
        payload = {
            "environment": env_name,
            "application": "core-pay",
            "baseline_version": "v1",
            "image_digest": "sha256:" + "c" * 64,
            "purpose": "合同加固回归",
            "ttl_minutes": 20,
        }
        created = client.post("/api/v1/qa/environments/reserve", json=payload)
        assert created.status_code == 201, created.text
        token = created.json()["item"]["lock_token"]
        assert token
        reused = client.post("/api/v1/qa/environments/reserve", json=payload)
        assert reused.status_code == 200 and reused.json()["item"]["lock_token"] == token
        listed = client.get("/api/v1/qa/environments", params={"environment": env_name})
        assert listed.status_code == 200
        assert listed.json()["items"] and all("lock_token" not in item for item in listed.json()["items"])
        released = client.post(
            f"/api/v1/qa/environments/{created.json()['item']['id']}/release",
            json={"lock_token": token},
        )
        assert released.status_code == 200 and "lock_token" not in released.json()["item"]
