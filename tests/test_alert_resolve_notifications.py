"""恢复通知（自动恢复 / 手动关闭）与 notify_on_resolve 开关测试。

使用 tests/conftest.py 的临时数据库；每个用例自建唯一分组/渠道/规则并在结束时清理，
不触碰 data/ops_center.db 或 .env。
"""
import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from backend.core.database import SessionLocal
from backend.core.migrations import column_exists, run_migrations
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.models import (
    AlertEvent,
    AlertRule,
    NotificationChannel,
    ServerAsset,
)
from backend.services import alert_service
from backend.services.alert_service import _format_duration_cn, _format_utc


def _admin(client: TestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _make_channel(db, name: str, *, enabled: bool = True) -> NotificationChannel:
    channel = NotificationChannel(
        name=name,
        channel_type="webhook",
        config_json=json.dumps({"webhook_url": "https://example.com/ops-hook"}),
        enabled=enabled,
    )
    db.add(channel)
    db.commit()
    return channel


def _make_rule(
    db,
    *,
    name: str,
    group: str,
    channel_ids: list,
    notify_on_resolve: bool = True,
    metric: str = "cpu_usage",
    threshold: float = 90.0,
) -> AlertRule:
    rule = AlertRule(
        name=name,
        metric=metric,
        operator=">=",
        threshold=threshold,
        severity="warning",
        target_group=group,
        denoise_window_seconds=0,
        enabled=True,
        notify_on_resolve=notify_on_resolve,
        channel_ids=json.dumps(channel_ids),
    )
    db.add(rule)
    db.commit()
    return rule


def _make_event(
    db,
    *,
    rule: AlertRule,
    asset: ServerAsset,
    dispatch_status: str,
    fired_minutes_ago: int = 2,
    status: str = "firing",
) -> AlertEvent:
    event = AlertEvent(
        rule_id=rule.id,
        rule_name=rule.name,
        asset_id=asset.id,
        hostname=asset.hostname,
        severity=rule.severity,
        metric=rule.metric,
        current_value=95.0,
        threshold=rule.threshold,
        message=f"[已触发] {asset.hostname} {rule.metric} 达到 95.0",
        status=status,
        dispatch_status=dispatch_status,
        fired_at=utc_now() - timedelta(minutes=fired_minutes_ago),
    )
    db.add(event)
    db.commit()
    return event


@pytest.fixture()
def alert_fixture():
    """建一套隔离的资产/渠道/规则，测试结束后清理。"""
    alert_service.clear_pending_alert_state()
    group = _unique("resolve-alert")
    marker = _unique("marker")
    db = SessionLocal()
    try:
        asset = ServerAsset(
            hostname=_unique("resolve-node"),
            ip="10.91.0.1",
            group_name=group,
            cpu_usage=10.0,
            mem_usage=10.0,
            disk_usage=30.0,
            status="online",
        )
        db.add(asset)
        db.commit()
        channel = _make_channel(db, _unique("resolve-ch"))
        rule = _make_rule(db, name=_unique("resolve-rule"), group=group, channel_ids=[channel.id])
        yield db, asset, channel, rule, marker
    finally:
        db.query(AlertEvent).filter(AlertEvent.rule_name.like("resolve-rule-%")).delete(
            synchronize_session=False
        )
        db.query(AlertRule).filter(AlertRule.name.like("resolve-rule-%")).delete(
            synchronize_session=False
        )
        db.query(NotificationChannel).filter(NotificationChannel.name.like("resolve-ch-%")).delete(
            synchronize_session=False
        )
        db.query(ServerAsset).filter(ServerAsset.hostname.like("resolve-node-%")).delete(
            synchronize_session=False
        )
        db.commit()
        db.close()
        alert_service.clear_pending_alert_state()


def _capture_dispatch(monkeypatch, *, result=True, raises=False, match=None):
    """替换发送函数并记录调用。

    评估会遍历共享测试库里的全部规则（含演示种子规则），因此断言统一按
    `match`（本用例规则名）过滤，避免把种子规则的触发通知算进来。
    `raises` + `match` 时只对匹配本用例的发送抛异常，其他规则保持正常。
    """
    calls: list = []

    def fake(channel, title, message):
        calls.append({"channel": channel.name, "title": title, "message": message})
        if raises and (match is None or match in title):
            raise RuntimeError("simulated dispatch failure")
        return result, "HTTP 200"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake)
    return calls


def _calls_for(calls, rule_name: str) -> list:
    return [call for call in calls if rule_name in call["title"]]


# ---------- 自动恢复 ----------


def test_auto_resolve_sends_recovery_notification(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    calls = _capture_dispatch(monkeypatch)
    event = _make_event(
        db, rule=rule, asset=asset, dispatch_status=f"已分发: {channel.name}(OK)"
    )

    events, skipped = alert_service.evaluate_alert_rules(db)

    assert skipped == []
    assert event.status == "resolved"
    assert event.resolved_at is not None
    recovery_calls = _calls_for(calls, rule.name)
    assert len(recovery_calls) == 1
    assert recovery_calls[0]["title"] == f"[已恢复] {rule.name} - {asset.hostname}"
    body = recovery_calls[0]["message"]
    assert "指标: cpu_usage" in body
    assert "当前值: 10.0% (阈值 >= 90.0%)" in body
    assert "触发时间:" in body and "UTC" in body
    assert "恢复时间:" in body and "UTC" in body
    assert "持续时长:" in body
    assert "条件已恢复正常，自动恢复" in body
    # 追加而非覆盖，触发阶段的原文仍保留
    assert event.dispatch_status.startswith(f"已分发: {channel.name}(OK)")
    assert f"恢复通知: {channel.name}(OK)" in event.dispatch_status


def test_notify_on_resolve_false_sends_nothing(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    calls = _capture_dispatch(monkeypatch)
    rule.notify_on_resolve = False
    db.commit()
    event = _make_event(
        db, rule=rule, asset=asset, dispatch_status=f"已分发: {channel.name}(OK)"
    )

    alert_service.evaluate_alert_rules(db)

    assert event.status == "resolved"
    assert _calls_for(calls, rule.name) == []
    # 未发送时不追加恢复通知记录
    assert event.dispatch_status == f"已分发: {channel.name}(OK)"


@pytest.mark.parametrize(
    "dispatch_status",
    ["已分发: 值班群(FAIL)", "已分发: 仅站内告警", ""],
)
def test_no_recovery_when_trigger_notification_never_succeeded(
    alert_fixture, monkeypatch, dispatch_status
):
    db, asset, channel, rule, _marker = alert_fixture
    calls = _capture_dispatch(monkeypatch)
    event = _make_event(db, rule=rule, asset=asset, dispatch_status=dispatch_status)

    alert_service.evaluate_alert_rules(db)

    assert event.status == "resolved"
    assert _calls_for(calls, rule.name) == []
    assert event.dispatch_status == dispatch_status


def test_disabled_channel_is_skipped(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    channel.enabled = False
    db.commit()
    calls = _capture_dispatch(monkeypatch)
    event = _make_event(
        db, rule=rule, asset=asset, dispatch_status=f"已分发: {channel.name}(OK)"
    )

    alert_service.evaluate_alert_rules(db)

    assert event.status == "resolved"
    assert _calls_for(calls, rule.name) == []
    assert "恢复通知: 无可用渠道（未绑定或已停用）" in event.dispatch_status


def test_dispatch_exception_does_not_prevent_resolution(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    calls = _capture_dispatch(monkeypatch, raises=True, match=rule.name)
    event = _make_event(
        db, rule=rule, asset=asset, dispatch_status=f"已分发: {channel.name}(OK)"
    )

    events, skipped = alert_service.evaluate_alert_rules(db)

    assert skipped == []  # 恢复通知异常不能把规则标成 skipped
    assert event.status == "resolved"
    assert event.resolved_at is not None
    # 失败结果仍被记录，便于值班人员发现恢复通知未送达
    assert f"恢复通知: {channel.name}(FAIL)" in event.dispatch_status
    assert len(_calls_for(calls, rule.name)) == 1


def test_dispatch_failure_result_still_resolves(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    _capture_dispatch(monkeypatch, result=False)
    event = _make_event(
        db, rule=rule, asset=asset, dispatch_status=f"已分发: {channel.name}(OK)"
    )

    alert_service.evaluate_alert_rules(db)

    assert event.status == "resolved"
    assert f"恢复通知: {channel.name}(FAIL)" in event.dispatch_status


# ---------- 手动关闭 ----------


def test_manual_resolve_sends_notification_with_operator(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    calls = _capture_dispatch(monkeypatch)
    event = _make_event(
        db, rule=rule, asset=asset, dispatch_status=f"已分发: {channel.name}(OK)", status="acknowledged"
    )
    event_id = event.id

    with TestClient(app) as client:
        headers = _admin(client)
        resp = client.post(f"/api/v1/alerts/events/{event_id}/resolve", headers=headers)
    assert resp.status_code == 200, resp.text

    db.expire_all()
    event = db.query(AlertEvent).filter(AlertEvent.id == event_id).one()
    assert event.status == "resolved"
    assert event.resolved_at is not None
    recovery_calls = _calls_for(calls, rule.name)
    assert len(recovery_calls) == 1
    assert recovery_calls[0]["title"] == f"[已恢复] {rule.name} - {asset.hostname}"
    assert "由 admin 手动关闭" in recovery_calls[0]["message"]
    assert f"恢复通知: {channel.name}(OK)" in event.dispatch_status


def test_manual_resolve_skips_when_trigger_never_succeeded(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    calls = _capture_dispatch(monkeypatch)
    event = _make_event(db, rule=rule, asset=asset, dispatch_status="已分发: 仅站内告警")
    event_id = event.id

    with TestClient(app) as client:
        headers = _admin(client)
        resp = client.post(f"/api/v1/alerts/events/{event_id}/resolve", headers=headers)
    assert resp.status_code == 200, resp.text

    db.expire_all()
    event = db.query(AlertEvent).filter(AlertEvent.id == event_id).one()
    assert event.status == "resolved"
    assert _calls_for(calls, rule.name) == []


def test_manual_resolve_dispatch_exception_still_resolves(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    _capture_dispatch(monkeypatch, raises=True)
    event = _make_event(
        db, rule=rule, asset=asset, dispatch_status=f"已分发: {channel.name}(OK)"
    )
    event_id = event.id

    with TestClient(app) as client:
        headers = _admin(client)
        resp = client.post(f"/api/v1/alerts/events/{event_id}/resolve", headers=headers)
    assert resp.status_code == 200, resp.text

    db.expire_all()
    event = db.query(AlertEvent).filter(AlertEvent.id == event_id).one()
    assert event.status == "resolved"


def test_manual_resolve_twice_does_not_duplicate_notification(alert_fixture, monkeypatch):
    db, asset, channel, rule, _marker = alert_fixture
    calls = _capture_dispatch(monkeypatch)
    event = _make_event(
        db, rule=rule, asset=asset, dispatch_status=f"已分发: {channel.name}(OK)"
    )
    event_id = event.id

    with TestClient(app) as client:
        headers = _admin(client)
        assert client.post(f"/api/v1/alerts/events/{event_id}/resolve", headers=headers).status_code == 200
        assert client.post(f"/api/v1/alerts/events/{event_id}/resolve", headers=headers).status_code == 200

    assert len(_calls_for(calls, rule.name)) == 1  # 已 resolved 的事件再次关闭不再重复通知


# ---------- 规则开关 API 字段 ----------


def test_rule_api_roundtrips_notify_on_resolve_and_rejects_null():
    name = _unique("notify-flag")
    with TestClient(app) as client:
        headers = _admin(client)
        created = client.post(
            "/api/v1/alerts/rules",
            headers=headers,
            json={
                "name": name,
                "metric": "cpu_usage",
                "operator": ">=",
                "threshold": 90.0,
                "severity": "warning",
                "enabled": False,
                "notify_on_resolve": False,
                "channel_ids": [],
            },
        )
        assert created.status_code == 200, created.text
        rule_id = created.json()["id"]
        assert created.json()["notify_on_resolve"] is False
        try:
            updated = client.put(
                f"/api/v1/alerts/rules/{rule_id}",
                headers=headers,
                json={"notify_on_resolve": True},
            )
            assert updated.status_code == 200, updated.text
            assert updated.json()["notify_on_resolve"] is True

            rejected = client.put(
                f"/api/v1/alerts/rules/{rule_id}",
                headers=headers,
                json={"notify_on_resolve": None},
            )
            assert rejected.status_code == 422, rejected.text
            assert "不允许为 null" in rejected.text
        finally:
            assert client.delete(f"/api/v1/alerts/rules/{rule_id}", headers=headers).status_code == 200


# ---------- 迁移幂等 ----------


def _migration_engine():
    return create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )


def test_notify_on_resolve_migration_is_idempotent_and_backfills_default():
    engine = _migration_engine()
    with engine.begin() as c:
        c.execute(text("CREATE TABLE metric_snapshots (id INTEGER PRIMARY KEY, asset_id INTEGER)"))
        c.execute(text("CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, module VARCHAR(32), created_at DATETIME)"))
        c.execute(text("CREATE TABLE alert_rules (id INTEGER PRIMARY KEY, name VARCHAR(128))"))
        c.execute(text("INSERT INTO alert_rules (id, name) VALUES (1, 'legacy-rule')"))

    first = run_migrations(engine)
    assert 5 in first
    assert run_migrations(engine) == []  # 连续执行第二次不报错、不重复记录

    with engine.connect() as c:
        assert column_exists(c, "alert_rules", "notify_on_resolve")
        # 历史规则自动补默认值 True
        assert c.execute(text("SELECT notify_on_resolve FROM alert_rules WHERE id=1")).scalar() == 1


def test_duration_and_time_format_chinese():
    assert _format_duration_cn(0) == "0 秒"
    assert _format_duration_cn(59) == "59 秒"
    assert _format_duration_cn(60) == "1 分钟"
    assert _format_duration_cn(3725) == "1 小时 2 分钟 5 秒"
    assert _format_duration_cn(90061) == "1 天 1 小时 1 分钟 1 秒"
    assert _format_utc(None) == "未知"
    assert _format_utc(utc_now()).endswith(" UTC")