from __future__ import annotations

import asyncio
from datetime import date

from loguru import logger

from services.sheets.auth import get_sheets_service
from services.storage.funnel_db import FunnelDbService

FUNNEL_HEADERS: list[str] = [
    "Артикул WB",
    "Артикул продавца",
    "Название бренд",
    "Название предмета",
    "Дата",
    "Количество переходов в карточку товара",
    "Положили в корзину шт",
    "Конверсия в корзину",
    "Конверсия в заказ",
    "Процент выкупа",
    "Остатки",
    "Заказы шт",
    "Заказы, руб",
    "Продажи",
    "Продажи, руб",
    "Отмены",
    "Отмены, руб",
    "Рейтинг отзывов",
    "Скидка СПП",
    "Цена с СПП",
]


def _rows_to_values(rows: list) -> list[list]:
    return [
        [
            row.nm_id,
            row.vendor_code,
            row.brand,
            row.subject,
            row.date,
            row.open_count,
            row.cart_count,
            row.add_to_cart_pct,
            row.cart_to_order_pct,
            row.buyout_pct,
            row.stocks,
            row.order_count,
            row.order_sum,
            row.buyout_count,
            row.buyout_sum,
            row.cancel_count,
            row.cancel_sum,
            row.feedback_rating,
            row.spp_discount,
            row.spp_price,
        ]
        for row in rows
    ]


async def _run_sync(func):
    return await asyncio.to_thread(func)


async def write_funnel_sheet_from_db(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> int:
    db = FunnelDbService()
    rows = await db.get_rows(spreadsheet_id, date_from, date_to)
    values = _rows_to_values(rows)
    svc = get_sheets_service()
    end_col = "T"

    await _run_sync(
        svc.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=f"'Воронка продаж'!A1:{end_col}1",
            valueInputOption="RAW",
            body={"values": [FUNNEL_HEADERS]},
        ).execute
    )
    await _run_sync(
        svc.spreadsheets().values().clear(
            spreadsheetId=spreadsheet_id,
            range=f"'Воронка продаж'!A2:{end_col}",
        ).execute
    )

    if not values:
        logger.warning("No funnel rows in PostgreSQL for requested period")
        return 0

    chunk_size = 500
    start_row = 2
    for offset in range(0, len(values), chunk_size):
        chunk = values[offset:offset + chunk_size]
        end_row = start_row + len(chunk) - 1
        await _run_sync(
            svc.spreadsheets().values().update(
                spreadsheetId=spreadsheet_id,
                range=f"'Воронка продаж'!A{start_row}:{end_col}{end_row}",
                valueInputOption="RAW",
                body={"values": chunk},
            ).execute
        )
        start_row = end_row + 1

    logger.success(f"Воронка продаж written from PostgreSQL: {len(values)} rows")
    return len(values)
