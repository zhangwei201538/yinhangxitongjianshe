#!/usr/bin/env python3
"""In-place deploy of the standalone 5-subsystem stack to a production host.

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
import time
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
}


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
    client.connect(HOST, port=PORT, username=USER, password=pw, timeout=25, banner_timeout=25, auth_timeout=30, allow_agent=False, look_for_keys=False)
    client.get_transport().set_keepalive(15)
    return client


def run(client: paramiko.SSHClient, cmd: str, *, timeout: float = 1800, label: str | None = None) -> int:
    print(f"\n$ {label or cmd}")
    ch = client.get_transport().open_session()
    ch.settimeout(timeout)
    ch.exec_command(cmd)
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
    run(c, "hostname; . /etc/os-release; echo $PRETTY_NAME; docker --version; docker compose version; caddy version; ufw status | head -3; df -h / | tail -1; free -m | sed -n '1,2p'")
    run(c, "ls -la /opt/aether-ops | head -25")
    run(c, "cd /opt/aether-ops && docker compose ps 2>&1 | head -16")
    run(c, "docker images --format '{{.Repository}}:{{.Tag}} {{.Size}}' | head -12")


def step_backup(c: paramiko.SSHClient) -> None:
    script = (
        "set -e; ts=$(date -u +%Y%m%dT%H%M%SZ); BK=/root/aether-pre-standalone-$ts; mkdir -p $BK; chmod 700 $BK; "
        "tar -czf $BK/opt-aether-ops.tgz -C /opt aether-ops; "
        "cp /etc/caddy/Caddyfile $BK/Caddyfile.before; "
        "docker exec aether-db sh -c 'pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\"' | gzip > $BK/db.sql.gz; "
        "docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' > $BK/images.before.txt; "
        "ufw status verbose > $BK/ufw.before.txt; "
        "ls -la $BK; echo BACKUP_DIR=$BK"
    )
    run(c, script, label="backup /opt/aether-ops + pg_dump + caddyfile")


def step_upload(c: paramiko.SSHClient) -> None:
    run(c, f"mkdir -p {STAGE} && chmod 700 {STAGE}")
    sftp = c.open_sftp()
    for local, remote in UPLOADS.items():
        print(f"[upload] {local.name} -> {remote} ({local.stat().st_size} bytes)")
        sftp.put(str(local), remote)
    sftp.close()


def step_switch(c: paramiko.SSHClient) -> None:
    script = (
        "set -e\n"
        "cd /opt/aether-ops\n"
        "rm -rf /tmp/aether-new && mkdir -p /tmp/aether-new\n"
        f"tar -xzf {STAGE}/{TARBALL} -C /tmp/aether-new\n"
        "find /opt/aether-ops -mindepth 1 -maxdepth 1 ! -name .env ! -name data -exec rm -rf {} +\n"
        "cp -a /tmp/aether-new/. /opt/aether-ops/\n"
        "cp /root/aether-standalone-upload/docker-compose.prod.yml /opt/aether-ops/docker-compose.prod.yml\n"
        "cp /root/aether-standalone-upload/docker-compose.prod.yml /opt/aether-ops/docker-compose.yml\n"
        f"AETHER_DOMAIN={shlex.quote(DOMAIN)} python3 {STAGE}/update_env_standalone.py\n"
        "docker compose -f docker-compose.yml config -q && echo COMPOSE_CONFIG_OK\n"
    )
    run(c, script, label="replace source + prod compose + .env merge")
    run(c, "cd /opt/aether-ops && docker compose -f docker-compose.yml build", timeout=3600, label="docker compose build (server-side)")
    run(c, "cd /opt/aether-ops && docker compose -f docker-compose.yml up -d --remove-orphans", timeout=900, label="docker compose up -d")
    run(c, "cd /opt/aether-ops && docker compose ps", timeout=120)


def step_caddy(c: paramiko.SSHClient) -> None:
    script = (
        "set -e; cp /etc/caddy/Caddyfile /root/aether-standalone-upload/Caddyfile.before.reload; "
        "cp /root/aether-standalone-upload/Caddyfile.new /etc/caddy/Caddyfile; "
        "caddy validate --config /etc/caddy/Caddyfile; systemctl reload caddy; systemctl is-active caddy"
    )
    run(c, script, label="update Caddyfile and reload caddy")


def step_verify(c: paramiko.SSHClient) -> None:
    run(c, "docker network inspect aether-ops-net -f 'subnet={{range .IPAM.Config}}{{.Subnet}} gw={{.Gateway}}{{end}}' 2>&1; "
           "for p in 8000 8181 8182 8183 8184 8185; do printf 'port %s: ' $p; curl -s -m 5 http://127.0.0.1:$p/health/ready || echo FAIL; echo; done")
    run(c, "docker ps --format '{{.Names}}\t{{.Status}}' | sort")
    run(c, "docker ps -a --filter name=aether-aam-clients-sync --format '{{.Status}}'; docker logs aether-aam-clients-sync 2>&1 | tail -4")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "preflight"
    steps = {"preflight": step_preflight, "backup": step_backup, "upload": step_upload,
             "switch": step_switch, "caddy": step_caddy, "verify": step_verify}
    if action not in steps:
        raise SystemExit(f"usage: deploy_standalone.py [{'|'.join(steps)}]")
    cli = connect()
    try:
        steps[action](cli)
    finally:
        cli.close()

