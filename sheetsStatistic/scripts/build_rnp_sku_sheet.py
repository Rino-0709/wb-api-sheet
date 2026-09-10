"""
Refresh 'РНП по SKU' for an existing spreadsheet.

The sheet's layout (header rows 1..5, formulas in A1/B5/D5,
column A metric labels, row groups, fonts, borders) lives in the
master template — this script does NOT recreate the tab. It just
populates dates, metric values and the warehouse list for the
currently selected SKU.

Usage:
    python scripts/build_rnp_sku_sheet.py                 # default test SID + B1
    python scripts/build_rnp_sku_sheet.py --spreadsheet-id <SID>
    python scripts/build_rnp_sku_sheet.py --spreadsheet-id <SID> --vendor-code <VC>
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.sheets.auth import get_sheets_service
from services.sheets.rnp_sku_builder import RnpSkuBuilder

SHEET_TITLE = "РНП по SKU"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rebuild 'РНП по SKU' for one SKU.")
    parser.add_argument("--spreadsheet-id", default=None)
    parser.add_argument(
        "--vendor-code",
        default=None,
        help="If omitted, reads the current selection from B1 of the sheet.",
    )
    return parser.parse_args()


async def main() -> None:
    args = _parse_args()
    spreadsheet_id = args.spreadsheet_id or settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error(
            "MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env. "
            "Pass --spreadsheet-id explicitly."
        )
        sys.exit(1)

    vendor_code = (args.vendor_code or "").strip()
    if not vendor_code:
        svc = get_sheets_service()
        loop = asyncio.get_event_loop()
        resp = await loop.run_in_executor(
            None,
            lambda: svc.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range=f"'{SHEET_TITLE}'!B1",
            ).execute(),
        )
        rows = resp.get("values", [])
        vendor_code = (str(rows[0][0]) if rows and rows[0] else "").strip()

    if not vendor_code:
        logger.error(
            f"No vendor_code provided and B1 of '{SHEET_TITLE}' is empty. "
            "Pass --vendor-code or fill B1 first."
        )
        sys.exit(1)

    logger.info(f"Rebuilding '{SHEET_TITLE}' for {spreadsheet_id} (vendor_code='{vendor_code}')")
    await RnpSkuBuilder().rebuild(spreadsheet_id, vendor_code)

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 62)
    print(f"'{SHEET_TITLE}' rebuilt for vendor_code='{vendor_code}'")
    print(f"    URL : {url}")
    print("=" * 62)


if __name__ == "__main__":
    asyncio.run(main())
