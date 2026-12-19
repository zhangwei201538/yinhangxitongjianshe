"""LDAP/AD directory synchronization with fail-closed deprovisioning."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Protocol

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.session_control import invalidate_user_sessions


class DirectorySyncUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class DirectoryUser:
    username: str
    active: bool = True
    full_name: str = ""
    email: str = ""
    department: str = ""
    dn: str = ""


class DirectoryProvider(Protocol):
    name: str

    def fetch_users(self) -> Iterable[DirectoryUser]: ...


class UnconfiguredDirectoryProvider:
    name = "unconfigured"

    def fetch_users(self) -> list[DirectoryUser]:
        raise DirectorySyncUnavailable("LDAP/AD 未配置，目录同步状态为 unconfigured")


def _ldap_attr(attrs: dict, key: str) -> str:
    value = attrs.get(key) or ""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return str(value)


class LdapDirectoryProvider:
    """ldap3-backed provider; optional dependency missing is explicitly unconfigured."""

    name = "ldap"

    def __init__(
        self,
        *,
        server_url: Optional[str] = None,
        base_dn: Optional[str] = None,
        bind_dn: Optional[str] = None,
        bind_password: Optional[str] = None,
        user_filter: Optional[str] = None,
        use_ssl: Optional[bool] = None,
    ) -> None:
        self.server_url = server_url if server_url is not None else settings.LDAP_SERVER_URL
        self.base_dn = base_dn if base_dn is not None else settings.LDAP_BASE_DN
        self.bind_dn = bind_dn if bind_dn is not None else settings.LDAP_BIND_DN
        self.bind_password = bind_password if bind_password is not None else settings.LDAP_BIND_PASSWORD
        self.user_filter = user_filter if user_filter is not None else settings.LDAP_USER_FILTER
        self.use_ssl = use_ssl if use_ssl is not None else settings.LDAP_USE_SSL

    @property
    def configured(self) -> bool:
        return bool(settings.LDAP_ENABLED and self.server_url and self.base_dn and self.bind_dn and self.bind_password)

    def fetch_users(self) -> list[DirectoryUser]:
        if not self.configured:
            raise DirectorySyncUnavailable("LDAP/AD 未启用或缺少服务器/BaseDN/绑定凭据，状态为 unconfigured")
        try:
            import ldap3  # type: ignore[import-not-found]
        except ImportError as exc:
            raise DirectorySyncUnavailable("LDAP 适配器缺少可选的 ldap3 库，未启用目录同步") from exc
        server = ldap3.Server(self.server_url, use_ssl=bool(self.use_ssl), connect_timeout=5)
        try:
            connection = ldap3.Connection(
                server, user=self.bind_dn, password=self.bind_password, auto_bind=True, receive_timeout=10
            )
            connection.search(
                self.base_dn,
                self.user_filter,
                attributes=[
                    "sAMAccountName",
                    "userPrincipalName",
                    "displayName",
                    "mail",
                    "department",
                    "userAccountControl",
                ],
            )
            result: list[DirectoryUser] = []
            for entry in connection.response or []:
                attrs = entry.get("attributes") or entry.get("raw_attributes") or {}
                username = (
                    _ldap_attr(attrs, "sAMAccountName")
                    or _ldap_attr(attrs, "userPrincipalName").split("@")[0]
                ).strip()
                if not username:
                    continue
                uac = _ldap_attr(attrs, "userAccountControl")
                try:
                    disabled_bit = bool(int(uac) & 2) if uac else False
                except ValueError:
                    disabled_bit = False
                result.append(
                    DirectoryUser(
                        username=username,
                        active=not disabled_bit,
                        full_name=_ldap_attr(attrs, "displayName"),
                        email=_ldap_attr(attrs, "mail") or _ldap_attr(attrs, "userPrincipalName"),
                        department=_ldap_attr(attrs, "department"),
                        dn=str(entry.get("dn") or ""),
                    )
                )
            return result
        except Exception as exc:  # ldap3 exception hierarchy varies; never convert to a successful sync.
            raise DirectorySyncUnavailable(f"LDAP/AD 同步失败: {type(exc).__name__}") from exc


def get_directory_provider() -> DirectoryProvider:
    if settings.LDAP_ENABLED and settings.LDAP_SERVER_URL and settings.LDAP_BASE_DN:
        return LdapDirectoryProvider()
    return UnconfiguredDirectoryProvider()


def directory_status() -> dict:
    configured = bool(
        settings.LDAP_ENABLED
        and settings.LDAP_SERVER_URL
        and settings.LDAP_BASE_DN
        and settings.LDAP_BIND_DN
        and settings.LDAP_BIND_PASSWORD
    )
    return {
        "provider": "ldap" if configured else "unconfigured",
        "status": "configured" if configured else "unconfigured",
        "enabled": bool(settings.LDAP_ENABLED),
        "detail": "LDAP/AD 已配置，等待同步" if configured else "LDAP/AD 未配置或未启用",
    }


class DirectorySyncService:
    """Reconcile directory identities into local users; leavers are disabled, never deleted."""

    def __init__(self, provider: Optional[DirectoryProvider] = None, *, actor: str = "system") -> None:
        self.provider = provider or get_directory_provider()
        self.actor = actor

    def sync(self, db: Optional[Session] = None, *, invalidate_sessions: bool = True) -> dict:
        entries = list(self.provider.fetch_users())  # Provider errors propagate: no false completion.
        owns = db is None
        session = db or SessionLocal()
        disabled: list[str] = []
        updated: list[str] = []
        unchanged = 0
        unmatched: list[str] = []
        invalidate_names: list[str] = []
        try:
            seen_usernames: set[str] = set()
            for entry in entries:
                username = str(entry.username or "").strip()[:64]
                if not username or username in seen_usernames:
                    continue
                seen_usernames.add(username)
                local = session.query(User).filter(User.username == username).first()
                if local is None and entry.email:
                    local = session.query(User).filter(User.email == entry.email).first()
                if local is None:
                    unmatched.append(username)
                    continue
                changed = False
                if entry.active is False and bool(local.is_active):
                    local.is_active = False
                    local.token_version = int(local.token_version or 0) + 1
                    disabled.append(local.username)
                    invalidate_names.append(local.username)
                    changed = True
                    record_audit(
                        session,
                        username=self.actor,
                        module="DIRECTORY",
                        action="DIRECTORY_USER_DISABLED",
                        target=local.username,
                        detail=(
                            "目录检测到离职/停用账号，自动禁用本地用户并递增 token_version 至 "
                            f"{local.token_version}；provider={getattr(self.provider, 'name', 'custom')} "
                            f"dn={entry.dn[:200]}"
                        ),
                        commit=False,
                    )
                elif entry.active is True and not bool(local.is_active):
                    # Rehire/reactivation requires explicit local approval; never resurrect automatically.
                    unmatched.append(f"{local.username}:inactive-local-requires-review")
                    continue
                if entry.active is True:
                    if entry.full_name and local.full_name != entry.full_name[:128]:
                        local.full_name = entry.full_name[:128]
                        changed = True
                    if entry.email and local.email != entry.email[:128]:
                        local.email = entry.email[:128]
                        changed = True
                if changed:
                    if local.username not in disabled:
                        updated.append(local.username)
                    session.add(local)
                else:
                    unchanged += 1
            if disabled or updated:
                record_audit(
                    session,
                    username=self.actor,
                    module="DIRECTORY",
                    action="DIRECTORY_SYNC_COMPLETED",
                    target=getattr(self.provider, "name", "custom"),
                    detail=(
                        f"目录同步完成：disabled={len(disabled)}, updated={len(updated)}, "
                        f"unchanged={unchanged}, unmatched={len(unmatched)}"
                    ),
                    commit=False,
                )
                session.commit()
            report = {
                "status": "completed",
                "provider": getattr(self.provider, "name", "custom"),
                "seen": len(seen_usernames),
                "disabled": len(disabled),
                "disabled_users": disabled,
                "updated": len(updated),
                "updated_users": updated,
                "unchanged": unchanged,
                "unmatched": unmatched,
                "completed_at": utc_now().isoformat() + "Z",
            }
        except Exception:
            session.rollback()
            raise
        finally:
            if owns:
                session.close()
        if invalidate_sessions:
            for username in invalidate_names:
                invalidate_user_sessions(username, "目录同步检测到账号已离职或停用")
        return report
