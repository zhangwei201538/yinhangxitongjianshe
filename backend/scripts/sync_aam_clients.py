"""将 5 个依赖方子系统注册/同步到 AAM 统一身份中心的 OIDC 客户端表。

仅用于 Docker Compose 本地编排（容器 aam-clients-sync 启动时执行一次）：
  1. 以 OPS_ADMIN_USER / OPS_ADMIN_PASS 登录 AAM 门户管理 API；
  2. 对每个子系统客户端：若已存在则注销，再按环境变量中的 client_secret 与
     redirect_uri 重新注册（保证与各子系统容器环境变量完全一致）；
  3. 强制 PKCE S256、authorization_code 授权。

生产环境请在 AAM 门户中人工登记客户端，并关闭/移除该一次性同步任务。
"""

from __future__ import annotations

import os
import sys
from typing import Mapping

import httpx

CLIENT_DEFINITIONS = [
    {
        "client_id": "bank-dev-release-hub",
        "client_name": "应用与研发交付中心",
        "app_code": "DEV-HUB",
        "secret_env": "DEV_AAM_CLIENT_SECRET",
        "redirect_env": "DEV_AAM_REDIRECT_URI",
        "redirect_default": "http://dev.localhost/api/v1/auth/aam/callback",
    },
    {
        "client_id": "bank-release-audit",
        "client_name": "发布审核与合规中心",
        "app_code": "REL-AUDIT",
        "secret_env": "AUDIT_AAM_CLIENT_SECRET",
        "redirect_env": "AUDIT_AAM_REDIRECT_URI",
        "redirect_default": "http://audit.localhost/api/v1/auth/aam/callback",
    },
    {
        "client_id": "bank-infra-ops",
        "client_name": "基础设施与运维中心",
        "app_code": "INFRA-OPS",
        "secret_env": "INFRA_AAM_CLIENT_SECRET",
        "redirect_env": "INFRA_AAM_REDIRECT_URI",
        "redirect_default": "http://infra.localhost/api/v1/auth/aam/callback",
    },
    {
        "client_id": "bank-observability-collab",
        "client_name": "可观测性与协同中心",
        "app_code": "OBS-COLLAB",
        "secret_env": "OBS_AAM_CLIENT_SECRET",
        "redirect_env": "OBS_AAM_REDIRECT_URI",
        "redirect_default": "http://obs.localhost/api/v1/auth/aam/callback",
    },
    {
        "client_id": "bank-itsm-service-hub",
        "client_name": "ITSM 服务管理中心",
        "app_code": "ITSM-HUB",
        "secret_env": "ITSM_AAM_CLIENT_SECRET",
        "redirect_env": "ITSM_AAM_REDIRECT_URI",
        "redirect_default": "http://itsm.localhost/api/v1/auth/aam/callback",
    },
]


def build_client_specs(environ: Mapping[str, str] | None = None) -> list[dict]:
    env = os.environ if environ is None else environ
    specs = []
    for item in CLIENT_DEFINITIONS:
        secret = env.get(item["secret_env"], "").strip()
        if not secret:
            raise RuntimeError(f"缺少必填环境变量 {item['secret_env']}（客户端 {item['client_id']} 密钥）")
        specs.append(
            {
                "client_id": item["client_id"],
                "client_name": item["client_name"],
                "app_code": item["app_code"],
                "client_secret": secret,
                "redirect_uri": env.get(item["redirect_env"]) or item["redirect_default"],
                "scopes": "openid profile email roles",
                "require_pkce": True,
                "token_ttl_minutes": 30,
                "owner": "行内运维中心",
            }
        )
    return specs


def sync_clients(
    base_url: str,
    username: str,
    password: str,
    specs: list[dict],
    transport: httpx.BaseTransport | None = None,
) -> list[str]:
    base = base_url.rstrip("/")
    messages: list[str] = []
    with httpx.Client(base_url=base, timeout=15.0, trust_env=False, transport=transport) as client:
        login = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        if login.status_code != 200:
            raise RuntimeError(f"AAM 管理员登录失败：HTTP {login.status_code}")
        token = login.json().get("access_token")
        if not token:
            raise RuntimeError("AAM 管理员登录响应缺少 access_token")
        headers = {"Authorization": f"Bearer {token}"}
        listed = client.get("/api/v1/aam/clients", headers=headers)
        if listed.status_code != 200:
            raise RuntimeError(f"读取 AAM 客户端列表失败：HTTP {listed.status_code}")
        existing = {row["client_id"] for row in listed.json().get("items", [])}
        for spec in specs:
            if spec["client_id"] in existing:
                deleted = client.delete(f"/api/v1/aam/clients/{spec['client_id']}", headers=headers)
                if deleted.status_code not in (200, 204):
                    raise RuntimeError(f"注销已有客户端 {spec['client_id']} 失败：HTTP {deleted.status_code}")
            payload = {
                "client_id": spec["client_id"],
                "client_name": spec["client_name"],
                "app_code": spec["app_code"],
                "client_secret": spec["client_secret"],
                "redirect_uris": [spec["redirect_uri"]],
                "scopes": spec["scopes"],
                "require_pkce": spec["require_pkce"],
                "token_ttl_minutes": spec["token_ttl_minutes"],
                "owner": spec["owner"],
            }
            created = client.post("/api/v1/aam/clients", headers=headers, json=payload)
            if created.status_code != 201:
                raise RuntimeError(
                    f"注册客户端 {spec['client_id']} 失败：HTTP {created.status_code} {created.text[:200]}"
                )
            messages.append(f"{spec['client_id']} → {spec['redirect_uri']} (PKCE S256)")
    return messages


def main() -> int:
    base_url = os.getenv("AAM_INTERNAL_URL", "http://aam-portal:8000")
    username = os.getenv("OPS_ADMIN_USER", "admin")
    password = os.getenv("OPS_ADMIN_PASS", "")
    if not password:
        print("缺少 OPS_ADMIN_PASS，无法同步 AAM 客户端", file=sys.stderr)
        return 2
    try:
        messages = sync_clients(base_url, username, password, build_client_specs())
    except Exception as exc:  # noqa: BLE001
        print(f"[AAM-SYNC] 失败：{exc}", file=sys.stderr)
        return 1
    for line in messages:
        print(f"[AAM-SYNC] 已注册 {line}")
    print(f"[AAM-SYNC] 完成，共 {len(messages)} 个 OIDC 客户端")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
