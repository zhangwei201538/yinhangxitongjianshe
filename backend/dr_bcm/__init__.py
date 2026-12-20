"""Business Continuity & Chaos DR Center (DR/BCM) standalone subsystem base.

D-35: models in ``backend.dr_bcm.models``, domain rules in ``backend.dr_bcm.service``
and the REST router in ``backend.dr_bcm.router`` (mounted at ``/api/v1/dr-bcm``).
"""
from backend.dr_bcm.service import collect_dr_bcm_compliance

__all__ = ["collect_dr_bcm_compliance"]
