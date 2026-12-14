"""Timestamp helpers. All database timestamps are stored as naive UTC datetimes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

MAC_EPOCH = datetime(2001, 1, 1)
UNIX_EPOCH = datetime(1970, 1, 1)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def from_unix(value: float | int | str | None) -> datetime | None:
    """Unix seconds or milliseconds (auto-detected) to naive UTC."""
    if value in (None, "", "NULL"):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    if v > 1e11:  # milliseconds
        v /= 1000.0
    try:
        return UNIX_EPOCH + timedelta(seconds=v)
    except OverflowError:
        return None


def from_mac_absolute(value: float | int | str | None) -> datetime | None:
    """Apple Cocoa time (seconds or nanoseconds since 2001-01-01 UTC) to naive UTC."""
    if value in (None, "", "NULL"):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v == 0:
        return None
    if abs(v) > 1e12:  # nanoseconds (iOS 11+ sms.db)
        v /= 1e9
    try:
        return MAC_EPOCH + timedelta(seconds=v)
    except OverflowError:
        return None


def display(dt: datetime | None, mode: str = "local") -> str:
    if dt is None:
        return ""
    aware = dt.replace(tzinfo=timezone.utc)
    if mode == "utc":
        return aware.strftime("%Y-%m-%d %H:%M:%S UTC")
    local = aware.astimezone()
    off = local.utcoffset()
    mins = int(off.total_seconds() // 60) if off is not None else 0
    sign = "+" if mins >= 0 else "-"
    return local.strftime("%Y-%m-%d %H:%M:%S") + f" UTC{sign}{abs(mins) // 60:02d}:{abs(mins) % 60:02d}"
