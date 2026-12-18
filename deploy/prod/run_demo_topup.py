#!/usr/bin/env python3
"""Upload demo_topup.py to the server, take a fresh pg_dump backup, then run the top-up in a one-off container."""
from __future__ import annotations

import sys
from pathlib import Path

from deploy_standalone import HERE, STAGE, connect, run

REMOTE = f"{STAGE}/demo_topup.py"


def main() -> None:
    c = connect()
    try:
        sftp = c.open_sftp()
        sftp.put(str(HERE / "demo_topup.py"), REMOTE)
        sftp.close()
        run(c, f"ls -la {REMOTE}")
        run(
            c,
            "mkdir -p /root/aether-backups && "
            "cd /opt/aether-ops && set -a && . ./.env && set +a && "
            "docker compose -f docker-compose.yml exec -T db sh -c 'pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" -Fc' "
            "> /root/aether-backups/pre-demo-topup-$(date -u +%Y%m%dT%H%M%SZ).dump && "
            "ls -la /root/aether-backups | tail -5",
        )
        run(
            c,
            "cd /opt/aether-ops && "
            "docker compose -f docker-compose.yml run --rm --no-deps "
            f"-v {REMOTE}:/tmp/demo_topup.py:ro "
            "-e PYTHONPATH=/app -e OPS_ENV=development -e OPS_SEED_DEMO=true "
            "aether-api python /tmp/demo_topup.py 2>&1",
        )
    finally:
        c.close()


if __name__ == "__main__":
    sys.exit(main())

