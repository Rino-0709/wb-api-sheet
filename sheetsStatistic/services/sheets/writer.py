"""
SheetWriter — writes raw API data into the three raw-data sheets.

Sheets populated:
  'Продажи'         ← SaleRow list    (cols A:G)
  'РК Стата'        ← AdStatRow list  (cols A:J)
  'ТурбоМинимум'    ← AdZoneRow list  (cols A:T, placementType ANY)
  'РК Зоны показов' ← AdZoneRow list  (cols A:U, all zones)
  'Артикулы'        ← SKU list        (cols A:D, rows 3+)
  'Логи'            ← UpdateLog row

Strategy
--------
1. CLEAR the target range (values only, preserve formulas in other sheets).
2. WRITE fresh data starting at row 2 (after header).
3. All writes use values:batchUpdate with RAW input (dates are strings).

Google Sheets API limits:
  - 10 MB per request body
  - We chunk large writes to stay safe.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

from loguru import logger

from services.sheets.auth import get_sheets_service
from services.wildberries.schemas import AdStatRow, AdZoneRow, SaleRow
from utils.date_utils import fmt_date, utc_now

_CHUNK_ROWS = 5000   # max rows per batchUpdate call


class SheetWriter:
    """Async writer for raw data sheets in a user's Google Spreadsheet."""

    def __init__(self, spreadsheet_id: str) -> None:
        self._spreadsheet_id = spreadsheet_id
        self._service = get_sheets_service()

    # ── Public API ────────────────────────────────────────────────────────────

    async def write_sales(self, rows: list[SaleRow]) -> int:
        """Write sales data to 'Продажи' (cols A:J + header row 1)."""
        if not rows:
            return 0

        # Write header
        header = [["Дата", "Артикул WB", "Артикул продавца", "СПП", "Цена",
                   "Сумма продаж", "Количество", "Бренд", "Категория", "Возвраты"]]
        await self._run_sync(
            self._service.spreadsheets().values().update(
                spreadsheetId=self._spreadsheet_id,
                range="'Продажи'!A1:J1",
                valueInputOption="RAW",
                body={"values": header},
            ).execute
        )

        data = [
            [r.date, r.nm_id, r.seller_code, r.spp, r.price,
             r.sales_sum, r.quantity, r.brand, r.subject, r.returns_count]
            for r in rows
        ]
        await self._clear_and_write("'Продажи'!A2:J", data)
        logger.info(f"write_sales: wrote {len(rows)} rows")
        return len(rows)

    async def write_ad_stats(self, rows: list[AdStatRow]) -> int:
        """Write ad campaign stats to 'РК Стата'."""
        if not rows:
            return 0

        data = [
            [
                r.advert_id,
                r.advert_type,
                r.nm_id,
                r.date,
                r.views,
                r.clicks,
                r.orders,
                r.spend,
                r.cpc,
                r.ctr,
            ]
            for r in rows
        ]
        await self._clear_and_write("'РК Стата'!A2:J", data)
        logger.info(f"write_ad_stats: wrote {len(rows)} rows")
        return len(rows)

    async def write_ad_zones(self, rows: list[AdZoneRow]) -> int:
        """Write ad zones to 'РК Зоны показов' and 'ТурбоМинимум'."""
        if not rows:
            return 0

        def to_row(r: AdZoneRow) -> list:
            return [
                r.advert_id, r.nm_id, r.imt_id, r.nm_count,
                r.advert_type, r.placement_type, r.date,
                r.cpm, r.views, r.ctr, r.clicks, r.cr,
                r.cpc, r.spend, r.basket_count, r.basket_price,
                r.orders_count, r.order_price, r.avg_price,
                r.orders_rub, r.catalog_coef,
            ]

        data = [to_row(r) for r in rows]
        await self._clear_and_write("'РК Зоны показов'!A2:U", data)

        # ТурбоМинимум = same data but placementType 1/2/3 only (Поиск/Каталог/РП)
        # and without imt_id column in original — keep full for compatibility
        turbo_data = [to_row(r) for r in rows if r.placement_type in (1, 2, 3)]
        if turbo_data:
            await self._clear_and_write("'ТурбоМинимум'!A2:T", [
                r[:20] for r in turbo_data   # 20 cols for ТурбоМинимум
            ])

        logger.info(f"write_ad_zones: wrote {len(rows)} zone rows")
        return len(rows)

    async def write_sku_list(self, skus: list[tuple[str, int, str, bool]]) -> int:
        """
        Write SKU list to 'Артикулы' starting at row 3.
        skus: list of (group, nm_id, seller_code, is_active)
        """
        if not skus:
            return 0

        data = [[group, nm_id, seller_code, is_active]
                for group, nm_id, seller_code, is_active in skus]
        await self._clear_and_write("'Артикулы'!A3:D", data)
        logger.info(f"write_sku_list: wrote {len(skus)} SKUs")
        return len(skus)

    async def write_log_entry(
        self,
        status: str,
        rows_updated: int,
        error: str = "",
    ) -> None:
        """Append one log row to 'Логи' when that tab exists in the template."""
        if not await self._sheet_exists("Логи"):
            logger.info("write_log_entry: 'Логи' tab is absent, skipping spreadsheet log write")
            return
        row = [[fmt_date(utc_now()), status, rows_updated, error]]
        # Append (not overwrite) so history is preserved
        body = {"values": row}
        await self._run_sync(
            self._service.spreadsheets()
            .values()
            .append(
                spreadsheetId=self._spreadsheet_id,
                range="'Логи'!A1:D",
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body=body,
            )
            .execute
        )

    async def update_start_date(self, start_date: date) -> None:
        """Update the master date anchor in 'Дата'!B2."""
        body = {"values": [[fmt_date(start_date)]]}
        await self._run_sync(
            self._service.spreadsheets()
            .values()
            .update(
                spreadsheetId=self._spreadsheet_id,
                range="'Дата'!B2",
                valueInputOption="RAW",
                body=body,
            )
            .execute
        )

    # ── Internal helpers ──────────────────────────────────────────────────────

    async def _clear_and_write(
        self, range_str: str, data: list[list[Any]]
    ) -> None:
        """Clear range then write new data in chunks."""
        # 1. Clear existing data
        await self._run_sync(
            self._service.spreadsheets()
            .values()
            .clear(spreadsheetId=self._spreadsheet_id, range=range_str)
            .execute
        )

        if not data:
            return

        # 2. Write in chunks (RAW keeps date strings as text, not serial numbers)
        for i in range(0, len(data), _CHUNK_ROWS):
            chunk = data[i : i + _CHUNK_ROWS]
            body = {"valueInputOption": "RAW", "data": [
                {"range": range_str, "values": chunk}
            ]}
            await self._run_sync(
                self._service.spreadsheets()
                .values()
                .batchUpdate(spreadsheetId=self._spreadsheet_id, body=body)
                .execute
            )
            await asyncio.sleep(0.2)

    @staticmethod
    async def _run_sync(func) -> Any:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, func)

    async def _sheet_exists(self, title: str) -> bool:
        spreadsheet = await self._run_sync(
            self._service.spreadsheets()
            .get(
                spreadsheetId=self._spreadsheet_id,
                fields="sheets.properties.title",
            )
            .execute
        )
        titles = {
            str(sheet.get("properties", {}).get("title", "")).strip()
            for sheet in spreadsheet.get("sheets", [])
        }
        return title in titles
