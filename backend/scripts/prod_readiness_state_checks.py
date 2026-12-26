"""Read-only database audit-chain, WORM archive and demo-residue checks."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.scripts.prod_readiness_common import DEMO_CHECK_ID, _check, _exception_summary, _utc_iso

_LEGACY_DEMO_REQUIRED_TABLES = (
    "server_assets",
    "notification_channels",
    "alert_rules",
    "alert_events",
    "metric_snapshots",
    "system_logs",
    "infra_clusters",
    "infra_hosts",
    "infra_host_inspections",
    "infra_middleware_params",
    "infra_network_policies",
    "infra_dr_drills",
    "obs_alert_rules",
    "obs_incidents",
    "obs_incident_responders",
    "obs_incident_timeline",
    "obs_log_entries",
    "obs_oncall_shifts",
    "obs_routing_rules",
    "obs_trace_spans",
    "obs_wiki_docs",
)

STAGE_A_V38_TABLES = (
    "workflow_definitions",
    "workflow_instances",
    "workflow_instance_stages",
    "workflow_decisions",
    "workflow_delegations",
    "workflow_events",
    "domain_events_outbox",
    "domain_event_consumer_offsets",
    "domain_event_deliveries",
    "domain_event_dead_letters",
    "notification_subscriptions",
    "notification_preferences",
    "notification_oncall_agents",
    "notification_digests",
    "notification_deliveries",
    "notification_delivery_attempts",
    "master_organizations",
    "master_vendors",
    "master_service_catalog",
)
STAGE_A_V39_TABLES = (
    "itsm_business_calendars",
    "itsm_sla_policies",
    "itsm_sla_trackers",
    "itsm_problems",
    "itsm_problem_incident_links",
    "itsm_known_errors",
    "itsm_knowledge_articles",
    "itsm_improvement_actions",
)
DEMO_REQUIRED_TABLES = (
    *_LEGACY_DEMO_REQUIRED_TABLES,
    *STAGE_A_V38_TABLES,
    *STAGE_A_V39_TABLES,
)

DEMO_RESIDUE_SOURCE = (
    "purge_demo_data.collect_demo_counts(include_infra=True, include_obs=True)"
    "+stage_a_v38_v39"
)


def _stage_a_demo_counts(db: Any) -> dict[str, int]:
    """Count only recognizable Stage A fixtures; v38 has no demo seed.

    v39 rows seeded by ``itsm_hub.demo_seed`` carry fixed DEMO numbers/codes.
    Real ITSM rows never match these exact markers. The v38 tables are still
    reported (as zeroes) so every required table has an auditable count.
    """
    from backend.itsm_hub.demo_seed import (
        ACTION_NO,
        ARTICLE_NO,
        CALENDAR_CODE,
        INCIDENT_REF,
        KNOWN_ERROR_NO,
        POLICY_CODE,
        PROBLEM_NO,
    )
    from backend.itsm_hub.mvp_models import (
        ItsmBusinessCalendar,
        ItsmImprovementAction,
        ItsmKnowledgeArticle,
        ItsmKnownError,
        ItsmProblem,
        ItsmProblemIncidentLink,
        ItsmSlaPolicy,
        ItsmSlaTracker,
    )

    counts = {name: 0 for name in STAGE_A_V38_TABLES}
    policy_ids = [
        row[0] for row in db.query(ItsmSlaPolicy.id).filter(ItsmSlaPolicy.code == POLICY_CODE).all()
    ]
    problem_ids = [
        row[0] for row in db.query(ItsmProblem.id).filter(ItsmProblem.problem_no == PROBLEM_NO).all()
    ]
    counts["itsm_business_calendars"] = (
        db.query(ItsmBusinessCalendar).filter(ItsmBusinessCalendar.code == CALENDAR_CODE).count()
    )
    counts["itsm_sla_policies"] = len(policy_ids)
    counts["itsm_problems"] = len(problem_ids)
    counts["itsm_problem_incident_links"] = (
        db.query(ItsmProblemIncidentLink)
        .filter(
            ItsmProblemIncidentLink.incident_ref == INCIDENT_REF,
            ItsmProblemIncidentLink.linked_by == "demo-seed",
        )
        .count()
    )
    counts["itsm_known_errors"] = (
        db.query(ItsmKnownError).filter(ItsmKnownError.known_error_no == KNOWN_ERROR_NO).count()
    )
    counts["itsm_knowledge_articles"] = (
        db.query(ItsmKnowledgeArticle).filter(ItsmKnowledgeArticle.article_no == ARTICLE_NO).count()
    )
    counts["itsm_improvement_actions"] = (
        db.query(ItsmImprovementAction).filter(ItsmImprovementAction.action_no == ACTION_NO).count()
    )
    if policy_ids and problem_ids:
        counts["itsm_sla_trackers"] = (
            db.query(ItsmSlaTracker)
            .filter(
                ItsmSlaTracker.policy_id.in_(policy_ids),
                ItsmSlaTracker.subject_type == "problem",
                ItsmSlaTracker.subject_id.in_(problem_ids),
            )
            .count()
        )
    else:
        counts["itsm_sla_trackers"] = 0
    return counts


def _audit_chain_check(session_factory: Callable[[], Any]) -> dict[str, Any]:
    db: Any = None
    try:
        from backend.services.audit_service import verify_audit_chain

        db = session_factory()
        result = verify_audit_chain(db)
    except Exception as exc:  # A failed check is a hard readiness failure, never a pass.
        return _check(
            "audit.hash_chain",
            "audit",
            "业务审计哈希链完整性",
            "fail",
            f"审计链校验执行失败：{_exception_summary(exc)}",
            {"error": _exception_summary(exc)},
        )
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass
    ok = isinstance(result, Mapping) and result.get("ok") is True
    details = {
        "ok": ok,
        "checked": result.get("checked") if isinstance(result, Mapping) else None,
        "legacy_prefix": result.get("legacy_prefix") if isinstance(result, Mapping) else None,
        "first_break_id": result.get("first_break_id") if isinstance(result, Mapping) else None,
    }
    if ok:
        checked = details["checked"]
        legacy = details["legacy_prefix"]
        message = (
            f"哈希链完整：已核验 {checked} 条链式记录，legacy_prefix={legacy}"
            if checked
            else "哈希链为空且校验通过（当前库没有链式审计记录）"
        )
        return _check("audit.hash_chain", "audit", "业务审计哈希链完整性", "pass", message, details)
    return _check(
        "audit.hash_chain",
        "audit",
        "业务审计哈希链完整性",
        "fail",
        f"审计哈希链损坏或校验结果异常，first_break_id={details['first_break_id']}",
        details,
    )


def _latest_archive(archive_dir: Path) -> Path | None:
    candidates: list[tuple[int, str, Path]] = []
    for entry in archive_dir.iterdir():
        if entry.name.startswith(".") or entry.suffix.lower() != ".zip" or not entry.is_file():
            continue
        candidates.append((entry.stat().st_mtime_ns, entry.name, entry))
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[0], item[1]))[2]


def _worm_check(settings_obj: Any, archive_dir: str | Path | None) -> dict[str, Any]:
    configured = archive_dir if archive_dir is not None else getattr(settings_obj, "COMPLIANCE_ARCHIVE_DIR", None)
    directory = (
        Path(configured)
        if configured
        else Path(getattr(settings_obj, "DATA_DIR", "data")) / "compliance_archives"
    )
    check_id, title = "worm.latest_archive", "最近 WORM 合规归档包"
    try:
        if not directory.exists():
            return _check(
                check_id,
                "worm",
                title,
                "unconfigured",
                f"归档目录不存在，尚无 WORM 合规归档包：{directory}",
                {"archive_dir": str(directory), "archives_found": 0},
            )
        if not directory.is_dir():
            return _check(
                check_id,
                "worm",
                title,
                "fail",
                "OPS_COMPLIANCE_ARCHIVE_DIR 指向的路径不是目录",
                {"archive_dir": str(directory)},
            )
        latest = _latest_archive(directory)
    except OSError as exc:
        return _check(
            check_id,
            "worm",
            title,
            "fail",
            f"归档目录读取失败：{_exception_summary(exc)}",
            {"archive_dir": str(directory), "error": _exception_summary(exc)},
        )
    if latest is None:
        return _check(
            check_id,
            "worm",
            title,
            "unconfigured",
            "归档目录中没有 .zip 合规归档包，尚未完成 WORM 归档",
            {"archive_dir": str(directory), "archives_found": 0},
        )
    try:
        from backend.release_audit.compliance_bundle import verify_compliance_bundle

        modified_at = _utc_iso(datetime.fromtimestamp(latest.stat().st_mtime, UTC))
        result = verify_compliance_bundle(latest)
    except Exception as exc:
        return _check(
            check_id,
            "worm",
            title,
            "fail",
            f"WORM 归档包校验执行失败：{_exception_summary(exc)}",
            {"archive": latest.name, "archive_dir": str(directory), "error": _exception_summary(exc)},
        )
    if not isinstance(result, Mapping) or result.get("ok") is not True:
        error = result.get("error") if isinstance(result, Mapping) else "verification returned no report"
        return _check(
            check_id,
            "worm",
            title,
            "fail",
            f"最近 WORM 归档包完整性校验失败：{error}",
            {"archive": latest.name, "archive_dir": str(directory), "error": error, "modified_at": modified_at},
        )
    embedded_chain = result.get("audit_chain")
    details = {
        "archive": latest.name,
        "archive_dir": str(directory),
        "modified_at": modified_at,
        "bundle_id": result.get("bundle_id"),
        "files_checked": result.get("files_checked"),
        "range": result.get("range"),
        "archive_sha256": result.get("archive_sha256"),
        "manifest_sha256": result.get("manifest_sha256"),
        "audit_chain": embedded_chain,
    }
    if isinstance(embedded_chain, Mapping) and embedded_chain.get("ok") is False:
        return _check(
            check_id,
            "worm",
            title,
            "fail",
            "归档包签名与载荷摘要完整，但归档时内的审计链结论为损坏",
            details,
        )
    if not isinstance(embedded_chain, Mapping):
        return _check(
            check_id,
            "worm",
            title,
            "warn",
            "归档包签名与载荷摘要完整，但未携带可判定的审计链结论",
            details,
        )
    return _check(
        check_id,
        "worm",
        title,
        "pass",
        f"最近归档包 {latest.name} 已通过签名、清单与载荷摘要校验，"
        f"files_checked={result.get('files_checked')}，归档内审计链完整",
        details,
    )


# ---------------------------------------------------------------------------
# 5. Demo-data residue (reuses purge_demo_data's exact fixture recognition)
# ---------------------------------------------------------------------------


def _demo_result_from_counts(counts: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    normalized: dict[str, int] = {}
    for key, value in counts.items():
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number >= 0:
            normalized[str(key)] = number
    nonzero = {key: value for key, value in normalized.items() if value > 0}
    total = sum(normalized.values())
    details: dict[str, Any] = {
        "checked": True,
        "source": source,
        "total": total,
        "counts": normalized,
        "nonzero_counts": nonzero,
    }
    if total > 0:
        return _check(
            DEMO_CHECK_ID,
            "demo",
            "演示数据残留",
            "warn",
            f"检测到 {total} 条演示数据残留（{len(nonzero)} 类识别集）；识别逻辑复用 "
            "purge_demo_data.collect_demo_counts(include_infra=True, include_obs=True) 与阶段 A v38/v39 新表识别；"
            "先备份、dry-run，再在维护窗口精确清理；--strict 下阻断投产。",
            details,
        )
    return _check(
        DEMO_CHECK_ID,
        "demo",
        "演示数据残留",
        "pass",
        "未检测到 purge_demo_data 可识别的演示数据残留"
        "（核心、infra_ops、obs_collab 与阶段 A v38/v39 新表识别集均已核验）",
        details,
    )


def _demo_residue_check(
    session_factory: Callable[[], Any] | None = None,
    *,
    counts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Report demo leftovers without deleting anything.

    SQLAlchemy, models and purge_demo_data are imported only when a database-backed
    check actually runs. Compose-only/offline callers therefore stay lightweight.
    """
    if counts is not None:
        return _demo_result_from_counts(counts, source="provided_counts")
    if session_factory is None:
        return _check(
            DEMO_CHECK_ID,
            "demo",
            "演示数据残留",
            "unconfigured",
            "未连接数据库，演示数据残留未核验（离线 compose 验收不访问生产库；"
            "请在目标数据库上运行不带 --compose 的检查）",
            {"checked": False, "source": "none"},
        )
    db: Any = None
    try:
        from sqlalchemy import inspect as sa_inspect

        db = session_factory()
        tables = set(sa_inspect(db.get_bind()).get_table_names())
        present = [name for name in DEMO_REQUIRED_TABLES if name in tables]
        missing = [name for name in DEMO_REQUIRED_TABLES if name not in tables]
        if not present:
            return _check(
                DEMO_CHECK_ID,
                "demo",
                "演示数据残留",
                "not_applicable",
                "检测所需演示数据表均不存在（如仅含审计表的独立测试库），无演示残留可判定；"
                "生产库应完成全部迁移后再执行本检查",
                {"checked": False, "present_tables": 0, "missing_tables": missing},
            )
        if missing:
            return _check(
                DEMO_CHECK_ID,
                "demo",
                "演示数据残留",
                "unconfigured",
                "演示残留检测所需业务表不完整，未完成核验；缺少：" + ", ".join(missing),
                {"checked": False, "present_tables": len(present), "missing_tables": missing},
            )
        # Lazy import: reuse the exact fixture recognition used by the purge tool.
        from backend.scripts.purge_demo_data import collect_demo_counts

        found = collect_demo_counts(db, include_infra=True, include_obs=True)
        found.update(_stage_a_demo_counts(db))
        result = _demo_result_from_counts(
            found,
            source=DEMO_RESIDUE_SOURCE,
        )
        return result
    except Exception as exc:
        return _check(
            DEMO_CHECK_ID,
            "demo",
            "演示数据残留",
            "fail",
            f"演示残留检测执行失败：{_exception_summary(exc)}",
            {"checked": False, "error": _exception_summary(exc)},
        )
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass
