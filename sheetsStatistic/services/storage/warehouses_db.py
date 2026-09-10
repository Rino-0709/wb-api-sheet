from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select, delete, distinct, func
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import WarehouseSnapshot
from database.session import get_session

_POSTGRES_SAFE_BATCH_SIZE = 1000


WAREHOUSE_HEADERS: list[str] = [
    "reportDate",
    "nmId",
    "vendorCode",
    "barcode",
    "subjectName",
    "warehouseName",
    "quantity",
    "volume",
    "techSize",
    "brand",
    "size",
    "sa",
]


def _normalize_row(row: dict[str, Any], report_date: date) -> dict[str, Any]:
    return {
        "report_date": report_date,
        "nm_id": int(row.get("nmId") or 0),
        "vendor_code": str(row.get("vendorCode", "") or ""),
        "barcode": str(row.get("barcode", "") or ""),
        "subject_name": str(row.get("subjectName", "") or ""),
        "warehouse_name": str(row.get("warehouseName", "") or ""),
        "quantity": int(row.get("quantity") or 0),
        "volume": float(row.get("volume") or 0.0),
        "tech_size": str(row.get("techSize", "") or ""),
        "brand": str(row.get("brand", row.get("brandName", "")) or ""),
        "size": str(row.get("size", "") or ""),
        "sa": str(row.get("sa", "") or ""),
    }


class WarehousesDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    async def replace_snapshot(
        self,
        spreadsheet_id: str,
        report_date: date,
        rows: list[dict[str, Any]],
        telegram_id: int | None = None,
    ) -> None:
        payloads = []
        for row in rows:
            normalized = _normalize_row(row, report_date)
            if normalized["nm_id"] <= 0:
                continue
            payloads.append(
                {
                    "spreadsheet_id": spreadsheet_id,
                    "telegram_id": telegram_id,
                    **normalized,
                }
            )

        async with get_session() as session:
            await session.execute(
                delete(WarehouseSnapshot).where(
                    WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                    WarehouseSnapshot.report_date == report_date,
                )
            )
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                await session.execute(insert(WarehouseSnapshot).values(batch))

    async def get_rows(
        self,
        spreadsheet_id: str,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        stmt = (
            select(WarehouseSnapshot)
            .where(WarehouseSnapshot.spreadsheet_id == spreadsheet_id)
            .order_by(
                WarehouseSnapshot.report_date.asc(),
                WarehouseSnapshot.nm_id.asc(),
                WarehouseSnapshot.warehouse_name.asc(),
            )
        )
        if date_from is not None:
            stmt = stmt.where(WarehouseSnapshot.report_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(WarehouseSnapshot.report_date <= date_to)

        async with get_session() as session:
            result = await session.execute(stmt)
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for model in models:
            rows.append(
                {
                    "reportDate": model.report_date.isoformat(),
                    "nmId": model.nm_id,
                    "vendorCode": model.vendor_code,
                    "barcode": model.barcode,
                    "subjectName": model.subject_name,
                    "warehouseName": model.warehouse_name,
                    "quantity": model.quantity,
                    "volume": model.volume,
                    "techSize": model.tech_size,
                    "brand": model.brand,
                    "size": model.size,
                    "sa": model.sa,
                }
            )
        return rows

    async def get_rows_for_nm(
        self,
        spreadsheet_id: str,
        nm_id: int,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        stmt = (
            select(WarehouseSnapshot)
            .where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                WarehouseSnapshot.nm_id == int(nm_id or 0),
            )
            .order_by(
                WarehouseSnapshot.report_date.asc(),
                WarehouseSnapshot.warehouse_name.asc(),
            )
        )
        if date_from is not None:
            stmt = stmt.where(WarehouseSnapshot.report_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(WarehouseSnapshot.report_date <= date_to)

        async with get_session() as session:
            result = await session.execute(stmt)
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for model in models:
            rows.append(
                {
                    "reportDate": model.report_date.isoformat(),
                    "nmId": model.nm_id,
                    "vendorCode": model.vendor_code,
                    "barcode": model.barcode,
                    "subjectName": model.subject_name,
                    "warehouseName": model.warehouse_name,
                    "quantity": model.quantity,
                    "volume": model.volume,
                    "techSize": model.tech_size,
                    "brand": model.brand,
                    "size": model.size,
                    "sa": model.sa,
                }
            )
        return rows

    async def get_snapshot_dates(
        self,
        spreadsheet_id: str,
        date_to: date | None = None,
    ) -> set[date]:
        stmt = select(distinct(WarehouseSnapshot.report_date)).where(
            WarehouseSnapshot.spreadsheet_id == spreadsheet_id
        )
        if date_to is not None:
            stmt = stmt.where(WarehouseSnapshot.report_date <= date_to)

        async with get_session() as session:
            result = await session.execute(stmt)
            return {row[0] for row in result.all() if row[0] is not None}

    async def get_rows_for_nms(
        self,
        spreadsheet_id: str,
        nm_ids: list[int] | set[int],
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        nm_id_set = {int(nm_id) for nm_id in (nm_ids or []) if int(nm_id or 0) > 0}
        if not nm_id_set:
            return []
        stmt = (
            select(WarehouseSnapshot)
            .where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                WarehouseSnapshot.nm_id.in_(sorted(nm_id_set)),
            )
            .order_by(
                WarehouseSnapshot.report_date.asc(),
                WarehouseSnapshot.nm_id.asc(),
                WarehouseSnapshot.warehouse_name.asc(),
            )
        )
        if date_from is not None:
            stmt = stmt.where(WarehouseSnapshot.report_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(WarehouseSnapshot.report_date <= date_to)

        async with get_session() as session:
            result = await session.execute(stmt)
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for model in models:
            rows.append(
                {
                    "reportDate": model.report_date.isoformat(),
                    "nmId": model.nm_id,
                    "vendorCode": model.vendor_code,
                    "barcode": model.barcode,
                    "subjectName": model.subject_name,
                    "warehouseName": model.warehouse_name,
                    "quantity": model.quantity,
                    "volume": model.volume,
                    "techSize": model.tech_size,
                    "brand": model.brand,
                    "size": model.size,
                    "sa": model.sa,
                }
            )
        return rows

    async def get_unique_warehouse_names(self, spreadsheet_id: str) -> list[str]:
        """Return warehouse names sorted by total stock (descending)."""
        async with get_session() as session:
            result = await session.execute(
                select(
                    WarehouseSnapshot.warehouse_name,
                    func.sum(WarehouseSnapshot.quantity).label("total_qty"),
                )
                .where(
                    WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                    WarehouseSnapshot.report_date == (
                        select(func.max(WarehouseSnapshot.report_date))
                        .where(WarehouseSnapshot.spreadsheet_id == spreadsheet_id)
                        .scalar_subquery()
                    ),
                )
                .group_by(WarehouseSnapshot.warehouse_name)
                .order_by(func.sum(WarehouseSnapshot.quantity).desc())
            )
            return [str(row[0]).strip() for row in result.all() if str(row[0]).strip()]
