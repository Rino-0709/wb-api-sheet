from __future__ import annotations

from datetime import date, timedelta

from loguru import logger
from sqlalchemy import text

from database.engine import engine
from services.storage.orders_raw_db import OrdersRawDbService
from services.wildberries.order_events import OrderEventsService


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


async def sync_order_events_period_to_db(
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
    *,
    max_retry_wait_seconds: float | None = None,
) -> int:
    db = OrdersRawDbService()
    await db.ensure_tables()

    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    service = OrderEventsService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
    )

    total_days = (date_to - date_from).days + 1
    if total_days <= 14:
        logger.info(
            f"Syncing raw order events to PostgreSQL for {spreadsheet_id}: "
            f"{date_from.isoformat()} -> {date_to.isoformat()} using fast range mode"
        )
        rows = await service.fetch_range_fast(date_from, date_to)
        total_rows = await db.upsert_rows(
            spreadsheet_id=spreadsheet_id,
            rows=rows,
            telegram_id=telegram_id,
        )
    else:
        total_rows = 0
        day = date_from
        while day <= date_to:
            logger.info(
                f"Syncing raw order events to PostgreSQL for {spreadsheet_id}: {day.isoformat()}"
            )
            rows = await service.fetch_day(day)
            written = await db.upsert_rows(
                spreadsheet_id=spreadsheet_id,
                rows=rows,
                telegram_id=telegram_id,
            )
            total_rows += written
            logger.info(
                f"Raw order events synced for {day.isoformat()}: fetched={len(rows)}, written={written}"
            )
            day += timedelta(days=1)

    logger.success(f"Raw order events PostgreSQL sync complete: {total_rows} rows")
    return total_rows


async def sync_order_events_day_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    day: date,
    max_retry_wait_seconds: float | None = None,
) -> int:
    """Persist exactly one order day using one WB flag=1 request."""
    db = OrdersRawDbService()
    await db.ensure_tables()
    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    rows = await OrderEventsService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
    ).fetch_day(day)
    written = await db.upsert_rows(
        spreadsheet_id=spreadsheet_id,
        rows=rows,
        telegram_id=telegram_id,
    )
    logger.info(
        f"Raw order events synced for {day.isoformat()}: "
        f"fetched={len(rows)}, written={written}"
    )
    return written


async def sync_order_events_page_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
    cursor: str,
    max_retry_wait_seconds: float | None = None,
    retain_all_changes: bool = False,
) -> dict[str, int | str | None]:
    """Persist one orders page so Basic-token pagination can span scheduler ticks."""
    db = OrdersRawDbService()
    await db.ensure_tables()
    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    service = OrderEventsService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
    )
    rows, next_cursor, response_rows = await service.fetch_range_page(
        cursor=cursor,
        date_from=date_from,
        date_to=date_to,
        retain_all_changes=retain_all_changes,
    )
    written = await db.upsert_rows(
        spreadsheet_id=spreadsheet_id,
        rows=rows,
        telegram_id=telegram_id,
    )
    return {
        "rows_written": written,
        "response_rows": response_rows,
        "next_cursor": next_cursor,
    }
