"""D-48 regression tests for the offline production-readiness report."""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.models.models import AuditChainHead, AuditLog, Base
from backend.scripts import prod_readiness_check as readiness
from backend.services.audit_service import record_audit


def _make_settings(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "S3cureSigningKey-9f2b7c4e1a6d8f30b5c9e2a7d4f6c1b8",
        "DATA_KEY": "D4taEncryptionKey-7a1c9e3f5b2d8c40e6f1a9b3c7d2e5f8",
        "DEFAULT_ADMIN_PASS": "B@nkOps#Admin2026!9Q",
        "METRICS_TOKEN": "M9tr1cScrapeToken-3f7a2c9e5b1d8f40a6c2e9b7d3f5a1c8",
        "REQUIRE_CHANGE_TICKET": True,
        "SUPPLY_CHAIN_GATE_REQUIRED": True,
        "SUPPLY_CHAIN_GATE_ENABLED": True,
        "PIPELINE_LIVE_ENABLED": True,
        "REGISTRY_MODE": "harbor",
        "REGISTRY_MODE_RAW": "harbor",
        "CSP_STRICT_STYLE": True,
        "REGISTRY_ALLOWED_HOSTS": ["harbor.bank.test"],
        "REGISTRY_CREDENTIALS": {
            "dev": ("dev-reader", "Dev-Reader-Pass#2026-a"),
            "preprod": ("pre-reader", "Pre-Reader-Pass#2026-b"),
            "prod": ("prod-reader", "Prod-Reader-Pass#2026-c"),
        },
        "REGISTRY_CA_FILE": "",
        "LDAP_ENABLED": True,
        "LDAP_SERVER_URL": "ldaps://ldap.bank.test",
        "LDAP_BASE_DN": "dc=bank,dc=test",
        "LDAP_BIND_DN": "cn=svc-readiness,dc=bank,dc=test",
        "LDAP_BIND_PASSWORD": "Ldap-Bind#Secret-2026",
        "LDAP_USE_SSL": True,
        "SIEM_WEBHOOK_URL": "https://siem.bank.test/ingest/audit",
        "SIEM_WEBHOOK_TOKEN": "Siem-Bearer#Secret-2026",
        "DATABASE_URL": "postgresql://ops:Db-Pass#Secret-2026@db.bank.test:5432/ops",
        "DB_POOL_SIZE": 20,
        "DB_MAX_OVERFLOW": 40,
        "DB_POOL_RECYCLE": 900,
        "DB_POOL_TIMEOUT": 15,
        "DB_STATEMENT_TIMEOUT_MS": 15000,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _cipher_status(*, available: bool = True) -> dict[str, dict[str, Any]]:
    state = "available" if available else "unconfigured"
    return {
        name: {
            "name": name,
            "algorithm": "SM3/SM4 test contract",
            "available": available,
            "status": state,
        }
        for name in ("sm3", "sm4")
    }


def _secret_status(*, configured: bool = True) -> dict[str, dict[str, Any]]:
    return {
        name: {
            "name": name,
            "configured": configured,
            "implemented": configured,
            "status": "configured" if configured else "unconfigured",
        }
        for name in ("kms", "vault")
    }


def _audit_session(*, rows: int = 2, tamper_second: bool = False):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine, tables=[AuditChainHead.__table__, AuditLog.__table__])
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)
    with factory() as db:
        for index in range(rows):
            record_audit(
                db,
                username="readiness-test",
                module="COMPLIANCE",
                action=f"READINESS_CHAIN_{index + 1}",
                target="temporary-sqlite",
                detail=f"审计链回归样本 {index + 1}",
            )
        if tamper_second:
            last = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
            assert last is not None
            db.execute(
                text("UPDATE audit_logs SET detail=:detail WHERE id=:id"),
                {"detail": "tampered after sealing", "id": last.id},
            )
            db.commit()
    return factory


def _write_bundle(
    directory: Path,
    name: str = "compliance-bundle-valid.zip",
    *,
    chain_ok: bool = True,
    tamper_payload: bool = False,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    payload = b'{"events": []}\n'
    files = [
        {
            "path": "data/audit_logs.json",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "size": len(payload),
        }
    ]
    manifest = {
        "schema_version": 1,
        "bundle_id": "readiness-test-bundle",
        "generated_at": "2026-12-20T00:00:00Z",
        "range": {"start": "2026-12-01T00:00:00Z", "end": "2026-12-20T00:00:00Z"},
        "hash_algorithm": "sha256",
        "files": files,
        "audit_chain": {
            "ok": chain_ok,
            "checked": 2,
            "legacy_prefix": 0,
            "first_break_id": None if chain_ok else 2,
        },
        "worm": {"write_once": True, "archive_mode": "0444", "manifest_signature": "manifest.sha256"},
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    signature = f"{hashlib.sha256(manifest_bytes).hexdigest()}  manifest.json\n".encode("ascii")
    target = directory / name
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data/audit_logs.json", b"tampered" if tamper_payload else payload)
        archive.writestr("manifest.json", manifest_bytes)
        archive.writestr("manifest.sha256", signature)
    return target


def _by_id(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {check["id"]: check for check in report["checks"]}


def _main_args(tmp_path: Path) -> dict[str, Any]:
    return {"archive_dir": tmp_path / "archives"}


def test_unconfigured_controls_emit_honest_statuses_in_json_and_markdown(tmp_path, capsys):
    weak = _make_settings(
        SECRET_KEY="",
        DATA_KEY="",
        DEFAULT_ADMIN_PASS="",
        METRICS_TOKEN="",
        REQUIRE_CHANGE_TICKET=False,
        SUPPLY_CHAIN_GATE_REQUIRED=False,
        PIPELINE_LIVE_ENABLED=False,
        REGISTRY_MODE="simulation",
        REGISTRY_MODE_RAW="simulation",
        CSP_STRICT_STYLE=False,
        LDAP_ENABLED=False,
        LDAP_SERVER_URL="",
        LDAP_BASE_DN="",
        LDAP_BIND_DN="",
        LDAP_BIND_PASSWORD="",
        LDAP_USE_SSL=False,
        SIEM_WEBHOOK_URL="",
        SIEM_WEBHOOK_TOKEN="",
        DATABASE_URL="sqlite://",
    )
    report = readiness.evaluate_readiness(
        weak,
        session_factory=_audit_session(rows=0),
        archive_dir=tmp_path / "missing-archives",
        cipher_status=_cipher_status(available=False),
        secret_status=_secret_status(configured=False),
        ldap_dependency_available=False,
    )
    checks = _by_id(report)

    assert report["schema_version"] == 1
    assert report["summary"]["total"] == len(report["checks"]) == 19
    assert sum(report["summary"][key] for key in readiness.STATUS_KEYS) == 19
    assert report["ready"] is False and report["overall_status"] == "fail"
    for name in ("ops_secret_key", "ops_data_key", "ops_admin_pass", "ops_metrics_token", "independence"):
        assert checks[f"secrets.{name}"]["status"] == "fail"
    assert checks["gates.require_change_ticket"]["status"] == "warn"
    assert checks["gates.supply_chain_gate_required"]["status"] == "warn"
    assert checks["gates.pipeline_live_enabled"]["status"] == "pass"
    assert checks["gates.registry_mode"]["status"] == "warn"
    assert checks["gates.csp_strict_style"]["status"] == "warn"
    for name in ("kms", "vault", "gm_sm3_sm4", "ldap_ad", "harbor", "siem_webhook"):
        assert checks[f"external.{name}"]["status"] == "unconfigured"
        assert checks[f"external.{name}"]["status"] not in readiness.READY_STATUSES
    assert checks["database.pool"]["status"] == "warn"
    assert checks["audit.hash_chain"]["status"] == "pass"
    assert checks["audit.hash_chain"]["details"]["checked"] == 0
    assert checks["worm.latest_archive"]["status"] == "unconfigured"

    parsed = json.loads(readiness.render_json(report))
    assert parsed["ready"] is False and parsed["strict"] is False
    assert any(item["status"] == "unconfigured" for item in parsed["checks"])
    markdown = readiness.render_markdown(report)
    assert "# 银行业投产前安全与合规就绪报告" in markdown
    assert "**fail（存在阻断项）**" in markdown
    assert "| 外部基建 | KMS SecretProvider | unconfigured |" in markdown
    assert "| WORM 归档 | 最近 WORM 合规归档包 | unconfigured |" in markdown
    assert "`external.kms`" in markdown and "`external.siem_webhook`" in markdown
    assert json.loads(readiness.render_report(report, "json"))["tool"] == "prod_readiness_check"
    with pytest.raises(ValueError):
        readiness.render_report(report, "xml")

    common = {
        "settings_obj": weak,
        "session_factory": _audit_session(rows=0),
        "cipher_status": _cipher_status(available=False),
        "secret_status": _secret_status(configured=False),
        "ldap_dependency_available": False,
        **_main_args(tmp_path),
    }
    assert readiness.main(["--format", "json"], **common) == 1
    emitted = json.loads(capsys.readouterr().out)
    assert emitted["ready"] is False and emitted["summary"]["fail"] > 0
    assert readiness.main(["--format", "markdown", "--strict"], **common) == 1
    assert "## 未就绪项" in capsys.readouterr().out


def test_strict_exit_code_only_promotes_warn_and_unconfigured_without_hard_fail(tmp_path, capsys):
    settings_obj = _make_settings(
        REGISTRY_MODE="simulation",
        REGISTRY_MODE_RAW="simulation",
        LDAP_ENABLED=False,
        SIEM_WEBHOOK_URL="",
        SIEM_WEBHOOK_TOKEN="",
    )
    common = {
        "settings_obj": settings_obj,
        "session_factory": _audit_session(rows=2),
        "cipher_status": _cipher_status(available=False),
        "secret_status": _secret_status(configured=False),
        "ldap_dependency_available": False,
        **_main_args(tmp_path),
    }
    archive = _write_bundle(tmp_path / "archives")
    assert archive.exists()
    report = readiness.evaluate_readiness(**common)

    assert report["summary"]["fail"] == 0
    assert report["summary"]["warn"] >= 1 and report["summary"]["unconfigured"] >= 1
    assert report["ready"] is False and report["overall_status"] == "warn"
    checks = _by_id(report)
    assert checks["gates.registry_mode"]["status"] == "warn"
    assert checks["external.harbor"]["status"] == "unconfigured"
    assert checks["audit.hash_chain"]["status"] == "pass"

    assert readiness.main(["--format", "json"], **common) == 0
    non_strict = json.loads(capsys.readouterr().out)
    assert non_strict["strict"] is False and non_strict["ready"] is False
    assert readiness.main(["--format", "json", "--strict"], **common) == 1
    strict = json.loads(capsys.readouterr().out)
    assert strict["strict"] is True and strict["ready"] is False
    assert readiness.main(["--format", "markdown", "--strict"], **common) == 1
    assert "**warn（存在未就绪项）**" in capsys.readouterr().out


def test_strong_configuration_with_plugged_in_backends_is_ready_and_exits_zero(tmp_path, capsys):
    settings_obj = _make_settings()
    archive = _write_bundle(tmp_path / "archives")
    report = readiness.evaluate_readiness(
        settings_obj,
        session_factory=_audit_session(rows=2),
        archive_dir=archive.parent,
        cipher_status=_cipher_status(available=True),
        secret_status=_secret_status(configured=True),
        ldap_dependency_available=True,
    )
    checks = _by_id(report)

    assert report["ready"] is True and report["overall_status"] == "pass"
    assert report["summary"]["total"] == 19
    assert report["summary"]["pass"] == 13 and report["summary"]["configured"] == 6
    assert report["summary"]["fail"] == report["summary"]["warn"] == 0
    assert report["summary"]["unconfigured"] == 0 and report["unresolved"] == []
    assert all(check["status"] in readiness.READY_STATUSES for check in report["checks"])
    for name in ("kms", "vault", "gm_sm3_sm4", "ldap_ad", "harbor", "siem_webhook"):
        assert checks[f"external.{name}"]["status"] == "configured"
    assert checks["gates.pipeline_live_enabled"]["status"] == "pass"
    assert checks["database.pool"]["status"] == "pass"
    assert checks["audit.hash_chain"]["details"] == {
        "ok": True,
        "checked": 2,
        "legacy_prefix": 0,
        "first_break_id": None,
    }
    assert checks["worm.latest_archive"]["status"] == "pass"
    assert checks["worm.latest_archive"]["details"]["files_checked"] == 1

    json_text = readiness.render_json(report)
    markdown = readiness.render_markdown(report)
    for secret_value in (
        settings_obj.SECRET_KEY,
        settings_obj.DATA_KEY,
        settings_obj.DEFAULT_ADMIN_PASS,
        settings_obj.METRICS_TOKEN,
        settings_obj.LDAP_BIND_PASSWORD,
        settings_obj.SIEM_WEBHOOK_TOKEN,
        "Db-Pass#Secret-2026",
        "Dev-Reader-Pass#2026-a",
        "Pre-Reader-Pass#2026-b",
        "Prod-Reader-Pass#2026-c",
    ):
        assert secret_value not in json_text
        assert secret_value not in markdown
    assert "# 银行业投产前安全与合规就绪报告" in markdown
    assert "**pass（通过）**" in markdown
    assert "| pass |" in markdown and "| configured |" in markdown
    assert "| 外部基建 | Harbor 镜像仓库 | configured |" in markdown
    assert markdown.rstrip().endswith("- 无")

    common = {
        "settings_obj": settings_obj,
        "session_factory": _audit_session(rows=2),
        "cipher_status": _cipher_status(available=True),
        "secret_status": _secret_status(configured=True),
        "ldap_dependency_available": True,
        "archive_dir": archive.parent,
    }
    assert readiness.main(["--format", "json", "--strict"], **common) == 0
    emitted = json.loads(capsys.readouterr().out)
    assert emitted["strict"] is True and emitted["ready"] is True and emitted["overall_status"] == "pass"
    assert readiness.main(["--format", "markdown", "--strict"], **common) == 0
    assert "**pass（通过）**" in capsys.readouterr().out


def test_weak_reused_secrets_gate_gaps_and_incomplete_external_config_are_flagged(tmp_path):
    reused = "R3used-Key-Material-0123456789abcdef0123456789abcdef"
    settings_obj = _make_settings(
        SECRET_KEY=reused,
        DATA_KEY=reused,
        METRICS_TOKEN=reused,
        DEFAULT_ADMIN_PASS="admin123",
        REQUIRE_CHANGE_TICKET=False,
        SUPPLY_CHAIN_GATE_REQUIRED=True,
        SUPPLY_CHAIN_GATE_ENABLED=False,
        CSP_STRICT_STYLE=False,
        REGISTRY_ALLOWED_HOSTS=[],
        REGISTRY_CREDENTIALS={
            "dev": ("shared-reader", "Reused-Registry-Pass#2026"),
            "preprod": ("shared-reader", "Reused-Registry-Pass#2026"),
            "prod": ("prod-reader", ""),
        },
        REGISTRY_CA_FILE="/definitely/missing/private-ca.pem",
        SIEM_WEBHOOK_URL="http://siem.bank.test/ingest",
        SIEM_WEBHOOK_TOKEN="token-present",
        DB_POOL_SIZE=0,
    )
    report = readiness.evaluate_readiness(
        settings_obj,
        session_factory=_audit_session(rows=1),
        archive_dir=tmp_path / "no-archives",
        cipher_status=_cipher_status(available=True),
        secret_status=_secret_status(configured=True),
        ldap_dependency_available=False,
    )
    checks = _by_id(report)

    assert checks["secrets.ops_secret_key"]["status"] == "pass"
    assert checks["secrets.ops_data_key"]["status"] == "pass"
    assert checks["secrets.ops_admin_pass"]["status"] == "fail"
    assert checks["secrets.ops_metrics_token"]["status"] == "pass"
    independence = checks["secrets.independence"]
    assert independence["status"] == "fail"
    assert "OPS_SECRET_KEY == OPS_DATA_KEY" in independence["message"]
    assert "OPS_SECRET_KEY == OPS_METRICS_TOKEN" in independence["message"]
    assert "OPS_DATA_KEY == OPS_METRICS_TOKEN" in independence["message"]
    assert reused not in json.dumps(report, ensure_ascii=False)
    assert "admin123" not in json.dumps(report, ensure_ascii=False)

    assert checks["gates.require_change_ticket"]["status"] == "warn"
    assert checks["gates.supply_chain_gate_required"]["status"] == "warn"
    assert checks["gates.supply_chain_gate_required"]["details"]["gate_enabled"] is False
    assert checks["gates.csp_strict_style"]["status"] == "warn"
    assert checks["external.kms"]["status"] == "configured"
    assert checks["external.ldap_ad"]["status"] == "unconfigured"
    assert checks["external.ldap_ad"]["details"]["ldap3_available"] is False
    harbor = checks["external.harbor"]
    assert harbor["status"] == "unconfigured"
    assert harbor["details"]["allowed_hosts_count"] == 0
    assert harbor["details"]["credentials"]["prod"]["password_configured"] is False
    assert any("复用同一用户名" in issue for issue in harbor["details"]["issues"])
    assert any("CA 文件不存在" in issue for issue in harbor["details"]["issues"])
    assert "Reused-Registry-Pass#2026" not in json.dumps(report, ensure_ascii=False)
    assert checks["external.siem_webhook"]["status"] == "unconfigured"
    assert "HTTPS" in checks["external.siem_webhook"]["message"]
    assert checks["database.pool"]["status"] == "fail"
    assert report["ready"] is False and report["overall_status"] == "fail"


def test_audit_chain_tampering_is_a_hard_failure_both_with_and_without_strict(tmp_path, capsys):
    settings_obj = _make_settings()
    archive = _write_bundle(tmp_path / "archives")
    common = {
        "settings_obj": settings_obj,
        "cipher_status": _cipher_status(available=True),
        "secret_status": _secret_status(configured=True),
        "ldap_dependency_available": True,
        "archive_dir": archive.parent,
    }
    report = readiness.evaluate_readiness(session_factory=_audit_session(rows=2, tamper_second=True), **common)
    audit = _by_id(report)["audit.hash_chain"]
    assert audit["status"] == "fail"
    assert audit["details"]["ok"] is False
    assert audit["details"]["checked"] == 2
    assert audit["details"]["first_break_id"] == 2
    assert report["ready"] is False and report["overall_status"] == "fail"
    assert report["summary"]["fail"] == 1

    assert readiness.main(
        ["--format", "json"], session_factory=_audit_session(rows=2, tamper_second=True), **common
    ) == 1
    assert json.loads(capsys.readouterr().out)["summary"]["fail"] == 1
    assert readiness.main(
        ["--format", "json", "--strict"], session_factory=_audit_session(rows=2, tamper_second=True), **common
    ) == 1
    assert json.loads(capsys.readouterr().out)["ready"] is False


def test_audit_check_reports_database_failure_as_fail_instead_of_raising(tmp_path):
    def broken_session_factory():
        raise RuntimeError("temporary database unavailable")

    report = readiness.evaluate_readiness(
        _make_settings(),
        session_factory=broken_session_factory,
        archive_dir=tmp_path / "no-archives",
        cipher_status=_cipher_status(available=True),
        secret_status=_secret_status(configured=True),
        ldap_dependency_available=True,
    )
    audit = _by_id(report)["audit.hash_chain"]
    assert audit["status"] == "fail"
    assert "RuntimeError" in audit["message"]
    assert report["ready"] is False and report["overall_status"] == "fail"


def test_worm_latest_archive_unconfigured_valid_corrupt_and_embedded_chain_fail(tmp_path):
    settings_obj = _make_settings()
    missing = readiness._worm_check(settings_obj, tmp_path / "missing")
    assert missing["status"] == "unconfigured"

    archives = tmp_path / "archives"
    assert readiness._worm_check(settings_obj, archives)["status"] == "unconfigured"

    valid = _write_bundle(archives, "compliance-bundle-old-valid.zip")
    os.utime(valid, (1_700_000_000, 1_700_000_000))
    good = readiness._worm_check(settings_obj, archives)
    assert good["status"] == "pass"
    assert good["details"]["archive"] == valid.name
    assert good["details"]["files_checked"] == 1
    assert len(good["details"]["archive_sha256"]) == 64

    corrupt = archives / "compliance-bundle-new-corrupt.zip"
    corrupt.write_bytes(b"not a zip archive")
    os.utime(corrupt, (1_700_000_100, 1_700_000_100))
    bad = readiness._worm_check(settings_obj, archives)
    assert bad["status"] == "fail"
    assert bad["details"]["archive"] == corrupt.name
    assert "not a valid zip archive" in bad["details"]["error"]

    broken_chain_dir = tmp_path / "broken-chain"
    _write_bundle(broken_chain_dir, "compliance-bundle-broken-chain.zip", chain_ok=False)
    broken_chain = readiness._worm_check(settings_obj, broken_chain_dir)
    assert broken_chain["status"] == "fail"
    assert "审计链结论为损坏" in broken_chain["message"]

    tampered_dir = tmp_path / "tampered"
    _write_bundle(tampered_dir, "compliance-bundle-tampered.zip", tamper_payload=True)
    tampered = readiness._worm_check(settings_obj, tampered_dir)
    assert tampered["status"] == "fail"
    assert "sha256" in tampered["details"]["error"].lower()

    not_a_dir = tmp_path / "file-not-dir"
    not_a_dir.write_text("x", encoding="utf-8")
    assert readiness._worm_check(settings_obj, not_a_dir)["status"] == "fail"


@pytest.mark.parametrize(
    ("overrides", "expected_status"),
    [
        ({"DATABASE_URL": "sqlite://"}, "warn"),
        ({"DATABASE_URL": "postgresql://db.bank.test/ops"}, "pass"),
        ({"DATABASE_URL": "postgresql://db.bank.test/ops", "DB_POOL_SIZE": 0}, "fail"),
        ({"DATABASE_URL": "postgresql://db.bank.test/ops", "DB_STATEMENT_TIMEOUT_MS": 0}, "fail"),
        ({"DATABASE_URL": "unknown://db.bank.test/ops"}, "fail"),
    ],
)
def test_database_pool_configuration_checks(overrides, expected_status):
    result = readiness._database_pool_check(_make_settings(**overrides))
    assert result["status"] == expected_status
    assert "DB_POOL_SIZE" in str(result["details"]) or "pool_size" in result["details"]
    text = json.dumps(result, ensure_ascii=False)
    assert "Db-Pass#Secret-2026" not in text


def test_stage_a_v38_v39_tables_are_required_and_v39_demo_seed_is_counted_without_deleting():
    import backend.domain_events.models  # noqa: F401
    import backend.master_data.models  # noqa: F401
    import backend.notification_center.models  # noqa: F401
    import backend.workflow.models  # noqa: F401
    from backend.itsm_hub import mvp_models  # noqa: F401
    from backend.itsm_hub.demo_seed import seed_itsm_stage_a_demo
    from backend.scripts import prod_readiness_state_checks as state_checks
    from backend.scripts.prod_readiness_state_checks import (
        STAGE_A_V38_TABLES,
        STAGE_A_V39_TABLES,
    )

    assert set(STAGE_A_V38_TABLES) | set(STAGE_A_V39_TABLES) <= set(readiness.DEMO_REQUIRED_TABLES)
    assert len(STAGE_A_V38_TABLES) == 19 and len(STAGE_A_V39_TABLES) == 8
    assert len(readiness.DEMO_REQUIRED_TABLES) == 48

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)
    try:
        with factory() as db:
            created = seed_itsm_stage_a_demo(db)
            assert sum(created.values()) == 8
        result = readiness._demo_residue_check(factory)
        assert result["status"] == "warn"
        assert result["details"]["source"] == state_checks.DEMO_RESIDUE_SOURCE
        assert result["details"]["total"] == 8
        expected_nonzero = {name: 1 for name in STAGE_A_V39_TABLES}
        assert result["details"]["nonzero_counts"] == expected_nonzero
        assert all(result["details"]["counts"][name] == 0 for name in STAGE_A_V38_TABLES)
        with factory() as db:
            assert db.query(mvp_models.ItsmProblem).count() == 1
            assert db.query(mvp_models.ItsmKnowledgeArticle).count() == 1
    finally:
        engine.dispose()
