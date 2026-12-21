"""Production change-freeze windows and release-window checks (DSH-3)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Integer, String, Text, or_
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.core.database import Base
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.infra_ops import ChangeWindow


class ChangeFreezeError(ValueError):
    """Production deployment is blocked by an active change-freeze window."""


class ChangeFreezeWindow(Base):
    __tablename__ = "change_freeze_windows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # NULL / empty means all applications; otherwise only this release application is frozen.
    application: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)


def normalize_freeze_time(value: datetime) -> datetime:
    """Normalize API datetimes to the naive-UTC convention used by the database."""
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def freeze_window_to_dict(row: ChangeFreezeWindow, *, at: Optional[datetime] = None) -> dict:
    now = normalize_freeze_time(at) if at is not None else utc_now()
    return {
        "id": row.id,
        "name": row.name,
        "reason": row.reason or "",
        "application": row.application or None,
        "starts_at": utc_iso_z(row.starts_at),
        "ends_at": utc_iso_z(row.ends_at),
        "enabled": bool(row.enabled),
        "active": bool(row.enabled and row.starts_at <= now < row.ends_at),
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
    }


def _active_filter(now: datetime, application: Optional[str]):
    scope = [ChangeFreezeWindow.application.is_(None), ChangeFreezeWindow.application == ""]
    app_name = (application or "").strip()
    if app_name:
        scope.append(ChangeFreezeWindow.application == app_name)
    return (
        ChangeFreezeWindow.enabled.is_(True),
        ChangeFreezeWindow.starts_at <= now,
        ChangeFreezeWindow.ends_at > now,
        or_(*scope),
    )


def find_active_freeze_window(
    db: Session,
    *,
    application: Optional[str],
    at: Optional[datetime] = None,
) -> Optional[ChangeFreezeWindow]:
    now = normalize_freeze_time(at) if at is not None else utc_now()
    return (
        db.query(ChangeFreezeWindow)
        .filter(*_active_filter(now, application))
        .order_by(ChangeFreezeWindow.ends_at.asc(), ChangeFreezeWindow.id.asc())
        .first()
    )


def find_effective_release_freeze(
    db: Session,
    *,
    application: str,
    at: Optional[datetime] = None,
) -> Optional[ChangeFreezeWindow | ChangeWindow]:
    """Return the active freeze that should block a production release.

    D-54: release rows remain authoritative for application/global release freezes;
    the legacy infra table's global (``scope='all'``) freeze is also binding.
    The effective window uses the half-open interval ``[starts_at, ends_at)``.
    """
    now = normalize_freeze_time(at) if at is not None else utc_now()
    own = find_active_freeze_window(db, application=application, at=now)
    if own is not None:
        return own
    return (
        db.query(ChangeWindow)
        .filter(
            ChangeWindow.enabled.is_(True),
            ChangeWindow.scope == "all",
            ChangeWindow.starts_at <= now,
            ChangeWindow.ends_at > now,
        )
        .order_by(ChangeWindow.ends_at.asc(), ChangeWindow.id.asc())
        .first()
    )


def find_effective_infra_freeze(
    db: Session,
    *,
    scope: str,
    at: Optional[datetime] = None,
) -> Optional[ChangeWindow | ChangeFreezeWindow]:
    """Return the active freeze that should block an infra/batch high-impact write.

    D-54: the legacy table remains authoritative for ``all|batch|infra`` scoped
    freezes; a global row in the release table is also binding. Application-only
    release freezes do not block unrelated infrastructure writes.
    """
    now = normalize_freeze_time(at) if at is not None else utc_now()
    legacy = (
        db.query(ChangeWindow)
        .filter(
            ChangeWindow.enabled.is_(True),
            ChangeWindow.scope.in_(["all", scope]),
            ChangeWindow.starts_at <= now,
            ChangeWindow.ends_at > now,
        )
        .order_by(ChangeWindow.ends_at.asc(), ChangeWindow.id.asc())
        .first()
    )
    if legacy is not None:
        return legacy
    return (
        db.query(ChangeFreezeWindow)
        .filter(
            ChangeFreezeWindow.enabled.is_(True),
            ChangeFreezeWindow.application.is_(None) | (ChangeFreezeWindow.application == ""),
            ChangeFreezeWindow.starts_at <= now,
            ChangeFreezeWindow.ends_at > now,
        )
        .order_by(ChangeFreezeWindow.ends_at.asc(), ChangeFreezeWindow.id.asc())
        .first()
    )


def ensure_release_window_open(db: Session, application: str, *, at: Optional[datetime] = None) -> None:
    """Raise when a production release falls inside either effective freeze source (D-54)."""
    window = find_effective_release_freeze(db, application=application, at=at)
    if window is None:
        return
    if isinstance(window, ChangeFreezeWindow):
        scope = f"应用 {window.application}" if window.application else "全局"
    else:
        scope = "全局（基础设施变更控制）"
    raise ChangeFreezeError(
        f"当前处于变更封板期（{window.name}，{scope}，截止 {utc_iso_z(window.ends_at)}），禁止生产发布"
    )


def list_freeze_windows(
    db: Session,
    *,
    application: Optional[str] = None,
    active_only: bool = False,
    at: Optional[datetime] = None,
) -> list[ChangeFreezeWindow]:
    query = db.query(ChangeFreezeWindow)
    if application:
        query = query.filter(
            or_(
                ChangeFreezeWindow.application.is_(None),
                ChangeFreezeWindow.application == "",
                ChangeFreezeWindow.application == application,
            )
        )
    if active_only:
        now = normalize_freeze_time(at) if at is not None else utc_now()
        query = query.filter(*_active_filter(now, application))
    return query.order_by(ChangeFreezeWindow.starts_at.desc(), ChangeFreezeWindow.id.desc()).all()


def create_freeze_window(
    db: Session,
    *,
    name: str,
    reason: str,
    starts_at: datetime,
    ends_at: datetime,
    application: Optional[str],
    created_by: str,
) -> ChangeFreezeWindow:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("name 不能为空")
    if len(clean_name) > 160:
        raise ValueError("name 长度不能超过 160")
    starts = normalize_freeze_time(starts_at)
    ends = normalize_freeze_time(ends_at)
    if starts >= ends:
        raise ValueError("starts_at 必须早于 ends_at")
    clean_app = (application or "").strip() or None
    if clean_app and len(clean_app) > 128:
        raise ValueError("application 长度不能超过 128")
    row = ChangeFreezeWindow(
        name=clean_name,
        reason=str(reason or "").strip()[:2000],
        application=clean_app,
        starts_at=starts,
        ends_at=ends,
        enabled=True,
        created_by=str(created_by or "system")[:64],
        created_at=utc_now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def disable_freeze_window(db: Session, window_id: int) -> Optional[ChangeFreezeWindow]:
    row = db.get(ChangeFreezeWindow, window_id)
    if row is None:
        return None
    if row.enabled:
        row.enabled = False
        db.commit()
        db.refresh(row)
    return row
