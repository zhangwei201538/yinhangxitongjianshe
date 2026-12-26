#!/usr/bin/env python3
"""Verify the demo dataset is visible through the deployed HTTPS APIs (via real AAM SSO login).

Admin password comes from the ADMIN_PASS environment variable (never printed).
"""
from __future__ import annotations

import os
import re
import sys
from urllib.parse import parse_qs, urlsplit

import httpx

DOMAIN = os.environ.get("AETHER_DOMAIN", "").strip().lower()
if not DOMAIN:
    print("AETHER_DOMAIN env is required")
    sys.exit(2)
HOSTS = {
    "aam": f"aam.{DOMAIN}",
    "dev": f"dev.{DOMAIN}",
    "audit": f"audit.{DOMAIN}",
    "infra": f"infra.{DOMAIN}",
    "obs": f"obs.{DOMAIN}",
    "itsm": f"itsm.{DOMAIN}",
}
DEMO_HOSTS = [
    "control-plane-local",
    "k8s-master-sh-01",
    "k8s-worker-sh-02",
    "gpu-infer-bj-01",
    "gpu-train-bj-02",
    "db-pg-primary-01",
    "db-redis-cluster-02",
    "edge-gw-sz-01",
    "iot-hardware-gw-03",
    "backup-nas-hz-01",
]
PASS = os.environ.get("ADMIN_PASS", "")
if not PASS:
    print("ADMIN_PASS env is required")
    sys.exit(2)

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"[PASS] {name}")
    else:
        failed += 1
        print(f"[FAIL] {name} {detail}")


def parse_hidden_inputs(html: str) -> dict:
    out = {}
    for tag in re.findall(r"<input\b[^>]*>", html, re.I):
        if 'type="hidden"' not in tag and "type='hidden'" not in tag:
            continue
        m_name = re.search(r'name=["\']([^"\']+)["\']', tag)
        m_val = re.search(r'value=["\']([^"\']*)["\']', tag)
        if m_name:
            out[m_name.group(1)] = m_val.group(1) if m_val else ""
    return out


client = httpx.Client(trust_env=False, timeout=25.0, follow_redirects=False, verify=True)


def login(key: str) -> dict:
    r = client.get(f"https://{HOSTS[key]}/api/v1/auth/aam/login", params={"next": "/"})
    loc = r.headers.get("location", "")
    r = client.get(loc, headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
    if r.status_code == 200 and 'type="password"' in r.text:
        form = parse_hidden_inputs(r.text)
        form.update({"username": "admin", "password": PASS})
        r = client.post(f"https://{HOSTS['aam']}/oauth/authorize", data=form)
        loc = r.headers.get("location", "")
    else:
        loc = r.headers.get("location", "")
        # SSO cookie already present: authorize redirects straight to callback.
        if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
            loc = r.headers.get("location", "")
    r = client.get(loc)
    r = client.post(f"https://{HOSTS[key]}/api/v1/auth/refresh", headers={"Origin": f"https://{HOSTS[key]}"})
    tok = r.json().get("access_token", "") if r.status_code == 200 else ""
    return {"Authorization": f"Bearer {tok}"} if tok else {}


# dev host login (password form -> sets aam_sso cookie)
dev = login("dev")
check("[dev] login ok", bool(dev), "")

r = client.get(f"https://{HOSTS['dev']}/api/v1/apps", headers=dev)
apps_body = r.json() if r.status_code == 200 else None
apps_list = apps_body if isinstance(apps_body, list) else (apps_body or {}).get("items", [])
app_codes = {a.get("code") for a in apps_list if isinstance(a, dict)}
check(
    "[dev] applications include user app boke + seeded apps",
    r.status_code == 200 and "boke" in app_codes and len(apps_list) >= 3,
    f"status={r.status_code} codes={sorted(c for c in app_codes if c)[:10]}",
)

infra = login("infra")
r = client.get(f"https://{HOSTS['infra']}/api/v1/cmdb/assets", headers=infra)
assets = r.json() if r.status_code == 200 else []
assets_list = assets if isinstance(assets, list) else assets.get("items", [])
asset_hosts = {a.get("hostname") for a in assets_list if isinstance(a, dict)}
missing = [h for h in DEMO_HOSTS if h not in asset_hosts]
check(
    "[infra] cmdb assets: user aws asset preserved + 10 demo nodes",
    r.status_code == 200 and "aws" in asset_hosts and not missing,
    f"status={r.status_code} count={len(assets_list)} missing={missing}",
)

obs = login("obs")
r = client.get(f"https://{HOSTS['obs']}/api/v1/alerts/rules", headers=obs)
rules = r.json() if r.status_code == 200 else []
check("[obs] alert rules = 5", r.status_code == 200 and isinstance(rules, list) and len(rules) == 5, f"{r.status_code} {len(rules) if isinstance(rules, list) else rules}")

r = client.get(f"https://{HOSTS['obs']}/api/v1/alerts/channels", headers=obs)
channels = r.json() if r.status_code == 200 else []
check("[obs] notification channels = 4", r.status_code == 200 and isinstance(channels, list) and len(channels) == 4, f"{r.status_code} {len(channels) if isinstance(channels, list) else channels}")

r = client.get(f"https://{HOSTS['obs']}/api/v1/alerts/events", headers=obs)
events = r.json() if r.status_code == 200 else []
events_list = events if isinstance(events, list) else events.get("items", [])
event_hosts = {e.get("hostname") for e in events_list if isinstance(e, dict)}
check(
    "[obs] alert events include seeded demo events (gpu/k8s/nas) and engine evaluations",
    r.status_code == 200
    and len(events_list) >= 3
    and {"gpu-train-bj-02", "k8s-worker-sh-02", "backup-nas-hz-01"} <= event_hosts,
    f"{r.status_code} count={len(events_list)} hosts={sorted(h for h in event_hosts if h)}",
)

r = client.get(f"https://{HOSTS['obs']}/api/v1/observability/logs", params={"limit": 100}, headers=obs)
logs = r.json() if r.status_code == 200 else []
check("[obs] system logs >= 8", r.status_code == 200 and isinstance(logs, list) and len(logs) >= 8, f"{r.status_code} {len(logs) if isinstance(logs, list) else str(logs)[:60]}")

r = client.get(f"https://{HOSTS['obs']}/api/v1/dashboard/overview", headers=obs)
ov = r.json() if r.status_code == 200 else {}
total_nodes = int((ov.get("kpis") or {}).get("total_nodes", 0) or 0)
check("[obs] dashboard overview kpis.total_nodes = 11", r.status_code == 200 and total_nodes == 11, f"{r.status_code} total_nodes={total_nodes}")

r = client.get(f"https://{HOSTS['obs']}/api/v1/obs/overview", headers=obs)
check("[obs] obs overview 200", r.status_code == 200, f"{r.status_code}")

r = client.get(f"https://{HOSTS['audit']}/api/v1/release-audit/summary", headers=login("audit"))
check("[audit] release-audit summary 200", r.status_code == 200, f"{r.status_code}")

itsm = login("itsm")
r = client.get(f"https://{HOSTS['itsm']}/api/v1/itsm/inbox", headers=itsm)
check("[itsm] ITSM host login and shared inbox 200", bool(itsm) and r.status_code == 200, f"{r.status_code}")

print(f"\n=== 演示数据验证结果：{passed} 项通过，{failed} 项失败 ===")
sys.exit(0 if failed == 0 else 1)
