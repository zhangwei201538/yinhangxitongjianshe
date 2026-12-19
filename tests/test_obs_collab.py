"""可观测性与协同中心 (bank-observability-collab) API、RBAC 与审计测试。"""

import uuid
from datetime import datetime

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.models.models import AuditLog, User
from backend.models.obs_collab import (
    ObsAlertRule,
    ObsIncident,
    ObsLogEntry,
    ObsOncallShift,
    ObsTraceSpan,
    ObsWikiDoc,
)
from backend.obs_collab.main import app as obs_app
from backend.obs_collab.main import create_obs_collab_app
from backend.obs_collab.seed import DEMO_LOGS, DEMO_RULES, DEMO_TRACES, seed_obs_demo


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _user(username: str, role: str, password: str = "Pass1234!") -> None:
    db = SessionLocal()
    try:
        if db.query(User).filter(User.username == username).first() is None:
            db.add(
                User(
                    username=username,
                    password_hash=hash_password(password),
                    full_name=f"测试{role}",
                    role=role,
                    email=f"{username}@bank.local",
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()


def test_obs_demo_seed_is_idempotent():
    db = SessionLocal()
    try:
        seed_obs_demo(db)
        seed_obs_demo(db)
        codes = [r[0] for r in DEMO_RULES]
        assert db.query(ObsAlertRule).filter(ObsAlertRule.code.in_(codes)).count() == 8
        assert db.query(ObsIncident).filter(ObsIncident.code == "INC-DEMO-014").count() == 1
        trace_ids = list(DEMO_TRACES.keys())
        expected_spans = sum(len(v) for v in DEMO_TRACES.values())
        assert db.query(ObsTraceSpan).filter(ObsTraceSpan.trace_id.in_(trace_ids)).count() == expected_spans
        assert db.query(ObsLogEntry).count() >= len(DEMO_LOGS)
        assert db.query(ObsOncallShift).count() >= 7
        assert (
            db.query(ObsWikiDoc)
            .filter(ObsWikiDoc.title.in_(["核心账务系统应急手册（SOP）", "支付清算降级与熔断预案"]))
            .count()
            == 2
        )
    finally:
        db.close()


def test_demo_trace_spans_fit_within_parent_duration():
    """D-4：演示链路中任一子 Span 的结束时间不得晚于父 Span 的结束时间。"""
    for trace_id, spans in DEMO_TRACES.items():
        by_id = {span[0]: span for span in spans}
        roots = [span for span in spans if not span[1]]
        assert len(roots) == 1, f"{trace_id} 应有且仅有一个根 Span"
        for span in spans:
            span_id, parent_id, _service, _operation, _status, duration_ms, offset_ms, _attrs = span
            assert offset_ms >= 0 and duration_ms > 0, f"{trace_id}/{span_id} 时长或偏移非法"
            if parent_id:
                assert parent_id in by_id, f"{trace_id}/{span_id} 的父 Span {parent_id} 不存在"
                parent = by_id[parent_id]
                parent_end = parent[6] + parent[5]
                assert offset_ms + duration_ms <= parent_end, (
                    f"{trace_id}/{span_id} 结束于 {offset_ms + duration_ms}ms，"
                    f"超过父 Span {parent_id} 结束时间 {parent_end}ms"
                )
            else:
                assert offset_ms == 0, f"{trace_id}/{span_id} 根 Span 偏移应为 0"
    # 回归锚点：tr-cbs-001 的数据库查询子 Span 不得再出现 3040ms 大于父 Span 的情况
    cbs_spans = {span[0]: span for span in DEMO_TRACES["tr-cbs-001"]}
    assert cbs_spans["span-3"][5] == 520
    assert cbs_spans["span-4"][6] + cbs_spans["span-4"][5] <= cbs_spans["span-2"][6] + cbs_spans["span-2"][5]


def test_obs_health_and_auth_required():
    with TestClient(obs_app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["service"] == "bank-observability-collab"
        assert client.get("/health/ready").json()["status"] == "ready"
        for path in (
            "/api/v1/obs/overview",
            "/api/v1/obs/rules",
            "/api/v1/obs/logs",
            "/api/v1/obs/incidents",
            "/api/v1/obs/wiki",
        ):
            assert client.get(path).status_code == 401, path


def test_obs_rules_routing_and_evaluation():
    suffix = uuid.uuid4().hex[:8]
    viewer_name = f"obs_viewer_{suffix}"
    operator_name = f"obs_operator_{suffix}"
    _user(viewer_name, "viewer")
    _user(operator_name, "operator")
    target = f"T{suffix[:6].upper()}"

    with TestClient(obs_app) as client:
        admin = _login(client, "admin", "admin123")
        viewer = _login(client, viewer_name, "Pass1234!")
        operator = _login(client, operator_name, "Pass1234!")

        assert client.get("/api/v1/obs/overview", headers=viewer).status_code == 200
        assert client.get("/api/v1/obs/rules", headers=viewer).status_code == 200
        rule_payload = {
            "name": f"测试延迟规则-{suffix}",
            "target": target,
            "metric": "p99_latency_ms",
            "operator": ">",
            "threshold": 300,
            "unit": "ms",
            "duration_seconds": 120,
            "severity": "P1",
            "enabled": True,
            "channels": ["钉钉", "短信"],
        }
        assert client.post("/api/v1/obs/rules", headers=viewer, json=rule_payload).status_code == 403
        assert (
            client.post("/api/v1/obs/rules", headers=operator, json={**rule_payload, "severity": "P9"}).status_code
            == 400
        )
        assert (
            client.post("/api/v1/obs/rules", headers=operator, json={**rule_payload, "operator": "=>"}).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/obs/rules", headers=operator, json={**rule_payload, "channels": ["未知渠道"]}
            ).status_code
            == 400
        )
        created = client.post("/api/v1/obs/rules", headers=operator, json=rule_payload)
        assert created.status_code == 201, created.text
        rule = created.json()
        assert rule["code"].startswith("R-")
        assert rule["channels"] == ["钉钉", "短信"]
        assert rule["state"] == "ok"
        rule_id = rule["id"]

        upd = client.put(
            f"/api/v1/obs/rules/{rule_id}",
            headers=operator,
            json={"threshold": 280, "duration_seconds": 60, "enabled": False},
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()["threshold"] == 280 and upd.json()["enabled"] is False
        assert client.put(f"/api/v1/obs/rules/{rule_id}", headers=viewer, json={"threshold": 1}).status_code == 403
        assert client.put(f"/api/v1/obs/rules/{rule_id}", headers=operator, json={"severity": "BAD"}).status_code == 400
        assert client.put(f"/api/v1/obs/rules/{rule_id}", headers=operator, json={"enabled": True}).status_code == 200

        # routing rules
        route_payload = {
            "name": f"测试路由-{suffix}",
            "match_severity": "P1",
            "match_target": target,
            "channels": ["短信", "企微"],
            "dedup_window_seconds": 180,
            "enabled": True,
            "description": "pytest",
        }
        assert client.post("/api/v1/obs/routing-rules", headers=viewer, json=route_payload).status_code == 403
        assert (
            client.post(
                "/api/v1/obs/routing-rules", headers=operator, json={**route_payload, "match_severity": "P0"}
            ).status_code
            == 400
        )
        route = client.post("/api/v1/obs/routing-rules", headers=operator, json=route_payload)
        assert route.status_code == 201, route.text
        route_id = route.json()["id"]
        assert route.json()["channels"] == ["短信", "企微"]
        assert (
            client.put(f"/api/v1/obs/routing-rules/{route_id}", headers=operator, json={"enabled": False}).json()[
                "enabled"
            ]
            is False
        )

        # evaluate below threshold -> ok, no routes
        below = client.post(f"/api/v1/obs/rules/{rule_id}/evaluate", headers=operator, json={"value": 200})
        assert below.status_code == 200, below.text
        assert below.json()["firing"] is False
        assert below.json()["rule"]["state"] == "ok"
        assert below.json()["matched_routing_rules"] == []
        assert (
            client.post(f"/api/v1/obs/rules/{rule_id}/evaluate", headers=viewer, json={"value": 400}).status_code == 403
        )

        # evaluate above threshold with routing disabled -> no matched routes
        no_route = client.post(f"/api/v1/obs/rules/{rule_id}/evaluate", headers=operator, json={"value": 400})
        assert no_route.json()["firing"] is True
        # 停用的自定义路由不参与匹配（演示数据中 P1 通配路由仍可命中）
        assert route_payload["name"] not in [r["name"] for r in no_route.json()["matched_routing_rules"]]
        assert (
            client.put(f"/api/v1/obs/routing-rules/{route_id}", headers=operator, json={"enabled": True}).status_code
            == 200
        )
        fired = client.post(
            f"/api/v1/obs/rules/{rule_id}/evaluate", headers=operator, json={"value": 420, "create_incident": True}
        )
        assert fired.status_code == 200, fired.text
        body = fired.json()
        assert body["firing"] is True
        assert body["rule"]["state"] == "firing"
        assert route_payload["name"] in [r["name"] for r in body["matched_routing_rules"]]
        incident = body["incident"]
        assert incident and incident["alert_rule_id"] == rule_id and incident["severity"] == "P1"
        again = client.post(
            f"/api/v1/obs/rules/{rule_id}/evaluate", headers=operator, json={"value": 500, "create_incident": True}
        )
        assert again.json()["incident"]["id"] == incident["id"]

        # viewer cannot delete, operator cannot delete, admin can
        assert client.delete(f"/api/v1/obs/rules/{rule_id}", headers=viewer).status_code == 403
        assert client.delete(f"/api/v1/obs/rules/{rule_id}", headers=operator).status_code == 403
        assert client.delete(f"/api/v1/obs/routing-rules/{route_id}", headers=operator).status_code == 403
        assert client.delete(f"/api/v1/obs/routing-rules/{route_id}", headers=admin).status_code == 200
        assert client.delete(f"/api/v1/obs/rules/{rule_id}", headers=admin).status_code == 200

    db = SessionLocal()
    try:
        actions = {
            r.action
            for r in db.query(AuditLog)
            .filter(AuditLog.module == "OBSERVABILITY", AuditLog.username == operator_name)
            .all()
        }
        for expected in (
            "CREATE_ALERT_RULE",
            "UPDATE_ALERT_RULE",
            "CREATE_ROUTING_RULE",
            "UPDATE_ROUTING_RULE",
            "EVALUATE_ALERT_RULE",
        ):
            assert expected in actions, expected
    finally:
        db.close()


def test_obs_logs_traces_oncall():
    suffix = uuid.uuid4().hex[:8]
    operator_name = f"obs_log_op_{suffix}"
    viewer_name = f"obs_log_viewer_{suffix}"
    _user(operator_name, "operator")
    _user(viewer_name, "viewer")
    service = f"svc-{suffix}"
    trace_id = f"tr-{suffix}"
    keyword = f"unique-kw-{suffix}"

    with TestClient(obs_app) as client:
        operator = _login(client, operator_name, "Pass1234!")
        viewer = _login(client, viewer_name, "Pass1234!")
        assert (
            client.post(
                "/api/v1/obs/logs", headers=viewer, json={"service": service, "level": "ERROR", "message": keyword}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/obs/logs", headers=operator, json={"service": service, "level": "NOPE", "message": "x"}
            ).status_code
            == 400
        )
        log = client.post(
            "/api/v1/obs/logs",
            headers=operator,
            json={
                "service": service,
                "level": "error",
                "message": f"TransactionTimeout {keyword}",
                "trace_id": trace_id,
                "host": "h1",
            },
        )
        assert log.status_code == 201, log.text
        assert log.json()["level"] == "ERROR"
        found = client.get(
            "/api/v1/obs/logs", headers=viewer, params={"service": service, "level": "ERROR", "keyword": keyword}
        )
        assert found.status_code == 200
        assert len(found.json()) == 1 and found.json()[0]["trace_id"] == trace_id
        assert (
            client.get("/api/v1/obs/logs", headers=viewer, params={"trace_id": trace_id})
            .json()[0]["message"]
            .startswith("TransactionTimeout")
        )
        assert client.get("/api/v1/obs/logs", headers=viewer, params={"keyword": "no-such-keyword-xyz"}).json() == []

        # spans ingest + trace summary/detail
        span1 = client.post(
            "/api/v1/obs/traces/spans",
            headers=operator,
            json={
                "trace_id": trace_id,
                "span_id": "s1",
                "service": service,
                "operation": "POST /pay",
                "status": "error",
                "duration_ms": 905,
                "attributes": {"http.status_code": 504},
            },
        )
        assert span1.status_code == 201, span1.text
        span2 = client.post(
            "/api/v1/obs/traces/spans",
            headers=operator,
            json={
                "trace_id": trace_id,
                "span_id": "s2",
                "parent_span_id": "s1",
                "service": "ledger",
                "operation": "ledger.reserve",
                "status": "ok",
                "duration_ms": 42,
            },
        )
        assert span2.status_code == 201, span2.text
        assert (
            client.post(
                "/api/v1/obs/traces/spans",
                headers=viewer,
                json={"trace_id": trace_id, "span_id": "s3", "service": "x", "operation": "y"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/obs/traces/spans",
                headers=operator,
                json={"trace_id": trace_id, "span_id": "s3", "service": "x", "operation": "y", "status": "bad"},
            ).status_code
            == 400
        )
        summaries = client.get(
            "/api/v1/obs/traces", headers=viewer, params={"service": service, "status": "error"}
        ).json()
        assert any(t["trace_id"] == trace_id and t["span_count"] == 2 and t["status"] == "error" for t in summaries)
        detail = client.get(f"/api/v1/obs/traces/{trace_id}", headers=viewer)
        assert detail.status_code == 200
        assert detail.json()["root_service"] == service
        assert [s["span_id"] for s in detail.json()["spans"]] == ["s1", "s2"]
        assert detail.json()["spans"][0]["attributes"] == {"http.status_code": 504}
        assert client.get("/api/v1/obs/traces/does-not-exist", headers=viewer).status_code == 404

        # oncall swap
        day = "2099-01-05"
        assert client.put(f"/api/v1/obs/oncall/{day}", headers=viewer, json={"primary_name": "张三"}).status_code == 403
        assert (
            client.put("/api/v1/obs/oncall/not-a-date", headers=operator, json={"primary_name": "张三"}).status_code
            == 400
        )
        shift = client.put(
            f"/api/v1/obs/oncall/{day}",
            headers=operator,
            json={
                "primary_name": "张三",
                "secondary_name": "李四",
                "phone_masked": "138****0000",
                "change_note": "换班演练",
            },
        )
        assert shift.status_code == 200, shift.text
        assert (
            shift.json()["day_label"]
            == ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][datetime.strptime(day, "%Y-%m-%d").weekday()]
        )
        assert shift.json()["changed"] is True and shift.json()["changed_by"] == operator_name
        listed = client.get("/api/v1/obs/oncall", headers=viewer).json()
        assert any(s["shift_date"] == day and s["primary_name"] == "张三" for s in listed)
        updated = client.put(f"/api/v1/obs/oncall/{day}", headers=operator, json={"primary_name": "王五"})
        assert updated.status_code == 200 and updated.json()["primary_name"] == "王五"


def test_obs_incident_lifecycle_and_wiki_promotion():
    suffix = uuid.uuid4().hex[:8]
    viewer_name = f"obs_inc_viewer_{suffix}"
    operator_name = f"obs_inc_operator_{suffix}"
    _user(viewer_name, "viewer")
    _user(operator_name, "operator")

    with TestClient(obs_app) as client:
        admin = _login(client, "admin", "admin123")
        viewer = _login(client, viewer_name, "Pass1234!")
        operator = _login(client, operator_name, "Pass1234!")
        payload = {
            "title": f"核心支付延迟突增-{suffix}",
            "severity": "P1",
            "summary": "P99 延迟超过阈值，进入应急协同",
            "commander": "王砚",
            "owner": "周珂",
            "impact": ["手机银行转账", "柜面开户"],
            "systems": ["CBS", "PCC"],
        }
        assert client.post("/api/v1/obs/incidents", headers=viewer, json=payload).status_code == 403
        assert (
            client.post("/api/v1/obs/incidents", headers=operator, json={**payload, "severity": "P0"}).status_code
            == 400
        )
        created = client.post("/api/v1/obs/incidents", headers=operator, json=payload)
        assert created.status_code == 201, created.text
        inc = created.json()
        inc_id = inc["id"]
        assert inc["code"].startswith("INC-")
        assert inc["status"] == "open"
        assert inc["impact"] == payload["impact"]
        assert len(inc["timeline"]) == 1 and inc["timeline"][0]["kind"] == "system"
        assert any(r["name"] == operator_name and r["state"] == "acked" for r in inc["responders"])

        # add timeline / responder / ack
        tl = client.post(
            f"/api/v1/obs/incidents/{inc_id}/timeline",
            headers=operator,
            json={"kind": "comms", "text": "@周珂 请协助确认支付清算侧超时"},
        )
        assert tl.status_code == 201, tl.text
        assert tl.json()["actor"] == operator_name
        resp = client.post(
            f"/api/v1/obs/incidents/{inc_id}/responders",
            headers=operator,
            json={"name": "周珂", "role": "支付清算", "team": "支付研发组"},
        )
        assert resp.status_code == 201, resp.text
        rid = resp.json()["id"]
        assert resp.json()["state"] == "pending"
        ack = client.post(f"/api/v1/obs/incidents/{inc_id}/responders/{rid}/ack", headers=operator)
        assert ack.status_code == 200 and ack.json()["state"] == "acked"
        assert client.post(f"/api/v1/obs/incidents/{inc_id}/responders/999999/ack", headers=operator).status_code == 404

        # status transitions
        assert (
            client.post(
                f"/api/v1/obs/incidents/{inc_id}/status", headers=viewer, json={"status": "investigating"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/obs/incidents/{inc_id}/status", headers=operator, json={"status": "unknown"}
            ).status_code
            == 400
        )
        investigating = client.post(
            f"/api/v1/obs/incidents/{inc_id}/status", headers=operator, json={"status": "investigating"}
        )
        assert investigating.status_code == 200 and investigating.json()["status"] == "investigating"
        resolved = client.post(
            f"/api/v1/obs/incidents/{inc_id}/status",
            headers=operator,
            json={"status": "resolved", "summary": "回滚连接池配置后恢复"},
        )
        assert resolved.status_code == 200
        assert resolved.json()["status"] == "resolved"
        assert resolved.json()["resolved_at"]
        assert resolved.json()["summary"] == "回滚连接池配置后恢复"

        # viewer read only; operator promote -> wiki; idempotent second call returns same doc
        assert client.get(f"/api/v1/obs/incidents/{inc_id}", headers=viewer).status_code == 200
        assert (
            client.post(f"/api/v1/obs/incidents/{inc_id}/promote-to-wiki", headers=viewer, json={}).status_code == 403
        )
        promo = client.post(
            f"/api/v1/obs/incidents/{inc_id}/promote-to-wiki",
            headers=operator,
            json={"extra_notes": "改进项：增加连接池水位监控"},
        )
        assert promo.status_code == 201, promo.text
        body = promo.json()
        assert body["created"] is True
        doc = body["wiki_doc"]
        assert doc["category"] == "postmortem"
        assert doc["source_incident_id"] == inc_id
        assert doc["title"].startswith("[故障复盘]")
        assert "改进项：增加连接池水位监控" in doc["content_md"]
        assert "回滚连接池配置后恢复" in doc["content_md"]
        assert operator_name in doc["content_md"]
        assert body["incident"]["promoted_wiki_id"] == doc["id"]
        second = client.post(f"/api/v1/obs/incidents/{inc_id}/promote-to-wiki", headers=operator, json={})
        assert second.status_code == 200
        assert second.json()["created"] is False and second.json()["wiki_doc"]["id"] == doc["id"]

        # wiki CRUD & RBAC
        assert client.get("/api/v1/obs/wiki", headers=viewer, params={"query": suffix}).json()[0]["id"] == doc["id"]
        assert client.get(f"/api/v1/obs/wiki/{doc['id']}", headers=viewer).status_code == 200
        upd = client.put(f"/api/v1/obs/wiki/{doc['id']}", headers=operator, json={"summary": "修订后的复盘摘要"})
        assert upd.status_code == 200 and upd.json()["summary"] == "修订后的复盘摘要"
        assert (
            client.put(f"/api/v1/obs/wiki/{doc['id']}", headers=operator, json={"category": "invalid"}).status_code
            == 400
        )
        new_doc = client.post(
            "/api/v1/obs/wiki",
            headers=operator,
            json={
                "title": f"新手册-{suffix}",
                "category": "runbook",
                "tags": ["CBS", "P1"],
                "summary": "摘要",
                "content_md": "# 标题\n正文",
            },
        )
        assert new_doc.status_code == 201, new_doc.text
        new_id = new_doc.json()["id"]
        assert client.post("/api/v1/obs/wiki", headers=viewer, json={"title": "x"}).status_code == 403
        assert client.delete(f"/api/v1/obs/wiki/{new_id}", headers=operator).status_code == 403
        assert client.delete(f"/api/v1/obs/wiki/{new_id}", headers=admin).status_code == 200
        assert client.delete(f"/api/v1/obs/wiki/{doc['id']}", headers=admin).status_code == 200
        assert client.get(f"/api/v1/obs/wiki/{doc['id']}", headers=viewer).status_code == 404
        # promoted_wiki_id is cleared when the wiki doc is deleted
        assert client.get(f"/api/v1/obs/incidents/{inc_id}", headers=viewer).json()["promoted_wiki_id"] is None

    db = SessionLocal()
    try:
        actions = {
            r.action
            for r in db.query(AuditLog)
            .filter(AuditLog.module == "OBSERVABILITY", AuditLog.username == operator_name)
            .all()
        }
        for expected in (
            "CREATE_INCIDENT",
            "UPDATE_INCIDENT_STATUS",
            "PROMOTE_INCIDENT_WIKI",
            "CREATE_OBS_WIKI",
            "UPDATE_OBS_WIKI",
        ):
            assert expected in actions, expected
    finally:
        db.close()


def _write_dist(base, marker: str) -> None:
    (base / "assets").mkdir(parents=True, exist_ok=True)
    (base / "index.html").write_text(
        f'<!doctype html><html><body><div id="app"></div><p>{marker}</p>'
        f'<script src="/static/assets/index-{marker}.js"></script></body></html>',
        encoding="utf-8",
    )
    (base / "assets" / f"index-{marker}.js").write_text(
        f"window.__APP__ = {marker!r};\n" + ("// padding line for gzip threshold\n" * 80),
        encoding="utf-8",
    )
    (base / "favicon.ico").write_bytes(b"\x00\x01" + b"x" * 20)


def test_obs_app_mounts_legacy_routes_and_hosts_own_spa(tmp_path):
    dist = tmp_path / "dist-obs"
    _write_dist(dist, "obs")
    app = create_obs_collab_app(dist)
    with TestClient(app) as client:
        # Old overview / monitor-collab / business wiki / alerts / observability APIs are mounted.
        for path in (
            "/api/v1/dashboard/overview",
            "/api/v1/alerts/rules",
            "/api/v1/alerts/events",
            "/api/v1/alerts/channels",
            "/api/v1/observability/logs",
            "/api/v1/observability/metrics/history",
            "/api/v1/collaborations",
            "/api/v1/notifications",
            "/api/v1/wiki",
            "/api/v1/apps/my",
            "/api/v1/permissions/requests/pending",
            "/api/v1/pipelines/runs",
            "/api/v1/cmdb/assets",
        ):
            resp = client.get(path)
            assert resp.status_code == 401, (path, resp.status_code, resp.text[:80])
        assert client.get("/health").status_code == 200
        assert client.get("/health/ready").status_code == 200
        for path in ("/", "/alerts?tab=rules", "/wiki/page/3"):
            resp = client.get(path)
            assert resp.status_code == 200, path
            assert resp.headers["cache-control"] == "no-cache"
            assert resp.headers["content-type"].startswith("text/html")
            assert "obs" in resp.text and 'id="app"' in resp.text
        assert client.get("/docs").status_code == 200
        asset_path = "/static/assets/index-obs.js"
        plain = client.get(asset_path, headers={"Accept-Encoding": "identity"})
        gz = client.get(asset_path, headers={"Accept-Encoding": "gzip"})
        assert plain.status_code == gz.status_code == 200
        assert gz.headers["content-encoding"] == "gzip"
        assert gz.content == plain.content == (dist / "assets" / "index-obs.js").read_bytes()
        assert gz.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert "nosniff" in gz.headers["x-content-type-options"]
        assert "default-src 'self'" in gz.headers["content-security-policy"]
        idx = client.get("/static/index.html")
        assert idx.status_code == 200 and idx.headers["cache-control"] == "no-cache"
        missing = client.get("/static/assets/does-not-exist.js", headers={"Accept-Encoding": "gzip"})
        assert missing.status_code == 404 and "immutable" not in missing.headers.get("cache-control", "")
        for path in ("/api/v1/unknown-endpoint", "/ws/unknown", "/oauth/unknown", "/.well-known/unknown"):
            resp = client.get(path)
            assert resp.status_code == 404, (path, resp.status_code)
            assert 'id="app"' not in resp.text
        # /metrics is a real authenticated endpoint, never swallowed by the SPA fallback.
        metrics = client.get("/metrics")
        assert metrics.status_code in {401, 403}
        assert 'id="app"' not in metrics.text
        # Log WebSocket route is mounted at /api/v1/observability/ws/logs.
        ws_paths = set()
        for route in app.routes:
            if type(route).__name__ == "_IncludedRouter":
                prefix = getattr(getattr(route, "include_context", None), "prefix", "") or ""
                for child in getattr(getattr(route, "original_router", None), "routes", []):
                    if type(child).__name__ == "APIWebSocketRoute":
                        ws_paths.add(prefix + child.path)
            elif type(route).__name__ == "APIWebSocketRoute":
                ws_paths.add(route.path)
        assert "/api/v1/observability/ws/logs" in ws_paths


def test_obs_app_missing_dist_returns_explicit_build_hint_without_swallowing_api(tmp_path):
    app = create_obs_collab_app(tmp_path / "not-built")
    client = TestClient(app)
    root = client.get("/")
    assert root.status_code == 503
    assert root.headers["content-type"].startswith("text/html")
    assert "前端尚未构建" in root.text and "npm ci" in root.text and "npm run build" in root.text
    assert client.get("/static/assets/index-abc.js").status_code == 503
    assert client.get("/api/v1/obs/overview").status_code == 401
    assert client.get("/api/v1/does-not-exist").status_code == 404


def test_obs_docs_disabled_in_production_and_enabled_in_test(tmp_path, monkeypatch):
    from backend.core.config import settings

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    app = create_obs_collab_app(tmp_path / "dist")
    client = TestClient(app)
    for path in ("/docs", "/redoc", "/openapi.json"):
        resp = client.get(path)
        assert resp.status_code == 404, path
        assert "swagger" not in resp.text.lower() and "<html" not in resp.text.lower()
    assert client.get("/api/v1/obs/overview").status_code == 401
    assert client.get("/health").status_code == 200
    monkeypatch.setattr(settings, "DOCS_ENABLED", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    dev_app = create_obs_collab_app(tmp_path / "dist")
    assert TestClient(dev_app).get("/docs").status_code == 200
