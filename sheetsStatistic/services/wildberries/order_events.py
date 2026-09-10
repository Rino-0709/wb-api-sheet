"""
Fetches raw order events from Wildberries Statistics API.

This service is intentionally separate from OrdersService:
- OrdersService aggregates by (date, nmId) for sheets and SPP helpers
- OrderEventsService keeps one raw row = one WB order item row

Primary use-case:
- heatmap of order time by hour/day-of-week
- future detailed order-time analytics
"""

from __future__ import annotations

from datetime import date, datetime

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from services.wildberries.schemas import OrderEventRow
from utils.date_utils import fmt_date


class OrderEventsService:
    """Fetch raw order events from WB Statistics API."""

    _PATH = "/api/v1/supplier/orders"

    def __init__(
        self,
        api_key: str,
        *,
        max_retry_wait_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch_day(self, day: date) -> list[OrderEventRow]:
        """Fetch all order rows for a single day using WB flag=1 mode."""
        logger.info(f"Fetching raw order events for day {day.isoformat()}")
        async with WBClient(
            self._api_key,
            settings.wb_statistics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            resp = await client.get(
                self._PATH,
                params={"dateFrom": fmt_date(day), "flag": 1},
            )
        rows = self._parse_rows(resp)
        logger.info(f"Raw order events fetched for {day.isoformat()}: {len(rows)} rows")
        return rows

    async def fetch_incremental_batch(self, changed_since: datetime) -> tuple[list[OrderEventRow], str | None]:
        """
        Fetch one incremental batch using WB flag=0 mode.

        Returns:
        - raw rows from the current response
        - cursor for the next request: last row's lastChangeDate, if present
        """
        date_from = changed_since.isoformat(timespec="seconds")
        logger.info(f"Fetching incremental raw order batch from {date_from}")
        async with WBClient(
            self._api_key,
            settings.wb_statistics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            resp = await client.get(
                self._PATH,
                params={"dateFrom": date_from, "flag": 0},
            )
        rows = self._parse_rows(resp)
        next_cursor = rows[-1].last_change_datetime if rows else None
        logger.info(
            f"Incremental raw order batch fetched: {len(rows)} rows, next_cursor={next_cursor}"
        )
        return rows, next_cursor

    async def fetch_range_fast(
        self,
        date_from: date,
        date_to: date,
    ) -> list[OrderEventRow]:
        """
        Fast backfill mode for a short range.

        Uses flag=0 from the start of the range and then filters by order `date`.
        If WB returns more than one batch, continues from the last row's lastChangeDate.
        """
        cursor = f"{fmt_date(date_from)}T00:00:00"
        all_rows: list[OrderEventRow] = []
        seen_cursors: set[str] = set()

        async with WBClient(
            self._api_key,
            settings.wb_statistics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            while True:
                logger.info(f"Fetching fast raw order range batch from cursor {cursor}")
                resp = await client.get(
                    self._PATH,
                    params={"dateFrom": cursor, "flag": 0},
                )
                rows = self._parse_rows(resp)
                if not rows:
                    break

                for row in rows:
                    row_matches_period = False
                    if row.order_datetime and len(row.order_datetime) >= 10:
                        order_day = date.fromisoformat(row.order_datetime[:10])
                        row_matches_period = date_from <= order_day <= date_to
                    if not row_matches_period and row.cancel_datetime and len(row.cancel_datetime) >= 10:
                        cancel_day = date.fromisoformat(row.cancel_datetime[:10])
                        row_matches_period = date_from <= cancel_day <= date_to
                    if row_matches_period:
                        all_rows.append(row)

                next_cursor = rows[-1].last_change_datetime
                if not next_cursor or next_cursor in seen_cursors:
                    break
                seen_cursors.add(next_cursor)
                cursor = next_cursor

        logger.info(
            f"Fast raw order range fetched for {date_from.isoformat()} -> {date_to.isoformat()}: "
            f"{len(all_rows)} filtered rows"
        )
        return all_rows

    async def fetch_range_page(
        self,
        *,
        cursor: str,
        date_from: date,
        date_to: date,
    ) -> tuple[list[OrderEventRow], str | None, int]:
        """Fetch and filter exactly one flag=0 page.

        Basic tokens allow only one orders request per three hours with no
        burst. The backfill coordinator persists this page and stores the
        returned cursor before scheduling another request.
        """
        async with WBClient(
            self._api_key,
            settings.wb_statistics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            logger.info(f"Fetching one raw order range page from cursor {cursor}")
            resp = await client.get(
                self._PATH,
                params={"dateFrom": cursor, "flag": 0},
            )

        rows = self._parse_rows(resp)
        filtered_rows: list[OrderEventRow] = []
        for row in rows:
            row_matches_period = False
            if row.order_datetime and len(row.order_datetime) >= 10:
                order_day = date.fromisoformat(row.order_datetime[:10])
                row_matches_period = date_from <= order_day <= date_to
            if not row_matches_period and row.cancel_datetime and len(row.cancel_datetime) >= 10:
                cancel_day = date.fromisoformat(row.cancel_datetime[:10])
                row_matches_period = date_from <= cancel_day <= date_to
            if row_matches_period:
                filtered_rows.append(row)

        next_cursor = rows[-1].last_change_datetime if rows else None
        return filtered_rows, next_cursor, len(rows)

    def _parse_rows(self, resp: object) -> list[OrderEventRow]:
        if not isinstance(resp, list):
            logger.warning(f"Unexpected order events response type: {type(resp)}")
            return []

        rows: list[OrderEventRow] = []
        for item in resp:
            if not isinstance(item, dict):
                continue
            rows.append(
                OrderEventRow(
                    order_datetime=str(item.get("date", "") or ""),
                    last_change_datetime=str(item.get("lastChangeDate", "") or ""),
                    cancel_datetime=str(item.get("cancelDate", "") or ""),
                    warehouse_name=str(item.get("warehouseName", "") or ""),
                    warehouse_type=str(item.get("warehouseType", "") or ""),
                    country_name=str(item.get("countryName", "") or ""),
                    oblast_okrug_name=str(item.get("oblastOkrugName", "") or ""),
                    region_name=str(item.get("regionName", "") or ""),
                    seller_code=str(item.get("supplierArticle", "") or ""),
                    nm_id=int(item.get("nmId", 0) or 0),
                    barcode=str(item.get("barcode", "") or ""),
                    category=str(item.get("category", "") or ""),
                    subject=str(item.get("subject", "") or ""),
                    brand=str(item.get("brand", "") or ""),
                    tech_size=str(item.get("techSize", "") or ""),
                    income_id=int(item.get("incomeID", 0) or 0),
                    is_supply=bool(item.get("isSupply", False)),
                    is_realization=bool(item.get("isRealization", False)),
                    total_price=float(item.get("totalPrice", 0) or 0),
                    discount_percent=float(item.get("discountPercent", 0) or 0),
                    spp=float(item.get("spp", 0) or 0),
                    finished_price=float(item.get("finishedPrice", 0) or 0),
                    price_with_disc=float(item.get("priceWithDisc", 0) or 0),
                    is_cancel=bool(item.get("isCancel", False)),
                    sticker=str(item.get("sticker", "") or ""),
                    g_number=str(item.get("gNumber", "") or ""),
                    srid=str(item.get("srid", "") or ""),
                )
            )
        return rows
