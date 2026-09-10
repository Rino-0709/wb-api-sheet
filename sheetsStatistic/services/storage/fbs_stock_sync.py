"""Sync FBS (seller warehouse) stocks to DB daily."""
from __future__ import annotations

from datetime import date
from typing import Any

from loguru import logger
from sqlalchemy import delete, insert, select, distinct

from config import settings
from database.engine import create_tables
from database.models import FbsStockDaily, PaidStorageDaily
from database.session import get_session
from services.wildberries.seller_stocks import SellerStocksService


async def sync_fbs_stocks_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    report_date: date,
) -> int:
    """Fetch current FBS stocks and save as a daily snapshot."""
    await create_tables()

    # Get chrt_id → nm_id mapping from paid_storage_daily
    async with get_session() as session:
        chrt_result = await session.execute(
            select(
                distinct(PaidStorageDaily.chrt_id),
                PaidStorageDaily.nm_id,
            ).where(
                PaidStorageDaily.spreadsheet_id == spreadsheet_id,
                PaidStorageDaily.chrt_id > 0,
            )
        )
        chrt_to_nm: dict[int, int] = {int(row[0]): int(row[1]) for row in chrt_result.all()}

    if not chrt_to_nm:
        logger.info("fbs_stock_sync: no chrt_id mapping available, skipping")
        return 0

    # Fetch FBS stocks
    try:
        fbs_svc = SellerStocksService(api_key=wb_api_key, max_retry_wait_seconds=60)
        fbs_by_nm = await fbs_svc.get_all_fbs_stocks(list(chrt_to_nm.keys()), chrt_to_nm)
    except Exception as exc:
        logger.warning(f"fbs_stock_sync: fetch failed: {exc}")
        return 0

    if not fbs_by_nm:
        logger.info("fbs_stock_sync: no FBS stocks found")
        return 0

    # Save to DB (replace existing for this date)
    async with get_session() as session:
        await session.execute(
            delete(FbsStockDaily).where(
                FbsStockDaily.spreadsheet_id == spreadsheet_id,
                FbsStockDaily.report_date == report_date,
            )
        )
        rows = [
            {
                "spreadsheet_id": spreadsheet_id,
                "report_date": report_date,
                "nm_id": nm_id,
                "amount": amount,
            }
            for nm_id, amount in fbs_by_nm.items()
            if amount > 0
        ]
        if rows:
            await session.execute(insert(FbsStockDaily).values(rows))

    logger.info(f"fbs_stock_sync: saved {len(rows)} FBS stock rows for {report_date}")
    return len(rows)


async def get_fbs_stock_for_nm(
    spreadsheet_id: str,
    nm_id: int,
    date_from: date,
    date_to: date,
) -> dict[str, int]:
    """Get daily FBS stock for a specific nm_id. Returns {date_iso: amount}."""
    async with get_session() as session:
        result = await session.execute(
            select(FbsStockDaily.report_date, FbsStockDaily.amount).where(
                FbsStockDaily.spreadsheet_id == spreadsheet_id,
                FbsStockDaily.nm_id == nm_id,
                FbsStockDaily.report_date >= date_from,
                FbsStockDaily.report_date <= date_to,
            )
        )
        return {row[0].isoformat(): int(row[1]) for row in result.all()}
