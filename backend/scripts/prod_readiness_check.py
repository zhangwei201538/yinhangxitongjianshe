"""Offline production-readiness report for security and compliance controls.

The check is intentionally static for external infrastructure: it reports
``configured`` only when a usable plug-in/configuration is registered and never
claims that an unconfigured KMS, Vault, GM, LDAP, Harbor or SIEM integration is
ready. The audit-chain check reads the configured database, and WORM archives
are verified locally without extracting or modifying them.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.core.config import _weak_secret, password_is_strong, settings
from backend.scripts.prod_readiness_common import (
    DEMO_CHECK_ID,
    DEMO_UNRESOLVED_STATUSES,
    FORMATS,
    READY_STATUSES,
    SCHEMA_VERSION,
    STATUS_KEYS,
    UNRESOLVED_STATUSES,
    _check,
    _exception_summary,
    _utc_iso,
)
from backend.scripts.prod_readiness_compose_checks import (
    RENDER_REQUIRED_SERVICES,
    RENDER_SUBSYSTEM_PORTS,
    _compose_checks,
    _compose_dependency_problems,
    _compose_port_problems,
    _sensitive_key,
    _sensitive_value_problem,
)
from backend.scripts.prod_readiness_config_checks import (
    _database_pool_check,
    _gates_checks,
    _int_setting,
    _secrets_checks,
    _strength_check,
)
from backend.scripts.prod_readiness_external_checks import (
    _gm_check,
    _harbor_check,
    _ldap_check,
    _load_security_statuses,
    _module_available,
    _secret_provider_check,
    _siem_check,
)
from backend.scripts.prod_readiness_report import (
    _assemble_report,
    _md_cell,
    render_json,
    render_markdown,
    render_report,
)
from backend.scripts.prod_readiness_state_checks import (
    DEMO_REQUIRED_TABLES,
    _audit_chain_check,
    _demo_residue_check,
    _demo_result_from_counts,
    _latest_archive,
    _worm_check,
)

# Keep private compatibility names importable for existing script-level callers.
_REEXPORTED_API = (
    _weak_secret,
    password_is_strong,
    DEMO_CHECK_ID,
    DEMO_UNRESOLVED_STATUSES,
    FORMATS,
    READY_STATUSES,
    SCHEMA_VERSION,
    STATUS_KEYS,
    UNRESOLVED_STATUSES,
    _check,
    _exception_summary,
    _utc_iso,
    RENDER_REQUIRED_SERVICES,
    RENDER_SUBSYSTEM_PORTS,
    _compose_dependency_problems,
    _compose_port_problems,
    _sensitive_key,
    _sensitive_value_problem,
    _int_setting,
    _strength_check,
    _module_available,
    _md_cell,
    render_json,
    render_markdown,
    render_report,
    DEMO_REQUIRED_TABLES,
    _demo_result_from_counts,
    _latest_archive,
)


def evaluate_readiness(
    settings_obj: Any | None = None,
    *,
    strict: bool = False,
    session_factory: Callable[[], Any] | None = None,
    archive_dir: str | Path | None = None,
    cipher_status: Mapping[str, Any] | None = None,
    secret_status: Mapping[str, Any] | None = None,
    ldap_dependency_available: bool | None = None,
    now: datetime | None = None,
    compose_path: str | Path | None = None,
    demo_counts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a serializable readiness report without contacting external services.

    Without ``compose_path`` this is the production-host readiness report (runtime
    settings, DB audit chain, WORM and demo residue). With ``compose_path`` it is an
    offline rendered-compose acceptance report: only static compose checks and demo
    residue inspection (when a session factory or counts are supplied) run.
    """
    if compose_path is not None:
        compose = Path(compose_path)
        checks = _compose_checks(compose)
        demo = _demo_residue_check(session_factory, counts=demo_counts)
        return _assemble_report(
            checks,
            demo,
            environment="",
            strict=strict,
            now=now,
            scope="rendered-compose",
            compose_file=str(compose),
        )

    current = settings_obj if settings_obj is not None else settings
    if session_factory is None:
        from backend.core.database import SessionLocal

        session_factory = SessionLocal
    cipher, secret, cipher_error, secret_error = _load_security_statuses(cipher_status, secret_status)
    checks: list[dict[str, Any]] = []
    checks.extend(_secrets_checks(current))
    checks.extend(_gates_checks(current))
    checks.extend(
        [
            _secret_provider_check("kms", "KMS", secret, secret_error),
            _secret_provider_check("vault", "Vault", secret, secret_error),
            _gm_check(cipher, cipher_error),
            _ldap_check(current, ldap_dependency_available),
            _harbor_check(current),
            _siem_check(current),
            _database_pool_check(current),
            _audit_chain_check(session_factory),
            _worm_check(current, archive_dir),
        ]
    )
    demo = _demo_residue_check(session_factory, counts=demo_counts)
    return _assemble_report(
        checks,
        demo,
        environment=str(getattr(current, "ENVIRONMENT", "") or ""),
        strict=strict,
        now=now,
        scope="production",
    )


# Friendly alias for callers that treat the script as a gate function.
run_checks = evaluate_readiness


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="AETHER-OPS 银行业投产前安全与合规就绪自检（离线运行，不调用外部基建）"
    )
    parser.add_argument("--format", choices=FORMATS, default="markdown", help="报告输出格式（默认 markdown）")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="严格退出码：只要存在 fail/warn/unconfigured 或未配置项即返回 1",
    )
    parser.add_argument(
        "--compose",
        type=Path,
        default=None,
        metavar="FILE",
        help="对渲染后的生产 compose 做离线静态验收（跳过主机运行时检查；未显式注入数据库时不连接数据库）",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    settings_obj: Any | None = None,
    session_factory: Callable[[], Any] | None = None,
    archive_dir: str | Path | None = None,
    cipher_status: Mapping[str, Any] | None = None,
    secret_status: Mapping[str, Any] | None = None,
    ldap_dependency_available: bool | None = None,
    demo_counts: Mapping[str, Any] | None = None,
) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    report = evaluate_readiness(
        settings_obj,
        strict=bool(args.strict),
        session_factory=session_factory,
        archive_dir=archive_dir,
        cipher_status=cipher_status,
        secret_status=secret_status,
        ldap_dependency_available=ldap_dependency_available,
        compose_path=args.compose,
        demo_counts=demo_counts,
    )
    print(render_report(report, args.format))
    if args.strict:
        return 0 if report["ready"] else 1
    return 1 if int(report["summary"]["fail"]) > 0 or report["demo_residue"]["status"] == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())
