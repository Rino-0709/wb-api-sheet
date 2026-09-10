from __future__ import annotations

from datetime import date, timedelta

from loguru import logger
from sqlalchemy import text

from database.engine import engine
from services.storage.sales_raw_db import SalesRawDbService
from services.wildberries.sale_events import SaleEventsService


async def resolve_telegram_id_by_spreadsheet(spreadsheet_id: str) -> int | None:
    query = text(
        "select ca.legacy_telegram_id "
        "from client_spreadsheet cs "
        "join client_account ca on ca.id = cs.client_id "
        "where cs.spreadsheet_id = :spreadsheet_id "
        "limit 1"
    )
    async with engine.connect() as conn:
        row = (await conn.execute(query, {"spreadsheet_id": spreadsheet_id})).first()
    if not row or row[0] is None:
        return None
    return int(row[0])


async def sync_sale_events_period_to_db(
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
    *,
    max_retry_wait_seconds: float | None = None,
) -> int:
    db = SalesRawDbService()
    await db.ensure_tables()

    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    service = SaleEventsService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
    )

    # For sales heatmaps we prefer day-by-day persistence:
    # even if WB rate-limits or the sync is interrupted, already fetched days stay in DB.
    total_rows = 0
    day = date_from
    while day <= date_to:
        logger.info(
            f"Syncing raw sale events to PostgreSQL for {spreadsheet_id}: {day.isoformat()}"
        )
        rows = await service.fetch_day(day)
        written = await db.upsert_rows(
            spreadsheet_id=spreadsheet_id,
            rows=rows,
            telegram_id=telegram_id,
        )
        total_rows += written
        logger.info(
            f"Raw sale events synced for {day.isoformat()}: fetched={len(rows)}, written={written}"
        )
        day += timedelta(days=1)

    logger.success(f"Raw sale events PostgreSQL sync complete: {total_rows} rows")
    return total_rows
