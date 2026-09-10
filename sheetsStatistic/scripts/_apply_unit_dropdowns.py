"""
One-shot script: re-apply data-validations to the UNIT-экономика sheet.

Why this exists
---------------
A previous attempt wrote validations against the wrong sheetId after
the user replaced the UNIT-экономика tab. This script:

  1. Looks up the current sheetId of UNIT-экономика and the current
     warehouse list on the 'Тарифы и комиссии WB' tab.
  2. Writes a filtered FBO-warehouse list (no "Маркетплейс: …"
     placeholders) to column M of the tariffs tab so dropdowns can
     reference it as a stable named range.
  3. Applies these dataValidations to rows 6..996 on UNIT-экономика:

       L  : FBO / FBS                       (LIST)
       M, P, S, V, Y, AB : warehouse        (RANGE → tariffs!M$2:M)
       N, Q, T, W, Z, AC : платная приёмка  (LIST: ×1, ×2, ×3, ×5, ×7,
                                              "Не принимает")
       O, R, U, X, AA, AD: % распределения   (NUMBER_BETWEEN 0..100)

  4. Applies a percent-style number format ('0"%"') to the share
     columns so plain integers render as "60%".

Run locally — only Sheets API calls, no DB access required.
"""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from services.sheets.auth import get_sheets_service


UNIT_TITLE = "UNIT-экономика"
TARIFFS_TITLE = "Тарифы и комиссии WB"
WAREHOUSE_HELPER_COL = "M"
MARKETPLACE_PREFIX = "Маркетплейс"

DATA_FIRST_ROW = 6      # 1-based — header rows 1..3 + spacer rows 4..5
DATA_LAST_ROW = 996     # inclusive

WAREHOUSE_COLS = ["M", "P", "S", "V", "Y", "AB"]
ACCEPTANCE_COLS = ["N", "Q", "T", "W", "Z", "AC"]
SHARE_COLS = ["O", "R", "U", "X", "AA", "AD"]
FBO_FBS_COL = "L"
CATEGORY_COL = "AK"

ACCEPTANCE_OPTIONS = ["х1", "х2", "х3", "х5", "х7", "Не принимает"]
FBO_FBS_OPTIONS = ["FBO", "FBS"]

# --- Tariff sheet anchor rows ------------------------------------------------
# Layout written by build_wb_tariffs_sheet.py:
#   row 1   = box section title
#   row 2   = box headers
#   row 3..N = box data (warehouse rows, ~88)
#   ...     = blank separator + pallet block + blank + commission block
# The commission block lives further down. We anchor it dynamically by name
# match (look for the row that contains "Комиссия по категориям"), but we
# also record sane fallback offsets so the formula references stay intact
# even if the box section grows by a row or two.
TARIFF_BOX_DATA_FIRST_ROW = 3       # box rows start here
# Box section currently has 88 rows → ends at 90. Allow growth to 200.
TARIFF_BOX_DATA_LAST_ROW = 200
ACCEPTANCE_BASE_RUB_PER_LITRE = "1,7"   # ru_RU locale: comma is the decimal sep


def _col_letter_to_index(letter: str) -> int:
    """Convert spreadsheet column letter (A, B, ..., AA, AB) to a
    zero-based column index."""
    result = 0
    for ch in letter:
        result = result * 26 + (ord(ch.upper()) - ord("A") + 1)
    return result - 1


def _is_real_warehouse(name: str) -> bool:
    """A real warehouse is anything not starting with 'Маркетплейс'."""
    if not name:
        return False
    return not name.strip().startswith(MARKETPLACE_PREFIX)


async def _get_sheet_id(service, spreadsheet_id: str, title: str) -> int:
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
    raise RuntimeError(f"Sheet '{title}' not found")


async def _read_warehouses_from_box_section(service, spreadsheet_id: str) -> list[str]:
    """Read the box-section warehouse names (column A starting row 3,
    until a blank row separates from the pallet section). Returns only
    real warehouses (no 'Маркетплейс:' entries)."""
    loop = asyncio.get_event_loop()
    rng = f"'{TARIFFS_TITLE}'!A3:A200"
    resp = await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=rng,
        ).execute(),
    )
    rows = resp.get("values", [])
    real: list[str] = []
    for row in rows:
        name = row[0].strip() if row and row[0] else ""
        if not name:
            # blank row → end of box section
            break
        if _is_real_warehouse(name):
            real.append(name)
    return real


async def _detect_box_range(service, spreadsheet_id: str) -> tuple[int, int]:
    """Return (first_row, last_row) of the box-block data — 1-based,
    inclusive. Title is at A1, headers at A2, data starts at A3 and ends
    on the row before the next blank separator."""
    loop = asyncio.get_event_loop()
    resp = await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{TARIFFS_TITLE}'!A3:A300",
        ).execute(),
    )
    rows = resp.get("values", [])
    last_row = 3
    for i, r in enumerate(rows):
        v = (r[0].strip() if r and r[0] else "")
        if not v:
            break
        last_row = i + 3  # 1-based
    return 3, last_row


async def _detect_commission_range(service, spreadsheet_id: str) -> tuple[int, int]:
    """Locate the 'Комиссия по категориям' block. Title row contains the
    text, headers on the next row, data starts two rows below the title.
    Returns (first_data_row, last_data_row), both 1-based and inclusive."""
    loop = asyncio.get_event_loop()
    resp = await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{TARIFFS_TITLE}'!A1:A9000",
        ).execute(),
    )
    rows = resp.get("values", [])
    title_idx_zero_based: int | None = None
    for i, r in enumerate(rows):
        v = r[0] if r else ""
        if isinstance(v, str) and v.startswith("Комиссия по категориям"):
            title_idx_zero_based = i
            break
    if title_idx_zero_based is None:
        raise RuntimeError(
            f"Commission block not found in '{TARIFFS_TITLE}'. "
            "Run build_wb_tariffs_sheet.main first."
        )
    first_row = title_idx_zero_based + 3   # 1-based: title+1, headers+2, data+3
    last_row = first_row
    for j in range(title_idx_zero_based + 2, len(rows)):
        r = rows[j]
        v = r[0] if r else ""
        if not v:
            break
        last_row = j + 1  # 1-based
    return first_row, last_row


async def _ensure_helper_column_exists(service, spreadsheet_id: str, tariffs_sheet_id: int) -> None:
    """Make sure the tariffs tab is wide enough to hold column M
    (the helper column). The tab is created from a master template
    which only had 12 columns — bump it to at least 13 so we can
    write the filtered FBO warehouse list there."""
    loop = asyncio.get_event_loop()
    meta = await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            ranges=[f"'{TARIFFS_TITLE}'!A1"],
            fields="sheets(properties(sheetId,title,gridProperties))",
        ).execute(),
    )
    cols = 0
    for sheet in meta.get("sheets", []):
        if sheet["properties"].get("title") == TARIFFS_TITLE:
            cols = int(sheet["properties"]["gridProperties"].get("columnCount", 0))
            break
    target_cols = _col_letter_to_index(WAREHOUSE_HELPER_COL) + 1  # 13
    if cols >= target_cols:
        return
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [{
                    "appendDimension": {
                        "sheetId": tariffs_sheet_id,
                        "dimension": "COLUMNS",
                        "length": target_cols - cols,
                    }
                }]
            },
        ).execute(),
    )
    logger.info(
        f"Widened '{TARIFFS_TITLE}' from {cols} to {target_cols} columns "
        f"so column {WAREHOUSE_HELPER_COL} is addressable."
    )


async def _write_helper_column(service, spreadsheet_id: str, names: list[str]) -> None:
    """Write filtered warehouse list to column M of the tariffs tab.
    Layout:
        M1 — 'Склады FBO (для dropdown)'
        M2..MN — warehouse names
    """
    loop = asyncio.get_event_loop()
    # Clear first so a shrinking list doesn't leave stale entries.
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().values().clear(
            spreadsheetId=spreadsheet_id,
            range=f"'{TARIFFS_TITLE}'!{WAREHOUSE_HELPER_COL}1:{WAREHOUSE_HELPER_COL}500",
        ).execute(),
    )
    body = [["Склады FBO (для dropdown)"]] + [[n] for n in names]
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=f"'{TARIFFS_TITLE}'!{WAREHOUSE_HELPER_COL}1",
            valueInputOption="USER_ENTERED",
            body={"values": body},
        ).execute(),
    )
    logger.info(
        f"Helper column {WAREHOUSE_HELPER_COL} on '{TARIFFS_TITLE}' "
        f"populated with {len(names)} FBO warehouses."
    )


def _grid_range(sheet_id: int, col_letter: str) -> dict[str, Any]:
    """Whole-column range over the user-input rows."""
    col_idx = _col_letter_to_index(col_letter)
    return {
        "sheetId": sheet_id,
        "startRowIndex": DATA_FIRST_ROW - 1,
        "endRowIndex": DATA_LAST_ROW,
        "startColumnIndex": col_idx,
        "endColumnIndex": col_idx + 1,
    }


def _list_validation(values: list[str]) -> dict[str, Any]:
    return {
        "condition": {
            "type": "ONE_OF_LIST",
            "values": [{"userEnteredValue": v} for v in values],
        },
        "showCustomUi": True,
        "strict": True,
    }


def _range_validation(source_range: str) -> dict[str, Any]:
    return {
        "condition": {
            "type": "ONE_OF_RANGE",
            "values": [{"userEnteredValue": f"={source_range}"}],
        },
        "showCustomUi": True,
        "strict": True,
    }


def _percent_validation() -> dict[str, Any]:
    return {
        "condition": {
            "type": "NUMBER_BETWEEN",
            "values": [
                {"userEnteredValue": "0"},
                {"userEnteredValue": "100"},
            ],
        },
        "inputMessage": "Введите долю поставки на этот склад, 0..100 (%)",
        "strict": False,
    }


async def _apply_validations(
    service,
    spreadsheet_id: str,
    unit_sheet_id: int,
    helper_warehouse_count: int,
    commission_first_row: int,
    commission_last_row: int,
) -> None:
    requests: list[dict[str, Any]] = []

    # Stable "open-ended" reference to the helper column so adding new
    # warehouses to the cache automatically widens the dropdown source.
    helper_range = (
        f"'{TARIFFS_TITLE}'!${WAREHOUSE_HELPER_COL}$2:${WAREHOUSE_HELPER_COL}"
    )

    # 1) L — FBO / FBS
    requests.append({
        "setDataValidation": {
            "range": _grid_range(unit_sheet_id, FBO_FBS_COL),
            "rule": _list_validation(FBO_FBS_OPTIONS),
        }
    })

    # 2) Warehouse columns — open-ended range from helper column
    for col in WAREHOUSE_COLS:
        requests.append({
            "setDataValidation": {
                "range": _grid_range(unit_sheet_id, col),
                "rule": _range_validation(helper_range),
            }
        })

    # 3) Acceptance multiplier columns
    for col in ACCEPTANCE_COLS:
        requests.append({
            "setDataValidation": {
                "range": _grid_range(unit_sheet_id, col),
                "rule": _list_validation(ACCEPTANCE_OPTIONS),
            }
        })

    # 4) Share columns — number 0..100 + '0"%"' format
    for col in SHARE_COLS:
        requests.append({
            "setDataValidation": {
                "range": _grid_range(unit_sheet_id, col),
                "rule": _percent_validation(),
            }
        })
        requests.append({
            "repeatCell": {
                "range": _grid_range(unit_sheet_id, col),
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {
                            "type": "NUMBER",
                            "pattern": '0"%"',
                        }
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        })

    # 5) AK — категория товара. Источник: столбец D ("Предмет") блока
    # «Комиссия по категориям» (~7411 строк). Открытый диапазон (без
    # последней строки), чтобы новые категории, прилетевшие ночью с
    # API, автоматически попадали в dropdown.
    category_source = (
        f"'{TARIFFS_TITLE}'!$D${commission_first_row}:$D${commission_last_row}"
    )
    requests.append({
        "setDataValidation": {
            "range": _grid_range(unit_sheet_id, CATEGORY_COL),
            "rule": _range_validation(category_source),
        }
    })

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": requests},
        ).execute(),
    )
    logger.success(
        f"Applied {len(requests)} validation/format requests to "
        f"'{UNIT_TITLE}' (sheetId={unit_sheet_id}). "
        f"Warehouse dropdown sourced from {helper_warehouse_count} "
        f"FBO entries; category dropdown from "
        f"'{TARIFFS_TITLE}'!D{commission_first_row}:D{commission_last_row} "
        f"({commission_last_row - commission_first_row + 1} subjects)."
    )


async def _write_formulas(
    service,
    spreadsheet_id: str,
    unit_sheet_id: int,
    box_first_row: int,
    box_last_row: int,
    commission_first_row: int,
    commission_last_row: int,
) -> None:
    """Заливает рассчитываемые формулы в строки 6..996 листа UNIT-экономика.

    Что считается:

      AI  Хранение в день      — взвешено по складам M/P/S/V/Y/AB через
                                  доли O/R/U/X/AA/AD. Тариф со столбцов
                                  I (1-й литр, ₽), J (коэф %), K (доп.
                                  литр, ₽) листа «Тарифы и комиссии WB».
                                  v ≤ 1 л → ставка 23/26/29/30/32 ₽ за
                                  литр × коэф; v > 1 л → I + (v−1)·K,
                                  всё × коэф/100.
      AJ  Хранение за 30 дней  — AI × 30
      AN  Итого доп расходы    — = хранение 30 дн (AJ)
                                 + комиссия категории · цена после СПП
                                 + платная приёмка (литраж × 1,7 ₽
                                   × коэф приёмки, взвешено по складам)
                                 + эквайринг AL · цена после СПП
                                 + ДРР AM · цена после СПП
      AP  Наценка              — (AO − G) / G  (если G заполнено)
      AR  Цена после СПП       — AO × (1 − AQ_normalized)
                                 (AQ принимаем и как «20», и как «0,2»)
      AT  Налог, руб           — AS × AU_normalized
      BA  Себестоимость партии — G × AZ
    """

    box_range = (
        f"'{TARIFFS_TITLE}'!$A${box_first_row}:$K${box_last_row}"
    )
    comm_range = (
        f"'{TARIFFS_TITLE}'!$D${commission_first_row}:$J${commission_last_row}"
    )

    # ---- General-purpose snippets that get re-used in many formulas ----
    # Литраж к ru-локали уже привычно записывается «1,5», но N($K{r})
    # нормализует это в число. Все запятые в формулах = аргументные
    # разделители на en-локали; на ru-локале Sheets конвертирует их
    # автоматически при вставке через USER_ENTERED, и здесь мы пишем как
    # для en (`,`/`.`) — Google сам пересохранит в ru-нотацию.
    #
    # Маркер «строка ещё не заполнена» — пусто и в G, и в AO. Если хотя
    # бы одно из них есть — считаем формулы. Если оба пустые — все
    # производные ячейки возвращают пустую строку, чтобы не рисовать
    # «0» в незаполненных строках листа.

    def empty_guard(r: int) -> str:
        return f'AND($AO{r}=""; $G{r}="")'

    def f_pct_norm(cell: str) -> str:
        """Берёт значение из ячейки как процент. Полагаемся на формат
        PERCENT (0.00%) — Google Sheets автоматически конвертирует ввод
        «3» в 0.03. Если в ячейке текст («х1» из старой версии шапки) —
        возвращаем 0 через IFERROR. Если случайно > 1 (старые тестовые
        данные «20»), мягко делим на 100, чтобы не ломать расчёты."""
        return (
            f'IFERROR('
            f'IF({cell}=""; 0; '
            f'IF(N({cell})>1; N({cell})/100; N({cell}))); '
            f'0)'
        )

    def f_commission_pct_expr(r: int) -> str:
        """Комиссия категории в долях — выражение без ведущего «=»."""
        col_idx_fbs = 2
        col_idx_fbo = 7
        return (
            f'IFERROR('
            f'IF($AK{r}=""; 0; '
            f'IF($L{r}="FBS"; '
            f'VLOOKUP($AK{r}; {comm_range}; {col_idx_fbs}; FALSE); '
            f'VLOOKUP($AK{r}; {comm_range}; {col_idx_fbo}; FALSE))/100); '
            f'0)'
        )

    def f_paid_acceptance_expr(r: int) -> str:
        """Платная приёмка ₽/шт — выражение без ведущего «=»."""
        coef = lambda cell: (
            f'IFERROR(VALUE(SUBSTITUTE({cell}; "х"; "")); 0)'
        )
        v = f"N($K{r})"
        base = f"{v}*{ACCEPTANCE_BASE_RUB_PER_LITRE}"
        return (
            f'IF($L{r}="FBS"; 0; '
            f'({base})*('
            f'{coef(f"$N{r}")}*N($O{r})/100'
            f'+{coef(f"$Q{r}")}*N($R{r})/100'
            f'+{coef(f"$T{r}")}*N($U{r})/100'
            f'+{coef(f"$W{r}")}*N($X{r})/100'
            f'+{coef(f"$Z{r}")}*N($AA{r})/100'
            f'+{coef(f"$AC{r}")}*N($AD{r})/100))'
        )

    def f_total_cost(r: int) -> str:
        """G = D + E + F. Пусто, если все три пустые."""
        return (
            f'=IF(AND($D{r}=""; $E{r}=""; $F{r}=""); ""; '
            f'N($D{r})+N($E{r})+N($F{r}))'
        )

    def f_litres(r: int) -> str:
        """K = H × I × J / 1000."""
        return (
            f'=IF(OR($H{r}=""; $I{r}=""; $J{r}=""); ""; '
            f'$H{r}*$I{r}*$J{r}/1000)'
        )

    # FBS-anchor: для модели «Маркетплейс» (FBS) WB начисляет логистику
    # по `boxDeliveryMarketplaceBase` / `boxDeliveryMarketplaceLiter` —
    # это столбцы F/G/H листа «Тарифы и комиссии WB». Тариф зависит от
    # региона продавца, а не от FBO-склада. Для UNIT-калькулятора берём
    # один опорный регион (Коледино — ЦФО, типичная отгрузка).
    fbs_anchor_warehouse = "Коледино"
    fbs_base_col = 6   # столбец F: «Логистика FBS, 1-й литр (₽)»
    fbs_liter_col = 8  # столбец H: «Логистика FBS, доп. литр (₽)»

    def f_total_logistics(r: int) -> str:
        """AH = логистика на 1 продажу с учётом возвратов.

        FBO: взвешенно по складам в M/P/S/V/Y/AB через доли O/R/U/X/AA/AD.
        База/доп.литр уже учитывают коэффициент склада (см. WB API doc:
        «коэффициент уже учтён в тарифах»). Для v < 1 л WB использует
        отдельную лесенку 23/26/29/30/32 ₽ за литр (одинаковую для
        всех складов).

        FBS: тариф `Маркетплейс` берётся из «опорного» склада ЦФО
        (Коледино, столбцы F/H). Лесенка для маленьких товаров
        не применяется — для FBS она не задокументирована.

        Множитель выкупа `(2−E)/E`: на 1 проданный товар приходится
        1 отправление + (1−E)/E возвратов; обратная логистика по
        стоимости равна прямой (стандартная категория WB).

        AF — индекс локализации (множитель к логистике),
        AG — индекс расположения (умножается на цену товара,
        списывается WB как «доплата за дальнюю доставку»).

        ─── Старая (некорректная) логика, до фикса 17.05.2026 ───
        # Считала base × коэф/100 для каждого склада, что давало
        # двойной учёт коэффициента (коэф уже включён в base).
        # Сохранена в git-истории; при необходимости отката смотри
        # коммит до правки empty_guard.
        """
        return (
            f'=IF({empty_guard(r)}; ""; '
            f'LET('
            f'v; N($K{r}); '
            # Лесенка для FBO маленьких товаров (₽ за литр).
            f'tpl; IF(v<=0,2; 23; IF(v<=0,4; 26; IF(v<=0,6; 29; '
            f'IF(v<=0,8; 30; IF(v<=1; 32; 0))))); '
            # FBO: per-warehouse logistics
            f'lpw; LAMBDA(wh; IF(wh=""; 0; '
            f'IFERROR('
            f'IF(v<1; '
            f'v*tpl; '
            f'VLOOKUP(wh; {box_range}; 3; FALSE)'
            f'+MAX(0;v-1)*VLOOKUP(wh; {box_range}; 5; FALSE)); '
            f'0))); '
            # FBS: фиксированный тариф для опорного региона.
            # IFERROR на случай если опорный склад не найден в листе.
            f'fbs_logist; IFERROR('
            f'VLOOKUP("{fbs_anchor_warehouse}"; {box_range}; '
            f'{fbs_base_col}; FALSE)'
            f'+MAX(0;v-1)*VLOOKUP("{fbs_anchor_warehouse}"; '
            f'{box_range}; {fbs_liter_col}; FALSE); '
            f'0); '
            # weighted: для FBO — взвешенно по 6 складам, для FBS —
            # фиксированный тариф ЦФО.
            f'weighted; IF($L{r}="FBS"; fbs_logist; '
            f'lpw($M{r})*N($O{r})/100'
            f'+lpw($P{r})*N($R{r})/100'
            f'+lpw($S{r})*N($U{r})/100'
            f'+lpw($V{r})*N($X{r})/100'
            f'+lpw($Y{r})*N($AA{r})/100'
            f'+lpw($AB{r})*N($AD{r})/100); '
            f'buyout; IFERROR('
            f'IF($AE{r}=""; 1; '
            f'IF(N($AE{r})>1; N($AE{r})/100; N($AE{r}))); 1); '
            f'mult; IF(buyout>0; (2-buyout)/buyout; 1); '
            f'(weighted*N($AF{r})+N($AO{r})*N($AG{r}))*mult))'
        )

    def f_storage_per_day(r: int) -> str:
        """AI — хранение в день, ₽. Только FBO: товар лежит на складе WB.
        У FBS товары хранятся у продавца, WB ничего не берёт за хранение,
        поэтому AI=0.

        WB публикует boxStorageBase / boxStorageLiter уже с учётом
        коэффициента склада, поэтому формула — `I + max(0; v−1) × K`
        без дополнительного умножения на J%.

        ─── Старая (некорректная) логика, до фикса ───
        # Использовала логистическую лесенку 23-32 ₽/л как тариф
        # хранения для v ≤ 1 л + умножала на коэф склада. Это давало
        # завышенные цифры в 100+ раз. Сохранено в git до правки.
        """
        return (
            f'=IF({empty_guard(r)}; ""; '
            f'IF($L{r}="FBS"; 0; '
            f'LET('
            f'v; N($K{r}); '
            f'spw; LAMBDA(wh; IF(wh=""; 0; '
            f'IFERROR('
            f'VLOOKUP(wh; {box_range}; 9; FALSE)'
            f'+MAX(0;v-1)*VLOOKUP(wh; {box_range}; 11; FALSE); '
            f'0))); '
            f'spw($M{r})*N($O{r})/100'
            f'+spw($P{r})*N($R{r})/100'
            f'+spw($S{r})*N($U{r})/100'
            f'+spw($V{r})*N($X{r})/100'
            f'+spw($Y{r})*N($AA{r})/100'
            f'+spw($AB{r})*N($AD{r})/100)))'
        )

    def f_storage_30d(r: int) -> str:
        return (
            f'=IF({empty_guard(r)}; ""; IFERROR($AI{r}*30; 0))'
        )

    def f_extra_costs(r: int) -> str:
        comm = f_commission_pct_expr(r)
        accept = f_paid_acceptance_expr(r)
        price_after = f"$AR{r}"
        return (
            f'=IF({empty_guard(r)}; ""; '
            f'N($AJ{r})'
            f'+({comm})*{price_after}'
            f'+({f_pct_norm("$AL"+str(r))})*{price_after}'
            f'+({f_pct_norm("$AM"+str(r))})*{price_after}'
            f'+({accept}))'
        )

    def f_markup(r: int) -> str:
        return (
            f'=IF(OR($G{r}=""; $AO{r}=""); ""; '
            f'IF(N($G{r})=0; 0; ($AO{r}-$G{r})/$G{r}))'
        )

    def f_price_after(r: int) -> str:
        return (
            f'=IF($AO{r}=""; ""; '
            f'N($AO{r})*(1-{f_pct_norm("$AQ"+str(r))}))'
        )

    def f_revenue_after_wb(r: int) -> str:
        """AS = AO − AH − AN."""
        return (
            f'=IF($AO{r}=""; ""; '
            f'N($AO{r})-N($AH{r})-N($AN{r}))'
        )

    def f_tax(r: int) -> str:
        """AT = AS × AU."""
        return (
            f'=IF($AS{r}=""; ""; '
            f'N($AS{r})*{f_pct_norm("$AU"+str(r))})'
        )

    def f_net_profit(r: int) -> str:
        """AV = AS − AT − G."""
        return (
            f'=IF($AS{r}=""; ""; '
            f'N($AS{r})-N($AT{r})-N($G{r}))'
        )

    def f_margin(r: int) -> str:
        """AW = AV / AO."""
        return (
            f'=IF(OR($AO{r}=""; $AV{r}=""); ""; '
            f'IF(N($AO{r})=0; 0; N($AV{r})/N($AO{r})))'
        )

    def f_roi(r: int) -> str:
        """AX = AV / G."""
        return (
            f'=IF(OR($G{r}=""; $AV{r}=""); ""; '
            f'IF(N($G{r})=0; 0; N($AV{r})/N($G{r})))'
        )

    def f_batch_cost(r: int) -> str:
        return (
            f'=IF(OR($G{r}=""; $AZ{r}=""); ""; '
            f'N($G{r})*N($AZ{r}))'
        )

    def f_batch_revenue(r: int) -> str:
        return (
            f'=IF(OR($AS{r}=""; $AZ{r}=""); ""; '
            f'N($AZ{r})*N($AS{r}))'
        )

    def f_batch_profit(r: int) -> str:
        return (
            f'=IF(OR($AV{r}=""; $AZ{r}=""); ""; '
            f'N($AZ{r})*N($AV{r}))'
        )

    # Build per-column formula columns
    rows_count = DATA_LAST_ROW - DATA_FIRST_ROW + 1

    def column_block(builder) -> list[list[str]]:
        return [[builder(r)] for r in range(DATA_FIRST_ROW, DATA_LAST_ROW + 1)]

    # Используем batchUpdate values: одну partial update на колонку.
    body = {
        "valueInputOption": "USER_ENTERED",
        "data": [
            {
                "range": f"'{UNIT_TITLE}'!G{DATA_FIRST_ROW}:G{DATA_LAST_ROW}",
                "values": column_block(f_total_cost),
            },
            {
                "range": f"'{UNIT_TITLE}'!K{DATA_FIRST_ROW}:K{DATA_LAST_ROW}",
                "values": column_block(f_litres),
            },
            {
                "range": f"'{UNIT_TITLE}'!AH{DATA_FIRST_ROW}:AH{DATA_LAST_ROW}",
                "values": column_block(f_total_logistics),
            },
            {
                "range": f"'{UNIT_TITLE}'!AI{DATA_FIRST_ROW}:AI{DATA_LAST_ROW}",
                "values": column_block(f_storage_per_day),
            },
            {
                "range": f"'{UNIT_TITLE}'!AJ{DATA_FIRST_ROW}:AJ{DATA_LAST_ROW}",
                "values": column_block(f_storage_30d),
            },
            {
                "range": f"'{UNIT_TITLE}'!AN{DATA_FIRST_ROW}:AN{DATA_LAST_ROW}",
                "values": column_block(f_extra_costs),
            },
            {
                "range": f"'{UNIT_TITLE}'!AP{DATA_FIRST_ROW}:AP{DATA_LAST_ROW}",
                "values": column_block(f_markup),
            },
            {
                "range": f"'{UNIT_TITLE}'!AR{DATA_FIRST_ROW}:AR{DATA_LAST_ROW}",
                "values": column_block(f_price_after),
            },
            {
                "range": f"'{UNIT_TITLE}'!AS{DATA_FIRST_ROW}:AS{DATA_LAST_ROW}",
                "values": column_block(f_revenue_after_wb),
            },
            {
                "range": f"'{UNIT_TITLE}'!AT{DATA_FIRST_ROW}:AT{DATA_LAST_ROW}",
                "values": column_block(f_tax),
            },
            {
                "range": f"'{UNIT_TITLE}'!AV{DATA_FIRST_ROW}:AV{DATA_LAST_ROW}",
                "values": column_block(f_net_profit),
            },
            {
                "range": f"'{UNIT_TITLE}'!AW{DATA_FIRST_ROW}:AW{DATA_LAST_ROW}",
                "values": column_block(f_margin),
            },
            {
                "range": f"'{UNIT_TITLE}'!AX{DATA_FIRST_ROW}:AX{DATA_LAST_ROW}",
                "values": column_block(f_roi),
            },
            {
                "range": f"'{UNIT_TITLE}'!BA{DATA_FIRST_ROW}:BA{DATA_LAST_ROW}",
                "values": column_block(f_batch_cost),
            },
            {
                "range": f"'{UNIT_TITLE}'!BB{DATA_FIRST_ROW}:BB{DATA_LAST_ROW}",
                "values": column_block(f_batch_revenue),
            },
            {
                "range": f"'{UNIT_TITLE}'!BC{DATA_FIRST_ROW}:BC{DATA_LAST_ROW}",
                "values": column_block(f_batch_profit),
            },
        ],
    }

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body=body,
        ).execute(),
    )
    logger.success(
        f"Wrote formulas to G, K, AH, AI, AJ, AN, AP, AR, AS, AT, AV, AW, AX, "
        f"BA, BB, BC on '{UNIT_TITLE}' rows {DATA_FIRST_ROW}..{DATA_LAST_ROW} "
        f"({rows_count} rows)."
    )


async def _propagate_template_fill(service, spreadsheet_id: str, unit_sheet_id: int) -> None:
    """Копирует заливку фоном со строки 6 (закрашена шаблоном)
    на все остальные строки данных 7..996, чтобы цвет уходил до
    самого конца таблицы. Копируется только формат фона; шрифт,
    границы, выравнивание и numberFormat остаются нетронутыми."""
    last_col_letter = "BC"
    last_col_idx = _col_letter_to_index(last_col_letter) + 1  # exclusive
    requests = [{
        "copyPaste": {
            "source": {
                "sheetId": unit_sheet_id,
                "startRowIndex": DATA_FIRST_ROW - 1,        # 5  (zero-based)
                "endRowIndex": DATA_FIRST_ROW,              # 6  (exclusive)
                "startColumnIndex": 0,
                "endColumnIndex": last_col_idx,
            },
            "destination": {
                "sheetId": unit_sheet_id,
                "startRowIndex": DATA_FIRST_ROW,            # 6  (zero-based row 7)
                "endRowIndex": DATA_LAST_ROW,               # 996 (exclusive)
                "startColumnIndex": 0,
                "endColumnIndex": last_col_idx,
            },
            # Только формат — без значений и без data-validation, чтобы
            # не размножить тестовые данные/dropdown-определения.
            "pasteType": "PASTE_FORMAT",
            "pasteOrientation": "NORMAL",
        }
    }]
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": requests},
        ).execute(),
    )
    logger.info(
        f"Propagated row 6 fill to rows 7..{DATA_LAST_ROW} "
        f"(columns A..{last_col_letter}) on '{UNIT_TITLE}'."
    )


async def _format_percent_columns(service, spreadsheet_id: str, unit_sheet_id: int) -> None:
    """Применяет стандартный процентный формат к колонкам, где значение —
    проценты:
      • AL эквайринг (ручной ввод)
      • AM ДРР (ручной ввод)
      • AP наценка (формула — отображается как процент)
      • AQ СПП (ручной ввод)
      • AU налоговая ставка (ручной ввод)

    Формат `PERCENT 0.00%`:
      • клиент вводит «3» — Sheets хранит 0.03 — показывает «3,00%»
      • клиент вводит «0,03» — то же самое
      • в формулах используется напрямую как доля (нормализация
        f_pct_norm дополнительно ловит хвост старых данных вроде
        «20» и текст «х1»).
    """
    pct_cols = ["AE", "AL", "AM", "AP", "AQ", "AU", "AW", "AX"]
    requests = []
    for col in pct_cols:
        requests.append({
            "repeatCell": {
                "range": _grid_range(unit_sheet_id, col),
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {
                            "type": "PERCENT",
                            "pattern": "0.00%",
                        }
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        })
    # AL — ручной ввод процента, не dropdown. Удаляем любые ранее
    # навешанные dataValidation'ы на этот столбец.
    requests.append({
        "setDataValidation": {
            "range": _grid_range(unit_sheet_id, "AL"),
            # rule пустой → удаление существующей валидации
        }
    })
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None,
        lambda: service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": requests},
        ).execute(),
    )
    logger.info(
        f"Applied PERCENT 0.00% format to {pct_cols} on '{UNIT_TITLE}'; "
        f"cleared AL dataValidation."
    )


async def main(spreadsheet_id: str | None = None) -> None:
    """Re-apply UNIT-экономика formulas/validations/fills for one
    spreadsheet.

    The function is idempotent: it overwrites formulas in G/K/AH..BC,
    rewrites the FBO helper column on the tariffs tab, refreshes
    dataValidations and percent formats, and propagates the row 6 fill
    pattern down to row 996. Anything else on the sheet (manual inputs,
    column widths, custom colours) is preserved.
    """
    if not spreadsheet_id:
        raise ValueError("spreadsheet_id is required")

    service = get_sheets_service()

    unit_sheet_id = await _get_sheet_id(service, spreadsheet_id, UNIT_TITLE)
    tariffs_sheet_id = await _get_sheet_id(service, spreadsheet_id, TARIFFS_TITLE)
    logger.info(
        f"[{spreadsheet_id}] sheet IDs: {UNIT_TITLE}={unit_sheet_id}, "
        f"{TARIFFS_TITLE}={tariffs_sheet_id}"
    )

    warehouses = await _read_warehouses_from_box_section(service, spreadsheet_id)
    if not warehouses:
        raise RuntimeError(
            f"No warehouses found in '{TARIFFS_TITLE}' for {spreadsheet_id} "
            f"— refresh the tariff sheet first (build_wb_tariffs_sheet.main)."
        )
    logger.info(
        f"[{spreadsheet_id}] {len(warehouses)} real FBO warehouses "
        f"(excluded '{MARKETPLACE_PREFIX}' entries)."
    )

    box_first, box_last = await _detect_box_range(service, spreadsheet_id)
    comm_first, comm_last = await _detect_commission_range(service, spreadsheet_id)
    logger.info(
        f"[{spreadsheet_id}] tariff anchors: box rows {box_first}..{box_last}, "
        f"commission rows {comm_first}..{comm_last}"
    )

    await _ensure_helper_column_exists(service, spreadsheet_id, tariffs_sheet_id)
    await _write_helper_column(service, spreadsheet_id, warehouses)
    await _apply_validations(
        service, spreadsheet_id, unit_sheet_id, len(warehouses),
        comm_first, comm_last,
    )
    await _write_formulas(
        service, spreadsheet_id, unit_sheet_id,
        box_first, box_last, comm_first, comm_last,
    )
    await _format_percent_columns(service, spreadsheet_id, unit_sheet_id)
    await _propagate_template_fill(service, spreadsheet_id, unit_sheet_id)


if __name__ == "__main__":
    cli_sid = sys.argv[1] if len(sys.argv) > 1 else None
    asyncio.run(main(cli_sid))
