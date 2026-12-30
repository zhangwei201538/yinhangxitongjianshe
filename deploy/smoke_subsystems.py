#!/usr/bin/env python3
"""6 套独立子系统 + AAM 单点登录端到端冒烟测试（Docker 网关 或 本地六进程）。

用法：
  python deploy/smoke_subsystems.py --local --admin-pass '<LOCAL_ADMIN_PASS>'
  python deploy/smoke_subsystems.py --gateway http://127.0.0.1 --admin-pass '<OPS_ADMIN_PASS>'
  python deploy/smoke_subsystems.py --local --auto-approve   # 仅当 AAM 显式开启 OPS_AAM_DEV_AUTO_APPROVE=true

覆盖：
  1. 6 个子系统 /health 健康检查；已交付根页面各自返回本系统独立前端与资源引用；
     反重力尚未交付 ITSM 前端时，仅 ITSM 的 SPA 页面/资源检查显式记为 deferred，
     其 health、auth、SSO 与其余全部检查照常执行且不放宽；
  2. 未登录访问各业务子系统 /api/v1/auth/me → 401，/auth/config 强制 AAM 且禁用本地口令；
  3. 完整 SSO：dev 登录 → AAM HTML 登录页 → admin 账号密码登录 → 回调 → refresh → me(admin)；
     同一个 AAM 会话 Cookie 访问 audit / infra / obs / itsm 的 authorize → 直接 302 签发 code（免密）；
  4. 篡改 state / code → 错误重定向且不产生新会话；
  5. 业务子系统退出登录清本域 Cookie 并吊销 access token；AAM /oauth/logout 清 SSO Cookie 后
     再次 authorize 回到 HTML 登录页。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx

APP_DEFS: list[dict[str, Any]] = [
    {"key": "aam", "host": "aam.localhost", "port": 8181, "compose": "aam-portal", "service": "bank-aam-portal"},
    {"key": "dev", "host": "dev.localhost", "port": 8182, "compose": "dev-release-hub", "service": "bank-dev-release-hub"},
    {"key": "audit", "host": "audit.localhost", "port": 8183, "compose": "release-audit", "service": "bank-release-audit"},
    {"key": "infra", "host": "infra.localhost", "port": 8184, "compose": "infra-ops", "service": "bank-infra-ops", "api_probe": "/api/v1/infra/overview"},
    {"key": "obs", "host": "obs.localhost", "port": 8185, "compose": "obs-collab", "service": "bank-observability-collab", "api_probe": "/api/v1/obs/overview"},
    {"key": "itsm", "host": "itsm.localhost", "port": 8186, "compose": "itsm-hub", "service": "bank-itsm-service-hub", "api_probe": "/api/v1/itsm/inbox"},
]
BUSINESS_KEYS = ("dev", "audit", "infra", "obs", "itsm")


class OriginCookieJar:
    """Cookie 仅按 origin 的 host[:port] 隔离（host-only，与浏览器行为一致）。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def update(self, response: httpx.Response) -> None:
        for raw in response.headers.get_list("set-cookie"):
            parsed = SimpleCookie()
            try:
                parsed.load(raw)
            except Exception:
                continue
            for name, morsel in parsed.items():
                max_age = str(morsel.get("max-age", "") or "")
                if max_age in ("0", "-1") or morsel.value in ("", '""'):
                    self.store.pop(name, None)
                else:
                    self.store[name] = morsel.value

    def header(self) -> str:
        return "; ".join(f"{name}={value}" for name, value in self.store.items())


class SubsystemClient:
    """支持 --gateway（Host 头路由）与 --local（host:port 直连 127.0.0.1）两种拓扑。"""

    def __init__(self, gateway: str | None, local: bool, local_port_base: int = 8181, timeout: float = 20.0) -> None:
        self.gateway = (gateway or "").rstrip("/")
        self.local = local
        self.local_port_base = local_port_base
        self.http = httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)
        self.jars: dict[str, OriginCookieJar] = {}
        self.by_host = {app["host"]: app for app in APP_DEFS}
        if local:
            self.by_netloc = {f"{app['host']}:{local_port_base + i}": app for i, app in enumerate(APP_DEFS)}
        else:
            self.by_netloc = {app["host"]: app for app in APP_DEFS}

    def origin(self, app: dict[str, Any]) -> str:
        if self.local:
            return f"http://{app['host']}:{self.local_port_base + self._index(app)}"
        return f"http://{app['host']}"

    @staticmethod
    def _index(app: dict[str, Any]) -> int:
        return APP_DEFS.index(app)

    def jar(self, netloc: str) -> OriginCookieJar:
        return self.jars.setdefault(netloc, OriginCookieJar())

    def absolute(self, current_origin: str, location: str) -> str:
        return urljoin(current_origin + "/", location)

    def send(self, origin: str, method: str, target: str, **kwargs: Any) -> httpx.Response:
        url = target if target.startswith(("http://", "https://")) else urljoin(origin + "/", target.lstrip("/"))
        parts = urlsplit(url)
        netloc = parts.netloc
        app = self.by_netloc.get(netloc)
        if app is None:
            raise ValueError(f"未知子系统 origin：{url}")
        if self.local:
            connect = f"http://127.0.0.1:{parts.port or 80}"
        else:
            connect = self.gateway
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Host"] = netloc
        headers.setdefault("User-Agent", "aether-subsystems-smoke/2.0")
        headers.setdefault("Accept", "*/*")
        cookie = self.jar(netloc).header()
        if cookie:
            headers["Cookie"] = cookie
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        response = self.http.request(method, connect + path, headers=headers, **kwargs)
        self.jar(netloc).update(response)
        return response

    def close(self) -> None:
        self.http.close()


class Checker:
    def __init__(self) -> None:
        self.passed = 0
        self.failed: list[str] = []
        self.deferred: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        if ok:
            self.passed += 1
            print(f"[PASS] {name}")
        else:
            text = f"{name} {detail}".strip()
            self.failed.append(text)
            print(f"[FAIL] {text}")
        return ok

    def defer(self, name: str, detail: str = "") -> None:
        """Record an explicitly disclosed cross-line pending artifact; never a pass."""
        text = f"{name} {detail}".strip()
        self.deferred.append(text)
        print(f"[DEFERRED] {text}")


def _json(resp: httpx.Response) -> dict[str, Any]:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def check_health_and_pages(client: SubsystemClient, checker: Checker) -> None:
    signatures: list[tuple[str, tuple[str, ...]]] = []
    deferred_keys: set[str] = set()
    for app in APP_DEFS:
        origin = client.origin(app)
        health = client.send(origin, "GET", "/health")
        payload = _json(health)
        checker.check(
            f"health {origin}/health",
            health.status_code == 200 and payload.get("status") in ("ok", "healthy") and payload.get("service") == app["service"],
            f"status={health.status_code} body={health.text[:160]}",
        )
        page = client.send(origin, "GET", "/", headers={"Accept": "text/html"})
        html = page.text
        if app["key"] == "itsm" and page.status_code == 503:
            deferred_keys.add(app["key"])
            checker.defer(
                f"独立首页 {origin}/",
                "反重力 ITSM 前端 dist 尚未交付；宿主诚实返回 503，SPA 页面与资源检查按 D-89 任务书延后并披露",
            )
            continue
        assets = re.findall(r'''(?:src|href)=["'](/static/assets/[^"']+)["']''', html)
        is_html = "text/html" in page.headers.get("content-type", "")
        checker.check(
            f"独立首页 {origin}/",
            page.status_code == 200 and is_html and 'id="app"' in html and len(assets) >= 1,
            f"status={page.status_code} assets={len(assets)} content-type={page.headers.get('content-type')}",
        )
        signatures.append((app["key"], tuple(assets)))
        if assets:
            asset = client.send(origin, "GET", assets[0])
            checker.check(
                f"首页资源 {origin}{assets[0]}",
                asset.status_code == 200 and "text/html" not in asset.headers.get("content-type", ""),
                f"status={asset.status_code} content-type={asset.headers.get('content-type')}",
            )
    unique = len({sig for _, sig in signatures if sig})
    expected_unique = len(APP_DEFS) - len(deferred_keys)
    checker.check(
        f"{expected_unique} 个已交付子系统首页资源引用互不相同",
        unique == expected_unique,
        f"unique={unique} expected={expected_unique} signatures={[len(sig) for _, sig in signatures]}",
    )


def check_auth_config_and_unauthenticated(client: SubsystemClient, checker: Checker) -> None:
    for app in APP_DEFS:
        if app["key"] not in BUSINESS_KEYS:
            continue
        origin = client.origin(app)
        anon = client.send(origin, "GET", "/api/v1/auth/me")
        checker.check(f"[{app['key']}] 未登录访问 /api/v1/auth/me → 401", anon.status_code == 401, f"status={anon.status_code}")
        config = _json(client.send(origin, "GET", "/api/v1/auth/config"))
        checker.check(
            f"[{app['key']}] /auth/config 强制 AAM 且禁用本地口令",
            config.get("aam_enabled") is True and config.get("aam_required") is True and config.get("local_login_enabled") is False,
            f"config={config}",
        )
        probe = app.get("api_probe")
        if probe:
            resp = client.send(origin, "GET", probe)
            checker.check(f"[{app['key']}] 业务接口 {probe} 未登录 → 401", resp.status_code == 401, f"status={resp.status_code}")


def _authorize_url_from_login(client: SubsystemClient, checker: Checker, app: dict[str, Any]) -> str | None:
    origin = client.origin(app)
    start = client.send(origin, "GET", "/api/v1/auth/aam/login?next=/", headers={"Accept": "text/html"})
    location = start.headers.get("location", "")
    absolute = client.absolute(origin, location) if location else ""
    parsed = urlsplit(absolute)
    query = parse_qs(parsed.query)
    aam_origin = client.origin(APP_DEFS[0])
    ok = (
        start.status_code == 302
        and absolute.startswith(aam_origin + "/oauth/authorize")
        and query.get("response_type") == ["code"]
        and query.get("code_challenge_method") == ["S256"]
        and bool(query.get("code_challenge"))
        and bool(query.get("state"))
        and bool(query.get("nonce"))
    )
    checker.check(
        f"[{app['key']}] 登录跳转 AAM authorize（PKCE S256 / state / nonce）",
        ok,
        f"status={start.status_code} location={location[:180]}",
    )
    return absolute if ok else None


def _sso_login(
    client: SubsystemClient,
    checker: Checker,
    app: dict[str, Any],
    admin_user: str,
    admin_pass: str,
    *,
    expect_login_page: bool,
    auto_approve: bool = False,
) -> str | None:
    label = app["key"]
    origin = client.origin(app)
    aam_origin = client.origin(APP_DEFS[0])
    authorize_url = _authorize_url_from_login(client, checker, app)
    if not authorize_url:
        return None
    if auto_approve:
        sep = "&" if "?" in authorize_url else "?"
        authorize_url = authorize_url + sep + urlencode({"auto_approve": "true", "username": admin_user, "role": "admin"})
    browser_headers = {"Accept": "text/html,application/xhtml+xml"}
    if expect_login_page:
        login_page = client.send(aam_origin, "GET", authorize_url, headers=browser_headers)
        html = login_page.text.lower()
        ok_page = login_page.status_code == 200 and "text/html" in login_page.headers.get("content-type", "") and "password" in html and "<form" in html
        if not checker.check(f"[{label}] AAM 无 SSO 会话返回 HTML 登录页", ok_page, f"status={login_page.status_code} type={login_page.headers.get('content-type')}"):
            return None
        parsed = urlsplit(authorize_url)
        form = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
        form["username"] = admin_user
        form["password"] = admin_pass
        post = client.send(
            aam_origin, "POST", "/oauth/authorize", data=form,
            headers={"Accept": "text/html", "Content-Type": "application/x-www-form-urlencoded", "Origin": aam_origin},
        )
        if not checker.check(f"[{label}] AAM 校验 users 密码并签发授权码", post.status_code in (302, 303) and bool(post.headers.get("location")), f"status={post.status_code} body={post.text[:160]}"):
            return None
        callback = client.absolute(aam_origin, post.headers["location"])
    else:
        authorize = client.send(aam_origin, "GET", authorize_url, headers=browser_headers)
        location = authorize.headers.get("location", "")
        direct = authorize.status_code in (302, 303) and "code=" in location and "text/html" not in authorize.headers.get("content-type", "")
        if not checker.check(f"[{label}] 同一 AAM Cookie 免密直接 302 签发 code", direct, f"status={authorize.status_code} type={authorize.headers.get('content-type')}"):
            return None
        callback = client.absolute(aam_origin, location)

    callback_parts = urlsplit(callback)
    checker.check(
        f"[{label}] 授权码回跳本系统 callback",
        callback_parts.netloc == urlsplit(origin).netloc and callback_parts.path == "/api/v1/auth/aam/callback" and "code" in parse_qs(callback_parts.query),
        f"callback={callback[:160]}",
    )
    callback_resp = client.send(origin, "GET", callback)
    final_location = callback_resp.headers.get("location", "")
    final_abs = client.absolute(origin, final_location) if final_location else ""
    ok_callback = (
        callback_resp.status_code in (302, 303)
        and "aam_error" not in final_location
        and urlsplit(final_abs).netloc == urlsplit(origin).netloc
        and urlsplit(final_abs).path == "/"
    )
    if not checker.check(f"[{label}] 回调建立本域刷新会话并跳回 next(/)", ok_callback, f"status={callback_resp.status_code} location={final_location[:180]}"):
        return None
    checker.check(f"[{label}] 下发本域 HttpOnly 刷新 Cookie", "aether_ops_refresh" in client.jar(urlsplit(origin).netloc).store)

    refreshed = client.send(
        origin, "POST", "/api/v1/auth/refresh", json={},
        headers={"Origin": origin, "Content-Type": "application/json"},
    )
    data = _json(refreshed)
    token = data.get("access_token", "")
    user = data.get("user", {}) or {}
    checker.check(
        f"[{label}] 刷新 access token 且角色为 admin",
        refreshed.status_code == 200 and bool(token) and bool(user.get("username")) and user.get("role") == "admin",
        f"status={refreshed.status_code} user={user.get('username')} role={user.get('role')}",
    )
    auth_headers = {"Authorization": f"Bearer {token}"}
    me = client.send(origin, "GET", "/api/v1/auth/me", headers=auth_headers)
    me_data = _json(me)
    checker.check(
        f"[{label}] /api/v1/auth/me → 200 且角色 admin",
        me.status_code == 200 and me_data.get("username") == user.get("username") and me_data.get("role") == "admin",
        f"status={me.status_code} user={me_data.get('username')} role={me_data.get('role')}",
    )
    if app.get("api_probe") and token:
        probe = client.send(origin, "GET", app["api_probe"], headers=auth_headers)
        checker.check(f"[{label}] 业务接口 {app['api_probe']} 携带 token 可访问", probe.status_code == 200, f"status={probe.status_code}")
    return token or None


def check_tampered_callback(client: SubsystemClient, checker: Checker, app: dict[str, Any]) -> None:
    label = app["key"]
    origin = client.origin(app)
    aam_origin = client.origin(APP_DEFS[0])
    netloc = urlsplit(origin).netloc
    client.jar(netloc).store.clear()
    authorize_url = _authorize_url_from_login(client, checker, app)
    if not authorize_url:
        return
    parsed = urlsplit(authorize_url)
    state = parse_qs(parsed.query)["state"][0]
    # 1) state 被篡改：与 state Cookie 不一致 → 错误重定向且不建会话
    tampered_state = client.send(origin, "GET", f"/api/v1/auth/aam/callback?code=good-code&state={state}tampered")
    loc1 = tampered_state.headers.get("location", "")
    checker.check(
        f"[{label}] 篡改 state → 错误重定向且不建会话",
        tampered_state.status_code in (302, 303, 400, 401) and ("aam_error=" in loc1 or tampered_state.status_code == 401) and "aether_ops_refresh" not in client.jar(netloc).store,
        f"status={tampered_state.status_code} location={loc1[:160]}",
    )
    # 2) code 被篡改：state 合法但 token 交换失败 → 错误重定向且不建会话
    client.jar(netloc).store.clear()
    authorize_url = _authorize_url_from_login(client, checker, app)
    if not authorize_url:
        return
    authorize = client.send(aam_origin, "GET", authorize_url, headers={"Accept": "text/html"})
    loc = authorize.headers.get("location", "")
    if authorize.status_code not in (302, 303) or "code=" not in loc:
        checker.check(f"[{label}] 篡改 code 前置授权失败", False, f"status={authorize.status_code}")
        return
    callback = client.absolute(aam_origin, loc)
    parts = urlsplit(callback)
    q = parse_qs(parts.query)
    code = q.get("code", [""])[0]
    q["code"] = [code + "tampered"]
    tampered_cb = f"{parts.scheme}://{parts.netloc}{parts.path}?{urlencode({k: v[0] for k, v in q.items() if v})}"
    bad_code = client.send(origin, "GET", tampered_cb)
    loc2 = bad_code.headers.get("location", "")
    checker.check(
        f"[{label}] 篡改 code → 错误重定向且不建会话",
        bad_code.status_code in (302, 303, 400, 401) and ("aam_error=" in loc2 or bad_code.status_code == 401) and "aether_ops_refresh" not in client.jar(netloc).store,
        f"status={bad_code.status_code} location={loc2[:160]}",
    )


def run(args: argparse.Namespace) -> int:
    if not args.local and not args.gateway:
        args.gateway = "http://127.0.0.1"
    checker = Checker()
    client = SubsystemClient(args.gateway, args.local, args.port_base)
    admin_user = args.admin_user
    admin_pass = (args.admin_pass or os.getenv("OPS_ADMIN_PASS") or "").strip()
    if not admin_pass:
        print(
            "冒烟测试需要管理员口令，请通过 --admin-pass 或 OPS_ADMIN_PASS 提供，"
            "拒绝使用固定默认口令。",
            file=sys.stderr,
        )
        return 2
    try:
        check_health_and_pages(client, checker)
        check_auth_config_and_unauthenticated(client, checker)
        apps = {app["key"]: app for app in APP_DEFS}
        tokens: dict[str, str | None] = {}
        # 1) dev：无 AAM Cookie → HTML 登录页 → admin 密码登录
        tokens["dev"] = _sso_login(client, checker, apps["dev"], admin_user, admin_pass, expect_login_page=True, auto_approve=args.auto_approve)
        # 2) 同一 AAM Cookie 访问其余四个业务子系统 → 直接 302 免密签发 code
        for key in ("audit", "infra", "obs", "itsm"):
            tokens[key] = _sso_login(client, checker, apps[key], admin_user, admin_pass, expect_login_page=False)
        # 3) 篡改 state / code
        check_tampered_callback(client, checker, apps["obs"])
        # 4) 业务子系统 logout 清本域 Cookie 并吊销 access token
        dev_origin = client.origin(apps["dev"])
        dev_token = tokens.get("dev")
        if dev_token:
            logout_biz = client.send(dev_origin, "POST", "/api/v1/auth/logout", json={}, headers={"Origin": dev_origin, "Authorization": f"Bearer {dev_token}"})
            checker.check(f"[dev] 业务子系统退出登录 → 200 且清本域 Cookie", logout_biz.status_code == 200 and "aether_ops_refresh" not in client.jar(urlsplit(dev_origin).netloc).store, f"status={logout_biz.status_code}")
            old_me = client.send(dev_origin, "GET", "/api/v1/auth/me", headers={"Authorization": f"Bearer {dev_token}"})
            checker.check("[dev] 登出后旧 access token 立即失效 → 401", old_me.status_code == 401, f"status={old_me.status_code}")
        # 5) AAM 全局登出：清 aam_sso，再 authorize 回到登录页
        aam_origin = client.origin(apps["aam"])
        aam_netloc = urlsplit(aam_origin).netloc
        logout_url = aam_origin + "/oauth/logout?" + urlencode({"post_logout_redirect_uri": dev_origin + "/"})
        aam_logout = client.send(aam_origin, "GET", logout_url, headers={"Accept": "text/html"})
        logout_loc = aam_logout.headers.get("location", "")
        checker.check(
            "AAM /oauth/logout 清除 aam_sso 并按白名单回跳",
            aam_logout.status_code in (302, 303) and "aam_sso" not in client.jar(aam_netloc).store and (not logout_loc or logout_loc.startswith(dev_origin)),
            f"status={aam_logout.status_code} location={logout_loc[:160]} jars={list(client.jar(aam_netloc).store)}",
        )
        # D-1: after AAM global logout every relying party's refresh is rejected (end-session binding).
        for key in BUSINESS_KEYS:
            business_origin = client.origin(apps[key])
            after_logout = client.send(
                business_origin, "POST", "/api/v1/auth/refresh", json={},
                headers={"Origin": business_origin, "Content-Type": "application/json"},
            )
            checker.check(
                f"[{key}] AAM 登出后本系统 refresh → 401",
                after_logout.status_code == 401,
                f"status={after_logout.status_code} body={after_logout.text[:120]}",
            )
        # 重新取一个 authorize URL 验证已回登录页
        fresh = client.origin(apps["audit"])
        fresh_netloc = urlsplit(fresh).netloc
        client.jar(fresh_netloc).store.clear()
        authorize_url = _authorize_url_from_login(client, checker, apps["audit"])
        if authorize_url:
            back_to_login = client.send(aam_origin, "GET", authorize_url, headers={"Accept": "text/html"})
            checker.check(
                "AAM 登出后再 authorize 回到 HTML 登录页",
                back_to_login.status_code == 200 and "password" in back_to_login.text.lower() and "<form" in back_to_login.text.lower(),
                f"status={back_to_login.status_code} type={back_to_login.headers.get('content-type')}",
            )
    except Exception as exc:  # noqa: BLE001
        checker.check("冒烟流程异常", False, f"{type(exc).__name__}: {exc}")
    finally:
        client.close()
    print(
        f"\n=== 冒烟结果：{checker.passed} 项通过，{len(checker.deferred)} 项延后（已披露），"
        f"{len(checker.failed)} 项失败 ==="
    )
    for item in checker.deferred:
        print(f"  - [DEFERRED] {item}")
    for item in checker.failed:
        print(f"  - {item}")
    return 1 if checker.failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="AETHER 六套独立子系统 + AAM SSO 冒烟测试")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--local", action="store_true", help="本地六进程模式（默认端口 8181..8186）")
    group.add_argument("--gateway", default="", help="Compose/Traefik 网关地址（如 http://127.0.0.1）")
    parser.add_argument("--port-base", type=int, default=8181, help="--local 模式下 AAM 端口（其余 +1..+5）")
    parser.add_argument("--admin-user", default="admin", help="AAM 登录用户名（默认 admin）")
    parser.add_argument("--admin-pass", default="", help="AAM 登录密码（可选参数；未提供时必须设置 OPS_ADMIN_PASS）")
    parser.add_argument("--auto-approve", action="store_true", help="使用 AAM 显式开启的 OPS_AAM_DEV_AUTO_APPROVE 测试钩子（跳过密码表单）")
    return run(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
