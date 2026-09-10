from __future__ import annotations

from datetime import date

from sqlalchemy import text

from database.engine import engine
from services.storage.paid_storage_db import PaidStorageDbService
from services.wildberries.paid_storage import PaidStorageService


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


async def sync_paid_storage_period_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
    max_retry_wait_seconds: float | None = None,
    poll_interval_seconds: float = 5.0,
    max_polls: int = 120,
) -> tuple[str, int]:
    db = PaidStorageDbService()
    await db.ensure_tables()

    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    service = PaidStorageService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
    )
    rows = await service.fetch(
        date_from=date_from,
        date_to=date_to,
        poll_interval_seconds=poll_interval_seconds,
        max_polls=max_polls,
    )
    saved = await db.replace_period(
        spreadsheet_id=spreadsheet_id,
        date_from=date_from,
        date_to=date_to,
        rows=rows,
        telegram_id=telegram_id,
    )
    # task id is not returned by fetch(), so create a matching summary string for callers
    return "completed", saved
