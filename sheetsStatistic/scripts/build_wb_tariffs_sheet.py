"""
Build / refresh the hidden 'Тарифы и комиссии WB' tab.

The tab is rendered from the WB tariff cache that lives in PostgreSQL
(populated by ``services.storage.wb_tariffs_sync.sync_wb_tariffs``). One
fetch per day feeds every seller's spreadsheet — tariffs are identical
for everyone.

Layout (all four sections on one sheet, top to bottom):

  Section 1 — Тарифы для коробов  (FBO/FBS box logistics + storage)
    A: Склад
    B: Округ
    C: Логистика FBO, 1-й литр (₽)
    D: Коэффициент логистики FBO (%)
    E: Логистика FBO, доп. литр (₽)
    F: Логистика FBS, 1-й литр (₽)
    G: Коэффициент логистики FBS (%)
    H: Логистика FBS, доп. литр (₽)
    I: Хранение, 1-й литр в день (₽)
    J: Коэффициент хранения (%)
    K: Хранение, доп. литр в день (₽)

  Section 2 — Тарифы для монопаллет
    A: Склад
    B: Коэффициент доставки (%)
    C: Доставка 1 литра (₽)
    D: Доставка доп. литра (₽)
    E: Коэффициент хранения (%)
    F: Хранение 1 монопаллеты (₽)

  Section 3 — Комиссия по категориям
    A: ID родительской категории
    B: Родительская категория
    C: ID предмета
    D: Предмет
    E: FBS Маркетплейс (%)
    F: FBO Витрина DBS / Курьер DBW (%)
    G: Витрина экспресс EDBS (%)
    H: Самовывоз C&C (%)
    I: Бронирование (%)
    J: FBW Склад WB (%)

  Section 4 — Тарифы на возврат
    A: Склад
    B: КГТ доставка, базовый литр (₽)
    C: КГТ доставка, доп. литр (₽)
    D: КГТ обратная перевозка (₽)
    E: Неопознанные, в пункт выдачи (₽)
    F: Неопознанные, обратная перевозка (₽)
    G: Стандарт, курьер базовый (₽)
    H: Стандарт, курьер доп. литр (₽)
    I: Стандарт, в пункт выдачи (базовый, ₽)
    J: Стандарт, в пункт выдачи (доп. литр, ₽)
    K: Стандарт, обратная перевозка (₽)

Section headers go on a row of their own, immediately above each
table's column headers. A blank row separates each block.

Helper column M (out-of-band)
-----------------------------
Column M holds a filtered list of *real* FBO warehouses (entries from
the box section, excluding ``"Маркетплейс: …"`` virtual entries). Other
sheets — most notably ``UNIT-экономика`` — use this range as the source
for warehouse dropdowns so users can't accidentally pick a marketplace
placeholder. The list is rewritten on every refresh and lives outside
the A:K clear range so it survives partial overwrites.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from services.sheets.auth import get_sheets_service
from services.storage.wb_tariffs_db import WbTariffsDbService


TITLE = "Тарифы и комиссии WB"

# Column M holds the filtered FBO-warehouse list used by UNIT-экономика
# dropdowns. Marketplace placeholders are excluded (they are not real
# warehouses and would clutter the dropdown).
WAREHOUSE_HELPER_COL = "M"
MARKETPLACE_PREFIX = "Маркетплейс"


def _is_real_warehouse(name: str) -> bool:
    """Filter out 'Маркетплейс: …' virtual entries — they are not
    physical warehouses and shouldn't appear in unit-economics dropdowns."""
    if not name:
        return False
    return not name.strip().startswith(MARKETPLACE_PREFIX)


def _section_header(text: str, span: int) -> list[Any]:
    return [text] + [""] * (span - 1)


def _box_block(box_rows: list[Any], effective_date: dt.date | None) -> list[list[Any]]:
    """Build rows for the box-tariff section."""
    span = 11
    title = "Тарифы для коробов"
    if effective_date is not None:
        title += f"  (актуально на {effective_date.strftime('%d.%m.%Y')})"
    headers = [
        "Склад",
        "Округ",
        "Логистика FBO, 1-й литр (₽)",
        "Коэффициент логистики FBO (%)",
        "Логистика FBO, доп. литр (₽)",
        "Логистика FBS, 1-й литр (₽)",
        "Коэффициент логистики FBS (%)",
        "Логистика FBS, доп. литр (₽)",
        "Хранение, 1-й литр в день (₽)",
        "Коэффициент хранения (%)",
        "Хранение, доп. литр в день (₽)",
    ]
    rows: list[list[Any]] = [_section_header(title, span), headers]
    for r in box_rows:
        rows.append([
            r.warehouse_name,
            r.geo_name,
            r.box_delivery_base,
            r.box_delivery_coef_expr,
            r.box_delivery_liter,
            r.box_delivery_marketplace_base,
            r.box_delivery_marketplace_coef_expr,
            r.box_delivery_marketplace_liter,
            r.box_storage_base,
            r.box_storage_coef_expr,
            r.box_storage_liter,
        ])
    return rows


def _pallet_block(pallet_rows: list[Any], effective_date: dt.date | None) -> list[list[Any]]:
    span = 6
    title = "Тарифы для монопаллет"
    if effective_date is not None:
        title += f"  (актуально на {effective_date.strftime('%d.%m.%Y')})"
    headers = [
        "Склад",
        "Коэффициент доставки (%)",
        "Доставка 1 литра (₽)",
        "Доставка доп. литра (₽)",
        "Коэффициент хранения (%)",
        "Хранение 1 монопаллеты (₽)",
    ]
    rows: list[list[Any]] = [_section_header(title, span), headers]
    for r in pallet_rows:
        rows.append([
            r.warehouse_name,
            r.pallet_delivery_expr,
            r.pallet_delivery_value_base,
            r.pallet_delivery_value_liter,
            r.pallet_storage_expr,
            r.pallet_storage_value_expr,
        ])
    return rows


def _commission_block(rows_in: list[Any], effective_date: dt.date | None) -> list[list[Any]]:
    span = 10
    title = "Комиссия по категориям"
    if effective_date is not None:
        title += f"  (актуально на {effective_date.strftime('%d.%m.%Y')})"
    headers = [
        "ID родительской категории",
        "Родительская категория",
        "ID предмета",
        "Предмет",
        "FBS Маркетплейс (%)",
        "DBS / DBW (%)",
        "EDBS Витрина экспресс (%)",
        "C&C Самовывоз (%)",
        "Бронирование (%)",
        "FBW Склад WB (%)",
    ]
    rows: list[list[Any]] = [_section_header(title, span), headers]
    for r in rows_in:
        rows.append([
            r.parent_id,
            r.parent_name,
            r.subject_id,
            r.subject_name,
            r.kgvp_marketplace,
            r.kgvp_supplier,
            r.kgvp_supplier_express,
            r.kgvp_pickup,
            r.kgvp_booking,
            r.paid_storage_kgvp,
        ])
    return rows


def _return_block(return_rows: list[Any], effective_date: dt.date | None) -> list[list[Any]]:
    span = 11
    title = "Тарифы на возврат"
    if effective_date is not None:
        title += f"  (актуально на {effective_date.strftime('%d.%m.%Y')})"
    headers = [
        "Склад",
        "КГТ доставка, базовый литр (₽)",
        "КГТ доставка, доп. литр (₽)",
        "КГТ обратная перевозка (₽)",
        "Неопознанные, в пункт выдачи (₽)",
        "Неопознанные, обратная перевозка (₽)",
        "Стандарт, курьер базовый (₽)",
        "Стандарт, курьер доп. литр (₽)",
        "Стандарт, в пункт выдачи (базовый, ₽)",
        "Стандарт, в пункт выдачи (доп. литр, ₽)",
        "Стандарт, обратная перевозка (₽)",
    ]
    rows: list[list[Any]] = [_section_header(title, span), headers]
    for r in return_rows:
        rows.append([
            r.warehouse_name,
            r.delivery_dump_kgt_office_base,
            r.delivery_dump_kgt_office_liter,
            r.delivery_dump_kgt_return_expr,
            r.delivery_dump_srg_office_expr,
            r.delivery_dump_srg_return_expr,
            r.delivery_dump_sup_courier_base,
            r.delivery_dump_sup_courier_liter,
            r.delivery_dump_sup_office_base,
            r.delivery_dump_sup_office_liter,
            r.delivery_dump_sup_return_expr,
        ])
    return rows


async def _get_sheet_id(service, spreadsheet_id: str, title: str) -> int | None:
    loop = asyncio.get_event_loop()
    meta = await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title))",
        ).execute(),
    )
    for sheet in meta.get("sheets", []):
        if sheet["properties"].get("title") == title:
            return int(sheet["properties"]["sheetId"])
    return None


async def main(spreadsheet_id: str) -> None:
    """Refresh 'Тарифы и комиссии WB' for one spreadsheet from the cached
    DB snapshot. The tab must already exist (copied from the master
    template) — we never create it here, only populate values."""
    if not spreadsheet_id:
        raise ValueError("spreadsheet_id is required")

    service = get_sheets_service()
    sheet_id = await _get_sheet_id(service, spreadsheet_id, TITLE)
    if sheet_id is None:
        logger.warning(
            f"'{TITLE}' tab missing for spreadsheet {spreadsheet_id} — "
            "copy it from the master template and rerun."
        )
        return

    db = WbTariffsDbService()
    box_rows = await db.get_box()
    pallet_rows = await db.get_pallet()
    commission_rows = await db.get_commission()
    return_rows = await db.get_return()

    if not (box_rows or pallet_rows or commission_rows or return_rows):
        logger.warning("WB tariff cache is empty — run wb_tariffs_sync first.")
        return

    box_date = box_rows[0].effective_date if box_rows else None
    pallet_date = pallet_rows[0].effective_date if pallet_rows else None
    commission_date = commission_rows[0].effective_date if commission_rows else None
    return_date = return_rows[0].effective_date if return_rows else None

    # Stitch the four sections together with one blank separator row
    # between each block. Empty trailing cells are padded by Sheets.
    values: list[list[Any]] = []
    values.extend(_box_block(box_rows, box_date))
    values.append([""])
    values.extend(_pallet_block(pallet_rows, pallet_date))
    values.append([""])
    values.extend(_commission_block(commission_rows, commission_date))
    values.append([""])
    values.extend(_return_block(return_rows, return_date))

    last_row = len(values)

    # Helper list (column M) — filtered FBO warehouses for UNIT dropdowns.
    helper_values: list[list[Any]] = [
        ["Склады FBO (для dropdown)"],  # M1: header
        *[[r.warehouse_name] for r in box_rows if _is_real_warehouse(r.warehouse_name)],
    ]

    loop = asyncio.get_event_loop()
    # Clear the main data area first so a smaller new dataset doesn't
    # leave stale rows from a previous fetch.
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().values().clear(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!A1:K{max(last_row + 200, 6000)}",
        ).execute(),
    )
    # Clear the helper column separately so a shrinking warehouse list
    # doesn't leave stale entries that would surface in the dropdown.
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().values().clear(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!{WAREHOUSE_HELPER_COL}1:{WAREHOUSE_HELPER_COL}500",
        ).execute(),
    )

    if values:
        await loop.run_in_executor(
            None,
            lambda: service.spreadsheets().values().update(
                spreadsheetId=spreadsheet_id,
                range=f"'{TITLE}'!A1",
                valueInputOption="USER_ENTERED",
                body={"values": values},
            ).execute(),
        )

    if len(helper_values) > 1:
        await loop.run_in_executor(
            None,
            lambda: service.spreadsheets().values().update(
                spreadsheetId=spreadsheet_id,
                range=f"'{TITLE}'!{WAREHOUSE_HELPER_COL}1",
                valueInputOption="USER_ENTERED",
                body={"values": helper_values},
            ).execute(),
        )

    real_warehouse_count = len(helper_values) - 1
    logger.success(
        f"'{TITLE}' refreshed for {spreadsheet_id}: "
        f"box={len(box_rows)} pallet={len(pallet_rows)} "
        f"commission={len(commission_rows)} return={len(return_rows)} "
        f"fbo_dropdown={real_warehouse_count}"
    )
