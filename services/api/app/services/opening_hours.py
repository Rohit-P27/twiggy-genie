"""Deterministic Asia/Kolkata opening-hours parsing and availability evaluation.

Separates three distinct concepts:
- `is_open`: operational availability flag stored in the dataset.
- `is_within_hours`: schedule-based opening status (`None` if malformed).
- `is_available_now`: True only when BOTH `is_open` and `is_within_hours` are True.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

IST_TIMEZONE_NAME = "Asia/Kolkata"
IST = ZoneInfo(IST_TIMEZONE_NAME)

_OPEN_HOURS_RE = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")


@dataclass(frozen=True)
class ScheduleStatus:
    """Computed availability breakdown for a single restaurant at a given instant."""

    is_open: bool
    is_within_hours: bool | None
    schedule_valid: bool
    is_overnight: bool
    is_available_now: bool
    timezone: str
    evaluated_at: datetime


def parse_open_hours(open_hours: str) -> tuple[time, time] | None:
    """Parse an `HH:MM-HH:MM` 24-hour window, returning `None` if malformed.

    Zero-length windows (`start == end`) are treated as ambiguous/malformed so
    they never silently mark a restaurant permanently open or closed.
    """
    if not isinstance(open_hours, str):
        return None
    match = _OPEN_HOURS_RE.fullmatch(open_hours.strip())
    if match is None:
        return None

    start_h, start_m, end_h, end_m = (int(group) for group in match.groups())
    if not (0 <= start_h <= 23 and 0 <= end_h <= 23):
        return None
    if not (0 <= start_m <= 59 and 0 <= end_m <= 59):
        return None

    start = time(hour=start_h, minute=start_m)
    end = time(hour=end_h, minute=end_m)
    if start == end:
        return None
    return start, end


def is_time_within_window(local_time: time, start: time, end: time) -> bool:
    """Evaluate half-open `[start, end)` semantics for normal and overnight schedules.

    - Normal (`start < end`): open iff `start <= local_time < end`.
    - Overnight (`start > end`): open iff `local_time >= start or local_time < end`.
    """
    if start < end:
        return start <= local_time < end
    return local_time >= start or local_time < end


def evaluate_availability(
    *,
    is_open: bool,
    open_hours: str,
    now: datetime,
) -> ScheduleStatus:
    """Compute operational vs. schedule-based availability in Asia/Kolkata."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Current timestamp must be timezone-aware.")

    local_now = now.astimezone(IST)
    parsed = parse_open_hours(open_hours)
    if parsed is None:
        return ScheduleStatus(
            is_open=is_open,
            is_within_hours=None,
            schedule_valid=False,
            is_overnight=False,
            is_available_now=False,
            timezone=IST_TIMEZONE_NAME,
            evaluated_at=local_now,
        )

    start, end = parsed
    local_time = local_now.timetz().replace(tzinfo=None)
    within = is_time_within_window(local_time, start, end)
    return ScheduleStatus(
        is_open=is_open,
        is_within_hours=within,
        schedule_valid=True,
        is_overnight=start > end,
        is_available_now=bool(is_open and within),
        timezone=IST_TIMEZONE_NAME,
        evaluated_at=local_now,
    )
