"""
Fetches 'Продажи' (Sales) data.

WB API: statistics-api.wildberries.ru
Endpoint: GET /api/v1/supplier/sales?dateFrom=YYYY-MM-DDTHH:mm:ss&flag=0

Excel sheet mapping ('Продажи'):
  A  Дата            → date (сгrupDate)
  B  Артикул WB      → nm_id (nmId)
  C  Артикул продавца → seller_code (supplierArticle)
  D  Название бренда → brand (brand)
  E  СПП             → spp (spp)
  F  Количество      → quantity (quantity)
  G  Сумма продаж    → sales_sum (forPay + priceWithDisc composite)

Note: WB /api/v1/supplier/sales returns all sales since dateFrom.
      We normalise the response to the 7-column format above.
"""

from __future__ import annotations

import asyncio
from datetime import date

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from services.wildberries.schemas import SaleRow
from utils.date_utils import fmt_date


class SalesService:
    """Fetch realised sales from WB Statistics API."""

    _PATH = "/api/v1/supplier/sales"

    def __init__(
        self,
        api_key: str,
        *,
        max_retry_wait_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch(self, date_from: date, date_to: date | None = None) -> list[SaleRow]:
        """
        Fetch all sales from date_from to date_to (or today).
        Returns list of SaleRow sorted by date ascending.
        """
        date_from_str = f"{fmt_date(date_from)}T00:00:00"

        logger.info(f"Fetching sales from {date_from_str}")

        async with WBClient(
            self._api_key,
            settings.wb_statistics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            resp = await client.get(
                self._PATH,
                params={"dateFrom": date_from_str, "flag": 0},
            )

        if not isinstance(resp, list):
            logger.warning(f"Unexpected sales response type: {type(resp)}")
            return []

        # WB returns one record per transaction (each = 1 unit typically).
        # Aggregate sales by (date, nm_id); count returns separately.
        #   quantity     = total units sold that day
        #   sales_sum    = total revenue (finishedPrice) that day
        #   price        = avg unit price (sales_sum / quantity)
        #   returns_count= number of R-prefixed transactions for same day/SKU
        from collections import defaultdict
        sale_buckets: dict[tuple, list] = defaultdict(list)
        return_buckets: dict[tuple, list] = defaultdict(list)

        for item in resp:
            if not isinstance(item, dict):
                continue
            raw_date: str = item.get("date", item.get("lastChangeDate", ""))
            date_str = raw_date[:10] if len(raw_date) >= 10 else raw_date
            if date_to and date_str > fmt_date(date_to):
                continue
            nm_id = int(item.get("nmId", 0) or 0)
            sale_id: str = item.get("saleID", "")
            if sale_id.startswith("R"):
                return_buckets[(date_str, nm_id)].append(item)
            else:
                sale_buckets[(date_str, nm_id)].append(item)

        return_counts = {k: len(v) for k, v in return_buckets.items()}

        rows: list[SaleRow] = []
        for (date_str, nm_id), items in sorted(sale_buckets.items()):
            first = items[0]
            total_qty = sum(int(it.get("quantity", 1) or 1) for it in items)
            total_sum = sum(float(it.get("finishedPrice", 0) or 0) for it in items)
            avg_price = round(total_sum / total_qty, 2) if total_qty > 0 else 0.0
            rows.append(SaleRow(
                date=date_str,
                nm_id=nm_id,
                seller_code=first.get("supplierArticle", ""),
                spp=float(first.get("spp", 0) or 0),
                price=avg_price,
                sales_sum=round(total_sum, 2),
                quantity=total_qty,
                brand=first.get("brand", ""),
                subject=first.get("subject", ""),
                returns_count=return_counts.get((date_str, nm_id), 0),
            ))

        logger.info(f"Sales fetched: {len(rows)} aggregated rows (date × SKU)")
        return rows
