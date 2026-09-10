"""
RNP по SKU — новый чистый конструктор листа.

Архитектурные принципы
======================

1. Лист **полностью копируется из master-template**. Конструктор НЕ
   занимается:
   - содержимым A:A (метрики), кроме блока «склады» (строки 71..91 —
     там конструктор обновляет имена складов из БД);
   - ячейками A1:D5 — там лежат формулы / ввод клиента;
   - группировками строк/столбцов;
   - шрифтами, границами;
   - rowCount/columnCount (это ответственность шаблона).

2. Конструктор отвечает только за:
   - значения в `E4..BE4` (даты периода, с шагом «6 дней + неделя»);
   - значения в `E5..BE5` (DOW: «понедельник», …, «неделя»);
   - значения в `E6..BE126` (метрики или формулы);
   - top-21 склад в `A71..A91` (клиент сам названия не редактирует);
   - заливка зелёным «недельных» столбцов (`lightgreen`, rgb(144,238,144))
     ровно по тем колонкам, где `E5..BE5 = "неделя"`. Если период
     сдвинулся — старые недельные колонки расчищаются (белый фон),
     новые красятся в зелёный.

3. Конструктор НЕ читает B1 / E4 чтобы понять «что строить» —
   `vendor_code` и `date_from`/`date_to` приходят параметром снаружи.
   Кто вызывает (Apps Script onEdit, API endpoint, ночная задача) —
   тот и решает что строить.

Точки вызова
============
- API `/api/v1/sheets/refresh-rnp-sku` — клиент сменил SKU в B1
  → handler читает B1, вычисляет (date_from, date_to) из «Дата!B3:C3»,
  вызывает конструктор.
- Ночная задача `rnp_sku_nightly_append` — добавляет новый день
  (date_to смещается на +1).
- Скрипт `rebuild_dependent_sheets_via_db.py` — массовая пересборка
  всех листов после миграции.

Все три кейса проходят через один и тот же `RnpSkuBuilder.rebuild()`
и не различимы изнутри: алгоритм всегда одинаковый — посчитать
ожидаемое состояние листа и записать дельту.

Период
======
- `date_from` = 1-е число выбранного месяца (берётся из «Дата!B3:C3»).
- `date_to` = последний день выбранного месяца, но не позднее «вчера»
  (today − 1).
- Колонок в шапке: 7 циклов «6 дней + неделя» = 7 недель = до 49 колонок.
  Реально для месяца 30..31 день → ~5..6 недель.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from loguru import logger

from services.sheets.auth import get_sheets_service
from services.sheets.my_products_costs import build_my_products_cost_lookup
from services.storage.funnel_db import FunnelDbService
from services.storage.rnp_sku_metrics import (
    RnpSkuDayMetrics,
    RnpSkuMetricsService,
)


SHEET_TITLE = "РНП по SKU"
DATE_SHEET_TITLE = "Дата"

# Layout constants (1-based row/column indices for human reading,
# converted to 0-based when calling Sheets API).
HEADER_DATE_ROW = 4         # E4..BE4 — dates ("01.04.2026") and weekly anchors ("01.04-07.04")
HEADER_DOW_ROW = 5          # E5..BE5 — weekday names + "неделя"
DATA_FIRST_ROW = 6          # E6..BE6 — first metric row
DATA_LAST_ROW = 126         # E126..BE126 — last metric row (per current template)
FIRST_DATA_COL = "E"        # column E is the first dynamic column

# Warehouse list — "Склад #1" lives in row 71, last entry in row 91.
WAREHOUSE_ROWS_START = 71
WAREHOUSE_ROWS_COUNT = 21   # row 71..91
WAREHOUSE_PLACEHOLDER = "-"

# Weekly fill: lightgreen, matches the colour the master template uses
# on the example "J" weekly column.
WEEKLY_GREEN_RGB = (144 / 255, 238 / 255, 144 / 255)
WHITE_RGB = (1.0, 1.0, 1.0)
TRAILING_EMPTY_COLS = 5
STATUS_CELL = "B3"
STATUS_DISPLAY_RANGE = "B3:D4"
STATUS_PROMPT_TEXT = "Выберите артикул в ячейке выше"
STATUS_LOADING_TEXT = "Загрузка..."
STATUS_READY_FORMULA = '=IF($B$1="";"Выберите артикул в ячейке выше";IFERROR(INDEX(\'Мои товары\'!$D:$D;MATCH($B$1;\'Мои товары\'!$M:$M;0));""))'

# Russian DOW names — Monday-first (Russian locale).
RU_DOW = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
# Russian month names for parsing 'Дата!B3'
RU_MONTHS = {
    "январь": 1, "февраль": 2, "март": 3, "апрель": 4,
    "май": 5, "июнь": 6, "июль": 7, "август": 8,
    "сентябрь": 9, "октябрь": 10, "ноябрь": 11, "декабрь": 12,
}


def _col_letter(idx_zero: int) -> str:
    """Convert zero-based column index to spreadsheet letter (A, B, ..., AA, ...)."""
    out, n = "", idx_zero
    while True:
        out = chr(ord("A") + n % 26) + out
        n = n // 26 - 1
        if n < 0:
            return out


def _col_idx(letter: str) -> int:
    """Convert spreadsheet letter to zero-based column index."""
    n = 0
    for ch in letter:
        n = n * 26 + (ord(ch.upper()) - ord("A") + 1)
    return n - 1


# ---------------------------------------------------------------------------
# Period logic
# ---------------------------------------------------------------------------


@dataclass
class Period:
    """Period covered by one rebuild — (start, end) inclusive."""
    date_from: date
    date_to: date


@dataclass
class HeaderColumn:
    """One column in the dynamic header (row 4 / row 5)."""
    letter: str          # 'E', 'F', ..., 'BE'
    label_date: str      # row 4 value, e.g. "01.04.2026" or "01.04-07.04"
    label_dow: str       # row 5 value, e.g. "понедельник" or "неделя"
    is_weekly: bool      # True for weekly aggregator columns
    day: date | None     # the actual date for daily columns; None for weekly


def _build_header_columns(period: Period) -> list[HeaderColumn]:
    """Compute the layout of the dynamic header for a given period.

    Layout: groups of 6 daily columns + 1 weekly column, repeated until
    the period is covered. The first day in the period defines week
    boundaries — e.g. if date_from is a Wednesday, the first week is
    Wed..Tue (5 days + Mon + Tue).

    Actually WB-style layout: week boundary at Sunday — Monday..Sunday
    is one row of 7 day labels. Looking at the test sheet:

        E4..I4 : 01.04..05.04  (Wed..Sun)
        J4     : "01.04-05.04"  (week #1 — partial)
        K4..Q4 : 06.04..12.04  (Mon..Sun)
        R4     : "06.04-12.04"  (week #2 — full)

    So the weekly anchor lands on **the Sunday** (or the last day of
    the period before a Monday). First "week" is shorter than 7 if
    date_from is not Monday.
    """
    columns: list[HeaderColumn] = []
    cur = period.date_from
    week_start = cur

    col_idx = _col_idx(FIRST_DATA_COL)
    while cur <= period.date_to:
        # Daily column for `cur`
        letter = _col_letter(col_idx)
        columns.append(HeaderColumn(
            letter=letter,
            label_date=cur.strftime("%d.%m.%Y"),
            label_dow=RU_DOW[cur.weekday()],
            is_weekly=False,
            day=cur,
        ))
        col_idx += 1

        # End-of-week marker: Sunday only.
        #
        # We intentionally DO NOT add a synthetic weekly aggregate for an
        # unfinished trailing week. If the selected period ends mid-week,
        # the sheet should stop at the last daily column, otherwise users see
        # misleading "weekly" stats computed from 1-6 days.
        is_sunday = cur.weekday() == 6
        if is_sunday:
            week_end = cur
            letter = _col_letter(col_idx)
            label = (
                f"{week_start.strftime('%d.%m')}-"
                f"{week_end.strftime('%d.%m')}"
            )
            columns.append(HeaderColumn(
                letter=letter,
                label_date=label,
                label_dow="неделя",
                is_weekly=True,
                day=None,
            ))
            col_idx += 1
            week_start = cur + timedelta(days=1)

        cur += timedelta(days=1)

    # Keep a small empty right tail so the last real day/week does not sit
    # flush against the screen edge. These columns stay blank but inherit the
    # regular "daily" visual treatment (white background, no weekly fill).
    for _ in range(TRAILING_EMPTY_COLS):
        letter = _col_letter(col_idx)
        columns.append(HeaderColumn(
            letter=letter,
            label_date="",
            label_dow="",
            is_weekly=False,
            day=None,
        ))
        col_idx += 1

    return columns


def _last_data_column_letter(columns: list[HeaderColumn]) -> str:
    """Return the rightmost non-empty dynamic column, excluding visual tail."""
    for col in reversed(columns):
        if col.day is not None or col.is_weekly or col.label_date or col.label_dow:
            return col.letter
    return FIRST_DATA_COL


def _is_rendered_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_builder_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parse_cost_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if parsed > 0 else None
    text = str(value or "").replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def _is_active_my_products_row(value: Any) -> bool:
    normalized = str(value or "").strip().lower()
    if not normalized:
        return True
    return normalized not in {"false", "0", "нет", "no"}


def _build_summary_values_from_builder_daily_matrix(
    *,
    columns: list["HeaderColumn"],
    row_values: list[Any],
    row_number: int,
    blank_summary_rows: set[int] | frozenset[int],
    c_only_blank_rows: set[int] | frozenset[int],
) -> tuple[Any, Any] | None:
    """Build C:D from raw daily values when the row doesn't depend on formulas.

    Returns `(c_value, d_value)` when the daily cells are already raw values.
    Returns `None` when at least one daily cell is a formula and C:D should
    stay formula-based too.
    """
    if row_number in blank_summary_rows:
        return ("", "")

    numeric_values: list[float] = []
    for idx, col in enumerate(columns):
        if col.is_weekly:
            continue
        raw = row_values[idx] if idx < len(row_values) else ""
        if isinstance(raw, str) and raw.startswith("="):
            return None
        if _is_builder_number(raw):
            numeric_values.append(float(raw))

    if row_number == 69:
        total = sum(numeric_values) if numeric_values else 0.0
        avg = (total / len(numeric_values)) if numeric_values else 0.0
        return (total, avg)

    if row_number == 95:
        avg = (sum(numeric_values) / len(numeric_values)) if numeric_values else 0.0
        return ("", avg)

    if row_number in c_only_blank_rows:
        avg = (sum(numeric_values) / len(numeric_values)) if numeric_values else "-"
        return ("", avg)

    if not numeric_values:
        return ("-", "-")

    total = sum(numeric_values)
    return (total, total / len(numeric_values))


# ---------------------------------------------------------------------------
# RnpSkuBuilder
# ---------------------------------------------------------------------------


class RnpSkuBuilder:
    """Stateless rebuild of 'РНП по SKU' for one (spreadsheet, vendor_code)."""

    ZERO_ON_ERROR_AVG_ROWS = frozenset({18, 19})

    def __init__(self) -> None:
        # Construct the Sheets client lazily per-call. The httplib2 client
        # underneath is NOT thread-safe; if two builders share an instance
        # and run concurrently, you can hit
        # "[SSL: WRONG_VERSION_NUMBER]" because the underlying socket gets
        # interleaved writes. Each Sheets call goes through `_run_sync`,
        # which dispatches to a thread executor — keeping the client
        # per-call avoids the race entirely.
        self._svc = None  # filled lazily
        self._sheets_lock: asyncio.Lock | None = None

    @property
    def svc(self):
        if self._svc is None:
            self._svc = get_sheets_service()
        return self._svc

    @property
    def sheets_lock(self) -> asyncio.Lock:
        # Lazy because asyncio.Lock binds to the running loop.
        if self._sheets_lock is None:
            self._sheets_lock = asyncio.Lock()
        return self._sheets_lock

    async def _run_sync(self, fn):
        # Serialize Google Sheets calls per-builder. The underlying
        # httplib2 client is not thread-safe; if two coroutines hit it
        # simultaneously through executor threads, we get
        # "[SSL: WRONG_VERSION_NUMBER]".
        async with self.sheets_lock:
            return await asyncio.get_event_loop().run_in_executor(None, fn)

    # -- Period derivation ---------------------------------------------------

    async def _read_period_from_date_sheet(self, sid: str) -> Period:
        """Read 'Дата!B3:C3' (month name + year) → compute date range.

        date_from = 1st of the selected month/year.
        date_to   = today − 1 (we always show data up to "yesterday" since
                    WB lags by ~1 day).

        If the selected month is in the future, clamp date_to to date_from
        so we render at least one column instead of crashing.
        """
        resp = await self._run_sync(
            lambda: self.svc.spreadsheets().values().get(
                spreadsheetId=sid,
                range=f"'{DATE_SHEET_TITLE}'!B3:C3",
            ).execute()
        )
        values = resp.get("values", [])
        if not values or not values[0]:
            raise ValueError(f"'{DATE_SHEET_TITLE}'!B3:C3 is empty")
        row = values[0]
        month_name = str(row[0] if len(row) > 0 else "").strip().lower()
        year_raw = row[1] if len(row) > 1 else ""
        try:
            year = int(str(year_raw).strip())
        except (TypeError, ValueError):
            raise ValueError(f"Invalid year in 'Дата!C3': {year_raw!r}")
        if month_name not in RU_MONTHS:
            raise ValueError(f"Unknown month name in 'Дата!B3': {month_name!r}")
        month = RU_MONTHS[month_name]

        date_from = date(year, month, 1)
        # WB работает по Europe/Moscow. Берём «вчера» по МСК, иначе на UTC-
        # сервере вечером МСК (когда уже next-day МСК) date_to отстаёт на день.
        from utils.date_utils import msk_yesterday
        date_to = msk_yesterday()
        if date_to < date_from:
            # Selected month is fully in the future — render a single
            # column placeholder instead of crashing.
            date_to = date_from
        return Period(date_from=date_from, date_to=date_to)

    # -- Sheet metadata ------------------------------------------------------

    async def _resolve_sheet_meta(self, sid: str) -> tuple[int, int, int]:
        """One Sheets read returning (sheet_id, row_count, column_count).

        Combines what _resolve_sheet_id and _trim_grid used to query
        separately, saving one round-trip.
        """
        meta = await self._run_sync(
            lambda: self.svc.spreadsheets().get(
                spreadsheetId=sid,
                fields="sheets(properties(sheetId,title,gridProperties))",
            ).execute()
        )
        for s in meta.get("sheets", []):
            if s["properties"].get("title") == SHEET_TITLE:
                gp = s["properties"].get("gridProperties", {})
                return (
                    int(s["properties"]["sheetId"]),
                    int(gp.get("rowCount", 0)),
                    int(gp.get("columnCount", 0)),
                )
        raise RuntimeError(f"Sheet '{SHEET_TITLE}' not found in {sid}")

    async def _load_unit_cost_by_day_for_vendor(
        self,
        sid: str,
        nm_id: int,
        vendor_code: str,
        date_from: date,
        date_to: date,
    ) -> dict[date, float]:
        """Historical average cost from 'Мои товары' across active size rows."""
        vendor = str(vendor_code or "").strip()
        if not vendor and nm_id <= 0:
            return {}
        try:
            resp = await self._run_sync(
                lambda: self.svc.spreadsheets().values().get(
                    spreadsheetId=sid,
                    range="'Мои товары'!A4:AZ",
                    valueRenderOption="FORMATTED_VALUE",
                ).execute()
            )
        except Exception:
            logger.exception(f"[{sid}] failed to read 'Мои товары' cost rows for vendor='{vendor}'")
            return {}

        lookup = build_my_products_cost_lookup(resp.get("values", []) or [], date_from, date_to)
        result: dict[date, float] = {}
        for offset in range((date_to - date_from).days + 1):
            day = date_from + timedelta(days=offset)
            cost = lookup.for_member(nm_id, vendor, day)
            if cost is not None and cost > 0:
                result[day] = cost
        return result

    # ------------------------------------------------------------------
    # ONE-SHOT BATCH BUILDER (single batchUpdate)
    # ------------------------------------------------------------------

    async def _apply_full_rebuild(
        self,
        sid: str,
        sheet_id: int,
        cur_rows: int,
        cur_cols: int,
        period: Period,
        columns: list[HeaderColumn],
        metrics_by_day: dict[str, RnpSkuDayMetrics],
        top_warehouses: list[str],
        planning_by_day: dict[str, float],
    ) -> None:
        """Apply ALL sheet mutations in one batchUpdate.

        Replaces ~9 separate Sheets calls with a single roundtrip.
        """
        if not columns:
            return

        first_col_idx = _col_idx(FIRST_DATA_COL)
        last_col_idx = _col_idx(columns[-1].letter)
        last_col_letter = columns[-1].letter
        data_last_col_letter = _last_data_column_letter(columns)
        MIN_COLS = 50
        target_cols = max(cur_cols, MIN_COLS, last_col_idx + 1)
        # Keep tail wipe cap so old longer-period state is cleared.
        tail_idx = max(cur_cols - 1, last_col_idx)
        self._grid_tail_col_idx = tail_idx

        requests: list[dict[str, Any]] = []

        # 1) Grid resize (only if changed) ─────────────────────────────────
        if cur_rows != DATA_LAST_ROW or cur_cols != target_cols:
            requests.append({
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "gridProperties": {
                            "rowCount": DATA_LAST_ROW,
                            "columnCount": target_cols,
                        },
                    },
                    "fields": "gridProperties.rowCount,gridProperties.columnCount",
                }
            })

        # 2) Header rows 4 & 5 (E..lastCol) — dates + DOW ──────────────────
        # Каждая ячейка несёт:
        #   - userEnteredValue: serial-date для дневных, строка для weekly
        #     anchor / DOW.
        #   - userEnteredFormat.backgroundColor: green для weekly, white для
        #     дневных. Так шапка всегда красится консистентно даже при
        #     сдвиге границ недель.
        #   - userEnteredFormat.numberFormat: DATE для дневных дат, иначе
        #     не указываем (текст). Без этого raw-число "46159" остаётся
        #     числом если шаблонная ячейка ранее была weekly.
        green_bg = {
            "backgroundColor": {
                "red": WEEKLY_GREEN_RGB[0],
                "green": WEEKLY_GREEN_RGB[1],
                "blue": WEEKLY_GREEN_RGB[2],
            }
        }
        white_bg = {
            "backgroundColor": {
                "red": WHITE_RGB[0],
                "green": WHITE_RGB[1],
                "blue": WHITE_RGB[2],
            }
        }
        date_fmt = {"numberFormat": {"type": "DATE", "pattern": "dd.mm.yyyy"}}
        # Sheets API не позволяет «обнулить» numberFormat частично — если
        # просто не указать, оно сохраняется. Поэтому для weekly/DOW
        # явно ставим NUMBER pattern "@" (string), чтобы прежний DATE
        # не сохранился.
        text_fmt = {"numberFormat": {"type": "TEXT", "pattern": "@"}}

        date_row_cells = []
        dow_row_cells = []
        for c in columns:
            if c.is_weekly:
                # weekly anchor — текст, зелёный фон, текст-формат
                date_row_cells.append({
                    **self._cell_string(c.label_date),
                    "userEnteredFormat": {**green_bg, **text_fmt},
                })
                dow_row_cells.append({
                    **self._cell_string(c.label_dow),
                    "userEnteredFormat": {**green_bg, **text_fmt},
                })
            else:
                if c.day is None:
                    # trailing scroll-padding columns: blank header cells,
                    # regular white background, text format.
                    date_row_cells.append({
                        **self._cell_string(""),
                        "userEnteredFormat": {**white_bg, **text_fmt},
                    })
                    dow_row_cells.append({
                        **self._cell_string(""),
                        "userEnteredFormat": {**white_bg, **text_fmt},
                    })
                else:
                    # дневной — serial date, белый фон, DATE-формат
                    date_row_cells.append({
                        **self._cell_date(c.day),
                        "userEnteredFormat": {**white_bg, **date_fmt},
                    })
                    dow_row_cells.append({
                        **self._cell_string(c.label_dow),
                        "userEnteredFormat": {**white_bg, **text_fmt},
                    })
        requests.append({
            "updateCells": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": HEADER_DATE_ROW - 1,
                    "endRowIndex": HEADER_DOW_ROW,
                    "startColumnIndex": first_col_idx,
                    "endColumnIndex": last_col_idx + 1,
                },
                "rows": [
                    {"values": date_row_cells},
                    {"values": dow_row_cells},
                ],
                "fields": "userEnteredValue,userEnteredFormat.backgroundColor,userEnteredFormat.numberFormat",
            }
        })

        # 2.1) Restore the status block together with the main rebuild so
        # successful refreshes don't need a separate values.update call.
        requests.append({
            "updateCells": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 2,
                    "endRowIndex": 4,
                    "startColumnIndex": 1,
                    "endColumnIndex": 4,
                },
                "rows": [
                    {"values": [self._cell_formula(STATUS_READY_FORMULA), self._cell_blank(), self._cell_blank()]},
                    {"values": [self._cell_blank(), self._cell_blank(), self._cell_blank()]},
                ],
                "fields": "userEnteredValue",
            }
        })

        # 3) Warehouse names A71:A91 ───────────────────────────────────────
        names = list(top_warehouses[:WAREHOUSE_ROWS_COUNT])
        while len(names) < WAREHOUSE_ROWS_COUNT:
            names.append(WAREHOUSE_PLACEHOLDER)
        requests.append({
            "updateCells": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": WAREHOUSE_ROWS_START - 1,
                    "endRowIndex": WAREHOUSE_ROWS_START - 1 + WAREHOUSE_ROWS_COUNT,
                    "startColumnIndex": 0,
                    "endColumnIndex": 1,
                },
                "rows": [{"values": [self._cell_string(n)]} for n in names],
                "fields": "userEnteredValue",
            }
        })

        # 3.1) Row 29 is deprecated. Clear it explicitly so the metric label
        # in column A and any stale formulas/values never come back from the
        # template or a previous rebuild.
        requests.append({
            "updateCells": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 29 - 1,
                    "endRowIndex": 29,
                    "startColumnIndex": 0,
                    "endColumnIndex": target_cols,
                },
                "rows": [{
                    "values": [self._cell_blank() for _ in range(target_cols)]
                }],
                "fields": "userEnteredValue",
            }
        })

        # 4) Data matrix B6..lastCol126 ────────────────────────────────────
        # Build the full 121×(N+3) matrix combining:
        #   - B/C/D summary formulas (sparkline / total / average)
        #   - E..lastCol daily + weekly cells (values & formulas)
        # Шаблонные numberFormat зафиксированы заранее (см. scripts/
        # _freeze_rnp_sku_formats.py), поэтому конструктор пишет ТОЛЬКО
        # userEnteredValue + backgroundColor (зелёный для weekly).
        data_rows = self._build_data_matrix_celldata(
            columns=columns,
            metrics_by_day=metrics_by_day,
            top_warehouses=top_warehouses,
            planning_by_day=planning_by_day,
            last_col_letter=data_last_col_letter,
        )
        requests.append({
            "updateCells": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": DATA_FIRST_ROW - 1,
                    "endRowIndex": DATA_LAST_ROW,
                    "startColumnIndex": 1,                    # column B
                    "endColumnIndex": last_col_idx + 1,
                },
                "rows": data_rows,
                "fields": "userEnteredValue,userEnteredFormat.backgroundColor",
            }
        })

        # Row 95 ("Хватит на дней") should display integer zero as "0"
        # while keeping fractional values like 84,63 for non-zero days.
        requests.append({
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 95 - 1,
                    "endRowIndex": 95,
                    "startColumnIndex": 1,                    # column B
                    "endColumnIndex": last_col_idx + 1,
                },
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {"type": "NUMBER", "pattern": "0.##;-0.##;0"},
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        })

        # 5) Wipe trailing columns past `last_col_idx` (in case prev period
        # was longer — leftover values / green fill / dates must be reset).
        if last_col_idx < tail_idx:
            requests.append({
                "updateCells": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": HEADER_DATE_ROW - 1,
                        "endRowIndex": DATA_LAST_ROW,
                        "startColumnIndex": last_col_idx + 1,
                        "endColumnIndex": tail_idx + 1,
                    },
                    "fields": "userEnteredValue,userEnteredFormat.backgroundColor",
                }
            })

        await self._run_sync(
            lambda: self.svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": requests},
            ).execute()
        )

    # ------------------------------------------------------------------
    # CellData builders
    # ------------------------------------------------------------------

    @staticmethod
    def _cell_string(value: str) -> dict[str, Any]:
        return {"userEnteredValue": {"stringValue": str(value or "")}}

    @staticmethod
    def _cell_number(value: float | int) -> dict[str, Any]:
        return {"userEnteredValue": {"numberValue": float(value)}}

    @staticmethod
    def _cell_formula(formula: str) -> dict[str, Any]:
        return {"userEnteredValue": {"formulaValue": formula}}

    @staticmethod
    def _cell_blank() -> dict[str, Any]:
        return {}

    @staticmethod
    def _summary_scalar_cell(value: Any) -> dict[str, Any]:
        if value == "":
            return RnpSkuBuilder._cell_blank()
        if isinstance(value, str):
            return RnpSkuBuilder._cell_string(value)
        return RnpSkuBuilder._cell_number(value)

    @staticmethod
    def _cell_date(d: date) -> dict[str, Any]:
        """Sheets serial-date encoding (epoch 1899-12-30)."""
        from datetime import date as _date
        epoch = _date(1899, 12, 30)
        serial = (d - epoch).days
        return {"userEnteredValue": {"numberValue": float(serial)}}

    def _build_data_matrix_celldata(
        self,
        columns: list[HeaderColumn],
        metrics_by_day: dict[str, RnpSkuDayMetrics],
        top_warehouses: list[str],
        planning_by_day: dict[str, float],
        last_col_letter: str,
    ) -> list[dict[str, Any]]:
        """Build the 121-row × (3 + N_columns) CellData matrix for B6..lastCol126.

        Layout per row:
            [B summary] [C summary] [D summary] [E daily] ... [lastCol daily/weekly]

        For weekly columns (col.is_weekly=True) we additionally attach a
        green background; for daily columns we attach white. Percent rows
        get numberFormat=0.00%, ruble override rows get #,##0.00.
        """
        # Helper for daily/weekly cell + applied background.
        green_bg = {
            "userEnteredFormat": {
                "backgroundColor": {
                    "red": WEEKLY_GREEN_RGB[0],
                    "green": WEEKLY_GREEN_RGB[1],
                    "blue": WEEKLY_GREEN_RGB[2],
                }
            }
        }
        white_bg = {
            "userEnteredFormat": {
                "backgroundColor": {
                    "red": WHITE_RGB[0],
                    "green": WHITE_RGB[1],
                    "blue": WHITE_RGB[2],
                }
            }
        }

        n_cols = len(columns)
        n_rows = DATA_LAST_ROW - DATA_FIRST_ROW + 1

        # Compute a value-only matrix first (E..lastCol).
        # matrix[row_offset][col_idx] stores either a Python primitive
        # (number/string) or a formula string starting with '=' or "" for empty.
        value_matrix: list[list[Any]] = [["" for _ in range(n_cols)] for _ in range(n_rows)]
        for col_idx, col in enumerate(columns):
            if col.is_weekly or col.day is None:
                continue
            day_key = col.day.isoformat()
            metric = metrics_by_day.get(day_key) or RnpSkuDayMetrics()
            self._fill_daily_column(
                value_matrix, col_idx, columns, metric, top_warehouses,
                planning_qty=planning_by_day.get(day_key),
            )
        for col_idx, col in enumerate(columns):
            if not col.is_weekly:
                continue
            week_start_idx = 0
            for back_idx in range(col_idx - 1, -1, -1):
                if columns[back_idx].is_weekly:
                    week_start_idx = back_idx + 1
                    break
            self._fill_weekly_column(
                value_matrix, col_idx, columns, week_start_idx, metrics_by_day,
            )

        rows_celldata: list[dict[str, Any]] = []
        for offset in range(n_rows):
            r = DATA_FIRST_ROW + offset
            cells: list[dict[str, Any]] = []

            # ─── Summary block (B, C, D) ────────────────────────────────
            b_cell, c_cell, d_cell = self._summary_celldata_for_row(
                r=r,
                last_col_letter=last_col_letter,
                columns=columns,
                row_values=value_matrix[offset],
            )
            cells.extend([b_cell, c_cell, d_cell])

            # ─── E..lastCol ─────────────────────────────────────────────
            for col_idx, col in enumerate(columns):
                raw = value_matrix[offset][col_idx]
                # Background per column (weekly green / daily white).
                fmt = dict(green_bg) if col.is_weekly else dict(white_bg)

                cell: dict[str, Any]
                if isinstance(raw, str) and raw.startswith("="):
                    cell = {**self._cell_formula(raw), **fmt}
                elif isinstance(raw, (int, float)):
                    cell = {**self._cell_number(raw), **fmt}
                elif isinstance(raw, str) and raw != "":
                    cell = {**self._cell_string(raw), **fmt}
                else:
                    cell = dict(fmt)  # blank value, format only
                cells.append(cell)
            rows_celldata.append({"values": cells})
        return rows_celldata

    def _summary_celldata_for_row(
        self,
        r: int,
        last_col_letter: str,
        columns: list[HeaderColumn],
        row_values: list[Any],
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Return (B, C, D) CellData dicts for a metric row r.

        numberFormat is NOT set here — applied by a separate repeatCell
        request to keep the main updateCells safe vs. template formats.
        """
        if r in self.BLANK_SUMMARY_ROWS:
            return (self._cell_blank(), self._cell_blank(), self._cell_blank())

        sparkline = (
            f'=IFERROR(SPARKLINE(FILTER({FIRST_DATA_COL}{r}:{last_col_letter}{r};'
            f'{FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя");'
            f'{self.SPARKLINE_OPTS});"")'
        )
        b_cell = self._cell_formula(sparkline)

        if r == 21:
            weighted_price = (
                f'=IFERROR('
                f'SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}9:{last_col_letter}9))*'
                f'{FIRST_DATA_COL}9:{last_col_letter}9)/'
                f'SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}6:{last_col_letter}6))*'
                f'{FIRST_DATA_COL}6:{last_col_letter}6);"-")'
            )
            return (b_cell, self._cell_blank(), self._cell_formula(weighted_price))

        raw_summary = _build_summary_values_from_builder_daily_matrix(
            columns=columns,
            row_values=row_values,
            row_number=r,
            blank_summary_rows=self.BLANK_SUMMARY_ROWS,
            c_only_blank_rows=self.C_ONLY_BLANK_ROWS,
        )
        if raw_summary is not None:
            c_value, d_value = raw_summary
            return (
                b_cell,
                self._summary_scalar_cell(c_value),
                self._summary_scalar_cell(d_value),
            )

        if r == 95:
            avg_zero = (
                f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                f'{FIRST_DATA_COL}{r}:{last_col_letter}{r})/'
                f'SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r})));0)'
            )
            return (b_cell, self._cell_blank(), self._cell_formula(avg_zero))

        if r in self.ZERO_ON_ERROR_AVG_ROWS:
            avg_numeric_days = (
                f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                f'{FIRST_DATA_COL}{r}:{last_col_letter}{r})/'
                f'SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r})));0)'
            )
            total = (
                f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                f'{FIRST_DATA_COL}{r}:{last_col_letter}{r});0)'
            )
            return (
                b_cell,
                self._cell_formula(total),
                self._cell_formula(avg_numeric_days),
            )

        if r in self.C_ONLY_BLANK_ROWS:
            avg_standalone = (
                f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                f'{FIRST_DATA_COL}{r}:{last_col_letter}{r})/'
                f'SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r})));"-")'
            )
            d_cell = self._cell_formula(avg_standalone)
            c_cell = self._cell_blank()
        else:
            total = (
                f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                f'{FIRST_DATA_COL}{r}:{last_col_letter}{r});"-")'
            )
            avg = (
                f'=IFERROR(IF(C{r}="-";"-";'
                f'C{r}/SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))));"-")'
            )
            c_cell = self._cell_formula(total)
            d_cell = self._cell_formula(avg)
        return (b_cell, c_cell, d_cell)


    # -- Trim grid to 126 rows ----------------------------------------------

    async def _trim_grid(self, sid: str, sheet_id: int) -> None:
        """Shrink rowCount to DATA_LAST_ROW so empty rows below 126 don't
        eat into the spreadsheet's 10M cell limit. Ensure columnCount is
        wide enough to hold the maximum dynamic column we'll write to —
        a month can need up to ~36 columns (31 days + ~5 weeks)."""
        meta = await self._run_sync(
            lambda: self.svc.spreadsheets().get(
                spreadsheetId=sid,
                fields="sheets(properties(sheetId,title,gridProperties))",
            ).execute()
        )
        cur_rows = 0
        cur_cols = 0
        for s in meta.get("sheets", []):
            if s["properties"].get("title") == SHEET_TITLE:
                cur_rows = int(s["properties"]["gridProperties"].get("rowCount", 0))
                cur_cols = int(s["properties"]["gridProperties"].get("columnCount", 0))
                break

        # Target: 126 rows × at least MIN_COLS columns.
        # MIN_COLS = 4 (A..D) + 31 days + 6 weekly = 41. We round up
        # to 50 for headroom (in case of a quarter-style view later).
        MIN_COLS = 50
        target_cols = max(cur_cols, MIN_COLS)

        requests: list[dict[str, Any]] = []
        if cur_rows != DATA_LAST_ROW or cur_cols != target_cols:
            requests.append({
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "gridProperties": {
                            "rowCount": DATA_LAST_ROW,
                            "columnCount": target_cols,
                        },
                    },
                    "fields": "gridProperties.rowCount,gridProperties.columnCount",
                }
            })
        if requests:
            await self._run_sync(
                lambda: self.svc.spreadsheets().batchUpdate(
                    spreadsheetId=sid,
                    body={"requests": requests},
                ).execute()
            )
            logger.info(
                f"[{sid}] Adjusted '{SHEET_TITLE}' grid → "
                f"rowCount={DATA_LAST_ROW}, columnCount={target_cols}"
            )
        # Stash the column tail used for trim/wipe operations.
        self._grid_tail_col_idx = target_cols - 1

    # -- Header (rows 4 & 5) -------------------------------------------------

    async def _write_header(self, sid: str, columns: list[HeaderColumn]) -> int:
        """Write E4..*4 (dates) and E5..*5 (DOW). Returns last column index."""
        if not columns:
            return _col_idx(FIRST_DATA_COL)
        first_col = columns[0].letter
        last_col = columns[-1].letter
        data_last_col = _last_data_column_letter(columns)
        date_row = [c.label_date for c in columns]
        dow_row = [c.label_dow for c in columns]

        # Pad the trailing columns of row 4/5 with blanks if the previous
        # period was longer — otherwise stale dates linger in the sheet.
        # We assume the master template starts with no extra dates.
        await self._run_sync(
            lambda: self.svc.spreadsheets().values().batchUpdate(
                spreadsheetId=sid,
                body={
                    "valueInputOption": "USER_ENTERED",
                    "data": [
                        {
                            "range": f"'{SHEET_TITLE}'!{first_col}{HEADER_DATE_ROW}:{last_col}{HEADER_DATE_ROW}",
                            "values": [date_row],
                        },
                        {
                            "range": f"'{SHEET_TITLE}'!{first_col}{HEADER_DOW_ROW}:{last_col}{HEADER_DOW_ROW}",
                            "values": [dow_row],
                        },
                    ],
                },
            ).execute()
        )
        return _col_idx(last_col)

    async def _clear_trailing_header(self, sid: str, last_used_col_idx: int) -> None:
        """Wipe dates/DOWs in columns past the new header tail."""
        next_col = _col_letter(last_used_col_idx + 1)
        # Cap the wipe range at the actual grid width (set by _trim_grid).
        tail_idx = getattr(self, "_grid_tail_col_idx", _col_idx("BZ"))
        if last_used_col_idx >= tail_idx:
            return  # nothing to clear
        tail_letter = _col_letter(tail_idx)
        await self._run_sync(
            lambda: self.svc.spreadsheets().values().clear(
                spreadsheetId=sid,
                range=f"'{SHEET_TITLE}'!{next_col}{HEADER_DATE_ROW}:{tail_letter}{HEADER_DOW_ROW}",
            ).execute()
        )

    # -- Weekly fill ---------------------------------------------------------

    async def _refresh_weekly_fill(
        self,
        sid: str,
        sheet_id: int,
        columns: list[HeaderColumn],
    ) -> None:
        """Repaint weekly columns lightgreen, all other dynamic columns white.

        Affects rows 4..DATA_LAST_ROW. The block of A:D and the row 12
        "Плановые показатели ↓" header keeps its template colour because
        we only touch dynamic columns (E onwards).

        We send a single batchUpdate with two repeatCell requests:
          1. white fill for the entire dynamic range (E..last_col, rows 4..126)
          2. green fill for each weekly column (override on top of #1)
        """
        if not columns:
            return
        first_col_idx = _col_idx(FIRST_DATA_COL)
        last_col_idx = _col_idx(columns[-1].letter)

        # Wipe the green out of any column past the current tail too.
        tail_idx = getattr(self, "_grid_tail_col_idx", _col_idx("BZ"))
        wipe_last_idx = max(last_col_idx, tail_idx)

        requests: list[dict[str, Any]] = []
        requests.append({
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": HEADER_DATE_ROW - 1,    # row 4 → 0-based 3
                    "endRowIndex": DATA_LAST_ROW,            # row 126 (exclusive)
                    "startColumnIndex": first_col_idx,
                    "endColumnIndex": wipe_last_idx + 1,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {
                            "red": WHITE_RGB[0],
                            "green": WHITE_RGB[1],
                            "blue": WHITE_RGB[2],
                        }
                    }
                },
                "fields": "userEnteredFormat.backgroundColor",
            }
        })
        for col in columns:
            if not col.is_weekly:
                continue
            col_idx = _col_idx(col.letter)
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": HEADER_DATE_ROW - 1,
                        "endRowIndex": DATA_LAST_ROW,
                        "startColumnIndex": col_idx,
                        "endColumnIndex": col_idx + 1,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {
                                "red": WEEKLY_GREEN_RGB[0],
                                "green": WEEKLY_GREEN_RGB[1],
                                "blue": WEEKLY_GREEN_RGB[2],
                            }
                        }
                    },
                    "fields": "userEnteredFormat.backgroundColor",
                }
            })
        await self._run_sync(
            lambda: self.svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": requests},
            ).execute()
        )

    # Rows that contain percent values (stored as fractions 0..1 in cells).
    # We force "0.00%" format on B/C/D + dynamic data columns so they render
    # as "12,00%" instead of "0,12%".
    PERCENT_ROWS = frozenset({
        18, 19,                  # конверсии
        22,                      # % СПП
        27, 28, 30,              # ДРР %
        44, 45, 46,              # CTR
        61,                      # процент органических кликов
        65,                      # % выкупа
        114,                     # процент на маркетинг (manual ставка %)
        124,                     # ROI
    })

    # Rows where the template defaulted to a percent format but the values
    # are actually ruble amounts. We force "#,##0.00" so 1305.6 renders as
    # "1 305,60" instead of "1305,60%".
    RUBLE_OVERRIDE_ROWS = frozenset({
        118,                     # комиссия WB (руб)
        119,                     # эквайринг (руб)
        120,                     # комиссия WB + эквайринг (руб)
    })

    async def _apply_percent_format(
        self,
        sid: str,
        sheet_id: int,
        columns: list[HeaderColumn],
    ) -> None:
        """Set numberFormat='0.00%' on all percent rows for B/C/D + the
        full dynamic range E..lastCol. Sheets multiplies by 100 at render
        time, so values stored as fractions (0.12) display as "12,00%".
        """
        if not columns:
            return
        first_col_idx = _col_idx(FIRST_DATA_COL)
        last_col_idx = _col_idx(columns[-1].letter)
        requests: list[dict[str, Any]] = []
        for row in self.PERCENT_ROWS:
            # B/C/D (columns 1..3 zero-based)
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row - 1,
                        "endRowIndex": row,
                        "startColumnIndex": 1,
                        "endColumnIndex": 4,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "PERCENT", "pattern": "0.00%"},
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            })
            # E..lastCol — daily + weekly area
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row - 1,
                        "endRowIndex": row,
                        "startColumnIndex": first_col_idx,
                        "endColumnIndex": last_col_idx + 1,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "PERCENT", "pattern": "0.00%"},
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            })
        for row in self.RUBLE_OVERRIDE_ROWS:
            # B/C/D
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row - 1,
                        "endRowIndex": row,
                        "startColumnIndex": 1,
                        "endColumnIndex": 4,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"},
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            })
            # E..lastCol
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row - 1,
                        "endRowIndex": row,
                        "startColumnIndex": first_col_idx,
                        "endColumnIndex": last_col_idx + 1,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"},
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            })
        await self._run_sync(
            lambda: self.svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": requests},
            ).execute()
        )

    async def _write_warehouse_names(
        self,
        sid: str,
        warehouse_names: list[str],
    ) -> None:
        """Write up to 21 warehouse names into A71..A91, padding with '-'."""
        names = list(warehouse_names[:WAREHOUSE_ROWS_COUNT])
        while len(names) < WAREHOUSE_ROWS_COUNT:
            names.append(WAREHOUSE_PLACEHOLDER)
        rng = f"'{SHEET_TITLE}'!A{WAREHOUSE_ROWS_START}:A{WAREHOUSE_ROWS_START + WAREHOUSE_ROWS_COUNT - 1}"
        await self._run_sync(
            lambda: self.svc.spreadsheets().values().update(
                spreadsheetId=sid,
                range=rng,
                valueInputOption="USER_ENTERED",
                body={"values": [[n] for n in names]},
            ).execute()
        )

    async def _set_loading_status(self, sid: str) -> None:
        await self._run_sync(
            lambda: self.svc.spreadsheets().values().update(
                spreadsheetId=sid,
                range=f"'{SHEET_TITLE}'!{STATUS_DISPLAY_RANGE}",
                valueInputOption="USER_ENTERED",
                body={"values": [[STATUS_LOADING_TEXT, "", ""], ["", "", ""]]},
            ).execute()
        )

    async def _restore_status_formula(self, sid: str) -> None:
        await self._run_sync(
            lambda: self.svc.spreadsheets().values().update(
                spreadsheetId=sid,
                range=f"'{SHEET_TITLE}'!{STATUS_DISPLAY_RANGE}",
                valueInputOption="USER_ENTERED",
                body={"values": [[STATUS_READY_FORMULA, "", ""], ["", "", ""]]},
            ).execute()
        )

    # -- Public entry point --------------------------------------------------

    async def rebuild(
        self,
        spreadsheet_id: str,
        vendor_code: str,
        period: Period | None = None,
    ) -> None:
        """Rebuild the РНП по SKU sheet for one SKU.

        If `period` is omitted, derives it from the «Дата» sheet (B3=month,
        C3=year). Writes:
        - dates / DOWs in row 4-5
        - metric values in rows 6..126 across daily + weekly columns
        - top-21 warehouses in A71..A91
        - lightgreen background on weekly columns (and removes old green)
        - trims rowCount to 126
        """
        sid = spreadsheet_id
        vendor_code = (vendor_code or "").strip()
        if not vendor_code:
            raise ValueError("vendor_code is required")

        rebuilt = False
        try:
            if period is None:
                period = await self._read_period_from_date_sheet(sid)

            # Resolve nm_id — use the trim-aware lookup we fixed earlier.
            article = await FunnelDbService().get_article_by_vendor_code(sid, vendor_code)
            nm_id = int(article.get("nmId") or 0)
            if nm_id <= 0:
                logger.warning(
                    f"[{sid}] vendor_code '{vendor_code}' not found in funnel_daily; "
                    "writing a dates-only header with empty data."
                )

            # ─── ONE Sheets read: sheet_id + grid dimensions ──────────────────
            sheet_id, cur_rows, cur_cols = await self._resolve_sheet_meta(sid)

            # ─── DB reads (parallel-friendly, no Sheets quota cost) ───────────
            columns = _build_header_columns(period)
            unit_cost_by_day = await self._load_unit_cost_by_day_for_vendor(
                sid,
                nm_id,
                vendor_code,
                period.date_from,
                period.date_to,
            )
            metrics_by_day: dict[str, RnpSkuDayMetrics] = {}
            if nm_id > 0:
                metrics_by_day = await RnpSkuMetricsService().build_metrics(
                    spreadsheet_id=sid,
                    nm_id=nm_id,
                    vendor_code=vendor_code,
                    date_from=period.date_from,
                    date_to=period.date_to,
                    unit_cost_by_day=unit_cost_by_day,
                )
            planning_by_day = await self._load_planning_qty(sid, nm_id, period)

            # Top-21 warehouses by total quantity over the period.
            warehouse_totals: dict[str, int] = {}
            for day_metric in metrics_by_day.values():
                for wh, qty in day_metric.warehouse_named_qty.items():
                    warehouse_totals[wh] = warehouse_totals.get(wh, 0) + int(qty)
            top_warehouses_pairs = sorted(
                warehouse_totals.items(), key=lambda kv: kv[1], reverse=True
            )
            top_names = [name for name, _ in top_warehouses_pairs[:WAREHOUSE_ROWS_COUNT]]

            # ─── ONE Sheets write: trim + header + warehouses + data + formats ─
            await self._apply_full_rebuild(
                sid=sid,
                sheet_id=sheet_id,
                cur_rows=cur_rows,
                cur_cols=cur_cols,
                period=period,
                columns=columns,
                metrics_by_day=metrics_by_day,
                top_warehouses=top_names,
                planning_by_day=planning_by_day,
            )
            rebuilt = True

            logger.success(
                f"[{sid}] '{SHEET_TITLE}' rebuilt for vendor='{vendor_code}' nm_id={nm_id} "
                f"period={period.date_from}..{period.date_to} columns={len(columns)} "
                f"warehouses={len(top_names)}"
            )
        finally:
            if not rebuilt:
                try:
                    await self._restore_status_formula(sid)
                except Exception:
                    logger.exception(f"[{sid}] failed to restore '{SHEET_TITLE}' status formula")

    # -- Data matrix ---------------------------------------------------------

    async def _write_data_matrix(
        self,
        sid: str,
        columns: list[HeaderColumn],
        metrics_by_day: dict[str, RnpSkuDayMetrics],
        top_warehouses: list[str],
        planning_by_day: dict[str, float] | None = None,
    ) -> None:
        """Compute and write the metric matrix E6..lastCol126.

        Daily columns get values straight from `metrics_by_day`. Weekly
        columns get SUM-formulas over the preceding daily columns.
        """
        if not columns:
            return

        # rows 6..126 (1-based) → 121 metric rows
        n_rows = DATA_LAST_ROW - DATA_FIRST_ROW + 1
        n_cols = len(columns)
        matrix: list[list[Any]] = [["" for _ in range(n_cols)] for _ in range(n_rows)]

        # Helper: row index in matrix for a given absolute sheet row.
        def m_row(abs_row: int) -> int:
            return abs_row - DATA_FIRST_ROW

        # Step 1: fill daily columns from metrics.
        planning_by_day = planning_by_day or {}
        for col_idx, col in enumerate(columns):
            if col.is_weekly or col.day is None:
                continue
            day_key = col.day.isoformat()
            metric = metrics_by_day.get(day_key) or RnpSkuDayMetrics()
            self._fill_daily_column(
                matrix, col_idx, metric, top_warehouses,
                planning_qty=planning_by_day.get(day_key),
            )

        # Step 2: fill weekly columns with SUM-formulas referencing the
        # 6 preceding daily columns. We store the formula as a string;
        # USER_ENTERED-mode picks it up.
        for col_idx, col in enumerate(columns):
            if not col.is_weekly:
                continue
            # Find the start of this week — closest preceding column whose
            # `is_weekly` is True (or column 0 if none).
            week_start_idx = 0
            for back_idx in range(col_idx - 1, -1, -1):
                if columns[back_idx].is_weekly:
                    week_start_idx = back_idx + 1
                    break
            self._fill_weekly_column(
                matrix, col_idx, columns, week_start_idx, metrics_by_day,
            )

        # Step 3: write to the sheet in one batch.
        first_col = columns[0].letter
        last_col = columns[-1].letter
        rng = f"'{SHEET_TITLE}'!{first_col}{DATA_FIRST_ROW}:{last_col}{DATA_LAST_ROW}"
        await self._run_sync(
            lambda: self.svc.spreadsheets().values().update(
                spreadsheetId=sid,
                range=rng,
                valueInputOption="USER_ENTERED",
                body={"values": matrix},
            ).execute()
        )

        # Step 4: wipe any stale data in columns to the right of the new
        # tail (in case the previous period was longer).
        last_idx = _col_idx(last_col)
        tail_idx = getattr(self, "_grid_tail_col_idx", _col_idx("BZ"))
        if last_idx < tail_idx:
            next_col = _col_letter(last_idx + 1)
            tail_letter = _col_letter(tail_idx)
            await self._run_sync(
                lambda: self.svc.spreadsheets().values().clear(
                    spreadsheetId=sid,
                    range=f"'{SHEET_TITLE}'!{next_col}{DATA_FIRST_ROW}:{tail_letter}{DATA_LAST_ROW}",
                ).execute()
            )

        # Step 5: rewrite B/C/D formulas for every metric row so the
        # SPARKLINE / "Итого" / "1 заказ" formulas reference exactly the
        # current period range, not the template-default E:BE.
        await self._rewrite_summary_formulas(sid, data_last_col)

    # ------------------------------------------------------------------
    # Planning data (row 13)
    # ------------------------------------------------------------------

    async def _load_planning_qty(
        self,
        sid: str,
        nm_id: int,
        period: Period,
    ) -> dict[str, float]:
        """Pull daily planning quantities (row 13) from `manual_input_value`.

        Apps Script saves Планирование daily plan under:
          entity_type = 'planning_variant'
          entity_key  = '{nm_id}|barcode:{barcode}' если есть оба, иначе
                        '{nm_id}|vendor:{vc}|size:' (без barcode), иначе
                        '|barcode:{barcode}' (если nmId не парсится из
                        IMAGE-формулы в B-колонке листа Планирование)
          field_key   = 'day_NN' (NN = 01..31, day-of-month)
          report_date = first day of the planned month

        Стратегия лукапа: ищем по любому из 3-х префиксов одновременно
        (LIKE-фильтр), чтобы не зависеть от того, как Apps Script записал
        ключ для этого SKU.
        """
        if nm_id <= 0:
            return {}

        from sqlalchemy import or_, select as sa_select
        from database.models import ManualInputValue
        from database.session import get_session

        # Пытаемся узнать barcode для nm_id из supplier_order_raw —
        # это надёжнее чем funnel (там barcode не хранится).
        from database.models import SupplierOrderRaw
        async with get_session() as session:
            br_row = await session.execute(
                sa_select(SupplierOrderRaw.barcode)
                .where(
                    SupplierOrderRaw.spreadsheet_id == sid,
                    SupplierOrderRaw.nm_id == nm_id,
                    SupplierOrderRaw.barcode != "",
                )
                .limit(1)
            )
            barcode = (br_row.scalar() or "").strip()

        # Build candidate entity_key patterns (entity_type='planning_variant'):
        #   [a] '{nm_id}|barcode:{barcode}'   (when both known)
        #   [b] '{nm_id}|vendor:%'             (no barcode)
        #   [c] '|barcode:{barcode}'           (no nm_id in IMAGE formula)
        candidates: list[str] = []
        if barcode:
            candidates.append(f"{nm_id}|barcode:{barcode}")
            candidates.append(f"|barcode:{barcode}")
        candidates.append(f"{nm_id}|vendor:")  # exact prefix match via LIKE

        # Months that the period touches.
        months: set[tuple[int, int]] = set()
        cur = period.date_from
        while cur <= period.date_to:
            months.add((cur.year, cur.month))
            next_month = cur.month + 1
            next_year = cur.year
            if next_month > 12:
                next_month = 1
                next_year += 1
            cur = date(next_year, next_month, 1)

        out: dict[str, float] = {}
        async with get_session() as session:
            for year, month in months:
                month_start = date(year, month, 1)
                # Build a single OR over candidates:
                cond = or_(
                    *[
                        (ManualInputValue.entity_key == cand)
                        if not cand.endswith("|vendor:")
                        else ManualInputValue.entity_key.like(f"{cand}%")
                        for cand in candidates
                    ]
                )
                stmt = (
                    sa_select(
                        ManualInputValue.entity_key,
                        ManualInputValue.field_key,
                        ManualInputValue.value_json,
                    )
                    .where(
                        ManualInputValue.spreadsheet_id == sid,
                        ManualInputValue.entity_type == "planning_variant",
                        ManualInputValue.report_date == month_start,
                        ManualInputValue.field_key.like("day_%"),
                        cond,
                    )
                )
                rows = (await session.execute(stmt)).all()
                for ek, fk, val_json in rows:
                    try:
                        day_num = int(fk[4:]) if fk.startswith("day_") else 0
                    except ValueError:
                        continue
                    if day_num < 1 or day_num > 31:
                        continue
                    try:
                        day_date = date(year, month, day_num)
                    except ValueError:
                        continue
                    if not (period.date_from <= day_date <= period.date_to):
                        continue
                    # Decode value
                    import json
                    try:
                        value = json.loads(val_json)
                    except Exception:
                        value = val_json
                    qty: float | None = None
                    if isinstance(value, (int, float)):
                        qty = float(value)
                    elif isinstance(value, str):
                        s = value.replace("\xa0", "").replace(" ", "").replace(",", ".")
                        try:
                            qty = float(s) if s else None
                        except ValueError:
                            qty = None
                    if qty is None:
                        continue
                    # Если для одного дня попало несколько ключей — берём max
                    # (обычно совпадают; если нет — клиент явно поставил план).
                    prev = out.get(day_date.isoformat())
                    out[day_date.isoformat()] = max(prev, qty) if prev is not None else qty
        return out

    # ------------------------------------------------------------------
    # Data matrix
    # ------------------------------------------------------------------

    # Rows in column A that are blank "section dividers" — конструктор
    # не должен писать SPARKLINE / SUMPRODUCT в их B/C/D ячейки.
    # Это настоящие разделители/заголовки без данных.
    BLANK_SUMMARY_ROWS = frozenset({
        12,                  # "Плановые показатели ↓" header
        15, 17, 20, 24, 26,  # spacer rows in the metrics block
        29, 31,              # removed row 29 + spacer before ad block
        56, 60, 64, 68,      # spacer rows
        97,                  # spacer
        101, 105, 109,       # frozen-money block spacers
        111, 113,            # marketing block spacers
    })

    # Rows where only C (общая сумма) бессмысленна — это проценты, снимки,
    # соотношения. B (sparkline тренда) и D (среднее) — оставляем.
    C_ONLY_BLANK_ROWS = frozenset({
        18, 19,                   # конверсии
        21, 22, 23, 25,           # цена без СПП / %СПП / цена с СПП / рейтинг — снимки
        27, 28, 30,               # ДРР %
        44, 45, 46, 47, 48, 49,   # CTR/CPC/CPO/CPS реклама
        57, 58, 59, 61, 65,       # CPO/CPS/CR/viewability/%выкупа
        96,                       # размеры в наличии — снимок
        114,                      # comission % — manual вход
        117,                      # себестоимость — снимок
        124,                      # ROI %
        125,                      # ЧП с 1 продажи
    })

    SPARKLINE_OPTS = (
        '{"charttype"\\"column";"color"\\"#2F6BFF";'
        '"highcolor"\\"#0B5394";"lowcolor"\\"#9AA0A6";'
        '"empty"\\"zero";"nan"\\"convert";"ymin"\\0;'
        '"axis"\\TRUE;"axiscolor"\\"#BDBDBD"}'
    )

    async def _rewrite_summary_formulas(self, sid: str, last_col_letter: str) -> None:
        """For each metric row N from DATA_FIRST_ROW to DATA_LAST_ROW,
        write:
            BN = SPARKLINE(EN:lastN; opts)
            CN = SUMPRODUCT((E$5:last$5<>"неделя")*ISNUMBER(EN:lastN)*EN:lastN)
            DN = CN / count_of_daily_columns
        Where lastN is the last dynamic column in the current period.

        Spacer / header rows (BLANK_SUMMARY_ROWS) get empty B/C/D cells —
        they don't represent metrics, so a sparkline / sum would be
        meaningless on them.
        """
        n_rows = DATA_LAST_ROW - DATA_FIRST_ROW + 1
        rows_b: list[list[str]] = []
        rows_c: list[list[str]] = []
        rows_d: list[list[str]] = []
        for offset in range(n_rows):
            r = DATA_FIRST_ROW + offset
            if r in self.BLANK_SUMMARY_ROWS:
                rows_b.append([""])
                rows_c.append([""])
                rows_d.append([""])
                continue
            sparkline = (
                f'=IFERROR(SPARKLINE(FILTER({FIRST_DATA_COL}{r}:{last_col_letter}{r};'
                f'{FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя");'
                f'{self.SPARKLINE_OPTS});"")'
            )
            if r in self.C_ONLY_BLANK_ROWS:
                # B (sparkline) и D (среднее) есть, C пусто — D считается
                # автономно, без ссылки на C.
                avg_standalone = (
                    f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                    f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                    f'{FIRST_DATA_COL}{r}:{last_col_letter}{r})/'
                    f'SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                    f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r})));"-")'
                )
                rows_b.append([sparkline])
                rows_c.append([""])
                rows_d.append([avg_standalone])
                continue
            if r in self.ZERO_ON_ERROR_AVG_ROWS:
                total_zero = (
                    f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                    f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                    f'{FIRST_DATA_COL}{r}:{last_col_letter}{r});0)'
                )
                avg_numeric_days = (
                    f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                    f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                    f'{FIRST_DATA_COL}{r}:{last_col_letter}{r})/'
                    f'SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                    f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r})));0)'
                )
                rows_b.append([sparkline])
                rows_c.append([total_zero])
                rows_d.append([avg_numeric_days])
                continue
            total = (
                f'=IFERROR(SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))*'
                f'{FIRST_DATA_COL}{r}:{last_col_letter}{r});"-")'
            )
            avg = (
                f'=IFERROR(IF(C{r}="-";"-";'
                f'C{r}/SUMPRODUCT(({FIRST_DATA_COL}$5:{last_col_letter}$5<>"неделя")*'
                f'(ISNUMBER({FIRST_DATA_COL}{r}:{last_col_letter}{r}))));"-")'
            )
            rows_b.append([sparkline])
            rows_c.append([total])
            rows_d.append([avg])

        await self._run_sync(
            lambda: self.svc.spreadsheets().values().batchClear(
                spreadsheetId=sid,
                body={
                    "ranges": [
                        f"'{SHEET_TITLE}'!B{DATA_FIRST_ROW}:B{DATA_LAST_ROW}",
                        f"'{SHEET_TITLE}'!C{DATA_FIRST_ROW}:C{DATA_LAST_ROW}",
                        f"'{SHEET_TITLE}'!D{DATA_FIRST_ROW}:D{DATA_LAST_ROW}",
                    ],
                },
            ).execute()
        )

        await self._run_sync(
            lambda: self.svc.spreadsheets().values().batchUpdate(
                spreadsheetId=sid,
                body={
                    "valueInputOption": "USER_ENTERED",
                    "data": [
                        {
                            "range": f"'{SHEET_TITLE}'!B{DATA_FIRST_ROW}:B{DATA_LAST_ROW}",
                            "values": rows_b,
                        },
                        {
                            "range": f"'{SHEET_TITLE}'!C{DATA_FIRST_ROW}:C{DATA_LAST_ROW}",
                            "values": rows_c,
                        },
                        {
                            "range": f"'{SHEET_TITLE}'!D{DATA_FIRST_ROW}:D{DATA_LAST_ROW}",
                            "values": rows_d,
                        },
                    ],
                },
            ).execute()
        )

    # -- Per-column fillers --------------------------------------------------

    def _fill_daily_column(
        self,
        matrix: list[list[Any]],
        col_idx: int,
        columns: list[HeaderColumn],
        m: RnpSkuDayMetrics,
        top_warehouses: list[str],
        planning_qty: float | None = None,
    ) -> None:
        """Fill one daily column (rows 6..126) with metric values.

        Row → metric mapping (per current template, A1:A126):
          6  Заказов (шт)                       order_count
          7  Искусственные заказы (шт)          (manual — leave 0; user fills)
          8  Органические заказы (шт)           = order_count - row7
          9  Заказов (руб)                      order_sum
         10  Искусственные заказы (руб)         (manual — leave 0)
         11  Органические заказы (руб)          = order_sum - row10
         12  "Плановые показатели ↓" header     (skip — A12 is the label)
         13  Заказов (шт) План                  (manual)
         14  Заказов (руб) План                 (manual)
         15  blank
         16  Корзины (шт)                       cart_count
         17  blank
         18  Конверсия в корзину (Общая)        = cart_count / open_count
         19  Конверсия в заказ (Общая)          = order_count / cart_count
         20  blank
         21  Стоимость товара до СПП            latest_price_no_spp
         22  % СПП                              latest_spp_pct
         23  Стоимость товара с СПП             latest_price_with_spp
         24  blank
         25  Средний балл крайних 10 отзывов    avg_last_10_feedback_rating
         26  blank
         27  ДРР от Заказов                     ad_spend_total / order_sum
         28  ДРР от Органики (%)                ad_spend_total / organic_orders_sum
         30  ДРР от Выкупов                     ad_spend_total / buyout_sum
         31  blank
         32  Расходы на рекламу                 ad_spend_total
         33  Расх. на Единая РК                 ad_spend_unified
         34  Расх. на Ручная РК                 ad_spend_manual
         35  Рекламная ставка                   ad_avg_cpm_total
         36  Ставка: Ручная РК                  ad_avg_cpm_manual
         37  Ставка: Единая РК                  ad_avg_cpm_unified
         38  Показы из рекламы                  ad_views_total
         39  Показы: Ручная РК                  ad_views_manual
         40  Показы: Единая РК                  ad_views_unified
         41  Клики из рекламы                   ad_clicks_total
         42  Клики: Ручная РК                   ad_clicks_manual
         43  Клики: Единая РК                   ad_clicks_unified
         44  CTR из рекламы                     clicks/views
         45  CTR: Ручная РК                     clicks/views (manual)
         46  CTR: Единая РК                     clicks/views (unified)
         47  CPC из рекламы                     spend/clicks
         48  CPC: Ручная РК                     spend_manual/clicks_manual
         49  CPC: Единая РК                     spend_unified/clicks_unified
         50  Корзины из рекламы                 ad_atbs_total
         51  Корзины: Ручная РК                 ad_atbs_manual
         52  Корзины: Единая РК                 ad_atbs_unified
         53  Заказы из рекламы                  ad_orders_total
         54  Заказы: Ручная РК                  ad_orders_manual
         55  Заказы: Единая РК                  ad_orders_unified
         56  blank
         57  CPO                                ad_spend_total/ad_orders_total
         58  CPS                                ad_spend_total/(ad_orders_total*buyout_pct_avg)
         59  Заказов с 1000 показов             order_count / (ad_views_total/1000)
         60  blank
         61  Процент органических кликов        (open_count - ad_clicks)/open_count
         62  Сумма переходов в карточку         open_count
         63  Сумма органических переходов       open_count - ad_clicks_total
         64  blank
         65  Процент выкупа (%)                 buyout_pct_avg
         66  Выкупов шт                         buyout_count
         67  Выкупов руб                        buyout_sum
         68  blank
         69  Остаток на своем складе/ФФ         (manual)
         70  Остаток на складах WB (шт)         warehouse_total_qty
         71..91  warehouses by name             warehouse_named_qty[name]
         92  Еще катается (шт)                  to_customer + return
         93  В пути к покупателю                to_customer_qty
         94  В пути от покупателя               return_qty
         95  Хватит на дней                     placeholder formula
         96  Размеры в наличии                  warehouse_sizes_count
         97  blank
        121  Логистика до клиента               finance.deliveryService where deliveryAmount > 0
        122  Обратная логистика                 finance.deliveryService where returnAmount > 0
        123  Итоговая логистика                 = 121 + 122
         98..126: финансовая модель — placeholder-формулы (см. _placeholder_finance_formulas)
        """
        def put(row: int, val: Any) -> None:
            matrix[row - DATA_FIRST_ROW][col_idx] = val

        def put_formula(row: int, formula: str) -> None:
            matrix[row - DATA_FIRST_ROW][col_idx] = formula

        def weighted_orders_speed_value() -> float:
            daily_positions = [
                idx for idx, col in enumerate(columns)
                if not col.is_weekly and col.day is not None and idx <= col_idx
            ]
            if not daily_positions:
                return 0.0

            order_values = [
                float(matrix[6 - DATA_FIRST_ROW][idx])
                for idx in daily_positions
                if isinstance(matrix[6 - DATA_FIRST_ROW][idx], (int, float))
            ]
            if not order_values:
                return 0.0

            def _window_avg(window_size: int) -> float:
                values = order_values[-window_size:]
                if not values:
                    return 0.0
                return sum(values) / len(values)

            return (
                _window_avg(30) * 0.15
                + _window_avg(7) * 0.30
                + _window_avg(3) * 0.45
                + _window_avg(1) * 0.10
            )

        # — Orders & buyouts —
        put(6, m.order_count)
        # row 7 — Искусственные заказы (шт).
        # Складываем два источника:
        #   1) правый блок K:M (дата / артикул / кол-во штук),
        #   2) левый блок A:E: если A = дата заказа блогером и E = TRUE,
        #      то считаем +1 заказ для артикула/склейки из H.
        col_letter = _col_letter(_col_idx(FIRST_DATA_COL) + col_idx)
        put_formula(7,
            f"=IFERROR(SUMIFS("
            f"'Внешняя реклама и самовыкупы'!M:M;"
            f"'Внешняя реклама и самовыкупы'!K:K;{col_letter}4;"
            f"'Внешняя реклама и самовыкупы'!L:L;$B$1);0)"
            f"+IFERROR(SUMPRODUCT(("
            f"'Внешняя реклама и самовыкупы'!$A$5:$A$1000<>\"\""
            f")*("
            f"IFERROR('Внешняя реклама и самовыкупы'!$A$5:$A$1000+0;"
            f"IFERROR(DATE(VALUE(RIGHT('Внешняя реклама и самовыкупы'!$A$5:$A$1000;4));"
            f"VALUE(MID('Внешняя реклама и самовыкупы'!$A$5:$A$1000;4;2));"
            f"VALUE(LEFT('Внешняя реклама и самовыкупы'!$A$5:$A$1000;2)));0))="
            f"IFERROR({col_letter}4+0;"
            f"IFERROR(DATE(VALUE(RIGHT({col_letter}4;4));VALUE(MID({col_letter}4;4;2));VALUE(LEFT({col_letter}4;2)));0))"
            f")*('Внешняя реклама и самовыкупы'!$E$5:$E$1000=TRUE)*"
            f"ISNUMBER(SEARCH($B$1;'Внешняя реклама и самовыкупы'!$H$5:$H$1000)));0)"
        )
        # row 8 = orders − artificial; computed via formula referencing this column
        put_formula(8, f"=IFERROR({col_letter}6-{col_letter}7;{col_letter}6)")
        put(9, _round(m.order_sum))
        # row 10 — Искусственные заказы (руб) = (заказы руб / заказы шт) * row7
        put_formula(10,
            f"=IFERROR({col_letter}7*{col_letter}21;\"\")"
        )
        put_formula(11, f"=IFERROR({col_letter}9-{col_letter}10;{col_letter}9)")
        # rows 12-14 manual / template-static
        # row 13 — Заказов (шт) План — приходит из БД (planning_variant.day_NN)
        if planning_qty is not None and planning_qty > 0:
            put(13, planning_qty)
        # row 14 — Заказов (руб) План = (заказы руб / заказы шт) * row13
        put_formula(14,
            f"=IFERROR({col_letter}13*{col_letter}21;\"\")"
        )
        # row 16 cart count
        put(16, m.cart_count)
        # row 18 / 19 — conversion formulas
        put_formula(18, f"=IFERROR({col_letter}16/{col_letter}62;0)")
        put_formula(19, f"=IFERROR({col_letter}6/{col_letter}16;0)")
        # rows 21-23 — price snapshots.
        # 21 comes from funnel avg order price; 22/23 are written only when
        # orders reports provided real SPP data.
        if m.latest_price_no_spp is not None:
            put(21, m.latest_price_no_spp)
        if m.latest_spp_pct is not None:
            # Stored as percent (×100). Convert to fraction for "0.00%" format.
            put(22, m.latest_spp_pct / 100.0)
        if m.latest_price_with_spp is not None:
            put(23, m.latest_price_with_spp)
        tax_rate_expr = _formula_percent_literal(m.tax_rate)
        # row 25 — feedback (latest in period)
        if m.avg_last_10_feedback_rating is not None:
            put(25, m.avg_last_10_feedback_rating)

        # — DRR formulas —
        put_formula(27, f'=IF(ISNUMBER({col_letter}32);IF({col_letter}32=0;0;IFERROR({col_letter}32/{col_letter}9;"-"));"-")')
        put_formula(28, f'=IF(ISNUMBER({col_letter}32);IF({col_letter}32=0;0;IFERROR({col_letter}32/{col_letter}11;"-"));"-")')
        put_formula(30, f'=IF(ISNUMBER({col_letter}32);IF({col_letter}32=0;0;IFERROR({col_letter}32/{col_letter}67;"-"));"-")')

        # — Ad spend / views / clicks / atbs / orders —
        put(32, _round(m.ad_spend_total) if m.has_ad_data else "-")
        put(33, _round(m.ad_spend_unified) if m.has_ad_data else "-")
        put(34, _round(m.ad_spend_manual) if m.has_ad_data else "-")
        put(35, _round(m.ad_avg_cpm_total or 0.0) if m.has_ad_data else "-")
        put(36, _round(m.ad_avg_cpm_manual or 0.0) if m.has_ad_data else "-")
        put(37, _round(m.ad_avg_cpm_unified or 0.0) if m.has_ad_data else "-")
        put(38, m.ad_views_total if m.has_ad_data else "-")
        put(39, m.ad_views_manual if m.has_ad_data else "-")
        put(40, m.ad_views_unified if m.has_ad_data else "-")
        put(41, m.ad_clicks_total if m.has_ad_data else "-")
        put(42, m.ad_clicks_manual if m.has_ad_data else "-")
        put(43, m.ad_clicks_unified if m.has_ad_data else "-")
        # CTR/CPC/CPO/CPS/conversions
        put_formula(44, f"=IFERROR({col_letter}41/{col_letter}38;\"-\")")
        put_formula(45, f"=IFERROR({col_letter}42/{col_letter}39;\"-\")")
        put_formula(46, f"=IFERROR({col_letter}43/{col_letter}40;\"-\")")
        put_formula(47, f"=IFERROR({col_letter}32/{col_letter}41;\"-\")")
        put_formula(48, f"=IFERROR({col_letter}34/{col_letter}42;\"-\")")
        put_formula(49, f"=IFERROR({col_letter}33/{col_letter}43;\"-\")")
        put(50, m.ad_atbs_total if m.has_ad_data else "-")
        put(51, m.ad_atbs_manual if m.has_ad_data else "-")
        put(52, m.ad_atbs_unified if m.has_ad_data else "-")
        put(53, m.ad_orders_total if m.has_ad_data else "-")
        put(54, m.ad_orders_manual if m.has_ad_data else "-")
        put(55, m.ad_orders_unified if m.has_ad_data else "-")

        put_formula(57, f'=IF(ISNUMBER({col_letter}32);IF({col_letter}32=0;0;IFERROR({col_letter}32/{col_letter}53;"-"));"-")')
        put_formula(58, f'=IF(ISNUMBER({col_letter}32);IF({col_letter}32=0;0;IFERROR({col_letter}32/({col_letter}53*{col_letter}65);"-"));"-")')
        put_formula(59, f"=IFERROR({col_letter}6/({col_letter}38/1000);0)")

        put_formula(61, f"=IFERROR(({col_letter}62-{col_letter}41)/{col_letter}62;\"\")")
        put(62, m.open_count)
        put_formula(63, f"=IFERROR({col_letter}62-{col_letter}41;\"\")")

        # — Buyout —
        if m.buyout_pct_avg is not None:
            # Stored as percent (×100). Convert to fraction for "0.00%" format.
            put(65, m.buyout_pct_avg / 100.0)
        else:
            put(65, "-")
        put(66, m.buyout_count)
        put(67, _round(m.buyout_sum))

        # — Warehouses (rows 69..96) —
        # row 69 — FBS (свой склад) — отдельно от складов WB
        put(69, int(m.fbs_qty or 0))
        put(70, int(m.warehouse_total_qty or 0))
        for wh_idx, wh_name in enumerate(top_warehouses[:WAREHOUSE_ROWS_COUNT]):
            row = WAREHOUSE_ROWS_START + wh_idx
            qty = m.warehouse_named_qty.get(wh_name)
            if qty is not None and qty > 0:
                put(row, qty)
        put_formula(92, f"=IFERROR({col_letter}93+{col_letter}94;\"\")")
        put(93, m.warehouse_to_customer_qty)
        put(94, m.warehouse_return_qty)
        weighted_speed = weighted_orders_speed_value()
        total_stock_qty = float(m.fbs_qty or 0) + float(m.warehouse_total_qty or 0)
        put(95, round(total_stock_qty / weighted_speed, 6) if weighted_speed > 0 else 0)
        put(96, m.warehouse_sizes_count)

        # — Placeholder formulas for the financial model (rows 98..126) —
        # Note: these are best-effort placeholders. They won't error out
        # but the absolute values may not be meaningful until actual
        # cost / commission / logistics inputs are wired in.
        # Остатки в финмодели = склады WB (row 70) + свой склад/ФФ (row 69)
        stock_total = f"({col_letter}69+{col_letter}70)"
        put_formula(98, f"=IFERROR(({stock_total}+{col_letter}92)*{col_letter}117;\"\")")
        put_formula(99, f"=IFERROR({stock_total}*{col_letter}117;\"\")")
        put_formula(100, f"=IFERROR({col_letter}92*{col_letter}117;\"\")")
        put_formula(102, f"=IFERROR(({stock_total}+{col_letter}92)*{col_letter}21;\"\")")
        put_formula(103, f"=IFERROR({stock_total}*{col_letter}21;\"\")")
        put_formula(104, f"=IFERROR({col_letter}92*{col_letter}21;\"\")")
        put_formula(106, f"=IFERROR({col_letter}102-{col_letter}98;\"\")")
        put_formula(107, f"=IFERROR({col_letter}103-{col_letter}99;\"\")")
        put_formula(108, f"=IFERROR({col_letter}104-{col_letter}100;\"\")")
        # row 110 — внешний маркетинг, посчитанный на сервере.
        put(110, _round(m.external_ad_spend_rub))
        put_formula(112, f"=IFERROR({col_letter}32+{col_letter}110;{col_letter}32)")
        # row 114 — % маркетинга от заказов руб (E9). Берётся из планинга
        # (manual_input_value: planning + planning_variant) с учётом
        # выбранного режима 'percent' или 'fixed'. Считается per-day
        # в metrics, конструктор просто пишет долю.
        if m.marketing_share is not None:
            put(114, m.marketing_share)
        # row 115 — план затрат на маркетинг (руб) = % × заказы руб
        put_formula(115, f"=IFERROR({col_letter}9*{col_letter}114;\"\")")
        put_formula(116, f"=IFERROR({col_letter}115-{col_letter}112;\"\")")
        # row 117 (себестоимость) — берётся из nm_cost_history по дате.
        # Lookup: max(effective_date) where effective_date <= текущий день.
        if m.cost_on_day is not None:
            put(117, m.cost_on_day)
        # rows 118-120 — комиссия и эквайринг из отчёта реализаций:
        # 118 = комиссия WB (руб), 119 = эквайринг (руб),
        # 120 = комиссия WB + эквайринг (руб).
        put(118, _round(m.wb_commission_rub))
        put(119, _round(m.acquiring_rub))
        put_formula(120, f"=IFERROR({col_letter}118+{col_letter}119;\"\")")
        # rows 121-123 — логистика из отчёта реализаций:
        # 121 = доставка до клиента, 122 = доставка от клиента,
        # 123 = итоговая логистика в рублях.
        put(121, _round(m.logistics_to_customer_rub))
        put(122, _round(m.logistics_return_rub))
        put_formula(123, f"=IFERROR({col_letter}121+{col_letter}122;\"\")")
        # row 124 ROI — считается на сервере:
        # ЧП за день / себестоимость всех выкупленных товаров * 100%.
        if m.roi_pct is not None:
            put(124, m.roi_pct)
        if m.avg_profit_per_sale_rub is not None:
            put(125, m.avg_profit_per_sale_rub)
        else:
            put(125, "-")
        if m.profit_day_rub is not None:
            put(126, m.profit_day_rub)

    def _fill_weekly_column(
        self,
        matrix: list[list[Any]],
        col_idx: int,
        columns: list[HeaderColumn],
        week_start_idx: int,
        metrics_by_day: dict[str, RnpSkuDayMetrics],
    ) -> None:
        """For a weekly column, write SUM/AVG-formulas over the daily
        columns within the same week.

        For sums (counts, money), use SUM. For percentages and ratios,
        use AVERAGE over the daily column range so weekly KPIs don't
        get distorted.
        """
        # Range of daily columns belonging to this week:
        start_letter = columns[week_start_idx].letter
        # The daily column right before this weekly column.
        end_idx = col_idx - 1
        end_letter = columns[end_idx].letter

        # Rows that should be summed (counts / money):
        SUM_ROWS = {
            6, 7, 8, 9, 10, 11, 13, 14, 16, 32, 33, 34, 38, 39, 40, 41, 42, 43,
            50, 51, 52, 53, 54, 55, 62, 63, 66, 67, 110, 112, 115, 116,
            118, 119, 120,
            121, 122, 123,
            126,
        }
        AD_SUM_ROWS = {32, 33, 34, 38, 39, 40, 41, 42, 43, 50, 51, 52, 53, 54, 55}
        # Rows that should be averaged (rates, percentages, ratios):
        AVG_ROWS = {
            21, 22, 23, 25, 27, 28, 30, 35, 36, 37, 44, 45, 46, 47,
            48, 49, 57, 58, 59, 61, 65, 95, 114, 124,
        }
        # Rows that don't change in a week (latest snapshot — take last day):
        LAST_ROWS = {
            70, 92, 93, 94, 96, 117,
        } | set(range(WAREHOUSE_ROWS_START, WAREHOUSE_ROWS_START + WAREHOUSE_ROWS_COUNT))
        # Rows that are derived in the daily filler — for the weekly cell
        # it's nicer to keep the same derived formula referencing the
        # weekly column itself, so we propagate the formula. But that's
        # what `daily` filler already did when col_idx pointed to a
        # weekly column; we don't run that path. We treat them as AVG.
        # Other rows: leave blank (placeholders / blank separators).

        # Финансовые формулы (98-108): на недельной колонке считаем как
        # снимок на конец недели — используем self-reference (J{row}=...)
        # с помощью J69/J70/J117 которые сами через LAST_ROWS дают
        # значения последнего дня недели.
        wk = columns[col_idx].letter   # current weekly column letter, e.g. 'J'
        stock_total_w = f"({wk}69+{wk}70)"
        week_days = [
            columns[idx].day
            for idx in range(week_start_idx, col_idx)
            if not columns[idx].is_weekly and columns[idx].day is not None
        ]
        week_metrics = [metrics_by_day.get(day.isoformat()) or RnpSkuDayMetrics() for day in week_days]
        week_buyouts = sum(float(m.buyout_count or 0) for m in week_metrics)
        week_revenue_after_spp = sum(float(m.revenue_after_spp_rub or 0.0) for m in week_metrics)
        week_commission = sum(float(m.wb_commission_rub or 0.0) for m in week_metrics)
        week_acquiring = sum(float(m.acquiring_rub or 0.0) for m in week_metrics)
        week_storage = sum(float(m.paid_storage_rub or 0.0) for m in week_metrics)
        week_acceptance = sum(float(m.paid_acceptance_rub or 0.0) for m in week_metrics)
        week_external_ads = sum(float(m.external_ad_spend_rub or 0.0) for m in week_metrics)
        week_internal_ads = sum(float(m.ad_spend_total or 0.0) for m in week_metrics)
        week_tax = sum(float(m.tax_rub or 0.0) for m in week_metrics)
        week_cost_total = sum(float(m.cost_on_day or 0.0) * float(m.buyout_count or 0) for m in week_metrics)
        week_logistics_to = sum(float(m.logistics_to_customer_rub or 0.0) for m in week_metrics)
        week_logistics_return = sum(float(m.logistics_return_rub or 0.0) for m in week_metrics)
        week_ads_total = week_internal_ads + week_external_ads
        week_avg_price_after_spp = (week_revenue_after_spp / week_buyouts) if week_buyouts > 0 else None
        week_roi_pct = None
        week_profit = None
        week_profit = (
            week_revenue_after_spp
            - week_cost_total
            - week_commission
            - week_acquiring
            - week_logistics_to
            - week_logistics_return
            - week_storage
            - week_acceptance
            - week_tax
            - week_ads_total
        )
        week_has_financial_activity = any(
            abs(float(value or 0.0)) > 0
            for value in (
                week_revenue_after_spp,
                week_cost_total,
                week_commission,
                week_acquiring,
                week_logistics_to,
                week_logistics_return,
                week_storage,
                week_acceptance,
                week_tax,
                week_ads_total,
            )
        )
        week_roi_base = week_cost_total
        if week_roi_base <= 0:
            week_roi_base = sum(
                float(m.cost_on_day or 0.0)
                for m in week_metrics
                if float(m.cost_on_day or 0.0) > 0
                and any(
                    abs(float(value or 0.0)) > 0
                    for value in (
                        m.revenue_after_spp_rub,
                        m.wb_commission_rub,
                        m.acquiring_rub,
                        m.logistics_to_customer_rub,
                        m.logistics_return_rub,
                        m.paid_storage_rub,
                        m.paid_acceptance_rub,
                        m.tax_rub,
                        float(m.ad_spend_total or 0.0) + float(m.external_ad_spend_rub or 0.0),
                    )
                )
            )
        if not week_has_financial_activity:
            week_profit = None
        elif week_roi_base > 0:
            week_roi_pct = week_profit / week_roi_base
        week_avg_profit_per_sale = (
            week_profit / week_buyouts
            if week_profit is not None and week_buyouts > 0
            else None
        )
        WEEKLY_FINANCE_FORMULAS = {
            98:  f"=IFERROR(({stock_total_w}+{wk}92)*{wk}117;\"\")",
            99:  f"=IFERROR({stock_total_w}*{wk}117;\"\")",
            100: f"=IFERROR({wk}92*{wk}117;\"\")",
            102: f"=IFERROR(({stock_total_w}+{wk}92)*{wk}21;\"\")",
            103: f"=IFERROR({stock_total_w}*{wk}21;\"\")",
            104: f"=IFERROR({wk}92*{wk}21;\"\")",
            106: f"=IFERROR({wk}102-{wk}98;\"\")",
            107: f"=IFERROR({wk}103-{wk}99;\"\")",
            108: f"=IFERROR({wk}104-{wk}100;\"\")",
        }

        for row in range(DATA_FIRST_ROW, DATA_LAST_ROW + 1):
            r = row - DATA_FIRST_ROW
            if row in WEEKLY_FINANCE_FORMULAS:
                matrix[r][col_idx] = WEEKLY_FINANCE_FORMULAS[row]
            elif row == 69:
                matrix[r][col_idx] = int(week_metrics[-1].fbs_qty or 0) if week_metrics else 0
            elif row == 95:
                day_values = [
                    float(matrix[r][idx])
                    for idx in range(week_start_idx, col_idx)
                    if (
                        not columns[idx].is_weekly
                        and isinstance(matrix[r][idx], (int, float))
                    )
                ]
                matrix[r][col_idx] = round(sum(day_values) / len(day_values), 6) if day_values else 0
            elif row == 124 and week_roi_pct is not None:
                matrix[r][col_idx] = round(week_roi_pct, 6)
            elif row == 125 and week_avg_profit_per_sale is not None:
                matrix[r][col_idx] = round(week_avg_profit_per_sale, 6)
            elif row == 125:
                matrix[r][col_idx] = "-"
            elif row == 126 and week_profit is not None:
                matrix[r][col_idx] = round(week_profit, 2)
            elif row == 18:
                matrix[r][col_idx] = (
                    f"=IFERROR(SUM({start_letter}16:{end_letter}16)/"
                    f"SUM({start_letter}62:{end_letter}62);0)"
                )
            elif row == 19:
                matrix[r][col_idx] = (
                    f"=IFERROR(SUM({start_letter}6:{end_letter}6)/"
                    f"SUM({start_letter}16:{end_letter}16);0)"
                )
            elif row == 21:
                matrix[r][col_idx] = (
                    f"=IFERROR(SUM({start_letter}9:{end_letter}9)/"
                    f'SUM({start_letter}6:{end_letter}6);"-")'
                )
            elif row in AD_SUM_ROWS:
                matrix[r][col_idx] = (
                    f'=IF(COUNT({start_letter}{row}:{end_letter}{row})>0;'
                    f'SUM({start_letter}{row}:{end_letter}{row});"-")'
                )
            elif row in SUM_ROWS:
                matrix[r][col_idx] = (
                    f"=IFERROR(SUM({start_letter}{row}:{end_letter}{row});\"\")"
                )
            elif row in AVG_ROWS:
                fallback = "0" if row in self.ZERO_ON_ERROR_AVG_ROWS else '"-"'
                matrix[r][col_idx] = (
                    f"=IFERROR(AVERAGE({start_letter}{row}:{end_letter}{row});{fallback})"
                )
            elif row in LAST_ROWS:
                matrix[r][col_idx] = (
                    f"=IFERROR({end_letter}{row};\"\")"
                )
            # else: leave matrix[r][col_idx] = "" (template default)


def _round(x: float) -> float:
    return round(float(x or 0.0), 2)


def _formula_percent_literal(value: float | None) -> str:
    """Return a locale-safe percentage literal like ``7/100`` for Sheets."""
    rate = max(float(value or 0.0), 0.0)
    numerator = int(round(rate * 10000))
    return f"{numerator}/10000"
