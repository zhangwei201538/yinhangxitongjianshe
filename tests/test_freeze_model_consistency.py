"""D-54: release and infra change-control read paths share one effective freeze decision."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.core.database import Base
from backend.infra_ops.change_control import ChangeControlError, enforce_change_control, window_to_dict
from backend.models.infra_ops import ChangeTicket, ChangeWindow
from backend.models.models import AuditChainHead, AuditLog
from backend.release_audit.freeze import (
    ChangeFreezeError,
    ChangeFreezeWindow,
    ensure_release_window_open,
    freeze_window_to_dict,
)

NOW = datetime(2026, 12, 21, 10, 0, 0)
APPLICATION = "payments"


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(
        engine,
        tables=[
            ChangeFreezeWindow.__table__,
            ChangeWindow.__table__,
            ChangeTicket.__table__,
            AuditLog.__table__,
            AuditChainHead.__table__,
        ],
    )
    with Session(engine) as session:
        yield session
    engine.dispose()


def _release_window(
    db: Session,
    *,
    name: str,
    starts_at: datetime = NOW - timedelta(hours=1),
    ends_at: datetime = NOW + timedelta(hours=1),
    application: str | None = None,
    enabled: bool = True,
) -> ChangeFreezeWindow:
    row = ChangeFreezeWindow(
        name=name,
        reason="D-54 consistency test",
        application=application,
        starts_at=starts_at,
        ends_at=ends_at,
        enabled=enabled,
        created_by="pytest",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _infra_window(
    db: Session,
    *,
    name: str,
    starts_at: datetime = NOW - timedelta(hours=1),
    ends_at: datetime = NOW + timedelta(hours=1),
    scope: str = "all",
    enabled: bool = True,
) -> ChangeWindow:
    row = ChangeWindow(
        name=name,
        reason="D-54 consistency test",
        scope=scope,
        starts_at=starts_at,
        ends_at=ends_at,
        enabled=enabled,
        created_by="pytest",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _decisions(
    db: Session,
    *,
    at: datetime = NOW,
    application: str = APPLICATION,
    scope: str = "infra",
) -> tuple[bool, bool]:
    """Return ``(release_blocked, infra_blocked)`` using each production gate."""
    try:
        ensure_release_window_open(db, application, at=at)
        release_blocked = False
    except ChangeFreezeError:
        release_blocked = True
    try:
        enforce_change_control(
            db,
            username="pytest",
            client_ip="127.0.0.1",
            operation="infra.host.update",
            scope=scope,
            require_ticket=False,
            now=at,
        )
        infra_blocked = False
    except ChangeControlError as exc:
        assert exc.code == "CHANGE_FREEZE_ACTIVE"
        infra_blocked = True
    return release_blocked, infra_blocked


def test_no_window_allows_release_and_infra_change(db):
    assert _decisions(db) == (False, False)


@pytest.mark.parametrize("source", ["release_global_null", "release_global_empty", "infra_all"])
@pytest.mark.parametrize("scope", ["infra", "batch"])
def test_active_global_freeze_in_either_table_blocks_both_gates(db, source, scope):
    if source == "release_global_null":
        _release_window(db, name="release-global-null", application=None)
    elif source == "release_global_empty":
        _release_window(db, name="release-global-empty", application="")
    else:
        _infra_window(db, name="infra-all", scope="all")

    assert _decisions(db, scope=scope) == (True, True)


def test_active_freeze_in_both_tables_still_blocks_both_gates(db):
    _release_window(db, name="release-global")
    _infra_window(db, name="infra-all")
    assert _decisions(db) == (True, True)


@pytest.mark.parametrize("source", ["release", "infra"])
@pytest.mark.parametrize("edge", ["starts_at", "ends_at", "before_start", "after_end"])
def test_half_open_time_boundaries_agree(db, source, edge):
    starts_at = NOW - timedelta(hours=1)
    ends_at = NOW + timedelta(hours=1)
    if source == "release":
        _release_window(db, name=f"release-{edge}", starts_at=starts_at, ends_at=ends_at)
    else:
        _infra_window(db, name=f"infra-{edge}", starts_at=starts_at, ends_at=ends_at)

    expected = {
        "starts_at": (True, True),
        "ends_at": (False, False),
        "before_start": (False, False),
        "after_end": (False, False),
    }
    at = {
        "starts_at": starts_at,
        "ends_at": ends_at,
        "before_start": starts_at - timedelta(seconds=1),
        "after_end": ends_at + timedelta(seconds=1),
    }[edge]
    assert _decisions(db, at=at) == expected[edge]


@pytest.mark.parametrize("source", ["release", "infra"])
def test_disabled_and_future_windows_do_not_freeze_either_gate(db, source):
    factory = _release_window if source == "release" else _infra_window
    factory(db, name=f"{source}-disabled", enabled=False)
    assert _decisions(db) == (False, False)
    db.query(ChangeFreezeWindow).delete()
    db.query(ChangeWindow).delete()
    db.commit()
    factory(
        db,
        name=f"{source}-future",
        starts_at=NOW + timedelta(minutes=5),
        ends_at=NOW + timedelta(minutes=30),
    )
    assert _decisions(db) == (False, False)


@pytest.mark.parametrize("source", ["release", "infra"])
def test_aware_utc_instant_normalizes_to_same_naive_utc_boundary(db, source):
    ends_at = NOW + timedelta(hours=1)
    if source == "release":
        _release_window(db, name="tz-release", ends_at=ends_at)
    else:
        _infra_window(db, name="tz-infra", ends_at=ends_at)
    aware_now = datetime(2026, 12, 21, 11, 0, 0, tzinfo=UTC)
    assert _decisions(db, at=aware_now) == (False, False)


def test_application_scoped_release_freeze_keeps_release_scope(db):
    _release_window(db, name="payments-only", application=APPLICATION)
    # The application-scoped release freeze blocks only that release application;
    # it is not a global freeze for unrelated infra/batch writes.
    assert _decisions(db, application=APPLICATION) == (True, False)
    assert _decisions(db, application="another-app") == (False, False)
    assert _decisions(db, application="another-app", scope="batch") == (False, False)


@pytest.mark.parametrize("scope", ["batch", "infra"])
def test_operation_scoped_infra_freeze_keeps_scope_and_does_not_block_release(db, scope):
    _infra_window(db, name=f"{scope}-only", scope=scope)
    blocked_scope = "infra" if scope == "batch" else "batch"
    assert _decisions(db, scope=scope) == (False, True)
    assert _decisions(db, scope=blocked_scope) == (False, False)
    assert _decisions(db, application="any-application", scope="all") == (False, False)


def test_serializers_and_gate_agree_at_ends_at(db):
    release = _release_window(db, name="serializer-release")
    legacy = _infra_window(db, name="serializer-infra")
    assert _decisions(db, at=NOW) == (True, True)
    assert freeze_window_to_dict(release, at=NOW)["active"] is True
    assert window_to_dict(legacy, now=NOW)["active"] is True
    ends_at = NOW + timedelta(hours=1)
    assert _decisions(db, at=ends_at) == (False, False)
    assert freeze_window_to_dict(release, at=ends_at)["active"] is False
    assert window_to_dict(legacy, now=ends_at)["active"] is False


def test_valid_cr_ticket_exempts_infra_write_but_release_freeze_does_not_accept_it(db):
    _release_window(db, name="release-freeze")
    db.add(
        ChangeTicket(
            ticket_no="CR-D54-001",
            title="approved maintenance",
            scope="all",
            status="approved",
            valid_from=NOW - timedelta(hours=1),
            valid_until=NOW + timedelta(hours=1),
            note="D-54 exemption semantics",
            created_by="pytest",
        )
    )
    db.commit()
    assert _decisions(db) == (True, True)
    used = enforce_change_control(
        db,
        username="pytest",
        client_ip="127.0.0.1",
        operation="infra.host.update",
        scope="infra",
        ticket_no="cr-d54-001",
        require_ticket=False,
        now=NOW,
    )
    assert used == "CR-D54-001"
    with pytest.raises(ChangeFreezeError):
        ensure_release_window_open(db, APPLICATION, at=NOW)
