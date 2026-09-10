from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from sqlalchemy import func, select

from config import settings
from database.models import FunnelDaily
from database.session import get_session
from services.sheets.auth import get_sheets_service
from utils.date_utils import msk_today


DEFAULT_SPREADSHEET_ID = settings.master_template_spreadsheet_id
MY_PRODUCTS_TITLE = "Мои товары"
FIRST_DATA_ROW = 4
NM_ID_COL_IN_RANGE = 7  # A:P, zero-based H
ACTIVE_COL = "P"


async def _run_sync(func):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, func)


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() not in {"", "false", "ложь", "нет", "0", "no"}


async def _latest_funnel_date(spreadsheet_id: str) -> date:
    async with get_session() as session:
        result = await session.execute(
            select(func.max(FunnelDaily.report_date)).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date <= msk_today(),
            )
        )
        value = result.scalar_one_or_none()
    return value or msk_today()


async def _bought_nm_ids(spreadsheet_id: str, date_from: date, date_to: date) -> set[int]:
    async with get_session() as session:
        result = await session.execute(
            select(FunnelDaily.nm_id).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date >= date_from,
                FunnelDaily.report_date <= date_to,
                FunnelDaily.buyout_count > 0,
            )
        )
        return {int(value) for value in result.scalars().all() if int(value or 0) > 0}


async def main(spreadsheet_id: str = DEFAULT_SPREADSHEET_ID, days: int = 30) -> None:
    if not spreadsheet_id:
        raise SystemExit("spreadsheet id is required")

    latest_date = await _latest_funnel_date(spreadsheet_id)
    date_from = latest_date - timedelta(days=max(days, 1) - 1)
    bought = await _bought_nm_ids(spreadsheet_id, date_from, latest_date)
    service = get_sheets_service()

    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{MY_PRODUCTS_TITLE}'!A{FIRST_DATA_ROW}:P",
            valueRenderOption="UNFORMATTED_VALUE",
        ).execute
    )
    rows = result.get("values") or []
    active_values: list[list[bool | str]] = []
    disabled = 0
    kept = 0

    for row in rows:
        nm_id = 0
        if len(row) > NM_ID_COL_IN_RANGE and str(row[NM_ID_COL_IN_RANGE]).strip():
            try:
                nm_id = int(float(str(row[NM_ID_COL_IN_RANGE]).strip()))
            except ValueError:
                nm_id = 0
        if nm_id <= 0:
            active_values.append([""])
            continue

        current = _bool_value(row[15]) if len(row) > 15 else True
        next_active = bool(current and nm_id in bought)
        if current and not next_active:
            disabled += 1
        if next_active:
            kept += 1
        active_values.append([next_active])

    if active_values:
        await _run_sync(
            service.spreadsheets().values().update(
                spreadsheetId=spreadsheet_id,
                range=f"'{MY_PRODUCTS_TITLE}'!{ACTIVE_COL}{FIRST_DATA_ROW}:{ACTIVE_COL}{FIRST_DATA_ROW + len(active_values) - 1}",
                valueInputOption="USER_ENTERED",
                body={"values": active_values},
            ).execute
        )

    logger.success(
        f"Updated '{MY_PRODUCTS_TITLE}' active flags: kept={kept}, disabled={disabled}, "
        f"period={date_from}..{latest_date}"
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Disable products without buyouts during the last N funnel days.")
    parser.add_argument("--spreadsheet-id", default=DEFAULT_SPREADSHEET_ID)
    parser.add_argument("--days", type=int, default=30)
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    asyncio.run(main(spreadsheet_id=args.spreadsheet_id, days=args.days))
