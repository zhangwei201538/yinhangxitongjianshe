"""On-call roster routes for the observability and collaboration router."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.models.models import User
from backend.models.obs_collab import (
    ObsOncallShift,
)
from backend.obs_collab.routes.common import WEEKDAY_LABELS, _audit
from backend.obs_collab.routes.schemas import OncallUpdate
from backend.obs_collab.routes.serializers import _serialize_oncall

router = APIRouter()


# On-call roster
# ---------------------------------------------------------------------------


@router.get("/oncall")
def list_oncall(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    rows = db.query(ObsOncallShift).order_by(ObsOncallShift.shift_date.asc()).all()
    return [_serialize_oncall(r) for r in rows]


@router.put("/oncall/{shift_date}")
def upsert_oncall(
    shift_date: str,
    payload: OncallUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        day = datetime.strptime(shift_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="值班日期格式应为 YYYY-MM-DD") from exc
    row = db.query(ObsOncallShift).filter(ObsOncallShift.shift_date == shift_date).first()
    created = row is None
    if row is None:
        row = ObsOncallShift(shift_date=shift_date, day_label=WEEKDAY_LABELS[day.weekday()])
        db.add(row)
    row.primary_name = payload.primary_name.strip()
    row.secondary_name = payload.secondary_name.strip()
    row.manager_name = payload.manager_name.strip()
    row.phone_masked = payload.phone_masked.strip()
    row.changed = True
    row.change_note = payload.change_note.strip()
    row.changed_by = user.username
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "UPDATE_ONCALL",
        row.shift_date,
        (
            f"{'新增' if created else '换班'}：主值班={row.primary_name}，"
            f"备值班={row.secondary_name}，备注={row.change_note}"
            f"，值班经理={row.manager_name}"
        ),
    )
    return _serialize_oncall(row)
