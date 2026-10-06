"""Nightly job: pull WB tariff catalogue once and push it to every
active spreadsheet's hidden 'Тарифы и комиссии WB' tab.

Tariffs are global (not per-seller), so we hit the API once with the
service-level test API key and reuse the cached snapshot for every
client. If the test key is missing the job logs a warning and exits.

After each spreadsheet's tariff tab is rebuilt, we also re-apply the
UNIT-экономика formulas/dropdowns so newly-added warehouses or product
categories are picked up automatically (the formulas anchor onto fixed
row ranges that need to grow alongside the tariff cache).
"""

from __future__ import annotations

import datetime as dt

from loguru import logger
from sqlalchemy import select

from config import settings
from database.models import UserSheet
from database.session import get_session
from scripts._apply_unit_dropdowns import main as apply_unit_dropdowns
from scripts.build_wb_tariffs_sheet import main as build_wb_tariffs_sheet
from services.storage.wb_tariffs_sync import sync_wb_tariffs
from utils.date_utils import msk_today


async def run_wb_tariffs_nightly() -> None:
    # Also guard stale scheduled jobs and direct calls, before any API/DB work.
    if settings.reduced_service_mode:
        logger.info("Reduced mode: WB tariff catalogue is unused; refresh disabled")
        return
    api_key = (settings.wb_test_api_key or "").strip()
    if not api_key:
        logger.warning("WB tariffs nightly: WB_TEST_API_KEY is not set, skipping")
        return

    today = msk_today()
    logger.info(f"=== WB tariffs nightly: fetching catalogue for {today} ===")
    counts = await sync_wb_tariffs(api_key, on_date=today)
    logger.info(f"WB tariffs nightly: cached {counts}")

    # Push to every active client's spreadsheet.
    async with get_session() as session:
        result = await session.execute(
            select(UserSheet.spreadsheet_id).where(
                UserSheet.is_active.is_(True),
                UserSheet.spreadsheet_id.is_not(None),
            )
        )
        spreadsheet_ids = [row[0] for row in result.all() if row[0]]

    # The test spreadsheet from .env is also a target — it usually isn't
    # in UserSheet but the user expects to see fresh tariffs there.
    test_sid = (settings.wb_test_spreadsheet_id or "").strip()
    if test_sid and test_sid not in spreadsheet_ids:
        spreadsheet_ids.append(test_sid)

    if not spreadsheet_ids:
        logger.info("WB tariffs nightly: no active spreadsheets to update")
        return

    tariff_ok = 0
    tariff_fail = 0
    unit_ok = 0
    unit_fail = 0
    for sid in spreadsheet_ids:
        try:
            await build_wb_tariffs_sheet(sid)
            tariff_ok += 1
        except Exception as exc:
            tariff_fail += 1
            logger.warning(
                f"WB tariffs nightly: tariff rebuild failed for {sid}: {exc}"
            )
            continue  # don't try to refresh UNIT if tariffs failed

        # After tariffs are fresh, re-anchor UNIT-экономика formulas /
        # validations against the new row counts. Failure here is
        # non-fatal: tariffs themselves are still up to date.
        try:
            await apply_unit_dropdowns(sid)
            unit_ok += 1
        except Exception as exc:
            unit_fail += 1
            logger.warning(
                f"WB tariffs nightly: UNIT refresh failed for {sid}: {exc}"
            )

    logger.info(
        f"WB tariffs nightly: tariffs {tariff_ok}/{len(spreadsheet_ids)} OK "
        f"({tariff_fail} failures); UNIT {unit_ok}/{len(spreadsheet_ids)} OK "
        f"({unit_fail} failures)"
    )
