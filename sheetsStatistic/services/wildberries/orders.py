"""
Fetches order data from Wildberries Statistics API.

WB API: statistics-api.wildberries.ru
Endpoint: GET /api/v1/supplier/orders?dateFrom=YYYY-MM-DDTHH:mm:ss&flag=0

Key distinction:
  Orders  = customer placed an order (may later be cancelled)
  Sales   = customer received and kept the item (buyout)

The dashboard "Сумма заказов" / "Количество Заказов" metrics use order data.
Sales/buyout data comes from SalesService (sales.py).

Order response fields used:
  date           — order creation date
  nmId           — WB article ID
  supplierArticle — seller article
  brand          — brand name
  subject        — category/type
  spp            — SPP discount %
  finishedPrice  — final price after all discounts (buyer paid)
  priceWithDisc  — price with WB discount (fallback if finishedPrice missing)
  totalPrice     — original price before discounts (last fallback)
  isCancel       — True if order was cancelled
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from services.wildberries.schemas import OrderRow
from utils.date_utils import fmt_date


class OrdersService:
    """Fetch placed orders from WB Statistics API."""

    _PATH = "/api/v1/supplier/orders"

    def __init__(
        self,
        api_key: str,
        *,
        max_retry_wait_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch(
        self,
        date_from: date,
        date_to: date | None = None,
    ) -> list[OrderRow]:
        """
        Fetch all orders from date_from to date_to (or today).
        Aggregates by (date, nm_id).
        Returns list of OrderRow sorted by date ascending.

        Non-cancelled orders → OrderRow.quantity / orders_sum
        Cancelled orders     → OrderRow.cancels_count
        """
        date_from_str = f"{fmt_date(date_from)}T00:00:00"
        logger.info(f"Fetching orders from {date_from_str}")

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
            logger.warning(f"Unexpected orders response type: {type(resp)}")
            return []

        order_buckets: dict[tuple, list] = defaultdict(list)
        cancel_buckets: dict[tuple, list] = defaultdict(list)

        for item in resp:
            if not isinstance(item, dict):
                continue
            raw_date: str = item.get("date", item.get("lastChangeDate", ""))
            date_str = raw_date[:10] if len(raw_date) >= 10 else raw_date
            if date_to and date_str > fmt_date(date_to):
                continue
            nm_id = int(item.get("nmId", 0) or 0)
            is_cancel: bool = bool(item.get("isCancel", False))
            if is_cancel:
                cancel_buckets[(date_str, nm_id)].append(item)
            else:
                order_buckets[(date_str, nm_id)].append(item)

        cancel_counts = {k: len(v) for k, v in cancel_buckets.items()}

        rows: list[OrderRow] = []
        for (date_str, nm_id), items in sorted(order_buckets.items()):
            first = items[0]
            total_qty = len(items)

            # Prefer finishedPrice → priceWithDisc → totalPrice * (1 - disc/100)
            def _price(it: dict) -> float:
                if (v := it.get("finishedPrice")) is not None:
                    return float(v or 0)
                if (v := it.get("priceWithDisc")) is not None:
                    return float(v or 0)
                total = float(it.get("totalPrice", 0) or 0)
                disc  = float(it.get("discountPercent", 0) or 0)
                return round(total * (1 - disc / 100), 2)

            total_sum = sum(_price(it) for it in items)
            avg_price = round(total_sum / total_qty, 2) if total_qty > 0 else 0.0

            rows.append(OrderRow(
                date=date_str,
                nm_id=nm_id,
                seller_code=first.get("supplierArticle", ""),
                brand=first.get("brand", ""),
                subject=first.get("subject", ""),
                spp=float(first.get("spp", 0) or 0),
                price=avg_price,
                quantity=total_qty,
                orders_sum=round(total_sum, 2),
                cancels_count=cancel_counts.get((date_str, nm_id), 0),
            ))

        logger.info(f"Orders fetched: {len(rows)} aggregated rows (date × SKU)")
        return rows
