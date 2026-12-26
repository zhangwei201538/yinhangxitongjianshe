"""Gitea、Gitea Actions、Coolify 与 Traefik 统一 PaaS 集成服务。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.correlation import correlation_headers
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application, PaasIntegration

TOKEN_MASK = "******"
HTTP_TIMEOUT = 8.0


def _clean_url(url: Optional[str]) -> str:
    return (url or "").strip().rstrip("/")


def _get_or_none(db: Session) -> Optional[PaasIntegration]:
    return db.query(PaasIntegration).order_by(PaasIntegration.id.asc()).first()


def get_effective_paas_config(db: Session) -> Dict[str, Any]:
    """合并数据库配置与环境变量，优先使用数据库中的非空配置。"""
    row = _get_or_none(db)
    gitea_url = _clean_url(row.gitea_url if row and row.gitea_url else settings.GITEA_URL)
    gitea_token = (row.gitea_token if row and row.gitea_token else settings.GITEA_TOKEN) or ""
    coolify_url = _clean_url(row.coolify_url if row and row.coolify_url else settings.COOLIFY_URL)
    coolify_token = (row.coolify_token if row and row.coolify_token else settings.COOLIFY_TOKEN) or ""
    traefik_api_url = _clean_url(
        row.traefik_api_url if row and row.traefik_api_url else settings.TRAEFIK_API_URL
    )
    enabled = row.enabled if row is not None else True
    return {
        "gitea_url": gitea_url,
        "gitea_token": gitea_token,
        "coolify_url": coolify_url,
        "coolify_token": coolify_token,
        "traefik_api_url": traefik_api_url,
        "enabled": bool(enabled),
        "last_check_status": row.last_check_status if row else "",
        "last_check_at": utc_iso_z(row.last_check_at) if row and row.last_check_at else None,
        "updated_by": row.updated_by if row else "",
        "updated_at": utc_iso_z(row.updated_at) if row and row.updated_at else None,
    }


def get_public_paas_config(db: Session) -> Dict[str, Any]:
    """返回脱敏后的 PaaS 集成配置，绝不回传明文 Token。"""
    eff = get_effective_paas_config(db)
    return {
        "gitea_url": eff["gitea_url"],
        "gitea_token": TOKEN_MASK if eff["gitea_token"] else "",
        "gitea_token_configured": bool(eff["gitea_token"]),
        "coolify_url": eff["coolify_url"],
        "coolify_token": TOKEN_MASK if eff["coolify_token"] else "",
        "coolify_token_configured": bool(eff["coolify_token"]),
        "traefik_api_url": eff["traefik_api_url"],
        "enabled": eff["enabled"],
        "last_check_status": eff["last_check_status"],
        "last_check_at": eff["last_check_at"],
        "updated_by": eff["updated_by"],
        "updated_at": eff["updated_at"],
    }


def save_paas_config(db: Session, payload: Dict[str, Any], actor: str) -> Dict[str, Any]:
    """保存 PaaS 集成配置；若传入脱敏占位或空值则保留既有加密 Token。"""
    row = _get_or_none(db)
    if row is None:
        row = PaasIntegration()
        db.add(row)

    if "gitea_url" in payload and payload["gitea_url"] is not None:
        row.gitea_url = _clean_url(payload["gitea_url"])
    if "coolify_url" in payload and payload["coolify_url"] is not None:
        row.coolify_url = _clean_url(payload["coolify_url"])
    if "traefik_api_url" in payload and payload["traefik_api_url"] is not None:
        row.traefik_api_url = _clean_url(payload["traefik_api_url"])
    if "enabled" in payload and payload["enabled"] is not None:
        row.enabled = bool(payload["enabled"])

    new_gitea_tok = (payload.get("gitea_token") or "").strip()
    if new_gitea_tok and new_gitea_tok != TOKEN_MASK:
        row.gitea_token = new_gitea_tok

    new_coolify_tok = (payload.get("coolify_token") or "").strip()
    if new_coolify_tok and new_coolify_tok != TOKEN_MASK:
        row.coolify_token = new_coolify_tok

    row.updated_by = actor
    row.updated_at = utc_now()
    db.flush()
    return get_public_paas_config(db)


def _request_json(
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout: float = HTTP_TIMEOUT,
) -> Dict[str, Any]:
    """执行受控 HTTP 请求，统一封装网络/状态码异常。"""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.request(method, url, headers=correlation_headers(headers), params=params, json=json_body)
        if resp.status_code >= 400:
            return {
                "ok": False,
                "status_code": resp.status_code,
                "error": f"HTTP {resp.status_code}: {(resp.text or '')[:240]}",
                "data": None,
            }
        data: Any = None
        if resp.text:
            try:
                data = resp.json()
            except Exception:
                data = resp.text
        return {"ok": True, "status_code": resp.status_code, "error": "", "data": data}
    except Exception as exc:
        return {"ok": False, "status_code": 0, "error": str(exc)[:240], "data": None}


def _gitea_headers(token: str) -> Dict[str, str]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"token {token}"
    return headers


def _coolify_headers(token: str) -> Dict[str, str]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def test_paas_connectivity(db: Session) -> Dict[str, Any]:
    """检测 Gitea、Coolify 与 Traefik API 连通性并更新最近检查状态。"""
    eff = get_effective_paas_config(db)
    gitea_res: Dict[str, Any] = {"ok": False, "configured": bool(eff["gitea_url"]), "detail": "未配置 Gitea URL"}
    if eff["gitea_url"]:
        res = _request_json("GET", f"{eff['gitea_url']}/api/v1/version", headers=_gitea_headers(eff["gitea_token"]))
        if res["ok"]:
            ver = res["data"].get("version") if isinstance(res["data"], dict) else ""
            gitea_res = {"ok": True, "configured": True, "version": ver, "detail": f"Gitea {ver or 'online'}"}
        else:
            gitea_res = {"ok": False, "configured": True, "detail": res["error"]}

    coolify_res: Dict[str, Any] = {
        "ok": False,
        "configured": bool(eff["coolify_url"] and eff["coolify_token"]),
        "detail": "未配置 Coolify URL 或 Token",
    }
    if eff["coolify_url"] and eff["coolify_token"]:
        res = _request_json(
            "GET",
            f"{eff['coolify_url']}/api/v1/version",
            headers=_coolify_headers(eff["coolify_token"]),
        )
        if not res["ok"] and res["status_code"] == 404:
            res = _request_json(
                "GET",
                f"{eff['coolify_url']}/api/v1/applications",
                headers=_coolify_headers(eff["coolify_token"]),
            )
        if res["ok"]:
            ver = res["data"] if isinstance(res["data"], str) else ""
            coolify_res = {"ok": True, "configured": True, "version": ver, "detail": "Coolify API 已连接"}
        else:
            coolify_res = {"ok": False, "configured": True, "detail": res["error"]}

    traefik_res: Dict[str, Any] = {"ok": False, "configured": bool(eff["traefik_api_url"]), "detail": "未配置 Traefik API（将按域名探活）"}
    if eff["traefik_api_url"]:
        res = _request_json("GET", f"{eff['traefik_api_url']}/api/overview")
        if res["ok"]:
            traefik_res = {"ok": True, "configured": True, "detail": "Traefik API 已连接"}
        else:
            traefik_res = {"ok": False, "configured": True, "detail": res["error"]}

    row = _get_or_none(db)
    if row is not None:
        row.last_check_status = "ok" if (gitea_res["ok"] and coolify_res["ok"]) else "degraded"
        row.last_check_at = utc_now()
        db.flush()

    return {"gitea": gitea_res, "coolify": coolify_res, "traefik": traefik_res}


def probe_domain_health(domain: str) -> Dict[str, Any]:
    """对 Traefik 暴露的域名执行 /healthz 或根路径轻量 HTTP 探活。"""
    clean = (domain or "").strip()
    if not clean:
        return {"domain": "", "ok": False, "status_code": 0, "url": ""}
    base = clean if clean.startswith(("http://", "https://")) else f"http://{clean}"
    base = base.rstrip("/")
    for path in ("/healthz", "/health/ready", "/"):
        res = _request_json("GET", f"{base}{path}", timeout=3.0)
        if res["ok"]:
            return {"domain": clean, "ok": True, "status_code": res["status_code"], "url": base, "probe_path": path}
    return {"domain": clean, "ok": False, "status_code": 0, "url": base, "error": "探活失败"}


def list_gitea_actions(db: Session, owner: str, repo: str, limit: int = 10) -> List[Dict[str, Any]]:
    eff = get_effective_paas_config(db)
    if not eff["gitea_url"]:
        return []
    res = _request_json(
        "GET",
        f"{eff['gitea_url']}/api/v1/repos/{owner}/{repo}/actions/runs",
        headers=_gitea_headers(eff["gitea_token"]),
        params={"limit": limit},
    )
    if not res["ok"]:
        return []
    data = res["data"]
    runs = data.get("workflow_runs") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    if not isinstance(runs, list):
        return []
    return [
        {
            "id": r.get("id"),
            "run_number": r.get("run_number"),
            "name": r.get("display_title") or r.get("name") or f"Run #{r.get('run_number', '')}",
            "status": r.get("status") or "",
            "conclusion": r.get("conclusion") or "",
            "head_branch": r.get("head_branch") or "",
            "head_sha": (r.get("head_sha") or "")[:8],
            "html_url": r.get("html_url") or "",
            "created_at": r.get("created_at") or "",
            "updated_at": r.get("updated_at") or "",
        }
        for r in runs[:limit]
    ]


def dispatch_gitea_action(
    db: Session,
    owner: str,
    repo: str,
    workflow: str = "deploy.yml",
    ref: str = "main",
) -> Dict[str, Any]:
    eff = get_effective_paas_config(db)
    if not eff["gitea_url"] or not eff["gitea_token"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未配置 Gitea URL 或 Token")
    res = _request_json(
        "POST",
        f"{eff['gitea_url']}/api/v1/repos/{owner}/{repo}/actions/workflows/{workflow}/dispatches",
        headers=_gitea_headers(eff["gitea_token"]),
        json_body={"ref": ref},
    )
    if not res["ok"]:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"触发 Gitea Actions 失败：{res['error']}",
        )
    return {"ok": True, "repo": f"{owner}/{repo}", "workflow": workflow, "ref": ref}


def list_coolify_deployments(db: Session, app_uuid: str, limit: int = 10) -> List[Dict[str, Any]]:
    eff = get_effective_paas_config(db)
    if not eff["coolify_url"] or not eff["coolify_token"]:
        return []
    res = _request_json(
        "GET",
        f"{eff['coolify_url']}/api/v1/deployments/applications/{app_uuid}",
        headers=_coolify_headers(eff["coolify_token"]),
    )
    if not res["ok"]:
        return []
    raw = res["data"]
    items = raw.get("deployments") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    if not isinstance(items, list):
        return []
    return [
        {
            "deployment_uuid": d.get("deployment_uuid") or d.get("uuid") or "",
            "status": d.get("status") or "",
            "commit": (d.get("commit") or "")[:8],
            "created_at": d.get("created_at") or "",
            "updated_at": d.get("updated_at") or "",
            "is_webhook": bool(d.get("is_webhook")),
        }
        for d in items[:limit]
    ]


def get_coolify_deployment(db: Session, app_uuid: str, deployment_uuid: str) -> Dict[str, Any]:
    """Read one deployment honestly; transport errors and missing UUIDs are not success."""
    eff = get_effective_paas_config(db)
    if not eff["coolify_url"] or not eff["coolify_token"]:
        raise HTTPException(status_code=400, detail="未配置 Coolify URL 或 Token")
    res = _request_json(
        "GET",
        f"{eff['coolify_url']}/api/v1/deployments/applications/{app_uuid}",
        headers=_coolify_headers(eff["coolify_token"]),
    )
    if not res["ok"]:
        raise HTTPException(status_code=502, detail=f"查询 Coolify 部署失败：{res['error']}")
    raw = res["data"]
    items = raw.get("deployments") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and (item.get("deployment_uuid") or item.get("uuid")) == deployment_uuid:
            return {"deployment_uuid": deployment_uuid, "status": str(item.get("status") or "unknown")}
    return {"deployment_uuid": deployment_uuid, "status": "not_found"}


def trigger_coolify_deploy(db: Session, app_uuid: str, force_rebuild: bool = False) -> Dict[str, Any]:
    eff = get_effective_paas_config(db)
    if not eff["coolify_url"] or not eff["coolify_token"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未配置 Coolify URL 或 Token")
    res = _request_json(
        "POST",
        f"{eff['coolify_url']}/api/v1/deploy",
        headers=_coolify_headers(eff["coolify_token"]),
        params={"uuid": app_uuid, "force": str(force_rebuild).lower()},
    )
    if not res["ok"]:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"触发 Coolify 部署失败：{res['error']}",
        )
    data = res["data"] if isinstance(res["data"], dict) else {}
    deployments = data.get("deployments") if isinstance(data.get("deployments"), list) else []
    dep_uuid = ""
    if deployments and isinstance(deployments[0], dict):
        dep_uuid = deployments[0].get("deployment_uuid") or ""
    if not dep_uuid:
        dep_uuid = data.get("deployment_uuid") or ""
    return {
        "ok": True,
        "app_uuid": app_uuid,
        "deployment_uuid": dep_uuid,
        "message": data.get("message") or "部署任务已派发至 Coolify",
    }


def restart_coolify_app(db: Session, app_uuid: str) -> Dict[str, Any]:
    eff = get_effective_paas_config(db)
    if not eff["coolify_url"] or not eff["coolify_token"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未配置 Coolify URL 或 Token")
    res = _request_json(
        "POST",
        f"{eff['coolify_url']}/api/v1/applications/{app_uuid}/restart",
        headers=_coolify_headers(eff["coolify_token"]),
    )
    if not res["ok"]:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"重启 Coolify 应用失败：{res['error']}",
        )
    return {"ok": True, "app_uuid": app_uuid, "message": "Coolify 应用重启已触发"}


def get_paas_overview(db: Session, allowed_app_ids: Optional[Set[int]] = None) -> Dict[str, Any]:
    """聚合平台内已绑定应用、Gitea 仓库、Coolify 应用状态与 Traefik 域名探活。"""
    eff = get_effective_paas_config(db)

    apps_q = db.query(Application).order_by(Application.id.asc())
    if allowed_app_ids is not None:
        if not allowed_app_ids:
            db_apps: List[Application] = []
        else:
            db_apps = apps_q.filter(Application.id.in_(allowed_app_ids)).all()
    else:
        db_apps = apps_q.all()

    bound_by_coolify = {a.coolify_app_uuid: a for a in db_apps if a.coolify_app_uuid}
    bound_by_repo = {a.gitea_repo: a for a in db_apps if a.gitea_repo}

    gitea_repos: List[Dict[str, Any]] = []
    gitea_status = {"ok": False, "configured": bool(eff["gitea_url"]), "error": ""}
    if eff["gitea_url"]:
        r = _request_json(
            "GET",
            f"{eff['gitea_url']}/api/v1/repos/search",
            headers=_gitea_headers(eff["gitea_token"]),
            params={"limit": 20},
        )
        if r["ok"] and isinstance(r["data"], dict):
            gitea_status = {"ok": True, "configured": True, "error": ""}
            for item in r["data"].get("data") or []:
                full_name = item.get("full_name") or ""
                if allowed_app_ids is not None and full_name in bound_by_repo:
                    pass
                gitea_repos.append(
                    {
                        "full_name": full_name,
                        "default_branch": item.get("default_branch") or "main",
                        "html_url": item.get("html_url") or f"{eff['gitea_url']}/{full_name}",
                        "updated_at": item.get("updated_at") or "",
                        "has_actions": bool(item.get("has_actions", True)),
                    }
                )
        else:
            gitea_status = {"ok": False, "configured": True, "error": r["error"]}

    coolify_apps: List[Dict[str, Any]] = []
    coolify_status = {"ok": False, "configured": bool(eff["coolify_url"] and eff["coolify_token"]), "error": ""}
    if eff["coolify_url"] and eff["coolify_token"]:
        r = _request_json(
            "GET",
            f"{eff['coolify_url']}/api/v1/applications",
            headers=_coolify_headers(eff["coolify_token"]),
        )
        if r["ok"] and isinstance(r["data"], list):
            coolify_status = {"ok": True, "configured": True, "error": ""}
            for c_app in r["data"]:
                uuid = c_app.get("uuid") or ""
                bound = bound_by_coolify.get(uuid)
                # 若调用者为受限用户且该应用已绑定到其他未授权 Application，则跳过
                if allowed_app_ids is not None and uuid:
                    all_bound = db.query(Application).filter(Application.coolify_app_uuid == uuid).first()
                    if all_bound is not None and all_bound.id not in allowed_app_ids:
                        continue
                fqdn = c_app.get("fqdn") or (f"http://{bound.traefik_domain}" if bound and bound.traefik_domain else "")
                coolify_apps.append(
                    {
                        "uuid": uuid,
                        "name": c_app.get("name") or (bound.name if bound else uuid),
                        "status": c_app.get("status") or "unknown",
                        "fqdn": fqdn,
                        "git_repository": c_app.get("git_repository") or "",
                        "git_branch": c_app.get("git_branch") or "main",
                        "bound_app_id": bound.id if bound else None,
                        "bound_app_code": bound.code if bound else None,
                    }
                )
        else:
            coolify_status = {"ok": False, "configured": True, "error": r["error"]}

    managed_apps: List[Dict[str, Any]] = []
    seen_domains: Set[str] = set()
    for a in db_apps:
        if not (a.gitea_repo or a.coolify_app_uuid or a.traefik_domain):
            continue
        domain_probe = probe_domain_health(a.traefik_domain) if a.traefik_domain else {"domain": "", "ok": False}
        if a.traefik_domain:
            seen_domains.add(a.traefik_domain)
        c_match = next((c for c in coolify_apps if c["uuid"] == a.coolify_app_uuid), None)
        actions = []
        if a.gitea_repo and "/" in a.gitea_repo and gitea_status["ok"]:
            owner, repo = a.gitea_repo.split("/", 1)
            actions = list_gitea_actions(db, owner, repo, limit=3)
        managed_apps.append(
            {
                "app_id": a.id,
                "code": a.code,
                "name": a.name,
                "gitea_repo": a.gitea_repo,
                "coolify_app_uuid": a.coolify_app_uuid,
                "coolify_status": c_match["status"] if c_match else ("unknown" if a.coolify_app_uuid else "unbound"),
                "traefik_domain": a.traefik_domain,
                "health": domain_probe,
                "recent_actions": actions,
            }
        )

    return {
        "enabled": eff["enabled"],
        "urls": {
            "gitea": eff["gitea_url"],
            "coolify": eff["coolify_url"],
            "traefik_api": eff["traefik_api_url"],
        },
        "gitea": gitea_status,
        "coolify": coolify_status,
        "gitea_repos": gitea_repos,
        "coolify_apps": coolify_apps,
        "apps": managed_apps,
    }
