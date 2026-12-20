from __future__ import annotations

import base64
import http.client
import json
import re
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Optional
from urllib.parse import urlsplit

from backend.services.registry.validation import (
    _AUTH_PARAM_RE,
    MAX_TOKEN_RESPONSE_BYTES,
    RegistryEndpoint,
    _add_query,
    validate_request_url,
)


class RegistryTransportError(Exception):
    def __init__(self, message: str, *, status_code: Optional[int] = None, redirect: bool = False):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.redirect = redirect


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _parse_auth_params(text: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for match in _AUTH_PARAM_RE.finditer(text or ""):
        key = match.group(1).lower()
        if match.group(2) is not None:
            value = re.sub(r"\\(.)", r"\1", match.group(2))
        else:
            value = match.group(3) or ""
        params[key] = value
    return params


def parse_www_authenticate(headers: Any) -> Optional[tuple[str, dict[str, str]]]:
    """从 401 响应头解析 Bearer 或 Basic challenge（Bearer 优先）。"""
    if headers is None:
        return None
    try:
        values = headers.get_all("WWW-Authenticate") or []
    except AttributeError:
        single = headers.get("WWW-Authenticate") if hasattr(headers, "get") else None
        values = [single] if single else []
    for raw in values:
        if not raw:
            continue
        match = re.search(r"(?i)\bbearer\b", raw)
        if match:
            return "bearer", _parse_auth_params(raw[match.end() :])
    for raw in values:
        if not raw:
            continue
        match = re.search(r"(?i)\bbasic\b", raw)
        if match:
            return "basic", _parse_auth_params(raw[match.end() :])
    return None


def _safe_network_reason(exc: BaseException) -> str:
    reason: Any = exc
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
    text = str(reason) or type(reason).__name__
    text = text.replace("\r", " ").replace("\n", " ").strip()
    return text[:200]


class _RegistryClient:
    """绑定一个 registry 环境（端点 + 独立凭据）的小型 HTTP 客户端。"""

    def __init__(
        self,
        endpoint: RegistryEndpoint,
        *,
        env: str,
        username: str,
        password: str,
        timeout: float,
        ssl_context_provider,
        label: str,
    ) -> None:
        self.endpoint = endpoint
        self.env = env
        self.username = username
        self.password = password
        self.timeout = timeout
        self._ssl_context_provider = ssl_context_provider
        self.label = label
        self._tokens_by_hint: dict[tuple[tuple[str, str, int], str], str] = {}
        self._tokens: dict[tuple[str, str, str], str] = {}

    def _basic_header(self) -> str:
        raw = base64.b64encode(f"{self.username}:{self.password}".encode()).decode("ascii")
        return f"Basic {raw}"

    def _build_opener(self, scheme: str) -> urllib.request.OpenerDirector:
        handlers: list[Any] = [urllib.request.ProxyHandler({}), _NoRedirectHandler()]
        if scheme == "https":
            handlers.append(urllib.request.HTTPSHandler(context=self._ssl_context_provider()))
        return urllib.request.build_opener(*handlers)

    def _initial_auth(self, origin_key: tuple[str, str, int], scope_hint: Optional[str]) -> Optional[str]:
        # 只对与当前环境端点同源的 registry 请求预置凭据；跨源上传 Location 默认匿名，
        # 仅当服务器给出经过白名单校验的 Bearer 挑战后才换取该环境的 token。
        if origin_key != self.endpoint.origin_key:
            return None
        if scope_hint:
            token = self._tokens_by_hint.get((origin_key, scope_hint))
            if token:
                return f"Bearer {token}"
        return self._basic_header()

    def _fetch_bearer_token(
        self,
        params: dict[str, str],
        scope_hint: Optional[str],
        *,
        force_refresh: bool,
    ) -> str:
        realm = (params.get("realm") or "").strip()
        if not realm:
            raise RegistryTransportError(
                f"{self.label} Bearer 认证挑战缺少 realm，已拒绝", status_code=401
            )
        _, _, _, realm_origin, _ = validate_request_url(realm, role=f"{self.label}令牌服务 realm")
        service = (params.get("service") or "").strip()
        scope = (params.get("scope") or scope_hint or "").strip()
        cache_key = (realm, service, scope)
        if not force_refresh and cache_key in self._tokens:
            token = self._tokens[cache_key]
            if scope_hint:
                self._tokens_by_hint[(self.endpoint.origin_key, scope_hint)] = token
            return token

        token_params: list[tuple[str, str]] = []
        if service:
            token_params.append(("service", service))
        if scope:
            token_params.append(("scope", scope))
        token_url = _add_query(realm, token_params, replace_keys=("service", "scope"))
        token_parts = urlsplit(token_url)
        headers = {"Accept": "application/json", "Authorization": self._basic_header()}
        req = urllib.request.Request(token_url, headers=headers, method="GET")
        opener = self._build_opener(token_parts.scheme.lower())
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                status_code = getattr(resp, "status", 200)
                if status_code != 200:
                    raise RegistryTransportError(
                        f"{self.label}令牌服务返回意外状态 HTTP {status_code}", status_code=status_code
                    )
                raw = resp.read(MAX_TOKEN_RESPONSE_BYTES + 1)
        except RegistryTransportError:
            raise
        except urllib.error.HTTPError as exc:
            code = exc.code
            try:
                exc.close()
            except Exception:
                pass
            if 300 <= code < 400:
                raise RegistryTransportError(
                    f"{self.label}令牌服务返回 HTTP {code} 重定向，已拒绝自动跟随",
                    status_code=code,
                    redirect=True,
                ) from exc
            raise RegistryTransportError(
                f"{self.label}令牌服务认证失败（HTTP {code}）", status_code=code
            ) from exc
        except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError, ssl.SSLError) as exc:
            raise RegistryTransportError(
                f"{self.label}令牌服务请求失败: {_safe_network_reason(exc)}"
            ) from exc
        if len(raw) > MAX_TOKEN_RESPONSE_BYTES:
            raise RegistryTransportError(f"{self.label}令牌服务响应过大")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RegistryTransportError(f"{self.label}令牌服务返回了无效 JSON") from exc
        token = ""
        if isinstance(payload, dict):
            token = str(payload.get("token") or payload.get("access_token") or "")
        token = token.strip()
        if not token or "\r" in token or "\n" in token or " " in token:
            raise RegistryTransportError(f"{self.label}令牌服务未返回可用 token")
        self._tokens[cache_key] = token
        if scope_hint:
            self._tokens_by_hint[(self.endpoint.origin_key, scope_hint)] = token
        return token

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[dict[str, str]] = None,
        data: Any = None,
        scope_hint: Optional[str] = None,
    ):
        """发送请求并返回 2xx 响应；401 自动完成 Basic/Bearer 协商；3xx 一律拒绝。"""
        scheme, _host, _port, _origin, _parsed = validate_request_url(url, role=self.label)
        origin_key = (scheme, _host, _port)
        auth_header = self._initial_auth(origin_key, scope_hint)
        base_headers = dict(headers or {})
        base_headers.pop("Authorization", None)
        base_headers.pop("authorization", None)
        last_error: Optional[RegistryTransportError] = None
        for attempt in range(4):
            attempt_headers = dict(base_headers)
            if auth_header:
                attempt_headers["Authorization"] = auth_header
            if data is not None and hasattr(data, "seek"):
                try:
                    data.seek(0)
                except Exception:
                    pass
            req = urllib.request.Request(url, data=data, headers=attempt_headers, method=method)
            opener = self._build_opener(scheme)
            try:
                return opener.open(req, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                code = exc.code
                resp_headers = exc.headers
                try:
                    exc.read(65536)
                    exc.close()
                except Exception:
                    pass
                if code == 401 and attempt < 3:
                    challenge = parse_www_authenticate(resp_headers)
                    if challenge is None:
                        last_error = RegistryTransportError(
                            f"{self.label}返回 HTTP 401 且未提供可识别的 WWW-Authenticate 挑战",
                            status_code=401,
                        )
                        raise last_error from exc
                    auth_scheme, auth_params = challenge
                    if auth_scheme == "bearer":
                        force_refresh = bool(auth_header and auth_header.startswith("Bearer "))
                        token = self._fetch_bearer_token(auth_params, scope_hint, force_refresh=force_refresh)
                        auth_header = f"Bearer {token}"
                        continue
                    if auth_scheme == "basic":
                        if origin_key == self.endpoint.origin_key and not (
                            auth_header and auth_header.startswith("Basic ")
                        ):
                            auth_header = self._basic_header()
                            continue
                        last_error = RegistryTransportError(
                            f"{self.label}认证失败（HTTP 401）", status_code=401
                        )
                        raise last_error from exc
                    last_error = RegistryTransportError(
                        f"{self.label}要求不支持的认证方式: {auth_scheme}", status_code=401
                    )
                    raise last_error from exc
                if 300 <= code < 400:
                    last_error = RegistryTransportError(
                        f"{self.label}返回 HTTP {code} 重定向，已拒绝自动跟随",
                        status_code=code,
                        redirect=True,
                    )
                    raise last_error from exc
                if method.upper() == "GET" and (code == 429 or 500 <= code < 600) and attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                if code == 401:
                    last_error = RegistryTransportError(
                        f"{self.label}认证失败（HTTP 401）", status_code=401
                    )
                else:
                    last_error = RegistryTransportError(
                        f"{self.label}返回 HTTP {code}", status_code=code
                    )
                raise last_error from exc
            except (
                urllib.error.URLError,
                http.client.HTTPException,
                OSError,
                TimeoutError,
                ssl.SSLError,
            ) as exc:
                last_error = RegistryTransportError(
                    f"{self.label}网络请求失败: {_safe_network_reason(exc)}"
                )
                if method.upper() == "GET" and attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                raise last_error from exc
        raise last_error or RegistryTransportError(f"{self.label}请求失败（认证重试次数耗尽）")
