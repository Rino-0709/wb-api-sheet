"""Wildberries finance detailed report adapter.

Backed by ``POST https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed``.

The adapter is intentionally thin: it paginates the WB ``rrdId`` cursor and
returns the collected rows. Scheduling and per-client rate limiting lives
one level above, in ``services/storage/finance_db.py`` and the scheduler
glue.

WB returns a JSON array of rows on success (HTTP 200). When the cursor is
exhausted, the server responds with ``204 No Content`` and an empty body.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from loguru import logger

from services.wildberries.client import WBClient, WBRetryLaterError
from services.wildberries.rate_limits import FinanceBasicPolicy, FinanceRateLimitBlocked
from services.wildberries.token_tier import WB_TOKEN_BASIC, detect_wb_token_tier


_BASE_URL = "https://finance-api.wildberries.ru"
_PATH = "/api/finance/v1/sales-reports/detailed"
_DEFAULT_PAGE_LIMIT = 100_000
_MAX_PERIOD_DAYS = 31
DEFAULT_FINANCE_FIELDS: tuple[str, ...] = (
    "reportId",
    "dateFrom",
    "dateTo",
    "createDate",
    "reportType",
    "rrdId",
    "nmId",
    "vendorCode",
    "docTypeName",
    "sellerOperName",
    "quantity",
    "retailAmount",
    "retailPriceWithDisc",
    "ppvzSalesCommission",
    "forPay",
    "ppvzReward",
    "acquiringFee",
    "vw",
    "vwNds",
    "deliveryService",
    "deliveryAmount",
    "returnAmount",
    "paidStorage",
    "paidAcceptance",
    "deduction",
    "penalty",
    "additionalPayment",
    "rebillLogisticCost",
    "cashbackAmount",
    "cashbackDiscount",
    "cashbackCommissionChange",
    "rrDate",
)


def _iso_date(value: date) -> str:
    """Format the date as ``YYYY-MM-DD``; WB accepts both dates and RFC3339."""

    if isinstance(value, datetime):
        return value.date().isoformat()
    return value.isoformat()


def _iter_windows(
    date_from: date,
    date_to: date,
    *,
    max_days: int = _MAX_PERIOD_DAYS,
) -> list[tuple[date, date]]:
    """Split the requested interval into <= ``max_days`` chunks."""

    if date_from > date_to:
        raise ValueError(f"date_from ({date_from}) must not be after date_to ({date_to})")
    windows: list[tuple[date, date]] = []
    cursor = date_from
    while cursor <= date_to:
        chunk_end = min(date_to, cursor + timedelta(days=max_days - 1))
        windows.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return windows


@dataclass
class FinanceFetchResult:
    """Outcome of a single :meth:`FinanceDetailedService.fetch` call."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    pages: int = 0
    last_rrd_id: int = 0
    completed: bool = True
    stopped_reason: str | None = None


@dataclass
class _FinanceWindowResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    pages: int = 0
    last_rrd_id: int = 0
    completed: bool = True
    stopped_reason: str | None = None


class FinanceDetailedService:
    """Thin HTTP adapter around ``POST /api/finance/v1/sales-reports/detailed``."""

    def __init__(
        self,
        api_key: str,
        *,
        page_limit: int = _DEFAULT_PAGE_LIMIT,
        max_retry_wait_seconds: float | None = None,
        rate_policy: FinanceBasicPolicy | None = None,
        single_page_mode: bool | None = None,
    ) -> None:
        self._api_key = api_key
        self._page_limit = page_limit
        self._rate_policy = rate_policy
        detected_basic = detect_wb_token_tier(api_key) == WB_TOKEN_BASIC
        self._single_page_mode = detected_basic if single_page_mode is None else single_page_mode
        # A Basic token may call this endpoint only once per 12 hours. Never
        # follow WB's shorter Retry-After inside the same fetch operation.
        self._max_retry_wait_seconds = 0 if self._single_page_mode else max_retry_wait_seconds

    async def fetch(
        self,
        *,
        date_from: date,
        date_to: date,
        period: str = "daily",
        fields: list[str] | tuple[str, ...] | None = None,
        start_rrd_id: int = 0,
        rate_limit_last_success_at: datetime | None = None,
        rate_limit_recent_calls: list[datetime] | None = None,
        rate_limit_last_retry_after_seconds: float | None = None,
        rate_limit_last_retry_after_at: datetime | None = None,
    ) -> FinanceFetchResult:
        """Fetch the full finance detailed report for the period."""

        if period not in {"daily", "weekly"}:
            raise ValueError(f"period must be 'daily' or 'weekly', got: {period!r}")

        if self._rate_policy is not None:
            verdict = self._rate_policy.check(
                last_success_at=rate_limit_last_success_at,
                recent_call_times=rate_limit_recent_calls,
                last_retry_after_seconds=rate_limit_last_retry_after_seconds,
                last_retry_after_at=rate_limit_last_retry_after_at,
            )
            if not verdict.allowed:
                raise FinanceRateLimitBlocked(
                    wait_until=verdict.wait_until,  # type: ignore[arg-type]
                    reason=verdict.reason,
                )

        windows = _iter_windows(date_from, date_to)
        requested_fields = list(fields or DEFAULT_FINANCE_FIELDS)
        logger.info(
            f"FinanceDetailedService.fetch: {date_from}..{date_to} -> "
            f"{len(windows)} window(s), start_rrd_id={start_rrd_id}"
        )

        collected: list[dict[str, Any]] = []
        last_cursor = start_rrd_id
        pages = 0

        for window_from, window_to in windows:
            cursor = last_cursor if (window_from == date_from and windows[0] == (window_from, window_to)) else 0
            async with WBClient(
                self._api_key,
                _BASE_URL,
                max_retry_wait_seconds=self._max_retry_wait_seconds,
            ) as client:
                window_result = await self._drain_window(
                    client,
                    window_from,
                    window_to,
                    period,
                    requested_fields,
                    cursor,
                )

            collected.extend(window_result.rows)
            pages += window_result.pages
            if window_result.rows or window_result.completed:
                last_cursor = window_result.last_rrd_id
            if not window_result.completed:
                logger.warning(
                    "finance_fetch_stopped",
                    extra={
                        "event": "finance_fetch_stopped",
                        "reason": window_result.stopped_reason,
                        "window_from": _iso_date(window_from),
                        "window_to": _iso_date(window_to),
                        "rows_collected_so_far": len(collected),
                        "last_rrd_id": last_cursor,
                    },
                )
                return FinanceFetchResult(
                    rows=collected,
                    pages=pages,
                    last_rrd_id=last_cursor,
                    completed=False,
                    stopped_reason=window_result.stopped_reason,
                )

        logger.info(
            "finance_fetch_complete",
            extra={
                "event": "finance_fetch_complete",
                "date_from": _iso_date(date_from),
                "date_to": _iso_date(date_to),
                "total_rows": len(collected),
                "total_pages": pages,
                "last_rrd_id": last_cursor,
                "windows": len(windows),
            },
        )
        return FinanceFetchResult(
            rows=collected,
            pages=pages,
            last_rrd_id=last_cursor,
            completed=True,
        )

    async def _drain_window(
        self,
        client: WBClient,
        date_from: date,
        date_to: date,
        period: str,
        fields: list[str],
        start_cursor: int,
    ) -> _FinanceWindowResult:
        """Paginate one <=31-day window until the server stops returning rows."""

        page = 0
        cursor = start_cursor
        rows: list[dict[str, Any]] = []

        while True:
            payload = {
                "dateFrom": _iso_date(date_from),
                "dateTo": _iso_date(date_to),
                "limit": self._page_limit,
                "rrdId": cursor,
                "period": period,
                "fields": fields,
            }

            request_kind = "initial" if cursor == start_cursor and page == 0 else "pagination"
            logger.info(
                "finance_fetch_attempt",
                extra={
                    "event": "finance_fetch_attempt",
                    "status": "started",
                    "request_kind": request_kind,
                    "window_from": _iso_date(date_from),
                    "window_to": _iso_date(date_to),
                    "rrd_id": cursor,
                    "page": page + 1,
                },
            )

            try:
                response = await client.post(_PATH, json=payload)
            except WBRetryLaterError as exc:
                logger.warning(
                    "finance_fetch_result",
                    extra={
                        "event": "finance_fetch_result",
                        "status": "retry_after",
                        "request_kind": request_kind,
                        "window_from": _iso_date(date_from),
                        "window_to": _iso_date(date_to),
                        "rrd_id": cursor,
                        "page": page + 1,
                        "retry_after_seconds": exc.retry_after_seconds,
                        "http_status": exc.status,
                    },
                )
                return _FinanceWindowResult(
                    rows=rows,
                    pages=page,
                    last_rrd_id=cursor,
                    completed=False,
                    stopped_reason=f"retry-after:{exc.retry_after_seconds:.0f}s",
                )

            page += 1

            if not isinstance(response, list) or not response:
                logger.info(
                    "finance_fetch_result",
                    extra={
                        "event": "finance_fetch_result",
                        "status": "ok",
                        "request_kind": request_kind,
                        "window_from": _iso_date(date_from),
                        "window_to": _iso_date(date_to),
                        "rrd_id": cursor,
                        "page": page,
                        "rows_returned": 0,
                        "exhausted": True,
                    },
                )
                return _FinanceWindowResult(
                    rows=rows,
                    pages=page,
                    last_rrd_id=cursor,
                    completed=True,
                )

            rows.extend(response)
            last_row = response[-1]
            next_cursor = int(last_row.get("rrdId") or 0)

            logger.info(
                "finance_fetch_result",
                extra={
                    "event": "finance_fetch_result",
                    "status": "ok",
                    "request_kind": request_kind,
                    "window_from": _iso_date(date_from),
                    "window_to": _iso_date(date_to),
                    "rrd_id": cursor,
                    "next_rrd_id": next_cursor,
                    "page": page,
                    "rows_returned": len(response),
                },
            )

            if self._single_page_mode:
                logger.info(
                    "finance_fetch_basic_single_page_stop",
                    extra={
                        "event": "finance_fetch_basic_single_page_stop",
                        "window_from": _iso_date(date_from),
                        "window_to": _iso_date(date_to),
                        "rrd_id": cursor,
                        "next_rrd_id": next_cursor,
                        "page": page,
                        "rows_returned": len(response),
                    },
                )
                return _FinanceWindowResult(
                    rows=rows,
                    pages=page,
                    last_rrd_id=next_cursor,
                    completed=False,
                    stopped_reason="basic-pagination",
                )

            if next_cursor <= cursor:
                logger.warning(
                    "finance_fetch_cursor_stall",
                    extra={
                        "event": "finance_fetch_cursor_stall",
                        "status": "failed",
                        "window_from": _iso_date(date_from),
                        "window_to": _iso_date(date_to),
                        "rrd_id": cursor,
                        "next_rrd_id": next_cursor,
                        "page": page,
                    },
                )
                return _FinanceWindowResult(
                    rows=rows,
                    pages=page,
                    last_rrd_id=cursor,
                    completed=True,
                )
            cursor = next_cursor
