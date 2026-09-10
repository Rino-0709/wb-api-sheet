"""
Fetches raw sale and return events from Wildberries Statistics API.

This service is intentionally separate from SalesService:
- SalesService aggregates by (date, nmId) for current sheets
- SaleEventsService keeps one raw WB row = one sold/returned item row

Primary use-cases:
- heatmap of sale time by hour/day-of-week
- separate return-time analytics
"""

from __future__ import annotations

from datetime import date, datetime

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from services.wildberries.schemas import SaleEventRow
from utils.date_utils import fmt_date


class SaleEventsService:
    """Fetch raw sale and return events from WB Statistics API."""

    _PATH = "/api/v1/supplier/sales"

    def __init__(
        self,
        api_key: str,
        *,
        max_retry_wait_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch_day(self, day: date) -> list[SaleEventRow]:
        logger.info(f"Fetching raw sale events for day {day.isoformat()}")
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
        logger.info(f"Raw sale events fetched for {day.isoformat()}: {len(rows)} rows")
        return rows

    async def fetch_incremental_batch(self, changed_since: datetime) -> tuple[list[SaleEventRow], str | None]:
        date_from = changed_since.isoformat(timespec="seconds")
        logger.info(f"Fetching incremental raw sale batch from {date_from}")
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
            f"Incremental raw sale batch fetched: {len(rows)} rows, next_cursor={next_cursor}"
        )
        return rows, next_cursor

    async def fetch_range_fast(
        self,
        date_from: date,
        date_to: date,
    ) -> list[SaleEventRow]:
        cursor = f"{fmt_date(date_from)}T00:00:00"
        all_rows: list[SaleEventRow] = []
        seen_cursors: set[str] = set()

        async with WBClient(
            self._api_key,
            settings.wb_statistics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            while True:
                logger.info(f"Fetching fast raw sale range batch from cursor {cursor}")
                resp = await client.get(
                    self._PATH,
                    params={"dateFrom": cursor, "flag": 0},
                )
                rows = self._parse_rows(resp)
                if not rows:
                    break

                for row in rows:
                    if not row.sale_datetime or len(row.sale_datetime) < 10:
                        continue
                    sale_day = date.fromisoformat(row.sale_datetime[:10])
                    if date_from <= sale_day <= date_to:
                        all_rows.append(row)

                next_cursor = rows[-1].last_change_datetime
                if not next_cursor or next_cursor in seen_cursors:
                    break
                seen_cursors.add(next_cursor)
                cursor = next_cursor

        logger.info(
            f"Fast raw sale range fetched for {date_from.isoformat()} -> {date_to.isoformat()}: "
            f"{len(all_rows)} filtered rows"
        )
        return all_rows

    def _parse_rows(self, resp: object) -> list[SaleEventRow]:
        if not isinstance(resp, list):
            logger.warning(f"Unexpected sale events response type: {type(resp)}")
            return []

        rows: list[SaleEventRow] = []
        for item in resp:
            if not isinstance(item, dict):
                continue
            rows.append(
                SaleEventRow(
                    sale_datetime=str(item.get("date", "") or ""),
                    last_change_datetime=str(item.get("lastChangeDate", "") or ""),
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
                    payment_sale_amount=float(item.get("paymentSaleAmount", 0) or 0),
                    for_pay=float(item.get("forPay", 0) or 0),
                    finished_price=float(item.get("finishedPrice", 0) or 0),
                    price_with_disc=float(item.get("priceWithDisc", 0) or 0),
                    sale_id=str(item.get("saleID", "") or ""),
                    sticker=str(item.get("sticker", "") or ""),
                    g_number=str(item.get("gNumber", "") or ""),
                    srid=str(item.get("srid", "") or ""),
                )
            )
        return rows
