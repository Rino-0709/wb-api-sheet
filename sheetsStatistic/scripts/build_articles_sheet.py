"""
Create or recreate the 'Мои товары' sheet in an existing spreadsheet.

Usage:
    python scripts/build_articles_sheet.py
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


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the 'Мои товары' sheet.")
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

    logger.info(f"Building 'Мои товары' in spreadsheet {spreadsheet_id}")

    builder = MasterSheetBuilder()
    meta = await builder._run_sync(
        builder._svc.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title))",
        ).execute
    )
    existing: dict[str, int] = {
        s["properties"]["title"]: s["properties"]["sheetId"]
        for s in meta["sheets"]
    }

    if "Мои товары" not in existing and "Артикулы" in existing:
        sheet_id = existing["Артикулы"]
        await builder._run_sync(
            builder._svc.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={
                    "requests": [
                        {
                            "updateSheetProperties": {
                                "properties": {"sheetId": sheet_id, "title": "Мои товары"},
                                "fields": "title",
                            }
                        }
                    ]
                },
            ).execute
        )
        logger.info("Renamed legacy sheet 'Артикулы' -> 'Мои товары'")
    elif "Мои товары" not in existing:
        result = await builder._run_sync(
            builder._svc.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={
                    "requests": [
                        {
                            "addSheet": {
                                "properties": {
                                    "title": "Мои товары",
                                    "index": SHEET_NAMES.index("Мои товары"),
                                    "gridProperties": {"rowCount": 2502, "columnCount": 33},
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
        sheet_id = existing["Мои товары"]
        logger.info(f"Sheet already exists (sheetId={sheet_id}) - rebuilding contents")

    await builder._create_articles_sheet(spreadsheet_id, sheet_id)

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 62)
    print("'Мои товары' ready!")
    print(f"    URL : {url}")
    print("=" * 62)


if __name__ == "__main__":
    asyncio.run(main())
