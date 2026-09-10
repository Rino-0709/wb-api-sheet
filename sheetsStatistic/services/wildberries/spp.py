"""
Fetches average SPP discount and finished price per (nmId, date)
from the WB Statistics orders endpoint.

Important:
The orders endpoint behaves like a stream from `dateFrom`, not a strict
"one day only" snapshot. The previous implementation requested one day at a
time with `flag=1`, which resulted in empty SPP values in our PostgreSQL cache.

This service now mirrors the already-working OrdersService strategy:
- one request from `date_from`
- `flag=0`
- filter rows locally to [date_from, date_to]
- aggregate by (date, nmId)
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any, Callable

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from utils.date_utils import fmt_date


SppMap = dict[tuple[int, str], tuple[float, float]]


class SppService:
    """Fetch average SPP and finished price per (nmId, date)."""

    _PATH = "/api/v1/supplier/orders"

    def __init__(self, api_key: str, *, max_retry_wait_seconds: float | None = None) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch(
        self,
        date_from: date,
        date_to: date,
        on_day_done: Callable | None = None,
    ) -> SppMap:
        date_from_str = f"{fmt_date(date_from)}T00:00:00"
        logger.info(
            f"SppService: fetching orders-derived SPP for "
            f"{fmt_date(date_from)} -> {fmt_date(date_to)}"
        )

        async with WBClient(
            self._api_key,
            settings.wb_statistics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            resp = await client.get(
                self._PATH,
                params={"dateFrom": date_from_str, "flag": 0},
            )

        result = self._parse_period(resp, date_from, date_to)
        logger.info(f"SppService: done - {len(result)} (nm_id, date) entries")

        if on_day_done and result:
            grouped_by_day: dict[date, SppMap] = defaultdict(dict)
            for (nm_id, date_str), values in result.items():
                grouped_by_day[date.fromisoformat(date_str)][(nm_id, date_str)] = values
            for day, day_map in sorted(grouped_by_day.items()):
                await on_day_done(day, day_map)

        return result

    @staticmethod
    def _parse_period(resp: Any, date_from: date, date_to: date) -> SppMap:
        if not isinstance(resp, list):
            return {}

        groups: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)

        for item in resp:
            if not isinstance(item, dict):
                continue
            if bool(item.get("isCancel", False)):
                continue

            raw_date = str(item.get("date") or item.get("lastChangeDate") or "")
            day_str = raw_date[:10] if len(raw_date) >= 10 else raw_date
            if not day_str:
                continue
            if day_str < fmt_date(date_from) or day_str > fmt_date(date_to):
                continue

            nm_id = int(item.get("nmId", 0) or 0)
            if nm_id <= 0:
                continue

            groups[(day_str, nm_id)].append(item)

        result: SppMap = {}
        for (day_str, nm_id), items in groups.items():
            spps = [
                float(item.get("spp", 0) or 0.0)
                for item in items
                if item.get("spp") is not None
            ]

            def _price(it: dict[str, Any]) -> float:
                if (v := it.get("finishedPrice")) is not None:
                    return float(v or 0)
                if (v := it.get("priceWithDisc")) is not None:
                    return float(v or 0)
                total = float(it.get("totalPrice", 0) or 0)
                disc = float(it.get("discountPercent", 0) or 0)
                return round(total * (1 - disc / 100), 2)

            prices = [_price(item) for item in items]
            avg_spp = round(sum(spps) / len(spps), 2) if spps else 0.0
            avg_price = round(sum(prices) / len(prices), 2) if prices else 0.0
            result[(nm_id, day_str)] = (avg_spp, avg_price)

        return result
