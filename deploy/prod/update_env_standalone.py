#!/usr/bin/env python3
"""Merge new standalone-topology keys into the existing production /opt/aether-ops/.env.

Existing values (DB/Redis passwords, OPS_SECRET_KEY/DATA_KEY, OPS_ADMIN_PASS, ...) are kept.
New secrets are generated on the host and never printed.
"""
from __future__ import annotations
import os
import re
import secrets
from pathlib import Path

ENV_PATH = Path(os.environ.get("AETHER_ENV_PATH", "/opt/aether-ops/.env"))
DOMAIN = os.environ.get("AETHER_DOMAIN", "").strip().lower()
if not DOMAIN or DOMAIN == "example.invalid" or ".." in DOMAIN or not re.fullmatch(r"[a-z0-9.-]+", DOMAIN):
    raise SystemExit(
        "AETHER_DOMAIN must be set to the real production apex domain (placeholder example.invalid is refused)"
    )
ORIGINS = ",".join(f"https://{k}.{DOMAIN}" for k in ("aam", "dev", "audit", "infra", "obs"))
SET = {
    "OPS_ENV": "production",
    "OPS_SEED_DEMO": "false",
    "OPS_AAM_DEV_AUTO_APPROVE": "false",
    "OPS_CORS_ORIGINS": ORIGINS,
    "OPS_FORWARDED_ALLOW_IPS": "127.0.0.1,172.30.0.0/16",
    "OPS_GATEWAY_FORWARDED_ALLOW_IPS": "127.0.0.1,172.30.0.0/16",
    "OPS_AAM_POST_LOGOUT_REDIRECTS": ORIGINS,
    "OPS_AAM_ALLOWED_EMAIL_DOMAINS": "aether-ops.io,bank.internal,bank.local",
}
GENERATE_IF_ABSENT = ("DEV_AAM_CLIENT_SECRET", "AUDIT_AAM_CLIENT_SECRET", "INFRA_AAM_CLIENT_SECRET", "OBS_AAM_CLIENT_SECRET")

lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
keys = {}
for ln in lines:
    if "=" in ln and not ln.lstrip().startswith("#"):
        k, v = ln.split("=", 1)
        keys[k.strip()] = True

changed = []
out = []
seen = set()
for ln in lines:
    if "=" in ln and not ln.lstrip().startswith("#"):
        k = ln.split("=", 1)[0].strip()
        if k in SET:
            out.append(f"{k}={SET[k]}")
            changed.append(k)
            seen.add(k)
            continue
    out.append(ln)
for k, v in SET.items():
    if k not in seen:
        out.append(f"{k}={v}")
        changed.append(k)
added_secrets = []
for k in GENERATE_IF_ABSENT:
    if k not in keys:
        out.append(f"{k}={secrets.token_hex(24)}")
        added_secrets.append(k)
tmp = ENV_PATH.with_suffix(".env.new")
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    fh.write("\n".join(out) + "\n")
os.fsync(fd) if False else None
os.replace(tmp, ENV_PATH)
os.chmod(ENV_PATH, 0o600)
print("ENV_UPDATED changed=%d (%s) secrets_added=%d (%s)" % (len(changed), ",".join(changed), len(added_secrets), ",".join(added_secrets)))

