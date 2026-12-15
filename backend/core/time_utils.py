from datetime import datetime, timezone
from typing import Optional


def utc_now() -> datetime:
    """Return a naive UTC datetime (matching existing SQLite/PostgreSQL DateTime columns)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc_iso_z(dt: Optional[datetime]) -> Optional[str]:
    """Serialize a naive-UTC datetime as an ISO string with an explicit trailing `Z`.

    存储/传输统一为 naive UTC；API 输出补 `Z`，浏览器才能按本地时区正确展示。
    `None` 原样返回，便于可选时间字段。
    """
    if dt is None:
        return None
    return dt.isoformat() + "Z"
