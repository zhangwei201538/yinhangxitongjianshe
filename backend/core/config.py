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


def _env_port(name: str, default: int) -> int:
    """TCP/UDP port env setting; out-of-range values fall back to the default."""
    value = _env_int(name, default, minimum=1)
    return value if value <= 65535 else default


class Settings:
    APP_NAME: str = "AETHER-OPS // 企业级可观测性、运维管控与发布审核中心"
    APP_VERSION: str = "2.6.0"
    API_PREFIX: str = "/api/v1"

    # Database (SQLite by default; supports PostgreSQL/TimescaleDB via env)
    DATABASE_URL: str = os.getenv(
        "OPS_DATABASE_URL",
        f"sqlite:///{(DATA_DIR / 'ops_center.db').as_posix()}",
    )

    # Security / Auth
    SECRET_KEY: str = os.getenv("OPS_SECRET_KEY", "aether-ops-cyberpunk-secret-key-2026-change-in-prod")
    # Legacy knob kept for backward compatibility of create_access_token's default TTL.
    TOKEN_EXPIRE_MINUTES: int = int(os.getenv("OPS_TOKEN_EXPIRE_MINUTES", "720"))
    # Short-lived bearer access token; the SPA silently renews it via the refresh cookie.
    ACCESS_TOKEN_MINUTES: int = int(os.getenv("OPS_ACCESS_TOKEN_MINUTES", "30"))
    # Test/emergency override: when >0, access tokens expire in this many seconds
    # instead of minutes. Default 0 keeps ACCESS_TOKEN_MINUTES authoritative.
    ACCESS_TOKEN_SECONDS: int = int(os.getenv("OPS_ACCESS_TOKEN_SECONDS", "0"))
    # Opaque rotating refresh token lifetime (HttpOnly, SameSite=Strict cookie).
    REFRESH_TOKEN_DAYS: int = int(os.getenv("OPS_REFRESH_TOKEN_DAYS", "7"))

    # Demo mode: gates the quick-fill demo accounts on the login page. Never enable in production.
    DEMO_MODE: bool = os.getenv("OPS_DEMO_MODE", "false").lower() == "true"

    # Celery / Redis (auto-fallback to local ThreadPoolExecutor if Redis is unavailable)
    CELERY_BROKER_URL: str = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
    CELERY_RESULT_BACKEND: str = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")
    USE_CELERY: bool = os.getenv("OPS_USE_CELERY", "false").lower() == "true"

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
    SYSLOG_BIND: str = os.getenv("OPS_SYSLOG_BIND", "0.0.0.0").strip() or "0.0.0.0"
    # 默认 5140 而不是 514：容器以非 root 运行，无法绑定特权端口。
    SYSLOG_PORT: int = _env_port("OPS_SYSLOG_PORT", 5140)
    # CIDR 白名单（逗号分隔）；留空时仅接受已纳管资产的 IP。
    SYSLOG_ALLOWED_CIDRS: list = [
        c.strip() for c in os.getenv("OPS_SYSLOG_ALLOWED_CIDRS", "").split(",") if c.strip()
    ]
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
        d.strip().lower().lstrip("@")
        for d in os.getenv("OPS_AAM_ALLOWED_EMAIL_DOMAINS", "").split(",")
        if d.strip()
    ]
    AAM_HTTP_TIMEOUT: int = _env_int("OPS_AAM_HTTP_TIMEOUT", 10)
    AAM_VERIFY_TLS: bool = _env_bool("OPS_AAM_VERIFY_TLS", True)
    AAM_PKCE: bool = _env_bool("OPS_AAM_PKCE", True)
    AAM_TOKEN_AUTH_METHOD: str = os.getenv("OPS_AAM_TOKEN_AUTH_METHOD", "client_secret_basic").strip().lower()
    AAM_AUTO_CREATE_USERS: bool = _env_bool("OPS_AAM_AUTO_CREATE_USERS", True)

    # Hardening
    DATA_KEY: str = os.getenv("OPS_DATA_KEY", "")  # field-encryption key; defaults to derivation from SECRET_KEY
    WS_TICKET_SECONDS: int = int(os.getenv("OPS_WS_TICKET_SECONDS", "30"))
    # Periodic full DB revalidation for live WebSockets (cross-worker closure bound).
    WS_REVALIDATE_SECONDS: int = max(1, int(os.getenv("OPS_WS_REVALIDATE_SECONDS", "2")))
    ALLOW_LOCAL_EXEC: bool = _env_bool("OPS_ALLOW_LOCAL_EXEC", False)
    # SSH host key verification: tofu (trust-on-first-use, persisted) or strict (known_hosts only).
    SSH_HOST_KEY_POLICY_RAW: str = os.getenv("OPS_SSH_HOST_KEY_POLICY", "tofu").strip().lower()
    SSH_HOST_KEY_POLICY: str = SSH_HOST_KEY_POLICY_RAW if SSH_HOST_KEY_POLICY_RAW in ("tofu", "strict") else "tofu"
    KNOWN_HOSTS_FILE: str = os.getenv("OPS_KNOWN_HOSTS_FILE", "").strip() or str(DATA_DIR / "known_hosts")
    CORS_ORIGINS: list = [o.strip() for o in os.getenv("OPS_CORS_ORIGINS", "*").split(",") if o.strip()]
    LOGIN_MAX_FAILURES: int = int(os.getenv("OPS_LOGIN_MAX_FAILURES", "5"))
    # Aggregate per-source-IP budget across all usernames (password-spray defense).
    LOGIN_IP_MAX_FAILURES: int = int(os.getenv("OPS_LOGIN_IP_MAX_FAILURES", "20"))
    LOGIN_LOCK_SECONDS: int = int(os.getenv("OPS_LOGIN_LOCK_SECONDS", "300"))
    AUDIT_RETENTION_DAYS: int = int(os.getenv("OPS_AUDIT_RETENTION_DAYS", "180"))
    RETENTION_EVERY_TICKS: int = int(os.getenv("OPS_RETENTION_EVERY_TICKS", "60"))

    def secret_key_is_default(self) -> bool:
        """OPS_SECRET_KEY 是否仍为内置（公开）默认值/占位值。"""
        return "change" in self.SECRET_KEY or self.SECRET_KEY.startswith("aether-ops-cyberpunk")

    # PaaS / GitOps 集成（Gitea + Gitea Actions + Coolify + Traefik）
    GITEA_URL: str = os.getenv("OPS_GITEA_URL", "").strip().rstrip("/")
    GITEA_TOKEN: str = os.getenv("OPS_GITEA_TOKEN", "").strip()
    COOLIFY_URL: str = os.getenv("OPS_COOLIFY_URL", "").strip().rstrip("/")
    COOLIFY_TOKEN: str = os.getenv("OPS_COOLIFY_TOKEN", "").strip()
    TRAEFIK_API_URL: str = os.getenv("OPS_TRAEFIK_API_URL", "").strip().rstrip("/")

    def aam_active(self) -> bool:
        return bool(self.AAM_ENABLED or self.AAM_REQUIRED)

    def aam_configured(self) -> bool:
        has_client = bool(self.AAM_CLIENT_ID and self.AAM_REDIRECT_URI)
        has_endpoints = bool(
            self.AAM_ISSUER
            or (self.AAM_AUTHORIZATION_URL and self.AAM_TOKEN_URL and self.AAM_USERINFO_URL)
        )
        return has_client and has_endpoints

    def aam_ready(self) -> bool:
        return self.aam_active() and self.aam_configured()

    def fatal_security_error(self) -> str | None:
        """非演示模式下必须中止启动的致命安全配置错误；None 表示可以继续。

        OPS_DATA_KEY 缺省时由 SECRET_KEY 派生，默认密钥意味着库中 SSH 凭据
        可用公开值解出，因此这里必须拒绝启动而不是只打警告。
        """
        if not self.DEMO_MODE and self.secret_key_is_default():
            return (
                "启动被拒绝：OPS_SECRET_KEY 仍为内置默认值。非演示模式必须设置强随机 "
                "OPS_SECRET_KEY（否则 OPS_DATA_KEY 缺省时由其派生，库中 SSH 凭据等同明文）；"
                "仅本地演示可显式设置 OPS_DEMO_MODE=true。"
            )
        if self.aam_active() and not self.aam_configured():
            return (
                "启动被拒绝：已启用 AAM 登录但配置不完整。需要 OPS_AAM_CLIENT_ID、"
                "OPS_AAM_REDIRECT_URI，以及 OPS_AAM_ISSUER 或完整的授权/令牌/用户信息端点。"
            )
        if self.AAM_TOKEN_AUTH_METHOD not in {"client_secret_basic", "client_secret_post"}:
            return (
                "启动被拒绝：OPS_AAM_TOKEN_AUTH_METHOD 只能是 "
                "client_secret_basic 或 client_secret_post。"
            )
        if self.AAM_DEFAULT_ROLE not in {"viewer", "operator", "admin"}:
            return "启动被拒绝：OPS_AAM_DEFAULT_ROLE 必须是 viewer、operator 或 admin。"
        return None

    def insecure_defaults(self) -> list:
        """Return a list of warnings for unsafe default settings (shown at startup)."""
        warns = []
        if self.secret_key_is_default():
            warns.append("OPS_SECRET_KEY 仍为默认值，请在生产环境替换为随机强密钥")
        if self.DEFAULT_ADMIN_PASS == "admin123":
            warns.append("默认管理员口令 admin123 未修改")
        if "*" in self.CORS_ORIGINS:
            warns.append("CORS 允许所有来源 (OPS_CORS_ORIGINS=*)")
        if self.DEMO_MODE:
            warns.append(
                "OPS_DEMO_MODE=true：演示模式使用固定演示口令（admin123 / ops123456），"
                "登录页会展示演示账号快速填充；切勿用于生产！"
            )
        if self.ALLOW_LOCAL_EXEC:
            warns.append(
                "OPS_ALLOW_LOCAL_EXEC=true：admin 可在管控机本机执行命令/打开本机 shell，"
                "生产环境建议关闭 (false)"
            )
        if self.SSH_HOST_KEY_POLICY_RAW not in ("tofu", "strict"):
            warns.append(
                f"OPS_SSH_HOST_KEY_POLICY={self.SSH_HOST_KEY_POLICY_RAW!r} 非法，已回退为 tofu"
            )
        if not self.METRICS_TOKEN:
            warns.append("OPS_METRICS_TOKEN 未配置：/metrics 将拒绝所有抓取请求")
        if not self.REDIS_URL:
            warns.append("OPS_REDIS_URL 未配置：WS 票据防重放/登录限流/令牌吊销降级为进程内状态，多 Worker 不安全")
        if self.SYSLOG_ENABLED:
            warns.append(
                f"OPS_SYSLOG_ENABLED=true：scheduler 将监听 {self.SYSLOG_BIND}:{self.SYSLOG_PORT} (UDP/TCP)，"
                "请确认 OPS_SYSLOG_ALLOWED_CIDRS 与网络防火墙已按最小范围配置"
            )
        if self.AAM_ENABLED and not self.AAM_REQUIRED:
            warns.append(
                "OPS_AAM_ENABLED=true 但 OPS_AAM_REQUIRED=false：本地口令登录仍可用；"
                "如需强制 AAM 登录，请设置 OPS_AAM_REQUIRED=true"
            )
        if self.aam_active() and not self.AAM_ALLOWED_EMAIL_DOMAINS:
            warns.append(
                "OPS_AAM_ALLOWED_EMAIL_DOMAINS 为空：将接受 AAM 返回的任意邮箱域，"
                "建议限制为企业受信域"
            )
        return warns


settings = Settings()
