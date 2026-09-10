"""
Create or refresh the 'РНП по склейке' sheet in an existing spreadsheet.

Usage:
    python scripts/build_rnp_cluster_sheet.py
"""

from __future__ import annotations

import asyncio
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.sheets.master_builder import SHEET_NAMES, MasterSheetBuilder

SHEET_TITLE = "РНП по склейке"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the 'РНП по склейке' sheet.")
    parser.add_argument("--spreadsheet-id", default=None)
    return parser.parse_args()


async def main() -> None:
    args = _parse_args()
    spreadsheet_id = args.spreadsheet_id or settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error(
            "MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env. "
            "Run build_master_sheet.py first to create the spreadsheet."
        )
        sys.exit(1)

    logger.info(f"Building '{SHEET_TITLE}' in spreadsheet {spreadsheet_id}")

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

    if SHEET_TITLE not in existing:
        result = await builder._run_sync(
            builder._svc.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={
                    "requests": [
                        {
                            "addSheet": {
                                "properties": {
                                    "title": SHEET_TITLE,
                                    "index": SHEET_NAMES.index(SHEET_TITLE),
                                    "gridProperties": {"rowCount": 2000, "columnCount": 60},
                                }
                            }
                        }
                    ]
                },
            ).execute
        )
        sheet_id: int = result["replies"][0]["addSheet"]["properties"]["sheetId"]
        logger.info(f"Sheet created (sheetId={sheet_id})")
    else:
        sheet_id = existing[SHEET_TITLE]
        logger.info(f"Sheet already exists (sheetId={sheet_id}) - rebuilding contents")

    date_from, date_to = await builder._read_date_config(spreadsheet_id)
    await builder._create_rnp_cluster_sheet(spreadsheet_id, sheet_id, date_from, date_to)

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 62)
    print(f"'{SHEET_TITLE}' ready!")
    print(f"    URL : {url}")
    print("=" * 62)


if __name__ == "__main__":
    asyncio.run(main())
