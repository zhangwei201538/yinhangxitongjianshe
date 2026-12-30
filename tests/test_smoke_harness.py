"""用内存 MockTransport 验证 deploy/smoke_subsystems.py 的完整 SSO 流程判定逻辑。"""

import argparse
import json
import secrets as pysecrets
from urllib.parse import parse_qs, urlencode

import httpx


def _load_smoke():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "smoke_under_test", Path(__file__).resolve().parent.parent / "deploy" / "smoke_subsystems.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _make_fake_stack(*, itsm_root_status: int = 200):
    state = {"states": {}, "codes": {}, "revoked": set(), "refresh": {}, "aam_active": True}
    key_by_host = {
        "aam.localhost:8181": "aam",
        "dev.localhost:8182": "dev",
        "audit.localhost:8183": "audit",
        "infra.localhost:8184": "infra",
        "obs.localhost:8185": "obs",
        "itsm.localhost:8186": "itsm",
    }
    origins = {k: f"http://{h}" for h, k in key_by_host.items()}
    client_to_key = {
        "bank-dev-release-hub": "dev",
        "bank-release-audit": "audit",
        "bank-infra-ops": "infra",
        "bank-observability-collab": "obs",
        "bank-itsm-service-hub": "itsm",
    }
    user = {"id": 7, "username": "aam_admin_hash", "full_name": "系统管理员", "role": "admin", "is_active": True}

    def json_resp(status, data, headers=None):
        return httpx.Response(status, json=data, headers=headers or {})

    def issue_code(query, key):
        code = "code-" + pysecrets.token_hex(8)
        state["codes"][code] = {
            "key": key,
            "state": query.get("state", [""])[0],
            "challenge": query.get("code_challenge", [""])[0],
        }
        redirect = query["redirect_uri"][0]
        sep = "&" if "?" in redirect else "?"
        return redirect + sep + urlencode({"code": code, "state": query.get("state", [""])[0]})

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.headers.get("host", "")
        key = key_by_host.get(host)
        if key is None:
            return json_resp(404, {"detail": "unknown host"})
        path = request.url.path
        query = parse_qs(request.url.query.decode())
        cookie = request.headers.get("cookie", "")
        body_text = request.content.decode("utf-8", "ignore") if request.method == "POST" else ""
        form = (
            {k: v[0] for k, v in parse_qs(body_text).items()}
            if body_text and "json" not in request.headers.get("content-type", "")
            else {}
        )
        if body_text and "json" in request.headers.get("content-type", ""):
            try:
                json.loads(body_text)
            except Exception:
                pass
        origin = origins[key]
        if path == "/health":
            return json_resp(
                200,
                {
                    "status": "ok",
                    "service": {
                        "aam": "bank-aam-portal",
                        "dev": "bank-dev-release-hub",
                        "audit": "bank-release-audit",
                        "infra": "bank-infra-ops",
                        "obs": "bank-observability-collab",
                        "itsm": "bank-itsm-service-hub",
                    }[key],
                },
            )
        if path == "/":
            if key == "itsm" and itsm_root_status != 200:
                return json_resp(itsm_root_status, {"detail": "ITSM frontend dist missing"})
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                content=f'<!doctype html><div id="app"></div><script src="/static/assets/index-{key}.js"></script>',
            )
        if path.startswith("/static/assets/"):
            return httpx.Response(
                200, headers={"content-type": "application/javascript"}, content=f"window.__app='{key}'"
            )
        if path == "/api/v1/auth/config":
            if key == "aam":
                return json_resp(200, {"aam_enabled": False})
            return json_resp(200, {"aam_enabled": True, "aam_required": True, "local_login_enabled": False})
        if path == "/api/v1/auth/me":
            auth = request.headers.get("authorization", "")
            expected = f"Bearer access-{key}"
            if auth == expected and f"access-{key}" not in state["revoked"]:
                return json_resp(200, user)
            return json_resp(401, {"detail": "未认证"})
        if path in ("/api/v1/infra/overview", "/api/v1/obs/overview", "/api/v1/itsm/inbox"):
            auth = request.headers.get("authorization", "")
            return json_resp(200 if auth == f"Bearer access-{key}" else 401, {"ok": True})
        if path == "/api/v1/auth/aam/login":
            state_value = pysecrets.token_urlsafe(24)
            challenge = pysecrets.token_urlsafe(24)
            client_id = {
                "dev": "bank-dev-release-hub",
                "audit": "bank-release-audit",
                "infra": "bank-infra-ops",
                "obs": "bank-observability-collab",
                "itsm": "bank-itsm-service-hub",
            }[key]
            state["states"][state_value] = {"key": key, "client_id": client_id}
            redirect_uri = f"{origin}/api/v1/auth/aam/callback"
            params = urlencode(
                {
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "scope": "openid profile email roles",
                    "state": state_value,
                    "nonce": "n-" + state_value[:8],
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
            headers = {
                "location": f"http://aam.localhost:8181/oauth/authorize?{params}",
                "set-cookie": f"aether_ops_aam_state={state_value}; Path=/api/v1/auth/aam; HttpOnly; SameSite=Lax",
            }
            return httpx.Response(302, headers=headers)
        if key == "aam" and path == "/oauth/authorize" and request.method == "GET":
            logged_in = "aam_sso=valid-sso" in cookie
            if logged_in and query.get("prompt") != ["login"]:
                return httpx.Response(
                    302, headers={"location": issue_code(query, client_to_key[query["client_id"][0]])}
                )
            html = (
                "<!doctype html><html><body><form method='post' action='/oauth/authorize'>"
                "<input name='username'><input type='password' name='password'></form></body></html>"
            )
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=html)
        if key == "aam" and path == "/oauth/authorize" and request.method == "POST":
            if form.get("username") != "admin" or form.get("password") != "admin123":
                return httpx.Response(
                    401, headers={"content-type": "text/html; charset=utf-8"}, content="<form>用户名或密码错误</form>"
                )
            merged = {k: [v] for k, v in form.items()}
            location = issue_code(merged, client_to_key[merged["client_id"][0]])
            return httpx.Response(
                302, headers={"location": location, "set-cookie": "aam_sso=valid-sso; Path=/; HttpOnly; SameSite=Lax"}
            )
        if key != "aam" and path == "/api/v1/auth/aam/callback":
            returned_state = query.get("state", [""])[0]
            st_cookie_ok = f"aether_ops_aam_state={returned_state}" in cookie
            if not st_cookie_ok:
                return httpx.Response(
                    303,
                    headers={
                        "location": "/?aam_error=aam_state_invalid",
                        "set-cookie": "aether_ops_aam_state=; Max-Age=0; Path=/api/v1/auth/aam",
                    },
                )
            code = query.get("code", [""])[0]
            record = state["codes"].pop(code, None)
            headers = {"set-cookie": "aether_ops_aam_state=; Max-Age=0; Path=/api/v1/auth/aam"}
            if record is None or record["key"] != key or record["state"] != returned_state:
                headers["location"] = "/?aam_error=aam_token_failed"
                return httpx.Response(303, headers=headers)
            state["refresh"][key] = "refresh-" + key
            headers["location"] = "/"
            headers["set-cookie"] = (
                "aether_ops_aam_state=; Max-Age=0; Path=/api/v1/auth/aam\n"
                + f"aether_ops_refresh=refresh-{key}; Path=/; HttpOnly; SameSite=Lax"
            )
            # httpx Response headers cannot carry newline-separated set-cookie; use list via Headers.
            return httpx.Response(
                303,
                headers=[
                    ("location", "/"),
                    ("set-cookie", "aether_ops_aam_state=; Max-Age=0; Path=/api/v1/auth/aam"),
                    ("set-cookie", f"aether_ops_refresh=refresh-{key}; Path=/; HttpOnly; SameSite=Lax"),
                ],
            )
        if key != "aam" and path == "/api/v1/auth/refresh" and request.method == "POST":
            if not state["aam_active"] or f"aether_ops_refresh=refresh-{key}" not in cookie:
                return json_resp(401, {"detail": "no refresh"})
            return json_resp(
                200,
                {"access_token": f"access-{key}", "user": user},
                headers={"set-cookie": f"aether_ops_refresh=refresh-{key}; Path=/; HttpOnly; SameSite=Lax"},
            )
        if key != "aam" and path == "/api/v1/auth/logout" and request.method == "POST":
            auth = request.headers.get("authorization", "")
            if auth:
                state["revoked"].add(auth.replace("Bearer ", ""))
            state["refresh"].pop(key, None)
            return json_resp(
                200,
                {"status": "logged_out"},
                headers={"set-cookie": "aether_ops_refresh=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax"},
            )
        if key == "aam" and path == "/oauth/logout":
            state["aam_active"] = False
            target = query.get("post_logout_redirect_uri", [""])[0]
            allowed = tuple(origins.values())
            location = target if target.startswith(allowed) else origins["aam"] + "/"
            return httpx.Response(
                302, headers={"location": location, "set-cookie": "aam_sso=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax"}
            )
        return json_resp(404, {"detail": "not found", "path": path, "method": request.method})

    return handler


def test_smoke_script_full_password_sso_flow_passes_against_contract_mock(monkeypatch, capsys):
    smoke = _load_smoke()
    real_client = httpx.Client
    handler = _make_fake_stack()
    monkeypatch.setattr(
        smoke.httpx,
        "Client",
        lambda **kw: real_client(
            transport=httpx.MockTransport(handler),
            timeout=kw.get("timeout"),
            follow_redirects=kw.get("follow_redirects", False),
            trust_env=kw.get("trust_env", False),
        ),
    )
    args = argparse.Namespace(
        local=True, gateway="", port_base=8181, admin_user="admin", admin_pass="admin123", auto_approve=False
    )
    code = smoke.run(args)
    assert code == 0
    output = capsys.readouterr().out
    assert "6 个已交付子系统首页资源引用互不相同" in output
    assert "0 项延后" in output


def test_smoke_requires_an_explicit_password(monkeypatch, capsys):
    smoke = _load_smoke()
    monkeypatch.delenv("OPS_ADMIN_PASS", raising=False)
    args = argparse.Namespace(
        local=True, gateway="", port_base=8181, admin_user="admin", admin_pass="", auto_approve=False
    )
    assert smoke.run(args) == 2
    assert "需要管理员口令" in capsys.readouterr().err


def test_smoke_defers_only_missing_itsm_spa_and_still_checks_itsm_backend(monkeypatch, capsys):
    smoke = _load_smoke()
    real_client = httpx.Client
    handler = _make_fake_stack(itsm_root_status=503)
    monkeypatch.setattr(
        smoke.httpx,
        "Client",
        lambda **kw: real_client(
            transport=httpx.MockTransport(handler),
            timeout=kw.get("timeout"),
            follow_redirects=kw.get("follow_redirects", False),
            trust_env=kw.get("trust_env", False),
        ),
    )
    args = argparse.Namespace(
        local=True, gateway="", port_base=8181, admin_user="admin", admin_pass="admin123", auto_approve=False
    )
    assert smoke.run(args) == 0
    output = capsys.readouterr().out
    assert "[PASS] health http://itsm.localhost:8186/health" in output
    assert "[itsm] /auth/config 强制 AAM 且禁用本地口令" in output
    assert "[itsm] 业务接口 /api/v1/itsm/inbox 携带 token 可访问" in output
    assert "[DEFERRED] 独立首页 http://itsm.localhost:8186/" in output
    assert "[PASS] 独立首页 http://itsm.localhost:8186/" not in output
    assert "5 个已交付子系统首页资源引用互不相同" in output
    assert "1 项延后（已披露）" in output
    assert "[FAIL]" not in output


def test_smoke_only_allows_deferral_for_itsm_503_not_for_broken_spa(monkeypatch, capsys):
    smoke = _load_smoke()
    real_client = httpx.Client
    handler = _make_fake_stack(itsm_root_status=404)
    monkeypatch.setattr(
        smoke.httpx,
        "Client",
        lambda **kw: real_client(
            transport=httpx.MockTransport(handler),
            timeout=kw.get("timeout"),
            follow_redirects=kw.get("follow_redirects", False),
            trust_env=kw.get("trust_env", False),
        ),
    )
    args = argparse.Namespace(
        local=True, gateway="", port_base=8181, admin_user="admin", admin_pass="admin123", auto_approve=False
    )
    assert smoke.run(args) == 1
    output = capsys.readouterr().out
    assert "[FAIL] 独立首页 http://itsm.localhost:8186/" in output
    assert "[DEFERRED] 独立首页 http://itsm.localhost:8186/" not in output
