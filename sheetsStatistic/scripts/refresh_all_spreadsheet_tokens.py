from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from api.deps import build_sheet_api_key
from config import settings
from database.models import UserSheet
from database.session import get_session
from services.sheets.service_config import SpreadsheetServiceConfigService


async def main() -> None:
    api_base_url = settings.sheets_api_base_url.strip()
    if not api_base_url:
        raise RuntimeError("SHEETS_API_BASE_URL is empty")

    async with get_session() as session:
        rows = (
            await session.execute(
                select(
                    UserSheet.spreadsheet_id,
                    UserSheet.telegram_id,
                ).where(UserSheet.spreadsheet_id.is_not(None))
            )
        ).all()

    service = SpreadsheetServiceConfigService()
    updated = 0
    failed = 0
    for spreadsheet_id, telegram_id in rows:
        if not spreadsheet_id:
            continue
        try:
            await service.ensure_config(
                spreadsheet_id=spreadsheet_id,
                api_base_url=api_base_url,
                api_key=build_sheet_api_key(spreadsheet_id),
                telegram_id=telegram_id,
            )
            updated += 1
            print(f"updated {spreadsheet_id}")
        except Exception as exc:
            failed += 1
            print(f"failed {spreadsheet_id}: {type(exc).__name__}: {exc}")

    print(f"complete updated={updated} failed={failed}")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
