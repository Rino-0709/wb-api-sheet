from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import date, datetime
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
_RANGE_MY_PRODUCTS_COST_INPUTS = "'Мои товары'!Q4:R1000"
_RANGE_MY_PRODUCTS_COST_NM_IDS = "'Мои товары'!H4:H1000"
_RANGE_MY_PRODUCTS_COST_HISTORY = "'Мои товары'!Q3:AZ1000"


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

    if (
        state["my_products_cost_inputs"] != previous["my_products_cost_inputs"]
        and _has_non_empty(state["my_products_cost_inputs"])
    ):
        logger.info(f"Selector polling: my products cost input changed for {spreadsheet_id}")
        await _sync_my_products_cost_inputs(spreadsheet_id)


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
        tuple(str(cell or "").strip() for cell in row)
        for row in values
    )


def _has_non_empty(value: Any) -> bool:
    if isinstance(value, tuple):
        return any(_has_non_empty(item) for item in value)
    return bool(str(value or "").strip())


async def _sync_my_products_cost_inputs(spreadsheet_id: str) -> None:
    from services.storage.nm_cost_history_db import NmCostHistoryService

    service = get_sheets_service()
    response = await asyncio.to_thread(
        service.spreadsheets()
        .values()
        .batchGet(
            spreadsheetId=spreadsheet_id,
            ranges=[
                _RANGE_MY_PRODUCTS_COST_NM_IDS,
                _RANGE_MY_PRODUCTS_COST_HISTORY,
            ],
            valueRenderOption="FORMATTED_VALUE",
        )
        .execute
    )
    ordered_ranges = response.get("valueRanges", [])
    nm_rows = ordered_ranges[0].get("values", []) if len(ordered_ranges) > 0 else []
    history_rows = ordered_ranges[1].get("values", []) if len(ordered_ranges) > 1 else []
    if not history_rows:
        return

    headers = history_rows[0] if history_rows else []
    history_width = _detect_my_products_history_width(headers)
    if history_width < 2:
        return

    end_col_letter = _col_letter(18 + history_width)
    updates: list[dict[str, Any]] = []
    replace_payloads: list[tuple[int, list[tuple[int, date, float]]]] = []

    for row_index, row_values in enumerate(history_rows[1:], start=4):
        input_cost = _cell(row_values, 0)
        input_date = _cell(row_values, 1)
        if not input_cost and not input_date:
            continue
        if not input_cost or not input_date:
            continue

        nm_id = _parse_positive_int(_cell(_cell(nm_rows, row_index - 4, []), 0))
        if nm_id <= 0:
            continue

        merged_history, db_entries = _merge_my_products_history(
            input_cost=input_cost,
            input_date=input_date,
            existing_values=row_values[2:2 + history_width],
            history_width=history_width,
            nm_id=nm_id,
        )
        if not merged_history or not db_entries:
            continue

        updates.append({
            "range": f"'Мои товары'!Q{row_index}:{end_col_letter}{row_index}",
            "values": [["", ""] + merged_history],
        })
        replace_payloads.append((nm_id, db_entries))

    if not updates:
        return

    await asyncio.to_thread(
        service.spreadsheets()
        .values()
        .batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"valueInputOption": "USER_ENTERED", "data": updates},
        )
        .execute
    )

    cost_history_service = NmCostHistoryService()
    for nm_id, entries in replace_payloads:
        await cost_history_service.replace_for_nm(
            spreadsheet_id=spreadsheet_id,
            nm_id=nm_id,
            entries=entries,
        )


def _detect_my_products_history_width(headers: list[Any]) -> int:
    width = 0
    for offset in range(2, len(headers), 2):
        if offset + 1 >= len(headers):
            break
        cost_header = str(headers[offset] or "").strip()
        date_header = str(headers[offset + 1] or "").strip()
        if cost_header != "Себестоимость" or date_header != "Дата":
            break
        width += 2
    return width


def _merge_my_products_history(
    *,
    input_cost: Any,
    input_date: Any,
    existing_values: list[Any],
    history_width: int,
    nm_id: int,
) -> tuple[list[Any], list[tuple[int, date, float]]]:
    new_cost = _parse_sheet_number(input_cost)
    new_date = _parse_sheet_date(input_date)
    if new_cost is None or new_date is None:
        return [], []

    by_date: dict[date, float] = {}
    for offset in range(0, min(len(existing_values), history_width), 2):
        cost_value = _cell(existing_values, offset)
        date_value = _cell(existing_values, offset + 1)
        if not cost_value and not date_value:
            continue
        parsed_cost = _parse_sheet_number(cost_value)
        parsed_date = _parse_sheet_date(date_value)
        if parsed_cost is None or parsed_date is None:
            continue
        by_date[parsed_date] = parsed_cost

    by_date[new_date] = new_cost
    ordered = sorted(by_date.items(), key=lambda item: item[0], reverse=True)
    max_pairs = history_width // 2
    flattened: list[Any] = []
    db_entries: list[tuple[int, date, float]] = []
    for effective_date, cost in ordered[:max_pairs]:
        flattened.extend([cost, effective_date.strftime("%d.%m.%Y")])
        db_entries.append((nm_id, effective_date, cost))
    while len(flattened) < history_width:
        flattened.append("")
    db_entries.sort(key=lambda item: item[1])
    return flattened, db_entries


def _parse_sheet_number(value: Any) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return float(text.replace("\xa0", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def _parse_sheet_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_positive_int(value: Any) -> int:
    text = str(value or "").strip().replace(" ", "")
    if not text:
        return 0
    try:
        parsed = int(float(text))
    except ValueError:
        return 0
    return parsed if parsed > 0 else 0


def _cell(values: Any, index: int, default: Any = "") -> Any:
    if not isinstance(values, list) or index >= len(values):
        return default
    return values[index]


def _col_letter(col: int) -> str:
    result = ""
    current = int(col)
    while current > 0:
        current, remainder = divmod(current - 1, 26)
        result = chr(65 + remainder) + result
    return result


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
