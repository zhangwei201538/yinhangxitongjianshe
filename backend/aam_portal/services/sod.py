"""Runtime Segregation of Duties (SoD) policy engine for AAM."""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.aam_portal.models import AamRbacMatrix, AamSession
from backend.aam_portal.services.crypto_audit import record_aam_audit


def _normalize_role(value: Optional[str]) -> str:
    return (value or "").strip().lower()


def _load_sod_matrix_map(db: Session) -> Dict[str, set[str]]:
    """Return symmetric conflict map derived from AamRbacMatrix.sod_conflicts."""
    conflicts_map: Dict[str, set[str]] = {}
    rows = db.query(AamRbacMatrix).all()
    for row in rows:
        rc = _normalize_role(row.role_code)
        if not rc:
            continue
        conflicts_map.setdefault(rc, set())
        for conflict in row.sod_conflicts or []:
            cc = _normalize_role(str(conflict))
            if not cc or cc == rc:
                continue
            conflicts_map[rc].add(cc)
            conflicts_map.setdefault(cc, set()).add(rc)
    return conflicts_map


def check_sod_conflicts(
    db: Session,
    username: str,
    action_or_role: str,
    target_resource: Optional[str] = None,
    *,
    held_roles: Optional[list[str]] = None,
    applicant: Optional[str] = None,
    approver: Optional[str] = None,
    executor: Optional[str] = None,
    actor: Optional[str] = None,
    ip_address: str = "127.0.0.1",
    record_audit: bool = True,
) -> Dict[str, Any]:
    """Evaluate runtime SoD rules against mutually exclusive roles and self-approval flows.

    Writes a hash-chained AamAuditLog entry (event_type="SOD_BLOCKED", status="blocked")
    whenever a conflict is detected and `record_audit` is True.
    """
    norm_user = (username or "").strip()
    norm_target_action = _normalize_role(action_or_role)
    norm_applicant = (applicant or "").strip()
    norm_approver = (approver or "").strip()
    norm_executor = (executor or "").strip()

    conflicts: list[Dict[str, str]] = []

    # 1. Self-review / self-approval / approver==executor checks (four-eyes principle)
    if norm_applicant and norm_approver and norm_applicant.lower() == norm_approver.lower():
        conflicts.append(
            {
                "rule_id": "SOD_SELF_APPROVAL",
                "type": "self_approval",
                "reason": (
                    f"违反职责分离四眼原则：申请人（{norm_applicant}）与审批人（{norm_approver}）不能为同一用户"
                ),
            }
        )
    if norm_approver and norm_executor and norm_approver.lower() == norm_executor.lower():
        conflicts.append(
            {
                "rule_id": "SOD_APPROVER_EXECUTOR",
                "type": "approver_executor",
                "reason": (
                    f"违反职责分离原则：审批人（{norm_approver}）与执行人（{norm_executor}）不能为同一用户"
                ),
            }
        )
    if norm_applicant and norm_executor and norm_applicant.lower() == norm_executor.lower():
        conflicts.append(
            {
                "rule_id": "SOD_SELF_EXECUTION",
                "type": "self_execution",
                "reason": (
                    f"违反职责分离原则：申请人（{norm_applicant}）与生产执行人（{norm_executor}）不能为同一用户"
                ),
            }
        )

    # Also catch implicit self-action when caller only supplies username + applicant/approver
    approval_actions = {"approve", "qa_approve", "ops_approve", "ticket:qa_approve", "ticket:ops_approve"}
    if norm_user and norm_applicant and norm_target_action in approval_actions:
        if norm_user.lower() == norm_applicant.lower() and not any(
            c["rule_id"] == "SOD_SELF_APPROVAL" for c in conflicts
        ):
            conflicts.append(
                {
                    "rule_id": "SOD_SELF_APPROVAL",
                    "type": "self_approval",
                    "reason": f"违反职责分离四眼原则：用户 {norm_user} 不得审批自己提交的申请",
                }
            )
    if norm_user and norm_approver and norm_target_action in {"execute", "deploy:prod", "deploy"}:
        if norm_user.lower() == norm_approver.lower() and not any(
            c["rule_id"] == "SOD_APPROVER_EXECUTOR" for c in conflicts
        ):
            conflicts.append(
                {
                    "rule_id": "SOD_APPROVER_EXECUTOR",
                    "type": "approver_executor",
                    "reason": f"违反职责分离原则：用户 {norm_user} 不得执行自己审批通过的变更",
                }
            )

    # 2. Mutually exclusive role binding checks from AamRbacMatrix
    matrix_map = _load_sod_matrix_map(db)
    effective_roles: set[str] = {_normalize_role(r) for r in (held_roles or []) if _normalize_role(r)}
    if held_roles is None and norm_user:
        # Derive currently held roles from active AAM sessions
        active_sessions = (
            db.query(AamSession)
            .filter(AamSession.username == norm_user, AamSession.status == "active")
            .all()
        )
        for sess in active_sessions:
            sr = _normalize_role(sess.role)
            if sr:
                effective_roles.add(sr)

    conflicting_with = matrix_map.get(norm_target_action, set())
    for existing in sorted(effective_roles):
        if existing in conflicting_with or norm_target_action in matrix_map.get(existing, set()):
            pair = sorted([existing, norm_target_action])
            rule_id = f"SOD_ROLE_{pair[0].upper()}_{pair[1].upper()}"
            conflicts.append(
                {
                    "rule_id": rule_id,
                    "type": "role_conflict",
                    "reason": (
                        f"角色互斥冲突：用户 {norm_user} 已持有角色 '{existing}'，"
                        f"禁止兼任互斥角色 '{norm_target_action}'"
                    ),
                }
            )

    blocked = len(conflicts) > 0
    if blocked and record_audit:
        summary_rules = ",".join(c["rule_id"] for c in conflicts)
        summary_reason = "；".join(c["reason"] for c in conflicts)
        res_suffix = f" [resource={target_resource}]" if target_resource else ""
        record_aam_audit(
            db,
            event_type="SOD_BLOCKED",
            actor=actor or norm_user or "unknown",
            subject=norm_user,
            client_id=target_resource or "aam-sod-engine",
            ip_address=ip_address,
            status="blocked",
            detail=f"[{summary_rules}] {summary_reason}{res_suffix}",
        )
        db.flush()

    return {
        "allowed": not blocked,
        "blocked": blocked,
        "username": norm_user,
        "action_or_role": action_or_role,
        "target_resource": target_resource,
        "conflicts": conflicts,
        "rule_id": conflicts[0]["rule_id"] if conflicts else None,
        "reason": conflicts[0]["reason"] if conflicts else None,
    }


def list_sod_rules(db: Session) -> list[Dict[str, Any]]:
    """Return all configured role SoD conflict rules plus built-in four-eyes rules."""
    rows = db.query(AamRbacMatrix).order_by(AamRbacMatrix.id.asc()).all()
    rules: list[Dict[str, Any]] = [
        {
            "rule_id": "SOD_SELF_APPROVAL",
            "type": "self_approval",
            "description": "申请人与审批人不能为同一用户（四眼原则）",
            "roles": ["applicant", "approver"],
        },
        {
            "rule_id": "SOD_APPROVER_EXECUTOR",
            "type": "approver_executor",
            "description": "审批人与执行人不能为同一用户",
            "roles": ["approver", "executor"],
        },
        {
            "rule_id": "SOD_SELF_EXECUTION",
            "type": "self_execution",
            "description": "申请人与生产执行人不能为同一用户",
            "roles": ["applicant", "executor"],
        },
    ]
    seen_pairs: set[tuple[str, str]] = set()
    for row in rows:
        rc = _normalize_role(row.role_code)
        for c in row.sod_conflicts or []:
            cc = _normalize_role(str(c))
            if not rc or not cc or rc == cc:
                continue
            pair = tuple(sorted((rc, cc)))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            rules.append(
                {
                    "rule_id": f"SOD_ROLE_{pair[0].upper()}_{pair[1].upper()}",
                    "type": "role_conflict",
                    "description": f"角色 {pair[0]} 与 {pair[1]} 互斥，禁止同一用户兼任",
                    "roles": list(pair),
                }
            )
    return rules
