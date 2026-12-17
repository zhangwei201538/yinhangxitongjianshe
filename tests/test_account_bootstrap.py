import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.config import settings
from backend.core.database import Base, get_db
from backend.core.security import hash_password, issue_user_token, password_fingerprint, verify_password
from backend.main import app
from backend.models.models import AuditLog, User
import backend.models.models  # noqa: F401 - populate metadata
from backend.services.account_bootstrap import AccountBootstrapError, bootstrap_account_security


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _mk_user(db, username: str, password: str, role: str, active: bool = True) -> User:
    user = User(
        username=username,
        password_hash=hash_password(password),
        full_name=username,
        role=role,
        email=f"{username}@example.test",
        is_active=active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_non_demo_fresh_db_creates_only_admin(monkeypatch, db):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Strong-Pass")

    result = bootstrap_account_security(db)
    admin = db.query(User).filter(User.username == settings.DEFAULT_ADMIN_USER).one()
    assert result.admin_created is True
    assert admin.role == "admin"
    assert verify_password("Adm1n-Strong-Pass", admin.password_hash)
    assert db.query(User).filter(User.username == "sre_ops").count() == 0


def test_non_demo_missing_admin_password_refuses_startup(monkeypatch, db):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "")

    with pytest.raises(AccountBootstrapError) as exc:
        bootstrap_account_security(db)
    message = str(exc.value)
    assert "OPS_ADMIN_PASS" in message
    assert "环境变量" in message
    assert "拒绝" in message


def test_existing_default_admin_without_configured_password_refuses_startup(monkeypatch, db):
    _mk_user(db, settings.DEFAULT_ADMIN_USER, "admin123", "admin")
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "")

    with pytest.raises(AccountBootstrapError) as exc:
        bootstrap_account_security(db)
    assert "弱口令" in str(exc.value)


def test_existing_secure_admin_without_configured_password_is_allowed(monkeypatch, db):
    _mk_user(db, settings.DEFAULT_ADMIN_USER, "Already-Secure-Pass1", "admin")
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "")

    result = bootstrap_account_security(db)
    admin = db.query(User).filter(User.username == settings.DEFAULT_ADMIN_USER).one()
    assert result.admin_rotated is False
    assert verify_password("Already-Secure-Pass1", admin.password_hash)


def test_default_credentials_are_rotated_and_legacy_operator_disabled_idempotently(monkeypatch, db):
    admin = _mk_user(db, settings.DEFAULT_ADMIN_USER, "admin123", "admin")
    operator = _mk_user(db, "sre_ops", "Legacy-Operator-Pass1", "operator")
    old_token = issue_user_token(admin, "session-before-rotation")
    old_pv = password_fingerprint(admin.password_hash)

    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "N3w-Admin-Pass1")

    first = bootstrap_account_security(db)
    assert first.admin_rotated is True
    assert first.operator_disabled is True

    db.refresh(admin)
    db.refresh(operator)
    assert verify_password("admin123", admin.password_hash) is False
    assert verify_password("N3w-Admin-Pass1", admin.password_hash) is True
    assert password_fingerprint(admin.password_hash) != old_pv
    assert operator.is_active is False

    actions = {row.action for row in db.query(AuditLog).all()}
    assert "SECURITY_ROTATE_DEFAULT_ADMIN_PASSWORD" in actions
    assert "SECURITY_DISABLE_LEGACY_DEMO_OPERATOR" in actions

    # The token minted before rotation carries the old pv and is consequently invalid.
    from backend.core.security import decode_access_token

    payload = decode_access_token(old_token)
    assert payload is not None
    assert payload["pv"] != password_fingerprint(admin.password_hash)

    audit_count = db.query(AuditLog).count()
    second = bootstrap_account_security(db)
    assert second.admin_rotated is False
    assert second.operator_disabled is False
    assert db.query(AuditLog).count() == audit_count
    assert operator.is_active is False


def test_manual_admin_is_untouched_and_legacy_shared_operator_is_disabled(monkeypatch, db):
    admin = _mk_user(db, settings.DEFAULT_ADMIN_USER, "Manual-Admin-Pass1", "admin")
    operator = _mk_user(db, "sre_ops", "Manual-Operator-Pass1", "operator")
    real_operator = _mk_user(db, "real_ops", "Real-Operator-Pass1", "operator")
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Different-Admin-Pass2")

    result = bootstrap_account_security(db)
    db.refresh(admin)
    db.refresh(operator)
    assert result.admin_rotated is False
    assert result.operator_disabled is True
    assert verify_password("Manual-Admin-Pass1", admin.password_hash)
    assert operator.is_active is False
    assert real_operator.is_active is True
    assert verify_password("Real-Operator-Pass1", real_operator.password_hash)
    assert db.query(AuditLog).filter(AuditLog.action == "SECURITY_DISABLE_LEGACY_DEMO_OPERATOR").count() == 1


def test_seed_demo_never_creates_fixed_weak_accounts(monkeypatch, db):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Str0ng-Pass1")

    result = bootstrap_account_security(db)
    admin = db.query(User).filter(User.username == settings.DEFAULT_ADMIN_USER).one()
    assert result.admin_created is True
    assert verify_password("Adm1n-Str0ng-Pass1", admin.password_hash)
    assert db.query(User).filter(User.username == "sre_ops").count() == 0
    assert db.query(User).count() == 1

    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "")
    db.query(User).delete()
    db.commit()
    with pytest.raises(AccountBootstrapError):
        bootstrap_account_security(db)


def test_lifespan_propagates_account_bootstrap_error(monkeypatch):
    """A missing admin password must abort application startup, not be swallowed."""
    import backend.main as main

    def _boom(_db):
        raise AccountBootstrapError("非演示模式启动被拒绝：未设置 OPS_ADMIN_PASS")

    monkeypatch.setattr(main, "seed_initial_data", _boom)
    with pytest.raises(AccountBootstrapError):
        with TestClient(app):
            pass


def test_rotation_invalidates_old_login_and_accepts_new_password(monkeypatch, db):
    admin = _mk_user(db, settings.DEFAULT_ADMIN_USER, "admin123", "admin")
    old_token = issue_user_token(admin, "session-before-rotation")
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "N3w-Admin-Pass1")
    bootstrap_account_security(db)

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)
    try:
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401
        assert client.post(
            "/api/v1/auth/login",
            json={"username": settings.DEFAULT_ADMIN_USER, "password": "admin123"},
        ).status_code == 401
        login = client.post(
            "/api/v1/auth/login",
            json={"username": settings.DEFAULT_ADMIN_USER, "password": "N3w-Admin-Pass1"},
        )
        assert login.status_code == 200, login.text
        assert client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {login.json()['access_token']}"},
        ).status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)
