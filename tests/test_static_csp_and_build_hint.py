"""D-14: missing frontend builds return 503; strict CSP style mode is switchable."""
from __future__ import annotations

from types import SimpleNamespace

from backend.core import spa_static
from backend.core.config import settings
from backend.services import subsystem_hosting


def _request(path: str = "/") -> SimpleNamespace:
    return SimpleNamespace(
        url=SimpleNamespace(path=path),
        headers={"host": "ops.bank.local"},
    )


def test_missing_build_pages_are_503_semantic_html_without_inline_style():
    page = spa_static._missing_build_page("infra")
    assert page.status_code == 503
    body = page.body.decode("utf-8")
    assert "前端尚未构建" in body and "npm run build" in body
    assert "style=" not in body.lower()

    standalone = subsystem_hosting._build_error_response("obs", spa_static.BASE_DIR / "missing-dist")
    assert standalone.status_code == 503
    body = standalone.body.decode("utf-8")
    assert "前端尚未构建" in body and "npm run build" in body
    assert "style=" not in body.lower()


def test_business_csp_style_switches_to_self_while_docs_stays_unchanged(monkeypatch):
    monkeypatch.setattr(settings, "CSP_STRICT_STYLE", False)
    relaxed = spa_static.content_security_policy(_request("/"))
    assert "style-src 'self' 'unsafe-inline'" in relaxed
    relaxed_standalone = subsystem_hosting._content_security_policy(_request("/"))
    assert "style-src 'self' 'unsafe-inline'" in relaxed_standalone

    monkeypatch.setattr(settings, "CSP_STRICT_STYLE", True)
    strict = spa_static.content_security_policy(_request("/dashboard"))
    assert "style-src 'self';" in strict
    assert "style-src 'self' 'unsafe-inline'" not in strict
    strict_standalone = subsystem_hosting._content_security_policy(_request("/dashboard"))
    assert "style-src 'self';" in strict_standalone
    assert "style-src 'self' 'unsafe-inline'" not in strict_standalone

    for policy_fn in (spa_static.content_security_policy, subsystem_hosting._content_security_policy):
        docs = policy_fn(_request("/docs"))
        assert "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net" in docs


def test_csp_strict_style_is_opt_in_and_warns_when_relaxed(monkeypatch):
    """Strict ``style-src 'self'`` stays opt-in: Mermaid injects inline styles at render time
    (dev-release 应用中心 architecture view, wiki diagrams), so a strict default would ship
    unreadable diagrams. The switch itself keeps working and production logs the relaxation."""
    monkeypatch.delenv("OPS_CSP_STRICT_STYLE", raising=False)
    assert settings.CSP_STRICT_STYLE is False
    assert "style-src 'self' 'unsafe-inline'" in spa_static.content_security_policy(_request("/"))
    monkeypatch.setattr(settings, "CSP_STRICT_STYLE", False)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert any("OPS_CSP_STRICT_STYLE" in warning for warning in settings.insecure_defaults())
    monkeypatch.setattr(settings, "CSP_STRICT_STYLE", True)
    assert not any("OPS_CSP_STRICT_STYLE" in warning for warning in settings.insecure_defaults())


def test_compose_and_env_example_keep_strict_style_csp_opt_in():
    """The deployment defaults must match the code default (see the test above)."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "OPS_CSP_STRICT_STYLE: ${OPS_CSP_STRICT_STYLE:-false}" in compose
    env_example = (root / ".env.example").read_text(encoding="utf-8")
    assert "OPS_CSP_STRICT_STYLE=false" in env_example
