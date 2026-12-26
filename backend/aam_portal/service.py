"""Core cryptographic, OIDC/PKCE, RBAC, and audit services for AAM Portal.

This module acts as a backward-compatible facade re-exporting symbols split into
domain modules under ``backend.aam_portal.services``.
"""
from __future__ import annotations

from backend.aam_portal.services.bootstrap import (
    ensure_aam_essentials,
    seed_aam_defaults,
    seed_aam_demo,
)
from backend.aam_portal.services.crypto_audit import (
    _int_to_b64url,
    b64url_decode,
    b64url_encode,
    compute_s256_challenge,
    generate_rsa_signing_key,
    get_active_signing_key,
    record_aam_audit,
    sign_rs256_jwt,
    verify_aam_audit_chain,
    verify_pkce_s256,
    verify_rs256_jwt,
)
from backend.aam_portal.services.dual_control import (
    create_dual_control_challenge,
    hash_approval_token,
    issue_dual_control_approval_token,
    verify_and_consume_dual_control_token,
)
from backend.aam_portal.services.mfa_sessions import (
    _decode_base32_secret,
    enforce_max_concurrent_sessions,
    generate_totp_secret,
    get_default_policy,
    has_confirmed_totp,
    is_session_idle_expired,
    revoke_user_aam_sessions,
    totp_code,
    validate_active_aam_session,
    verify_client_credentials,
    verify_totp,
    verify_user_totp,
)
from backend.aam_portal.services.password_lifecycle import (
    PASSWORD_HISTORY_DEPTH,
    change_user_password,
    check_password_change_required,
    get_or_create_password_state,
    validate_password_complexity,
)
from backend.aam_portal.services.sod import (
    _load_sod_matrix_map,
    _normalize_role,
    check_sod_conflicts,
    list_sod_rules,
)

__all__ = [
    "PASSWORD_HISTORY_DEPTH",
    "_decode_base32_secret",
    "_int_to_b64url",
    "_load_sod_matrix_map",
    "_normalize_role",
    "b64url_decode",
    "b64url_encode",
    "change_user_password",
    "check_password_change_required",
    "check_sod_conflicts",
    "compute_s256_challenge",
    "create_dual_control_challenge",
    "enforce_max_concurrent_sessions",
    "ensure_aam_essentials",
    "generate_rsa_signing_key",
    "generate_totp_secret",
    "get_active_signing_key",
    "get_default_policy",
    "get_or_create_password_state",
    "has_confirmed_totp",
    "hash_approval_token",
    "is_session_idle_expired",
    "issue_dual_control_approval_token",
    "list_sod_rules",
    "record_aam_audit",
    "revoke_user_aam_sessions",
    "seed_aam_defaults",
    "seed_aam_demo",
    "sign_rs256_jwt",
    "totp_code",
    "validate_active_aam_session",
    "validate_password_complexity",
    "verify_aam_audit_chain",
    "verify_and_consume_dual_control_token",
    "verify_client_credentials",
    "verify_pkce_s256",
    "verify_rs256_jwt",
    "verify_totp",
    "verify_user_totp",
]
