"""D-36: service portal status/maintenance/catalog and on-call shift handover regression tests."""

from __future__ import annotations

import json
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.api.cmdb import router as cmdb_router
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import ChangeRequest
from backend.models.bank_platform import Application, AppServer
from backend.models.models import AlertEvent, ServerAsset, User
from backend.models.obs_collab import ObsIncident
from backend.obs_collab.handover import ShiftHandover
from backend.obs_collab.handover import router as handover_router
from backend.service_portal.models import ServiceCatalogAuditEvent
from backend.service_portal.router import router as portal_router
from backend.services.audit_service import verify_audit_chain

PASSWORD = "Portal-Round3-123!"


def _iso(value):
    return value.isoformat() + "Z"


def _seed_users(session_local) -> dict[str, int]:
    ids: dict[str, int] = {}
    db = session_local()
    try:
        for username, role in (
            ("admin", "admin"),
            ("operator1", "operator"),
            ("operator2", "operator"),
            ("viewer", "viewer"),
        ):
            row = User(
                username=username,
                password_hash=hash_password(PASSWORD),
                full_name=username,
                role=role,
                is_active=True,
            )
            db.add(row)
            db.flush()
            ids[username] = int(row.id)
        db.commit()
    finally:
        db.close()
    return ids


def _login(app_obj, username: str) -> TestClient:
    client = TestClient(app_obj)
    response = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    client.headers.update({"Authorization": f"Bearer {token}"})
    return client


def _portal_app(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(portal_router, handover_router, cmdb_router)
    ids = _seed_users(session_local)
    return app_obj, session_local, ids


def _seed_application_and_asset(session_local, *, code: str, name: str, department: str, tier: str):
    db = session_local()
    try:
        now = utc_now()
        app_row = Application(
            code=code,
            name=name,
            department=department,
            tier=tier,
            owner_username="pay_owner",
            ops_owner_username="ops_core",
            status="active",
            created_at=now,
            updated_at=now,
        )
        db.add(app_row)
        db.flush()
        asset = ServerAsset(
            hostname=f"host-{code}",
            ip="10.20.30.40",
            auth_type="password",
            status="online",
        )
        db.add(asset)
        db.flush()
        db.add(AppServer(app_id=int(app_row.id), server_id=int(asset.id), env="prod", role_label="app"))
        db.commit()
        return int(app_row.id), int(asset.id)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Status page
# ---------------------------------------------------------------------------


def test_status_page_empty_install_is_honest_zero_and_null(isolated_api_factory):
    app_obj, session_local, _ids = _portal_app(isolated_api_factory)
    with _login(app_obj, "viewer") as client:
        response = client.get("/api/v1/portal/status-page")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["overall_health"] == "unknown"
        assert body["product_lines"] == []
        assert body["active_incidents"] == []
        assert body["summary"]["applications_total"] == 0
        assert body["summary"]["active_p1_p2_incidents"] == 0
        assert body["summary"]["green_groups"] == 0
        assert body["sla"]["status"] == "unconfigured"
        assert body["sla"]["actual_sla_pct"] is None
        assert body["sla"]["attainment_rate_pct"] is None
        assert body["sla"]["data_available"] is False
    without_token = TestClient(app_obj)
    assert without_token.get("/api/v1/portal/status-page").status_code == 401
    with session_local() as db:
        assert verify_audit_chain(db)["ok"] is True


def test_status_page_aggregates_lines_tiers_health_incidents_and_unconfigured_sla(isolated_api_factory):
    app_obj, session_local, _ids = _portal_app(isolated_api_factory)
    core_id, core_asset = _seed_application_and_asset(
        session_local, code="CORE-A", name="核心支付", department="零售金融", tier="A"
    )
    _, warn_asset = _seed_application_and_asset(
        session_local, code="GATEWAY-B", name="渠道网关", department="零售金融", tier="tier2"
    )
    _seed_application_and_asset(
        session_local, code="CORP-C", name="公司信贷", department="公司金融", tier="C"
    )
    with session_local() as db:
        db.get(ServerAsset, warn_asset).status = "warning"
        db.add(
            ObsIncident(
                code="INC-P1-036",
                title="核心支付交易超时",
                severity="P1",
                status="investigating",
                systems_json=json.dumps(["CORE-A"], ensure_ascii=False),
                owner="sre",
            )
        )
        db.add(
            ObsIncident(
                code="INC-P2-036",
                title="网关限流",
                severity="P2",
                status="open",
                systems_json=json.dumps(["GATEWAY-B"], ensure_ascii=False),
            )
        )
        db.add(
            ObsIncident(
                code="INC-P3-036",
                title="低优先级观察项",
                severity="P3",
                status="open",
                systems_json=json.dumps(["CORP-C"], ensure_ascii=False),
            )
        )
        db.add(
            ObsIncident(
                code="INC-RESOLVED-036",
                title="已恢复事件",
                severity="P1",
                status="resolved",
                systems_json=json.dumps(["CORP-C"], ensure_ascii=False),
            )
        )
        resolved_at = utc_now()
        db.add(
            AlertEvent(
                rule_name="历史恢复告警",
                hostname="host-CORE-A",
                asset_id=core_asset,
                severity="critical",
                message="历史记录",
                status="resolved",
                resolved_at=resolved_at,
            )
        )
        db.commit()
    with _login(app_obj, "viewer") as client:
        response = client.get("/api/v1/portal/status-page")
        assert response.status_code == 200, response.text
        body = response.json()
    assert body["overall_health"] == "red"
    assert body["summary"]["active_p1_incidents"] == 1
    assert body["summary"]["active_p2_incidents"] == 1
    assert {item["code"] for item in body["active_incidents"]} == {"INC-P1-036", "INC-P2-036"}
    assert body["summary"]["green_groups"] == 1
    assert body["summary"]["yellow_groups"] == 1
    assert body["summary"]["red_groups"] == 1
    lines = {line["product_line"]: line for line in body["product_lines"]}
    retail = lines["零售金融"]
    tiers = {group["tier"]: group for group in retail["tiers"]}
    assert tiers["A"]["health"] == "red"
    assert tiers["A"]["applications"][0]["id"] == core_id
    assert tiers["A"]["applications"][0]["owner_username"] == "pay_owner"
    assert tiers["B"]["health"] == "yellow"
    assert any("warning" in reason["message"] for reason in tiers["B"]["applications"][0]["health_reasons"])
    corp = lines["公司金融"]
    assert corp["tiers"][0]["tier"] == "C"
    assert corp["tiers"][0]["health"] == "green"
    assert corp["tiers"][0]["sla"]["target_sla_pct"] == 99.5
    assert corp["tiers"][0]["sla"]["actual_sla_pct"] is None
    assert corp["tiers"][0]["sla"]["attainment_rate_pct"] is None
    assert body["sla"]["window_days"] == 30
    assert body["sla"]["status"] == "unconfigured"
    assert body["sla"]["actual_sla_pct"] is None
    assert body["window"]["days"] == 30


# ---------------------------------------------------------------------------
# Maintenance windows
# ---------------------------------------------------------------------------


def _maintenance_payload(start, *, channels=None, apps=None, title="核心支付例行维护"):
    return {
        "title": title,
        "description": "计划内停机，完成数据库参数升级",
        "maintenance_type": "planned_downtime",
        "starts_at": _iso(start),
        "ends_at": _iso(start + timedelta(hours=2)),
        "affected_channels": channels or ["手机银行", "网上银行"],
        "affected_applications": apps or ["CORE-A"],
        "impact_level": "high",
        "announcement": "维护期间手机银行转账暂停，请提前安排。",
    }


def test_maintenance_window_crud_validation_conflict_cancel_and_audit(isolated_api_factory):
    app_obj, session_local, _ids = _portal_app(isolated_api_factory)
    now = utc_now()
    with _login(app_obj, "operator1") as operator, _login(app_obj, "viewer") as viewer, _login(
        app_obj, "admin"
    ) as admin:
        payload = _maintenance_payload(now + timedelta(hours=2))
        assert viewer.post("/api/v1/portal/maintenance-windows", json=payload).status_code == 403
        invalid = dict(payload, ends_at=payload["starts_at"])
        assert operator.post("/api/v1/portal/maintenance-windows", json=invalid).status_code == 422
        unknown = dict(payload, unexpected=True)
        assert operator.post("/api/v1/portal/maintenance-windows", json=unknown).status_code == 422
        blank_channel = dict(payload, affected_channels=["  "])
        assert operator.post("/api/v1/portal/maintenance-windows", json=blank_channel).status_code == 422
        created = operator.post("/api/v1/portal/maintenance-windows", json=payload)
        assert created.status_code == 201, created.text
        item = created.json()
        assert item["code"].startswith("MW-")
        assert item["status"] == "scheduled"
        assert item["affected_channels"] == ["手机银行", "网上银行"]
        assert item["announcement"].startswith("维护期间")
        window_id = item["id"]
        conflict = operator.post("/api/v1/portal/maintenance-windows", json=payload)
        assert conflict.status_code == 409, conflict.text
        assert item["code"] in conflict.json()["detail"]
        same_app_other_channel = _maintenance_payload(
            now + timedelta(hours=2, minutes=30), channels=["柜面渠道"], apps=["CORE-A"], title="同应用冲突"
        )
        assert operator.post("/api/v1/portal/maintenance-windows", json=same_app_other_channel).status_code == 409
        other_channel = _maintenance_payload(
            now + timedelta(hours=2), channels=["客服中心"], apps=["OTHER-APP"], title="独立渠道维护"
        )
        assert operator.post("/api/v1/portal/maintenance-windows", json=other_channel).status_code == 201
        listed = viewer.get("/api/v1/portal/maintenance-windows", params={"channel": "手机银行"}).json()
        assert listed["total"] == 1 and listed["items"][0]["id"] == window_id
        calendar = viewer.get(
            "/api/v1/portal/maintenance-windows/calendar",
            params={"from": _iso(now), "to": _iso(now + timedelta(days=2))},
        )
        assert calendar.status_code == 200, calendar.text
        assert len(calendar.json()["days"]) == 3
        assert any(day["windows"] for day in calendar.json()["days"])
        missing = operator.put("/api/v1/portal/maintenance-windows/999999", json={"title": "不存在"})
        assert missing.status_code == 404
        assert viewer.put(f"/api/v1/portal/maintenance-windows/{window_id}", json={"title": "只读"}).status_code == 403
        overlap_update = {"affected_channels": ["客服中心"]}
        assert operator.put(f"/api/v1/portal/maintenance-windows/{window_id}", json=overlap_update).status_code == 409
        updated = operator.put(
            f"/api/v1/portal/maintenance-windows/{window_id}",
            json={"announcement": "更新后的渠道公告", "impact_level": "medium"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["announcement"] == "更新后的渠道公告"
        assert updated.json()["impact_level"] == "medium"
        cancelled = operator.put(f"/api/v1/portal/maintenance-windows/{window_id}", json={"status": "cancelled"})
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["cancelled_by"] == "operator1"
        assert cancelled.json()["cancelled_at"] is not None
        terminal = operator.put(
            f"/api/v1/portal/maintenance-windows/{window_id}", json={"title": "终态修改"}
        )
        assert terminal.status_code == 409
        assert operator.delete(f"/api/v1/portal/maintenance-windows/{window_id}").status_code == 403
        deleted = admin.delete(f"/api/v1/portal/maintenance-windows/{window_id}")
        assert deleted.status_code == 200 and deleted.json()["deleted"] is True
        assert admin.get(f"/api/v1/portal/maintenance-windows/{window_id}").status_code == 404
    with session_local() as db:
        assert verify_audit_chain(db)["ok"] is True


def test_completed_maintenance_window_is_derived_and_immutable(isolated_api_factory):
    app_obj, _session_local, _ids = _portal_app(isolated_api_factory)
    now = utc_now()
    payload = _maintenance_payload(now - timedelta(hours=3), title="上午已完成的维护")
    payload["ends_at"] = _iso(now - timedelta(hours=1))
    with _login(app_obj, "admin") as admin:
        created = admin.post("/api/v1/portal/maintenance-windows", json=payload)
        assert created.status_code == 201, created.text
        assert created.json()["status"] == "completed"
        assert created.json()["lifecycle_status"] == "scheduled"
        assert created.json()["duration_minutes"] == 120
        blocked = admin.put(f"/api/v1/portal/maintenance-windows/{created.json()['id']}", json={"title": "篡改历史"})
        assert blocked.status_code == 409


# ---------------------------------------------------------------------------
# Service catalog
# ---------------------------------------------------------------------------


def test_service_catalog_end_to_end_progress_permissions_and_audit_chain(isolated_api_factory):
    app_obj, session_local, _ids = _portal_app(isolated_api_factory)
    app_id, _ = _seed_application_and_asset(
        session_local, code="PAY-ENV", name="支付环境", department="零售金融", tier="A"
    )
    with _login(app_obj, "operator1") as requester, _login(app_obj, "operator2") as other_operator, _login(
        app_obj, "viewer"
    ) as viewer:
        payload = {
            "request_type": "environment",
            "title": "",
            "reason": "联调新版支付路由，需要独立测试环境",
            "application_id": app_id,
            "environment": "sit-pay-03",
            "priority": "high",
        }
        assert viewer.post("/api/v1/portal/service-requests", json=payload).status_code == 403
        assert requester.post("/api/v1/portal/service-requests", json={**payload, "extra": 1}).status_code == 422
        assert requester.post(
            "/api/v1/portal/service-requests", json={**payload, "environment": " "}
        ).status_code == 422
        created = requester.post("/api/v1/portal/service-requests", json=payload)
        assert created.status_code == 201, created.text
        item = created.json()
        request_id = item["id"]
        assert item["request_no"].startswith("SR-ENV-")
        assert item["title"] == "环境申请 - PAY-ENV"
        assert item["application_code"] == "PAY-ENV"
        assert item["status"] == "pending"
        assert item["requester_username"] == "operator1"
        assert [node["node_key"] for node in item["progress"]] == ["submitted", "triage", "provision", "confirm"]
        assert item["progress"][0]["status"] == "completed"
        assert all(node["status"] == "pending" for node in item["progress"][1:])
        assert item["audit_chain_valid"] is True
        assert item["audit_chain"][0]["action"] == "REQUEST_CREATED"
        triage = item["progress"][1]
        provision = item["progress"][2]
        confirm = item["progress"][3]
        action_url = "/api/v1/portal/service-requests/{}/progress/{}/actions"
        assert viewer.post(action_url.format(request_id, triage["id"]), json={"action": "start"}).status_code == 403
        early = other_operator.post(action_url.format(request_id, triage["id"]), json={"action": "complete"})
        assert early.status_code == 409
        out_of_order = other_operator.post(action_url.format(request_id, provision["id"]), json={"action": "start"})
        assert out_of_order.status_code == 409
        started = other_operator.post(
            action_url.format(request_id, triage["id"]), json={"action": "start", "comment": "开始受理"}
        )
        assert started.status_code == 200, started.text
        assert started.json()["status"] == "in_progress"
        assert started.json()["progress"][1]["status"] == "in_progress"
        assert started.json()["progress"][1]["actor_username"] == "operator2"
        completed_triage = other_operator.post(
            action_url.format(request_id, triage["id"]), json={"action": "complete", "comment": "材料齐全"}
        )
        assert completed_triage.status_code == 200
        assert completed_triage.json()["progress"][1]["status"] == "completed"
        assert completed_triage.json()["status"] == "in_progress"
        assert other_operator.post(
            action_url.format(request_id, provision["id"]), json={"action": "start"}
        ).status_code == 200
        assert other_operator.post(
            action_url.format(request_id, provision["id"]),
            json={"action": "complete", "comment": "环境已交付"},
        ).status_code == 200
        denied_confirm = other_operator.post(action_url.format(request_id, confirm["id"]), json={"action": "start"})
        assert denied_confirm.status_code == 403
        assert requester.post(action_url.format(request_id, confirm["id"]), json={"action": "start"}).status_code == 200
        finished = requester.post(
            action_url.format(request_id, confirm["id"]), json={"action": "complete", "comment": "验收通过"}
        )
        assert finished.status_code == 200, finished.text
        final = finished.json()
        assert final["status"] == "completed"
        assert final["completed_at"] is not None
        assert final["audit_chain_valid"] is True
        assert final["audit_chain_checked"] == final["audit_event_count"] == 7
        assert [event["action"] for event in final["audit_chain"]] == [
            "REQUEST_CREATED",
            "NODE_STARTED",
            "NODE_COMPLETED",
            "NODE_STARTED",
            "NODE_COMPLETED",
            "NODE_STARTED",
            "NODE_COMPLETED",
        ]
        assert final["audit_chain"][1]["actor_username"] == "operator2"
        assert final["audit_chain"][-1]["actor_username"] == "operator1"
        for index, event in enumerate(final["audit_chain"]):
            if index == 0:
                assert event["prev_hash"] == "0" * 64
            else:
                assert event["prev_hash"] == final["audit_chain"][index - 1]["entry_hash"]
        again = requester.post(action_url.format(request_id, confirm["id"]), json={"action": "complete"})
        assert again.status_code == 409
        listed = viewer.get("/api/v1/portal/service-requests", params={"status": "completed"}).json()
        assert listed["total"] == 1 and listed["items"][0]["id"] == request_id
        progress = viewer.get(f"/api/v1/portal/service-requests/{request_id}/progress")
        assert progress.status_code == 200 and progress.json()["request_status"] == "completed"
        assert len(progress.json()["progress"]) == 4
        detail = viewer.get(f"/api/v1/portal/service-requests/{request_id}")
        assert detail.status_code == 200 and detail.json()["audit_chain_valid"] is True
        chain = viewer.get(f"/api/v1/portal/service-requests/{request_id}/audit-chain")
        assert chain.status_code == 200 and chain.json()["valid"] is True and chain.json()["checked"] == 7
        assert viewer.post(action_url.format(request_id, triage["id"]), json={"action": "start"}).status_code == 403
        assert viewer.get("/api/v1/portal/service-requests/999999").status_code == 404
        assert requester.post(action_url.format(request_id, 999999), json={"action": "start"}).status_code == 404
    with session_local() as db:
        assert verify_audit_chain(db)["ok"] is True
        event = db.query(ServiceCatalogAuditEvent).filter_by(request_id=request_id, seq=3).one()
        event.detail = "被篡改的审计详情"
        db.commit()
    with _login(app_obj, "viewer") as viewer:
        tampered = viewer.get(f"/api/v1/portal/service-requests/{request_id}/audit-chain")
        assert tampered.status_code == 200
        assert tampered.json()["valid"] is False
        assert tampered.json()["first_break"]["seq"] == 3
        detail_after = viewer.get(f"/api/v1/portal/service-requests/{request_id}").json()
        assert detail_after["audit_chain_valid"] is False


def test_service_catalog_release_window_and_permission_request_validation(isolated_api_factory):
    app_obj, _session_local, _ids = _portal_app(isolated_api_factory)
    now = utc_now()
    with _login(app_obj, "operator1") as operator:
        release_payload = {
            "request_type": "release_window",
            "title": "手机银行 12 月例行发布",
            "reason": "修复支付对账缺陷，已通过测试",
            "environment": "prod",
            "planned_start": _iso(now + timedelta(days=1)),
            "planned_end": _iso(now + timedelta(days=1, hours=2)),
        }
        assert operator.post(
            "/api/v1/portal/service-requests",
            json={**release_payload, "planned_end": release_payload["planned_start"]},
        ).status_code == 422
        missing_permission = {
            "request_type": "permission",
            "reason": "需要排查生产日志",
            "environment": "prod",
        }
        assert operator.post("/api/v1/portal/service-requests", json=missing_permission).status_code == 422
        release = operator.post("/api/v1/portal/service-requests", json=release_payload)
        assert release.status_code == 201, release.text
        release_item = release.json()
        assert release_item["request_no"].startswith("SR-RELW-")
        assert release_item["planned_start"] is not None
        assert release_item["progress"][2]["node_key"] == "reserve"
        permission_payload = {
            "request_type": "permission",
            "title": "生产日志只读权限",
            "reason": "值班排查支付超时告警需要只读日志权限",
            "environment": "prod",
            "permission_name": "prod-log-reader",
        }
        permission = operator.post("/api/v1/portal/service-requests", json=permission_payload)
        assert permission.status_code == 201, permission.text
        permission_item = permission.json()
        assert permission_item["request_no"].startswith("SR-PERM-")
        assert permission_item["permission_name"] == "prod-log-reader"
        assert permission_item["progress"][2]["node_key"] == "grant"
        reject_node = permission_item["progress"][1]
        url = f"/api/v1/portal/service-requests/{permission_item['id']}/progress/{reject_node['id']}/actions"
        rejected = operator.post(url, json={"action": "reject", "comment": "超出最小权限范围"})
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "rejected"
        assert rejected.json()["progress"][1]["status"] == "rejected"
        assert rejected.json()["progress"][2]["status"] == "pending"
        assert rejected.json()["audit_chain_valid"] is True
        assert rejected.json()["audit_chain"][-1]["action"] == "NODE_REJECTED"
        assert operator.post(url, json={"action": "start"}).status_code == 409
        missing_app = operator.post(
            "/api/v1/portal/service-requests",
            json={
                "request_type": "environment",
                "reason": "验证不存在应用返回码",
                "environment": "dev",
                "application_id": 999999,
            },
        )
        assert missing_app.status_code == 404


# ---------------------------------------------------------------------------
# Shift handover
# ---------------------------------------------------------------------------


def _seed_handover_work(session_local):
    now = utc_now()
    db = session_local()
    try:
        firing = AlertEvent(
            rule_name="核心交易成功率下降",
            hostname="pay-db-01",
            severity="critical",
            metric="success_rate",
            current_value=91.2,
            threshold=99.0,
            message="支付成功率低于阈值",
            status="firing",
            fired_at=now - timedelta(minutes=15),
        )
        acked = AlertEvent(
            rule_name="网关队列积压",
            hostname="gw-01",
            severity="warning",
            message="队列深度持续升高",
            status="acknowledged",
            acknowledged_by="operator1",
            fired_at=now - timedelta(minutes=25),
        )
        resolved = AlertEvent(
            rule_name="已恢复的告警",
            hostname="old-01",
            severity="critical",
            message="已恢复",
            status="resolved",
            fired_at=now - timedelta(hours=2),
            resolved_at=now - timedelta(hours=1),
        )
        db.add_all([firing, acked, resolved])
        open_incident = ObsIncident(
            code="INC-HO-OPEN",
            title="手机银行转账延迟",
            severity="P1",
            status="investigating",
            owner="operator1",
            systems_json=json.dumps(["MOBILE"], ensure_ascii=False),
        )
        second_incident = ObsIncident(
            code="INC-HO-P2",
            title="对账文件延迟",
            severity="P2",
            status="open",
            systems_json="[]",
        )
        closed_incident = ObsIncident(
            code="INC-HO-CLOSED",
            title="已恢复故障",
            severity="P1",
            status="resolved",
        )
        db.add_all([open_incident, second_incident, closed_incident])
        db.add_all(
            [
                ChangeRequest(
                    change_no="CR-HO-EXEC",
                    title="支付网关滚动发布",
                    change_type="standard",
                    application="MOBILE",
                    status="executing",
                    applicant="operator1",
                ),
                ChangeRequest(
                    change_no="CR-HO-PVT",
                    title="核心库索引切换",
                    change_type="normal",
                    application="CORE",
                    status="pvt_pending",
                    applicant="operator1",
                ),
                ChangeRequest(
                    change_no="CR-HO-APPROVED",
                    title="尚未开始的变更",
                    change_type="normal",
                    application="CORE",
                    status="approved",
                    applicant="operator1",
                ),
                ChangeRequest(
                    change_no="CR-HO-CLOSED",
                    title="已关闭变更",
                    change_type="standard",
                    application="CORE",
                    status="closed",
                    applicant="operator1",
                ),
            ]
        )
        db.commit()
    finally:
        db.close()


def test_shift_handover_snapshot_ack_permissions_and_hash_chain(isolated_api_factory):
    app_obj, session_local, _ids = _portal_app(isolated_api_factory)
    _seed_handover_work(session_local)
    with _login(app_obj, "operator1") as outgoing, _login(app_obj, "operator2") as incoming, _login(
        app_obj, "admin"
    ) as admin, _login(app_obj, "viewer") as viewer:
        assert viewer.post("/api/v1/obs-collab/handovers", json={"incoming_operator": "operator2"}).status_code == 403
        assert outgoing.post(
            "/api/v1/obs-collab/handovers", json={"incoming_operator": "operator1"}
        ).status_code == 409
        assert outgoing.post(
            "/api/v1/obs-collab/handovers", json={"incoming_operator": "no-such-user"}
        ).status_code == 404
        assert outgoing.post(
            "/api/v1/obs-collab/handovers", json={"incoming_operator": "viewer"}
        ).status_code == 400
        assert outgoing.post(
            "/api/v1/obs-collab/handovers",
            json={"incoming_operator": "operator2", "unexpected": True},
        ).status_code == 422
        created = outgoing.post(
            "/api/v1/obs-collab/handovers",
            json={"incoming_operator": "operator2", "notes": "重点跟进支付成功率和核心库变更"},
        )
        assert created.status_code == 201, created.text
        item = created.json()
        assert item["handover_no"].startswith("HO-")
        assert item["status"] == "pending_ack"
        assert item["outgoing_operator"] == "operator1"
        assert item["incoming_operator"] == "operator2"
        assert item["outgoing_role"] == "operator"
        assert item["acknowledged_at"] is None
        assert item["counts"] == {
            "unresolved_alerts": 2,
            "open_incidents": 2,
            "in_progress_changes": 2,
            "total": 6,
        }
        summary = item["summary"]
        assert {entry["rule_name"] for entry in summary["unresolved_alerts"]["items"]} == {
            "核心交易成功率下降",
            "网关队列积压",
        }
        assert {entry["code"] for entry in summary["open_incidents"]["items"]} == {"INC-HO-OPEN", "INC-HO-P2"}
        assert {entry["change_no"] for entry in summary["in_progress_changes"]["items"]} == {
            "CR-HO-EXEC",
            "CR-HO-PVT",
        }
        assert item["audit_chain_valid"] is True
        assert [event["action"] for event in item["audit_chain"]] == ["CREATED"]
        assert item["audit_chain"][0]["snapshot_hash"]
        handover_id = item["id"]
        listed = viewer.get("/api/v1/obs-collab/handovers", params={"status": "pending_ack"}).json()
        assert listed["total"] == 1 and listed["items"][0]["id"] == handover_id
        assert viewer.get(f"/api/v1/obs-collab/handovers/{handover_id}").json()["audit_chain_valid"] is True
        assert viewer.get("/api/v1/obs-collab/handovers/999999").status_code == 404
        assert viewer.post(
            f"/api/v1/obs-collab/handovers/{handover_id}/ack", json={"comment": "只读角色尝试签收"}
        ).status_code == 403
        assert outgoing.post(
            f"/api/v1/obs-collab/handovers/{handover_id}/ack", json={"comment": "交班人不能签收"}
        ).status_code == 403
        assert admin.post(
            f"/api/v1/obs-collab/handovers/{handover_id}/ack", json={"comment": "非指定接班人"}
        ).status_code == 403
        acked = incoming.post(
            f"/api/v1/obs-collab/handovers/{handover_id}/ack", json={"comment": "已全部知悉，继续跟进"}
        )
        assert acked.status_code == 200, acked.text
        signed = acked.json()
        assert signed["status"] == "acknowledged"
        assert signed["acknowledged_by"] == "operator2"
        assert signed["acknowledged_at"] is not None
        assert signed["ack_comment"] == "已全部知悉，继续跟进"
        assert signed["audit_chain_valid"] is True
        assert [event["action"] for event in signed["audit_chain"]] == ["CREATED", "ACKNOWLEDGED"]
        assert signed["audit_chain"][1]["prev_hash"] == signed["audit_chain"][0]["entry_hash"]
        assert signed["audit_chain"][1]["actor_username"] == "operator2"
        repeat = incoming.post(f"/api/v1/obs-collab/handovers/{handover_id}/ack", json={"comment": "重复签收"})
        assert repeat.status_code == 409
        chain = viewer.get(f"/api/v1/obs-collab/handovers/{handover_id}/audit-chain")
        assert chain.status_code == 200 and chain.json()["valid"] is True and chain.json()["checked"] == 2
    with session_local() as db:
        assert verify_audit_chain(db)["ok"] is True
        row = db.get(ShiftHandover, handover_id)
        assert row is not None
        old_summary = row.summary_json
        row.summary_json = old_summary.replace("手机银行转账延迟", "被篡改的标题")
        db.commit()
    with _login(app_obj, "viewer") as viewer:
        tampered = viewer.get(f"/api/v1/obs-collab/handovers/{handover_id}/audit-chain").json()
        assert tampered["valid"] is False
        assert tampered["first_break"]["snapshot_ok"] is False
        detail = viewer.get(f"/api/v1/obs-collab/handovers/{handover_id}").json()
        assert detail["audit_chain_valid"] is False


def test_shift_handover_list_filters_and_acknowledge_alias_body_optional(isolated_api_factory):
    app_obj, session_local, _ids = _portal_app(isolated_api_factory)
    with _login(app_obj, "operator1") as outgoing, _login(app_obj, "operator2") as incoming:
        created = outgoing.post(
            "/api/v1/obs-collab/handovers",
            json={"incoming_operator": "operator2", "shift_date": "2026-12-20"},
        )
        assert created.status_code == 201, created.text
        item = created.json()
        assert item["counts"]["total"] == 0
        assert item["shift_date"] == "2026-12-20"
        assert item["summary"]["unresolved_alerts"]["count"] == 0
        listed = incoming.get(
            "/api/v1/obs-collab/handovers",
            params={"incoming_operator": "operator2", "shift_date": "2026-12-20"},
        )
        assert listed.status_code == 200 and listed.json()["total"] == 1
        assert incoming.get(
            "/api/v1/obs-collab/handovers", params={"shift_date": "2026-12-21"}
        ).json()["total"] == 0
        acked = incoming.post(f"/api/v1/obs-collab/handovers/{item['id']}/acknowledge")
        assert acked.status_code == 200, acked.text
        assert acked.json()["status"] == "acknowledged"
        assert acked.json()["ack_comment"] == ""
    with session_local() as db:
        assert verify_audit_chain(db)["ok"] is True
