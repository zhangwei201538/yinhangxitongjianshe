"""D-58: offline CD render acceptance, monolith retirement and demo-residue readiness."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import backend.domain_events.models  # noqa: F401 - D-88 v38 demo-table completeness
import backend.master_data.models  # noqa: F401 - D-88 v38 demo-table completeness
import backend.models.bank_platform  # noqa: F401 - register tables for Base.metadata
import backend.models.infra_ops  # noqa: F401 - register demo-check tables
import backend.models.obs_collab  # noqa: F401 - register demo-check tables
import backend.notification_center.models  # noqa: F401 - D-88 v38 demo-table completeness
import backend.workflow.models  # noqa: F401 - D-88 v38 demo-table completeness
from backend.core.database import Base
from backend.models.models import AuditChainHead, AuditLog, ServerAsset, SystemLog
from backend.scripts import prod_readiness_check as readiness
from backend.scripts import purge_demo_data
from backend.services.seed_service import DEMO_ASSET_HOSTNAMES

ROOT = Path(__file__).resolve().parent.parent


def _load_renderer():
    spec = importlib.util.spec_from_file_location(
        "cd_round5_render_standalone_prod", ROOT / "deploy" / "prod" / "render_standalone_prod.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _render(path: Path, *, include_monolith: bool = False) -> Path:
    renderer = _load_renderer()
    with contextlib.redirect_stdout(io.StringIO()):
        renderer.render(
            ROOT / "docker-compose.yml",
            path.parent,
            "example.invalid",
            path.stem.split(".")[-1],
            write=True,
            include_monolith=include_monolith,
        )
    return path


@pytest.fixture()
def demo_db(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'readiness-demo.db').as_posix()}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)
    with factory() as db:
        db.add(
            ServerAsset(
                hostname=DEMO_ASSET_HOSTNAMES[0],
                ip="10.250.0.9",
                port=22,
                ssh_user="ops",
                auth_type="simulated",
            )
        )
        db.add(
            ServerAsset(
                hostname="prod-real-node-01",
                ip="10.20.30.40",
                port=22,
                ssh_user="ops",
                auth_type="simulated",
            )
        )
        db.add(
            SystemLog(
                hostname="demo-host",
                service="demo",
                level="INFO",
                message="[DEMO-DATA] recognized residue fixture",
                source="test",
            )
        )
        db.add(
            SystemLog(
                hostname="prod-real-node-01",
                service="systemd",
                level="INFO",
                message="real production business log",
                source="test",
            )
        )
        db.commit()
    yield factory
    engine.dispose()


def _sqlite_factory(path: Path, tables=None):
    engine = create_engine(f"sqlite:///{path.as_posix()}", future=True)
    Base.metadata.create_all(engine, tables=list(tables) if tables is not None else None)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True), engine


def test_demo_residue_reuses_purge_recognition_and_strict_blocks_without_deleting(demo_db, tmp_path, capsys):
    from backend.scripts import prod_readiness_state_checks as state_checks

    with demo_db() as db:
        legacy_expected = purge_demo_data.collect_demo_counts(db, include_infra=True, include_obs=True)
    expected = {
        **legacy_expected,
        **{name: 0 for name in (*state_checks.STAGE_A_V38_TABLES, *state_checks.STAGE_A_V39_TABLES)},
    }
    assert expected["server_assets"] == 1
    assert expected["system_logs"] == 1
    assert sum(expected.values()) == 2

    result = readiness._demo_residue_check(demo_db)
    assert result["status"] == "warn"
    assert result["details"]["source"] == state_checks.DEMO_RESIDUE_SOURCE
    assert result["details"]["total"] == 2
    assert result["details"]["counts"] == expected
    assert result["details"]["nonzero_counts"] == {"server_assets": 1, "system_logs": 1}
    with demo_db() as db:
        # Readiness only reports; recognized demo rows and real rows are untouched.
        assert purge_demo_data.collect_demo_counts(db, include_infra=True, include_obs=True) == legacy_expected
        assert db.query(ServerAsset).count() == 2
        assert db.query(SystemLog).count() == 2

    compose = _render(tmp_path / "compose" / "docker-compose.prod.CLEAN.yml")
    args = ["--compose", str(compose), "--format", "json"]
    assert readiness.main(args, session_factory=demo_db) == 0
    non_strict = json.loads(capsys.readouterr().out)
    assert non_strict["strict"] is False and non_strict["ready"] is False
    assert non_strict["demo_residue"]["status"] == "warn"
    assert non_strict["demo_residue"]["details"]["total"] == 2
    assert "demo.residue" in non_strict["unresolved"]

    assert readiness.main(["--compose", str(compose), "--format", "markdown"], session_factory=demo_db) == 0
    markdown = capsys.readouterr().out
    assert "## 演示数据残留" in markdown
    assert "- 状态：**warn**" in markdown
    assert "| server_assets | 1 |" in markdown
    assert "`demo.residue`" in markdown

    assert readiness.main([*args, "--strict"], session_factory=demo_db) == 1
    strict = json.loads(capsys.readouterr().out)
    assert strict["strict"] is True and strict["ready"] is False
    assert strict["overall_status"] == "warn"
    assert strict["demo_residue"]["status"] == "warn"

    with demo_db() as db:
        purged = purge_demo_data.purge_demo_data(db, include_infra=True, include_obs=True, execute=True)
    assert purged["total"] == 2
    assert readiness.main([*args, "--strict"], session_factory=demo_db) == 0
    cleaned = json.loads(capsys.readouterr().out)
    assert cleaned["demo_residue"]["status"] == "pass"
    assert cleaned["demo_residue"]["details"]["total"] == 0
    assert cleaned["ready"] is True and cleaned["overall_status"] == "pass"
    with demo_db() as db:
        assert db.query(ServerAsset).count() == 1
        assert db.query(SystemLog).count() == 1


def test_demo_residue_unconfigured_not_applicable_partial_schema_and_failure(tmp_path, capsys):
    offline = readiness._demo_residue_check(None)
    assert offline["status"] == "unconfigured"
    assert offline["details"]["checked"] is False
    assert "未连接数据库" in offline["message"]

    audit_only, audit_engine = _sqlite_factory(
        tmp_path / "audit-only.db", [AuditChainHead.__table__, AuditLog.__table__]
    )
    try:
        not_applicable = readiness._demo_residue_check(audit_only)
        assert not_applicable["status"] == "not_applicable"
        assert not_applicable["details"]["present_tables"] == 0
        assert len(not_applicable["details"]["missing_tables"]) == len(readiness.DEMO_REQUIRED_TABLES)
    finally:
        audit_engine.dispose()

    partial, partial_engine = _sqlite_factory(tmp_path / "partial.db", [ServerAsset.__table__])
    try:
        incomplete = readiness._demo_residue_check(partial)
        assert incomplete["status"] == "unconfigured"
        assert incomplete["details"]["present_tables"] == 1
        assert "server_assets" not in incomplete["details"]["missing_tables"]
        assert "obs_wiki_docs" in incomplete["details"]["missing_tables"]
    finally:
        partial_engine.dispose()

    def broken_session_factory():
        raise RuntimeError("database unavailable")

    failed = readiness._demo_residue_check(broken_session_factory)
    assert failed["status"] == "fail"
    assert "RuntimeError" in failed["message"]
    compose = _render(tmp_path / "compose" / "docker-compose.prod.BROKEN.yml")
    assert readiness.main(["--compose", str(compose), "--format", "json"], session_factory=broken_session_factory) == 1
    emitted = json.loads(capsys.readouterr().out)
    assert emitted["demo_residue"]["status"] == "fail"
    assert emitted["overall_status"] == "fail"

    # Empty injected counts model a verified-clean database without opening one.
    assert (
        readiness.main(
            ["--compose", str(compose), "--format", "json", "--strict"],
            demo_counts={},
        )
        == 0
    )
    strict_clean = json.loads(capsys.readouterr().out)
    assert strict_clean["strict"] is True and strict_clean["ready"] is True
    assert strict_clean["demo_residue"]["status"] == "pass"


def test_rendered_compose_passes_offline_readiness_and_escape_hatch_fails(tmp_path, capsys):
    default = _render(tmp_path / "default" / "docker-compose.prod.DEFAULT.yml")
    assert readiness.main(["--compose", str(default), "--format", "json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["scope"] == "rendered-compose"
    assert report["compose_file"] == str(default)
    assert report["strict"] is False
    expected_ids = {
        "compose.load",
        "compose.monolith_absent",
        "compose.required_services",
        "compose.production_subsystems",
        "compose.loopback_ports",
        "compose.secret_hygiene",
        "compose.dependencies",
    }
    assert {check["id"] for check in report["checks"]} == expected_ids
    assert all(check["status"] == "pass" for check in report["checks"])
    assert report["summary"]["fail"] == 0
    assert report["demo_residue"]["status"] == "unconfigured"
    assert "demo.residue" in report["unresolved"]
    assert report["unresolved"] == ["demo.residue"]
    # Strict mode requires an explicit or database-backed demo verdict.
    assert readiness.main(["--compose", str(default), "--format", "json", "--strict"]) == 1
    assert json.loads(capsys.readouterr().out)["demo_residue"]["status"] == "unconfigured"

    # A default render has neither the service nor any dangling edge.
    doc = yaml.safe_load(default.read_text(encoding="utf-8"))
    assert "aether-api" not in doc["services"]
    assert "aether-api" not in default.read_text(encoding="utf-8")

    escaped = _render(
        tmp_path / "escape" / "docker-compose.prod.ESCAPE.yml", include_monolith=True
    )
    assert readiness.main(["--compose", str(escaped), "--format", "json"], demo_counts={}) == 1
    escaped_report = json.loads(capsys.readouterr().out)
    checks = {check["id"]: check for check in escaped_report["checks"]}
    assert checks["compose.monolith_absent"]["status"] == "fail"
    assert escaped_report["overall_status"] == "fail"
    assert escaped_report["summary"]["fail"] >= 1


def test_rendered_compose_readiness_detects_dangling_edge_unsafe_port_literal_secret_and_bad_yaml(
    tmp_path, capsys
):
    clean = _render(tmp_path / "tamper" / "docker-compose.prod.CLEAN.yml")
    doc = yaml.safe_load(clean.read_text(encoding="utf-8"))
    doc["services"]["bad-edge"] = {
        "image": "example.invalid/bad:latest",
        "ports": ["0.0.0.0:9999:9999"],
        "environment": {"OPS_SECRET_KEY": "hardcoded-secret-value", "OPS_DATA_KEY": "${OPS_DATA_KEY:-}"},
        "depends_on": {"aether-api": {"condition": "service_healthy"}},
    }
    del doc["services"]["obs-collab"]
    bad = tmp_path / "tamper" / "docker-compose.prod.BAD.yml"
    bad.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    assert readiness.main(["--compose", str(bad), "--format", "json"], demo_counts={}) == 1
    capsys.readouterr()
    report = json.loads(
        readiness.render_json(readiness.evaluate_readiness(compose_path=bad, demo_counts={}))
    )
    checks = {check["id"]: check for check in report["checks"]}
    for check_id in (
        "compose.monolith_absent",
        "compose.required_services",
        "compose.production_subsystems",
        "compose.loopback_ports",
        "compose.secret_hygiene",
        "compose.dependencies",
    ):
        assert checks[check_id]["status"] == "fail", check_id
    assert any("aether-api" in item for item in checks["compose.dependencies"]["details"]["problems"])
    assert any("0.0.0.0:9999:9999" in item for item in checks["compose.loopback_ports"]["details"]["problems"])
    assert any("OPS_SECRET_KEY" in item for item in checks["compose.secret_hygiene"]["details"]["problems"])
    # The hard-coded value is neither echoed as a secret nor accepted.
    assert "hardcoded-secret-value" not in readiness.render_json(report)

    malformed = tmp_path / "tamper" / "docker-compose.prod.MALFORMED.yml"
    malformed.write_text("services: [unclosed", encoding="utf-8")
    malformed_report = readiness.evaluate_readiness(compose_path=malformed, demo_counts={})
    assert [check["id"] for check in malformed_report["checks"]] == ["compose.load"]
    assert malformed_report["checks"][0]["status"] == "fail"
    assert malformed_report["ready"] is False and malformed_report["overall_status"] == "fail"
    assert readiness.main(["--compose", str(tmp_path / "missing.yml"), "--format", "json"]) == 1
    missing_report = json.loads(capsys.readouterr().out)
    assert [check["id"] for check in missing_report["checks"]] == ["compose.load"]
    assert missing_report["checks"][0]["status"] == "fail"
    assert missing_report["ready"] is False


def test_readiness_standalone_load_does_not_import_sqlalchemy_models_or_purge():
    readiness_path = str(ROOT / "backend" / "scripts" / "prod_readiness_check.py")
    code = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('readiness_standalone', {readiness_path!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(module)\n"
        "assert 'sqlalchemy' not in sys.modules, 'sqlalchemy imported at module load'\n"
        "assert 'backend.scripts.purge_demo_data' not in sys.modules, 'purge imported at module load'\n"
        "assert 'yaml' not in sys.modules, 'yaml imported at module load'\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_prod_readme_documents_monolith_escape_offline_gate_demo_residue_and_bundle_rollback():
    readme = (ROOT / "deploy" / "prod" / "README.md").read_text(encoding="utf-8")
    for token in (
        "--include-monolith",
        "新渲染默认剔除已弃用的 `aether-api` 单体",
        "回滚=使用旧 bundle 的 compose",
        "旧 bundle",
        "deploy/prod/docker-compose.ha.yml",
        "aether-api-1",
        "demo_residue",
        "--compose",
        "--strict",
        "purge_demo_data --include-infra --include-obs",
    ):
        assert token in readme, token
