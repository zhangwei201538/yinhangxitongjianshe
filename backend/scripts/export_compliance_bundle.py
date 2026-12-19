"""CLI: export or verify a WORM compliance evidence bundle.

Examples:
    python -m backend.scripts.export_compliance_bundle --start 2026-12-01 --end 2026-12-20 --output bundle.zip
    python -m backend.scripts.export_compliance_bundle --verify bundle.zip
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Optional, Sequence

from backend.core.config import settings
from backend.core.database import init_db
from backend.release_audit.compliance_bundle import (
    default_bundle_filename,
    export_compliance_bundle,
    verify_compliance_bundle,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AETHER-OPS WORM 合规归档包导出与 SHA-256 完整性校验")
    parser.add_argument("--start", help="开始时间（ISO-8601，默认结束时间前 30 天）")
    parser.add_argument("--end", help="结束时间（ISO-8601，默认当前 UTC）")
    parser.add_argument("--output", help="导出 zip 输出路径（默认写入 COMPLIANCE_ARCHIVE_DIR）")
    parser.add_argument("--verify", metavar="ZIP", help="只校验已有归档包，不执行导出")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.verify:
        result = verify_compliance_bundle(args.verify)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    if not args.start or not args.end:
        now = datetime.now(UTC).replace(tzinfo=None)
        args.end = args.end or now.isoformat() + "Z"
        args.start = args.start or (now.replace(microsecond=0) - timedelta(days=30)).isoformat() + "Z"
    output = Path(args.output) if args.output else Path(settings.COMPLIANCE_ARCHIVE_DIR) / default_bundle_filename()
    init_db()
    from backend.core.database import SessionLocal

    with SessionLocal() as db:
        manifest = export_compliance_bundle(db=db, start=args.start, end=args.end, output_path=output)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
