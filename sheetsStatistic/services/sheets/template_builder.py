"""
Google Sheets Master Template Builder.

Programmatically recreates the exact 21-sheet structure from the Excel file
(Таблица.xlsx) analysis using Google Sheets API v4 batchUpdate.

Architecture
------------
Run ONCE (via  python -m scripts.create_master_template) to create the
master template in Google Drive. After that, each user gets a copy made
via drive.files.copy.

Sheet map (same order as Excel):
  0  Общая              — aggregate metrics, date series E4:GH4
  1  ОП                 — per-SKU operational plan (1 SKU)
  2  ОП+                — extended per-SKU plan with TurboMinimum
  3  Склейка            — group (склейка) view
  4  Расходы РК         — ad spend per SKU per day
  5  ДРР                — DRR per SKU per day
  6  Артикулы           — SKU registry (manual input)
  7  Дата               — single cell date anchor (B2)
  8  ТурбоМинимум       — raw API data (ad zone auctions)
  9  Выручка            — orders revenue per SKU per day
  10 Заказы             — orders count per SKU per day
  11 Остатки            — stock per SKU per day
  12 Остатки Сумма      — stock × cost per SKU per day
  13 Воронка продаж     — raw funnel data (populated by update job)
  14 Продажи            — raw sales data (populated by update job)
  15 РК Стата           — raw ad stats (populated by update job)
  16 Логи               — update log (populated by update job)
  17 Технический лист   — SKU lookup table
  18 СПП                — SPP % per SKU per day
  19 РК Зоны показов    — raw ad zones (populated by update job)
  20 Точки входа        — raw entry-point data (populated by update job)

Key facts from Excel analysis:
  - Date anchor: 'Дата'!B2  (start date, default 2026-03-01)
  - Date series: 186 columns wide (E→GH = cols 5→190) starting from B2
  - Array formulas use implicit spill (no ARRAYFORMULA wrapper needed in GS)
  - Ad type: 8=Единая РК, 9=Ручная РК
  - Color fills: #D9EAD3 (raw headers), #FCE5CD (auto rows), #FF9900 (input)
"""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Any

from loguru import logger

from services.sheets.auth import get_drive_service, get_sheets_service

# ── Color constants (RGB as Google Sheets color objects) ──────────────────────
_CLR_HEADER = {"red": 0.851, "green": 0.918, "blue": 0.827}    # #D9EAD3 raw data headers
_CLR_AUTO   = {"red": 0.988, "green": 0.898, "blue": 0.804}    # #FCE5CD auto rows (ОП)
_CLR_INPUT  = {"red": 1.0,   "green": 0.6,   "blue": 0.0}      # #FF9900 input cells
_CLR_WHITE  = {"red": 1.0,   "green": 1.0,   "blue": 1.0}

# ── Sheet ID map (assigned sequentially) ─────────────────────────────────────
_SHEET_IDS: dict[str, int] = {
    "Общая":           0,
    "ОП":              1,
    "ОП+":             2,
    "Склейка":         3,
    "Расходы РК":      4,
    "ДРР":             5,
    "Артикулы":        6,
    "Дата":            7,
    "ТурбоМинимум":    8,
    "Выручка":         9,
    "Заказы":          10,
    "Остатки":         11,
    "Остатки Сумма":   12,
    "Воронка продаж":  13,
    "Продажи":         14,
    "РК Стата":        15,
    "Логи":            16,
    "Технический лист": 17,
    "СПП":             18,
    "РК Зоны показов": 19,
    "Точки входа":     20,
}

# Number of date columns (E=col5 → GH=col190, inclusive)
_DATE_COLS = 186
_DATE_START_COL = 4   # 0-indexed (col E)


def _col_letter(n: int) -> str:
    """Convert 1-based column number to spreadsheet column letter(s).
    Examples: 1→'A', 26→'Z', 27→'AA', 190→'GH'
    """
    result = ""
    while n > 0:
        n, remainder = divmod(n - 1, 26)
        result = chr(65 + remainder) + result
    return result


class TemplateBuilder:
    """
    Builds the master Google Sheets template programmatically.

    Usage
    -----
        builder = TemplateBuilder()
        spreadsheet_id = await builder.create("WB Statistic — Master Template")
        print(f"Template ID: {spreadsheet_id}")
    """

    def __init__(self) -> None:
        self._service = get_sheets_service()
        self._drive = get_drive_service()

    async def create(self, title: str) -> str:
        """
        Create a brand-new spreadsheet and build the full template.
        Returns the new spreadsheet_id.
        """
        # 1. Create blank spreadsheet
        spreadsheet_id = await self._create_blank(title)
        logger.info(f"Blank spreadsheet created: {spreadsheet_id}")

        # 2. Build all batchUpdate requests
        requests: list[dict] = []

        # Rename default sheet, add the other 20
        requests += self._build_sheet_creation_requests()

        # Sheet properties (freeze, grid size)
        requests += self._build_sheet_properties_requests()

        # Merged cells
        requests += self._build_merge_requests()

        # Column widths
        requests += self._build_column_width_requests()

        # Row heights
        requests += self._build_row_height_requests()

        # Static cell values
        requests += self._build_static_values_requests()

        # Header row fills on raw data sheets
        requests += self._build_header_fill_requests()

        # Conditional formatting (color scales + weekend highlight)
        requests += self._build_conditional_format_requests()

        # 3. Execute in chunks (Sheets API limits requests per call)
        await self._execute_batch(spreadsheet_id, requests)

        # 4. Write formulas (separate values:batchUpdate with USER_ENTERED)
        await self._write_all_formulas(spreadsheet_id)

        logger.info(f"Master template fully built: {spreadsheet_id}")
        return spreadsheet_id

    # ═════════════════════════════════════════════════════════════════════════
    # Step 1 — Create blank spreadsheet
    # ═════════════════════════════════════════════════════════════════════════

    async def _create_blank(self, title: str) -> str:
        from config import settings

        body = {
            "properties": {"title": title, "locale": "ru_RU"},
            "sheets": [{"properties": {"title": "Sheet1", "sheetId": 0}}],
        }
        result = await self._run_sync(
            self._service.spreadsheets().create(body=body).execute
        )
        spreadsheet_id: str = result["spreadsheetId"]

        folder_id = settings.drive_folder_id
        if folder_id:
            await self._run_sync(
                self._drive.files()
                .update(
                    fileId=spreadsheet_id,
                    addParents=folder_id,
                    removeParents="root",
                    fields="id, parents",
                )
                .execute
            )
            logger.info(f"Moved {spreadsheet_id} into folder {folder_id}")

        return spreadsheet_id

    # ═════════════════════════════════════════════════════════════════════════
    # Step 2a — Sheet creation (add 20 more sheets)
    # ═════════════════════════════════════════════════════════════════════════

    def _build_sheet_creation_requests(self) -> list[dict]:
        reqs: list[dict] = []
        # Rename first sheet (Sheet1 → Общая)
        reqs.append({
            "updateSheetProperties": {
                "properties": {"sheetId": 0, "title": "Общая"},
                "fields": "title",
            }
        })
        # Add remaining 20 sheets
        for name, sid in _SHEET_IDS.items():
            if sid == 0:
                continue  # already renamed above
            reqs.append({
                "addSheet": {
                    "properties": {
                        "sheetId": sid,
                        "title": name,
                        "index": sid,
                    }
                }
            })
        return reqs

    # ═════════════════════════════════════════════════════════════════════════
    # Step 2b — Sheet properties (freeze panes, grid dimensions)
    # ═════════════════════════════════════════════════════════════════════════

    def _build_sheet_properties_requests(self) -> list[dict]:
        # (sheetId, frozenRowCount, frozenColCount, rowCount, colCount)
        sheet_props = [
            ("Общая",           4, 4, 53,   195),  # freeze E5 = row4, col4
            ("ОП",              5, 9, 60,   200),  # freeze J6 = row5, col9
            ("ОП+",             7, 3, 180,  310),  # freeze D8 = row7, col3
            ("Склейка",         9, 5, 260,  100),  # freeze F10 = row9, col5
            ("Расходы РК",      2, 3, 1005, 100),  # freeze D3 = row2, col3
            ("ДРР",             2, 3, 1005, 100),
            ("Артикулы",        1, 0, 2510, 4),
            ("Дата",            0, 0, 10,   3),
            ("ТурбоМинимум",    1, 0, 25,   25),
            ("Выручка",         2, 3, 1005, 105),
            ("Заказы",          2, 3, 1005, 105),
            ("Остатки",         2, 3, 1010, 105),
            ("Остатки Сумма",   2, 4, 1010, 110),
            ("Воронка продаж",  1, 0, 20000, 26),
            ("Продажи",         1, 0, 5000,  8),
            ("РК Стата",        1, 0, 5000,  30),
            ("Логи",            1, 0, 1000,  5),
            ("Технический лист", 1, 0, 1010, 4),
            ("СПП",             2, 3, 1005, 75),
            ("РК Зоны показов", 1, 0, 2000, 22),
            ("Точки входа",     1, 0, 2000, 12),
        ]
        reqs: list[dict] = []
        for name, frozen_rows, frozen_cols, row_count, col_count in sheet_props:
            sid = _SHEET_IDS[name]
            reqs.append({
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sid,
                        "gridProperties": {
                            "rowCount": row_count,
                            "columnCount": col_count,
                            "frozenRowCount": frozen_rows,
                            "frozenColumnCount": frozen_cols,
                        },
                    },
                    "fields": "gridProperties",
                }
            })
        return reqs

    # ═════════════════════════════════════════════════════════════════════════
    # Step 2c — Merged cells (from Excel analysis)
    # ═════════════════════════════════════════════════════════════════════════

    def _build_merge_requests(self) -> list[dict]:
        def merge(sheet_name: str, r1: int, r2: int, c1: int, c2: int) -> dict:
            """r1,r2,c1,c2 are 0-indexed, end exclusive."""
            return {
                "mergeCells": {
                    "range": {
                        "sheetId": _SHEET_IDS[sheet_name],
                        "startRowIndex": r1, "endRowIndex": r2,
                        "startColumnIndex": c1, "endColumnIndex": c2,
                    },
                    "mergeType": "MERGE_ALL",
                }
            }

        reqs: list[dict] = []

        # Дата sheet: A4:C4, A6:C6
        reqs += [
            merge("Дата", 3, 4, 0, 3),   # A4:C4
            merge("Дата", 5, 6, 0, 3),   # A6:C6
        ]

        # ОП sheet (26 merges from analysis):
        op_merges = [
            (1, 5, 0, 1),    # A2:A5
            (5, 6, 0, 2),    # A6:B6
            (6, 7, 0, 2),    # A7:B7
            (7, 8, 0, 2),    # A8:B8
            (9, 10, 0, 2),   # A10:B10
            (15, 16, 0, 2),  # A16:B16
            (16, 17, 0, 2),  # A17:B17
            (20, 21, 0, 2),  # A21:B21
            (26, 27, 0, 2),  # A27:B27
            (29, 30, 0, 2),  # A30:B30
            (32, 33, 0, 2),  # A33:B33
            (33, 34, 0, 2),  # A34:B34
            (34, 35, 0, 2),  # A35:B35
            (35, 36, 0, 2),  # A36:B36
            (45, 46, 0, 2),  # A46:B46
            (46, 47, 0, 2),  # A47:B47
            (47, 48, 0, 2),  # A48:B48
            (48, 49, 0, 2),  # A49:B49
            (51, 52, 0, 2),  # A52:B52
            (52, 53, 0, 2),  # A53:B53
            (53, 54, 0, 2),  # A54:B54
            (54, 55, 0, 2),  # A55:B55
            (55, 56, 0, 2),  # A56:B56
            (0, 1, 2, 4),    # C1:D1
            (4, 5, 4, 6),    # E5:F5
            (4, 5, 6, 8),    # G5:H5
        ]
        reqs += [merge("ОП", r1, r1+1 if r2-r1==1 else r2, c1, c2)
                 for r1, r2, c1, c2 in op_merges]

        # ОП+ sheet (4 merges):
        reqs += [
            merge("ОП+", 1, 6, 0, 1),    # A2:A6
            merge("ОП+", 6, 7, 4, 6),    # E7:F7
            merge("ОП+", 6, 7, 6, 8),    # G7:H7
            merge("ОП+", 2, 3, 17, 34),  # R3:AH3
        ]

        return reqs

    # ═════════════════════════════════════════════════════════════════════════
    # Step 2d — Column widths (pixels)
    # ═════════════════════════════════════════════════════════════════════════

    def _build_column_width_requests(self) -> list[dict]:
        def col_width(sheet_name: str, col: int, px: int) -> dict:
            return {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": _SHEET_IDS[sheet_name],
                        "dimension": "COLUMNS",
                        "startIndex": col, "endIndex": col + 1,
                    },
                    "properties": {"pixelSize": px},
                    "fields": "pixelSize",
                }
            }

        reqs: list[dict] = []
        # Общая: A=34→255px, B=13→97px, C=23→172px, D=12→90px, K=13→97px
        reqs += [
            col_width("Общая", 0, 255),
            col_width("Общая", 1, 97),
            col_width("Общая", 2, 172),
            col_width("Общая", 3, 90),
            col_width("Общая", 10, 97),
        ]
        # Технический лист: B=36→270px
        reqs.append(col_width("Технический лист", 1, 270))
        # Артикулы: A=17→127px, B=15→112px, C=41→307px, D=26→195px
        reqs += [
            col_width("Артикулы", 0, 127),
            col_width("Артикулы", 1, 112),
            col_width("Артикулы", 2, 307),
            col_width("Артикулы", 3, 195),
        ]
        # Дата: A=46→345px, B=30→225px, C=46→345px
        reqs += [
            col_width("Дата", 0, 345),
            col_width("Дата", 1, 225),
            col_width("Дата", 2, 345),
        ]
        # Остатки Сумма: C=input highlight
        reqs.append(col_width("Остатки Сумма", 2, 120))
        return reqs

    # ═════════════════════════════════════════════════════════════════════════
    # Step 2e — Row heights
    # ═════════════════════════════════════════════════════════════════════════

    def _build_row_height_requests(self) -> list[dict]:
        def row_height(sheet_name: str, row: int, px: int) -> dict:
            return {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": _SHEET_IDS[sheet_name],
                        "dimension": "ROWS",
                        "startIndex": row, "endIndex": row + 1,
                    },
                    "properties": {"pixelSize": px},
                    "fields": "pixelSize",
                }
            }

        reqs: list[dict] = []
        # Дата
        reqs += [
            row_height("Дата", 0, 2),
            row_height("Дата", 1, 52),
            row_height("Дата", 4, 4),
        ]
        # ОП key rows
        op_heights = [(0,17),(1,20),(2,20),(3,21),(4,20),(5,16),(35,15),(52,28)]
        reqs += [row_height("ОП", r, h) for r, h in op_heights]
        # Склейка key rows
        skl_heights = [(2,14),(3,12),(4,20),(5,15),(6,15),(7,14),(8,19),(9,17),(76,15)]
        reqs += [row_height("Склейка", r, h) for r, h in skl_heights]
        return reqs

    # ═════════════════════════════════════════════════════════════════════════
    # Step 2f — Static cell values (labels, headers, date anchor)
    # ═════════════════════════════════════════════════════════════════════════

    def _build_static_values_requests(self) -> list[dict]:
        """Build updateCells requests for static string/number values."""
        reqs: list[dict] = []

        def cell_str(sid: int, row: int, col: int, text: str) -> dict:
            return {
                "updateCells": {
                    "rows": [{"values": [{"userEnteredValue": {"stringValue": text}}]}],
                    "fields": "userEnteredValue",
                    "start": {"sheetId": sid, "rowIndex": row, "columnIndex": col},
                }
            }

        # ── Дата sheet ─────────────────────────────────────────────────────
        sid = _SHEET_IDS["Дата"]
        reqs.append(cell_str(sid, 1, 0, "Дата начала аналитики →"))
        reqs.append(cell_str(sid, 1, 2, "← Поменять, если столбцы закончились"))
        reqs.append(cell_str(sid, 3, 0,
            "@PrimeSeller_wb_bot — Главный бот\n@primeselleer — Поддержка"))

        # ── Общая — row 4 labels ───────────────────────────────────────────
        sid = _SHEET_IDS["Общая"]
        reqs.append(cell_str(sid, 3, 1, "Как заполняется"))
        reqs.append(cell_str(sid, 3, 2, "График"))
        reqs.append(cell_str(sid, 3, 3, "1 Заказ"))

        # Row 5-51 labels (metric names) — col A
        metric_rows = [
            (4,  "Сумма заказов"),
            (5,  "Количество Заказов"),
            (6,  "Сумма OЗ (органические заказы)"),
            (7,  "Заказы Органика"),
            (8,  "Заказы Искусственные"),
            (10, "Средняя цена"),
            (12, "ДРР от Заказов"),
            (14, "ДРР от Продаж"),
            (16, "Расходы рекламу (Все РК)"),
            (17, "Расход: Единая РК"),
            (18, "Расход: Ручная РК"),
            (20, "Общая ставка CPM (Все РК)"),
            (21, "Ставка: Единая РК"),
            (22, "Ставка: Ручная РК"),
            (24, "Общий CPC (Все РК)"),
            (25, "CPC: Единая РК"),
            (26, "CPC: Ручная РК"),
            (28, "Общий CTR (Все РК)"),
            (29, "CTR: Единая РК"),
            (30, "CTR: Ручная РК"),
            (32, "СR (%)"),
            (33, "Конверсия в Заказ (%)"),
            (34, "Конверсия в Корзину (%)"),
            (36, "Сумма Показов (Все РК)"),
            (37, "Показы: Единая РК"),
            (38, "Показы: Ручная РК"),
            (40, "Сумма кликов (Все РК)"),
            (41, "Клики: Единая РК"),
            (42, "Клики: Ручная РК"),
            (44, "% нерекламных кликов"),
            (45, "Сумма переходов в карточку из воронки"),
            (46, "Сумма органических переходов в карточку"),
            (47, "Количество корзин из Воронки"),
            (49, "Сумма Продаж"),
            (50, "Количество продаж"),
        ]
        for row, label in metric_rows:
            reqs.append(cell_str(sid, row, 0, label))

        # Fill-method labels (col B)
        fill_methods = [
            (4, "API"), (5, "API"), (6, "Автоматически"), (7, "Автоматически"),
            (8, "Автоматически"), (10, "API"), (12, "Автоматически"),
            (14, "Автоматически"), (16, "Автоматически"), (17, "API"),
            (18, "API"), (20, "Автоматически"), (21, "Автоматически"),
            (22, "Автоматически"), (24, "Автоматически"), (25, "Автоматически"),
            (26, "Автоматически"), (28, "Автоматически"), (29, "Автоматически"),
            (30, "Автоматически"), (32, "Автоматически"), (33, "Автоматически"),
            (34, "Автоматически"), (36, "Автоматически"), (37, "API"),
            (38, "API"), (40, "Автоматически"), (41, "API"), (42, "API"),
            (44, "Автоматически"), (45, "API"), (46, "Автоматически"),
            (47, "API"), (49, "API"), (50, "API"),
        ]
        for row, method in fill_methods:
            reqs.append(cell_str(sid, row, 1, method))

        # ── ТурбоМинимум — headers row 1 ───────────────────────────────────
        sid = _SHEET_IDS["ТурбоМинимум"]
        turbo_headers = [
            "advertId", "nmId", "Артикулов в РК", "advertType", "placementType",
            "Дата", "Ставка", "Показы", "CTR", "Клики", "CR", "CPC", "Расходы",
            "Корзины шт", "Цена корзины", "Заказы шт", "Цена заказа",
            "Средняя цена", "Заказы руб", "Понижающий Кэф Каталога",
        ]
        for col, h in enumerate(turbo_headers):
            reqs.append(cell_str(sid, 0, col, h))

        # ── Воронка продаж — headers ────────────────────────────────────────
        sid = _SHEET_IDS["Воронка продаж"]
        funnel_headers = [
            "Артикул WB", "Артикул продавца", "Название бренд", "Название предмета",
            "Начало периода", "Конец периода", "Количество переходов в карточку товара",
            "Положили в корзину шт", "Конверсия в корзину", "Конверсия в заказ",
            "Процент выкупа", "Остатки", "Заказы", "Заказы руб", "Продажи",
            "Продажи руб", "Отмены", "Отмены руб", "Цена с СПП",
            "Скидка ВБ Кошелек", "Последние отзывы",
        ]
        for col, h in enumerate(funnel_headers):
            reqs.append(cell_str(sid, 0, col, h))

        # ── Продажи — headers ───────────────────────────────────────────────
        sid = _SHEET_IDS["Продажи"]
        sales_headers = [
            "Дата", "Артикул WB", "Артикул продавца", "Название бренда",
            "СПП", "Количество", "Сумма продаж",
        ]
        for col, h in enumerate(sales_headers):
            reqs.append(cell_str(sid, 0, col, h))

        # ── РК Стата — headers ──────────────────────────────────────────────
        sid = _SHEET_IDS["РК Стата"]
        ad_headers = [
            "ID рк", "Тип рк (8=Единая, 9=Ручная)", "Артикул WB", "Дата",
            "Просмотры", "Клики", "Заказы", "Сумма трат", "CPC", "CTR",
        ]
        for col, h in enumerate(ad_headers):
            reqs.append(cell_str(sid, 0, col, h))

        # ── РК Зоны показов — headers ───────────────────────────────────────
        sid = _SHEET_IDS["РК Зоны показов"]
        zones_headers = [
            "advertId", "nm_id", "imt_id", "Артикулов в РК", "advertType",
            "placementType", "Дата", "Ставка", "Показы", "CTR", "Клики",
            "CR", "CPC", "Расходы", "Корзины шт", "Цена корзины",
            "Заказы шт", "Цена заказа", "Средняя цена", "Заказы руб",
            "Понижающий Кэф Каталога",
        ]
        for col, h in enumerate(zones_headers):
            reqs.append(cell_str(sid, 0, col, h))

        # ── Точки входа — headers ───────────────────────────────────────────
        sid = _SHEET_IDS["Точки входа"]
        entry_headers = [
            "Артикул WB", "Артикул продавца", "imt_id", "Бренд", "Название",
            "Предмет", "Дата", "Точка входа", "Перешли в карточку",
            "Добавили в корзину", "Сделали заказ",
        ]
        for col, h in enumerate(entry_headers):
            reqs.append(cell_str(sid, 0, col, h))

        # ── Логи — headers ──────────────────────────────────────────────────
        sid = _SHEET_IDS["Логи"]
        log_headers = ["Дата обновления", "Статус", "Строк обновлено", "Ошибка"]
        for col, h in enumerate(log_headers):
            reqs.append(cell_str(sid, 0, col, h))

        # ── Артикулы — headers ──────────────────────────────────────────────
        sid = _SHEET_IDS["Артикулы"]
        art_h_r1 = ["Объедини товар в группы", "", "", "Убери Галочку если не работаешь с артикулом"]
        art_h_r2 = ["Группы", "Артикул ВБ", "Артикул Продавца", "Активен"]
        for col, h in enumerate(art_h_r1):
            if h:
                reqs.append(cell_str(sid, 0, col, h))
        for col, h in enumerate(art_h_r2):
            reqs.append(cell_str(sid, 1, col, h))

        # ── Остатки Сумма — input hint ──────────────────────────────────────
        sid = _SHEET_IDS["Остатки Сумма"]
        reqs.append(cell_str(sid, 1, 2, "Внеси себес ниже"))

        # ── ОП — key static values ──────────────────────────────────────────
        sid = _SHEET_IDS["ОП"]
        reqs.append(cell_str(sid, 4, 4, "MIN"))
        reqs.append(cell_str(sid, 4, 6, "MAX"))
        reqs.append(cell_str(sid, 4, 8, "1 заказ:"))
        op_labels = [
            (5,  "Заказов всего (шт)"),
            (6,  "Искусственные заказы (шт)"),
            (7,  "Органические заказы (шт)"),
            (9,  "Стоимость товара до вычета СПП"),
            (10, "Стоимость товара с СПП"),
            (11, "% СПП"),
            (13, "СВР (Средний Видимый Рейтинг)"),
            (15, "Сумма заказов всего"),
            (16, "Расх. на внутр. рекл. в сутки (все РК)"),
            (17, "Расх. на Единую РК"),
            (18, "Расх. на Ручную РК"),
            (20, "Остатки на конец дня"),
            (21, "Осталось на N дней"),
            (23, "Ставка CPM"),
            (24, "Ставка Единая РК"),
            (25, "Ставка Ручную РК"),
            (26, "Общий CPC"),
            (27, "CPC Единая РК"),
            (28, "CPC Ручную РК"),
            (29, "Общий CTR"),
            (30, "CTR Единая РК"),
            (31, "CTR Ручную РК"),
            (32, "Конверсия в Корзину (%)"),
            (33, "Конверсия в Заказ (%)"),
            (34, "Конверсия в Выкуп"),
            (35, "СR (%)"),
            (36, "Обработка 1 показа в заказ"),
            (37, "Обработка 1 показа в Выкуп"),
            (39, "CPO"),
            (40, "CPS"),
            (41, "Сумма показов Единая РК"),
            (42, "Сумма кликов Единая РК"),
            (43, "Сумма показов Ручная РК"),
            (44, "Сумма кликов Ручная РК"),
            (45, "Сумма показов во всех рекламах"),
            (46, "Сумма кликов во всех рекламах"),
            (47, "Переходов в карточку (воронка)"),
            (48, "Органических переходов в карточку"),
            (49, "Количество корзин из воронки"),
            (50, "Количество продаж за день"),
            (51, "Сумма Выкупов за день"),
            (52, "Сумма ИЗ"),
            (53, "Сумма OЗ"),
            (54, "ДРР от ОЗ (%)"),
            (55, "ДРР от ОВ (%)"),
        ]
        for row, label in op_labels:
            reqs.append(cell_str(sid, row, 0, label))

        return reqs

    # ═════════════════════════════════════════════════════════════════════════
    # Step 2g — Header fills on raw data sheets
    # ═════════════════════════════════════════════════════════════════════════

    def _build_header_fill_requests(self) -> list[dict]:
        def fill_range(sheet_name: str, r1: int, r2: int, c1: int, c2: int,
                       color: dict) -> dict:
            return {
                "repeatCell": {
                    "range": {
                        "sheetId": _SHEET_IDS[sheet_name],
                        "startRowIndex": r1, "endRowIndex": r2,
                        "startColumnIndex": c1, "endColumnIndex": c2,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": color,
                            "textFormat": {"bold": True},
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat)",
                }
            }

        reqs: list[dict] = []
        raw_sheets = [
            ("Воронка продаж", 0, 1, 0, 21),
            ("Продажи",        0, 1, 0, 7),
            ("РК Стата",       0, 1, 0, 10),
            ("РК Зоны показов", 0, 1, 0, 21),
            ("ТурбоМинимум",   0, 1, 0, 20),
            ("Логи",           0, 1, 0, 4),
            ("Артикулы",       0, 2, 0, 4),
        ]
        for name, r1, r2, c1, c2 in raw_sheets:
            reqs.append(fill_range(name, r1, r2, c1, c2, _CLR_HEADER))

        # Input cell highlight: Остатки Сумма C2
        reqs.append(fill_range("Остатки Сумма", 1, 2, 2, 3, _CLR_INPUT))

        return reqs

    # ═════════════════════════════════════════════════════════════════════════
    # Step 2h — Conditional formatting (color scales + weekend highlight)
    # ═════════════════════════════════════════════════════════════════════════

    def _build_conditional_format_requests(self) -> list[dict]:
        reqs: list[dict] = []
        sid_obshaya = _SHEET_IDS["Общая"]

        def color_scale(sid: int, r1: int, r2: int, c1: int, c2: int) -> dict:
            return {
                "addConditionalFormatRule": {
                    "rule": {
                        "ranges": [{
                            "sheetId": sid,
                            "startRowIndex": r1, "endRowIndex": r2,
                            "startColumnIndex": c1, "endColumnIndex": c2,
                        }],
                        "gradientRule": {
                            "minpoint": {
                                "color": {"red": 0.839, "green": 0.0, "blue": 0.0},
                                "type": "MIN",
                            },
                            "midpoint": {
                                "color": {"red": 1.0, "green": 0.949, "blue": 0.8},
                                "type": "PERCENTILE",
                                "value": "50",
                            },
                            "maxpoint": {
                                "color": {"red": 0.204, "green": 0.659, "blue": 0.325},
                                "type": "MAX",
                            },
                        },
                    },
                    "index": 0,
                }
            }

        def weekend_highlight(sid: int, r1: int, r2: int, c1: int, c2: int,
                              day: str) -> dict:
            """Highlight Sat ('сб') or Sun ('вс') columns."""
            return {
                "addConditionalFormatRule": {
                    "rule": {
                        "ranges": [{
                            "sheetId": sid,
                            "startRowIndex": r1, "endRowIndex": r2,
                            "startColumnIndex": c1, "endColumnIndex": c2,
                        }],
                        "booleanRule": {
                            "condition": {
                                "type": "TEXT_CONTAINS",
                                "values": [{"userEnteredValue": day}],
                            },
                            "format": {
                                "backgroundColor": {
                                    "red": 0.95, "green": 0.95, "blue": 0.95
                                }
                            },
                        },
                    },
                    "index": 0,
                }
            }

        # Общая — color scales on key metric rows
        metric_rows_obshaya = [32, 12, 28, 10, 4, 44]
        for row in metric_rows_obshaya:
            reqs.append(color_scale(sid_obshaya, row, row + 1, _DATE_START_COL,
                                    _DATE_START_COL + _DATE_COLS))

        # Weekend highlights on Общая date row (row 3 = row index 3)
        reqs.append(weekend_highlight(sid_obshaya, 0, 53, _DATE_START_COL,
                                      _DATE_START_COL + _DATE_COLS, "сб"))
        reqs.append(weekend_highlight(sid_obshaya, 0, 53, _DATE_START_COL,
                                      _DATE_START_COL + _DATE_COLS, "вс"))

        # ОП — color scales
        sid_op = _SHEET_IDS["ОП"]
        op_color_rows = [7, 11, 13, 30, 50, 42, 44]
        for row in op_color_rows:
            reqs.append(color_scale(sid_op, row, row + 1, 9,
                                    9 + _DATE_COLS))
        reqs.append(weekend_highlight(sid_op, 0, 56, 9, 9 + _DATE_COLS, "сб"))
        reqs.append(weekend_highlight(sid_op, 0, 56, 9, 9 + _DATE_COLS, "вс"))

        # Выручка / Заказы / Остатки / СПП / Расходы РК / ДРР
        for sheet_name, start_col, end_col in [
            ("Выручка",    9, 104),
            ("Заказы",     9, 104),
            ("Остатки",    9, 104),
            ("СПП",        9, 79),
            ("Расходы РК", 3, 97),
            ("ДРР",        3, 97),
        ]:
            sid = _SHEET_IDS[sheet_name]
            reqs.append(color_scale(sid, 2, 1004, start_col, end_col))
            reqs.append(weekend_highlight(sid, 0, 5, start_col, end_col, "сб"))
            reqs.append(weekend_highlight(sid, 0, 5, start_col, end_col, "вс"))

        return reqs

    # ═════════════════════════════════════════════════════════════════════════
    # Step 3 — Write all formulas via values:batchUpdate
    # ═════════════════════════════════════════════════════════════════════════

    async def _write_all_formulas(self, spreadsheet_id: str) -> None:
        """Write formulas to all sheets using USER_ENTERED input mode."""
        value_ranges: list[dict] = []

        # ── Дата — B2 = start date ─────────────────────────────────────────
        value_ranges.append({
            "range": "'Дата'!B2",
            "values": [["2026-03-01"]],
        })

        # ── Общая — date series and all formulas ───────────────────────────
        value_ranges += self._formulas_obshaya()

        # ── ОП — per-SKU plan formulas ─────────────────────────────────────
        value_ranges += self._formulas_op()

        # ── Расходы РК ────────────────────────────────────────────────────
        value_ranges += self._formulas_raskhody()

        # ── ДРР ──────────────────────────────────────────────────────────
        value_ranges += self._formulas_drr()

        # ── Выручка ──────────────────────────────────────────────────────
        value_ranges += self._formulas_vyruchka()

        # ── Заказы ───────────────────────────────────────────────────────
        value_ranges += self._formulas_zakazy()

        # ── Остатки ──────────────────────────────────────────────────────
        value_ranges += self._formulas_ostatki()

        # ── Остатки Сумма ────────────────────────────────────────────────
        value_ranges += self._formulas_ostatki_summa()

        # ── Технический лист ─────────────────────────────────────────────
        value_ranges += self._formulas_tech_list()

        # ── СПП ──────────────────────────────────────────────────────────
        value_ranges += self._formulas_spp()

        # ── Склейка ──────────────────────────────────────────────────────
        value_ranges += self._formulas_skleyka()

        # Execute in chunks of 50 ranges (API limit per call)
        chunk_size = 50
        for i in range(0, len(value_ranges), chunk_size):
            chunk = value_ranges[i : i + chunk_size]
            body = {"valueInputOption": "USER_ENTERED", "data": chunk}
            await self._run_sync(
                self._service.spreadsheets()
                .values()
                .batchUpdate(spreadsheetId=spreadsheet_id, body=body)
                .execute
            )
            await asyncio.sleep(0.5)

        logger.info(f"Written {len(value_ranges)} formula ranges")

    # ─────────────────────────────────────────────────────────────────────────
    # Formula generators per sheet
    # ─────────────────────────────────────────────────────────────────────────

    def _formulas_obshaya(self) -> list[dict]:
        """
        Общая sheet formulas.
        Date series starts at E4 (column 5, 0-indexed col 4).
        186 date columns wide (E→GH).
        All array formulas entered in the leftmost cell of each row —
        Google Sheets automatically spills them right.
        IMPORTANT: All formulas use Russian function names and ; as separator.
        """
        ranges = []

        # Row 4: date series — E4='Дата'!B2, F4=E4+1, ...
        ranges.append({"range": "'Общая'!E4", "values": [["='Дата'!B2"]]})
        date_row = [[f"=E4+{i}" for i in range(1, _DATE_COLS)]]
        ranges.append({"range": "'Общая'!F4:GH4", "values": date_row})

        # ── SUMIFS rows — anchor in E + fill F:GH using correct column letters ──
        # Each row: anchor formula in col E (col index 5, 1-based), then fill right
        # _col_letter(5+i) correctly handles columns beyond Z (AA, AB, ... GH)

        def _sum_row(col_start_1based: int, row: int, sheet: str, val_col: str, date_col: str) -> list[dict]:
            """Build anchor + fill for a SUMIFS row on Общая."""
            results = []
            anchor_col = _col_letter(col_start_1based)
            anchor = (
                f"=ЕСЛИ(СУММЕСЛИМН('{sheet}'!${val_col}$2:${val_col}20000;"
                f"'{sheet}'!${date_col}$2:${date_col}20000;"
                f"{anchor_col}${row})>0;"
                f"СУММЕСЛИМН('{sheet}'!${val_col}$2:${val_col}20000;"
                f"'{sheet}'!${date_col}$2:${date_col}20000;"
                f"{anchor_col}${row});\"\")"
            )
            results.append({"range": f"'Общая'!{anchor_col}{row}", "values": [[anchor]]})
            fill = [
                [
                    (
                        f"=ЕСЛИ(СУММЕСЛИМН('{sheet}'!${val_col}$2:${val_col}20000;"
                        f"'{sheet}'!${date_col}$2:${date_col}20000;"
                        f"{_col_letter(col_start_1based + i)}${row})>0;"
                        f"СУММЕСЛИМН('{sheet}'!${val_col}$2:${val_col}20000;"
                        f"'{sheet}'!${date_col}$2:${date_col}20000;"
                        f"{_col_letter(col_start_1based + i)}${row});\"\")"
                    )
                    for i in range(1, _DATE_COLS)
                ]
            ]
            next_col = _col_letter(col_start_1based + 1)
            end_col = _col_letter(col_start_1based + _DATE_COLS - 1)
            results.append({"range": f"'Общая'!{next_col}{row}:{end_col}{row}", "values": fill})
            return results

        def _sum_row_ad(col_start: int, row: int, val_col: str, ad_type: int) -> list[dict]:
            """SUMIFS on РК Стата filtered by date + ad type."""
            results = []
            anchor_col = _col_letter(col_start)
            anchor = (
                f"=ЕСЛИ(СУММЕСЛИМН('РК Стата'!${val_col}$2:${val_col}5000;"
                f"'РК Стата'!$D$2:$D5000;{anchor_col}$4;"
                f"'РК Стата'!$B$2:$B5000;{ad_type})>0;"
                f"СУММЕСЛИМН('РК Стата'!${val_col}$2:${val_col}5000;"
                f"'РК Стата'!$D$2:$D5000;{anchor_col}$4;"
                f"'РК Стата'!$B$2:$B5000;{ad_type});\"\")"
            )
            results.append({"range": f"'Общая'!{anchor_col}{row}", "values": [[anchor]]})
            fill = [
                [
                    (
                        f"=ЕСЛИ(СУММЕСЛИМН('РК Стата'!${val_col}$2:${val_col}5000;"
                        f"'РК Стата'!$D$2:$D5000;{_col_letter(col_start + i)}$4;"
                        f"'РК Стата'!$B$2:$B5000;{ad_type})>0;"
                        f"СУММЕСЛИМН('РК Стата'!${val_col}$2:${val_col}5000;"
                        f"'РК Стата'!$D$2:$D5000;{_col_letter(col_start + i)}$4;"
                        f"'РК Стата'!$B$2:$B5000;{ad_type});\"\")"
                    )
                    for i in range(1, _DATE_COLS)
                ]
            ]
            nc = _col_letter(col_start + 1)
            ec = _col_letter(col_start + _DATE_COLS - 1)
            results.append({"range": f"'Общая'!{nc}{row}:{ec}{row}", "values": fill})
            return results

        # Row 5 (Сумма заказов) — Воронка col N, date col F
        ranges += _sum_row(5, 5, "Воронка продаж", "N", "F")

        # Row 6 (Количество заказов) — Воронка col M, date col F
        ranges += _sum_row(5, 6, "Воронка продаж", "M", "F")

        # Row 7 (ОЗ сумма) — array
        ranges.append({"range": "'Общая'!E7",
                       "values": [['=ЕСЛИ(E8:GH8*E11:GH11>0;E8:GH8*E11:GH11;"")'] ]})

        # Row 8 (Органика) — array
        ranges.append({"range": "'Общая'!E8",
                       "values": [['=ЕСЛИОШИБКА(ЕСЛИ(E6:GH6-E9:GH9=0;;E6:GH6-E9:GH9);"")'] ]})

        # Row 11 (Средняя цена) — array
        ranges.append({"range": "'Общая'!E11",
                       "values": [['=ЕСЛИОШИБКА(E5:GH5/E6:GH6;"")'] ]})

        # Row 13 (ДРР от Заказов) — array
        ranges.append({"range": "'Общая'!E13",
                       "values": [['=ЕСЛИ(ЕСЛИОШИБКА(E17:GH17/E7:GH7;)=0;;ЕСЛИОШИБКА(E17:GH17/E7:GH7;))'] ]})

        # Row 15 (ДРР от Продаж) — array
        ranges.append({"range": "'Общая'!E15",
                       "values": [['=ЕСЛИ(ЕСЛИОШИБКА(E17:GH17/E50:GH50;)=0;;ЕСЛИОШИБКА(E17:GH17/E50:GH50;))'] ]})

        # Row 17 (Расходы все РК) — array
        ranges.append({"range": "'Общая'!E17",
                       "values": [['=ЕСЛИОШИБКА(ЕСЛИ(E19:GH19+E18:GH18=0;;E19:GH19+E18:GH18);"")'] ]})

        # Row 18 (Расход Единая РК) type=8
        ranges += _sum_row_ad(5, 18, "H", 8)

        # Row 19 (Расход Ручная РК) type=9
        ranges += _sum_row_ad(5, 19, "H", 9)

        # CPM / CPC / CTR / CR array formulas
        array_formulas = [
            ("E21", "=ЕСЛИОШИБКА(E17:GH17/(E37:GH37/1000);)"),
            ("E22", "=ЕСЛИОШИБКА(E18:GH18/(E38:GH38/1000);)"),
            ("E23", "=ЕСЛИОШИБКА(E19:GH19/(E39:GH39/1000);)"),
            ("E25", "=ЕСЛИОШИБКА(E17:GH17/E41:GH41;)"),
            ("E26", "=ЕСЛИОШИБКА(E18:GH18/E42:GH42;)"),
            ("E27", "=ЕСЛИОШИБКА(E19:GH19/E43:GH43;)"),
            ("E29", "=ЕСЛИОШИБКА(ЕСЛИ(E41:GH41/E37:GH37=0;;E41:GH41/E37:GH37);)"),
            ("E30", "=ЕСЛИОШИБКА(E42:GH42/E38:GH38;)"),
            ("E31", "=ЕСЛИОШИБКА(E43:GH43/E39:GH39;)"),
            ("E33", "=ЕСЛИ(E35:GH35*E34:GH34=0;;E35:GH35*E34:GH34)"),
            ("E34", "=ЕСЛИОШИБКА(E8:GH8/E48:GH48;)"),
            ("E35", "=ЕСЛИОШИБКА(E48:GH48/E46:GH46;)"),
            ("E37", "=ЕСЛИ(E38:GH38+E39:GH39=0;;E38:GH38+E39:GH39)"),
            ("E41", "=ЕСЛИ(E42:GH42+E43:GH43=0;;E42:GH42+E43:GH43)"),
            ("E45", "=ЕСЛИОШИБКА(E47:GH47/(E46:GH46);)"),
            ("E47", '=ЕСЛИ(E46:GH46-E41:GH41>0;E46:GH46-E41:GH41;"")'),
        ]
        for cell, formula in array_formulas:
            ranges.append({"range": f"'Общая'!{cell}", "values": [[formula]]})

        # Row 38 (Показы Единая) type=8, col E
        ranges += _sum_row_ad(5, 38, "E", 8)

        # Row 39 (Показы Ручная) type=9, col E
        ranges += _sum_row_ad(5, 39, "E", 9)

        # Row 42 (Клики Единая) type=8, col F
        ranges += _sum_row_ad(5, 42, "F", 8)

        # Row 43 (Клики Ручная) type=9, col F
        ranges += _sum_row_ad(5, 43, "F", 9)

        # Row 46 (Переходов в карточку) — Воронка col G, date col F
        ranges += _sum_row(5, 46, "Воронка продаж", "G", "F")

        # Row 48 (Корзины) — Воронка col H, date col F
        ranges += _sum_row(5, 48, "Воронка продаж", "H", "F")

        # Row 50 (Сумма продаж) — Продажи col G, date col A
        def _sum_prodazhi_row(row: int, val_col: str) -> list[dict]:
            results = []
            anchor = (
                f"=ЕСЛИ(СУММЕСЛИМН('Продажи'!${val_col}$2:${val_col}5000;"
                f"'Продажи'!$A$2:$A5000;E$4)>0;"
                f"СУММЕСЛИМН('Продажи'!${val_col}$2:${val_col}5000;"
                f"'Продажи'!$A$2:$A5000;E$4);\"\")"
            )
            results.append({"range": f"'Общая'!E{row}", "values": [[anchor]]})
            fill = [[
                (
                    f"=ЕСЛИ(СУММЕСЛИМН('Продажи'!${val_col}$2:${val_col}5000;"
                    f"'Продажи'!$A$2:$A5000;{_col_letter(5+i)}$4)>0;"
                    f"СУММЕСЛИМН('Продажи'!${val_col}$2:${val_col}5000;"
                    f"'Продажи'!$A$2:$A5000;{_col_letter(5+i)}$4);\"\")"
                )
                for i in range(1, _DATE_COLS)
            ]]
            results.append({"range": f"'Общая'!F{row}:GH{row}", "values": fill})
            return results

        ranges += _sum_prodazhi_row(50, "G")  # Сумма продаж
        ranges += _sum_prodazhi_row(51, "F")  # Количество продаж

        # Col D averages
        avg_rows = [
            ("D5", "E5:GH5"), ("D6", "E6:GH6"), ("D7", "E7:GH7"),
            ("D8", "E8:GH8"), ("D18", "E18:GH18"), ("D19", "E19:GH19"),
        ]
        for cell, rng in avg_rows:
            ranges.append({"range": f"'Общая'!{cell}",
                           "values": [[f'=ЕСЛИОШИБКА(СРЗНАЧ({rng});"нет данных")']]})

        return ranges

    def _formulas_op(self) -> list[dict]:
        """ОП sheet: date series J5:GM5 + all daily metric formulas.
        All formulas use Russian syntax with ; as argument separator.
        """
        ranges = []
        # Date series (J=col10, 1-based; up to GM = col 10+185 = 195)
        ranges.append({"range": "'ОП'!J5", "values": [["='Дата'!B2"]]})
        date_row = [[f"=J5+{i}" for i in range(1, _DATE_COLS)]]
        ranges.append({"range": "'ОП'!K5:GM5", "values": date_row})

        # Row 6 (Заказов всего) — SUMIFS by SKU+date from Воронка col M
        ranges.append({"range": "'ОП'!J6", "values": [
            ["=ЕСЛИ(СУММЕСЛИМН('Воронка продаж'!$M$2:$M20000;"
             "'Воронка продаж'!$F$2:$F20000;J$5;"
             "'Воронка продаж'!$A$2:$A20000;$A$1)>0;"
             "СУММЕСЛИМН('Воронка продаж'!$M$2:$M20000;"
             "'Воронка продаж'!$F$2:$F20000;J$5;"
             "'Воронка продаж'!$A$2:$A20000;$A$1);\"\")"]
        ]})

        # Row 8 (Органические) = total - artificial
        ranges.append({"range": "'ОП'!J8",
                       "values": [['=ЕСЛИОШИБКА(ЕСЛИ(J6:GM6-J7:GM7=0;;J6:GM6-J7:GM7);"")'] ]})

        # Row 10 (Стоимость до СПП) = orders_rub / orders_count
        ranges.append({"range": "'ОП'!J10",
                       "values": [['=ЕСЛИОШИБКА(ОКРУГЛ(J16:GM16/J6:GM6;0);"")'] ]})

        # Row 12 (% СПП)
        ranges.append({"range": "'ОП'!J12",
                       "values": [['=ЕСЛИОШИБКА((J10:GM10-J11:GM11)/J10:GM10;"")'] ]})

        # Row 16 (Сумма заказов) — Воронка col N
        ranges.append({"range": "'ОП'!J16", "values": [
            ["=ЕСЛИ(СУММЕСЛИМН('Воронка продаж'!$N$2:$N20000;"
             "'Воронка продаж'!$F$2:$F20000;J$5;"
             "'Воронка продаж'!$A$2:$A20000;$A$1)>0;"
             "СУММЕСЛИМН('Воронка продаж'!$N$2:$N20000;"
             "'Воронка продаж'!$F$2:$F20000;J$5;"
             "'Воронка продаж'!$A$2:$A20000;$A$1);\"\")"]
        ]})

        # Row 17 (Расходы все) = array sum
        ranges.append({"range": "'ОП'!J17",
                       "values": [['=ЕСЛИ(J18:GM18+J19:GM19>0;J18:GM18+J19:GM19;"")'] ]})

        # Row 18 (Расход Единая) — SUMIFS type=8 + SKU filter
        ranges.append({"range": "'ОП'!J18", "values": [
            ["=ЕСЛИ(СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;J$5;"
             "'РК Стата'!$B$2:$B5000;8;"
             "'РК Стата'!$C$2:$C5000;$A$1)>0;"
             "СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;J$5;"
             "'РК Стата'!$B$2:$B5000;8;"
             "'РК Стата'!$C$2:$C5000;$A$1);\"\")"]
        ]})

        # Row 19 (Ручная) type=9
        ranges.append({"range": "'ОП'!J19", "values": [
            ["=ЕСЛИ(СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;J$5;"
             "'РК Стата'!$B$2:$B5000;9;"
             "'РК Стата'!$C$2:$C5000;$A$1)>0;"
             "СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;J$5;"
             "'РК Стата'!$B$2:$B5000;9;"
             "'РК Стата'!$C$2:$C5000;$A$1);\"\")"]
        ]})

        # CPM / CPC / CTR / CR array formulas
        op_arrays = [
            ("J24", '=ЕСЛИОШИБКА(J17:GM17/(J46:GM46/1000);"")'),
            ("J25", '=ЕСЛИОШИБКА(J18:GM18/(J42:GM42/1000);"")'),
            ("J26", '=ЕСЛИОШИБКА(J19:GM19/(J44:GM44/1000);"")'),
            ("J27", '=ЕСЛИОШИБКА(J17:GM17/J47:GM47;"")'),
            ("J28", '=ЕСЛИОШИБКА(J18:GM18/J43:GM43;"")'),
            ("J29", '=ЕСЛИОШИБКА(J19:GM19/J45:GM45;"")'),
            ("J30", '=ЕСЛИОШИБКА(J47:GM47/J46:GM46;"")'),
            ("J31", '=ЕСЛИОШИБКА(J43:GM43/J42:GM42;"")'),
            ("J32", '=ЕСЛИОШИБКА(J45:GM45/J44:GM44;"")'),
            ("J33", '=ЕСЛИОШИБКА(J50:GM50/J48:GM48;"")'),
            ("J34", '=ЕСЛИОШИБКА(J6:GM6/J50:GM50;"")'),
            ("J35", '=ЕСЛИОШИБКА(J51:GM51/J6:GM6;"")'),
            ("J36", '=ЕСЛИОШИБКА(J33:GM33*J34:GM34;"")'),
            ("J40", '=ЕСЛИОШИБКА(J17:GM17/J8:GM8;"")'),
            ("J41", '=ЕСЛИОШИБКА(J17:GM17/J51:GM51;"")'),
            ("J46", '=ЕСЛИ(J42:GM42+J44:GM44>0;J42:GM42+J44:GM44;"")'),
            ("J47", '=ЕСЛИ(J43:GM43+J45:GM45>0;J43:GM43+J45:GM45;"")'),
            ("J49", '=ЕСЛИ(J48:GM48-J47:GM47>0;J48:GM48-J47:GM47;"")'),
            ("J53", '=ЕСЛИ(J7:GM7*J10:GM10>0;J7:GM7*J10:GM10;"")'),
            ("J54", '=ЕСЛИ(J8:GM8*J10:GM10>0;J8:GM8*J10:GM10;"")'),
            ("J55", "=ЕСЛИОШИБКА(J17:GM17/J54:GM54;)"),
            ("J56", "=ЕСЛИОШИБКА(J17:GM17/J52:GM52;)"),
        ]
        for cell, formula in op_arrays:
            ranges.append({"range": f"'ОП'!{cell}", "values": [[formula]]})

        # Показы / Клики rows (42-45) — SUMIFS with SKU filter
        def _op_sumifs_ad(cell: str, val_col: str, ad_type: int) -> dict:
            return {"range": f"'ОП'!{cell}", "values": [
                [f"=ЕСЛИ(СУММЕСЛИМН('РК Стата'!${val_col}$2:${val_col}5000;"
                 f"'РК Стата'!$D$2:$D5000;{cell[0]}$5;"
                 f"'РК Стата'!$B$2:$B5000;{ad_type};"
                 f"'РК Стата'!$C$2:$C5000;$A$1)>0;"
                 f"СУММЕСЛИМН('РК Стата'!${val_col}$2:${val_col}5000;"
                 f"'РК Стата'!$D$2:$D5000;{cell[0]}$5;"
                 f"'РК Стата'!$B$2:$B5000;{ad_type};"
                 f"'РК Стата'!$C$2:$C5000;$A$1);\"\")"]
            ]}

        ranges.append(_op_sumifs_ad("J42", "E", 8))  # Показы Единая
        ranges.append(_op_sumifs_ad("J43", "F", 8))  # Клики Единая
        ranges.append(_op_sumifs_ad("J44", "E", 9))  # Показы Ручная
        ranges.append(_op_sumifs_ad("J45", "F", 9))  # Клики Ручная

        # Воронка rows — SUMIFS by date+SKU
        def _op_sumifs_funnel(cell: str, val_col: str) -> dict:
            col = cell[0]
            return {"range": f"'ОП'!{cell}", "values": [
                [f"=ЕСЛИ(СУММЕСЛИМН('Воронка продаж'!${val_col}$2:${val_col}20000;"
                 f"'Воронка продаж'!$F$2:$F20000;{col}$5;"
                 f"'Воронка продаж'!$A$2:$A20000;$A$1)>0;"
                 f"СУММЕСЛИМН('Воронка продаж'!${val_col}$2:${val_col}20000;"
                 f"'Воронка продаж'!$F$2:$F20000;{col}$5;"
                 f"'Воронка продаж'!$A$2:$A20000;$A$1);\"\")"]
            ]}

        ranges.append(_op_sumifs_funnel("J48", "G"))  # Переходов в карточку
        ranges.append(_op_sumifs_funnel("J50", "H"))  # Корзины
        ranges.append(_op_sumifs_funnel("J21", "L"))  # Остатки

        # Продажи rows
        def _op_sumifs_sales(cell: str, val_col: str) -> dict:
            col = cell[0]
            return {"range": f"'ОП'!{cell}", "values": [
                [f"=ЕСЛИ(СУММЕСЛИМН('Продажи'!${val_col}$2:${val_col}5000;"
                 f"'Продажи'!$A$2:$A5000;{col}$5;"
                 f"'Продажи'!$B$2:$B5000;$A$1)>0;"
                 f"СУММЕСЛИМН('Продажи'!${val_col}$2:${val_col}5000;"
                 f"'Продажи'!$A$2:$A5000;{col}$5;"
                 f"'Продажи'!$B$2:$B5000;$A$1);\"\")"]
            ]}

        ranges.append(_op_sumifs_sales("J51", "F"))  # Продажи шт
        ranges.append(_op_sumifs_sales("J52", "G"))  # Выкупы сумма

        # Row 22 (Дней хватит)
        ranges.append({"range": "'ОП'!J22",
                       "values": [['=ЕСЛИОШИБКА(J21/(СРЗНАЧ(H8:J8));"нет данных")']]})

        return ranges

    def _formulas_for_sku_sheet(
        self, sheet: str, date_start: str, date_series_end: str,
        date_row: int, data_start_row: int, n_rows: int,
        funnel_col: str, wb_col_row: str,
    ) -> list[dict]:
        """
        Generic formula builder for SKU-per-day sheets
        (Выручка, Заказы, Остатки, СПП, Расходы РК, ДРР).
        """
        ranges = []
        ranges.append({"range": f"'{sheet}'!{date_start}", "values": [["='Дата'!B2"]]})

        # SKU list from Технический лист
        ranges.append({"range": f"'{sheet}'!A{data_start_row}", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!B2:B1001;\"\")"]
        ]})
        ranges.append({"range": f"'{sheet}'!B{data_start_row}", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!C2:C1001;\"\")"]
        ]})
        return ranges

    def _formulas_raskhody(self) -> list[dict]:
        ranges = []
        ranges.append({"range": "'Расходы РК'!D2", "values": [["='Дата'!B2"]]})
        ranges.append({"range": "'Расходы РК'!A3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!B2:B1001;\"\")"]
        ]})
        ranges.append({"range": "'Расходы РК'!B3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!C2:C1001;\"\")"]
        ]})
        ranges.append({"range": "'Расходы РК'!D3", "values": [
            ["=ЕСЛИОШИБКА((СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;D$2;"
             "'РК Стата'!$C$2:$C5000;$B3));\"-\")"]
        ]})
        return ranges

    def _formulas_drr(self) -> list[dict]:
        ranges = []
        ranges.append({"range": "'ДРР'!D2", "values": [["='Дата'!B2"]]})
        ranges.append({"range": "'ДРР'!A3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!B2:B1001;\"\")"]
        ]})
        ranges.append({"range": "'ДРР'!B3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!C2:C1001;\"\")"]
        ]})
        ranges.append({"range": "'ДРР'!D3", "values": [
            ["=ЕСЛИОШИБКА(СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;D$2;"
             "'РК Стата'!$C$2:$C5000;$B3)/"
             "СУММЕСЛИМН('Воронка продаж'!$N$2:$N20000;"
             "'Воронка продаж'!$F$2:$F20000;D$2;"
             "'Воронка продаж'!$A$2:$A20000;$B3);\"Нет заказов\")"]
        ]})
        return ranges

    def _formulas_vyruchka(self) -> list[dict]:
        ranges = []
        ranges.append({"range": "'Выручка'!J2", "values": [["='Дата'!B2"]]})
        ranges.append({"range": "'Выручка'!A3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!B2:B1001;\"\")"]
        ]})
        ranges.append({"range": "'Выручка'!B3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!C2:C1001;\"\")"]
        ]})
        ranges.append({"range": "'Выручка'!J3", "values": [
            ["=ЕСЛИОШИБКА(СУММЕСЛИМН('Воронка продаж'!$N$2:$N20000;"
             "'Воронка продаж'!$F$2:$F20000;J$2;"
             "'Воронка продаж'!$A$2:$A20000;$B3);\"-\")"]
        ]})
        ranges.append({"range": "'Выручка'!D3", "values": [["=СУММ(J3:CV3)"]]})
        return ranges

    def _formulas_zakazy(self) -> list[dict]:
        ranges = []
        ranges.append({"range": "'Заказы'!J2", "values": [["='Дата'!B2"]]})
        ranges.append({"range": "'Заказы'!A3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!B2:B1001;\"\")"]
        ]})
        ranges.append({"range": "'Заказы'!B3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!C2:C1001;\"\")"]
        ]})
        ranges.append({"range": "'Заказы'!J3", "values": [
            ["=ЕСЛИОШИБКА(СУММЕСЛИМН('Воронка продаж'!$M$2:$M20000;"
             "'Воронка продаж'!$F$2:$F20000;J$2;"
             "'Воронка продаж'!$A$2:$A20000;$B3);\"-\")"]
        ]})
        ranges.append({"range": "'Заказы'!D3", "values": [["=СУММ(J3:CV3)"]]})
        return ranges

    def _formulas_ostatki(self) -> list[dict]:
        ranges = []
        ranges.append({"range": "'Остатки'!J2", "values": [["='Дата'!B2"]]})
        ranges.append({"range": "'Остатки'!A3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!B2:B1001;\"\")"]
        ]})
        ranges.append({"range": "'Остатки'!B3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!C2:C1001;\"\")"]
        ]})
        ranges.append({"range": "'Остатки'!J3", "values": [
            ["=ЕСЛИОШИБКА(СУММЕСЛИМН('Воронка продаж'!$L$2:$L20000;"
             "'Воронка продаж'!$F$2:$F20000;J$2;"
             "'Воронка продаж'!$A$2:$A20000;$B3);\"-\")"]
        ]})
        ranges.append({"range": "'Остатки'!D3", "values": [["=СУММ(J3:CV3)"]]})
        return ranges

    def _formulas_ostatki_summa(self) -> list[dict]:
        ranges = []
        ranges.append({"range": "'Остатки Сумма'!K2", "values": [["='Дата'!B2"]]})
        ranges.append({"range": "'Остатки Сумма'!A4", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!B2:B1001;\"\")"]
        ]})
        ranges.append({"range": "'Остатки Сумма'!B4", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!C2:C1001;\"\")"]
        ]})
        ranges.append({"range": "'Остатки Сумма'!K4", "values": [
            ["=ЕСЛИОШИБКА(СУММЕСЛИМН('Воронка продаж'!$L$2:$L20000;"
             "'Воронка продаж'!$F$2:$F20000;K$2;"
             "'Воронка продаж'!$A$2:$A20000;$B4)*$C4;\"-\")"]
        ]})
        ranges.append({"range": "'Остатки Сумма'!E4", "values": [["=СРЗНАЧ(K4:CW4)"]]})
        return ranges

    def _formulas_tech_list(self) -> list[dict]:
        """
        Технический лист — master SKU table populated from Артикулы.
        NOTE: QUERY function always uses English name in Google Sheets.
        """
        ranges = []
        ranges.append({"range": "'Технический лист'!A2", "values": [
            ["=ЕСЛИОШИБКА(QUERY('Артикулы'!A2:D2500;\"select A,B,C where D = TRUE order by A DESC\";0);\"\")"]
        ]})
        return ranges

    def _formulas_spp(self) -> list[dict]:
        ranges = []
        ranges.append({"range": "'СПП'!J2", "values": [["='Дата'!B2"]]})
        ranges.append({"range": "'СПП'!A3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!B2:B1001;\"\")"]
        ]})
        ranges.append({"range": "'СПП'!B3", "values": [
            ["=ЕСЛИОШИБКА('Технический лист'!C2:C1001;\"\")"]
        ]})
        # SPP % = 1 - (price_with_spp / avg_price_without_spp)
        spp_formula = (
            "=ЕСЛИОШИБКА("
            "ЕСЛИ("
            "(1-СУММЕСЛИМН('Воронка продаж'!$S$2:$S20000;"
            "'Воронка продаж'!$F$2:$F20000;J$2;"
            "'Воронка продаж'!$A$2:$A20000;$B3)/"
            "(СУММЕСЛИМН('Воронка продаж'!$N$2:$N20000;"
            "'Воронка продаж'!$F$2:$F20000;J$2;"
            "'Воронка продаж'!$A$2:$A20000;$B3)/"
            "СУММЕСЛИМН('Воронка продаж'!$M$2:$M20000;"
            "'Воронка продаж'!$F$2:$F20000;J$2;"
            "'Воронка продаж'!$A$2:$A20000;$B3)))<1;"
            "(1-СУММЕСЛИМН('Воронка продаж'!$S$2:$S20000;"
            "'Воронка продаж'!$F$2:$F20000;J$2;"
            "'Воронка продаж'!$A$2:$A20000;$B3)/"
            "(СУММЕСЛИМН('Воронка продаж'!$N$2:$N20000;"
            "'Воронка продаж'!$F$2:$F20000;J$2;"
            "'Воронка продаж'!$A$2:$A20000;$B3)/"
            "СУММЕСЛИМН('Воронка продаж'!$M$2:$M20000;"
            "'Воронка продаж'!$F$2:$F20000;J$2;"
            "'Воронка продаж'!$A$2:$A20000;$B3)));"
            "\"-\");\"-\")"
        )
        ranges.append({"range": "'СПП'!J3", "values": [[spp_formula]]})
        return ranges

    def _formulas_skleyka(self) -> list[dict]:
        """
        Склейка — group aggregation view.
        All formulas use Russian syntax with ; as separator.
        """
        ranges = []
        ranges.append({"range": "'Склейка'!F9", "values": [["='Дата'!B2"]]})

        # Group sum row
        ranges.append({"range": "'Склейка'!F11", "values": [
            ['=ЕСЛИ(СУММ(F12:F22)=0;"";СУММ(F12:F22))']
        ]})

        # SKU-level orders rubles
        ranges.append({"range": "'Склейка'!F12", "values": [
            ["=ЕСЛИОШИБКА(СУММЕСЛИМН('Воронка продаж'!$N$2:$N20000;"
             "'Воронка продаж'!$F$2:$F20000;F$9;"
             "'Воронка продаж'!$A$2:$A20000;$B12);\"-\")"]
        ]})

        # ДРР row
        ranges.append({"range": "'Склейка'!F24", "values": [
            ['=ЕСЛИОШИБКА((F141+F128)/F11;"")']
        ]})

        # Average price
        ranges.append({"range": "'Склейка'!F37", "values": [
            ['=ЕСЛИОШИБКА(F11/F50;"")']
        ]})

        # Orders count group sum
        ranges.append({"range": "'Склейка'!F50", "values": [
            ['=ЕСЛИ(СУММ(F51:F61)=0;"";СУММ(F51:F61))']
        ]})

        # Orders count SKU-level
        ranges.append({"range": "'Склейка'!F51", "values": [
            ["=ЕСЛИОШИБКА(СУММЕСЛИМН('Воронка продаж'!$M$2:$M20000;"
             "'Воронка продаж'!$F$2:$F20000;F$9;"
             "'Воронка продаж'!$A$2:$A20000;$B51);\"-\")"]
        ]})

        # Ad spend Единая РК
        ranges.append({"range": "'Склейка'!F128", "values": [
            ["=ЕСЛИ(СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;F$9;"
             "'РК Стата'!$B$2:$B5000;8;"
             "'РК Стата'!$C$2:$C5000;$B128)>0;"
             "СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;F$9;"
             "'РК Стата'!$B$2:$B5000;8;"
             "'РК Стата'!$C$2:$C5000;$B128);\"\")"]
        ]})

        # Ad spend Ручная РК
        ranges.append({"range": "'Склейка'!F141", "values": [
            ["=ЕСЛИ(СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;F$9;"
             "'РК Стата'!$B$2:$B5000;9;"
             "'РК Стата'!$C$2:$C5000;$B141)>0;"
             "СУММЕСЛИМН('РК Стата'!$H$2:$H5000;"
             "'РК Стата'!$D$2:$D5000;F$9;"
             "'РК Стата'!$B$2:$B5000;9;"
             "'РК Стата'!$C$2:$C5000;$B141);\"\")"]
        ]})

        # Stock
        ranges.append({"range": "'Склейка'!F233", "values": [
            ["=ЕСЛИОШИБКА(СУММЕСЛИМН('Воронка продаж'!$L$2:$L20000;"
             "'Воронка продаж'!$F$2:$F20000;F$9;"
             "'Воронка продаж'!$A$2:$A20000;$B233);\"-\")"]
        ]})

        # Days remaining
        ranges.append({"range": "'Склейка'!H246", "values": [
            ['=ЕСЛИОШИБКА((H233/СРЗНАЧ(F51:H51))/$E246;"")']
        ]})

        return ranges

    # ═════════════════════════════════════════════════════════════════════════
    # Execution helpers
    # ═════════════════════════════════════════════════════════════════════════

    async def _execute_batch(
        self, spreadsheet_id: str, requests: list[dict]
    ) -> None:
        """Execute batchUpdate requests in chunks of 200."""
        chunk_size = 200
        for i in range(0, len(requests), chunk_size):
            chunk = requests[i : i + chunk_size]
            body = {"requests": chunk}
            await self._run_sync(
                self._service.spreadsheets()
                .batchUpdate(spreadsheetId=spreadsheet_id, body=body)
                .execute
            )
            await asyncio.sleep(0.3)
        logger.debug(f"Executed {len(requests)} batchUpdate requests")

    @staticmethod
    async def _run_sync(func) -> Any:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, func)
