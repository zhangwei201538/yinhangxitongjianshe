#!/usr/bin/env python3
"""Render production compose + Caddyfile from the repository docker-compose.yml.

The default standalone production topology retires the deprecated ``aether-api``
monolith: it is removed from ``services`` together with every ``depends_on`` edge
pointing at it. ``--include-monolith`` exists only as an explicit escape hatch for
compatibility diagnostics; normal renders never include it.

All credentials remain ${VAR:?err} / ${VAR:-default} interpolations resolved from the
server-side .env; this script never embeds secrets. Generated compose/tarballs are not tracked.
"""

from __future__ import annotations

import argparse
import copy
import os
import re
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
KINDS = ("aam", "dev", "audit", "infra", "obs", "itsm")
LOOPBACK_PORTS = {"aam": 8181, "dev": 8182, "audit": 8183, "infra": 8184, "obs": 8185, "itsm": 8186}
SERVICE_KEY = {
    "aam-portal": "aam",
    "dev-release-hub": "dev",
    "release-audit": "audit",
    "infra-ops": "infra",
    "obs-collab": "obs",
    "itsm-hub": "itsm",
}
DIST_DIRS = {
    "aam": "aam",
    "dev": "dev-release",
    "audit": "release-audit",
    "infra": "infra",
    "obs": "obs",
    "itsm": "itsm",
}
SECRET_ENV = {
    "dev": "DEV_AAM_CLIENT_SECRET",
    "audit": "AUDIT_AAM_CLIENT_SECRET",
    "infra": "INFRA_AAM_CLIENT_SECRET",
    "obs": "OBS_AAM_CLIENT_SECRET",
    "itsm": "ITSM_AAM_CLIENT_SECRET",
}
FWD = "127.0.0.1,172.30.0.1"
MONOLITH_SERVICE = "aether-api"


def _domain(value: str) -> str:
    host = value.strip().lower().rstrip(".")
    if not host or not re.fullmatch(r"[a-z0-9.-]+", host) or ".." in host:
        raise ValueError("domain must be a DNS name (no scheme/path/port)")
    return host


def _retire_monolith(services: dict) -> None:
    """Drop the monolith and keep the remaining dependency graph resolvable."""
    if services.pop(MONOLITH_SERVICE, None) is None:
        return
    for name, service in services.items():
        if not isinstance(service, dict):
            continue
        depends = service.get("depends_on")
        if isinstance(depends, dict):
            depends.pop(MONOLITH_SERVICE, None)
            if not depends:
                service.pop("depends_on", None)
                if name == "scheduler":
                    # The scheduler used the API health gate as its DB/Redis start barrier.
                    # Keep that ordering without reintroducing the retired monolith.
                    service["depends_on"] = {
                        "db": {"condition": "service_healthy"},
                        "redis": {"condition": "service_healthy"},
                        "data-init": {"condition": "service_completed_successfully"},
                    }
        elif isinstance(depends, list):
            remaining = [item for item in depends if item != MONOLITH_SERVICE]
            if remaining:
                service["depends_on"] = remaining
            else:
                service.pop("depends_on", None)
                if name == "scheduler":
                    service["depends_on"] = {
                        "db": {"condition": "service_healthy"},
                        "redis": {"condition": "service_healthy"},
                        "data-init": {"condition": "service_completed_successfully"},
                    }


def render_compose_dict(compose_doc: dict, domain: str, *, include_monolith: bool = False) -> dict:
    domain = _domain(domain)
    hosts = {k: f"{k}.{domain}" for k in KINDS}
    origins = {k: f"https://{h}" for k, h in hosts.items()}
    origin_list = ",".join(origins[k] for k in KINDS)
    data = copy.deepcopy(compose_doc)
    services = data["services"]
    services.pop("traefik", None)
    for key in [k for k in data if str(k).startswith("x-")]:
        data.pop(key)
    if include_monolith:
        if MONOLITH_SERVICE not in services:
            raise ValueError("--include-monolith requested but source compose has no aether-api service")
        api = services[MONOLITH_SERVICE]
        api["ports"] = ["127.0.0.1:8000:8000"]
        api_env = api["environment"]
        api_env["OPS_ENV"] = "production"
        api_env["OPS_SEED_DEMO"] = "false"
        api_env["OPS_CORS_ORIGINS"] = origin_list
        api_env["OPS_FORWARDED_ALLOW_IPS"] = FWD
    else:
        _retire_monolith(services)
    for name, key in SERVICE_KEY.items():
        service = services[name]
        env = service["environment"]
        service["ports"] = [f"127.0.0.1:{LOOPBACK_PORTS[key]}:8000"]
        if isinstance(service.get("command"), list) and "--forwarded-allow-ips" in service["command"]:
            index = service["command"].index("--forwarded-allow-ips") + 1
            service["command"][index] = "${OPS_FORWARDED_ALLOW_IPS:-" + FWD + "}"
        env["OPS_ENV"] = "production"
        env["OPS_SEED_DEMO"] = "false"
        # A bank production bundle must not inherit the development-compatible
        # defaults from the source compose file.  Keep these controls literal in
        # the rendered artifact so an accidental .env override cannot disable
        # change-ticket or supply-chain admission checks.
        env["OPS_REQUIRE_CHANGE_TICKET"] = "true"
        env["OPS_SUPPLY_CHAIN_GATE_ENABLED"] = "true"
        env["OPS_SUPPLY_CHAIN_GATE_REQUIRED"] = "true"
        env["OPS_AAM_ISSUER"] = origins["aam"]
        env["OPS_CORS_ORIGINS"] = origin_list
        env["OPS_FORWARDED_ALLOW_IPS"] = FWD
        env["OPS_FRONTEND_DIST"] = f"/app/frontend/{DIST_DIRS[key]}"
        service["build"]["args"] = {
            "VITE_AAM_URL": origins["aam"],
            "VITE_DEV_RELEASE_URL": origins["dev"],
            "VITE_AUDIT_URL": origins["audit"],
            "VITE_INFRA_URL": origins["infra"],
            "VITE_OBS_URL": origins["obs"],
            "VITE_ITSM_URL": origins["itsm"],
        }
        if key == "aam":
            env["OPS_AAM_POST_LOGOUT_REDIRECTS"] = origin_list
            env["OPS_AAM_DEV_AUTO_APPROVE"] = "${OPS_AAM_DEV_AUTO_APPROVE:-false}"
            env["OPS_AAM_ENABLED"] = "false"
        else:
            env["OPS_AAM_ENABLED"] = "true"
            env["OPS_AAM_REQUIRED"] = "true"
            env["OPS_AAM_AUTHORIZATION_URL"] = f"{origins['aam']}/oauth/authorize"
            env["OPS_AAM_TOKEN_URL"] = "http://aam-portal:8000/oauth/token"
            env["OPS_AAM_USERINFO_URL"] = "http://aam-portal:8000/oauth/userinfo"
            env["OPS_AAM_JWKS_URL"] = "http://aam-portal:8000/.well-known/jwks.json"
            # Keep the dual-control verifier on internal DNS in renders; the public
            # HTTPS issuer must never turn this into a browser-domain loopback.
            env["OPS_AAM_DUAL_CONTROL_VERIFY_URL"] = (
                "http://aam-portal:8000/api/v1/aam/dual-control/verify"
            )
            env["OPS_AAM_REDIRECT_URI"] = f"{origins[key]}/api/v1/auth/aam/callback"
            var = SECRET_ENV[key]
            env["OPS_AAM_CLIENT_SECRET"] = "${" + var + ":?set " + var + " in .env}"
    sync = services.get("aam-clients-sync")
    if sync is not None:
        senv = sync["environment"]
        for key, var in SECRET_ENV.items():
            senv[f"{key.upper()}_AAM_REDIRECT_URI"] = f"{origins[key]}/api/v1/auth/aam/callback"
            senv[var] = "${" + var + ":?set " + var + " in .env}"
    for service in services.values():
        if isinstance(service, dict) and isinstance(service.get("build"), dict):
            # The rendered file lives in deploy/prod; Docker resolves build context
            # and dockerfile paths relative to that file, not the original repository root.
            service["build"]["context"] = "../.."
        if isinstance(service, dict) and isinstance(service.get("volumes"), list):
            service["volumes"] = [
                "../../deploy/" + item[len("./deploy/"):]
                if isinstance(item, str) and item.startswith("./deploy/")
                else item
                for item in service["volumes"]
            ]
    return data


def render(
    compose_path: Path,
    out_dir: Path,
    domain: str,
    sha: str = "WORKTREE",
    *,
    write: bool = True,
    include_monolith: bool = False,
) -> dict:
    compose_doc = yaml.safe_load(Path(compose_path).read_text(encoding="utf-8"))
    rendered = render_compose_dict(compose_doc, domain, include_monolith=include_monolith)
    out_path = Path(out_dir)
    try:
        relative_root = os.path.relpath(compose_path.parent, out_path).replace(os.sep, "/")
    except ValueError:
        # Windows cannot form a relative path across drives (e.g. repo on E: and temp output on C:).
        relative_root = Path(compose_path).resolve().parent.as_posix()
    for service in rendered["services"].values():
        if isinstance(service, dict) and isinstance(service.get("build"), dict):
            service["build"]["context"] = relative_root
        if isinstance(service, dict) and isinstance(service.get("volumes"), list):
            service["volumes"] = [
                relative_root + "/deploy/" + item[len("../../deploy/"):]
                if isinstance(item, str) and item.startswith("../../deploy/")
                else item
                for item in service["volumes"]
            ]
    monolith_note = (
        "# Monolith: aether-api retained by the explicit --include-monolith escape hatch (deprecated).\n"
        if include_monolith
        else "# Monolith: retired; the deprecated monolith is intentionally absent from this render.\n"
    )
    compose_text = (
        "# Rendered by deploy/prod/render_standalone_prod.py for the 6-system standalone topology.\n"
        + monolith_note
        + f"# Hostnames: {', '.join(f'{k}.{domain}' for k in KINDS)}\n"
        + yaml.safe_dump(rendered, sort_keys=False, allow_unicode=True, default_flow_style=False, width=100000)
    )
    template = (HERE / "Caddyfile.template").read_text(encoding="utf-8")
    caddy_text = template.replace("{{SUBDOMAIN}}", domain)
    if write:
        out_dir = out_path
        out_dir.mkdir(parents=True, exist_ok=True)
        compose_file = out_dir / f"docker-compose.prod.{sha}.yml"
        caddy_file = out_dir / "Caddyfile.new"
        compose_file.write_text(compose_text, encoding="utf-8")
        caddy_file.write_text(caddy_text, encoding="utf-8")
        print("wrote", compose_file, "and", caddy_file)
    return {"compose_text": compose_text, "caddy_text": caddy_text, "services": rendered["services"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render production compose + Caddyfile")
    parser.add_argument("--domain", default=os.getenv("AETHER_DOMAIN", ""), help="apex domain, e.g. example.invalid")
    parser.add_argument("--sha", default="WORKTREE")
    parser.add_argument("--repo", default=str(REPO))
    parser.add_argument("--out", default=str(HERE))
    parser.add_argument(
        "--include-monolith",
        action="store_true",
        help="escape hatch only: keep the deprecated aether-api service (default: retired)",
    )
    args = parser.parse_args(argv)
    if not args.domain:
        parser.error("--domain or AETHER_DOMAIN is required")
    render(
        Path(args.repo) / "docker-compose.yml",
        Path(args.out),
        args.domain,
        args.sha,
        include_monolith=bool(args.include_monolith),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
