"""
WB Common API tariff catalogue fetcher.

These four endpoints describe how WB charges sellers for logistics,
storage, returns and category commissions. The catalogue is identical
for every seller, so we hit the API once per day and cache the rows.

Endpoints
---------
GET /api/v1/tariffs/box?date=YYYY-MM-DD       — FBO/FBS box logistics + storage
GET /api/v1/tariffs/pallet?date=YYYY-MM-DD    — mono-pallet logistics + storage
GET /api/v1/tariffs/commission                — WB commissions per (parent × subject)
GET /api/v1/tariffs/return?date=YYYY-MM-DD    — return tariffs per warehouse

Rate limits (per personal/service token):
  box / pallet / return — 60 req/min, burst 5/sec, basic key 1/h
  commission            — 1  req/min, burst 2/min, basic key 5/h
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from loguru import logger

from config import settings
from services.wildberries.client import WBClient


COMMON_BASE_URL = "https://common-api.wildberries.ru"


def _to_float(value: Any) -> float:
    """Parse WB string-formatted numbers like '46', '0,07', '1 046'.
    Returns 0.0 on parse errors (also when value is the placeholder
    literal 'не принимает' that some return-tariff cells contain)."""
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text or text == "-":
        return 0.0
    cleaned = text.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def _to_date(value: Any) -> dt.date | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


class WbTariffsService:
    """Fetch tariff catalogue snapshots from WB Common API."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    async def fetch_box(self, on_date: dt.date) -> dict[str, Any]:
        """Returns dict with keys ``dt_next_box``, ``dt_till_max``,
        and ``warehouses`` — list of dicts ready for DB upsert."""
        async with WBClient(self._api_key, COMMON_BASE_URL) as client:
            resp = await client.get(
                "/api/v1/tariffs/box",
                params={"date": on_date.isoformat()},
            )
        data = (resp or {}).get("response", {}).get("data", {}) or {}
        warehouses = []
        for w in data.get("warehouseList", []) or []:
            warehouses.append({
                "geo_name": str(w.get("geoName", "") or ""),
                "warehouse_name": str(w.get("warehouseName", "") or ""),
                "box_delivery_base": _to_float(w.get("boxDeliveryBase")),
                "box_delivery_coef_expr": _to_float(w.get("boxDeliveryCoefExpr")),
                "box_delivery_liter": _to_float(w.get("boxDeliveryLiter")),
                "box_delivery_marketplace_base": _to_float(w.get("boxDeliveryMarketplaceBase")),
                "box_delivery_marketplace_coef_expr": _to_float(w.get("boxDeliveryMarketplaceCoefExpr")),
                "box_delivery_marketplace_liter": _to_float(w.get("boxDeliveryMarketplaceLiter")),
                "box_storage_base": _to_float(w.get("boxStorageBase")),
                "box_storage_coef_expr": _to_float(w.get("boxStorageCoefExpr")),
                "box_storage_liter": _to_float(w.get("boxStorageLiter")),
            })
        return {
            "dt_next_box": _to_date(data.get("dtNextBox")),
            "dt_till_max": _to_date(data.get("dtTillMax")),
            "warehouses": warehouses,
        }

    async def fetch_pallet(self, on_date: dt.date) -> dict[str, Any]:
        async with WBClient(self._api_key, COMMON_BASE_URL) as client:
            resp = await client.get(
                "/api/v1/tariffs/pallet",
                params={"date": on_date.isoformat()},
            )
        data = (resp or {}).get("response", {}).get("data", {}) or {}
        warehouses = []
        for w in data.get("warehouseList", []) or []:
            warehouses.append({
                "warehouse_name": str(w.get("warehouseName", "") or ""),
                "pallet_delivery_expr": _to_float(w.get("palletDeliveryExpr")),
                "pallet_delivery_value_base": _to_float(w.get("palletDeliveryValueBase")),
                "pallet_delivery_value_liter": _to_float(w.get("palletDeliveryValueLiter")),
                "pallet_storage_expr": _to_float(w.get("palletStorageExpr")),
                "pallet_storage_value_expr": _to_float(w.get("palletStorageValueExpr")),
            })
        return {
            "dt_next_pallet": _to_date(data.get("dtNextPallet")),
            "dt_till_max": _to_date(data.get("dtTillMax")),
            "warehouses": warehouses,
        }

    async def fetch_commission(self, locale: str = "ru") -> list[dict[str, Any]]:
        async with WBClient(self._api_key, COMMON_BASE_URL) as client:
            resp = await client.get(
                "/api/v1/tariffs/commission",
                params={"locale": locale},
            )
        items = (resp or {}).get("report", []) or []
        rows = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rows.append({
                "parent_id": int(item.get("parentID") or 0),
                "parent_name": str(item.get("parentName") or ""),
                "subject_id": int(item.get("subjectID") or 0),
                "subject_name": str(item.get("subjectName") or ""),
                "kgvp_marketplace": _to_float(item.get("kgvpMarketplace")),
                "kgvp_supplier": _to_float(item.get("kgvpSupplier")),
                "kgvp_supplier_express": _to_float(item.get("kgvpSupplierExpress")),
                "kgvp_pickup": _to_float(item.get("kgvpPickup")),
                "kgvp_booking": _to_float(item.get("kgvpBooking")),
                "paid_storage_kgvp": _to_float(item.get("paidStorageKgvp")),
            })
        return rows

    async def fetch_return(self, on_date: dt.date) -> dict[str, Any]:
        async with WBClient(self._api_key, COMMON_BASE_URL) as client:
            resp = await client.get(
                "/api/v1/tariffs/return",
                params={"date": on_date.isoformat()},
            )
        data = (resp or {}).get("response", {}).get("data", {}) or {}
        warehouses = []
        for w in data.get("warehouseList", []) or []:
            # Return tariffs may contain non-numeric placeholders
            # ('не принимает'). Keep them as strings — the constructor
            # writes them verbatim into the sheet.
            warehouses.append({
                "warehouse_name": str(w.get("warehouseName", "") or ""),
                "delivery_dump_kgt_office_base": str(w.get("deliveryDumpKgtOfficeBase") or ""),
                "delivery_dump_kgt_office_liter": str(w.get("deliveryDumpKgtOfficeLiter") or ""),
                "delivery_dump_kgt_return_expr": str(w.get("deliveryDumpKgtReturnExpr") or ""),
                "delivery_dump_srg_office_expr": str(w.get("deliveryDumpSrgOfficeExpr") or ""),
                "delivery_dump_srg_return_expr": str(w.get("deliveryDumpSrgReturnExpr") or ""),
                "delivery_dump_sup_courier_base": str(w.get("deliveryDumpSupCourierBase") or ""),
                "delivery_dump_sup_courier_liter": str(w.get("deliveryDumpSupCourierLiter") or ""),
                "delivery_dump_sup_office_base": str(w.get("deliveryDumpSupOfficeBase") or ""),
                "delivery_dump_sup_office_liter": str(w.get("deliveryDumpSupOfficeLiter") or ""),
                "delivery_dump_sup_return_expr": str(w.get("deliveryDumpSupReturnExpr") or ""),
            })
        return {
            "dt_next_delivery_dump_kgt": _to_date(data.get("dtNextDeliveryDumpKgt")),
            "dt_next_delivery_dump_srg": _to_date(data.get("dtNextDeliveryDumpSrg")),
            "dt_next_delivery_dump_sup": _to_date(data.get("dtNextDeliveryDumpSup")),
            "warehouses": warehouses,
        }
