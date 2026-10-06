"""Repair one active cabinet's SPP history, reusing durable scheduler pagination.

Run outside the automatic nightly window. No tokens on the command line. The
default is read-only; --apply queues/resumes only orders, never other WB streams.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import date
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select

from database.models import ClientAccount, ClientStatus, FunnelDaily, UserSheet
from database.session import get_session
from services import backfill_coordinator as coordinator, nightly_window
from services.storage.funnel_db import FunnelDbService


async def repair(cabinet_id: int, expected_sheet: str, apply: bool) -> None:
    async with get_session() as session:
        cabinet = await session.get(UserSheet, cabinet_id)
        if cabinet is None or cabinet.spreadsheet_id != expected_sheet or not cabinet.is_active:
            raise RuntimeError("Cabinet binding changed or is inactive")
        client = await session.get(ClientAccount, cabinet.client_id)
        if client.status != ClientStatus.ACTIVE:
            raise RuntimeError("Only ACTIVE cabinets can be repaired manually; onboarding uses its scheduler")
        start, end = (await session.execute(select(func.min(FunnelDaily.report_date), func.max(FunnelDaily.report_date))
                     .where(FunnelDaily.spreadsheet_id == expected_sheet))).one()
    if not start or not end:
        raise RuntimeError("No funnel history to repair")
    if nightly_window.is_open() or await coordinator._has_running_primary_sync_job(client.id):
        raise RuntimeError("Wait until automatic updates finish")
    progress = await coordinator._get_progress(client.id, coordinator.STREAM_ORDERS_RAW)
    checkpoint = dict(progress.checkpoint_json or {}) if progress else {}
    print(json.dumps({"cabinet_id": cabinet_id, "spreadsheet_id": expected_sheet,
                      "start": str(start), "end": str(end), "apply": apply}), flush=True)
    if not apply:
        return
    if not checkpoint.get("spp_repair"):
        if (progress and not coordinator._progress_done(progress)
                and checkpoint.get("orders_mode") == coordinator._ORDERS_SPP_MODE):
            raise RuntimeError("Orders stream is already in progress; do not replace its cursor")
        checkpoint = coordinator._default_checkpoint(60)
        checkpoint.update(target_date_from=start.isoformat(), target_date_to=end.isoformat(),
                          initial_history=False, request_scope=uuid4().hex,
                          orders_mode=coordinator._ORDERS_SPP_MODE, spp_repair=True)
        await coordinator._set_progress(client_id=client.id, stream_key=coordinator.STREAM_ORDERS_RAW,
            cursor_date=start, cursor_text=None, checkpoint_json=checkpoint)
    state = await coordinator._load_client_state(cabinet_id)
    if state is None or state[:2] != (client.id, expected_sheet):
        raise RuntimeError("Cabinet binding changed")
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        if nightly_window.is_open():
            raise RuntimeError("Nightly window started; saved cursor can be resumed later")
        progress = await coordinator._get_progress(client.id, coordinator.STREAM_ORDERS_RAW)
        checkpoint = dict(progress.checkpoint_json)
        if coordinator._progress_done(progress):
            break
        wait = max(0, float(checkpoint.get("next_allowed_at") or 0) - time.time())
        if wait:
            await asyncio.sleep(min(wait + 0.2, 60))
            continue
        await coordinator._process_orders_raw(client.id, coordinator.STREAM_ORDERS_RAW, expected_sheet, state[2],
            date.fromisoformat(checkpoint["target_date_from"]), date.fromisoformat(checkpoint["target_date_to"]))
        progress = await coordinator._get_progress(client.id, coordinator.STREAM_ORDERS_RAW)
        updated = dict(progress.checkpoint_json)
        print(json.dumps({"status": updated["status"], "page_rows": updated.get("last_rows_written"),
                          "cursor": progress.cursor_text}), flush=True)
    else:
        raise RuntimeError("Repair time budget reached; resume with the same command")
    await FunnelDbService().refresh_spp_from_orders(expected_sheet)
    # Refresh the existing selected reports only, without fetching WB or changing selectors.
    from api.endpoints.sheets import refresh_rnp_cluster_sheet_for_spreadsheet, refresh_rnp_sku_sheet_for_spreadsheet
    await refresh_rnp_cluster_sheet_for_spreadsheet(expected_sheet)
    await refresh_rnp_sku_sheet_for_spreadsheet(expected_sheet)
    print(json.dumps({"completed": True, "spreadsheet_id": expected_sheet}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cabinet-id", type=int, required=True)
    parser.add_argument("--expected-sheet", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    asyncio.run(repair(args.cabinet_id, args.expected_sheet, args.apply))
