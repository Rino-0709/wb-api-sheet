"""
DB-first bootstrap for a user spreadsheet.

This script no longer writes raw WB data directly into Google Sheets.
Instead it:
1. Syncs WB data into PostgreSQL caches
2. Rebuilds DB-backed analytical sheets

Usage:
    python -m scripts.fill_wb_data <spreadsheet_id>
    python -m scripts.fill_wb_data <spreadsheet_id> <wb_api_key>
"""

from __future__ import annotations

import asyncio
import sys
from datetime import date, timedelta

sys.path.insert(0, ".")

from loguru import logger

from config import settings
from services.sheets.master_builder import MasterSheetBuilder
from services.storage.ad_campaigns_sync import sync_ad_campaigns_period_to_db
from services.storage.feedbacks_sync import sync_feedbacks_to_db
from services.storage.funnel_sync import sync_funnel_period_to_db
from services.storage.warehouses_sync import sync_warehouse_snapshot_to_db
from utils.date_utils import msk_today

_DAYS = 90


async def main(spreadsheet_id: str, api_key: str) -> None:
    date_to = msk_today()
    date_from = date_to - timedelta(days=_DAYS - 1)

    logger.info(f"Spreadsheet : {spreadsheet_id}")
    logger.info(f"Period      : {date_from} -> {date_to}")

    await sync_funnel_period_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=api_key,
        date_from=date_from,
        date_to=date_to,
    )
    await sync_ad_campaigns_period_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=api_key,
        date_from=date_from,
        date_to=date_to,
    )
    await sync_warehouse_snapshot_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=api_key,
        report_date=date_to,
    )
    await sync_feedbacks_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=api_key,
    )

    builder = MasterSheetBuilder()
    builder._set_keys(api_key)
    builder._current_spreadsheet_id = spreadsheet_id

    info = await builder._run_sync(
        builder._svc.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets.properties",
        ).execute
    )
    sheet_ids = {
        sheet["properties"]["title"]: sheet["properties"]["sheetId"]
        for sheet in info.get("sheets", [])
    }

    articles_sheet_id = sheet_ids.get("Мои товары") or sheet_ids.get("Артикулы")
    if articles_sheet_id:
        await builder._create_articles_sheet(spreadsheet_id, articles_sheet_id)
    if "РНП по кабинету" in sheet_ids:
        await builder._create_rnp_store_sheet(spreadsheet_id, sheet_ids["РНП по кабинету"], date_from, date_to)
    if "РНП по SKU" in sheet_ids:
        await builder._rebuild_rnp_sku(spreadsheet_id, date_from=date_from, date_to=date_to)
    if "РНП по склейке" in sheet_ids:
        await builder._create_rnp_cluster_sheet(spreadsheet_id, sheet_ids["РНП по склейке"], date_from, date_to)

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print(f"\nDone. Open: {url}\n")


if __name__ == "__main__":
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        print("ERROR: pass the target spreadsheet ID as the first argument")
        sys.exit(1)
    sid = sys.argv[1].strip()
    api_key = sys.argv[2] if len(sys.argv) > 2 else settings.wb_test_api_key
    if not api_key:
        print("ERROR: set WB_TEST_API_KEY in .env or pass as second argument")
        sys.exit(1)
    asyncio.run(main(sid, api_key))
