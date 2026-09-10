from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from sqlalchemy import select

from config import settings
from api.deps import build_sheet_api_key
from database.models import UserSheet
from database.session import get_session
from services.sheets.drive import DriveService
from services.sheets.service_config import SpreadsheetServiceConfigService
from utils.encryption import encrypt_key


def _template_spreadsheet_id() -> str:
    return settings.client_starter_spreadsheet_id.strip()


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create/register a client spreadsheet without the bot flow.",
    )
    parser.add_argument("--telegram-id", type=int, required=True)
    parser.add_argument("--wb-api-key", required=True)
    parser.add_argument("--title", default="")
    args = parser.parse_args()

    template_spreadsheet_id = _template_spreadsheet_id()
    if not template_spreadsheet_id:
        raise RuntimeError(
            "Set CLIENT_STARTER_SPREADSHEET_ID in .env first."
        )

    telegram_id = args.telegram_id
    encrypted_key = encrypt_key(args.wb_api_key)
    title = args.title.strip() or f"WB Statistic — {telegram_id}"

    async with get_session() as session:
        existing = (
            await session.execute(select(UserSheet).where(UserSheet.telegram_id == telegram_id))
        ).scalar_one_or_none()

    if existing and existing.spreadsheet_id:
        logger.info(f"User {telegram_id} already has spreadsheet {existing.spreadsheet_id}")
        async with get_session() as session:
            current = (
                await session.execute(select(UserSheet).where(UserSheet.telegram_id == telegram_id))
            ).scalar_one()
            current.wb_api_key_encrypted = encrypted_key
            current.is_active = True
        if settings.sheets_api_base_url:
            await SpreadsheetServiceConfigService().ensure_config(
                spreadsheet_id=existing.spreadsheet_id,
                api_base_url=settings.sheets_api_base_url,
                api_key=build_sheet_api_key(existing.spreadsheet_id),
                telegram_id=telegram_id,
            )
        print(existing.spreadsheet_url or f"https://docs.google.com/spreadsheets/d/{existing.spreadsheet_id}/edit")
        return

    drive = DriveService()
    spreadsheet_id = await drive.copy_template(
        template_spreadsheet_id=template_spreadsheet_id,
        new_title=title,
    )
    await drive.prepare_client_copy(spreadsheet_id)
    sheet_url = await drive.make_public_view(spreadsheet_id)
    if settings.sheets_api_base_url:
        await SpreadsheetServiceConfigService().ensure_config(
            spreadsheet_id=spreadsheet_id,
            api_base_url=settings.sheets_api_base_url,
            api_key=build_sheet_api_key(spreadsheet_id),
            telegram_id=telegram_id,
        )

    async with get_session() as session:
        session.add(
            UserSheet(
                telegram_id=telegram_id,
                spreadsheet_id=spreadsheet_id,
                spreadsheet_url=sheet_url,
                wb_api_key_encrypted=encrypted_key,
                is_active=True,
                update_offset_minutes=telegram_id % 1440,
            )
        )

    print(f"Spreadsheet ID: {spreadsheet_id}")
    print(f"URL: {sheet_url}")


if __name__ == "__main__":
    asyncio.run(main())
