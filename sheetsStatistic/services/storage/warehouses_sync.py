from __future__ import annotations

from datetime import date

from loguru import logger
from sqlalchemy import distinct, select

from database.models import WarehouseSnapshot
from database.session import get_session
from services.storage.warehouses_db import WarehousesDbService
from services.wildberries.warehouse_remains import _expand_warehouses, WarehouseRemainsService


# Synthetic warehouse name used to record the FBS (seller-warehouse)
# stock total in the same warehouse_snapshot table. Per-day total rolls
# in via the nightly sync, giving us a history of FBS stock that the
# РНП по кабинету sheet (row 78) and other sheets can use.
FBS_WAREHOUSE_NAME = "FBS (свой склад)"


async def sync_warehouse_snapshot_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    report_date: date,
    max_retry_wait_seconds: float | None = None,
) -> None:
    rows = await WarehouseRemainsService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
    ).fetch(
        locale="ru",
        group_by_nm=True,
        group_by_brand=True,
        group_by_subject=True,
        group_by_sa=True,
        group_by_barcode=True,
        group_by_size=True,
    )
    await save_warehouse_snapshot_rows(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        report_date=report_date,
        rows=rows,
    )


async def save_warehouse_snapshot_rows(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    report_date: date,
    rows: list[dict],
) -> int:
    db = WarehousesDbService()
    await db.ensure_tables()
    flat_rows = _expand_warehouses(rows)

    # Augment with FBS stock rows so that history accumulates day by day.
    fbs_rows = await _build_fbs_snapshot_rows(spreadsheet_id, wb_api_key)
    if fbs_rows:
        flat_rows.extend(fbs_rows)

    await db.replace_snapshot(
        spreadsheet_id=spreadsheet_id,
        report_date=report_date,
        rows=flat_rows,
    )
    return len(flat_rows)


async def _build_fbs_snapshot_rows(
    spreadsheet_id: str,
    wb_api_key: str,
) -> list[dict]:
    """Fetch FBS (seller-warehouse) stocks via the WB Marketplace API and
    return rows shaped like a regular warehouse_snapshot entry. Each
    nm_id with a positive amount becomes one row with
    ``warehouseName = FBS_WAREHOUSE_NAME``.

    Returns ``[]`` on any failure — FBS is best-effort additive data; we
    must not break the WB-snapshot write if FBS fetch falters.
    """
    try:
        from services.wildberries.seller_stocks import SellerStocksService

        async with get_session() as session:
            barcode_result = await session.execute(
                select(
                    distinct(WarehouseSnapshot.barcode),
                    WarehouseSnapshot.nm_id,
                ).where(
                    WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                    WarehouseSnapshot.barcode != "",
                    WarehouseSnapshot.nm_id > 0,
                )
            )
            barcode_to_nm: dict[str, int] = {}
            nm_to_meta: dict[int, dict[str, str]] = {}
            for barcode, nm_id in barcode_result.all():
                bc = str(barcode).strip()
                if not bc:
                    continue
                barcode_to_nm.setdefault(bc, int(nm_id))

            # Pull representative vendor/subject/brand for the rows we
            # are about to write — we want the FBS row to look like a
            # regular warehouse row in cross-sheet joins.
            meta_rows = await session.execute(
                select(
                    WarehouseSnapshot.nm_id,
                    WarehouseSnapshot.vendor_code,
                    WarehouseSnapshot.subject_name,
                    WarehouseSnapshot.brand,
                    WarehouseSnapshot.barcode,
                    WarehouseSnapshot.tech_size,
                ).where(
                    WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                    WarehouseSnapshot.nm_id > 0,
                ).distinct()
            )
            for nm_id, vc, subj, brand, bc, tech in meta_rows.all():
                nm_to_meta.setdefault(
                    int(nm_id),
                    {
                        "vendorCode": str(vc or ""),
                        "subjectName": str(subj or ""),
                        "brand": str(brand or ""),
                        "barcode": str(bc or ""),
                        "techSize": str(tech or ""),
                    },
                )

        if not barcode_to_nm:
            logger.info(
                "FBS sync: no barcode→nm_id map for spreadsheet={}, skipped",
                spreadsheet_id,
            )
            return []

        fbs_svc = SellerStocksService(api_key=wb_api_key, max_retry_wait_seconds=30)
        fbs_by_nm = await fbs_svc.get_stocks_by_nm(barcode_to_nm)
        if not fbs_by_nm:
            return []

        rows: list[dict] = []
        for nm_id, qty in fbs_by_nm.items():
            if int(qty) <= 0:
                continue
            meta = nm_to_meta.get(int(nm_id), {})
            rows.append(
                {
                    "nmId": int(nm_id),
                    "vendorCode": meta.get("vendorCode", ""),
                    "subjectName": meta.get("subjectName", ""),
                    "warehouseName": FBS_WAREHOUSE_NAME,
                    "quantity": int(qty),
                    "volume": 0.0,
                    "techSize": meta.get("techSize", ""),
                    "brand": meta.get("brand", ""),
                    "size": "",
                    "sa": "",
                    "barcode": meta.get("barcode", ""),
                }
            )
        total = sum(r["quantity"] for r in rows)
        logger.info(
            "FBS sync: spreadsheet={} added {} rows, total qty={}",
            spreadsheet_id,
            len(rows),
            total,
        )
        return rows
    except Exception as exc:
        logger.warning(f"FBS sync skipped (non-critical): {exc}")
        return []
