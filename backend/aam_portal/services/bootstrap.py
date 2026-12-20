"""Essential AAM configuration bootstrap and non-prod demo seeding."""
from __future__ import annotations

import secrets
from datetime import timedelta

from sqlalchemy.orm import Session

from backend.aam_portal.models import (
    AamAuditLog,
    AamOidcClient,
    AamPolicyConfig,
    AamRbacMatrix,
    AamSession,
    AamSigningKey,
)
from backend.aam_portal.services.crypto_audit import generate_rsa_signing_key, record_aam_audit
from backend.core.config import settings
from backend.core.security import hash_password
from backend.core.time_utils import utc_now


def ensure_aam_essentials(db: Session) -> None:
    """Idempotently seed essential AAM policy, RS256 signing key, and RBAC reference matrix."""
    if db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first() is None:
        db.add(
            AamPolicyConfig(
                policy_key="default",
                mfa_required=True,
                mfa_methods=["totp"],
                pkce_s256_required=True,
                session_timeout_minutes=30,
                idle_lock_minutes=15,
                max_concurrent_sessions=3,
                password_rotation_days=90,
                updated_by="sec_admin",
            )
        )

    if db.query(AamSigningKey).count() == 0:
        generate_rsa_signing_key(db, mark_active=True)

    if db.query(AamRbacMatrix).count() == 0:
        default_roles = [
            {
                "role_code": "dev",
                "role_name": "研发提交人",
                "app_code": "global",
                "permissions": ["app:read", "var:write_dev", "pipeline:trigger", "ticket:submit"],
                "sod_conflicts": ["qa", "ops"],
                "description": "负责应用开发、流水线触发与投产变更单提交，禁止自审或生产放行。",
            },
            {
                "role_code": "qa",
                "role_name": "质量签核人",
                "app_code": "global",
                "permissions": ["app:read", "diff:verify", "bundle:freeze", "ticket:qa_approve"],
                "sod_conflicts": ["dev", "ops"],
                "description": "负责测试二次比对、冻结包 SHA256 校验与质量签核。",
            },
            {
                "role_code": "ops",
                "role_name": "运维审批人",
                "app_code": "global",
                "permissions": ["app:read", "ticket:ops_approve", "deploy:prod", "cmdb:manage"],
                "sod_conflicts": ["dev", "qa"],
                "description": "负责生产变更终审放行与基础设施运维操作。",
            },
            {
                "role_code": "sec_admin",
                "role_name": "安全保密员",
                "app_code": "global",
                "permissions": ["aam:clients", "aam:rbac", "aam:keys", "aam:sessions", "aam:policies"],
                "sod_conflicts": ["sys_admin", "auditor", "dev"],
                "description": (
                    "负责 AAM OIDC 客户端治理、安全策略、密钥轮换与会话强制下线，"
                    "与系统管理员及安全审计员互斥。"
                ),
            },
            {
                "role_code": "sys_admin",
                "role_name": "系统管理员",
                "app_code": "global",
                "permissions": ["system:config", "users:manage", "cmdb:manage", "aam:delegations:admin"],
                "sod_conflicts": ["sec_admin", "auditor"],
                "description": "负责系统参数、账号生命周期与基础架构运维，禁止兼任安全保密员或安全审计员。",
            },
            {
                "role_code": "auditor",
                "role_name": "安全审计员",
                "app_code": "global",
                "permissions": ["audit:read", "audit:verify", "session:record:read", "worm:export", "aam:audit"],
                "sod_conflicts": ["sys_admin", "sec_admin"],
                "description": "负责全平台日志核验、会话录像回放与合规归档导出，严格与系统管理员及安全保密员互斥。",
            },
        ]
        for r in default_roles:
            db.add(AamRbacMatrix(**r))
    else:
        existing_codes = {
            (r.role_code or "").strip().lower()
            for r in db.query(AamRbacMatrix).all()
        }
        triad_defaults = [
            {
                "role_code": "sys_admin",
                "role_name": "系统管理员",
                "app_code": "global",
                "permissions": ["system:config", "users:manage", "cmdb:manage", "aam:delegations:admin"],
                "sod_conflicts": ["sec_admin", "auditor"],
                "description": "负责系统参数、账号生命周期与基础架构运维，禁止兼任安全保密员或安全审计员。",
            },
            {
                "role_code": "auditor",
                "role_name": "安全审计员",
                "app_code": "global",
                "permissions": ["audit:read", "audit:verify", "session:record:read", "worm:export", "aam:audit"],
                "sod_conflicts": ["sys_admin", "sec_admin"],
                "description": "负责全平台日志核验、会话录像回放与合规归档导出，严格与系统管理员及安全保密员互斥。",
            },
        ]
        for r in triad_defaults:
            if r["role_code"] not in existing_codes:
                db.add(AamRbacMatrix(**r))

    db.commit()


def seed_aam_demo(db: Session) -> None:
    """Seed demo OIDC clients, sessions, and audit entries ONLY when OPS_SEED_DEMO=true in non-prod."""
    if not settings.SEED_DEMO or settings.is_production():
        return

    default_clients = [
        {
            "client_id": "bank-dev-release-hub",
            "client_name": "应用与研发交付中心",
            "app_code": "DEV-HUB",
            "redirect_uris": [
                "http://localhost:8000/api/v1/auth/aam/callback",
                "http://127.0.0.1:8000/api/v1/auth/aam/callback",
                "http://localhost:5173/api/v1/auth/aam/callback",
            ],
            "owner": "平台研发部",
        },
        {
            "client_id": "bank-release-audit",
            "client_name": "发布审核与合规中心",
            "app_code": "REL-AUDIT",
            "redirect_uris": [
                "http://localhost:8000/api/v1/auth/aam/callback",
                "http://127.0.0.1:8000/api/v1/auth/aam/callback",
            ],
            "owner": "质量保障部",
        },
        {
            "client_id": "bank-infra-ops",
            "client_name": "基础设施与运维中心",
            "app_code": "INFRA-OPS",
            "redirect_uris": [
                "http://localhost:8000/api/v1/auth/aam/callback",
            ],
            "owner": "运维中心",
        },
        {
            "client_id": "bank-observability-collab",
            "client_name": "可观测性与协同中心",
            "app_code": "OBS-COLLAB",
            "redirect_uris": [
                "http://localhost:8000/api/v1/auth/aam/callback",
            ],
            "owner": "运维中心",
        },
    ]
    for item in default_clients:
        if db.query(AamOidcClient).filter(AamOidcClient.client_id == item["client_id"]).first() is None:
            one_time_secret = secrets.token_urlsafe(24)
            db.add(
                AamOidcClient(
                    client_id=item["client_id"],
                    client_name=item["client_name"],
                    app_code=item["app_code"],
                    client_secret_hash=hash_password(one_time_secret),
                    redirect_uris=item["redirect_uris"],
                    grant_types=["authorization_code", "refresh_token"],
                    scopes="openid profile email roles",
                    require_pkce=True,
                    token_auth_method="client_secret_basic",
                    token_ttl_minutes=30,
                    owner=item["owner"],
                    status="active",
                )
            )

    if db.query(AamSession).count() == 0:
        now = utc_now()
        db.add_all(
            [
                AamSession(
                    session_id=f"sess-{secrets.token_hex(6)}",
                    subject="sec-0088",
                    username="zhanggong",
                    display_name="张工",
                    role="sec_admin",
                    client_id="bank-aam-portal",
                    ip_address="10.24.18.12",
                    user_agent="BankChrome/128.0",
                    mfa_verified=False,
                    status="active",
                    created_at=now - timedelta(minutes=25),
                    last_seen_at=now - timedelta(minutes=25),
                    expires_at=now + timedelta(minutes=35),
                    seeded_demo=True,
                ),
                AamSession(
                    session_id=f"sess-{secrets.token_hex(6)}",
                    subject="dev-204118",
                    username="chenyu.cs",
                    display_name="陈屿",
                    role="dev",
                    client_id="bank-dev-release-hub",
                    ip_address="10.24.22.45",
                    user_agent="BankEdge/127.0",
                    mfa_verified=False,
                    status="active",
                    created_at=now - timedelta(minutes=12),
                    last_seen_at=now - timedelta(minutes=12),
                    expires_at=now + timedelta(minutes=18),
                    seeded_demo=True,
                ),
                AamSession(
                    session_id=f"sess-{secrets.token_hex(6)}",
                    subject="qa-08732",
                    username="zhoumin",
                    display_name="周敏",
                    role="qa",
                    client_id="bank-release-audit",
                    ip_address="10.24.30.19",
                    user_agent="BankChrome/128.0",
                    mfa_verified=False,
                    status="active",
                    created_at=now - timedelta(minutes=8),
                    last_seen_at=now - timedelta(minutes=8),
                    expires_at=now + timedelta(minutes=22),
                    seeded_demo=True,
                ),
            ]
        )

    if db.query(AamAuditLog).count() == 0:
        record_aam_audit(
            db,
            event_type="AAM_BOOTSTRAP",
            actor="system",
            subject="aam-core-01",
            client_id="bank-aam-portal",
            status="success",
            detail="初始化 AAM OIDC Discovery、RS256 签名密钥与 SoD 角色矩阵",
            seeded_demo=True,
        )
        record_aam_audit(
            db,
            event_type="OIDC_TOKEN_ISSUED",
            actor="chenyu.cs",
            subject="dev-204118",
            client_id="bank-dev-release-hub",
            ip_address="10.24.22.45",
            status="success",
            detail="PKCE S256 授权码换取 RS256 ID Token 成功",
            seeded_demo=True,
        )

    db.commit()


def seed_aam_defaults(db: Session) -> None:
    """Seed essential AAM config and, when OPS_SEED_DEMO=true in non-prod, demo data."""
    ensure_aam_essentials(db)
    seed_aam_demo(db)
