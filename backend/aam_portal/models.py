"""SQLAlchemy models for the standalone AAM Unified Identity & Authentication Center."""
from __future__ import annotations

from sqlalchemy import JSON, Boolean, Column, DateTime, Integer, String, Text

from backend.core.database import Base
from backend.core.time_utils import utc_now


class AamOidcClient(Base):
    """Registered OIDC / OAuth2 relying-party subsystem."""

    __tablename__ = "aam_oidc_clients"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(String(96), unique=True, nullable=False, index=True)
    client_name = Column(String(128), nullable=False)
    app_code = Column(String(64), nullable=False, default="")
    client_secret_hash = Column(String(255), nullable=False)
    redirect_uris = Column(JSON, nullable=False, default=list)
    grant_types = Column(JSON, nullable=False, default=lambda: ["authorization_code", "refresh_token"])
    scopes = Column(String(255), nullable=False, default="openid profile email roles")
    audiences = Column(JSON, nullable=False, default=list)
    require_pkce = Column(Boolean, nullable=False, default=True)
    token_auth_method = Column(String(32), nullable=False, default="client_secret_basic")
    token_ttl_minutes = Column(Integer, nullable=False, default=30)
    owner = Column(String(64), nullable=False, default="安全运营部")
    status = Column(String(24), nullable=False, default="active")
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AamRbacMatrix(Base):
    """Role-based permission matrix per subsystem / role."""

    __tablename__ = "aam_rbac_matrix"

    id = Column(Integer, primary_key=True, index=True)
    role_code = Column(String(48), nullable=False, index=True)
    role_name = Column(String(96), nullable=False)
    app_code = Column(String(64), nullable=False, default="global", index=True)
    permissions = Column(JSON, nullable=False, default=list)
    sod_conflicts = Column(JSON, nullable=False, default=list)
    description = Column(String(255), nullable=False, default="")
    updated_by = Column(String(64), nullable=False, default="sec_admin")
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AamPolicyConfig(Base):
    """Global MFA and session security policy."""

    __tablename__ = "aam_policy_configs"

    id = Column(Integer, primary_key=True, index=True)
    policy_key = Column(String(64), unique=True, nullable=False, default="default")
    mfa_required = Column(Boolean, nullable=False, default=True)
    mfa_methods = Column(JSON, nullable=False, default=lambda: ["totp"])
    pkce_s256_required = Column(Boolean, nullable=False, default=True)
    session_timeout_minutes = Column(Integer, nullable=False, default=30)
    idle_lock_minutes = Column(Integer, nullable=False, default=15)
    max_concurrent_sessions = Column(Integer, nullable=False, default=3)
    password_rotation_days = Column(Integer, nullable=False, default=90)
    updated_by = Column(String(64), nullable=False, default="sec_admin")
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AamSigningKey(Base):
    """RSA signing keys for RS256 ID tokens and JWKS publication."""

    __tablename__ = "aam_signing_keys"

    id = Column(Integer, primary_key=True, index=True)
    kid = Column(String(64), unique=True, nullable=False, index=True)
    algorithm = Column(String(16), nullable=False, default="RS256")
    public_jwk = Column(JSON, nullable=False)
    private_pem_encrypted = Column(Text, nullable=False)
    fingerprint_sha256 = Column(String(64), nullable=False)
    status = Column(String(24), nullable=False, default="active")  # active | retired
    created_at = Column(DateTime, nullable=False, default=utc_now)
    rotated_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=False)


class AamAuthCode(Base):
    """Single-use OAuth2 / OIDC authorization code with PKCE challenge."""

    __tablename__ = "aam_auth_codes"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(128), unique=True, nullable=False, index=True)
    client_id = Column(String(96), nullable=False, index=True)
    redirect_uri = Column(String(512), nullable=False)
    subject = Column(String(128), nullable=False)
    username = Column(String(64), nullable=False)
    display_name = Column(String(128), nullable=False)
    email = Column(String(128), nullable=False)
    role = Column(String(32), nullable=False, default="viewer")
    groups = Column(JSON, nullable=False, default=list)
    scope = Column(String(255), nullable=False, default="openid profile email")
    nonce = Column(String(128), nullable=True)
    code_challenge = Column(String(128), nullable=True)
    code_challenge_method = Column(String(16), nullable=True)
    consumed = Column(Boolean, nullable=False, default=False)
    mfa_verified = Column(Boolean, nullable=False, default=False)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)


class AamSession(Base):
    """Active / revoked AAM SSO sessions."""

    __tablename__ = "aam_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(64), unique=True, nullable=False, index=True)
    subject = Column(String(128), nullable=False, index=True)
    username = Column(String(64), nullable=False)
    display_name = Column(String(128), nullable=False)
    role = Column(String(32), nullable=False, default="viewer")
    client_id = Column(String(96), nullable=False, default="aam-portal")
    ip_address = Column(String(64), nullable=False, default="127.0.0.1")
    user_agent = Column(String(255), nullable=False, default="BankBrowser/1.0")
    mfa_verified = Column(Boolean, nullable=False, default=False)
    user_token_version = Column(Integer, nullable=True)
    status = Column(String(24), nullable=False, default="active")  # active | revoked
    created_at = Column(DateTime, nullable=False, default=utc_now)
    last_seen_at = Column(DateTime, nullable=True, default=utc_now)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    revoked_by = Column(String(64), nullable=True)
    seeded_demo = Column(Boolean, nullable=False, default=False)


class AamAuditLog(Base):
    """Tamper-evident hash-chained login and identity audit log."""

    __tablename__ = "aam_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    event_type = Column(String(48), nullable=False, index=True)
    actor = Column(String(64), nullable=False)
    subject = Column(String(128), nullable=False, default="")
    client_id = Column(String(96), nullable=False, default="")
    ip_address = Column(String(64), nullable=False, default="127.0.0.1")
    status = Column(String(24), nullable=False, default="success")  # success | blocked | failed
    detail = Column(Text, nullable=False, default="")
    prev_hash = Column(String(64), nullable=False, default="0" * 64)
    entry_hash = Column(String(64), nullable=False)
    seeded_demo = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)


class AamMfaCredential(Base):
    """TOTP MFA secret and anti-replay state per user."""

    __tablename__ = "aam_mfa_credentials"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    secret_encrypted = Column(Text, nullable=False)
    confirmed_at = Column(DateTime, nullable=True)
    last_used_step = Column(Integer, nullable=False, default=-1)
    pending_secret_encrypted = Column(Text, nullable=True)
    pending_created_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)


class AamPasswordPolicyState(Base):
    """AAM-side extension storing password age, force-change flag, and hashed history."""

    __tablename__ = "aam_password_policy_states"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_changed_at = Column(DateTime, nullable=False, default=utc_now)
    must_change_password = Column(Boolean, nullable=False, default=False)
    history_hashes = Column(JSON, nullable=False, default=list)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AamDualControlChallenge(Base):
    """Single-use dual-control (four-eyes) review challenge and hashed approval token."""

    __tablename__ = "aam_dual_control_challenges"

    id = Column(Integer, primary_key=True, index=True)
    challenge_id = Column(String(64), unique=True, nullable=False, index=True)
    action = Column(String(96), nullable=False, index=True)
    resource_id = Column(String(192), nullable=False, index=True)
    requester = Column(String(64), nullable=False, index=True)
    change_request_id = Column(String(64), nullable=False, default="")
    reason = Column(Text, nullable=False, default="")
    # Status lifecycle: pending | approved | consumed | expired | rejected
    status = Column(String(24), nullable=False, default="pending", index=True)
    approver = Column(String(64), nullable=True)
    comment = Column(Text, nullable=False, default="")
    mfa_verified = Column(Boolean, nullable=False, default=False)
    approval_token_hash = Column(String(64), unique=True, nullable=True, index=True)
    approved_at = Column(DateTime, nullable=True)
    token_expires_at = Column(DateTime, nullable=True)
    consumed_at = Column(DateTime, nullable=True)
    consumed_by = Column(String(64), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)


class AamUserProfile(Base):
    """AAM-side triad role (three-powers separation) and org-scope claim binding."""

    __tablename__ = "aam_user_profiles"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    # sys_admin | sec_admin | auditor | operator | viewer
    triad_role = Column(String(32), nullable=False, default="viewer", index=True)
    department = Column(String(128), nullable=False, default="")
    business_line = Column(String(128), nullable=False, default="")
    assigned_by = Column(String(64), nullable=False, default="system")
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AamApprovalDelegation(Base):
    """Time-bounded approval delegation between staff accounts with anti-cycle enforcement."""

    __tablename__ = "aam_approval_delegations"

    id = Column(Integer, primary_key=True, index=True)
    delegation_id = Column(String(64), unique=True, nullable=False, index=True)
    delegator = Column(String(64), nullable=False, index=True)
    delegatee = Column(String(64), nullable=False, index=True)
    scopes = Column(JSON, nullable=False, default=lambda: ["change_approval"])
    reason = Column(Text, nullable=False, default="")
    starts_at = Column(DateTime, nullable=False)
    ends_at = Column(DateTime, nullable=False)
    # active | revoked | expired
    status = Column(String(24), nullable=False, default="active", index=True)
    created_by = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    revoked_at = Column(DateTime, nullable=True)
    revoked_by = Column(String(64), nullable=True)


class AamGovernancePolicy(Base):
    """Extended AAM enforcement flags kept in a dedicated table to avoid altering legacy tables."""

    __tablename__ = "aam_governance_policies"

    id = Column(Integer, primary_key=True, index=True)
    policy_key = Column(String(64), unique=True, nullable=False, default="default")
    mfa_enforce_dual_control = Column(Boolean, nullable=False, default=False)
    mfa_enforce_high_risk_login = Column(Boolean, nullable=False, default=False)
    updated_by = Column(String(64), nullable=False, default="sec_admin")
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AamServiceAccount(Base):
    """Machine identity / service account with explicit target audiences and staged secret rotation."""

    __tablename__ = "aam_service_accounts"

    id = Column(Integer, primary_key=True, index=True)
    service_account_id = Column(String(96), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    description = Column(Text, nullable=False, default="")
    owner = Column(String(64), nullable=False, index=True)
    audiences = Column(JSON, nullable=False, default=list)
    scopes = Column(JSON, nullable=False, default=list)
    token_ttl_minutes = Column(Integer, nullable=False, default=15)
    secret_hash = Column(String(255), nullable=False)
    secret_fingerprint = Column(String(64), nullable=False)
    secret_version = Column(Integer, nullable=False, default=1)
    pending_secret_hash = Column(String(255), nullable=True)
    pending_secret_fingerprint = Column(String(64), nullable=True)
    pending_secret_version = Column(Integer, nullable=True)
    pending_created_at = Column(DateTime, nullable=True)
    revocation_epoch = Column(Integer, nullable=False, default=1)
    status = Column(String(24), nullable=False, default="active", index=True)  # active | revoked
    last_used_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    created_by = Column(String(64), nullable=False, default="sec_admin")
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    revoked_at = Column(DateTime, nullable=True)
    revoked_by = Column(String(64), nullable=True)
    seeded_demo = Column(Boolean, nullable=False, default=False)


class AamJmlRequest(Base):
    """Joiner/Mover/Leaver lifecycle request driven manually when HR feed is unconfigured."""

    __tablename__ = "aam_jml_requests"

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(64), unique=True, nullable=False, index=True)
    request_type = Column(String(16), nullable=False, index=True)  # joiner | mover | leaver
    target_username = Column(String(64), nullable=False, index=True)
    display_name = Column(String(128), nullable=False, default="")
    email = Column(String(128), nullable=False, default="")
    department = Column(String(128), nullable=False, default="")
    business_line = Column(String(128), nullable=False, default="")
    requested_role = Column(String(32), nullable=False, default="viewer")
    requested_triad_role = Column(String(32), nullable=False, default="viewer")
    reason = Column(Text, nullable=False, default="")
    source = Column(String(32), nullable=False, default="manual_request")
    # pending | approved | rejected | applied | cancelled
    status = Column(String(24), nullable=False, default="pending", index=True)
    requester = Column(String(64), nullable=False)
    approver = Column(String(64), nullable=True)
    approver_comment = Column(Text, nullable=False, default="")
    approved_at = Column(DateTime, nullable=True)
    applied_at = Column(DateTime, nullable=True)
    applied_by = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    seeded_demo = Column(Boolean, nullable=False, default=False)


class AamRecertCampaign(Base):
    """Periodic access recertification campaign."""

    __tablename__ = "aam_recert_campaigns"

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    scope = Column(JSON, nullable=False, default=dict)
    reviewer = Column(String(64), nullable=False, index=True)
    due_at = Column(DateTime, nullable=False)
    overdue_action = Column(String(32), nullable=False, default="flag_only")  # flag_only | revoke_on_overdue
    status = Column(String(24), nullable=False, default="open", index=True)  # open | completed | overdue | cancelled
    created_by = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    completed_at = Column(DateTime, nullable=True)
    seeded_demo = Column(Boolean, nullable=False, default=False)


class AamRecertItem(Base):
    """Individual account review decision inside a recertification campaign."""

    __tablename__ = "aam_recert_items"

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(String(64), nullable=False, index=True)
    username = Column(String(64), nullable=False, index=True)
    current_role = Column(String(32), nullable=False, default="viewer")
    current_triad_role = Column(String(32), nullable=False, default="viewer")
    department = Column(String(128), nullable=False, default="")
    decision = Column(String(24), nullable=False, default="pending")  # pending | keep | revoke | downgrade
    target_role = Column(String(32), nullable=True)
    comment = Column(Text, nullable=False, default="")
    decided_by = Column(String(64), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    applied_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AamThirdPartyOrg(Base):
    """External vendor / outsourcing / partner organization record."""

    __tablename__ = "aam_third_party_orgs"

    id = Column(Integer, primary_key=True, index=True)
    org_code = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    org_type = Column(String(32), nullable=False, default="vendor")  # vendor | outsourcing | partner
    sponsor = Column(String(64), nullable=False)
    contact_name = Column(String(64), nullable=False, default="")
    contact_email = Column(String(128), nullable=False, default="")
    status = Column(String(24), nullable=False, default="active")  # active | suspended | terminated
    created_by = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    seeded_demo = Column(Boolean, nullable=False, default=False)


class AamThirdPartyAccess(Base):
    """Third-party personnel access grant with mandatory sponsor, owner, and expiry."""

    __tablename__ = "aam_third_party_access"

    id = Column(Integer, primary_key=True, index=True)
    access_id = Column(String(64), unique=True, nullable=False, index=True)
    org_code = Column(String(64), nullable=False, index=True)
    username = Column(String(64), nullable=False, index=True)
    full_name = Column(String(128), nullable=False, default="")
    email = Column(String(128), nullable=False, default="")
    contract_ref = Column(String(128), nullable=False, default="")
    sponsor = Column(String(64), nullable=False)
    owner = Column(String(64), nullable=False)
    allowed_scopes = Column(JSON, nullable=False, default=list)
    valid_from = Column(DateTime, nullable=False, default=utc_now)
    contract_expires_at = Column(DateTime, nullable=False, index=True)
    status = Column(String(24), nullable=False, default="active", index=True)  # active | expired | revoked
    auto_revoked_at = Column(DateTime, nullable=True)
    revoked_by = Column(String(64), nullable=True)
    revoke_reason = Column(Text, nullable=True)
    created_by = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    seeded_demo = Column(Boolean, nullable=False, default=False)
