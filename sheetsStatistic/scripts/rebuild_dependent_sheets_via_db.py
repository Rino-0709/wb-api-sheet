"""
Rebuild DB-backed dependent sheets without requiring the raw funnel sheet.

Usage:
    python scripts/rebuild_dependent_sheets_via_db.py
    python scripts/rebuild_dependent_sheets_via_db.py --date-from 2026-04-01 --date-to 2026-04-19
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.sheets.master_builder import SHEET_NAMES, MasterSheetBuilder

ARTICLES_SHEET = "\u041c\u043e\u0438 \u0442\u043e\u0432\u0430\u0440\u044b"
RNP_SKU_SHEET = "\u0420\u041d\u041f \u043f\u043e SKU"
RNP_CLUSTER_SHEET = "\u0420\u041d\u041f \u043f\u043e \u0441\u043a\u043b\u0435\u0439\u043a\u0435"
FEEDBACKS_SHEET = "\u041e\u0442\u0437\u044b\u0432\u044b"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync funnel data to PostgreSQL and rebuild dependent sheets."
    )
    parser.add_argument("--date-from", type=date.fromisoformat, default=None)
    parser.add_argument("--date-to", type=date.fromisoformat, default=None)
    return parser.parse_args()


async def _ensure_sheet(
    builder: MasterSheetBuilder,
    spreadsheet_id: str,
    existing: dict[str, int],
    title: str,
    row_count: int,
    column_count: int,
) -> int:
    if title in existing:
        return existing[title]

    result = await builder._run_sync(
        builder._svc.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "addSheet": {
                            "properties": {
                                "title": title,
                                "index": SHEET_NAMES.index(title),
                                "gridProperties": {
                                    "rowCount": row_count,
                                    "columnCount": column_count,
                                },
                            }
                        }
                    }
                ]
            },
        ).execute
    )
    sheet_id: int = result["replies"][0]["addSheet"]["properties"]["sheetId"]
    existing[title] = sheet_id
    logger.info(f"Created sheet '{title}' (sheetId={sheet_id})")
    return sheet_id


async def main() -> None:
    args = _parse_args()
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error(
            "MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env. "
            "Run build_master_sheet.py first to create the spreadsheet."
        )
        sys.exit(1)
    builder = MasterSheetBuilder()

    meta = await builder._run_sync(
        builder._svc.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title))",
        ).execute
    )
    existing: dict[str, int] = {
        sheet["properties"]["title"]: sheet["properties"]["sheetId"]
        for sheet in meta["sheets"]
    }

    articles_sheet_id = await _ensure_sheet(
        builder, spreadsheet_id, existing, ARTICLES_SHEET, row_count=5000, column_count=33
    )
    rnp_sku_sheet_id = await _ensure_sheet(
        builder, spreadsheet_id, existing, RNP_SKU_SHEET, row_count=5000, column_count=40
    )
    rnp_cluster_sheet_id = await _ensure_sheet(
        builder, spreadsheet_id, existing, RNP_CLUSTER_SHEET, row_count=2000, column_count=60
    )
    feedbacks_sheet_id = await _ensure_sheet(
        builder, spreadsheet_id, existing, FEEDBACKS_SHEET, row_count=15000, column_count=30
    )

    if args.date_from and args.date_to:
        date_from = args.date_from
        date_to = args.date_to
    else:
        date_from, date_to = await builder._read_date_config(spreadsheet_id)

    logger.info(f"Rebuilding DB-backed sheets for range {date_from} -> {date_to}")

    await builder._create_articles_sheet(spreadsheet_id, articles_sheet_id)
    await builder._rebuild_rnp_sku(spreadsheet_id, date_from=date_from, date_to=date_to)
    await builder._create_rnp_cluster_sheet(
        spreadsheet_id, rnp_cluster_sheet_id, date_from, date_to
    )
    await builder._create_feedbacks_sheet(spreadsheet_id, feedbacks_sheet_id)

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 62)
    print("Dependent DB-backed sheets rebuilt successfully!")
    print(f"    URL : {url}")
    print("=" * 62)


if __name__ == "__main__":
    asyncio.run(main())
