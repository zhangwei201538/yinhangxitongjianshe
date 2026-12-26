"""Business-calendar SLA arithmetic and escalation evaluation (no wall-clock shortcuts).

All instants are exchanged with storage as naive UTC (the project convention).  Calendar
rules are interpreted in each calendar's IANA timezone and converted with ``zoneinfo``,
so weekends, holidays, overnight shifts and DST transitions never leak into elapsed
business seconds.  The functions in this module are deterministic and accept ``now``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.itsm_hub.mvp_models import ItsmBusinessCalendar, ItsmSlaPolicy, ItsmSlaTracker

_DAY_ALIASES: dict[str, int] = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
_TIME_RE = re.compile(r"^(?:([01]\d|2[0-3]):([0-5]\d)|(24):00)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class SlaValidationError(ValueError):
    """Invalid calendar, policy or evaluation input."""


class SlaStateError(RuntimeError):
    """Operation conflicts with the tracker's current state."""


@dataclass(frozen=True)
class CalendarSpec:
    timezone_name: str
    tzinfo: tzinfo
    weekly: Mapping[int, tuple[tuple[int, int], ...]]
    holidays: frozenset[date]


@dataclass(frozen=True)
class EscalationRule:
    at_percent: float
    level: int
    notify_roles: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "at_percent": self.at_percent,
            "level": self.level,
            "notify_roles": list(self.notify_roles),
        }


@dataclass(frozen=True)
class EvaluationResult:
    """Computed SLA state plus any escalation events newly reached by this evaluation."""

    elapsed_seconds: int
    response_target_seconds: int
    resolution_target_seconds: int
    response_remaining_seconds: int
    resolution_remaining_seconds: int
    response_breached: bool
    resolution_breached: bool
    consumed_percent: float
    paused: bool
    state: str
    escalation_level: int
    new_escalations: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    next_escalation: Optional[dict[str, Any]] = None
    projected_due_at: Optional[datetime] = None
    projected_response_due_at: Optional[datetime] = None
    projected_resolution_due_at: Optional[datetime] = None
    paused_business_seconds_now: int = 0

    @property
    def breached(self) -> bool:
        return self.response_breached or self.resolution_breached

    @property
    def escalated(self) -> bool:
        return self.escalation_level > 0

    @property
    def remaining_seconds(self) -> int:
        return self.resolution_remaining_seconds


def as_utc(value: datetime) -> datetime:
    """Interpret naive values as UTC and normalize aware values to UTC."""

    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def utc_naive(value: datetime) -> datetime:
    return as_utc(value).replace(tzinfo=None)


def _load_json(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise SlaValidationError("JSON 配置格式不合法") from exc
    return raw


def _parse_clock(raw: Any, *, allow_24: bool) -> int:
    if not isinstance(raw, str):
        raise SlaValidationError("营业时间必须是 HH:MM 字符串")
    value = raw.strip()
    match = _TIME_RE.match(value)
    if match is None:
        raise SlaValidationError(f"营业时间不合法: {raw!r}")
    if match.group(3):
        if not allow_24:
            raise SlaValidationError("开始时间不能是 24:00")
        return 1440
    return int(match.group(1)) * 60 + int(match.group(2))


def parse_weekly_schedule(raw: Any) -> dict[int, tuple[tuple[int, int], ...]]:
    data = _load_json(raw)
    if not isinstance(data, dict):
        raise SlaValidationError("weekly_schedule 必须是按星期分组的对象")
    parsed: dict[int, list[tuple[int, int]]] = {}
    for raw_day, raw_windows in data.items():
        if not isinstance(raw_day, str):
            raise SlaValidationError("星期键必须是英文缩写或全称")
        day = _DAY_ALIASES.get(raw_day.strip().lower())
        if day is None:
            raise SlaValidationError(f"未知星期: {raw_day!r}")
        if day in parsed:
            raise SlaValidationError(f"星期重复定义: {raw_day!r}")
        if not isinstance(raw_windows, (list, tuple)):
            raise SlaValidationError("每个星期的营业时段必须是数组")
        windows: list[tuple[int, int]] = []
        for item in raw_windows:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise SlaValidationError("营业时段必须形如 [\"09:00\", \"17:00\"]")
            start = _parse_clock(item[0], allow_24=False)
            end = _parse_clock(item[1], allow_24=True)
            if start == end:
                raise SlaValidationError("营业时段长度必须大于零")
            windows.append((start, end))
        if windows:
            parsed[day] = windows
    if not parsed:
        raise SlaValidationError("weekly_schedule 至少需要一个营业时段")
    return {day: tuple(windows) for day, windows in parsed.items()}


def parse_holidays(raw: Any) -> frozenset[date]:
    data = _load_json(raw)
    if not isinstance(data, (list, tuple, set, frozenset)):
        raise SlaValidationError("holidays 必须是 YYYY-MM-DD 数组")
    holidays: set[date] = set()
    for item in data:
        if isinstance(item, datetime):
            item = item.date()
        if isinstance(item, date):
            holidays.add(item)
            continue
        if not isinstance(item, str) or _DATE_RE.fullmatch(item.strip()) is None:
            raise SlaValidationError(f"节假日日期不合法: {item!r}")
        try:
            holidays.add(date.fromisoformat(item.strip()))
        except ValueError as exc:
            raise SlaValidationError(f"节假日日期不合法: {item!r}") from exc
    return frozenset(holidays)


def parse_timezone(raw: Any) -> tuple[str, tzinfo]:
    if not isinstance(raw, str) or not raw.strip():
        raise SlaValidationError("timezone 不能为空")
    name = raw.strip()
    if len(name) > 64 or "\x00" in name or "\r" in name or "\n" in name:
        raise SlaValidationError("timezone 不合法")
    try:
        zone: tzinfo = ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise SlaValidationError(f"未知 IANA 时区: {name}") from exc
    return name, zone


def make_calendar_spec(timezone_name: Any, weekly_schedule: Any, holidays: Any = ()) -> CalendarSpec:
    name, zone = parse_timezone(timezone_name)
    weekly = parse_weekly_schedule(weekly_schedule)
    return CalendarSpec(
        timezone_name=name,
        tzinfo=zone,
        weekly=weekly,
        holidays=parse_holidays(holidays),
    )


def calendar_spec_from_model(row: ItsmBusinessCalendar) -> CalendarSpec:
    return make_calendar_spec(row.timezone, row.weekly_schedule_json, row.holidays_json)


def parse_pause_statuses(raw: Any) -> tuple[str, ...]:
    data = _load_json(raw)
    if not isinstance(data, (list, tuple)):
        raise SlaValidationError("pause_statuses 必须是字符串数组")
    values: list[str] = []
    for item in data:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > 32:
            raise SlaValidationError("暂停条件必须是 1..32 字符的状态名")
        value = item.strip()
        if value in values:
            raise SlaValidationError(f"暂停条件重复: {value}")
        values.append(value)
    return tuple(values)


def parse_escalation_rules(raw: Any) -> tuple[EscalationRule, ...]:
    data = _load_json(raw)
    if not isinstance(data, (list, tuple)):
        raise SlaValidationError("escalation_rules 必须是数组")
    rules: list[EscalationRule] = []
    seen_levels: set[int] = set()
    for item in data:
        if not isinstance(item, dict):
            raise SlaValidationError("每条升级规则必须是对象")
        unknown = set(item) - {"at_percent", "level", "notify_roles"}
        if unknown:
            raise SlaValidationError(f"升级规则含未知字段: {', '.join(sorted(unknown))}")
        raw_percent = item.get("at_percent")
        if isinstance(raw_percent, bool) or not isinstance(raw_percent, (int, float)):
            raise SlaValidationError("升级阈值 at_percent 必须是数字")
        percent = float(raw_percent)
        if not (0 < percent <= 100):
            raise SlaValidationError("升级阈值 at_percent 必须在 (0, 100] 范围内")
        raw_level = item.get("level")
        if isinstance(raw_level, bool) or not isinstance(raw_level, int) or raw_level < 1:
            raise SlaValidationError("升级级别 level 必须是正整数")
        if raw_level in seen_levels:
            raise SlaValidationError(f"升级级别重复: {raw_level}")
        raw_roles = item.get("notify_roles", [])
        if not isinstance(raw_roles, (list, tuple)):
            raise SlaValidationError("notify_roles 必须是字符串数组")
        roles: list[str] = []
        for role in raw_roles:
            if not isinstance(role, str) or not role.strip() or len(role.strip()) > 64:
                raise SlaValidationError("notify_roles 含非法角色")
            value = role.strip()
            if value not in roles:
                roles.append(value)
        seen_levels.add(raw_level)
        rules.append(EscalationRule(at_percent=percent, level=raw_level, notify_roles=tuple(roles)))
    rules.sort(key=lambda rule: (rule.at_percent, rule.level))
    return tuple(rules)


def escalation_rules_json(rules: Sequence[EscalationRule]) -> str:
    return json.dumps([rule.as_dict() for rule in rules], ensure_ascii=False, separators=(",", ":"))


def _format_clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def normalized_weekly_schedule(raw: Any) -> dict[str, list[list[str]]]:
    weekly = parse_weekly_schedule(raw)
    return {
        _WEEKDAY_NAMES[day]: [[_format_clock(start), _format_clock(end)] for start, end in windows]
        for day, windows in sorted(weekly.items())
    }


def weekly_schedule_json(raw: Any) -> str:
    return json.dumps(normalized_weekly_schedule(raw), ensure_ascii=False, separators=(",", ":"))


def normalized_holidays(raw: Any) -> list[str]:
    return [day.isoformat() for day in sorted(parse_holidays(raw))]


def holidays_json(raw: Any) -> str:
    return json.dumps(normalized_holidays(raw), ensure_ascii=False, separators=(",", ":"))


def pause_statuses_json(statuses: Sequence[str]) -> str:
    return json.dumps(list(statuses), ensure_ascii=False, separators=(",", ":"))


def _local_to_utc(zone: tzinfo, local: datetime, *, is_end: bool) -> datetime:
    """Resolve local schedule boundaries across DST gaps/folds deterministically."""

    first = local.replace(tzinfo=zone, fold=0)
    second = local.replace(tzinfo=zone, fold=1)
    first_valid = first.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == local
    second_valid = second.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == local
    if first_valid and second_valid and first.utcoffset() != second.utcoffset():
        # Repeated wall hour in a fall-back transition: opening uses the first occurrence,
        # closing uses the second, preserving the whole scheduled wall-clock interval.
        return (second if is_end else first).astimezone(UTC)
    if first_valid:
        return first.astimezone(UTC)
    if second_valid:
        return second.astimezone(UTC)
    # Nonexistent wall time in a spring-forward gap.  Snap it to the transition instant.
    offset_before = first.utcoffset() or timedelta(0)
    offset_after = second.utcoffset() or timedelta(0)
    gap = offset_after - offset_before
    snapped = first.astimezone(UTC) - gap
    return snapped


def _windows_for_local_date(spec: CalendarSpec, day: date) -> list[tuple[datetime, datetime]]:
    if day in spec.holidays:
        return []
    day_windows = spec.weekly.get(day.weekday())
    if not day_windows:
        return []
    windows: list[tuple[datetime, datetime]] = []
    midnight = datetime.combine(day, time.min)
    for start_minute, end_minute in day_windows:
        start_local = midnight + timedelta(minutes=start_minute)
        if end_minute > start_minute:
            end_local = midnight + timedelta(minutes=end_minute)
        else:
            end_local = midnight + timedelta(days=1, minutes=end_minute)
        # A business interval may cross midnight, but never into a holiday or weekend's
        # non-business day unless that next day is itself scheduled.  Holidays are whole
        # local calendar days; trim the portion after the first holiday midnight.
        cursor_day = start_local.date()
        while cursor_day < end_local.date():
            next_day = cursor_day + timedelta(days=1)
            if next_day in spec.holidays:
                holiday_midnight = datetime.combine(next_day, time.min)
                if end_local > holiday_midnight:
                    end_local = holiday_midnight
                break
            cursor_day = next_day
        if end_local <= start_local:
            continue
        start_utc = _local_to_utc(spec.tzinfo, start_local, is_end=False)
        end_utc = _local_to_utc(spec.tzinfo, end_local, is_end=True)
        if end_utc > start_utc:
            windows.append((start_utc, end_utc))
    return windows


def _merge_windows(windows: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    if not windows:
        return []
    ordered = sorted(windows, key=lambda item: (item[0], item[1]))
    merged: list[list[datetime]] = [[ordered[0][0], ordered[0][1]]]
    for start, end in ordered[1:]:
        if start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(item[0], item[1]) for item in merged]


def _windows_in_range(
    spec: CalendarSpec, range_start: datetime, range_end: datetime
) -> list[tuple[datetime, datetime]]:
    if range_end <= range_start:
        return []
    local_start_day = range_start.astimezone(spec.tzinfo).date()
    local_end_day = range_end.astimezone(spec.tzinfo).date()
    windows: list[tuple[datetime, datetime]] = []
    day = local_start_day - timedelta(days=1)
    last_day = local_end_day + timedelta(days=1)
    while day <= last_day:
        windows.extend(_windows_for_local_date(spec, day))
        day += timedelta(days=1)
    merged = _merge_windows(windows)
    clipped: list[tuple[datetime, datetime]] = []
    for start, end in merged:
        if end <= range_start or start >= range_end:
            continue
        clipped.append((max(start, range_start), min(end, range_end)))
    return clipped


def business_seconds_between(spec: CalendarSpec, start: datetime, end: datetime) -> int:
    """Return business seconds in the half-open interval ``[start, end)``."""

    start_utc = as_utc(start)
    end_utc = as_utc(end)
    if end_utc <= start_utc:
        return 0
    total = timedelta(0)
    for window_start, window_end in _windows_in_range(spec, start_utc, end_utc):
        total += window_end - window_start
    return int(total.total_seconds())


def add_business_seconds(spec: CalendarSpec, start: datetime, seconds: int) -> datetime:
    """Advance ``start`` by ``seconds`` business seconds and return an aware UTC instant."""

    if seconds < 0:
        raise SlaValidationError("业务秒数不能为负")
    cursor = as_utc(start)
    if seconds == 0:
        return cursor
    remaining = int(seconds)
    day = cursor.astimezone(spec.tzinfo).date() - timedelta(days=1)
    examined = 0
    chunk_days = 64
    while examined < 36600:
        windows: list[tuple[datetime, datetime]] = []
        for _ in range(chunk_days):
            windows.extend(_windows_for_local_date(spec, day))
            day += timedelta(days=1)
            examined += 1
        for window_start, window_end in _merge_windows(windows):
            if window_end <= cursor:
                continue
            effective_start = max(window_start, cursor)
            available = int((window_end - effective_start).total_seconds())
            if remaining <= available:
                return effective_start + timedelta(seconds=remaining)
            remaining -= available
            cursor = window_end
    raise SlaValidationError("日历在可计算范围内没有可用营业时段")


def _next_rule(rules: Sequence[EscalationRule], current_level: int) -> Optional[dict[str, Any]]:
    for rule in rules:
        if rule.level > current_level:
            return rule.as_dict()
    return None


def evaluate_sla(
    *,
    calendar: CalendarSpec,
    response_minutes: int,
    resolution_minutes: int,
    escalation_rules: Sequence[EscalationRule],
    started_at: datetime,
    paused_at: Optional[datetime],
    paused_seconds_total: int,
    current_escalation_level: int,
    now: datetime,
    tracker_id: Optional[int] = None,
    policy_id: Optional[int] = None,
    subject_type: str = "",
    subject_id: Optional[int] = None,
    advance_escalation: bool = True,
) -> EvaluationResult:
    """Evaluate a tracker at ``now`` without mutating storage.

    Escalation thresholds are percentages of the resolution target consumed by active
    business time.  Events are produced for rules above the previously persisted level,
    so persisting the returned level makes replay idempotent.
    """

    now_utc = as_utc(now)
    started_utc = as_utc(started_at)
    if now_utc < started_utc:
        raise SlaValidationError("now 不能早于 tracker.started_at")
    if paused_seconds_total < 0:
        raise SlaValidationError("paused_seconds_total 不能为负")
    if current_escalation_level < 0:
        raise SlaValidationError("escalation_level 不能为负")
    if response_minutes <= 0 or resolution_minutes <= 0 or resolution_minutes < response_minutes:
        raise SlaValidationError("SLA 分钟阈值不合法")
    response_target = int(response_minutes) * 60
    resolution_target = int(resolution_minutes) * 60
    paused = paused_at is not None
    paused_utc: Optional[datetime] = None
    if paused_at is not None:
        paused_utc = as_utc(paused_at)
        if paused_utc < started_utc:
            raise SlaValidationError("paused_at 不能早于 started_at")
        if now_utc < paused_utc:
            raise SlaValidationError("now 不能早于 paused_at")
    effective_end = paused_utc if paused_utc is not None else now_utc
    assert effective_end is not None
    raw_business = business_seconds_between(calendar, started_utc, effective_end)
    elapsed = max(0, raw_business - int(paused_seconds_total))
    paused_now_business = (
        business_seconds_between(calendar, paused_utc, now_utc)
        if paused_utc is not None
        else 0
    )
    response_remaining = max(0, response_target - elapsed)
    resolution_remaining = max(0, resolution_target - elapsed)
    response_breached = elapsed >= response_target
    resolution_breached = elapsed >= resolution_target
    consumed_percent = round(elapsed * 100.0 / resolution_target, 4)

    new_events: list[dict[str, Any]] = []
    new_level = current_escalation_level
    if not paused and advance_escalation:
        for rule in escalation_rules:
            reached = elapsed * 100 >= rule.at_percent * resolution_target
            if reached and rule.level > new_level:
                new_level = rule.level
                new_events.append(
                    {
                        "event": "sla.escalated",
                        "policy_id": policy_id,
                        "tracker_id": tracker_id,
                        "subject_type": subject_type,
                        "subject_id": subject_id,
                        "level": rule.level,
                        "at_percent": rule.at_percent,
                        "notify_roles": list(rule.notify_roles),
                        "consumed_percent": consumed_percent,
                        "elapsed_seconds": elapsed,
                        "triggered_at": now_utc.replace(tzinfo=None).isoformat() + "Z",
                    }
                )
    state = "paused" if paused else ("breached" if response_breached or resolution_breached else "active")
    projected_response = add_business_seconds(calendar, now_utc, response_remaining)
    projected_resolution = add_business_seconds(calendar, now_utc, resolution_remaining)
    return EvaluationResult(
        elapsed_seconds=elapsed,
        response_target_seconds=response_target,
        resolution_target_seconds=resolution_target,
        response_remaining_seconds=response_remaining,
        resolution_remaining_seconds=resolution_remaining,
        response_breached=response_breached,
        resolution_breached=resolution_breached,
        consumed_percent=consumed_percent,
        paused=paused,
        state=state,
        escalation_level=new_level,
        new_escalations=tuple(new_events),
        next_escalation=_next_rule(escalation_rules, new_level),
        projected_due_at=projected_resolution,
        projected_response_due_at=projected_response,
        projected_resolution_due_at=projected_resolution,
        paused_business_seconds_now=paused_now_business,
    )


def evaluate_tracker(
    tracker: ItsmSlaTracker,
    policy: ItsmSlaPolicy,
    calendar: ItsmBusinessCalendar,
    now: datetime,
    *,
    advance_escalation: bool = True,
) -> EvaluationResult:
    spec = calendar_spec_from_model(calendar)
    rules = parse_escalation_rules(policy.escalation_rules_json)
    return evaluate_sla(
        calendar=spec,
        response_minutes=policy.response_minutes,
        resolution_minutes=policy.resolution_minutes,
        escalation_rules=rules,
        started_at=tracker.started_at,
        paused_at=tracker.paused_at,
        paused_seconds_total=tracker.paused_seconds_total,
        current_escalation_level=tracker.escalation_level,
        now=now,
        tracker_id=tracker.id,
        policy_id=policy.id,
        subject_type=tracker.subject_type,
        subject_id=tracker.subject_id,
        advance_escalation=advance_escalation,
    )


def persisted_escalation_level(tracker: ItsmSlaTracker) -> int:
    return int(tracker.escalation_level or 0)


def naive_utc_from_iso(value: str) -> datetime:
    """Parse an API timestamp, treating a missing offset as UTC."""

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SlaValidationError("时间格式不合法") from exc
    return utc_naive(parsed)


__all__ = [
    "CalendarSpec",
    "EscalationRule",
    "EvaluationResult",
    "SlaStateError",
    "SlaValidationError",
    "add_business_seconds",
    "as_utc",
    "business_seconds_between",
    "calendar_spec_from_model",
    "escalation_rules_json",
    "evaluate_sla",
    "evaluate_tracker",
    "make_calendar_spec",
    "naive_utc_from_iso",
    "parse_escalation_rules",
    "parse_holidays",
    "parse_pause_statuses",
    "parse_timezone",
    "parse_weekly_schedule",
    "normalized_holidays",
    "normalized_weekly_schedule",
    "holidays_json",
    "pause_statuses_json",
    "persisted_escalation_level",
    "utc_naive",
    "weekly_schedule_json",
]
