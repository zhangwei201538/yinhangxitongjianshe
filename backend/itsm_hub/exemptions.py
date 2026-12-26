"""Formal emergency-exemption validation shared by ITSM and production gates."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.itsm_hub.models import ChangeRequest, EmergencyExemption


def find_valid_emergency_exemption(
    db: Session,
    change: ChangeRequest,
    *,
    now: Optional[datetime] = None,
) -> Optional[EmergencyExemption]:
    """Return only a formal, active, unexpired exemption bound by number and ticket.

    The legacy text on ``ChangeRequest`` is a lookup key, never an approval by itself.
    In particular, this function neither creates nor promotes an exemption row.
    """
    exemption_no = (change.emergency_exemption_no or "").strip()
    if not exemption_no:
        return None
    current = now or utc_now()
    return (
        db.query(EmergencyExemption)
        .filter(
            EmergencyExemption.exemption_no == exemption_no,
            EmergencyExemption.ticket_id == change.id,
            EmergencyExemption.status == "active",
            EmergencyExemption.expires_at > current,
        )
        .first()
    )
