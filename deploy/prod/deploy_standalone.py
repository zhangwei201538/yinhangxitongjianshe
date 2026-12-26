#!/usr/bin/env python3
"""In-place deploy of the standalone 6-subsystem stack to a production host.

Usage:
  AETHER_HOST=<ip-or-dns> AETHER_HOST_FP=SHA256:... AETHER_DOMAIN=<apex> AETHER_SHA=<short-sha> \
      AETHER_PASSWORD_FILE=<path> python deploy_standalone.py preflight|backup|upload|switch|caddy|verify

Password is read from the one-time file and never printed.
The host key fingerprint is pinned via AETHER_HOST_FP and checked before authentication.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shlex
import sys
from pathlib import Path

import paramiko

HERE = Path(__file__).resolve().parent
HOST = os.environ.get("AETHER_HOST", "").strip()
PORT = int(os.environ.get("AETHER_PORT", "22"))
USER = os.environ.get("AETHER_USER", "root")
PASSWORD_FILE = Path(os.environ.get("AETHER_PASSWORD_FILE", str(Path.home() / ".ssh" / "ops_center_once.txt")))
EXPECTED_FP = os.environ.get("AETHER_HOST_FP", "").strip()
DOMAIN = os.environ.get("AETHER_DOMAIN", "").strip()
SHA = os.environ.get("AETHER_SHA", "WORKTREE").strip()
STAGE = os.environ.get("AETHER_STAGE", "/root/aether-standalone-upload")
TARBALL = f"aether-main-{SHA}.tar.gz"
UPLOADS = {
    HERE / TARBALL: f"{STAGE}/{TARBALL}",
    HERE / f"docker-compose.prod.{SHA}.yml": f"{STAGE}/docker-compose.prod.yml",
    HERE / "update_env_standalone.py": f"{STAGE}/update_env_standalone.py",
    HERE / "Caddyfile.new": f"{STAGE}/Caddyfile.new",
    HERE / "verify_standalone_https.py": f"{STAGE}/verify_standalone_https.py",
}
QSTAGE = shlex.quote(STAGE)


def _fingerprint(key) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


class _PinnedHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    """Verify the pinned fingerprint before any credentials are sent."""

    def __init__(self, expected: str) -> None:
        self.expected = expected

    def missing_host_key(self, client, hostname, key) -> None:
        fp = _fingerprint(key)
        status = "MATCH" if fp == self.expected else "CHANGED"
        print(f"[hostkey] {key.get_name()} {fp} -> {status}")
        if fp != self.expected:
            raise paramiko.SSHException("host key fingerprint mismatch; aborting before authentication")


def connect() -> paramiko.SSHClient:
    if not HOST or HOST == "example.invalid":
        raise SystemExit("AETHER_HOST is required")
    if not EXPECTED_FP.startswith("SHA256:"):
        raise SystemExit("AETHER_HOST_FP is required (pinned SHA256:... host key fingerprint)")
    if not DOMAIN or DOMAIN == "example.invalid":
        raise SystemExit("AETHER_DOMAIN is required")
    if not PASSWORD_FILE.is_file():
        raise SystemExit(f"password file not found: {PASSWORD_FILE}")
    pw = PASSWORD_FILE.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    if not pw:
        raise SystemExit("password file is empty")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(_PinnedHostKeyPolicy(EXPECTED_FP))
    client.connect(
        HOST,
        port=PORT,
        username=USER,
        password=pw,
        timeout=25,
        banner_timeout=25,
        auth_timeout=30,
        allow_agent=False,
        look_for_keys=False,
    )
    client.get_transport().set_keepalive(15)
    return client


def run(client: paramiko.SSHClient, cmd: str, *, timeout: float = 1800, label: str | None = None) -> int:
    print(f"\n$ {label or cmd}")
    ch = client.get_transport().open_session()
    ch.settimeout(timeout)
    ch.exec_command("bash -lc " + shlex.quote("set -euo pipefail\n" + cmd))
    while True:
        if ch.recv_ready():
            data = ch.recv(65536)
            if data:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
        elif ch.exit_status_ready():
            while ch.recv_ready():
                data = ch.recv(65536)
                sys.stdout.buffer.write(data)
            break
        else:
            ch.status_event.wait(0.2)
    code = ch.recv_exit_status()
    print(f"[exit {code}]")
    if code != 0:
        raise SystemExit(f"remote command failed ({code}): {label or cmd}")
    return code


def step_preflight(c: paramiko.SSHClient) -> None:
    run(
        c,
        "hostname; . /etc/os-release; echo $PRETTY_NAME; docker --version; docker compose version; caddy version; ufw status | head -3; df -h / | tail -1; free -m | sed -n '1,2p'",
    )
    run(c, "ls -la /opt/aether-ops | head -25")
    run(c, "cd /opt/aether-ops && docker compose ps 2>&1 | head -16")
    run(c, "docker images --format '{{.Repository}}:{{.Tag}} {{.Size}}' | head -12")


def step_backup(c: paramiko.SSHClient) -> None:
    script = (
        "set -euo pipefail; umask 077; ts=$(date -u +%Y%m%dT%H%M%SZ); "
        "BK=/root/aether-pre-standalone-$ts; TMP=/root/.aether-pre-standalone-$ts.$$.tmp; "
        'test ! -e "$BK"; mkdir -p "$TMP"; chmod 700 "$TMP"; '
        'tar -czf "$TMP/opt-aether-ops.tgz" -C /opt aether-ops; '
        'if test -f /etc/caddy/Caddyfile; then cp /etc/caddy/Caddyfile "$TMP/Caddyfile.before"; fi; '
        'docker exec aether-db sh -c \'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump --format=custom --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"\' > "$TMP/database.dump"; '
        'docker exec -i aether-db pg_restore --list < "$TMP/database.dump" > /dev/null; '
        "image=$(docker inspect --format '{{.Image}}' aether-infra-ops); "
        "docker run --rm --volumes-from aether-infra-ops:ro --workdir /app/data --entrypoint tar "
        '"$image" -czf - uploads recordings/ssh compliance_archives > "$TMP/persistent-files.tgz"; '
        'tar -tzf "$TMP/persistent-files.tgz" > /dev/null; '
        "docker run --rm --volumes-from aether-redis:ro --workdir /data --entrypoint tar "
        '"$image" -czf - . > "$TMP/redis-data.tgz"; '
        'tar -tzf "$TMP/redis-data.tgz" > /dev/null; '
        "docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' > \"$TMP/images.before.txt\"; "
        'ufw status verbose > "$TMP/ufw.before.txt"; '
        '(cd "$TMP" && sha256sum database.dump persistent-files.tgz redis-data.tgz opt-aether-ops.tgz > SHA256SUMS && sha256sum -c SHA256SUMS); '
        'mv "$TMP" "$BK"; ls -la "$BK"; echo BACKUP_DIR="$BK"'
    )
    run(c, script, label="atomic backup of database, all persistent volumes and configuration")


def step_upload(c: paramiko.SSHClient) -> None:
    run(c, f"mkdir -p {STAGE} && chmod 700 {STAGE}")
    sftp = c.open_sftp()
    for local, remote in UPLOADS.items():
        print(f"[upload] {local.name} -> {remote} ({local.stat().st_size} bytes)")
        sftp.put(str(local), remote)
    sftp.close()


def step_switch(c: paramiko.SSHClient) -> None:
    script = (
        "set -euo pipefail\n"
        "cd /opt/aether-ops\n"
        "rm -rf /tmp/aether-new && mkdir -p /tmp/aether-new\n"
        f"tar -xzf {shlex.quote(f'{STAGE}/{TARBALL}')} -C /tmp/aether-new\n"
        "find /opt/aether-ops -mindepth 1 -maxdepth 1 ! -name .env ! -name data -exec rm -rf {} +\n"
        "cp -a /tmp/aether-new/. /opt/aether-ops/\n"
        f"cp {QSTAGE}/docker-compose.prod.yml /opt/aether-ops/docker-compose.prod.yml\n"
        f"cp {QSTAGE}/docker-compose.prod.yml /opt/aether-ops/docker-compose.yml\n"
        f"AETHER_DOMAIN={shlex.quote(DOMAIN)} python3 {QSTAGE}/update_env_standalone.py\n"
        "docker compose -f docker-compose.yml config -q && echo COMPOSE_CONFIG_OK\n"
    )
    run(c, script, label="replace source + prod compose + .env merge")
    run(
        c,
        "cd /opt/aether-ops && docker compose -f docker-compose.yml build",
        timeout=3600,
        label="docker compose build (server-side)",
    )
    run(
        c,
        "cd /opt/aether-ops && docker compose -f docker-compose.yml up -d --remove-orphans",
        timeout=900,
        label="docker compose up -d",
    )
    run(c, "cd /opt/aether-ops && docker compose ps", timeout=120)


def step_caddy(c: paramiko.SSHClient) -> None:
    script = (
        "set -euo pipefail; "
        f"caddy validate --config {QSTAGE}/Caddyfile.new; "
        f"cp /etc/caddy/Caddyfile {QSTAGE}/Caddyfile.before.reload; "
        f"install -m 0644 {QSTAGE}/Caddyfile.new /etc/caddy/.Caddyfile.aether-new; "
        "mv /etc/caddy/.Caddyfile.aether-new /etc/caddy/Caddyfile; "
        "if ! systemctl reload caddy || ! systemctl is-active --quiet caddy; then "
        f"install -m 0644 {QSTAGE}/Caddyfile.before.reload /etc/caddy/.Caddyfile.aether-rollback; "
        "mv /etc/caddy/.Caddyfile.aether-rollback /etc/caddy/Caddyfile; "
        "systemctl reload caddy; systemctl is-active --quiet caddy; exit 1; fi"
    )
    run(c, script, label="validate, atomically install and reload Caddy with rollback")


def step_verify(c: paramiko.SSHClient) -> None:
    run(c, "docker network inspect aether-ops-net -f 'subnet={{range .IPAM.Config}}{{.Subnet}} gw={{.Gateway}}{{end}}'")
    run(
        c,
        "set -euo pipefail; failures=0; "
        "for p in 8181 8182 8183 8184 8185 8186; do "
        'if ! body=$(curl -fsS -m 5 "http://127.0.0.1:$p/health/ready"); then '
        'echo "port $p readiness transport FAILED"; failures=$((failures+1)); continue; fi; '
        'if ! printf \'%s\' "$body" | grep -Eq \'"status"[[:space:]]*:[[:space:]]*"ready"\'; then '
        'echo "port $p readiness body FAILED: $body"; failures=$((failures+1)); fi; done; '
        'test "$failures" -eq 0 || { echo "readiness failures=$failures"; exit 1; }',
    )
    run(c, "docker ps --format '{{.Names}}\t{{.Status}}' | sort")
    run(
        c,
        "docker ps -a --filter name=aether-aam-clients-sync --format '{{.Status}}'; docker logs aether-aam-clients-sync 2>&1 | tail -4",
    )
    run(
        c,
        f'set -a; . /opt/aether-ops/.env; set +a; ADMIN_PASS="$OPS_ADMIN_PASS" AETHER_DOMAIN={shlex.quote(DOMAIN)} python3 {QSTAGE}/verify_standalone_https.py',
        timeout=300,
        label="strict public HTTPS topology verifier",
    )


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "preflight"
    steps = {
        "preflight": step_preflight,
        "backup": step_backup,
        "upload": step_upload,
        "switch": step_switch,
        "caddy": step_caddy,
        "verify": step_verify,
    }
    if action not in steps:
        raise SystemExit(f"usage: deploy_standalone.py [{'|'.join(steps)}]")
    cli = connect()
    try:
        steps[action](cli)
    finally:
        cli.close()
