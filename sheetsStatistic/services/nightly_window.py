"""Request deadlines for automatic nightly work; manual/onboarding work is exempt."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, time
from zoneinfo import ZoneInfo

_MSK = ZoneInfo("Europe/Moscow")
_DEADLINE: ContextVar[float | None] = ContextVar("nightly_deadline", default=None)
START_MINUTE = 30
END_MINUTE = 6 * 60


class NightlyWindowClosed(RuntimeError):
    pass


def now_msk():
    return datetime.now(_MSK)


def is_open() -> bool:
    now = now_msk()
    return START_MINUTE <= now.hour * 60 + now.minute < END_MINUTE


def deadline():
    return _DEADLINE.get()


def check(captured_deadline=None):
    limit = captured_deadline if captured_deadline is not None else deadline()
    if limit is not None and now_msk().timestamp() >= limit:
        raise NightlyWindowClosed("Automatic nightly work paused until next night")


@contextmanager
def scope(enabled=True):
    limit = None
    if enabled:
        if not is_open():
            raise NightlyWindowClosed("Outside 00:30-06:00 MSK")
        limit = datetime.combine(now_msk().date(), time(6), _MSK).timestamp()
    token = _DEADLINE.set(limit)
    try:
        yield
    finally:
        _DEADLINE.reset(token)


async def run_job(func, *args):
    try:
        with scope():
            return await func(*args)
    except NightlyWindowClosed:
        return None
