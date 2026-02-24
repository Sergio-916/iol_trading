"""Trading session schedule helpers (Argentina market time)."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

ARGENTINA_TZ = ZoneInfo("America/Argentina/Buenos_Aires")
TRADING_OPEN_TIME = time(10, 30)
TRADING_CLOSE_TIME = time(17, 0)


def argentina_now(now_utc: datetime | None = None) -> datetime:
    """Return aware datetime in Argentina timezone."""
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    elif now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)
    return now_utc.astimezone(ARGENTINA_TZ)


def is_trading_session_open(now_utc: datetime | None = None) -> bool:
    """
    True when local Argentina time is a business day and within [10:30, 17:00).
    """
    local_now = argentina_now(now_utc)
    if local_now.weekday() >= 5:
        return False
    local_time = local_now.time()
    return TRADING_OPEN_TIME <= local_time < TRADING_CLOSE_TIME


def next_trading_open_utc(now_utc: datetime | None = None) -> datetime:
    """Compute next session open instant in UTC."""
    local_now = argentina_now(now_utc)
    for offset in range(0, 8):
        day = local_now.date() + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        day_open_local = datetime.combine(day, TRADING_OPEN_TIME, tzinfo=ARGENTINA_TZ)
        day_close_local = datetime.combine(day, TRADING_CLOSE_TIME, tzinfo=ARGENTINA_TZ)
        if offset == 0:
            if local_now < day_open_local:
                return day_open_local.astimezone(timezone.utc)
            if local_now >= day_close_local:
                continue
            return local_now.astimezone(timezone.utc)
        return day_open_local.astimezone(timezone.utc)
    # Defensive fallback (should not happen).
    fallback = local_now + timedelta(days=1)
    return datetime.combine(fallback.date(), TRADING_OPEN_TIME, tzinfo=ARGENTINA_TZ).astimezone(timezone.utc)

