from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from loguru import logger
from sqlalchemy import outerjoin, select

from config import settings
from database.models import ClientAccount, ClientSpreadsheet, UserSheet
from database.session import get_session
from services.sheets.auth import get_sheets_service

_POLL_TASK: asyncio.Task | None = None
_STATE_CACHE: dict[str, dict[str, Any]] = {}

_RANGE_DATE = "'Дата'!B3:C3"
_RANGE_STORE = "'РНП по кабинету'!B3"
_RANGE_SKU = "'РНП по SKU'!B1:D2"
_RANGE_CLUSTER = "'РНП по склейке'!A1:B2"
_RANGE_PLANNING = "'Планирование'!AO2:AP2"
_RANGE_PLAN_FACT = "'План/Факт'!B2:C2"
_RANGE_MY_PRODUCTS_COST_INPUTS = "'Мои товары'!O4:O"


def start_selector_polling() -> None:
    global _POLL_TASK
    if _POLL_TASK and not _POLL_TASK.done():
        return
    _POLL_TASK = asyncio.create_task(_poll_loop())
    logger.info(
        "Reduced selector polling enabled "
        f"(interval={settings.reduced_selector_poll_interval_seconds}s)"
    )


async def stop_selector_polling() -> None:
    global _POLL_TASK
    if _POLL_TASK and not _POLL_TASK.done():
        _POLL_TASK.cancel()
        try:
            await _POLL_TASK
        except asyncio.CancelledError:
            pass
    _POLL_TASK = None


async def _poll_loop() -> None:
    while True:
        try:
            await _poll_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Reduced selector polling tick failed")
        await asyncio.sleep(max(5, settings.reduced_selector_poll_interval_seconds))


async def _poll_once() -> None:
    spreadsheets = await _load_active_spreadsheets()
    if not spreadsheets:
        return

    for spreadsheet_id in spreadsheets:
        await _poll_spreadsheet(spreadsheet_id)


async def _load_active_spreadsheets() -> list[str]:
    async with get_session() as session:
        join_expr = (
            outerjoin(
                UserSheet,
                ClientAccount,
                ClientAccount.legacy_telegram_id == UserSheet.telegram_id,
            )
            .outerjoin(
                ClientSpreadsheet,
                ClientSpreadsheet.client_id == ClientAccount.id,
            )
        )
        rows = await session.execute(
            select(UserSheet.spreadsheet_id).select_from(join_expr).where(
                UserSheet.is_active == True,
                UserSheet.spreadsheet_id.is_not(None),
                (
                    (ClientSpreadsheet.id.is_(None))
                    | (ClientSpreadsheet.apps_script_configured == False)
                ),
            )
        )
        return [row[0] for row in rows if row[0]]


async def _poll_spreadsheet(spreadsheet_id: str) -> None:
    from api.endpoints.sheets import (
        refresh_date_dependent_sheets_for_spreadsheet,
        refresh_plan_fact_sheet_for_spreadsheet,
        refresh_planning_sheet_for_spreadsheet,
        refresh_rnp_cluster_sheet_for_spreadsheet,
        refresh_rnp_sku_sheet_for_spreadsheet,
        refresh_rnp_store_sheet_for_spreadsheet,
    )

    service = get_sheets_service()
    response = await asyncio.to_thread(
        service.spreadsheets()
        .values()
        .batchGet(
            spreadsheetId=spreadsheet_id,
            ranges=[
                _RANGE_DATE,
                _RANGE_STORE,
                _RANGE_SKU,
                _RANGE_CLUSTER,
                _RANGE_PLANNING,
                _RANGE_PLAN_FACT,
                _RANGE_MY_PRODUCTS_COST_INPUTS,
            ],
            valueRenderOption="FORMATTED_VALUE",
        )
        .execute
    )
    state = _normalize_state(response.get("valueRanges", []))
    previous = _STATE_CACHE.get(spreadsheet_id)
    _STATE_CACHE[spreadsheet_id] = state
    if previous is None:
        return

    if state["date"] != previous["date"] and _has_non_empty(state["date"]):
        logger.info(f"Selector polling: date changed for {spreadsheet_id}")
        await refresh_date_dependent_sheets_for_spreadsheet(spreadsheet_id)

    if state["planning"] != previous["planning"] and _has_non_empty(state["planning"]):
        logger.info(f"Selector polling: planning selector changed for {spreadsheet_id}")
        await refresh_planning_sheet_for_spreadsheet(spreadsheet_id)
        await refresh_plan_fact_sheet_for_spreadsheet(spreadsheet_id)
    elif state["plan_fact"] != previous["plan_fact"] and _has_non_empty(state["plan_fact"]):
        logger.info(f"Selector polling: plan/fact selector changed for {spreadsheet_id}")
        await refresh_plan_fact_sheet_for_spreadsheet(spreadsheet_id)

    if state["store"] != previous["store"] and _has_non_empty(state["store"]):
        logger.info(f"Selector polling: store selector changed for {spreadsheet_id}")
        await refresh_rnp_store_sheet_for_spreadsheet(spreadsheet_id)

    if state["sku"] != previous["sku"] and _has_non_empty(state["sku"]):
        logger.info(f"Selector polling: sku selector changed for {spreadsheet_id}")
        await _set_rnp_sku_loading_status(spreadsheet_id)
        await refresh_rnp_sku_sheet_for_spreadsheet(spreadsheet_id)

    if state["cluster"] != previous["cluster"] and _has_non_empty(state["cluster"]):
        logger.info(f"Selector polling: cluster selector changed for {spreadsheet_id}")
        await refresh_rnp_cluster_sheet_for_spreadsheet(spreadsheet_id)

    if state["my_products_cost_inputs"] != previous["my_products_cost_inputs"]:
        logger.info(f"Selector polling: my products cost input changed for {spreadsheet_id}")
        await refresh_rnp_store_sheet_for_spreadsheet(spreadsheet_id)
        await refresh_rnp_sku_sheet_for_spreadsheet(spreadsheet_id, force_full=True)
        await refresh_rnp_cluster_sheet_for_spreadsheet(spreadsheet_id, force_full=True)
        await refresh_planning_sheet_for_spreadsheet(spreadsheet_id)
        await refresh_plan_fact_sheet_for_spreadsheet(spreadsheet_id)


def _normalize_state(value_ranges: Iterable[dict[str, Any]]) -> dict[str, Any]:
    ordered_ranges = list(value_ranges)
    def values_at(index: int) -> list[list[Any]]:
        if 0 <= index < len(ordered_ranges):
            return ordered_ranges[index].get("values", [])
        return []
    return {
        "date": _normalize_2d(values_at(0)),
        "store": _normalize_2d(values_at(1)),
        "sku": _normalize_2d(values_at(2)),
        "cluster": _normalize_2d(values_at(3)),
        "planning": _normalize_2d(values_at(4)),
        "plan_fact": _normalize_2d(values_at(5)),
        "my_products_cost_inputs": _normalize_2d(values_at(6)),
    }


def _normalize_2d(values: list[list[Any]]) -> tuple[tuple[str, ...], ...]:
    return tuple(
        tuple("" if cell is None else str(cell).strip() for cell in row)
        for row in values
    )


def _has_non_empty(value: Any) -> bool:
    if isinstance(value, tuple):
        return any(_has_non_empty(item) for item in value)
    return bool(str(value or "").strip())


async def _set_rnp_sku_loading_status(spreadsheet_id: str) -> None:
    service = get_sheets_service()
    await asyncio.to_thread(
        service.spreadsheets()
        .values()
        .update(
            spreadsheetId=spreadsheet_id,
            range="'РНП по SKU'!B3:D4",
            valueInputOption="USER_ENTERED",
            body={"values": [["Загрузка...", "", ""], ["", "", ""]]},
        )
        .execute
    )
