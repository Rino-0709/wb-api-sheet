from __future__ import annotations

from datetime import date

from services.storage.ad_campaigns_db import AdCampaignsDbService
from services.wildberries.ad_campaigns import AdCampaignsService, PartialAdsError


async def sync_ad_campaigns_period_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
    max_retry_wait_seconds: float | None = None,
) -> None:
    db = AdCampaignsDbService()
    await db.ensure_tables()
    try:
        rows = await AdCampaignsService(
            wb_api_key,
            max_retry_wait_seconds=max_retry_wait_seconds,
        ).fetch(date_from, date_to)
    except PartialAdsError as exc:
        if exc.rows:
            await db.upsert_partial(spreadsheet_id, exc.rows)
        raise
    await db.replace_period(
        spreadsheet_id=spreadsheet_id,
        date_from=date_from,
        date_to=date_to,
        rows=rows,
    )
