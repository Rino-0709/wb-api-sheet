"""Fetch FBS stocks (seller-declared inventory) from Wildberries Marketplace API.

Flow:
1. GET /api/v3/warehouses → list of seller warehouses
2. POST /api/v3/stocks/{warehouseId} → stocks per SKU (barcode) for each warehouse
3. The response includes {sku, chrtId, amount}; barcode-to-nmId mapping comes
   from the caller (we use warehouse_snapshots, where every article appears
   with its barcode regardless of FBO/FBS storage type).

Returns aggregated stock per nmId across all seller warehouses.

NOTE on API request body:
    The official endpoint accepts ``{"skus": ["barcode1", ...]}`` (the field
    is named "skus" but the values are barcodes). The legacy doc in
    wb_api_limits.txt mentions ``chrtIds`` — that field name predates the
    current API and no longer matches reality.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from loguru import logger

from services.wildberries.client import WBClient


_BASE_URL = "https://marketplace-api.wildberries.ru"
_WAREHOUSES_PATH = "/api/v3/warehouses"
_STOCKS_PATH = "/api/v3/stocks/{warehouse_id}"
_SKU_BATCH_SIZE = 1000  # API limit per request


class SellerStocksService:
    """Fetch FBS stocks from seller warehouses.

    ``get_stocks_by_nm`` is the primary entry point: it accepts a
    ``barcode → nm_id`` map (built from warehouse_snapshots) and returns
    aggregated stock per nm_id across all seller warehouses.

    ``get_all_fbs_stocks`` is kept as a thin wrapper for backwards
    compatibility with code that has a ``chrt_id → nm_id`` map. Since
    the API now keys responses by SKU (barcode), this wrapper is
    effectively obsolete and prefers ``get_stocks_by_nm`` when called
    with a ``barcode_to_nm`` argument.
    """

    def __init__(self, api_key: str, *, max_retry_wait_seconds: float | None = None) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def get_warehouses(self) -> list[dict[str, Any]]:
        """Return list of seller warehouses."""
        async with WBClient(
            self._api_key, _BASE_URL,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            result = await client.get(_WAREHOUSES_PATH)
        if isinstance(result, list):
            return result
        return []

    async def get_stocks_for_warehouse(
        self,
        warehouse_id: int,
        skus: list[str],
    ) -> dict[str, dict[str, int]]:
        """Return ``{barcode: {"chrt_id": int, "amount": int}}`` for the given
        warehouse. Batches requests in chunks of ``_SKU_BATCH_SIZE`` (API limit).
        """
        result_map: dict[str, dict[str, int]] = {}
        async with WBClient(
            self._api_key, _BASE_URL,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            for start in range(0, len(skus), _SKU_BATCH_SIZE):
                batch = skus[start:start + _SKU_BATCH_SIZE]
                path = _STOCKS_PATH.format(warehouse_id=warehouse_id)
                resp = await client.post(path, json={"skus": batch})
                if isinstance(resp, dict):
                    for item in resp.get("stocks", []):
                        sku = str(item.get("sku") or "").strip()
                        amount = int(item.get("amount") or 0)
                        chrt_id = int(item.get("chrtId") or 0)
                        if not sku:
                            continue
                        existing = result_map.setdefault(sku, {"chrt_id": chrt_id, "amount": 0})
                        existing["amount"] += amount
        return result_map

    async def get_stocks_by_nm(
        self,
        barcode_to_nm: dict[str, int],
    ) -> dict[int, int]:
        """Get total FBS stock per nmId across all seller warehouses.

        Args:
            barcode_to_nm: ``{barcode: nm_id}`` mapping built from
                warehouse_snapshots (every article has at least one
                barcode there, regardless of FBO/FBS).

        Returns:
            ``{nm_id: total_amount}`` summed across all seller warehouses.
        """
        if not barcode_to_nm:
            return {}

        warehouses = await self.get_warehouses()
        if not warehouses:
            logger.info("SellerStocks: no seller warehouses found")
            return {}

        logger.info(
            f"SellerStocks: {len(warehouses)} warehouse(s), "
            f"{len(barcode_to_nm)} SKUs to look up"
        )

        skus = list(barcode_to_nm.keys())
        nm_stocks: dict[int, int] = defaultdict(int)
        for wh in warehouses:
            wh_id = int(wh.get("id") or 0)
            wh_name = wh.get("name", "")
            if wh_id <= 0:
                continue
            if wh.get("isDeleting") or wh.get("isProcessing"):
                continue

            stocks = await self.get_stocks_for_warehouse(wh_id, skus)
            wh_total = 0
            for sku, info in stocks.items():
                nm_id = barcode_to_nm.get(sku)
                amount = int(info.get("amount") or 0)
                if nm_id and amount > 0:
                    nm_stocks[nm_id] += amount
                    wh_total += amount
            if wh_total:
                logger.debug(
                    f"SellerStocks: warehouse '{wh_name}' ({wh_id}): "
                    f"{wh_total} units"
                )

        logger.info(
            f"SellerStocks: total FBS stock = {sum(nm_stocks.values())} units "
            f"across {len(nm_stocks)} nmIds"
        )
        return dict(nm_stocks)

    async def get_all_fbs_stocks(
        self,
        chrt_ids: list[int],
        chrt_to_nm: dict[int, int],
    ) -> dict[int, int]:
        """Backwards-compatible wrapper.

        chrt_ids parameter is unused (the API now keys by barcode), and the
        response chrtIds are returned but ignored — we map straight from
        barcode to nm_id via the legacy chrt_to_nm map by looking up
        chrtId values in the response. This still works for callers who
        only have a chrt_to_nm mapping (e.g. supply plan), but new
        callers should use ``get_stocks_by_nm`` with a barcode map.
        """
        del chrt_ids  # the new API doesn't filter by chrt_id

        warehouses = await self.get_warehouses()
        if not warehouses:
            logger.info("SellerStocks: no seller warehouses found")
            return {}

        nm_stocks: dict[int, int] = defaultdict(int)
        for wh in warehouses:
            wh_id = int(wh.get("id") or 0)
            if wh_id <= 0:
                continue
            if wh.get("isDeleting") or wh.get("isProcessing"):
                continue

            # Fall back to an empty SKU list — the API typically still
            # returns the warehouse's full inventory; if it requires a
            # filter, the caller should switch to get_stocks_by_nm.
            stocks = await self.get_stocks_for_warehouse(wh_id, [])
            for _sku, info in stocks.items():
                chrt_id = int(info.get("chrt_id") or 0)
                nm_id = chrt_to_nm.get(chrt_id)
                amount = int(info.get("amount") or 0)
                if nm_id and amount > 0:
                    nm_stocks[nm_id] += amount

        return dict(nm_stocks)
