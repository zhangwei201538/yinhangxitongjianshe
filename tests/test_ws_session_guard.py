import asyncio
import uuid

import pytest

from backend.core.config import settings
from backend.core.database import SessionLocal, init_db
from backend.core.security import (
    bump_user_security_epoch,
    current_user_security_epoch,
    hash_password,
    password_fingerprint,
    revoke_session,
)
from backend.models.models import User
from backend.services.ws_registry import WSConnection, registry
from backend.services.ws_session import SessionGuard


@pytest.fixture(autouse=True)
def _schema_ready():
    init_db()


def _mk_user(db, role="operator", active=True):
    username = f"guard{uuid.uuid4().hex[:8]}"
    user = User(
        username=username,
        password_hash=hash_password("Guard-pass1"),
        full_name=username,
        role=role,
        is_active=active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _record(user, **overrides):
    values = dict(
        sid=f"sid-{uuid.uuid4().hex}",
        username=user.username,
        required_role="operator",
        role=user.role,
        epoch=current_user_security_epoch(user.username),
        pv=password_fingerprint(user.password_hash),
        websocket=None,
        loop=None,
        asset_auth_type="simulated",
    )
    values.update(overrides)
    return WSConnection(**values)


def test_guard_detects_out_of_band_active_password_and_role_changes():
    db = SessionLocal()
    try:
        user = _mk_user(db, role="admin")
        record = _record(user)
        guard = SessionGuard(record)
        assert guard.full_check() is None

        user.is_active = False
        db.commit()
        assert guard.full_check() == "账号已被禁用或删除"

        user.is_active = True
        user.password_hash = hash_password("Changed-pass2")
        db.commit()
        assert guard.full_check() == "密码已变更，会话已失效"

        user.password_hash = hash_password("Guard-pass1")
        db.commit()
        # Re-aligned fingerprint: isolate the role check from a password-change signal.
        record.pv = password_fingerprint(user.password_hash)
        user.role = "viewer"
        db.commit()
        assert guard.full_check() == "角色权限不足，会话已失效"
    finally:
        db.query(User).filter(User.username == user.username).delete()
        db.commit()
        db.close()


def test_guard_local_asset_requires_admin_and_global_switch(monkeypatch):
    db = SessionLocal()
    try:
        user = _mk_user(db, role="operator")
        record = _record(user, asset_auth_type="local")
        guard = SessionGuard(record)

        assert guard.full_check() == "本机执行需要 admin 角色，会话已失效"

        user.role = "admin"
        db.commit()
        monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", False)
        assert guard.full_check() == "本机执行已被全局禁用，会话已失效"

        monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", True)
        db.refresh(user)
        assert guard.full_check() is None
    finally:
        db.query(User).filter(User.username == user.username).delete()
        db.commit()
        db.close()


def test_guard_cheap_path_uses_shared_session_and_epoch():
    db = SessionLocal()
    try:
        user = _mk_user(db, role="operator")
        record = _record(user)
        guard = SessionGuard(record)

        assert guard.cheap_failure() is None
        bump_user_security_epoch(user.username)
        assert "账号密码或权限已变更" in (guard.cheap_failure() or "")

        revoke_session(record.sid)
        assert "已在别处登出" in (guard.cheap_failure() or "")
    finally:
        db.query(User).filter(User.username == user.username).delete()
        db.commit()
        db.close()


def test_registry_prunes_closed_loops_before_listing_and_closing():
    async def scenario():
        db = SessionLocal()
        stale_loop = asyncio.new_event_loop()
        stale_loop.close()
        try:
            user = _mk_user(db, role="admin")
            stale = _record(user, sid="shared-session", loop=stale_loop, asset_id=1)
            live = _record(user, sid="shared-session", loop=asyncio.get_running_loop(), asset_id=1)
            registry.register(stale)
            registry.register(live)
            try:
                rows = registry.list_active(ssh_only=True)
                assert [row["session_id"] for row in rows] == ["shared-session"]
                assert rows[0]["connected_at"] == live.connected_at
                assert registry.active_count() == 1
                assert registry.close_sid("shared-session", "test close") == 1
                assert live.closing is True
                assert stale.closing is False
            finally:
                registry.unregister(stale)
                registry.unregister(live)
        finally:
            db.query(User).filter(User.username == user.username).delete()
            db.commit()
            db.close()

    asyncio.run(scenario())
