"""Bangladesh (Asia/Dhaka, UTC+6) time formatting."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    BD_TZ = ZoneInfo("Asia/Dhaka")
except ZoneInfoNotFoundError:  # pragma: no cover - Windows without tzdata
    BD_TZ = timezone(timedelta(hours=6))


def to_bd_time(value: datetime) -> datetime:
    """Convert aware or naive (assumed UTC) datetimes to Asia/Dhaka."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(BD_TZ)


def format_bd_time(value: datetime) -> str:
    return to_bd_time(value).strftime("%I:%M %p").lstrip("0")


def format_bd_datetime(value: datetime) -> str:
    return to_bd_time(value).strftime("%d %b %Y, %I:%M:%S %p") + " BD"
