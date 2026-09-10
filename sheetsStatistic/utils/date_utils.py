"""Date/time utilities."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Iterator


# WB и клиенты работают по Europe/Moscow (UTC+3, без DST). Используем
# фиксированный offset вместо ZoneInfo("Europe/Moscow") — он работает
# в любом окружении даже когда tzdata отсутствует.
MSK_TZ = timezone(timedelta(hours=3))


def utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


def msk_now() -> datetime:
    """Текущее время по Europe/Moscow (UTC+3)."""
    return datetime.now(tz=MSK_TZ)


def msk_today() -> date:
    """«Сегодня» по Москве. Используется как анкер для «вчера»."""
    return msk_now().date()


def msk_yesterday() -> date:
    """«Вчера» по Москве — стандартный date_to для отчётов (WB лагает ~1 день)."""
    return msk_today() - timedelta(days=1)


def fmt_date(d: date | datetime) -> str:
    """Format as YYYY-MM-DD (WB API date format)."""
    return d.strftime("%Y-%m-%d")


def date_range(start: date, end: date) -> Iterator[date]:
    """Yield each date from start to end inclusive."""
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def get_date_from(days_back: int) -> str:
    """Return dateFrom string = today - days_back. Использует МСК-«сегодня»."""
    return fmt_date(msk_today() - timedelta(days=days_back))
