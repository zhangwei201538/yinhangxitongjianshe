"""D-10/D-11 docs consistency and release artifacts."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_architecture_and_operations_remove_obsolete_config_and_accounts():
    for rel in ("docs/ARCHITECTURE.md", "docs/OPERATIONS.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for banned in ("OPS_DEMO_MODE", "sre_ops", "ops123456", "OPS_SSH_HOST_KEY_POLICY", "/app/data/known_hosts"):
            assert banned not in text, (rel, banned)
    ops = (ROOT / "docs/OPERATIONS.md").read_text(encoding="utf-8")
    for required in (
        "OPS_SEED_DEMO",
        "8181",
        "8185",
        "OPS_AAM_JWKS_URL",
        "单点退出",
        "最终一致",
        "生产重建",
        "deploy/prod/README.md",
        "simulation",
    ):
        assert required in ops, required
    arch = (ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    for required in ("OPS_SEED_DEMO", "aam.localhost", "8181", "OPS_AAM_CLIENT_SECRET", "单点退出", "最终一致", "docs"):
        assert required in arch, required


def test_readme_has_no_removed_subsystem_route_description_and_handoff_is_marked_historical():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "/subsystems/" not in readme
    assert "deploy/prod/README.md" in readme and "docs/RELEASING.md" in readme
    handoff = (ROOT / "SECURITY_HANDOFF.md").read_text(encoding="utf-8")
    assert handoff.startswith("> **历史快照")


def test_changelog_and_releasing_docs_exist_with_required_topics():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for version in ("3.0.0", "2026-12-18"):
        assert version in changelog
    for topic in ("五个独立宿主", "AAM", "安全", "审计", "演示数据"):
        assert topic in changelog
    releasing = (ROOT / "docs" / "RELEASING.md").read_text(encoding="utf-8")
    for token in (
        "pyproject.toml",
        "package.json",
        "3.0.0",
        "git tag",
        "SHA-256",
        "SHA-1",
        "3.1.0",
        "LICENSE",
        "用户确认",
    ):
        assert token in releasing, token
    # No license has been selected by the user.  An empty placeholder is also a
    # failure: it would make the release documentation claim an artifact exists.
    assert not (ROOT / "LICENSE").exists(), "LICENSE must remain absent until the user selects one"


def test_round6_docs_and_start_scripts_no_longer_carry_stale_statements():
    for name in ("start.sh", "start.ps1"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "OPS_DEMO_MODE" not in text, name
        assert "OPS_SEED_DEMO" in text, name
    operations = (ROOT / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
    assert "-x backend/aam_portal" not in operations
    assert "bandit -q -r backend -ll -iii" in operations
    releasing = (ROOT / "docs" / "RELEASING.md").read_text(encoding="utf-8")
    assert "仍为 `3.0.0`" not in releasing
    assert "本轮交付时实测" not in releasing
    assert "保留注释步骤" not in releasing
    audit = (ROOT / "docs" / "RELEASE_AUDIT.md").read_text(encoding="utf-8")
    assert "历史快照（v3.0.0，2026-12-16）" in audit
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "由主分支合并方同步" not in readme
