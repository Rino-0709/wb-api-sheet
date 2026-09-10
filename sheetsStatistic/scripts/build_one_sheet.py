"""
Minimal template builder — creates ONE working spreadsheet with:
  - Дата       (start-date anchor B2)
  - Артикулы   (SKU registry, 4 cols)
  - Воронка продаж  (raw funnel headers — data written by update job)
  - Общая      (aggregate dashboard with Russian formulas)

Run to verify Russian formula syntax works before building all 21 sheets:
    python -m scripts.build_one_sheet

After running, open the printed URL and confirm no #ERROR! in formulas.
"""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from loguru import logger
from services.sheets.auth import get_drive_service, get_sheets_service
from config import settings


# ── helpers ───────────────────────────────────────────────────────────────────

def _col_letter(n: int) -> str:
    """1-based column number → spreadsheet letter(s): 1→A, 27→AA, 190→GH."""
    result = ""
    while n > 0:
        n, remainder = divmod(n - 1, 26)
        result = chr(65 + remainder) + result
    return result


_DATE_COLS = 186   # E(col5)→GH(col190)

_SHEET_IDS = {
    "Общая":          0,
    "Артикулы":       1,
    "Дата":           2,
    "Воронка продаж": 3,
    "Продажи":        4,
    "РК Стата":       5,
}

_CLR_HEADER = {"red": 0.851, "green": 0.918, "blue": 0.827}   # #D9EAD3
_CLR_INPUT  = {"red": 1.0,   "green": 0.6,   "blue": 0.0}     # #FF9900


async def _run(func):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, func)


# ── sheet creation ─────────────────────────────────────────────────────────────

async def create_spreadsheet(service, drive, title: str) -> str:
    """Create blank spreadsheet and (optionally) move it into DRIVE_FOLDER_ID."""
    body = {
        "properties": {"title": title, "locale": "ru_RU"},
        "sheets": [{"properties": {"title": "Sheet1", "sheetId": 0}}],
    }
    result = await _run(service.spreadsheets().create(body=body).execute)
    sid: str = result["spreadsheetId"]
    logger.info(f"Created: {sid}")

    folder_id = settings.drive_folder_id
    if folder_id:
        await _run(
            drive.files()
            .update(fileId=sid, addParents=folder_id, removeParents="root", fields="id,parents")
            .execute
        )
        logger.info(f"Moved into folder {folder_id}")
    return sid


# ── structural batchUpdate requests ───────────────────────────────────────────

def _build_structural_requests() -> list[dict]:
    reqs: list[dict] = []

    # Rename Sheet1 → Общая, add the other sheets
    reqs.append({"updateSheetProperties": {
        "properties": {"sheetId": 0, "title": "Общая"},
        "fields": "title",
    }})
    for name, sid in _SHEET_IDS.items():
        if sid == 0:
            continue
        reqs.append({"addSheet": {"properties": {"sheetId": sid, "title": name, "index": sid}}})

    # Grid sizes + freeze panes
    sheet_props = [
        ("Общая",          4, 4, 55,    195),
        ("Артикулы",       1, 0, 2510,  4),
        ("Дата",           0, 0, 10,    3),
        ("Воронка продаж", 1, 0, 20000, 22),
        ("Продажи",        1, 0, 5000,  8),
        ("РК Стата",       1, 0, 5000,  12),
    ]
    for name, fr, fc, rows, cols in sheet_props:
        reqs.append({"updateSheetProperties": {
            "properties": {
                "sheetId": _SHEET_IDS[name],
                "gridProperties": {
                    "rowCount": rows, "columnCount": cols,
                    "frozenRowCount": fr, "frozenColumnCount": fc,
                },
            },
            "fields": "gridProperties",
        }})

    # Column widths — Общая cols A-D
    for col, px in [(0, 255), (1, 97), (2, 172), (3, 90)]:
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": 0, "dimension": "COLUMNS",
                      "startIndex": col, "endIndex": col + 1},
            "properties": {"pixelSize": px}, "fields": "pixelSize",
        }})
    # Column widths — Дата
    for col, px in [(0, 345), (1, 225), (2, 345)]:
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": _SHEET_IDS["Дата"], "dimension": "COLUMNS",
                      "startIndex": col, "endIndex": col + 1},
            "properties": {"pixelSize": px}, "fields": "pixelSize",
        }})

    # Header fills on raw sheets
    def _fill(name, r1, r2, c1, c2, color):
        return {"repeatCell": {
            "range": {"sheetId": _SHEET_IDS[name],
                      "startRowIndex": r1, "endRowIndex": r2,
                      "startColumnIndex": c1, "endColumnIndex": c2},
            "cell": {"userEnteredFormat": {"backgroundColor": color,
                                           "textFormat": {"bold": True}}},
            "fields": "userEnteredFormat(backgroundColor,textFormat)",
        }}

    reqs.append(_fill("Воронка продаж", 0, 1, 0, 22, _CLR_HEADER))
    reqs.append(_fill("Продажи",        0, 1, 0, 8,  _CLR_HEADER))
    reqs.append(_fill("РК Стата",       0, 1, 0, 12, _CLR_HEADER))
    reqs.append(_fill("Артикулы",       0, 2, 0, 4,  _CLR_HEADER))
    reqs.append(_fill("Дата",           1, 2, 1, 2,  _CLR_INPUT))

    return reqs


# ── static values ─────────────────────────────────────────────────────────────

def _build_static_values() -> list[dict]:
    """updateCells requests for headers and labels."""
    reqs: list[dict] = []

    def _s(sid, row, col, text):
        return {"updateCells": {
            "rows": [{"values": [{"userEnteredValue": {"stringValue": text}}]}],
            "fields": "userEnteredValue",
            "start": {"sheetId": sid, "rowIndex": row, "columnIndex": col},
        }}

    # Дата
    sid = _SHEET_IDS["Дата"]
    reqs.append(_s(sid, 1, 0, "Дата начала аналитики →"))
    reqs.append(_s(sid, 1, 2, "← Поменять, если столбцы закончились"))

    # Воронка продаж headers
    sid = _SHEET_IDS["Воронка продаж"]
    for col, h in enumerate([
        "Артикул WB", "Артикул продавца", "Название бренд", "Название предмета",
        "Начало периода", "Конец периода", "Количество переходов в карточку товара",
        "Положили в корзину шт", "Конверсия в корзину", "Конверсия в заказ",
        "Процент выкупа", "Остатки", "Заказы", "Заказы руб", "Продажи",
        "Продажи руб", "Отмены", "Отмены руб", "Цена с СПП",
        "Скидка ВБ Кошелек", "Последние отзывы",
    ]):
        reqs.append(_s(sid, 0, col, h))

    # Продажи headers
    sid = _SHEET_IDS["Продажи"]
    for col, h in enumerate([
        "Дата", "Артикул WB", "Артикул продавца", "Название бренда",
        "СПП", "Количество", "Сумма продаж",
    ]):
        reqs.append(_s(sid, 0, col, h))

    # РК Стата headers
    sid = _SHEET_IDS["РК Стата"]
    for col, h in enumerate([
        "ID рк", "Тип рк (8=Единая, 9=Ручная)", "Артикул WB", "Дата",
        "Просмотры", "Клики", "Заказы", "Сумма трат", "CPC", "CTR",
    ]):
        reqs.append(_s(sid, 0, col, h))

    # Артикулы headers
    sid = _SHEET_IDS["Артикулы"]
    for col, h in enumerate(["Группы", "Артикул ВБ", "Артикул Продавца", "Активен"]):
        reqs.append(_s(sid, 1, col, h))

    # Общая — column header row 4 (row index 3)
    sid = _SHEET_IDS["Общая"]
    reqs.append(_s(sid, 3, 1, "Как заполняется"))
    reqs.append(_s(sid, 3, 2, "График"))
    reqs.append(_s(sid, 3, 3, "1 Заказ"))

    # Общая — metric labels (col A, row index = metric_row - 1 because 0-indexed)
    obshaya_labels = [
        (4,  "Сумма заказов",                          "API"),
        (5,  "Количество Заказов",                     "API"),
        (6,  "Сумма OЗ (органические заказы)",         "Авто"),
        (7,  "Заказы Органика",                        "Авто"),
        (8,  "Заказы Искусственные",                   "Авто"),
        (10, "Средняя цена",                           "API"),
        (12, "ДРР от Заказов",                         "Авто"),
        (14, "ДРР от Продаж",                          "Авто"),
        (16, "Расходы рекламу (Все РК)",               "Авто"),
        (17, "Расход: Единая РК",                      "API"),
        (18, "Расход: Ручная РК",                      "API"),
        (20, "Общая ставка CPM (Все РК)",              "Авто"),
        (21, "Ставка: Единая РК",                      "Авто"),
        (22, "Ставка: Ручная РК",                      "Авто"),
        (24, "Общий CPC (Все РК)",                     "Авто"),
        (25, "CPC: Единая РК",                         "Авто"),
        (26, "CPC: Ручная РК",                         "Авто"),
        (28, "Общий CTR (Все РК)",                     "Авто"),
        (29, "CTR: Единая РК",                         "Авто"),
        (30, "CTR: Ручная РК",                         "Авто"),
        (32, "СR (%)",                                 "Авто"),
        (33, "Конверсия в Заказ (%)",                  "Авто"),
        (34, "Конверсия в Корзину (%)",                "Авто"),
        (36, "Сумма Показов (Все РК)",                 "Авто"),
        (37, "Показы: Единая РК",                      "API"),
        (38, "Показы: Ручная РК",                      "API"),
        (40, "Сумма кликов (Все РК)",                  "Авто"),
        (41, "Клики: Единая РК",                       "API"),
        (42, "Клики: Ручная РК",                       "API"),
        (44, "% нерекламных кликов",                   "Авто"),
        (45, "Переходов в карточку (воронка)",         "API"),
        (46, "Органических переходов в карточку",      "Авто"),
        (47, "Количество корзин из Воронки",           "API"),
        (49, "Сумма Продаж",                           "API"),
        (50, "Количество продаж",                      "API"),
    ]
    for row_1based, label, method in obshaya_labels:
        row = row_1based - 1   # convert to 0-indexed
        reqs.append(_s(sid, row, 0, label))
        reqs.append(_s(sid, row, 1, method))

    return reqs


# ── formula values (USER_ENTERED) ─────────────────────────────────────────────

def _build_formulas() -> list[dict]:
    """value_ranges for values:batchUpdate with USER_ENTERED (Russian syntax)."""
    vr: list[dict] = []

    # ── Дата — B2 = start date ─────────────────────────────────────────────────
    vr.append({"range": "'Дата'!B2", "values": [["2026-03-01"]]})

    # ── Общая — date row E4:GH4 ────────────────────────────────────────────────
    vr.append({"range": "'Общая'!E4", "values": [["='Дата'!B2"]]})
    vr.append({"range": "'Общая'!F4:GH4",
               "values": [[f"=E4+{i}" for i in range(1, _DATE_COLS)]]})

    # ── helper: СУММЕСЛИМН row (воронка) ──────────────────────────────────────
    def _vr_funnel(gs_row: int, val_col: str) -> None:
        """Row in Общая keyed on Воронка продаж col val_col by date (col F)."""
        for i in range(_DATE_COLS):
            col = _col_letter(5 + i)    # 5 = E (1-based)
            f = (
                f"=ЕСЛИ(СУММЕСЛИМН('Воронка продаж'!${val_col}$2:${val_col}20000;"
                f"'Воронка продаж'!$F$2:$F20000;{col}$4)>0;"
                f"СУММЕСЛИМН('Воронка продаж'!${val_col}$2:${val_col}20000;"
                f"'Воронка продаж'!$F$2:$F20000;{col}$4);\"\")"
            )
            vr.append({"range": f"'Общая'!{col}{gs_row}", "values": [[f]]})

    def _vr_rk_stata(gs_row: int, val_col: str, ad_type: int) -> None:
        """Row in Общая keyed on РК Стата col val_col, date col D, type col B."""
        for i in range(_DATE_COLS):
            col = _col_letter(5 + i)
            f = (
                f"=ЕСЛИ(СУММЕСЛИМН('РК Стата'!${val_col}$2:${val_col}5000;"
                f"'РК Стата'!$D$2:$D5000;{col}$4;"
                f"'РК Стата'!$B$2:$B5000;{ad_type})>0;"
                f"СУММЕСЛИМН('РК Стата'!${val_col}$2:${val_col}5000;"
                f"'РК Стата'!$D$2:$D5000;{col}$4;"
                f"'РК Стата'!$B$2:$B5000;{ad_type});\"\")"
            )
            vr.append({"range": f"'Общая'!{col}{gs_row}", "values": [[f]]})

    def _vr_prodazhi(gs_row: int, val_col: str) -> None:
        """Row in Общая keyed on Продажи col val_col, date col A."""
        for i in range(_DATE_COLS):
            col = _col_letter(5 + i)
            f = (
                f"=ЕСЛИ(СУММЕСЛИМН('Продажи'!${val_col}$2:${val_col}5000;"
                f"'Продажи'!$A$2:$A5000;{col}$4)>0;"
                f"СУММЕСЛИМН('Продажи'!${val_col}$2:${val_col}5000;"
                f"'Продажи'!$A$2:$A5000;{col}$4);\"\")"
            )
            vr.append({"range": f"'Общая'!{col}{gs_row}", "values": [[f]]})

    # Row 5 — Сумма заказов (Воронка col N)
    _vr_funnel(5, "N")
    # Row 6 — Количество заказов (Воронка col M)
    _vr_funnel(6, "M")
    # Row 18 — Расход Единая РК type=8, spend col H
    _vr_rk_stata(18, "H", 8)
    # Row 19 — Расход Ручная РК type=9
    _vr_rk_stata(19, "H", 9)
    # Row 38 — Показы Единая РК type=8, imps col E
    _vr_rk_stata(38, "E", 8)
    # Row 39 — Показы Ручная РК type=9
    _vr_rk_stata(39, "E", 9)
    # Row 42 — Клики Единая РК type=8, clicks col F
    _vr_rk_stata(42, "F", 8)
    # Row 43 — Клики Ручная РК type=9
    _vr_rk_stata(43, "F", 9)
    # Row 46 — Переходов в карточку (Воронка col G)
    _vr_funnel(46, "G")
    # Row 48 — Корзины (Воронка col H)
    _vr_funnel(48, "H")
    # Row 50 — Сумма продаж
    _vr_prodazhi(50, "G")
    # Row 51 — Количество продаж
    _vr_prodazhi(51, "F")

    # ── Array / spill formulas (entered once, spill across date range) ─────────
    array_cells = [
        # row 7: ОЗ сумма = organic_count × avg_price
        ("'Общая'!E7",  '=ЕСЛИ(E8:GH8*E11:GH11>0;E8:GH8*E11:GH11;"")'),
        # row 8: Органика = total - artificial
        ("'Общая'!E8",  '=ЕСЛИОШИБКА(ЕСЛИ(E6:GH6-E9:GH9=0;;E6:GH6-E9:GH9);"")'),
        # row 11: Средняя цена
        ("'Общая'!E11", '=ЕСЛИОШИБКА(E5:GH5/E6:GH6;"")'),
        # row 13: ДРР от заказов
        ("'Общая'!E13", '=ЕСЛИ(ЕСЛИОШИБКА(E17:GH17/E7:GH7;)=0;;ЕСЛИОШИБКА(E17:GH17/E7:GH7;))'),
        # row 15: ДРР от продаж
        ("'Общая'!E15", '=ЕСЛИ(ЕСЛИОШИБКА(E17:GH17/E50:GH50;)=0;;ЕСЛИОШИБКА(E17:GH17/E50:GH50;))'),
        # row 17: Расходы все РК
        ("'Общая'!E17", '=ЕСЛИОШИБКА(ЕСЛИ(E19:GH19+E18:GH18=0;;E19:GH19+E18:GH18);"")'),
        # CPM rows 21-23
        ("'Общая'!E21", "=ЕСЛИОШИБКА(E17:GH17/(E37:GH37/1000);)"),
        ("'Общая'!E22", "=ЕСЛИОШИБКА(E18:GH18/(E38:GH38/1000);)"),
        ("'Общая'!E23", "=ЕСЛИОШИБКА(E19:GH19/(E39:GH39/1000);)"),
        # CPC rows 25-27
        ("'Общая'!E25", "=ЕСЛИОШИБКА(E17:GH17/E41:GH41;)"),
        ("'Общая'!E26", "=ЕСЛИОШИБКА(E18:GH18/E42:GH42;)"),
        ("'Общая'!E27", "=ЕСЛИОШИБКА(E19:GH19/E43:GH43;)"),
        # CTR rows 29-31
        ("'Общая'!E29", "=ЕСЛИОШИБКА(ЕСЛИ(E41:GH41/E37:GH37=0;;E41:GH41/E37:GH37);)"),
        ("'Общая'!E30", "=ЕСЛИОШИБКА(E42:GH42/E38:GH38;)"),
        ("'Общая'!E31", "=ЕСЛИОШИБКА(E43:GH43/E39:GH39;)"),
        # CR rows 33-35
        ("'Общая'!E33", "=ЕСЛИ(E35:GH35*E34:GH34=0;;E35:GH35*E34:GH34)"),
        ("'Общая'!E34", "=ЕСЛИОШИБКА(E8:GH8/E48:GH48;)"),
        ("'Общая'!E35", "=ЕСЛИОШИБКА(E48:GH48/E46:GH46;)"),
        # Показы total row 37
        ("'Общая'!E37", "=ЕСЛИ(E38:GH38+E39:GH39=0;;E38:GH38+E39:GH39)"),
        # Клики total row 41
        ("'Общая'!E41", "=ЕСЛИ(E42:GH42+E43:GH43=0;;E42:GH42+E43:GH43)"),
        # % нерекламных кликов row 45
        ("'Общая'!E45", "=ЕСЛИОШИБКА(E47:GH47/(E46:GH46);)"),
        # Органических переходов row 47 = total - ad clicks
        ("'Общая'!E47", '=ЕСЛИ(E46:GH46-E41:GH41>0;E46:GH46-E41:GH41;"")'),
    ]
    for rng, formula in array_cells:
        vr.append({"range": rng, "values": [[formula]]})

    # Col D averages for Общая
    for cell, src in [
        ("'Общая'!D5",  "E5:GH5"),
        ("'Общая'!D6",  "E6:GH6"),
        ("'Общая'!D18", "E18:GH18"),
        ("'Общая'!D19", "E19:GH19"),
    ]:
        vr.append({"range": cell, "values": [[f'=ЕСЛИОШИБКА(СРЗНАЧ({src});"нет данных")']]})

    return vr


# ── main ──────────────────────────────────────────────────────────────────────

async def main() -> None:
    logger.info("Building single-sheet test template (Общая + raw data sheets)…")

    svc   = get_sheets_service()
    drive = get_drive_service()

    spreadsheet_id = await create_spreadsheet(
        svc, drive, "WB Statistic — Общая (test)"
    )

    # 1. Structural batchUpdate
    structural = _build_structural_requests()
    structural += _build_static_values()

    chunk = 200
    for i in range(0, len(structural), chunk):
        await _run(
            svc.spreadsheets()
            .batchUpdate(spreadsheetId=spreadsheet_id,
                         body={"requests": structural[i:i+chunk]})
            .execute
        )
        await asyncio.sleep(0.3)
    logger.info("Structural requests done")

    # 2. Formulas via values:batchUpdate USER_ENTERED
    formulas = _build_formulas()
    logger.info(f"Writing {len(formulas)} formula cells…")

    chunk = 50
    for i in range(0, len(formulas), chunk):
        await _run(
            svc.spreadsheets()
            .values()
            .batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"valueInputOption": "USER_ENTERED", "data": formulas[i:i+chunk]},
            )
            .execute
        )
        await asyncio.sleep(0.5)
    logger.info("Formulas written")

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print("\n" + "=" * 62)
    print("✅  Test sheet created!")
    print(f"   URL: {url}")
    print("\nOpen and verify:")
    print("  • Sheet 'Общая' row 4 should show dates starting 2026-03-01")
    print("  • Rows 5/6/18/19/38/39/42/43/46/48/50/51 should be empty")
    print("    (no data yet — correct, no errors means formulas are valid)")
    print("  • Rows 7/8/11/13/15/17/21-31/33-35/37/41/45/47 should be")
    print("    empty or 0 (spill arrays — no errors means syntax is OK)")
    print("=" * 62 + "\n")


if __name__ == "__main__":
    asyncio.run(main())
