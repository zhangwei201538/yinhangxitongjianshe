"""Verify the AAM hash-chained audit log integrity. Exit code 0 if valid, 1 if broken."""
from __future__ import annotations

import json
import sys

from backend.aam_portal.service import verify_aam_audit_chain
from backend.core.database import SessionLocal


def main() -> int:
    db = SessionLocal()
    try:
        result = verify_aam_audit_chain(db)
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
