#!/usr/bin/env python3
"""End-to-end verification of the deployed 6-host standalone topology over real HTTPS.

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

# 1) every host serves its own app + health + auth config
for key, host in HOSTS.items():
    r = client.get(f"https://{host}/health/ready")
    check(f"[{key}] https /health/ready 200", r.status_code == 200 and r.json().get("status") == "ready", r.text[:80])
    r = client.get(f"https://{host}/")
    has_app = r.status_code == 200 and ('id="app"' in r.text or "id='app'" in r.text)
    check(f"[{key}] https home 200 SPA shell", has_app, f"{r.status_code} {r.text[:60]}")
    ch = client.get(f"https://{host}/api/v1/auth/config")
    body = ch.json() if ch.status_code == 200 else {}
    if key == "aam":
        check("[aam] auth config: AAM provider off for own console", body.get("aam_enabled") is False, str(body)[:120])
    else:
        check(
            f"[{key}] auth config: aam_enabled+required, local login off",
            body.get("aam_enabled") is True and body.get("aam_required") is True and body.get("local_login_enabled") is False,
            str(body)[:140],
        )

# 2) old domain redirects to AAM host; plain http redirects to https
r = client.get(f"https://{DOMAIN}/")
loc = r.headers.get("location", "")
check(f"old {DOMAIN} redirects to AAM host", r.status_code in (301, 302, 307, 308) and loc.startswith(f"https://{HOSTS['aam']}"), f"{r.status_code} {loc}")
r2 = client.get(f"http://{DOMAIN}/")
check("http apex redirects to https", r2.status_code in (301, 302, 307, 308) and r2.headers.get("location", "").startswith("https://"), f"{r2.status_code}")

# 3) local password login must be rejected on business subsystem; AAM redirect carries PKCE/state/nonce
r = client.post(f"https://{HOSTS['dev']}/api/v1/auth/login", json={"username": "admin", "password": PASS})
check("[dev] local password login rejected", r.status_code in (400, 403), f"{r.status_code} {r.text[:100]}")

r = client.get(f"https://{HOSTS['dev']}/api/v1/auth/aam/login", params={"next": "/"})
loc = r.headers.get("location", "")
q = parse_qs(urlsplit(loc).query)
check(
    "[dev] aam login redirects to AAM authorize (PKCE S256, state, nonce)",
    r.status_code == 302
    and loc.startswith(f"https://{HOSTS['aam']}/oauth/authorize")
    and q.get("code_challenge_method") == ["S256"]
    and bool(q.get("code_challenge"))
    and bool(q.get("state"))
    and bool(q.get("nonce")),
    f"{r.status_code} {loc[:100]}",
)
authorize_url = loc

# 4) AAM shows HTML login page (no SSO cookie yet)
r = client.get(authorize_url, headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
check(
    "[aam] authorize returns HTML login page (no SSO yet)",
    r.status_code == 200 and "text/html" in r.headers.get("content-type", "") and 'type="password"' in r.text,
    f"{r.status_code} {r.headers.get('content-type')}",
)
form = parse_hidden_inputs(r.text)
form.update({"username": "admin", "password": PASS})
r = client.post(f"https://{HOSTS['aam']}/oauth/authorize", data=form)
loc = r.headers.get("location", "")
set_cookie = " ".join(r.headers.get_list("set-cookie"))
check(
    "[aam] password login issues code and sets aam_sso cookie",
    r.status_code == 302 and loc.startswith(f"https://{HOSTS['dev']}/api/v1/auth/aam/callback") and "aam_sso=" in set_cookie and "HttpOnly" in set_cookie,
    f"{r.status_code} {loc[:100]}",
)

# 5) callback -> session on dev
r = client.get(loc)
loc2 = r.headers.get("location", "")
check(
    "[dev] callback redirects to / with refresh cookie",
    r.status_code in (302, 303) and loc2.endswith("/") and "aether_ops_refresh=" in " ".join(r.headers.get_list("set-cookie")),
    f"{r.status_code} {loc2} {r.headers.get('set-cookie', '')[:80]}",
)
r = client.post(f"https://{HOSTS['dev']}/api/v1/auth/refresh", headers={"Origin": f"https://{HOSTS['dev']}"})
tok = r.json().get("access_token", "") if r.status_code == 200 else ""
user = r.json().get("user", {}) if r.status_code == 200 else {}
check(
    "[dev] refresh returns admin session",
    r.status_code == 200 and bool(tok) and user.get("role") == "admin" and bool(user.get("username")),
    f"{r.status_code} {str(user)[:80]}",
)
dev_headers = {"Authorization": f"Bearer {tok}"}
r = client.get(f"https://{HOSTS['dev']}/api/v1/auth/me", headers=dev_headers)
check("[dev] /auth/me admin", r.status_code == 200 and r.json().get("role") == "admin", f"{r.status_code}")
r = client.get(f"https://{HOSTS['dev']}/api/v1/apps", headers=dev_headers)
check("[dev] /api/v1/apps 200", r.status_code == 200, f"{r.status_code}")

# 6) SSO: audit / infra / obs / itsm authorize with same aam_sso cookie -> direct 302 without login page
tokens = {"dev": dev_headers}
for key in ("audit", "infra", "obs", "itsm"):
    r = client.get(f"https://{HOSTS[key]}/api/v1/auth/aam/login", params={"next": "/"})
    loc = r.headers.get("location", "")
    check(f"[{key}] login redirects to AAM authorize", r.status_code == 302 and loc.startswith(f"https://{HOSTS['aam']}/oauth/authorize"), f"{r.status_code}")
    r = client.get(loc)
    loc2 = r.headers.get("location", "")
    check(
        f"[{key}] AAM auto-approves with SSO cookie (no login page)",
        r.status_code == 302 and loc2.startswith(f"https://{HOSTS[key]}/api/v1/auth/aam/callback"),
        f"{r.status_code} {loc2[:80]}",
    )
    r = client.get(loc2)
    check(f"[{key}] callback establishes local session", r.status_code in (302, 303) and "aether_ops_refresh=" in " ".join(r.headers.get_list("set-cookie")), f"{r.status_code} {r.headers.get('set-cookie', '')[:60]}")
    r = client.post(f"https://{HOSTS[key]}/api/v1/auth/refresh", headers={"Origin": f"https://{HOSTS[key]}"})
    tok = r.json().get("access_token", "") if r.status_code == 200 else ""
    check(f"[{key}] refresh admin token", r.status_code == 200 and bool(tok), f"{r.status_code}")
    tokens[key] = {"Authorization": f"Bearer {tok}"}

for key, path in (
    ("infra", "/api/v1/infra/overview"),
    ("obs", "/api/v1/obs/overview"),
    ("audit", "/api/v1/release-audit/summary"),
    ("dev", "/api/v1/system/capabilities"),
    ("itsm", "/api/v1/itsm/inbox"),
):
    r = client.get(f"https://{HOSTS[key]}{path}", headers=tokens[key])
    check(f"[{key}] {path} 200", r.status_code == 200, f"{r.status_code}")

# 7) app shell chunk deployed (subsystem switcher lives in the lazy view chunk)
r = client.get(f"https://{HOSTS['dev']}/")
assets = re.findall(r'(?:src|href)="(/static/[^"]+\.js)"', r.text)
ok_entry = bool(assets) and all(client.get(f"https://{HOSTS['dev']}{a}").status_code == 200 for a in assets)
check("[dev] entry bundles all 200", ok_entry, str(assets[:3]))

# 8) tampered state: AAM echoes it; relying-party callback must reject the mismatch (no session)
r = client.get(f"https://{HOSTS['obs']}/api/v1/auth/aam/login", params={"next": "/"})
loc = r.headers.get("location", "")
bad = re.sub(r"state=[^&]+", "state=tampered-state", loc)
r = client.get(bad, headers={"Accept": "text/html"})
loc2 = r.headers.get("location", "")
r = client.get(loc2) if r.status_code in (302, 303) and loc2.startswith(f"https://{HOSTS['obs']}/api/v1/auth/aam/callback") else r
no_session = "aether_ops_refresh=" not in " ".join(r.headers.get_list("set-cookie"))
check(
    "[obs] callback rejects tampered state (no session cookie)",
    no_session and (r.status_code in (400, 401, 403) or (r.status_code in (302, 303) and "error" in r.headers.get("location", ""))),
    f"{r.status_code} {r.headers.get('location', '')[:90]}",
)

# 9) logout: local logout + AAM /oauth/logout clears SSO; new authorize shows login page again
r = client.post(f"https://{HOSTS['dev']}/api/v1/auth/logout", headers={**dev_headers, "Origin": f"https://{HOSTS['dev']}"})
check("[dev] logout 200", r.status_code == 200, f"{r.status_code}")
r = client.get(f"https://{HOSTS['aam']}/oauth/logout", params={"post_logout_redirect_uri": f"https://{HOSTS['dev']}/"})
loc = r.headers.get("location", "")
check(
    "[aam] /oauth/logout clears SSO and redirects back",
    r.status_code == 302 and loc == f"https://{HOSTS['dev']}/" and "aam_sso=" in " ".join(r.headers.get_list("set-cookie")),
    f"{r.status_code} {loc} {r.headers.get('set-cookie', '')[:60]}",
)
r = client.get(f"https://{HOSTS['dev']}/api/v1/auth/aam/login", params={"next": "/"})
loc = r.headers.get("location", "")
r = client.get(loc, headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
check("[aam] after logout authorize shows login page again", r.status_code == 200 and 'type="password"' in r.text, f"{r.status_code}")

print(f"\n=== 部署验证结果：{passed} 项通过，{failed} 项失败 ===")
sys.exit(0 if failed == 0 else 1)
