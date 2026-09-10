"""Rate-limit policies for the WB finance detailed endpoint.

The Basic token tier allows at most 2 requests per 24 hours with a minimum
interval of 12 hours between calls. Pagination continuations count against
the same allowance as fresh calls.

The policy is a standalone class that can be tested without a real database:
it accepts the relevant timestamps as method parameters and returns a verdict.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional


_MIN_INTERVAL = timedelta(hours=12)
_MAX_PER_24H = 2


@dataclass(frozen=True)
class RateLimitVerdict:
    """Result of a rate-limit check.

    Attributes:
        allowed: Whether the request may proceed.
        wait_until: If not allowed, the earliest UTC time the next request
            can be issued. ``None`` when ``allowed`` is True.
        reason: Human-readable explanation (for logging / debugging).
    """

    allowed: bool
    wait_until: Optional[datetime] = None
    reason: str = ""


class FinanceRateLimitBlocked(Exception):
    """Raised when the rate-limit policy blocks a finance API call.

    Attributes:
        wait_until: The earliest UTC time the caller may retry.
    """

    def __init__(self, wait_until: datetime, reason: str = "") -> None:
        self.wait_until = wait_until
        self.reason = reason
        super().__init__(
            f"Finance rate limit: blocked until {wait_until.isoformat()}. {reason}"
        )


class FinanceBasicPolicy:
    """Rate-limit policy for Basic WB tokens on the finance endpoint.

    Rules (from FR-4):
    - Minimum interval between requests: 12 hours.
    - Maximum 2 requests per rolling 24-hour window.
    - If the last response was a 429 with a ``Retry-After`` value, the
      policy extends the wait to at least that value.

    The policy is stateless: callers supply the relevant history via
    :meth:`check`.
    """

    def __init__(
        self,
        *,
        min_interval: timedelta = _MIN_INTERVAL,
        max_per_24h: int = _MAX_PER_24H,
    ) -> None:
        self.min_interval = min_interval
        self.max_per_24h = max_per_24h

    def check(
        self,
        *,
        now: datetime | None = None,
        last_success_at: datetime | None = None,
        recent_call_times: list[datetime] | None = None,
        last_retry_after_seconds: float | None = None,
        last_retry_after_at: datetime | None = None,
    ) -> RateLimitVerdict:
        """Determine whether a new request is allowed right now.

        Parameters:
            now: Current UTC time. Defaults to ``datetime.now(timezone.utc)``.
            last_success_at: Timestamp of the most recent successful call
                (status ``"ok"``). Used for the 12-hour minimum interval.
            recent_call_times: Timestamps of all calls (any status) within
                the last 24 hours. Used for the 2-per-24h cap.
            last_retry_after_seconds: The ``Retry-After`` value from the
                most recent 429 response, if any.
            last_retry_after_at: When that 429 was received. Combined with
                ``last_retry_after_seconds`` to compute the extended wait.

        Returns:
            A :class:`RateLimitVerdict` indicating whether the call is
            allowed or when the caller should retry.
        """
        if now is None:
            now = datetime.now(timezone.utc)

        # Ensure timezone-aware comparison
        now = _ensure_utc(now)

        # 1. Check retry-after extension from last 429
        if last_retry_after_seconds and last_retry_after_at:
            last_retry_after_at = _ensure_utc(last_retry_after_at)
            retry_until = last_retry_after_at + timedelta(seconds=last_retry_after_seconds)
            if recent_call_times:
                latest_call = max(_ensure_utc(value) for value in recent_call_times)
                retry_until = max(retry_until, latest_call + self.min_interval)
            if now < retry_until:
                return RateLimitVerdict(
                    allowed=False,
                    wait_until=retry_until,
                    reason=(
                        f"Retry-After from last 429: wait until "
                        f"{retry_until.isoformat()} "
                        f"({last_retry_after_seconds:.0f}s from "
                        f"{last_retry_after_at.isoformat()})"
                    ),
                )

        # Every attempt consumes the Basic-token finance quota, including a
        # 429 response. WB may advertise a much shorter Retry-After header,
        # but it must never shorten the documented 12-hour interval.
        if recent_call_times:
            latest_call = max(_ensure_utc(value) for value in recent_call_times)
            next_allowed = latest_call + self.min_interval
            if now < next_allowed:
                return RateLimitVerdict(
                    allowed=False,
                    wait_until=next_allowed,
                    reason=(
                        f"Min interval {self.min_interval} not elapsed: "
                        f"last attempt at {latest_call.isoformat()}, "
                        f"next allowed at {next_allowed.isoformat()}"
                    ),
                )

        # 2. Retain the success check for callers that only have legacy
        # successful-call history and cannot provide every attempt yet.
        if last_success_at is not None:
            last_success_at = _ensure_utc(last_success_at)
            next_allowed = last_success_at + self.min_interval
            if now < next_allowed:
                return RateLimitVerdict(
                    allowed=False,
                    wait_until=next_allowed,
                    reason=(
                        f"Min interval {self.min_interval} not elapsed: "
                        f"last success at {last_success_at.isoformat()}, "
                        f"next allowed at {next_allowed.isoformat()}"
                    ),
                )

        # 3. Check max calls per 24h window
        if recent_call_times:
            window_start = now - timedelta(hours=24)
            calls_in_window = [
                _ensure_utc(t) for t in recent_call_times if _ensure_utc(t) > window_start
            ]
            if len(calls_in_window) >= self.max_per_24h:
                # The earliest call in the window determines when a slot opens
                earliest = min(calls_in_window)
                wait_until = earliest + timedelta(hours=24)
                return RateLimitVerdict(
                    allowed=False,
                    wait_until=wait_until,
                    reason=(
                        f"Max {self.max_per_24h} calls per 24h reached "
                        f"({len(calls_in_window)} calls in window). "
                        f"Next slot opens at {wait_until.isoformat()}"
                    ),
                )

        return RateLimitVerdict(allowed=True, reason="Request allowed")


def _ensure_utc(dt: datetime) -> datetime:
    """Ensure a datetime is timezone-aware (UTC)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt
