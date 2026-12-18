"""Verify the tamper-evident audit hash chain. Exit 0 when valid, 1 on first break."""

from __future__ import annotations

import json
import sys


def main() -> int:
    from backend.core.database import SessionLocal
    from backend.services.audit_service import verify_audit_chain

    db = SessionLocal()
    try:
        result = verify_audit_chain(db)
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False))
    if not result["ok"]:
        print(f"audit chain broken at id={result['first_break_id']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
