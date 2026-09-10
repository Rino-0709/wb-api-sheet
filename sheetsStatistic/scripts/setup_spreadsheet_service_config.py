from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from api.deps import build_sheet_api_key
from services.sheets.service_config import SpreadsheetServiceConfigService


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Write hidden Apps Script config sheet into an existing spreadsheet.",
    )
    parser.add_argument("--spreadsheet-id", required=True)
    parser.add_argument("--telegram-id", type=int, default=None)
    parser.add_argument(
        "--api-base-url",
        default="",
        help="Public backend URL for Apps Script, overrides SHEETS_API_BASE_URL.",
    )
    args = parser.parse_args()

    api_base_url = (args.api_base_url or settings.sheets_api_base_url or "").strip()
    if not api_base_url:
        raise RuntimeError("SHEETS_API_BASE_URL is empty in .env and --api-base-url was not provided")

    await SpreadsheetServiceConfigService().ensure_config(
        spreadsheet_id=args.spreadsheet_id,
        api_base_url=api_base_url,
        api_key=build_sheet_api_key(args.spreadsheet_id),
        telegram_id=args.telegram_id,
    )
    print(f"Configured __service_config in spreadsheet {args.spreadsheet_id}")


if __name__ == "__main__":
    asyncio.run(main())
