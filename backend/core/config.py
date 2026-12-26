import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    """Positive-integer env setting with a safe fallback for invalid values."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


def _env_bool(name: str, default: bool) -> bool:
    """Boolean env setting: only true/false (case-insensitive) override the default."""
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value == "true":
        return True
    if value == "false":
        return False
    return default


def _env_float_range(name: str, default: float, *, minimum: float, maximum: float) -> float:
    """Finite float env setting within [minimum, maximum], else the safe default."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except (TypeError, ValueError):
        return default
    if value != value or value in (float("inf"), float("-inf")) or not minimum <= value <= maximum:
        return default
    return value


def _env_port(name: str, default: int) -> int:
    """TCP/UDP port env setting; out-of-range values fall back to the default."""
    value = _env_int(name, default, minimum=1)
    return value if value <= 65535 else default


def _env_list(name: str) -> list[str]:
    """Comma-separated list setting (trimmed, empty items removed)."""
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def _env_credentials(env_name: str) -> tuple[str, str]:
    """Independent registry account for one environment; passwords are not trimmed."""
    prefix = f"OPS_REGISTRY_{env_name.upper()}"
    username = os.getenv(f"{prefix}_USER", "").strip()
    password = os.getenv(f"{prefix}_PASSWORD", "")
    return username, password


def _weak_secret(value: str, *, minimum: int = 32) -> bool:
    """True for missing, short, or well-known placeholder signing/encryption keys."""
    raw = (value or "").strip()
    low = raw.lower()
    if len(raw) < minimum:
        return True
    markers = (
        "change-in-prod",
        "change-me",
        "changeme",
        "replace-with",
        "placeholder",
        "aether-ops-cyberpunk",
        "your-secret",
        "example-secret",
    )
    return any(marker in low for marker in markers)


# Retired environment variables: still present in some old .env templates but never read.
# Detected by presence only (values are never inspected or logged).
DEPRECATED_ENV_WARNINGS: tuple[tuple[str, str], ...] = (
    ("OPS_DEMO_MODE", "已废弃并已忽略：演示业务数据种子请改用 OPS_SEED_DEMO=true/false"),
    ("OPS_SSH_HOST_KEY_POLICY", "已移除并已忽略：SSH 主机指纹现由资产表 + admin 确认"),
    ("OPS_KNOWN_HOSTS_FILE", "已移除并已忽略：SSH 主机指纹现由资产表 + admin 确认"),
)


KNOWN_WEAK_PASSWORDS = frozenset(
    {
        "admin123",
        "password",
        "password123",
        "12345678",
        "123456789",
        "changeme",
        "change-me",
        "qwerty123",
        "admin@123",
    }
)


def password_is_strong(value: str, *, minimum: int = 12) -> bool:
    """Password policy for bootstrap/privileged accounts in production."""
    pw = value or ""
    if len(pw) < minimum or pw.strip().lower() in KNOWN_WEAK_PASSWORDS:
        return False
    if pw.lower().startswith(("replace-with", "change-me", "changeme")):
        return False
    classes = sum(
        (
            any(ch.islower() for ch in pw),
            any(ch.isupper() for ch in pw),
            any(ch.isdigit() for ch in pw),
            any(not ch.isalnum() for ch in pw),
        )
    )
    return classes >= 3


class Settings:
    APP_NAME: str = "AETHER-OPS // 软硬一体化可观测性、运维管控与发布审核中心"
    APP_VERSION: str = "3.1.0"
    API_PREFIX: str = "/api/v1"

    # Upload root. Importing settings must not create directories; callers create
    # the package/architecture subdirectories when a write is actually requested.
    UPLOAD_DIR: Path = Path(os.getenv("OPS_UPLOAD_DIR", "").strip() or str(DATA_DIR / "uploads")).expanduser()

    # Whether visual pipelines may request execution_mode=live (opt-in).
    PIPELINE_LIVE_ENABLED: bool = _env_bool("OPS_PIPELINE_LIVE_ENABLED", False)

    # Image registry mode: simulation (default, offline) or harbor (real Registry v2).
    REGISTRY_MODE_RAW: str = os.getenv("OPS_REGISTRY_MODE", "simulation").strip().lower()
    REGISTRY_MODE: str = REGISTRY_MODE_RAW if REGISTRY_MODE_RAW in ("simulation", "harbor") else "simulation"
    # Independent credentials per environment: {"dev": (user, password), ...}.
    REGISTRY_CREDENTIALS: dict[str, tuple[str, str]] = {
        "dev": _env_credentials("dev"),
        "preprod": _env_credentials("preprod"),
        "prod": _env_credentials("prod"),
    }
    # Comma-separated host allowlist; empty disables harbor mode (fail closed).
    REGISTRY_ALLOWED_HOSTS: list[str] = _env_list("OPS_REGISTRY_ALLOWED_HOSTS")
    # Optional private CA PEM path used for HTTPS verification (empty = system trust).
    REGISTRY_CA_FILE: str = os.getenv("OPS_REGISTRY_CA_FILE", "").strip()

    # Database (SQLite by default; supports PostgreSQL/TimescaleDB via env)
    DATABASE_URL: str = os.getenv(
        "OPS_DATABASE_URL",
        f"sqlite:///{(DATA_DIR / 'ops_center.db').as_posix()}",
    )
    # PostgreSQL/MySQL pool and per-connection safety limits (ignored for SQLite).
    DB_POOL_SIZE: int = _env_int("OPS_DB_POOL_SIZE", 10)
    DB_MAX_OVERFLOW: int = _env_int("OPS_DB_MAX_OVERFLOW", 20, minimum=0)
    DB_POOL_RECYCLE: int = _env_int("OPS_DB_POOL_RECYCLE", 1800)
    DB_POOL_TIMEOUT: int = _env_int("OPS_DB_POOL_TIMEOUT", 30)
    DB_STATEMENT_TIMEOUT_MS: int = _env_int("OPS_DB_STATEMENT_TIMEOUT_MS", 30000)
    # PBKDF2-SHA256 work factor for new password hashes; legacy 100k hashes remain verifiable.
    PASSWORD_HASH_ITERATIONS: int = _env_int("OPS_PASSWORD_HASH_ITERATIONS", 600_000)
    PASSWORD_HASH_LEGACY_ITERATIONS: int = _env_int("OPS_PASSWORD_HASH_LEGACY_ITERATIONS", 100_000)

    # Security / Auth. There is deliberately no built-in signing/encryption key.
    ENVIRONMENT: str = os.getenv("OPS_ENV", "production").strip().lower() or "production"
    SECRET_KEY: str = os.getenv("OPS_SECRET_KEY", "").strip()
    # Legacy knob kept for backward compatibility of create_access_token's default TTL.
    TOKEN_EXPIRE_MINUTES: int = int(os.getenv("OPS_TOKEN_EXPIRE_MINUTES", "720"))
    # Short-lived bearer access token; the SPA silently renews it via the refresh cookie.
    ACCESS_TOKEN_MINUTES: int = int(os.getenv("OPS_ACCESS_TOKEN_MINUTES", "30"))
    # Test/emergency override: when >0, access tokens expire in this many seconds
    # instead of minutes. Default 0 keeps ACCESS_TOKEN_MINUTES authoritative.
    ACCESS_TOKEN_SECONDS: int = int(os.getenv("OPS_ACCESS_TOKEN_SECONDS", "0"))
    # Opaque rotating refresh token lifetime (HttpOnly, SameSite=Strict cookie).
    REFRESH_TOKEN_DAYS: int = int(os.getenv("OPS_REFRESH_TOKEN_DAYS", "7"))

    # Demonstration fixtures are opt-in only. They never create fixed weak accounts.
    SEED_DEMO: bool = _env_bool("OPS_SEED_DEMO", False)

    # Celery / Redis (auto-fallback to local ThreadPoolExecutor if Redis is unavailable)
    CELERY_BROKER_URL: str = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
    CELERY_RESULT_BACKEND: str = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")
    USE_CELERY: bool = os.getenv("OPS_USE_CELERY", "false").lower() == "true"
    ALLOW_MEMORY_LEASE: bool = _env_bool(
        "OPS_ALLOW_MEMORY_LEASE",
        os.getenv("OPS_ENV", "development").strip().lower() in {"development", "test"},
    )

    # Shared ephemeral state (WS ticket single-use, login rate limiting, token revocation).
    # Empty -> per-process memory store + startup warning. Multi-worker deployments MUST set this.
    REDIS_URL: str = os.getenv("OPS_REDIS_URL", "").strip()

    # Telemetry/alert loop runs only when explicitly enabled. API processes default to false;
    # the dedicated scheduler service (or local start.sh) sets OPS_RUN_COLLECTOR=true.
    RUN_COLLECTOR: bool = os.getenv("OPS_RUN_COLLECTOR", "false").lower() == "true"

    # Prometheus scrape credential. Empty -> /metrics denies every request (secure default).
    METRICS_TOKEN: str = os.getenv("OPS_METRICS_TOKEN", "").strip()

    # Collector & Alert Engine
    COLLECT_INTERVAL_SECONDS: int = int(os.getenv("OPS_COLLECT_INTERVAL", "5"))
    MAX_METRIC_POINTS_PER_HOST: int = int(os.getenv("OPS_MAX_METRIC_POINTS", "300"))
    MAX_LOG_ENTRIES: int = int(os.getenv("OPS_MAX_LOG_ENTRIES", "2000"))

    # 远程资产真实指标采集：对 password/key 资产经 SSH 执行只读 /proc 脚本，
    # 关闭后回退为仅 TCP 探活（指标保持旧值，不再伪造）。
    REMOTE_METRICS_ENABLED: bool = _env_bool("OPS_REMOTE_METRICS_ENABLED", True)
    # 单次 SSH 连接 + 脚本执行的总超时（秒）。
    REMOTE_METRICS_TIMEOUT: int = _env_int("OPS_REMOTE_METRICS_TIMEOUT", 8)
    # 一轮采集中远程 SSH 采集的最大并发数。
    REMOTE_METRICS_CONCURRENCY: int = _env_int("OPS_REMOTE_METRICS_CONCURRENCY", 16)

    # Syslog 接收器：只在 scheduler 进程（OPS_RUN_COLLECTOR=true）启动；本地单进程模式
    # 由 API 进程内的采集生命周期启动。默认关闭，避免无意中暴露 UDP/TCP 端口。
    SYSLOG_ENABLED: bool = _env_bool("OPS_SYSLOG_ENABLED", False)
    SYSLOG_BIND: str = os.getenv("OPS_SYSLOG_BIND", "127.0.0.1").strip() or "127.0.0.1"
    # 默认 5140 而不是 514：容器以非 root 运行，无法绑定特权端口。
    SYSLOG_PORT: int = _env_port("OPS_SYSLOG_PORT", 5140)
    # CIDR 白名单（逗号分隔）；留空时仅接受已纳管资产的 IP。
    SYSLOG_ALLOWED_CIDRS: list = [c.strip() for c in os.getenv("OPS_SYSLOG_ALLOWED_CIDRS", "").split(",") if c.strip()]
    # 单来源令牌桶速率上限（条/秒）。
    SYSLOG_RATE_LIMIT_PER_SOURCE: int = _env_int("OPS_SYSLOG_RATE_LIMIT_PER_SOURCE", 200)
    # TCP 最大并发连接数，超出后新连接立即关闭。
    SYSLOG_MAX_TCP_CONNECTIONS: int = _env_int("OPS_SYSLOG_MAX_TCP_CONNECTIONS", 64)

    # Batch executor (thread-pool runner only; the Celery path is unchanged).
    # Jobs and per-host fan-out use separate pools so slow hosts cannot starve
    # job dispatch. Invalid/zero values fall back to the defaults.
    BATCH_MAX_CONCURRENT_JOBS: int = _env_int("OPS_BATCH_MAX_CONCURRENT_JOBS", 4)
    BATCH_MAX_CONCURRENT_HOSTS: int = _env_int("OPS_BATCH_MAX_CONCURRENT_HOSTS", 16)
    BATCH_MAX_QUEUED_JOBS: int = _env_int("OPS_BATCH_MAX_QUEUED_JOBS", 100)
    # Watchdog timeout for pending/running batch jobs reaped by scheduler (0 disables).
    BATCH_JOB_TIMEOUT_SECONDS: int = _env_int("OPS_BATCH_JOB_TIMEOUT_SECONDS", 600, minimum=0)

    # Default Admin Credentials
    DEFAULT_ADMIN_USER: str = os.getenv("OPS_ADMIN_USER", "admin")
    # Empty means "not configured"; non-demo startup refuses unless an existing admin has
    # already been secured. Demo mode falls back to the documented demo password.
    DEFAULT_ADMIN_PASS: str = os.getenv("OPS_ADMIN_PASS", "")

    # AAM SSO (OAuth2 Authorization Code + PKCE, OIDC userinfo).
    # AAM_ENABLED shows the SSO button; AAM_REQUIRED disables local password login.
    AAM_ENABLED: bool = _env_bool("OPS_AAM_ENABLED", False)
    AAM_REQUIRED: bool = _env_bool("OPS_AAM_REQUIRED", False)
    AAM_PROVIDER_NAME: str = os.getenv("OPS_AAM_PROVIDER_NAME", "AAM").strip() or "AAM"
    AAM_ISSUER: str = os.getenv("OPS_AAM_ISSUER", "").strip().rstrip("/")
    AAM_CLIENT_ID: str = os.getenv("OPS_AAM_CLIENT_ID", "").strip()
    AAM_CLIENT_SECRET: str = os.getenv("OPS_AAM_CLIENT_SECRET", "").strip()
    AAM_AUTHORIZATION_URL: str = os.getenv("OPS_AAM_AUTHORIZATION_URL", "").strip()
    AAM_TOKEN_URL: str = os.getenv("OPS_AAM_TOKEN_URL", "").strip()
    AAM_USERINFO_URL: str = os.getenv("OPS_AAM_USERINFO_URL", "").strip()
    AAM_REDIRECT_URI: str = os.getenv("OPS_AAM_REDIRECT_URI", "").strip()
    AAM_SCOPES: str = os.getenv("OPS_AAM_SCOPES", "openid profile email").strip()
    AAM_USERNAME_CLAIM: str = os.getenv("OPS_AAM_USERNAME_CLAIM", "preferred_username").strip()
    AAM_DISPLAY_NAME_CLAIM: str = os.getenv("OPS_AAM_DISPLAY_NAME_CLAIM", "name").strip()
    AAM_EMAIL_CLAIM: str = os.getenv("OPS_AAM_EMAIL_CLAIM", "email").strip()
    AAM_ROLE_CLAIM: str = os.getenv("OPS_AAM_ROLE_CLAIM", "").strip()
    AAM_ROLE_MAP: str = os.getenv("OPS_AAM_ROLE_MAP", "{}").strip()
    AAM_DEFAULT_ROLE: str = os.getenv("OPS_AAM_DEFAULT_ROLE", "viewer").strip().lower()
    AAM_ALLOWED_EMAIL_DOMAINS: list = [
        d.strip().lower().lstrip("@") for d in os.getenv("OPS_AAM_ALLOWED_EMAIL_DOMAINS", "").split(",") if d.strip()
    ]
    AAM_HTTP_TIMEOUT: int = _env_int("OPS_AAM_HTTP_TIMEOUT", 10)
    AAM_VERIFY_TLS: bool = _env_bool("OPS_AAM_VERIFY_TLS", True)
    AAM_PKCE: bool = _env_bool("OPS_AAM_PKCE", True)
    AAM_TOKEN_AUTH_METHOD: str = os.getenv("OPS_AAM_TOKEN_AUTH_METHOD", "client_secret_basic").strip().lower()
    AAM_AUTO_CREATE_USERS: bool = _env_bool("OPS_AAM_AUTO_CREATE_USERS", True)
    # AAM identity-provider side: the `auto_approve=true` authorize shortcut (smoke scripts/tests
    # only, never production) and the origins allowed as `post_logout_redirect_uri`.
    AAM_DEV_AUTO_APPROVE: bool = _env_bool("OPS_AAM_DEV_AUTO_APPROVE", False)
    # RS256 ID/access token verification (JWKS). Empty JWKS URL falls back to issuer discovery.
    AAM_JWKS_URL: str = os.getenv("OPS_AAM_JWKS_URL", "").strip()
    # Bind local refresh sessions to the verified AAM session ``sid`` (AAM logins only).
    AAM_SESSION_BINDING: bool = _env_bool("OPS_AAM_SESSION_BINDING", True)
    AAM_POST_LOGOUT_REDIRECTS: list = _env_list("OPS_AAM_POST_LOGOUT_REDIRECTS") or [
        "http://aam.localhost",
        "http://dev.localhost",
        "http://audit.localhost",
        "http://infra.localhost",
        "http://obs.localhost",
        "http://itsm.localhost",
        "http://aam.localhost:8181",
        "http://dev.localhost:8182",
        "http://audit.localhost:8183",
        "http://infra.localhost:8184",
        "http://obs.localhost:8185",
        "http://itsm.localhost:8186",
    ]

    # Hardening
    DATA_KEY: str = os.getenv("OPS_DATA_KEY", "").strip()
    # Multi-key rotation ring: OPS_DATA_KEY is always the primary write key.
    # OPS_DATA_KEY_PREVIOUS and/or a comma-separated OPS_DATA_KEYS list add
    # historical decryption keys (primary first; duplicates are removed).
    DATA_KEY_PREVIOUS: str = os.getenv("OPS_DATA_KEY_PREVIOUS", "").strip()
    DATA_KEYS: str = os.getenv("OPS_DATA_KEYS", "").strip()
    WS_TICKET_SECONDS: int = int(os.getenv("OPS_WS_TICKET_SECONDS", "30"))
    # One-time opaque tickets for native browser downloads (compliance/package artifacts).
    DOWNLOAD_TICKET_SECONDS: int = _env_int("OPS_DOWNLOAD_TICKET_SECONDS", 60)
    MAX_BUNDLE_BYTES: int = _env_int("OPS_MAX_BUNDLE_BYTES", 512 * 1024 * 1024)
    # SFTP upload guard: reject oversized transfers before streaming to disk.
    SFTP_MAX_BYTES: int = _env_int("OPS_SFTP_MAX_BYTES", 50 * 1024 * 1024)
    # PAM: asciicast v2 Web SSH recordings (redacted before disk) and JIT grants.
    SSH_RECORDING_DIR: Path = Path(
        os.getenv("OPS_SSH_RECORDING_DIR", "").strip() or str(DATA_DIR / "recordings" / "ssh")
    ).expanduser()
    # Optional two-person control hook. Off by default for existing batch/SSH flows;
    # when enabled a missing token is rejected and verifier outages fail closed.
    DUAL_CONTROL_REQUIRED: bool = _env_bool("OPS_DUAL_CONTROL_REQUIRED", False)
    AAM_DUAL_CONTROL_VERIFY_URL: str = os.getenv("OPS_AAM_DUAL_CONTROL_VERIFY_URL", "").strip()
    DUAL_CONTROL_TIMEOUT_SECONDS: int = _env_int("OPS_DUAL_CONTROL_TIMEOUT_SECONDS", 5)
    DUAL_CONTROL_CIRCUIT_FAILURE_THRESHOLD: int = _env_int("OPS_DUAL_CONTROL_CIRCUIT_FAILURE_THRESHOLD", 3)
    DUAL_CONTROL_CIRCUIT_RECOVERY_SECONDS: int = _env_int("OPS_DUAL_CONTROL_CIRCUIT_RECOVERY_SECONDS", 30)
    WEBHOOK_CIRCUIT_FAILURE_THRESHOLD: int = _env_int("OPS_WEBHOOK_CIRCUIT_FAILURE_THRESHOLD", 5)
    WEBHOOK_CIRCUIT_RECOVERY_SECONDS: int = _env_int("OPS_WEBHOOK_CIRCUIT_RECOVERY_SECONDS", 30)
    # QA admission policy: external scanners absent -> unconfigured (never fabricated passes).
    QA_GATE_MODE: str = os.getenv("OPS_QA_GATE_MODE", "strict").strip().lower() or "strict"
    QA_MIN_COVERAGE_PERCENT: float = float(os.getenv("OPS_QA_MIN_COVERAGE_PERCENT", "80"))
    QA_MIN_AUTOMATION_PASS_RATE: float = float(os.getenv("OPS_QA_MIN_AUTOMATION_PASS_RATE", "95"))
    QA_MAX_HIGH_VULNERABILITIES: int = int(os.getenv("OPS_QA_MAX_HIGH_VULNERABILITIES", "0"))
    # Background pipeline execution leases: Redis when configured, local fallback otherwise.
    PIPELINE_LEASE_TTL_SECONDS: int = _env_int("OPS_PIPELINE_LEASE_TTL_SECONDS", 30)
    # Pipeline queue/executor sizing and Celery durability knobs. The thread-pool
    # fallback uses these when Celery/Redis is not available; Celery workers ignore the
    # per-process slot counter and rely on the Redis lease instead.
    PIPELINE_MAX_QUEUED_RUNS: int = _env_int("OPS_PIPELINE_MAX_QUEUED_RUNS", 20)
    PIPELINE_MAX_CONCURRENT_RUNS: int = _env_int("OPS_PIPELINE_MAX_CONCURRENT_RUNS", 4)
    # Scheduler leader election (Redis lease with fencing token). Replicas that do
    # not hold the lease stay hot standby and keep their liveness heartbeat fresh.
    SCHEDULER_LEADER_NAMESPACE: str = "aether:scheduler"
    SCHEDULER_LEADER_NAME: str = os.getenv("OPS_SCHEDULER_LEADER_NAME", "leader").strip() or "leader"
    SCHEDULER_LEADER_TTL_SECONDS: int = _env_int("OPS_SCHEDULER_LEADER_TTL_SECONDS", 30)
    SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS: int = _env_int(
        "OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS", 10
    )
    # Enterprise secret providers (stubs report unconfigured until a real client is injected).
    VAULT_ADDR: str = os.getenv("OPS_VAULT_ADDR", "").strip().rstrip("/")
    VAULT_TOKEN: str = os.getenv("OPS_VAULT_TOKEN", "").strip()
    KMS_KEY_ID: str = os.getenv("OPS_KMS_KEY_ID", "").strip()
    # LDAP/AD directory sync. Disabled by default; optional ldap3 dependency is only needed when enabled.
    LDAP_ENABLED: bool = _env_bool("OPS_LDAP_ENABLED", False)
    LDAP_SERVER_URL: str = os.getenv("OPS_LDAP_SERVER_URL", "").strip()
    LDAP_BASE_DN: str = os.getenv("OPS_LDAP_BASE_DN", "").strip()
    LDAP_BIND_DN: str = os.getenv("OPS_LDAP_BIND_DN", "").strip()
    LDAP_BIND_PASSWORD: str = os.getenv("OPS_LDAP_BIND_PASSWORD", "").strip()
    LDAP_USER_FILTER: str = os.getenv("OPS_LDAP_USER_FILTER", "(objectClass=person)").strip() or "(objectClass=person)"
    LDAP_USE_SSL: bool = _env_bool("OPS_LDAP_USE_SSL", True)
    LDAP_SYNC_INTERVAL_SECONDS: int = _env_int("OPS_LDAP_SYNC_INTERVAL_SECONDS", 300, minimum=0)
    # Obs alert escalation defaults.
    ALERT_ESCALATION_INTERVAL_SECONDS: int = _env_int("OPS_ALERT_ESCALATION_INTERVAL_SECONDS", 30, minimum=1)
    # WORM compliance archives (read-only zip + manifest.sha256).
    COMPLIANCE_ARCHIVE_DIR: Path = Path(
        os.getenv("OPS_COMPLIANCE_ARCHIVE_DIR", "").strip() or str(DATA_DIR / "compliance_archives")
    ).expanduser()
    # Periodic full DB revalidation for live WebSockets (cross-worker closure bound).
    WS_REVALIDATE_SECONDS: int = max(1, int(os.getenv("OPS_WS_REVALIDATE_SECONDS", "2")))
    ALLOW_LOCAL_EXEC: bool = _env_bool("OPS_ALLOW_LOCAL_EXEC", False)
    # CORS is an explicit allowlist. Wildcard is rejected in production by fatal_security_error().
    CORS_ORIGINS: list = [
        o.strip() for o in os.getenv("OPS_CORS_ORIGINS", "http://127.0.0.1:8000").split(",") if o.strip()
    ]
    DOCS_ENABLED: bool = _env_bool("OPS_DOCS_ENABLED", True)
    # Opt-in: when true, business pages receive ``style-src 'self'`` (no inline styles).
    # Off by default because Mermaid injects inline ``<style>`` / ``style=`` while rendering
    # (dev-release 应用中心 architecture view, wiki diagrams): under the strict policy the
    # browser refuses those and the diagrams render unreadable. The switch stays available
    # for deployments that have replaced Mermaid rendering.
    CSP_STRICT_STYLE: bool = _env_bool("OPS_CSP_STRICT_STYLE", False)
    # Strong write-control switch: when true, high-impact batch/infra operations must
    # present a valid pre-approved CR change ticket even outside a freeze window.
    REQUIRE_CHANGE_TICKET: bool = _env_bool("OPS_REQUIRE_CHANGE_TICKET", False)
    # Independent scrape credential; ordinary bearer tokens are accepted only from active admins.
    METRICS_ALLOWED_IPS: list = _env_list("OPS_METRICS_ALLOWED_IPS")
    # Outbound notification hardening. Private/loopback targets require exact allowlist entries.
    ALLOW_INSECURE_WEBHOOK_DEV: bool = _env_bool("OPS_ALLOW_INSECURE_WEBHOOK_DEV", False)
    WEBHOOK_ALLOWED_HOSTS: list = _env_list("OPS_WEBHOOK_ALLOWED_HOSTS")
    SMTP_ALLOWED_HOSTS: list = _env_list("OPS_SMTP_ALLOWED_HOSTS")
    SMTP_ALLOWED_PORTS: list = [
        p.strip() for p in os.getenv("OPS_SMTP_ALLOWED_PORTS", "465,587").split(",") if p.strip()
    ]
    WEBHOOK_TIMEOUT_SECONDS: int = _env_int("OPS_WEBHOOK_TIMEOUT_SECONDS", 5)
    WEBHOOK_MAX_RESPONSE_BYTES: int = _env_int("OPS_WEBHOOK_MAX_RESPONSE_BYTES", 65536)
    # SMS provider SPI: config validation requires both values; dispatch also
    # requires a real provider implementation to be registered (none is bundled).
    SMS_PROVIDER: str = os.getenv("OPS_SMS_PROVIDER", "").strip().lower()
    SMS_API_KEY: str = os.getenv("OPS_SMS_API_KEY", "").strip()
    # One-way audit SIEM/webhook export (opt-in; empty URL reports 未配置/待接入).
    SIEM_WEBHOOK_URL: str = os.getenv("OPS_SIEM_WEBHOOK_URL", "").strip()
    SIEM_WEBHOOK_TOKEN: str = os.getenv("OPS_SIEM_WEBHOOK_TOKEN", "").strip()
    SIEM_EXPORT_BATCH_SIZE: int = _env_int("OPS_SIEM_EXPORT_BATCH_SIZE", 100, minimum=1)
    # Reserve SBOM/image-signature release gate checkpoints. With no provider wired,
    # evaluation reports ``not_configured`` (未配置/待接入), never a fabricated pass.
    SUPPLY_CHAIN_GATE_ENABLED: bool = _env_bool("OPS_SUPPLY_CHAIN_GATE_ENABLED", True)
    SUPPLY_CHAIN_GATE_REQUIRED: bool = _env_bool("OPS_SUPPLY_CHAIN_GATE_REQUIRED", False)
    LOGIN_MAX_FAILURES: int = int(os.getenv("OPS_LOGIN_MAX_FAILURES", "5"))
    # Aggregate per-source-IP budget across all usernames (password-spray defense).
    LOGIN_IP_MAX_FAILURES: int = int(os.getenv("OPS_LOGIN_IP_MAX_FAILURES", "20"))
    LOGIN_LOCK_SECONDS: int = int(os.getenv("OPS_LOGIN_LOCK_SECONDS", "300"))
    AUDIT_RETENTION_DAYS: int = _env_int("OPS_AUDIT_RETENTION_DAYS", 180, minimum=0)
    ALERT_EVENT_RETENTION_DAYS: int = _env_int("OPS_ALERT_RETENTION_DAYS", 90, minimum=0)
    BATCH_RESULT_RETENTION_DAYS: int = _env_int("OPS_BATCH_RETENTION_DAYS", 90, minimum=0)
    RETENTION_EVERY_TICKS: int = _env_int("OPS_RETENTION_EVERY_TICKS", 60)
    # Bounded growth for actionable-inbox receipts and terminal PAM grants.
    # 0 disables that policy; active grants are never deleted by retention.
    INBOX_RECEIPT_RETENTION_DAYS: int = _env_int("OPS_INBOX_RECEIPT_RETENTION_DAYS", 90, minimum=0)
    PAM_GRANT_RETENTION_DAYS: int = _env_int("OPS_PAM_GRANT_RETENTION_DAYS", 90, minimum=0)
    # Leader-only platform self-check cadence and data-filesystem warning watermark.
    PLATFORM_SELFCHECK_INTERVAL_SECONDS: int = _env_int("OPS_PLATFORM_SELFCHECK_INTERVAL_SECONDS", 3600)
    PLATFORM_DISK_WARN_PERCENT: float = _env_float_range(
        "OPS_PLATFORM_DISK_WARN_PERCENT", 85.0, minimum=1.0, maximum=100.0
    )
    # Leader-only T-30/T-7/T-1 expiry scan cadence (dedup makes hourly rescans cheap).
    SECRET_EXPIRY_SCAN_INTERVAL_SECONDS: int = _env_int("OPS_SECRET_EXPIRY_SCAN_INTERVAL_SECONDS", 3600)

    def is_production(self) -> bool:
        return (self.ENVIRONMENT or "").strip().lower() == "production"

    def docs_enabled(self) -> bool:
        # Production never exposes Swagger/OpenAPI without an authenticated proxy in front.
        return False if self.is_production() else bool(self.DOCS_ENABLED)

    def secret_key_is_default(self) -> bool:
        """OPS_SECRET_KEY 为缺失、过短或公开占位值时返回 True。"""
        return _weak_secret(self.SECRET_KEY)

    def data_key_is_default(self) -> bool:
        return _weak_secret(self.DATA_KEY)

    def effective_data_key(self) -> str:
        """Field-encryption key; production startup requires the explicit OPS_DATA_KEY."""
        if self.DATA_KEY:
            return self.DATA_KEY
        if self.is_production():
            return ""
        # Development/test convenience only; never used after production validation.
        return self.SECRET_KEY

    @staticmethod
    def _split_key_material(value: object) -> list[str]:
        if isinstance(value, (list, tuple)):
            raw_items = [str(item) for item in value]
        else:
            raw_items = str(value or "").split(",")
        return [item.strip() for item in raw_items if item and item.strip()]

    def effective_data_keys(self) -> list[str]:
        """Ordered MultiFernet ring: primary write key first, then historical keys."""
        candidates: list[str] = []
        primary = self.effective_data_key()
        if primary:
            candidates.append(primary)
        candidates.extend(self._split_key_material(self.DATA_KEYS))
        candidates.extend(self._split_key_material(self.DATA_KEY_PREVIOUS))
        return list(dict.fromkeys(candidates))

    # PaaS / GitOps 集成（Gitea + Gitea Actions + Coolify + Traefik）
    GITEA_URL: str = os.getenv("OPS_GITEA_URL", "").strip().rstrip("/")
    GITEA_TOKEN: str = os.getenv("OPS_GITEA_TOKEN", "").strip()
    COOLIFY_URL: str = os.getenv("OPS_COOLIFY_URL", "").strip().rstrip("/")
    COOLIFY_TOKEN: str = os.getenv("OPS_COOLIFY_TOKEN", "").strip()
    COOLIFY_DEPLOY_TIMEOUT_SECONDS: int = _env_int("OPS_COOLIFY_DEPLOY_TIMEOUT_SECONDS", 600)
    COOLIFY_DEPLOY_POLL_SECONDS: int = _env_int("OPS_COOLIFY_DEPLOY_POLL_SECONDS", 5)
    TRAEFIK_API_URL: str = os.getenv("OPS_TRAEFIK_API_URL", "").strip().rstrip("/")

    def aam_active(self) -> bool:
        return bool(self.AAM_ENABLED or self.AAM_REQUIRED)

    def aam_configured(self) -> bool:
        has_client = bool(self.AAM_CLIENT_ID and self.AAM_REDIRECT_URI)
        has_endpoints = bool(
            self.AAM_ISSUER or (self.AAM_AUTHORIZATION_URL and self.AAM_TOKEN_URL and self.AAM_USERINFO_URL)
        )
        return has_client and has_endpoints

    def aam_ready(self) -> bool:
        return self.aam_active() and self.aam_configured()

    def fatal_security_error(self) -> str | None:
        """必须中止启动的致命安全配置错误；None 表示可以继续。"""
        env = (self.ENVIRONMENT or "").strip().lower()
        if env not in {"production", "development", "test"}:
            return "启动被拒绝：OPS_ENV 必须是 production、development 或 test。"
        if self.is_production():
            if self.secret_key_is_default():
                return "启动被拒绝：生产模式必须设置强随机 OPS_SECRET_KEY（至少 32 字符，不得为公开占位值或缺失）。"
            if self.data_key_is_default():
                return (
                    "启动被拒绝：生产模式必须设置独立、强随机的 OPS_DATA_KEY（至少 32 字符，不得为公开占位值或缺失）。"
                )
            if self.DATA_KEY == self.SECRET_KEY:
                return "启动被拒绝：生产模式 OPS_DATA_KEY 必须与 OPS_SECRET_KEY 不同。"
            if self.DEFAULT_ADMIN_PASS and not password_is_strong(self.DEFAULT_ADMIN_PASS):
                return (
                    "启动被拒绝：生产模式 OPS_ADMIN_PASS 为弱口令或公开占位值，"
                    "必须使用至少 12 位、包含大小写/数字/符号中至少三类的强密码。"
                )
            if self.SEED_DEMO:
                return "启动被拒绝：生产模式不得启用 OPS_SEED_DEMO=true。"
            if "*" in self.CORS_ORIGINS:
                return "启动被拒绝：生产模式 OPS_CORS_ORIGINS 禁止使用通配符 *。"
            if self.AAM_DEV_AUTO_APPROVE:
                return "启动被拒绝：生产模式不得启用 OPS_AAM_DEV_AUTO_APPROVE=true。"
            if self.AAM_REQUIRED and not self.AAM_CLIENT_SECRET:
                return "启动被拒绝：已强制 AAM 登录但缺少 OPS_AAM_CLIENT_SECRET，生产模式必须显式配置客户端密钥。"
        if self.ALLOW_INSECURE_WEBHOOK_DEV and self.is_production():
            return "启动被拒绝：OPS_ALLOW_INSECURE_WEBHOOK_DEV 仅允许在本地开发/测试模式启用。"
        if self.aam_active() and not self.aam_configured():
            return (
                "启动被拒绝：已启用 AAM 登录但配置不完整。需要 OPS_AAM_CLIENT_ID、"
                "OPS_AAM_REDIRECT_URI，以及 OPS_AAM_ISSUER 或完整的授权/令牌/用户信息端点。"
            )
        if self.AAM_TOKEN_AUTH_METHOD not in {"client_secret_basic", "client_secret_post"}:
            return "启动被拒绝：OPS_AAM_TOKEN_AUTH_METHOD 只能是 client_secret_basic 或 client_secret_post。"
        if self.AAM_DEFAULT_ROLE not in {"viewer", "operator", "admin"}:
            return "启动被拒绝：OPS_AAM_DEFAULT_ROLE 必须是 viewer、operator 或 admin。"
        if not self.SMTP_ALLOWED_PORTS:
            return "启动被拒绝：OPS_SMTP_ALLOWED_PORTS 不能为空。"
        try:
            ports = [int(p) for p in self.SMTP_ALLOWED_PORTS]
        except (TypeError, ValueError):
            return "启动被拒绝：OPS_SMTP_ALLOWED_PORTS 必须是逗号分隔的端口号。"
        if any(p < 1 or p > 65535 for p in ports):
            return "启动被拒绝：OPS_SMTP_ALLOWED_PORTS 包含非法端口。"
        return None

    def insecure_defaults(self) -> list:
        """Return a list of warnings for unsafe default settings (shown at startup)."""
        warns = []
        if self.secret_key_is_default():
            warns.append("OPS_SECRET_KEY 缺失、过短或仍为公开占位值")
        if self.data_key_is_default():
            warns.append("OPS_DATA_KEY 缺失、过短或仍为公开占位值")
        for index, key in enumerate(self.effective_data_keys()[1:], start=1):
            if _weak_secret(key):
                warns.append(f"OPS_DATA_KEYS/OPS_DATA_KEY_PREVIOUS 第 {index} 个历史解密密钥过短或为占位值")
        if self.DEFAULT_ADMIN_PASS and not password_is_strong(self.DEFAULT_ADMIN_PASS):
            warns.append("OPS_ADMIN_PASS 为弱口令/占位值")
        if "*" in self.CORS_ORIGINS:
            warns.append("CORS 允许所有来源 (OPS_CORS_ORIGINS=*)")
        if self.SEED_DEMO:
            warns.append("OPS_SEED_DEMO=true：已启用演示业务数据种子（不会创建固定口令账号）；仅限显式演示/测试环境。")
        if self.ALLOW_LOCAL_EXEC:
            warns.append(
                "OPS_ALLOW_LOCAL_EXEC=true：admin 可在管控机本机执行命令/打开本机 shell，生产环境建议关闭 (false)"
            )
        if not self.METRICS_TOKEN:
            warns.append("OPS_METRICS_TOKEN 未配置：/metrics 将拒绝所有抓取请求")
        if not self.REDIS_URL:
            warns.append("OPS_REDIS_URL 未配置：WS 票据防重放/登录限流/令牌吊销降级为进程内状态，多 Worker 不安全")
        if self.is_production() and not self.CSP_STRICT_STYLE:
            warns.append(
                "OPS_CSP_STRICT_STYLE=false：业务页面 CSP 的 style-src 仍含 'unsafe-inline'"
                "（Mermaid 架构图渲染时注入内联样式，改造完成前保持 false）"
            )
        if self.REGISTRY_MODE_RAW not in ("simulation", "harbor"):
            warns.append(f"OPS_REGISTRY_MODE={self.REGISTRY_MODE_RAW!r} 非法，已回退为 simulation")
        if self.REGISTRY_MODE == "harbor" and not self.REGISTRY_ALLOWED_HOSTS:
            warns.append("OPS_REGISTRY_MODE=harbor 但 OPS_REGISTRY_ALLOWED_HOSTS 为空：harbor 模式不可用")
        for env_name in ("dev", "preprod", "prod"):
            username, password = self.REGISTRY_CREDENTIALS.get(env_name, ("", ""))
            if not str(username).strip() or not str(password):
                warns.append(
                    f"OPS_REGISTRY_{env_name.upper()}_USER/PASSWORD 凭据缺失：harbor 模式下 {env_name} 库不可用"
                )
        if self.REGISTRY_MODE == "harbor" and self.REGISTRY_CA_FILE:
            if not Path(self.REGISTRY_CA_FILE).expanduser().is_file():
                warns.append(f"OPS_REGISTRY_CA_FILE 指向的 CA 文件不存在: {self.REGISTRY_CA_FILE}")
        if self.SYSLOG_ENABLED:
            warns.append(
                f"OPS_SYSLOG_ENABLED=true：scheduler 将监听 {self.SYSLOG_BIND}:{self.SYSLOG_PORT} (UDP/TCP)，"
                "请确认 OPS_SYSLOG_ALLOWED_CIDRS 与网络防火墙已按最小范围配置"
            )
        if self.SYSLOG_BIND in {"0.0.0.0", "::", "[::]"} and not self.SYSLOG_ALLOWED_CIDRS:
            warns.append(
                "OPS_SYSLOG_BIND 绑定所有网卡且 OPS_SYSLOG_ALLOWED_CIDRS 为空：仅按已纳管资产 IP 限制；"
                "生产环境必须限制来源 CIDR/防火墙或改为 127.0.0.1"
            )
        if self.AAM_ENABLED and not self.AAM_REQUIRED:
            warns.append(
                "OPS_AAM_ENABLED=true 但 OPS_AAM_REQUIRED=false：本地口令登录仍可用；"
                "如需强制 AAM 登录，请设置 OPS_AAM_REQUIRED=true"
            )
        if self.aam_active() and not self.AAM_ALLOWED_EMAIL_DOMAINS:
            warns.append("OPS_AAM_ALLOWED_EMAIL_DOMAINS 为空：将接受 AAM 返回的任意邮箱域，建议限制为企业受信域")
        warns.extend(self.deprecated_env_warnings())
        return warns

    def deprecated_env_warnings(self) -> list:
        """Warn once per retired env var still present in os.environ (presence only, never the value)."""
        warns = []
        for name, message in DEPRECATED_ENV_WARNINGS:
            if name in os.environ:
                warns.append(f"{name} {message}")
        return warns


settings = Settings()
