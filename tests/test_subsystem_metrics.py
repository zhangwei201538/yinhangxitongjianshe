"""DSH-5: shared authenticated Prometheus endpoint on standalone subsystems."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.aam_portal import main as aam_main
from backend.core.config import settings
from backend.dev_release_hub import main as dev_main
from backend.infra_ops.main import create_infra_app
from backend.itsm_hub.main import create_itsm_app
from backend.obs_collab.main import create_obs_collab_app
from backend.release_audit_hub import main as audit_main

ROOT = Path(__file__).resolve().parent.parent


def _hub_app(module_main):
    """AAM/dev/audit build a module-level app; adapt it to the ``factory(frontend_dist=...)`` shape."""
    return lambda frontend_dist=None: module_main.app


# Every host listed in deploy/prometheus.yml must actually serve /metrics, otherwise the
# scrape target is permanently down.
FACTORIES = [
    pytest.param(create_infra_app, id="infra"),
    pytest.param(create_obs_collab_app, id="obs"),
    pytest.param(_hub_app(aam_main), id="aam"),
    pytest.param(_hub_app(dev_main), id="dev"),
    pytest.param(_hub_app(audit_main), id="audit"),
    pytest.param(create_itsm_app, id="itsm"),
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_subsystem_metrics_token_authentication_and_prometheus_text(factory, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "DOCS_ENABLED", False)
    monkeypatch.setattr(settings, "METRICS_ALLOWED_IPS", [])
    monkeypatch.setattr(settings, "METRICS_TOKEN", "")
    with TestClient(factory(frontend_dist=tmp_path)) as client:
        assert client.get("/metrics", headers={"Authorization": "Bearer anything"}).status_code == 403

    monkeypatch.setattr(settings, "METRICS_TOKEN", "metrics-secret-token")
    with TestClient(factory(frontend_dist=tmp_path)) as client:
        assert client.get("/metrics").status_code == 401
        wrong = client.get("/metrics", headers={"Authorization": "Bearer wrong-token"})
        assert wrong.status_code == 401 and wrong.headers.get("www-authenticate") == "Bearer"
        ok = client.get("/metrics", headers={"Authorization": "Bearer metrics-secret-token"})
        assert ok.status_code == 200
        assert ok.headers["content-type"].startswith("text/plain")
        assert "# HELP aether_node_cpu_usage_percent" in ok.text
        assert "# TYPE aether_node_cpu_usage_percent gauge" in ok.text


@pytest.mark.parametrize("factory", FACTORIES)
def test_subsystem_metrics_respects_direct_client_ip_allowlist(factory, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "DOCS_ENABLED", False)
    monkeypatch.setattr(settings, "METRICS_TOKEN", "metrics-secret-token")
    monkeypatch.setattr(settings, "METRICS_ALLOWED_IPS", ["203.0.113.0/24"])
    with TestClient(factory(frontend_dist=tmp_path)) as client:
        denied = client.get("/metrics", headers={"Authorization": "Bearer metrics-secret-token"})
        assert denied.status_code == 403
    with TestClient(factory(frontend_dist=tmp_path), client=("203.0.113.7", 50000)) as allowed_client:
        allowed = allowed_client.get("/metrics", headers={"Authorization": "Bearer metrics-secret-token"})
        assert allowed.status_code == 200


def test_prometheus_scrapes_all_six_subsystems():
    config = yaml.safe_load((ROOT / "deploy" / "prometheus.yml").read_text(encoding="utf-8"))
    targets = config["scrape_configs"][0]["static_configs"][0]["targets"]
    assert targets == [
        "aam-portal:8000",
        "dev-release-hub:8000",
        "release-audit:8000",
        "infra-ops:8000",
        "obs-collab:8000",
        "itsm-hub:8000",
    ]
