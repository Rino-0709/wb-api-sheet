"""
Fetch daily sales funnel data via WB analytics endpoint.

WB API:
  POST /api/analytics/v3/sales-funnel/products

The endpoint aggregates multi-day selected periods, so we still use one-day
periods. To reduce the number of requests, neighbouring days are fetched in
pairs:

  selectedPeriod = newer day
  pastPeriod     = previous day

and both statistic blocks are parsed into separate daily rows.
"""

from __future__ import annotations

import asyncio
import time
from datetime import date, timedelta
from typing import Any

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from services.wildberries.schemas import FunnelRow
from services.wildberries.token_tier import (
    WB_TOKEN_BASIC,
    detect_wb_token_tier,
)
from utils.date_utils import fmt_date


class _RateLimiter:
    """
    Smooth rate limiter for the analytics endpoint.

    With burst=3 and interval=60, requests are spaced at 20-second intervals,
    matching the documented 3 requests per minute limit.
    """

    def __init__(self, burst: int = 3, interval: float = 60.0) -> None:
        self._gap = interval / burst
        self._lock = asyncio.Lock()
        self._ready_at: float = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if now < self._ready_at:
                await asyncio.sleep(self._ready_at - now)
            self._ready_at = max(time.monotonic(), self._ready_at) + self._gap


class FunnelService:
    """Fetch daily sales funnel rows."""

    _PATH = "/api/analytics/v3/sales-funnel/products"

    def __init__(self, api_key: str, *, max_retry_wait_seconds: float | None = None) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch(
        self,
        date_from: date,
        date_to: date,
        on_day_done: Any = None,
    ) -> list[FunnelRow]:
        """
        Fetch funnel data for every day in [date_from, date_to].

        on_day_done: optional async callable(day: date, rows: list[FunnelRow])
            called immediately after each day's data is fetched.
        """
        total_days = (date_to - date_from).days + 1
        logger.info(
            f"Funnel: fetching {total_days} day(s): "
            f"{fmt_date(date_from)} -> {fmt_date(date_to)}"
        )

        limiter = self._build_rate_limiter()
        all_rows: list[FunnelRow] = []
        days = [date_from + timedelta(days=i) for i in range(total_days)]

        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            i = 0
            while i < total_days:
                remaining = total_days - i
                if remaining >= 2:
                    older_day = days[i]
                    newer_day = days[i + 1]
                    rows_by_day = await self._fetch_day_pair(client, older_day, newer_day, limiter)
                    for day in (older_day, newer_day):
                        rows = rows_by_day.get(day, [])
                        self._log_day_result(day, rows, all_rows)
                        if rows:
                            all_rows.extend(rows)
                            if on_day_done:
                                await on_day_done(day, rows)
                    i += 2
                    continue

                day = days[i]
                rows = await self._fetch_one_day(client, day, limiter)
                self._log_day_result(day, rows, all_rows)
                if rows:
                    all_rows.extend(rows)
                    if on_day_done:
                        await on_day_done(day, rows)
                i += 1

        logger.info(f"Funnel: total {len(all_rows)} rows fetched")
        return all_rows

    def _build_rate_limiter(self) -> _RateLimiter:
        token_tier = detect_wb_token_tier(self._api_key)
        if token_tier == WB_TOKEN_BASIC:
            # For Basic tokens we must stay within 2 req/hour and keep
            # a sustained 30-minute gap between calls.
            return _RateLimiter(burst=1, interval=30.0 * 60.0)
        return _RateLimiter(burst=3, interval=60.0)

    @staticmethod
    def _log_day_result(day: date, rows: list[FunnelRow], all_rows: list[FunnelRow]) -> None:
        if not rows:
            logger.info(
                f"Funnel {fmt_date(day)}: 0 rows - WB API returned no data "
                "for this date (day skipped in sheet)"
            )
            return
        logger.debug(
            f"Funnel {fmt_date(day)}: {len(rows)} rows "
            f"(total so far: {len(all_rows) + len(rows)})"
        )

    async def _fetch_day_pair(
        self,
        client: WBClient,
        older_day: date,
        newer_day: date,
        limiter: _RateLimiter,
    ) -> dict[date, list[FunnelRow]]:
        """Fetch two neighbouring days using selected=newer and past=older."""
        older_str = fmt_date(older_day)
        newer_str = fmt_date(newer_day)

        rows_by_day: dict[date, list[FunnelRow]] = {
            older_day: [],
            newer_day: [],
        }
        offset = 0
        limit = 1000

        while True:
            payload: dict[str, Any] = {
                "selectedPeriod": {
                    "start": newer_str,
                    "end": newer_str,
                },
                "pastPeriod": {
                    "start": older_str,
                    "end": older_str,
                },
                "limit": limit,
                "offset": offset,
                "nmIds": [],
            }

            await limiter.acquire()
            response: Any = await client.post(self._PATH, json=payload)

            items = self._extract_items(response)
            if not items:
                break

            for item in items:
                older_row = self._parse_item(item, older_str, stat_key="past")
                if older_row is not None:
                    rows_by_day[older_day].append(older_row)

                newer_row = self._parse_item(item, newer_str, stat_key="selected")
                if newer_row is not None:
                    rows_by_day[newer_day].append(newer_row)

            if len(items) < limit:
                break

            offset += limit

        return rows_by_day

    async def _fetch_one_day(
        self,
        client: WBClient,
        day: date,
        limiter: _RateLimiter,
    ) -> list[FunnelRow]:
        """Fetch all product rows for a single day with offset pagination."""
        date_str = fmt_date(day)
        past_day = day - timedelta(days=1)
        past_str = fmt_date(past_day)

        rows: list[FunnelRow] = []
        offset = 0
        limit = 1000

        while True:
            payload: dict[str, Any] = {
                "selectedPeriod": {
                    "start": date_str,
                    "end": date_str,
                },
                "pastPeriod": {
                    "start": past_str,
                    "end": past_str,
                },
                "limit": limit,
                "offset": offset,
                "nmIds": [],
            }

            await limiter.acquire()
            response: Any = await client.post(self._PATH, json=payload)

            items = self._extract_items(response)
            if not items:
                break

            for item in items:
                row = self._parse_item(item, date_str, stat_key="selected")
                if row is not None:
                    rows.append(row)

            if len(items) < limit:
                break

            offset += limit

        return rows

    @staticmethod
    def _extract_items(response: Any) -> list[dict]:
        """Extract the product list from the WB response."""
        if isinstance(response, dict):
            data = response.get("data", response)
            if isinstance(data, dict):
                return data.get("products", data.get("items", data.get("cards", [])))
            if isinstance(data, list):
                return data
        if isinstance(response, list):
            return response
        return []

    @staticmethod
    def _parse_item(
        item: dict,
        date_str: str,
        *,
        stat_key: str,
    ) -> FunnelRow | None:
        """Parse one product row for a single requested day/stat block."""
        product = item.get("product", {})
        statistic = item.get("statistic", {})
        selected = statistic.get(stat_key, {}) or {}

        nm_id = product.get("nmId", 0)
        if not nm_id:
            return None

        stocks_raw = product.get("stocks", 0)
        if isinstance(stocks_raw, dict):
            stocks = int(stocks_raw.get("wb", 0)) + int(stocks_raw.get("mp", 0))
        else:
            stocks = int(stocks_raw or 0)

        conversions = selected.get("conversions", {}) or {}

        return FunnelRow(
            nm_id=nm_id,
            vendor_code=str(product.get("vendorCode", "")),
            brand=str(product.get("brandName", "")),
            subject=str(product.get("subjectName", "")),
            date=date_str,
            open_count=int(selected.get("openCount", 0)),
            cart_count=int(selected.get("cartCount", 0)),
            add_to_cart_pct=float(conversions.get("addToCartPercent", 0.0)),
            cart_to_order_pct=float(conversions.get("cartToOrderPercent", 0.0)),
            buyout_pct=float(conversions.get("buyoutPercent", 0.0)),
            stocks=stocks,
            order_count=int(selected.get("orderCount", 0)),
            order_sum=float(selected.get("orderSum", 0.0)),
            buyout_count=int(selected.get("buyoutCount", 0)),
            buyout_sum=float(selected.get("buyoutSum", 0.0)),
            cancel_count=int(selected.get("cancelCount", 0)),
            cancel_sum=float(selected.get("cancelSum", 0.0)),
            feedback_rating=float(product.get("feedbackRating", 0.0)),
        )
