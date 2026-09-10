from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import PaidStorageDaily
from database.session import get_session

_POSTGRES_SAFE_BATCH_SIZE = 1000
_UNIQUE_KEY_FIELDS = (
    "spreadsheet_id",
    "report_date",
    "nm_id",
    "office_id",
    "gi_id",
    "chrt_id",
    "barcode",
    "original_date",
)


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) >= 10:
        text = text[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "report_date": _parse_date(row.get("date")),
        "original_date": _parse_date(row.get("originalDate")),
        "tariff_fix_date": _parse_date(row.get("tariffFixDate")),
        "tariff_lower_date": _parse_date(row.get("tariffLowerDate")),
        "office_id": int(row.get("officeId") or 0),
        "warehouse": str(row.get("warehouse", "") or ""),
        "warehouse_coef": float(row.get("warehouseCoef") or 0.0),
        "log_warehouse_coef": float(row.get("logWarehouseCoef") or 0.0),
        "gi_id": int(row.get("giId") or 0),
        "chrt_id": int(row.get("chrtId") or 0),
        "size": str(row.get("size", "") or ""),
        "barcode": str(row.get("barcode", "") or ""),
        "subject": str(row.get("subject", "") or ""),
        "brand": str(row.get("brand", "") or ""),
        "vendor_code": str(row.get("vendorCode", "") or ""),
        "nm_id": int(row.get("nmId") or 0),
        "volume": float(row.get("volume") or 0.0),
        "calc_type": str(row.get("calcType", "") or ""),
        "warehouse_price": float(row.get("warehousePrice") or 0.0),
        "barcodes_count": int(row.get("barcodesCount") or 0),
        "pallet_place_code": int(row.get("palletPlaceCode") or 0),
        "pallet_count": float(row.get("palletCount") or 0.0),
        "loyalty_discount": float(row.get("loyaltyDiscount") or 0.0),
    }


def _payload_identity(payload: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(payload.get(field) for field in _UNIQUE_KEY_FIELDS)


def _dedupe_payloads(payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not payloads:
        return []

    deduped: dict[tuple[Any, ...], dict[str, Any]] = {}
    for payload in payloads:
        # Keep the latest version if WB sends the same storage row twice.
        deduped[_payload_identity(payload)] = payload
    return list(deduped.values())


class PaidStorageDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    async def replace_period(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
        rows: list[dict[str, Any]],
        telegram_id: int | None = None,
    ) -> int:
        payloads = []
        for row in rows:
            normalized = _normalize_row(row)
            if normalized["report_date"] is None or normalized["nm_id"] <= 0:
                continue
            payloads.append(
                {
                    "spreadsheet_id": spreadsheet_id,
                    "telegram_id": telegram_id,
                    **normalized,
                }
            )
        payloads = _dedupe_payloads(payloads)

        async with get_session() as session:
            await session.execute(
                delete(PaidStorageDaily).where(
                    PaidStorageDaily.spreadsheet_id == spreadsheet_id,
                    PaidStorageDaily.report_date >= date_from,
                    PaidStorageDaily.report_date <= date_to,
                )
            )
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                stmt = insert(PaidStorageDaily).values(batch)
                stmt = stmt.on_conflict_do_update(
                    constraint="uq_paid_storage_daily_sheet_scope",
                    set_={
                        "telegram_id": stmt.excluded.telegram_id,
                        "tariff_fix_date": stmt.excluded.tariff_fix_date,
                        "tariff_lower_date": stmt.excluded.tariff_lower_date,
                        "warehouse": stmt.excluded.warehouse,
                        "warehouse_coef": stmt.excluded.warehouse_coef,
                        "log_warehouse_coef": stmt.excluded.log_warehouse_coef,
                        "size": stmt.excluded.size,
                        "subject": stmt.excluded.subject,
                        "brand": stmt.excluded.brand,
                        "vendor_code": stmt.excluded.vendor_code,
                        "volume": stmt.excluded.volume,
                        "calc_type": stmt.excluded.calc_type,
                        "warehouse_price": stmt.excluded.warehouse_price,
                        "barcodes_count": stmt.excluded.barcodes_count,
                        "pallet_place_code": stmt.excluded.pallet_place_code,
                        "pallet_count": stmt.excluded.pallet_count,
                        "loyalty_discount": stmt.excluded.loyalty_discount,
                        "updated_at": func.now(),
                    },
                )
                await session.execute(stmt)
        return len(payloads)

    async def get_rows(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
    ) -> list[dict[str, Any]]:
        async with get_session() as session:
            result = await session.execute(
                select(PaidStorageDaily)
                .where(
                    PaidStorageDaily.spreadsheet_id == spreadsheet_id,
                    PaidStorageDaily.report_date >= date_from,
                    PaidStorageDaily.report_date <= date_to,
                )
                .order_by(
                    PaidStorageDaily.report_date.asc(),
                    PaidStorageDaily.nm_id.asc(),
                    PaidStorageDaily.warehouse.asc(),
                )
            )
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for model in models:
            rows.append(
                {
                    "date": model.report_date.isoformat(),
                    "originalDate": model.original_date.isoformat() if model.original_date else "",
                    "tariffFixDate": model.tariff_fix_date.isoformat() if model.tariff_fix_date else "",
                    "tariffLowerDate": model.tariff_lower_date.isoformat() if model.tariff_lower_date else "",
                    "officeId": model.office_id,
                    "warehouse": model.warehouse,
                    "warehouseCoef": model.warehouse_coef,
                    "logWarehouseCoef": model.log_warehouse_coef,
                    "giId": model.gi_id,
                    "chrtId": model.chrt_id,
                    "size": model.size,
                    "barcode": model.barcode,
                    "subject": model.subject,
                    "brand": model.brand,
                    "vendorCode": model.vendor_code,
                    "nmId": model.nm_id,
                    "volume": model.volume,
                    "calcType": model.calc_type,
                    "warehousePrice": model.warehouse_price,
                    "barcodesCount": model.barcodes_count,
                    "palletPlaceCode": model.pallet_place_code,
                    "palletCount": model.pallet_count,
                    "loyaltyDiscount": model.loyalty_discount,
                }
            )
        return rows

    async def get_storage_by_nm_for_periods(
        self,
        spreadsheet_id: str,
        compare_from: date,
        compare_to: date,
        current_from: date,
        current_to: date,
    ) -> tuple[dict[int, float], dict[int, float]]:
        window_start = min(compare_from, current_from)
        window_end = max(compare_to, current_to)
        net_storage = func.greatest(
            0.0,
            PaidStorageDaily.warehouse_price - PaidStorageDaily.loyalty_discount,
        )
        async with get_session() as session:
            result = await session.execute(
                select(
                    PaidStorageDaily.nm_id,
                    func.sum(
                        case(
                            (
                                (PaidStorageDaily.report_date >= compare_from)
                                & (PaidStorageDaily.report_date <= compare_to),
                                net_storage,
                            ),
                            else_=0.0,
                        )
                    ).label("compare_storage"),
                    func.sum(
                        case(
                            (
                                (PaidStorageDaily.report_date >= current_from)
                                & (PaidStorageDaily.report_date <= current_to),
                                net_storage,
                            ),
                            else_=0.0,
                        )
                    ).label("current_storage"),
                )
                .where(
                    PaidStorageDaily.spreadsheet_id == spreadsheet_id,
                    PaidStorageDaily.report_date >= window_start,
                    PaidStorageDaily.report_date <= window_end,
                )
                .group_by(PaidStorageDaily.nm_id)
            )
            rows = result.all()

        compare: dict[int, float] = {}
        current: dict[int, float] = {}
        for nm_id, compare_storage, current_storage in rows:
            parsed_nm_id = int(nm_id or 0)
            if parsed_nm_id <= 0:
                continue
            compare[parsed_nm_id] = round(float(compare_storage or 0.0), 2)
            current[parsed_nm_id] = round(float(current_storage or 0.0), 2)
        return current, compare
