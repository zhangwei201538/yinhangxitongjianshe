"""Shared normalization and matching primitives for local AIOps analysis."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any, Optional


def _naive_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _loads_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _normalize(value: Any) -> str:
    return str(value or "").strip().lower()


def _clean_aliases(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        text = str(raw or "").strip()
        key = text.lower()
        if not text or len(text) < 2 or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _contains_alias(text: str, alias: str) -> bool:
    haystack = text.lower()
    needle = alias.strip().lower()
    if len(needle) < 2:
        return False
    if re.fullmatch(r"[a-z0-9._/-]+", needle):
        pattern = r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
        return re.search(pattern, haystack) is not None
    return needle in haystack


def _matched_aliases(text: str, aliases: Sequence[str]) -> list[str]:
    if not text:
        return []
    return [alias for alias in aliases if _contains_alias(text, alias)]


def _matched_application_aliases(
    application_id: Any,
    application_text: Any,
    selected_app_ids: set[int],
    aliases: Sequence[str],
) -> list[str]:
    matched: list[str] = []
    if application_id is not None and int(application_id) in selected_app_ids:
        matched.append(f"application_id:{application_id}")
    matched.extend(
        f"application:{alias}" for alias in _matched_aliases(application_text or "", aliases)
    )
    return matched
