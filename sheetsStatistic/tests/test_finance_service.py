"""Unit tests for FinanceDetailedService.

Uses the recorded fixture at tests/fixtures/finance_detailed_sample.json
to verify pagination, window splitting, and structured logging without
making real HTTP calls.
"""

from __future__ import annotations

import json
import sys
import base64
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ─── Mock heavy dependencies before importing the service ─────────────────────
# The project's import chain (services.wildberries.__init__ → funnel → utils →
# encryption → config.settings.fernet_key) requires a real .env. We short-circuit
# that by pre-populating sys.modules with lightweight mocks.

_mock_settings = MagicMock()
_mock_settings.fernet_key = MagicMock()
_mock_settings.fernet_key.get_secret_value = MagicMock(return_value="dGVzdGtleXRlc3RrZXl0ZXN0a2V5dGVzdGtleXQ=")
_mock_settings.wb_statistics_base_url = "https://statistics-api.wildberries.ru"

_config_mod = MagicMock()
_config_mod.settings = _mock_settings
sys.modules.setdefault("config", _config_mod)

# Mock the encryption module to avoid Fernet initialization
_mock_encryption = MagicMock()
_mock_encryption.encrypt_key = MagicMock(return_value="encrypted")
_mock_encryption.decrypt_key = MagicMock(return_value="decrypted")
sys.modules.setdefault("utils.encryption", _mock_encryption)

# Mock the utils module
_mock_utils = MagicMock()
_mock_utils.encrypt_key = _mock_encryption.encrypt_key
_mock_utils.decrypt_key = _mock_encryption.decrypt_key
_mock_utils.date_range = MagicMock(return_value=[])
_mock_utils.fmt_date = MagicMock(side_effect=lambda d: d.isoformat() if hasattr(d, "isoformat") else str(d))
_mock_utils.utc_now = MagicMock()
sys.modules.setdefault("utils", _mock_utils)

# Mock utils.date_utils
_mock_date_utils = MagicMock()
_mock_date_utils.fmt_date = _mock_utils.fmt_date
_mock_date_utils.date_range = _mock_utils.date_range
_mock_date_utils.utc_now = _mock_utils.utc_now
sys.modules.setdefault("utils.date_utils", _mock_date_utils)

from services.wildberries.finance import (  # noqa: E402
    FinanceDetailedService,
    FinanceFetchResult,
    _iter_windows,
    _iso_date,
)
from services.wildberries.client import WBRetryLaterError  # noqa: E402


FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _token_with_account_type(account_type: int) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"acc": account_type}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return "header." + payload + ".signature"


_PERSONAL_API_KEY = _token_with_account_type(3)
_BASIC_API_KEY = _token_with_account_type(1)


def _load_fixture() -> list[dict]:
    with open(FIXTURES_DIR / "finance_detailed_sample.json", encoding="utf-8") as f:
        return json.load(f)


# ─── Tests for _iter_windows ─────────────────────────────────────────────────


class TestIterWindows:
    """Test the date window splitting logic."""

    def test_single_day(self):
        windows = _iter_windows(date(2026, 5, 1), date(2026, 5, 1))
        assert windows == [(date(2026, 5, 1), date(2026, 5, 1))]

    def test_within_31_days(self):
        windows = _iter_windows(date(2026, 5, 1), date(2026, 5, 31))
        assert windows == [(date(2026, 5, 1), date(2026, 5, 31))]

    def test_exactly_31_days(self):
        windows = _iter_windows(date(2026, 5, 1), date(2026, 5, 31))
        assert len(windows) == 1
        assert windows[0] == (date(2026, 5, 1), date(2026, 5, 31))

    def test_splits_45_days_into_two_windows(self):
        # 45 days: Apr 1 to May 15
        windows = _iter_windows(date(2026, 4, 1), date(2026, 5, 15))
        assert len(windows) == 2
        # First window: Apr 1 to May 1 (31 days)
        assert windows[0] == (date(2026, 4, 1), date(2026, 5, 1))
        # Second window: May 2 to May 15
        assert windows[1] == (date(2026, 5, 2), date(2026, 5, 15))

    def test_splits_90_days_into_three_windows(self):
        windows = _iter_windows(date(2026, 1, 1), date(2026, 3, 31))
        assert len(windows) == 3

    def test_invalid_range_raises(self):
        with pytest.raises(ValueError, match="must not be after"):
            _iter_windows(date(2026, 5, 10), date(2026, 5, 1))


# ─── Tests for _iso_date ─────────────────────────────────────────────────────


class TestIsoDate:
    def test_date_object(self):
        assert _iso_date(date(2026, 5, 1)) == "2026-05-01"

    def test_datetime_object(self):
        from datetime import datetime

        assert _iso_date(datetime(2026, 5, 1, 12, 30, 0)) == "2026-05-01"


# ─── Tests for FinanceDetailedService.fetch ──────────────────────────────────


class TestFinanceDetailedServiceFetch:
    """Test the fetch method with mocked HTTP responses."""

    @pytest.fixture
    def sample_rows(self) -> list[dict]:
        return _load_fixture()

    @pytest.mark.asyncio
    async def test_fetch_single_window_single_page(self, sample_rows):
        """Single window, single page: returns all rows and completes."""
        service = FinanceDetailedService(_PERSONAL_API_KEY, max_retry_wait_seconds=60.0)

        # Mock WBClient to return the fixture on first call, then empty on second
        mock_post = AsyncMock(side_effect=[sample_rows, []])

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        assert isinstance(result, FinanceFetchResult)
        assert result.completed is True
        assert result.rows == sample_rows
        assert result.pages == 2  # one page with data + one empty page
        assert result.last_rrd_id == 1005  # last rrdId from fixture

    @pytest.mark.asyncio
    async def test_fetch_multi_page_pagination(self, sample_rows):
        """Pagination: multiple pages until empty response."""
        # Split fixture into two pages
        page1 = sample_rows[:3]
        page2 = sample_rows[3:]

        service = FinanceDetailedService(_PERSONAL_API_KEY, max_retry_wait_seconds=60.0)

        mock_post = AsyncMock(side_effect=[page1, page2, []])

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        assert result.completed is True
        assert len(result.rows) == 5
        assert result.pages == 3  # 2 data pages + 1 empty
        assert result.last_rrd_id == 1005

    @pytest.mark.asyncio
    async def test_fetch_45_day_window_splits_into_two_requests(self, sample_rows):
        """A 45-day window is split into two ≤31-day chunks."""
        service = FinanceDetailedService(_PERSONAL_API_KEY, max_retry_wait_seconds=60.0)

        # Each window gets one page of data then empty
        mock_post = AsyncMock(side_effect=[
            sample_rows[:2], [],  # first window
            sample_rows[2:4], [],  # second window
        ])

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date(2026, 4, 1),
                date_to=date(2026, 5, 15),
            )

        assert result.completed is True
        assert len(result.rows) == 4
        # Two windows, each with 2 pages (data + empty)
        assert result.pages == 4

    @pytest.mark.asyncio
    async def test_fetch_stops_on_retry_later_first_page(self, sample_rows):
        """When WBRetryLaterError is raised on the first page, fetch stops with no rows."""
        service = FinanceDetailedService(_PERSONAL_API_KEY, max_retry_wait_seconds=10.0)

        retry_error = WBRetryLaterError(
            method="POST",
            path="/api/finance/v1/sales-reports/detailed",
            status=429,
            retry_after_seconds=43200.0,
            url="https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed",
        )

        # Retry error on the very first request
        mock_post = AsyncMock(side_effect=retry_error)

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        assert result.completed is False
        assert "retry-after:43200s" in result.stopped_reason
        assert len(result.rows) == 0
        assert result.last_rrd_id == 0

    @pytest.mark.asyncio
    async def test_fetch_stops_on_retry_later_second_window(self, sample_rows):
        """When WBRetryLaterError is raised on the second window, first window rows are kept."""
        service = FinanceDetailedService(_PERSONAL_API_KEY, max_retry_wait_seconds=10.0)

        retry_error = WBRetryLaterError(
            method="POST",
            path="/api/finance/v1/sales-reports/detailed",
            status=429,
            retry_after_seconds=43200.0,
            url="https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed",
        )

        # First window succeeds (data + empty), second window hits retry
        mock_post = AsyncMock(side_effect=[sample_rows[:2], [], retry_error])

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date(2026, 4, 1),
                date_to=date(2026, 5, 15),
            )

        assert result.completed is False
        assert "retry-after:43200s" in result.stopped_reason
        # First window's rows are preserved
        assert len(result.rows) == 2
        assert result.last_rrd_id == 1002

    @pytest.mark.asyncio
    async def test_fetch_keeps_first_page_when_second_page_is_rate_limited(self, sample_rows):
        service = FinanceDetailedService(_PERSONAL_API_KEY, max_retry_wait_seconds=0)
        retry_error = WBRetryLaterError(
            method="POST",
            path="/api/finance/v1/sales-reports/detailed",
            status=429,
            retry_after_seconds=60.0,
            url="https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed",
        )
        first_page = sample_rows[:3]
        mock_post = AsyncMock(side_effect=[first_page, retry_error])

        with patch("services.wildberries.finance.WBClient") as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        assert result.completed is False
        assert result.rows == first_page
        assert result.pages == 1
        assert result.last_rrd_id == int(first_page[-1]["rrdId"])
        assert result.stopped_reason == "retry-after:60s"

    @pytest.mark.asyncio
    async def test_basic_token_returns_one_page_and_defers_pagination(self, sample_rows):
        service = FinanceDetailedService(_BASIC_API_KEY, max_retry_wait_seconds=60.0)
        first_page = sample_rows[:3]
        mock_post = AsyncMock(return_value=first_page)

        with patch("services.wildberries.finance.WBClient") as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        assert result.completed is False
        assert result.rows == first_page
        assert result.pages == 1
        assert result.last_rrd_id == int(first_page[-1]["rrdId"])
        assert result.stopped_reason == "basic-pagination"
        assert mock_post.await_count == 1
        assert MockClient.call_args.kwargs["max_retry_wait_seconds"] == 0

    @pytest.mark.asyncio
    async def test_forced_single_page_mode_overrides_token_payload(self, sample_rows):
        service = FinanceDetailedService(
            _PERSONAL_API_KEY,
            max_retry_wait_seconds=60.0,
            single_page_mode=True,
        )
        first_page = sample_rows[:2]
        mock_post = AsyncMock(return_value=first_page)

        with patch("services.wildberries.finance.WBClient") as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            result = await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        assert result.completed is False
        assert result.rows == first_page
        assert result.stopped_reason == "basic-pagination"
        assert mock_post.await_count == 1
        assert MockClient.call_args.kwargs["max_retry_wait_seconds"] == 60.0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("api_key", [_PERSONAL_API_KEY, _BASIC_API_KEY])
    async def test_fetch_stops_on_cursor_stall(self, api_key):
        """A stalled page must not be accepted as a completed report."""
        service = FinanceDetailedService(api_key, max_retry_wait_seconds=60.0)

        # Return rows where rrdId doesn't advance
        stalled_rows = [{"rrdId": 100, "nmId": 1, "sellerOperName": "Продажа"}]

        mock_post = AsyncMock(side_effect=[stalled_rows])

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            with pytest.raises(RuntimeError, match="cursor did not advance"):
                await service.fetch(
                    date_from=date(2026, 5, 1),
                    date_to=date(2026, 5, 5),
                    start_rrd_id=100,
                )

    @pytest.mark.asyncio
    async def test_fetch_invalid_period_raises(self):
        """Invalid period value raises ValueError."""
        service = FinanceDetailedService(_PERSONAL_API_KEY)
        with pytest.raises(ValueError, match="period must be"):
            await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
                period="monthly",
            )

    @pytest.mark.asyncio
    async def test_fetch_uses_correct_payload(self, sample_rows):
        """Verify the POST payload contains the expected fields."""
        service = FinanceDetailedService(
            _PERSONAL_API_KEY, page_limit=50000, max_retry_wait_seconds=60.0
        )

        mock_post = AsyncMock(side_effect=[sample_rows, []])

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        # Check the first call's payload
        first_call_args = mock_post.call_args_list[0]
        payload = first_call_args.kwargs.get("json") or first_call_args[1].get("json")
        assert payload["dateFrom"] == "2026-05-01"
        assert payload["dateTo"] == "2026-05-05"
        assert payload["limit"] == 50000
        assert payload["rrdId"] == 0
        assert payload["period"] == "daily"
        assert "fields" in payload
        assert "rrdId" in payload["fields"]
        assert "nmId" in payload["fields"]
        assert "cashbackCommissionChange" in payload["fields"]


# ─── Tests for structured logging ────────────────────────────────────────────


class TestFinanceDetailedServiceLogging:
    """Verify that structured log entries are emitted."""

    @pytest.mark.asyncio
    async def test_logs_fetch_attempt_and_result(self):
        """Structured logs are emitted for each request attempt and result."""
        service = FinanceDetailedService(_PERSONAL_API_KEY, max_retry_wait_seconds=60.0)
        sample = _load_fixture()

        mock_post = AsyncMock(side_effect=[sample, []])

        log_messages = []

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient, patch(
            "services.wildberries.finance.logger"
        ) as mock_logger:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            # Capture log calls
            mock_logger.info = MagicMock(
                side_effect=lambda msg, **kwargs: log_messages.append(("info", msg, kwargs))
            )
            mock_logger.warning = MagicMock(
                side_effect=lambda msg, **kwargs: log_messages.append(("warning", msg, kwargs))
            )
            mock_logger.debug = MagicMock(
                side_effect=lambda msg, **kwargs: log_messages.append(("debug", msg, kwargs))
            )

            await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        # Should have logged attempt and result entries
        info_messages = [m for m in log_messages if m[0] == "info"]
        assert len(info_messages) >= 3  # overall start, attempt+result for pages, complete

        # Check that structured extra data is present in attempt logs
        attempt_logs = [m for m in log_messages if m[1] == "finance_fetch_attempt"]
        assert len(attempt_logs) >= 1
        first_attempt = attempt_logs[0]
        extra = first_attempt[2].get("extra", {})
        assert extra["status"] == "started"
        assert extra["request_kind"] == "initial"

    @pytest.mark.asyncio
    async def test_logs_retry_after_on_rate_limit(self):
        """Structured log records retry-after when WBRetryLaterError is raised."""
        service = FinanceDetailedService(_PERSONAL_API_KEY, max_retry_wait_seconds=10.0)

        retry_error = WBRetryLaterError(
            method="POST",
            path="/api/finance/v1/sales-reports/detailed",
            status=429,
            retry_after_seconds=43200.0,
            url="https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed",
        )

        mock_post = AsyncMock(side_effect=retry_error)
        log_messages = []

        with patch(
            "services.wildberries.finance.WBClient"
        ) as MockClient, patch(
            "services.wildberries.finance.logger"
        ) as mock_logger:
            mock_instance = AsyncMock()
            mock_instance.post = mock_post
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = mock_instance

            mock_logger.info = MagicMock(
                side_effect=lambda msg, **kwargs: log_messages.append(("info", msg, kwargs))
            )
            mock_logger.warning = MagicMock(
                side_effect=lambda msg, **kwargs: log_messages.append(("warning", msg, kwargs))
            )

            result = await service.fetch(
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 5),
            )

        assert result.completed is False

        # Check that retry_after was logged
        warning_logs = [m for m in log_messages if m[0] == "warning"]
        retry_logs = [m for m in warning_logs if m[1] == "finance_fetch_result"]
        assert len(retry_logs) >= 1
        extra = retry_logs[0][2].get("extra", {})
        assert extra["status"] == "retry_after"
        assert extra["retry_after_seconds"] == 43200.0
