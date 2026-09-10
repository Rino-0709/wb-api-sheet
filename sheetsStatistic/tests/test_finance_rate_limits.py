"""Unit tests for the finance rate-limit policy.

Tests cover:
- FinanceBasicPolicy.check() with various combinations of history
- FinanceRateLimitBlocked exception
- Integration with FinanceDetailedService (policy blocks before HTTP call)
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
import base64
import json

import pytest

# ─── Mock heavy dependencies before importing ─────────────────────────────────
_mock_settings = MagicMock()
_mock_settings.fernet_key = MagicMock()
_mock_settings.fernet_key.get_secret_value = MagicMock(return_value="dGVzdGtleXRlc3RrZXl0ZXN0a2V5dGVzdGtleXQ=")
_mock_settings.wb_statistics_base_url = "https://statistics-api.wildberries.ru"

_config_mod = MagicMock()
_config_mod.settings = _mock_settings
sys.modules.setdefault("config", _config_mod)

_mock_encryption = MagicMock()
_mock_encryption.encrypt_key = MagicMock(return_value="encrypted")
_mock_encryption.decrypt_key = MagicMock(return_value="decrypted")
sys.modules.setdefault("utils.encryption", _mock_encryption)

_mock_utils = MagicMock()
_mock_utils.encrypt_key = _mock_encryption.encrypt_key
_mock_utils.decrypt_key = _mock_encryption.decrypt_key
_mock_utils.date_range = MagicMock(return_value=[])
_mock_utils.fmt_date = MagicMock(side_effect=lambda d: d.isoformat() if hasattr(d, "isoformat") else str(d))
_mock_utils.utc_now = MagicMock()
sys.modules.setdefault("utils", _mock_utils)

_mock_date_utils = MagicMock()
_mock_date_utils.fmt_date = _mock_utils.fmt_date
_mock_date_utils.date_range = _mock_utils.date_range
_mock_date_utils.utc_now = _mock_utils.utc_now
sys.modules.setdefault("utils.date_utils", _mock_date_utils)

from services.wildberries.rate_limits import (  # noqa: E402
    FinanceBasicPolicy,
    FinanceRateLimitBlocked,
    RateLimitVerdict,
)


def _personal_token() -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"acc": 0}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return "header." + payload + ".signature"
from services.wildberries.finance import FinanceDetailedService  # noqa: E402


# ─── Helper ───────────────────────────────────────────────────────────────────

def _utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


# ─── Tests for FinanceBasicPolicy.check ───────────────────────────────────────


class TestFinanceBasicPolicyAllowed:
    """Cases where the policy allows the request."""

    def test_no_history_allows(self):
        """First ever call: no history → allowed."""
        policy = FinanceBasicPolicy()
        verdict = policy.check(now=_utc(2026, 5, 12, 10))
        assert verdict.allowed is True
        assert verdict.wait_until is None

    def test_last_success_more_than_12h_ago(self):
        """Last success was 13 hours ago → allowed."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 23, 0)
        last_success = _utc(2026, 5, 12, 10, 0)  # 13h ago
        verdict = policy.check(now=now, last_success_at=last_success)
        assert verdict.allowed is True

    def test_one_call_in_24h_window(self):
        """Only 1 call in the last 24h (max is 2) → allowed."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 23, 0)
        recent = [_utc(2026, 5, 12, 10, 0)]
        verdict = policy.check(
            now=now,
            last_success_at=_utc(2026, 5, 12, 10, 0),
            recent_call_times=recent,
        )
        assert verdict.allowed is True

    def test_retry_after_expired(self):
        """Retry-after period has passed → allowed."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 13, 10, 0)
        # 429 was 24h ago with retry_after=43200s (12h)
        verdict = policy.check(
            now=now,
            last_retry_after_seconds=43200.0,
            last_retry_after_at=_utc(2026, 5, 12, 10, 0),
        )
        assert verdict.allowed is True


class TestFinanceBasicPolicyBlocked:
    """Cases where the policy blocks the request."""

    def test_min_interval_not_elapsed(self):
        """Last success was 6 hours ago (< 12h) → blocked."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 16, 0)
        last_success = _utc(2026, 5, 12, 10, 0)  # 6h ago
        verdict = policy.check(now=now, last_success_at=last_success)

        assert verdict.allowed is False
        expected_wait = last_success + timedelta(hours=12)
        assert verdict.wait_until == expected_wait
        assert "Min interval" in verdict.reason

    def test_max_per_24h_reached(self):
        """2 calls in the last 24h → blocked."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 23, 0)
        recent = [
            _utc(2026, 5, 12, 1, 0),
            _utc(2026, 5, 12, 13, 0),
        ]
        verdict = policy.check(
            now=now,
            last_success_at=_utc(2026, 5, 12, 13, 0),  # 10h ago but 12h check passes? No, 23-13=10 < 12
            recent_call_times=recent,
        )

        # Should be blocked by min_interval (10h < 12h)
        assert verdict.allowed is False

    def test_max_per_24h_blocks_even_if_interval_ok(self):
        """2 calls in 24h, but last was >12h ago → blocked by quota."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 13, 1, 0)  # 1 AM next day
        recent = [
            _utc(2026, 5, 12, 2, 0),   # 23h ago
            _utc(2026, 5, 12, 12, 0),   # 13h ago
        ]
        verdict = policy.check(
            now=now,
            last_success_at=_utc(2026, 5, 12, 12, 0),  # 13h ago → interval OK
            recent_call_times=recent,
        )

        assert verdict.allowed is False
        assert verdict.wait_until is not None
        assert "Max 2 calls per 24h" in verdict.reason

    def test_retry_after_still_active(self):
        """429 retry-after hasn't expired → blocked."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 16, 0)
        # 429 received at 15:00 with retry_after=7200s (2h) → wait until 17:00
        verdict = policy.check(
            now=now,
            last_retry_after_seconds=7200.0,
            last_retry_after_at=_utc(2026, 5, 12, 15, 0),
        )

        assert verdict.allowed is False
        expected_wait = _utc(2026, 5, 12, 17, 0)
        assert verdict.wait_until == expected_wait
        assert "Retry-After" in verdict.reason

    def test_short_retry_after_does_not_shorten_basic_interval(self):
        policy = FinanceBasicPolicy()
        attempted_at = _utc(2026, 5, 12, 15, 0)
        verdict = policy.check(
            now=_utc(2026, 5, 12, 15, 30),
            recent_call_times=[attempted_at],
            last_retry_after_seconds=60.0,
            last_retry_after_at=attempted_at,
        )

        assert verdict.allowed is False
        assert verdict.wait_until == attempted_at + timedelta(hours=12)

    def test_retry_after_takes_priority_over_interval(self):
        """Retry-after is checked first, even if interval would also block."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 11, 0)
        # Both would block, but retry-after is checked first
        verdict = policy.check(
            now=now,
            last_success_at=_utc(2026, 5, 12, 10, 0),  # 1h ago → interval blocks
            last_retry_after_seconds=43200.0,  # 12h
            last_retry_after_at=_utc(2026, 5, 12, 10, 30),  # 30min ago → retry blocks until 22:30
        )

        assert verdict.allowed is False
        # Retry-after wait is longer, so it should be the one reported
        expected_wait = _utc(2026, 5, 12, 10, 30) + timedelta(seconds=43200)
        assert verdict.wait_until == expected_wait
        assert "Retry-After" in verdict.reason


class TestFinanceBasicPolicyEdgeCases:
    """Edge cases and boundary conditions."""

    def test_exactly_12h_elapsed_allows(self):
        """Exactly 12h since last success → allowed."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 22, 0)
        last_success = _utc(2026, 5, 12, 10, 0)  # exactly 12h ago
        verdict = policy.check(now=now, last_success_at=last_success)
        assert verdict.allowed is True

    def test_just_under_12h_blocks(self):
        """11h59m since last success → blocked."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 21, 59)
        last_success = _utc(2026, 5, 12, 10, 0)  # 11h59m ago
        verdict = policy.check(now=now, last_success_at=last_success)
        assert verdict.allowed is False

    def test_old_calls_outside_24h_window_ignored(self):
        """Calls older than 24h don't count toward the quota."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 13, 12, 0)
        recent = [
            _utc(2026, 5, 12, 11, 0),  # 25h ago → outside window
            _utc(2026, 5, 12, 11, 30),  # 24.5h ago → outside window
        ]
        verdict = policy.check(
            now=now,
            last_success_at=_utc(2026, 5, 12, 23, 0),  # 13h ago → interval OK
            recent_call_times=recent,
        )
        assert verdict.allowed is True

    def test_naive_datetime_treated_as_utc(self):
        """Naive datetimes are treated as UTC."""
        policy = FinanceBasicPolicy()
        now = datetime(2026, 5, 12, 16, 0)  # naive
        last_success = datetime(2026, 5, 12, 10, 0)  # naive, 6h ago
        verdict = policy.check(now=now, last_success_at=last_success)
        assert verdict.allowed is False

    def test_custom_policy_parameters(self):
        """Custom min_interval and max_per_24h are respected."""
        policy = FinanceBasicPolicy(
            min_interval=timedelta(hours=1),
            max_per_24h=5,
        )
        now = _utc(2026, 5, 12, 11, 30)
        last_success = _utc(2026, 5, 12, 10, 0)  # 1.5h ago → OK with 1h interval
        recent = [_utc(2026, 5, 12, i, 0) for i in range(6, 11)]  # 5 calls
        verdict = policy.check(
            now=now,
            last_success_at=last_success,
            recent_call_times=recent,
        )
        # 5 calls in window with max_per_24h=5 → blocked
        assert verdict.allowed is False

    def test_empty_recent_calls_list(self):
        """Empty recent_call_times list doesn't block."""
        policy = FinanceBasicPolicy()
        now = _utc(2026, 5, 12, 23, 0)
        verdict = policy.check(
            now=now,
            last_success_at=_utc(2026, 5, 12, 10, 0),  # 13h ago → OK
            recent_call_times=[],
        )
        assert verdict.allowed is True


# ─── Tests for FinanceRateLimitBlocked exception ──────────────────────────────


class TestFinanceRateLimitBlocked:
    """Test the custom exception."""

    def test_exception_attributes(self):
        wait = _utc(2026, 5, 12, 22, 0)
        exc = FinanceRateLimitBlocked(wait_until=wait, reason="test reason")
        assert exc.wait_until == wait
        assert exc.reason == "test reason"
        assert "2026-05-12" in str(exc)
        assert "test reason" in str(exc)

    def test_exception_is_catchable(self):
        with pytest.raises(FinanceRateLimitBlocked) as exc_info:
            raise FinanceRateLimitBlocked(
                wait_until=_utc(2026, 5, 12, 22, 0),
                reason="blocked",
            )
        assert exc_info.value.wait_until == _utc(2026, 5, 12, 22, 0)


# ─── Tests for adapter integration (policy blocks fetch) ─────────────────────


class TestAdapterRatePolicyIntegration:
    """Test that FinanceDetailedService respects the rate policy."""

    @pytest.mark.asyncio
    async def test_fetch_raises_when_policy_blocks(self):
        """When the policy says 'wait', fetch raises FinanceRateLimitBlocked."""
        from datetime import date as date_type

        policy = FinanceBasicPolicy()
        service = FinanceDetailedService(
            _personal_token(),
            rate_policy=policy,
            max_retry_wait_seconds=60.0,
        )

        # Last success was 2 hours ago → policy will block (< 12h)
        now = _utc(2026, 5, 12, 12, 0)
        last_success = _utc(2026, 5, 12, 10, 0)

        with patch(
            "services.wildberries.rate_limits.datetime"
        ) as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)

            with pytest.raises(FinanceRateLimitBlocked) as exc_info:
                await service.fetch(
                    date_from=date_type(2026, 5, 1),
                    date_to=date_type(2026, 5, 5),
                    rate_limit_last_success_at=last_success,
                )

        assert exc_info.value.wait_until == last_success + timedelta(hours=12)

    @pytest.mark.asyncio
    async def test_fetch_proceeds_when_policy_allows(self):
        """When the policy allows, fetch proceeds normally."""
        from datetime import date as date_type

        policy = FinanceBasicPolicy()
        service = FinanceDetailedService(
            _personal_token(),
            rate_policy=policy,
            max_retry_wait_seconds=60.0,
        )

        # Last success was 13 hours ago → policy allows
        last_success = _utc(2026, 5, 12, 0, 0)

        mock_post = AsyncMock(side_effect=[[{"rrdId": 100, "nmId": 1}], []])

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date_type(2026, 5, 12),
                date_to=date_type(2026, 5, 12),
                rate_limit_last_success_at=last_success,
            )

        assert result.completed is True
        assert len(result.rows) == 1

    @pytest.mark.asyncio
    async def test_fetch_without_policy_skips_check(self):
        """When no rate_policy is set, fetch proceeds without checking."""
        from datetime import date as date_type

        service = FinanceDetailedService(
            _personal_token(),
            max_retry_wait_seconds=60.0,
        )

        mock_post = AsyncMock(side_effect=[[{"rrdId": 100, "nmId": 1}], []])

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date_type(2026, 5, 12),
                date_to=date_type(2026, 5, 12),
            )

        assert result.completed is True

    @pytest.mark.asyncio
    async def test_fetch_blocked_by_retry_after(self):
        """Policy blocks due to active retry-after from a 429."""
        from datetime import date as date_type

        policy = FinanceBasicPolicy()
        service = FinanceDetailedService(
            "fake-api-key",
            rate_policy=policy,
            max_retry_wait_seconds=60.0,
        )

        # 429 received 30 minutes ago with retry_after=43200s (12h)
        now = _utc(2026, 5, 12, 10, 30)
        retry_at = _utc(2026, 5, 12, 10, 0)

        with patch(
            "services.wildberries.rate_limits.datetime"
        ) as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)

            with pytest.raises(FinanceRateLimitBlocked) as exc_info:
                await service.fetch(
                    date_from=date_type(2026, 5, 12),
                    date_to=date_type(2026, 5, 12),
                    rate_limit_last_retry_after_seconds=43200.0,
                    rate_limit_last_retry_after_at=retry_at,
                )

        expected_wait = retry_at + timedelta(seconds=43200)
        assert exc_info.value.wait_until == expected_wait

    @pytest.mark.asyncio
    async def test_fetch_blocked_by_24h_quota(self):
        """Policy blocks due to 2 calls already made in 24h window."""
        from datetime import date as date_type

        policy = FinanceBasicPolicy()
        service = FinanceDetailedService(
            "fake-api-key",
            rate_policy=policy,
            max_retry_wait_seconds=60.0,
        )

        now = _utc(2026, 5, 13, 1, 0)
        recent = [
            _utc(2026, 5, 12, 2, 0),   # 23h ago
            _utc(2026, 5, 12, 14, 0),   # 11h ago
        ]

        with patch(
            "services.wildberries.rate_limits.datetime"
        ) as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)

            with pytest.raises(FinanceRateLimitBlocked):
                await service.fetch(
                    date_from=date_type(2026, 5, 13),
                    date_to=date_type(2026, 5, 13),
                    rate_limit_last_success_at=_utc(2026, 5, 12, 14, 0),
                    rate_limit_recent_calls=recent,
                )
