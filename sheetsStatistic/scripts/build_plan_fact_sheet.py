from __future__ import annotations

import argparse
import asyncio
import calendar
import copy
import gzip
import json
import math
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from sqlalchemy import func, select

from config import settings
from database.models import FunnelDaily
from database.session import get_session
from services.sheets.auth import get_sheets_service
from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.wildberries.images import wb_image_formula
from utils.date_utils import msk_today, msk_yesterday


TITLE = "План/Факт"
LEGACY_TITLE = "План  Факт"
PLANNING_TITLE = "Планирование"
MY_PRODUCTS_TITLE = "Мои товары"

DEFAULT_TEMPLATE_JSON = str(Path(__file__).resolve().parents[1] / "templates" / "plan_fact_template.json.gz")
DEFAULT_SPREADSHEET_ID = settings.master_template_spreadsheet_id

REQUEST_CHUNK = 700
MAX_ROWS = 1000
DATA_START_ROW = 6
WEEK_BLOCK_COUNT = 5
DATE_BLOCK_START_COL = 19  # S
DATE_BLOCK_WIDTH = 5       # 4 visible metric columns + 1 hidden spacer
DATE_BLOCK_METRIC_WIDTH = 4
MAX_DAY_BLOCKS = 31
MIN_VISIBLE_DAY_BLOCKS = 14
MAX_COLS = DATE_BLOCK_START_COL + MAX_DAY_BLOCKS * DATE_BLOCK_WIDTH - 1

RU_MONTHS = [
    "",
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
]


@dataclass(slots=True)
class ArticleState:
    nm_id: int
    vendor_code: str
    barcode: str = ""
    size: str = ""
    brand: str = ""
    category: str = ""
    cluster: str = ""
    active: bool = True


@dataclass
class PlanFactRow:
    nm_id: int
    vendor_code: str
    category: str = ""
    plan_daily_qty: list[int] = field(default_factory=lambda: [0] * 31)
    plan_avg_check_weight: float = 0.0
    plan_avg_check_qty: float = 0.0
    fact_daily_qty: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    fact_daily_sum: dict[int, float] = field(default_factory=lambda: defaultdict(float))

    @property
    def plan_qty(self) -> int:
        return int(sum(self.plan_daily_qty))

    @property
    def plan_avg_check(self) -> float:
        if self.plan_avg_check_qty:
            return self.plan_avg_check_weight / self.plan_avg_check_qty
        return 0.0

    @property
    def plan_sum(self) -> float:
        return self.plan_qty * self.plan_avg_check

    @property
    def fact_qty(self) -> int:
        return int(sum(self.fact_daily_qty.values()))

    @property
    def fact_sum(self) -> float:
        return float(sum(self.fact_daily_sum.values()))

    @property
    def fact_avg_check(self) -> float:
        return self.fact_sum / self.fact_qty if self.fact_qty else 0.0


def _plan_fact_group_key(item: PlanFactRow) -> str:
    cluster = str(item.category or "").strip()
    if cluster:
        return f"cluster:{cluster.casefold()}"
    return f"item:{item.vendor_code.casefold()}:{item.nm_id}"


def _orders_per_day(item: PlanFactRow, elapsed_days: int) -> float:
    if elapsed_days <= 0:
        return 0.0
    return float(item.fact_qty or 0) / float(elapsed_days)


def _sort_plan_fact_rows(rows: list[PlanFactRow], *, elapsed_days: int) -> list[PlanFactRow]:
    group_max_orders_per_day: dict[str, float] = {}
    group_total_orders_per_day: dict[str, float] = defaultdict(float)
    group_label_sort: dict[str, str] = {}

    for item in rows:
        group_key = _plan_fact_group_key(item)
        orders_per_day = _orders_per_day(item, elapsed_days)
        group_max_orders_per_day[group_key] = max(
            group_max_orders_per_day.get(group_key, 0.0),
            orders_per_day,
        )
        group_total_orders_per_day[group_key] += orders_per_day
        group_label_sort[group_key] = str(item.category or item.vendor_code or "").casefold()

    return sorted(
        rows,
        key=lambda item: (
            -group_max_orders_per_day.get(_plan_fact_group_key(item), 0.0),
            -group_total_orders_per_day.get(_plan_fact_group_key(item), 0.0),
            group_label_sort.get(_plan_fact_group_key(item), ""),
            -_orders_per_day(item, elapsed_days),
            -item.fact_sum,
            -item.fact_qty,
            item.vendor_code.casefold(),
            item.nm_id,
        ),
    )


@dataclass(slots=True)
class SheetRefreshContext:
    sheet_id: int
    is_new_sheet: bool
    conditional_format_count: int
    available_titles: set[str]
    row_count: int
    col_count: int


async def _run_sync(func):
    return await asyncio.to_thread(func)


def _target_row_count(data_row_count: int) -> int:
    return max(MAX_ROWS, DATA_START_ROW + max(int(data_row_count), 0) - 1)


def _data_capacity(total_row_count: int) -> int:
    return max(0, int(total_row_count) - DATA_START_ROW + 1)


def _col_letter(n: int) -> str:
    result = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _parse_a1(a1: str) -> tuple[int, int]:
    letters = "".join(ch for ch in a1 if ch.isalpha())
    digits = "".join(ch for ch in a1 if ch.isdigit())
    row = int(digits)
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch.upper()) - 64)
    return row, col


def _load_template(path: str) -> dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        template = json.load(fh)
    for style in (template.get("styles") or {}).values():
        if style.get("verticalAlignment") == "CENTER":
            style["verticalAlignment"] = "MIDDLE"
    return template


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() not in {"", "false", "ложь", "нет", "0", "no"}


def _number(value: Any) -> float:
    if value in ("", None):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _int_value(value: Any) -> int:
    return int(round(_number(value)))


def _date_value(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def _format_int(value: float | int) -> str:
    return f"{int(round(float(value or 0))):,}".replace(",", " ")


def _format_money(value: float | int) -> str:
    return f"{int(round(float(value or 0))):,}".replace(",", " ")


def _text(value: str) -> str:
    return "'" + value


def _ratio(part: float, whole: float) -> float:
    if not whole:
        return 0.0
    return float(part or 0.0) / float(whole)


def _month_anchor_from_values(year_value: Any, month_value: Any, fallback: date) -> date:
    try:
        year = int(float(str(year_value).strip()))
    except (TypeError, ValueError):
        year = fallback.year
    month_text = str(month_value or "").strip().lower()
    month = next((idx for idx, name in enumerate(RU_MONTHS) if name.lower() == month_text), fallback.month)
    try:
        return date(year, month, 1)
    except ValueError:
        return date(fallback.year, fallback.month, 1)


def _month_bounds(anchor: date) -> tuple[date, date, int]:
    days_in_month = calendar.monthrange(anchor.year, anchor.month)[1]
    return anchor, date(anchor.year, anchor.month, days_in_month), days_in_month


def _day_block_start_col(day: int) -> int:
    return DATE_BLOCK_START_COL + (day - 1) * DATE_BLOCK_WIDTH


def _week_control_col(week_index: int) -> int:
    return _day_block_start_col(week_index * 7 + 1) - 1


def _visible_day_count(anchor: date, fact_date_to: date, days_in_month: int) -> int:
    today = msk_today()
    month_end = date(anchor.year, anchor.month, days_in_month)
    if month_end < today:
        return days_in_month
    if anchor <= today <= month_end:
        elapsed = max(1, min(fact_date_to.day, days_in_month)) if fact_date_to >= anchor else 1
        return max(MIN_VISIBLE_DAY_BLOCKS, elapsed)
    return min(MIN_VISIBLE_DAY_BLOCKS, days_in_month)


async def _get_sheet_id_by_name(service, spreadsheet_id: str, title: str) -> int | None:
    meta = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title))",
        ).execute
    )
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        if props.get("title") == title:
            return int(props["sheetId"])
    return None


async def _batch_get_ranges(
    service,
    spreadsheet_id: str,
    ranges: list[str],
    *,
    value_render_option: str,
) -> dict[str, list[list[Any]]]:
    if not ranges:
        return {}
    response = await _run_sync(
        service.spreadsheets().values().batchGet(
            spreadsheetId=spreadsheet_id,
            ranges=ranges,
            valueRenderOption=value_render_option,
        ).execute
    )
    result: dict[str, list[list[Any]]] = {}
    for item in response.get("valueRanges", []):
        range_name = str(item.get("range") or "")
        values = item.get("values") or []
        result[range_name.split("!", 1)[0].strip("'")] = values
    return result


async def _ensure_grid_size(
    service,
    spreadsheet_id: str,
    sheet_id: int,
    *,
    row_count: int,
    col_count: int,
    frozen_rows: int,
    frozen_cols: int,
    title: str = TITLE,
) -> None:
    await _run_sync(
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "updateSheetProperties": {
                            "properties": {
                                "sheetId": sheet_id,
                                "title": title,
                                "gridProperties": {
                                    "rowCount": row_count,
                                    "columnCount": col_count,
                                    "frozenRowCount": frozen_rows,
                                    "frozenColumnCount": frozen_cols,
                                },
                            },
                            "fields": (
                                "title,"
                                "gridProperties.rowCount,"
                                "gridProperties.columnCount,"
                                "gridProperties.frozenRowCount,"
                                "gridProperties.frozenColumnCount"
                            ),
                        }
                    }
                ]
            },
        ).execute
    )


async def _delete_sheet_if_exists(service, spreadsheet_id: str, title: str) -> None:
    sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, title)
    if sheet_id is None:
        return
    await _run_sync(
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": [{"deleteSheet": {"sheetId": sheet_id}}]},
        ).execute
    )
    logger.info(f"Deleted existing sheet '{title}'")


async def _add_sheet(
    service,
    spreadsheet_id: str,
    template: dict[str, Any],
    *,
    row_count: int,
) -> int:
    result = await _run_sync(
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "addSheet": {
                            "properties": {
                                "title": TITLE,
                                "gridProperties": {
                                    "rowCount": row_count,
                                    "columnCount": MAX_COLS,
                                    "frozenRowCount": int(template.get("frozen_rows") or 0),
                                    "frozenColumnCount": int(template.get("frozen_cols") or 0),
                                },
                            }
                        }
                    }
                ]
            },
        ).execute
    )
    sheet_id = int(result["replies"][0]["addSheet"]["properties"]["sheetId"])
    logger.info(f"Added sheet '{TITLE}'")
    return sheet_id


async def _apply_requests(service, spreadsheet_id: str, requests: list[dict[str, Any]], label: str) -> None:
    if not requests:
        return
    for index, start in enumerate(range(0, len(requests), REQUEST_CHUNK), start=1):
        chunk = requests[start : start + REQUEST_CHUNK]
        await _run_sync(
            service.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"requests": chunk},
            ).execute
        )
        logger.info(f"{label}: requests {start + 1}-{start + len(chunk)} ({index})")


async def _get_conditional_format_count(service, spreadsheet_id: str, sheet_id: int) -> int:
    response = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId),conditionalFormats)",
        ).execute
    )
    for sheet in response.get("sheets", []):
        if sheet.get("properties", {}).get("sheetId") == sheet_id:
            return len(sheet.get("conditionalFormats", []))
    return 0


def _delete_conditional_format_requests(sheet_id: int, rule_count: int) -> list[dict[str, Any]]:
    return [
        {
            "deleteConditionalFormatRule": {
                "sheetId": sheet_id,
                "index": idx,
            }
        }
        for idx in range(rule_count - 1, -1, -1)
    ]


async def _prepare_sheet_for_refresh(service, spreadsheet_id: str, template: dict[str, Any]) -> SheetRefreshContext:
    """Find or create the sheet. Returns (sheet_id, is_new_sheet, conditional_format_count).

    For existing sheets, grid size is NOT ensured here — caller should include
    updateSheetProperties in their batchUpdate to save an API call.
    """
    # Single GET to find sheet and count conditional formats
    meta = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)),conditionalFormats)",
        ).execute
    )
    existing_sheet_id = None
    legacy_sheet_id = None
    cond_count = 0
    existing_row_count = 0
    existing_col_count = 0
    available_titles: set[str] = set()
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        title = props.get("title", "")
        if title:
            available_titles.add(title)
        sid = int(props["sheetId"])
        grid_props = props.get("gridProperties", {})
        row_count = int(grid_props.get("rowCount") or 0)
        col_count = int(grid_props.get("columnCount") or 0)
        if title == TITLE:
            existing_sheet_id = sid
            cond_count = len(sheet.get("conditionalFormats", []))
            existing_row_count = row_count
            existing_col_count = col_count
            break
        elif title == LEGACY_TITLE:
            legacy_sheet_id = sid
            cond_count = len(sheet.get("conditionalFormats", []))
            existing_row_count = row_count
            existing_col_count = col_count

    if existing_sheet_id is not None:
        logger.info(f"Plan/Fact: reused existing sheet (sheetId={existing_sheet_id})")
        return SheetRefreshContext(
            sheet_id=existing_sheet_id,
            is_new_sheet=False,
            conditional_format_count=cond_count,
            available_titles=available_titles,
            row_count=existing_row_count,
            col_count=existing_col_count,
        )

    if legacy_sheet_id is not None:
        logger.info(f"Plan/Fact: found legacy sheet (sheetId={legacy_sheet_id})")
        return SheetRefreshContext(
            sheet_id=legacy_sheet_id,
            is_new_sheet=False,
            conditional_format_count=cond_count,
            available_titles=available_titles,
            row_count=existing_row_count,
            col_count=existing_col_count,
        )

    sheet_id = await _add_sheet(service, spreadsheet_id, template, row_count=MAX_ROWS)
    available_titles.add(TITLE)
    return SheetRefreshContext(
        sheet_id=sheet_id,
        is_new_sheet=True,
        conditional_format_count=0,
        available_titles=available_titles,
        row_count=MAX_ROWS,
        col_count=MAX_COLS,
    )


def _grid_size_request(sheet_id: int, template: dict[str, Any], *, row_count: int) -> dict[str, Any]:
    """Request to ensure grid size and frozen rows/cols."""
    return {
        "updateSheetProperties": {
            "properties": {
                "sheetId": sheet_id,
                "title": TITLE,
                "gridProperties": {
                    "rowCount": row_count,
                    "columnCount": MAX_COLS,
                    "frozenRowCount": int(template.get("frozen_rows") or 0),
                    "frozenColumnCount": int(template.get("frozen_cols") or 0),
                },
            },
            "fields": (
                "title,"
                "gridProperties.rowCount,"
                "gridProperties.columnCount,"
                "gridProperties.frozenRowCount,"
                "gridProperties.frozenColumnCount"
            ),
        }
    }


def _refresh_safe_dimension_requests(requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        request
        for request in requests
        if "mergeCells" not in request
        and "addDimensionGroup" not in request
        and not (
            "updateDimensionProperties" in request
            and request["updateDimensionProperties"].get("properties", {}).get("hiddenByUser") is not None
        )
    ]


def _set_column_width_request(sheet_id: int, col: int, pixels: int) -> dict[str, Any]:
    return {
        "updateDimensionProperties": {
            "range": {
                "sheetId": sheet_id,
                "dimension": "COLUMNS",
                "startIndex": col - 1,
                "endIndex": col,
            },
            "properties": {"pixelSize": pixels},
            "fields": "pixelSize",
        }
    }


def _dimension_requests(
    sheet_id: int,
    template: dict[str, Any],
    days_in_month: int,
    *,
    row_count: int,
) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    for run in template.get("row_height_runs", []):
        if run.get("size") is None:
            continue
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "ROWS",
                        "startIndex": int(run["start"]) - 1,
                        "endIndex": min(int(run["end"]), row_count),
                    },
                    "properties": {"pixelSize": int(round(float(run["size"]) * 1.3333333333))},
                    "fields": "pixelSize",
                }
            }
        )

    for row in (2, 4):
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "ROWS",
                        "startIndex": row - 1,
                        "endIndex": row,
                    },
                    "properties": {"pixelSize": 21},
                    "fields": "pixelSize",
                }
            }
        )
    for run in template.get("col_width_runs", []):
        if run.get("size") is None:
            continue
        pixel_size = int(round(float(run["size"]) * 7.2))
        start_idx = int(run["start"]) - 1
        end_idx = min(int(run["end"]), MAX_COLS)
        # Apply +5% to columns D(4), M(13), R(18)
        if start_idx <= 3 < end_idx or start_idx == 3:
            pass  # will override below
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": start_idx,
                        "endIndex": end_idx,
                    },
                    "properties": {"pixelSize": pixel_size},
                    "fields": "pixelSize",
                }
            }
        )
    # Override specific columns +5% from original, then +10% more for C/D/M
    for col, new_width in [(3, 186), (4, 62), (13, 57), (18, 56)]:
        requests.append(_set_column_width_request(sheet_id, col, new_width))

    for merged in template.get("merged_ranges", []):
        start, end = merged.split(":")
        sr, sc = _parse_a1(start)
        er, ec = _parse_a1(end)
        if sr > row_count or sc > MAX_COLS:
            continue
        requests.append(
            {
                "mergeCells": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": sr - 1,
                        "endRowIndex": min(er, row_count),
                        "startColumnIndex": sc - 1,
                        "endColumnIndex": min(ec, MAX_COLS),
                    },
                    "mergeType": "MERGE_ALL",
                }
            }
        )

    # The prototype has collapsed summary groups near M/R and then one group per
    # visible week. Extra weeks repeat the same pattern after BA.
    hidden_groups: list[tuple[int, int]] = [(6, 12), (14, 17)]
    for week_index in range(WEEK_BLOCK_COUNT):
        start_day = week_index * 7 + 1
        if start_day > days_in_month:
            continue
        end_day = min(start_day + 6, days_in_month)
        end_col = _day_block_start_col(end_day) + 3
        if week_index == WEEK_BLOCK_COUNT - 1:
            end_col = MAX_COLS
        hidden_groups.append((_day_block_start_col(start_day), end_col))

    day_widths = [91, 94, 94, 94, 11]
    for day in range(1, MAX_DAY_BLOCKS + 1):
        start_col = _day_block_start_col(day)
        for offset, width in enumerate(day_widths):
            if start_col + offset <= MAX_COLS:
                requests.append(_set_column_width_request(sheet_id, start_col + offset, width))

    for week_index in range(WEEK_BLOCK_COUNT):
        control_col = _week_control_col(week_index)
        if control_col <= MAX_COLS:
            requests.append(_set_column_width_request(sheet_id, control_col, 50))

    for start_col, end_col in hidden_groups:
        if start_col > MAX_COLS:
            continue
        requests.append(
            {
                "addDimensionGroup": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": start_col - 1,
                        "endIndex": min(end_col, MAX_COLS),
                    }
                }
            }
        )
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": start_col - 1,
                        "endIndex": min(end_col, MAX_COLS),
                    },
                    "properties": {"hiddenByUser": True},
                    "fields": "hiddenByUser",
                }
            }
        )
    return requests


def _style_requests(sheet_id: int, template: dict[str, Any], *, row_count: int) -> list[dict[str, Any]]:
    styles: dict[str, dict[str, Any]] = template.get("styles", {})
    requests: list[dict[str, Any]] = []
    fields = (
        "userEnteredFormat.backgroundColor,"
        "userEnteredFormat.textFormat,"
        "userEnteredFormat.horizontalAlignment,"
        "userEnteredFormat.verticalAlignment,"
        "userEnteredFormat.wrapStrategy,"
        "userEnteredFormat.numberFormat,"
        "userEnteredFormat.textRotation,"
        "userEnteredFormat.borders"
    )
    for run in template.get("style_runs", []):
        row = int(run["row"])
        start_col = int(run["start_col"])
        end_col = int(run["end_col"])
        if row > row_count or start_col > MAX_COLS:
            continue
        style = copy.deepcopy(styles.get(str(run["style_id"])) or {})
        if not style:
            continue
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row - 1,
                        "endRowIndex": row,
                        "startColumnIndex": start_col - 1,
                        "endColumnIndex": min(end_col, MAX_COLS),
                    },
                    "cell": {"userEnteredFormat": style},
                    "fields": fields,
                }
            }
        )
    requests.append(
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": DATA_START_ROW - 1,
                    "endRowIndex": row_count,
                    "startColumnIndex": 0,
                    "endColumnIndex": MAX_COLS,
                },
                "cell": {
                    "userEnteredFormat": {
                        "textFormat": {"fontSize": 10},
                        "verticalAlignment": "MIDDLE",
                    }
                },
                "fields": "userEnteredFormat.textFormat.fontSize,userEnteredFormat.verticalAlignment",
            }
        }
    )
    row_60_runs = [run for run in template.get("style_runs", []) if int(run["row"]) == 60]
    for run in row_60_runs:
        start_col = int(run["start_col"])
        end_col = int(run["end_col"])
        if start_col > MAX_COLS:
            continue
        style = copy.deepcopy(styles.get(str(run["style_id"])) or {})
        if not style:
            continue
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 60,
                        "endRowIndex": row_count,
                        "startColumnIndex": start_col - 1,
                        "endColumnIndex": min(end_col, MAX_COLS),
                    },
                    "cell": {"userEnteredFormat": style},
                    "fields": fields,
                }
            }
        )
    return requests


def _extended_day_format_requests(sheet_id: int, *, row_count: int) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    for week_index in range(2, WEEK_BLOCK_COUNT):
        control_col = _week_control_col(week_index)
        if control_col > MAX_COLS:
            continue
        requests.append(
            {
                "copyPaste": {
                    "source": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "endRowIndex": row_count,
                        "startColumnIndex": _week_control_col(1) - 1,
                        "endColumnIndex": _week_control_col(1),
                    },
                    "destination": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "endRowIndex": row_count,
                        "startColumnIndex": control_col - 1,
                        "endColumnIndex": control_col,
                    },
                    "pasteType": "PASTE_FORMAT",
                }
            }
        )

    for day in range(15, MAX_DAY_BLOCKS + 1):
        source_day = ((day - 1) % 14) + 1
        source_start = _day_block_start_col(source_day)
        target_start = _day_block_start_col(day)
        requests.append(
            {
                "copyPaste": {
                    "source": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "endRowIndex": row_count,
                        "startColumnIndex": source_start - 1,
                        "endColumnIndex": source_start - 1 + DATE_BLOCK_WIDTH,
                    },
                    "destination": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "endRowIndex": row_count,
                        "startColumnIndex": target_start - 1,
                        "endColumnIndex": min(target_start - 1 + DATE_BLOCK_WIDTH, MAX_COLS),
                    },
                    "pasteType": "PASTE_FORMAT",
                }
            }
        )
    from services.sheets.number_formats import column_format_requests
    requests.extend(column_format_requests(TITLE, sheet_id, row_count, MAX_COLS))
    return requests


def _unused_day_cleanup_requests(sheet_id: int, visible_days: int, *, row_count: int) -> list[dict[str, Any]]:
    if visible_days >= MAX_DAY_BLOCKS:
        return []
    return [
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": DATA_START_ROW - 1,  # Only data rows, not header
                    "endRowIndex": row_count,
                    "startColumnIndex": _day_block_start_col(visible_days + 1) - 1,
                    "endColumnIndex": MAX_COLS,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 1, "green": 1, "blue": 1},
                    }
                },
                "fields": "userEnteredFormat.backgroundColor",
            }
        }
    ]


def _hide_helper_cells_request(sheet_id: int) -> dict[str, Any]:
    """Make F2:F3 text white so helper values are invisible."""
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 1,   # row 2
                "endRowIndex": 3,     # row 3 (exclusive = 4th row index)
                "startColumnIndex": 5,  # col F (0-based)
                "endColumnIndex": 6,
            },
            "cell": {
                "userEnteredFormat": {
                    "textFormat": {"foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                }
            },
            "fields": "userEnteredFormat.textFormat.foregroundColor",
        }
    }


async def _read_anchor(
    service,
    spreadsheet_id: str,
    fallback: date,
    available_titles: set[str],
) -> date:
    titles = [title for title in (TITLE, LEGACY_TITLE, PLANNING_TITLE) if title in available_titles]
    ranges = [f"'{title}'!AO2:AP2" if title == PLANNING_TITLE else f"'{title}'!B2:C2" for title in titles]
    try:
        values_by_title = await _batch_get_ranges(
            service,
            spreadsheet_id,
            ranges,
            value_render_option="FORMATTED_VALUE",
        )
    except Exception:
        values_by_title = {}
    for title in titles:
        row = (values_by_title.get(title) or [[]])[0]
        if len(row) >= 2 and str(row[0]).strip() and str(row[1]).strip():
            return _month_anchor_from_values(row[0], row[1], fallback)
    return date(fallback.year, fallback.month, 1)


async def _latest_funnel_date(spreadsheet_id: str) -> date:
    async with get_session() as session:
        result = await session.execute(
            select(func.max(FunnelDaily.report_date)).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date <= msk_today(),
            )
        )
        value = result.scalar_one_or_none()
    return value or msk_today()


def _parse_planning_snapshot_key(entity_key: str) -> tuple[int, str, str, str]:
    raw_key = str(entity_key or "").strip()
    if not raw_key:
        return 0, "", "", ""

    nm_part, _, rest = raw_key.partition("|")
    try:
        nm_id = int(nm_part) if nm_part else 0
    except (TypeError, ValueError):
        nm_id = 0

    if rest.startswith("barcode:"):
        return nm_id, "", rest[len("barcode:"):].strip(), ""

    match = re.match(r"vendor:(.*?)\|size:(.*)$", rest)
    if not match:
        return nm_id, "", "", ""
    return nm_id, str(match.group(1) or "").strip(), "", str(match.group(2) or "").strip()


async def _load_plan_fact_snapshot_variants(
    service,
    spreadsheet_id: str,
    month_start: date,
) -> dict[str, dict[str, Any]]:
    from scripts.build_planning_sheet import load_or_build_planning_snapshot

    try:
        _, variant_snapshot = await load_or_build_planning_snapshot(service, spreadsheet_id, month_start)
        return variant_snapshot or {}
    except Exception as exc:
        logger.warning(f"Plan/Fact: planning snapshot unavailable for {month_start}: {exc}")
        return {}


def _parse_article_state_rows(rows: list[list[Any]]) -> tuple[dict[int, ArticleState], dict[tuple[str, str, str], ArticleState]]:
    by_nm: dict[int, ArticleState] = {}
    by_variant: dict[tuple[str, str, str], ArticleState] = {}
    for row in rows:
        try:
            nm_id = int(row[6]) if len(row) > 6 and str(row[6]).strip() else 0
        except (TypeError, ValueError):
            nm_id = 0
        if nm_id <= 0:
            continue
        active = _bool_value(row[14]) if len(row) > 14 else True
        groups = [str(row[idx]).strip() for idx in (3, 4, 5) if len(row) > idx and str(row[idx]).strip()]
        primary_group = groups[0] if groups else ""
        item = ArticleState(
            nm_id=nm_id,
            vendor_code=str(row[11]).strip() if len(row) > 11 else "",
            barcode=str(row[0]).strip() if len(row) > 0 else "",
            size=str(row[12]).strip() if len(row) > 12 else "",
            brand=str(row[1]).strip() if len(row) > 1 else "",
            category=primary_group,
            cluster=primary_group,
            active=active,
        )
        if active:
            by_nm.setdefault(nm_id, item)
            by_variant[(item.vendor_code, item.size, item.barcode)] = item
            by_variant[(item.vendor_code, item.size, "")] = item
            by_variant[(item.vendor_code, "", item.barcode)] = item
            by_variant[(item.vendor_code, "", "")] = item
    return by_nm, by_variant


async def _read_plan_fact_sources(
    service,
    spreadsheet_id: str,
    available_titles: set[str],
) -> tuple[dict[int, ArticleState], dict[tuple[str, str, str], ArticleState], list[list[Any]]]:
    ranges: list[str] = []
    if MY_PRODUCTS_TITLE in available_titles:
        ranges.append(f"'{MY_PRODUCTS_TITLE}'!B4:P")
    if PLANNING_TITLE in available_titles:
        ranges.append(f"'{PLANNING_TITLE}'!B7:AO")

    try:
        values_by_title = await _batch_get_ranges(
            service,
            spreadsheet_id,
            ranges,
            value_render_option="UNFORMATTED_VALUE",
        )
    except Exception as exc:
        logger.warning(f"Cannot batch-read Plan/Fact sources: {exc}")
        values_by_title = {}

    article_rows = values_by_title.get(MY_PRODUCTS_TITLE)
    planning_rows = values_by_title.get(PLANNING_TITLE)

    if article_rows is None and MY_PRODUCTS_TITLE in available_titles:
        logger.warning(f"Cannot read '{MY_PRODUCTS_TITLE}', using planning rows only")
    if planning_rows is None and PLANNING_TITLE in available_titles:
        logger.warning(f"Cannot read '{PLANNING_TITLE}', plan will be projected from facts")

    by_nm, by_variant = _parse_article_state_rows(article_rows or [])
    return by_nm, by_variant, planning_rows or []


async def _load_fact_metrics(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> dict[int, dict[str, Any]]:
    if date_to < date_from:
        return {}
    metrics: dict[int, dict[str, Any]] = defaultdict(
        lambda: {
            "daily_qty": defaultdict(int),
            "daily_sum": defaultdict(float),
            "vendor_code": "",
            "subject": "",
        }
    )
    async with get_session() as session:
        result = await session.execute(
            select(FunnelDaily).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date >= date_from,
                FunnelDaily.report_date <= date_to,
            )
        )
        rows = list(result.scalars().all())
    for row in rows:
        nm_id = int(row.nm_id or 0)
        if nm_id <= 0:
            continue
        day = int(row.report_date.day)
        metrics[nm_id]["daily_qty"][day] += int(row.order_count or 0)
        metrics[nm_id]["daily_sum"][day] += float(row.order_sum or 0.0)
        if not metrics[nm_id]["vendor_code"] and row.vendor_code:
            metrics[nm_id]["vendor_code"] = row.vendor_code
        if not metrics[nm_id]["subject"] and row.subject:
            metrics[nm_id]["subject"] = row.subject
    return metrics


def _fallback_plan_from_fact(metrics: dict[str, Any], days_in_month: int, elapsed_days: int) -> tuple[list[int], float]:
    daily_qty = metrics.get("daily_qty") or {}
    daily_sum = metrics.get("daily_sum") or {}
    actual_qty = sum(int(value or 0) for value in daily_qty.values())
    actual_sum = sum(float(value or 0.0) for value in daily_sum.values())
    avg_check = actual_sum / actual_qty if actual_qty else 0.0
    projected_qty = math.ceil(actual_qty / max(elapsed_days, 1) * days_in_month) if actual_qty else 0
    base = projected_qty // days_in_month if days_in_month else 0
    rem = projected_qty % days_in_month if days_in_month else 0
    return [base + (1 if idx < rem else 0) for idx in range(days_in_month)] + [0] * (31 - days_in_month), avg_check


async def _build_rows(
    service,
    spreadsheet_id: str,
    anchor: date,
    date_to: date,
    days_in_month: int,
    available_titles: set[str],
) -> list[PlanFactRow]:
    article_by_nm, article_by_variant, planning_rows = await _read_plan_fact_sources(
        service,
        spreadsheet_id,
        available_titles,
    )
    planning_snapshot_by_variant, facts_by_nm = await asyncio.gather(
        _load_plan_fact_snapshot_variants(service, spreadsheet_id, anchor),
        _load_fact_metrics(spreadsheet_id, anchor, date_to),
    )

    rows_by_key: dict[tuple[int, str], PlanFactRow] = {}
    active_nm_ids = set(article_by_nm)

    def get_row(nm_id: int, vendor_code: str, category: str = "") -> PlanFactRow:
        key = (nm_id, vendor_code)
        if key not in rows_by_key:
            rows_by_key[key] = PlanFactRow(nm_id=nm_id, vendor_code=vendor_code, category=category)
        elif category and not rows_by_key[key].category:
            rows_by_key[key].category = category
        return rows_by_key[key]

    if planning_snapshot_by_variant:
        for entity_key, variant_values in planning_snapshot_by_variant.items():
            snap_nm_id, snap_vendor_code, snap_barcode, snap_size = _parse_planning_snapshot_key(entity_key)
            normalized_size = "" if snap_size == "-" else snap_size
            article = (
                article_by_variant.get((snap_vendor_code, normalized_size, snap_barcode))
                or article_by_variant.get((snap_vendor_code, normalized_size, ""))
                or article_by_variant.get((snap_vendor_code, "", snap_barcode))
                or article_by_variant.get((snap_vendor_code, "", ""))
                or article_by_nm.get(snap_nm_id)
            )
            if article and not article.active:
                continue
            nm_id = article.nm_id if article else snap_nm_id
            vendor_code = article.vendor_code if article and article.vendor_code else snap_vendor_code
            if nm_id <= 0 or not vendor_code:
                continue
            category = article.category or article.cluster if article else ""
            monthly_plan_qty = _int_value(variant_values.get("month_plan_qty"))
            daily_values = [_int_value(variant_values.get(f"day_{idx:02d}")) for idx in range(1, 32)]
            if not any(daily_values) and monthly_plan_qty > 0:
                base = monthly_plan_qty // days_in_month
                rem = monthly_plan_qty % days_in_month
                daily_values = [base + (1 if idx < rem else 0) for idx in range(days_in_month)] + [0] * (31 - days_in_month)
            avg_check = _number(variant_values.get("avg_check"))
            target = get_row(nm_id, vendor_code, category)
            target.plan_daily_qty = [left + right for left, right in zip(target.plan_daily_qty, daily_values)]
            qty_weight = sum(daily_values)
            target.plan_avg_check_weight += avg_check * qty_weight
            target.plan_avg_check_qty += qty_weight
    else:
        for source in planning_rows:
            vendor_code = str(source[1]).strip() if len(source) > 1 else ""
            size = ""
            barcode = str(source[2]).strip() if len(source) > 2 else ""
            if not vendor_code:
                continue
            article = (
                article_by_variant.get((vendor_code, size, barcode))
                or article_by_variant.get((vendor_code, size, ""))
                or article_by_variant.get((vendor_code, "", barcode))
                or article_by_variant.get((vendor_code, "", ""))
            )
            if article and not article.active:
                continue
            nm_id = article.nm_id if article else 0
            if nm_id <= 0:
                continue
            category = str(source[4]).strip() if len(source) > 4 else ""
            if not category and article:
                category = article.category or article.cluster
            monthly_plan_qty = _int_value(source[7]) if len(source) > 7 else 0
            daily_values = [_int_value(source[8 + idx]) if len(source) > 8 + idx else 0 for idx in range(31)]
            if not any(daily_values) and monthly_plan_qty > 0:
                base = monthly_plan_qty // days_in_month
                rem = monthly_plan_qty % days_in_month
                daily_values = [base + (1 if idx < rem else 0) for idx in range(days_in_month)] + [0] * (31 - days_in_month)
            avg_check = _number(source[39]) if len(source) > 39 else 0.0
            target = get_row(nm_id, vendor_code, category)
            target.plan_daily_qty = [left + right for left, right in zip(target.plan_daily_qty, daily_values)]
            qty_weight = sum(daily_values)
            target.plan_avg_check_weight += avg_check * qty_weight
            target.plan_avg_check_qty += qty_weight

    elapsed_days = max(1, min(date_to.day, days_in_month)) if date_to >= anchor else 1
    for nm_id, metrics in facts_by_nm.items():
        if active_nm_ids and nm_id not in active_nm_ids:
            continue
        article = article_by_nm.get(nm_id)
        vendor_code = article.vendor_code if article else str(metrics.get("vendor_code") or "")
        if not vendor_code:
            continue
        category = article.category or article.cluster if article else str(metrics.get("subject") or "")
        target = get_row(nm_id, vendor_code, category)
        for day, value in (metrics.get("daily_qty") or {}).items():
            target.fact_daily_qty[int(day)] += int(value or 0)
        for day, value in (metrics.get("daily_sum") or {}).items():
            target.fact_daily_sum[int(day)] += float(value or 0.0)

    for nm_id, article in article_by_nm.items():
        if (nm_id, article.vendor_code) not in rows_by_key and nm_id in facts_by_nm:
            target = get_row(nm_id, article.vendor_code, article.category or article.cluster)
            daily_plan, avg_check = _fallback_plan_from_fact(facts_by_nm[nm_id], days_in_month, elapsed_days)
            target.plan_daily_qty = daily_plan
            target.plan_avg_check_weight = avg_check * sum(daily_plan)
            target.plan_avg_check_qty = sum(daily_plan)
            for day, value in (facts_by_nm[nm_id].get("daily_qty") or {}).items():
                target.fact_daily_qty[int(day)] += int(value or 0)
            for day, value in (facts_by_nm[nm_id].get("daily_sum") or {}).items():
                target.fact_daily_sum[int(day)] += float(value or 0.0)

    for nm_id, article in article_by_nm.items():
        if not article.vendor_code:
            continue
        get_row(nm_id, article.vendor_code, article.category or article.cluster)

    for item in rows_by_key.values():
        if item.plan_avg_check:
            continue
        fact_avg = item.fact_avg_check
        if fact_avg and item.plan_qty:
            item.plan_avg_check_weight = fact_avg * item.plan_qty
            item.plan_avg_check_qty = item.plan_qty

    rows = list(rows_by_key.values())
    return _sort_plan_fact_rows(rows, elapsed_days=elapsed_days)


def _blank_values(template: dict[str, Any], *, row_count: int) -> list[list[Any]]:
    source = template.get("values") or []
    values = [["" for _ in range(MAX_COLS)] for _ in range(row_count)]
    for row_idx in range(min(5, len(source), row_count)):
        for col_idx, value in enumerate(source[row_idx][:MAX_COLS]):
            values[row_idx][col_idx] = value
    return values


def _build_values(
    template: dict[str, Any],
    rows: list[PlanFactRow],
    anchor: date,
    date_to: date,
    days_in_month: int,
    *,
    row_count: int | None = None,
) -> list[list[Any]]:
    """Build the values grid with formulas for summary columns."""
    row_count = max(5, int(row_count or _target_row_count(len(rows))))
    values = _blank_values(template, row_count=row_count)

    actual_elapsed_days = max(0, min(date_to.day, days_in_month)) if date_to >= anchor else 0
    if date_to > date(anchor.year, anchor.month, days_in_month):
        actual_elapsed_days = days_in_month

    values[1][1] = anchor.year
    values[1][2] = RU_MONTHS[anchor.month]

    visible_days = _visible_day_count(anchor, date_to, days_in_month)

    # Clear prototype day blocks. We rebuild them from the selected month, one
    # day per block, so partial/current months can grow week by week.
    for row_idx in range(0, 5):
        for col_idx in range(DATE_BLOCK_START_COL - 2, MAX_COLS):
            values[row_idx][col_idx] = ""

    for week_index in range(WEEK_BLOCK_COUNT):
        start_day = week_index * 7 + 1
        if start_day > days_in_month:
            continue
        control_col = _week_control_col(week_index)
        if 1 <= control_col <= MAX_COLS:
            values[0][control_col - 1] = week_index + 1
            values[1][control_col - 1] = "неделя"

    # Helper cells for formulas (AFTER week headers to avoid overwrite):
    # R2 = elapsed_days, R3 = days_in_month
    # Week 0 control col is R (col 18), so we use row 3 and 4 instead (hidden area)
    # Actually, put them in cells that won't conflict: use column R rows that are below headers
    # R2 is week 0 control col — use a different cell. Put in column E rows 2-3 (hidden in group 6-12)
    # Safest: use cells in the hidden group area. Column F (6) row 2 and 3.
    values[1][5] = actual_elapsed_days   # F2 (hidden in group)
    values[2][5] = days_in_month         # F3 (hidden in group)

    for day in range(1, days_in_month + 1):
        start_col = _day_block_start_col(day)
        current_date = date(anchor.year, anchor.month, day)
        values[2][start_col - 1] = _date_value(current_date)
        values[3][start_col - 1] = "План, шт"
        values[3][start_col] = "Факт, шт"
        values[3][start_col + 1] = "План, руб"
        values[3][start_col + 2] = "Факт, руб"

    # Pre-compute formula components (same for all rows, only row_num changes)
    first_day_col = _col_letter(DATE_BLOCK_START_COL)  # S
    last_day_col = _col_letter(DATE_BLOCK_START_COL + MAX_DAY_BLOCKS * DATE_BLOCK_WIDTH - 1)
    elapsed_ref = "$F$2"
    dim_ref = "$F$3"

    for row_index, item in enumerate(rows[: _data_capacity(row_count)], start=DATA_START_ROW):
        plan_avg = item.plan_avg_check

        values[row_index - 1][0] = wb_image_formula(item.nm_id, image_size="c246x328", height=31, width=23)
        values[row_index - 1][1] = item.nm_id
        values[row_index - 1][2] = item.vendor_code
        values[row_index - 1][3] = round(plan_avg, 2) if plan_avg else ""
        values[row_index - 1][4] = round(item.fact_avg_check, 2) if item.fact_avg_check else ""

        # Columns F-Q (indices 5-16): formulas referencing daily data
        rng = f"{first_day_col}{row_index}:{last_day_col}{row_index}"
        col_ref = f"СТОЛБЕЦ({first_day_col}{row_index})"

        plan_qty_f = f'СУММПРОИЗВ((ОСТАТ(СТОЛБЕЦ({rng})-{col_ref};5)=0)*{rng})'
        fact_qty_f = f'СУММПРОИЗВ((ОСТАТ(СТОЛБЕЦ({rng})-{col_ref};5)=1)*{rng})'
        plan_sum_f = f'СУММПРОИЗВ((ОСТАТ(СТОЛБЕЦ({rng})-{col_ref};5)=2)*{rng})'
        fact_sum_f = f'СУММПРОИЗВ((ОСТАТ(СТОЛБЕЦ({rng})-{col_ref};5)=3)*{rng})'
        expected_qty_f = (
            f'СУММПРОИЗВ((ОСТАТ(СТОЛБЕЦ({rng})-{col_ref};5)=0)'
            f'*(СТОЛБЕЦ({rng})<{col_ref}+{elapsed_ref}*5)*{rng})'
        )
        expected_sum_f = (
            f'СУММПРОИЗВ((ОСТАТ(СТОЛБЕЦ({rng})-{col_ref};5)=2)'
            f'*(СТОЛБЕЦ({rng})<{col_ref}+{elapsed_ref}*5)*{rng})'
        )
        projected_qty_f = f'ЕСЛИ({elapsed_ref}>0;ОКРУГЛВВЕРХ(({fact_qty_f})/{elapsed_ref}*{dim_ref};0);0)'
        projected_sum_f = f'ЕСЛИ({elapsed_ref}>0;({fact_sum_f})/{elapsed_ref}*{dim_ref};0)'

        values[row_index - 1][5] = f'=ТЕКСТ({fact_qty_f};"# ##0")&"/"&ТЕКСТ({plan_qty_f};"# ##0")'
        values[row_index - 1][6] = f'=ЕСЛИ({plan_qty_f}=0;0;({fact_qty_f})/({plan_qty_f}))'
        values[row_index - 1][7] = f'=ТЕКСТ({fact_sum_f};"# ##0")&" / "&ТЕКСТ({plan_sum_f};"# ##0")'
        values[row_index - 1][8] = f'=ЕСЛИ({plan_sum_f}=0;0;({fact_sum_f})/({plan_sum_f}))'
        values[row_index - 1][9] = f'=ТЕКСТ({fact_qty_f};"# ##0")&"/"&ТЕКСТ({expected_qty_f};"# ##0")'
        values[row_index - 1][10] = f'=ЕСЛИ({expected_qty_f}=0;0;({fact_qty_f})/({expected_qty_f}))'
        values[row_index - 1][11] = f'=ТЕКСТ({fact_sum_f};"# ##0")&" / "&ТЕКСТ({expected_sum_f};"# ##0")'
        values[row_index - 1][12] = f'=ЕСЛИ({expected_sum_f}=0;0;({fact_sum_f})/({expected_sum_f}))'
        values[row_index - 1][13] = f'=ТЕКСТ({projected_qty_f};"# ##0")&"/"&ТЕКСТ({plan_qty_f};"# ##0")'
        values[row_index - 1][14] = f'=ЕСЛИ({plan_qty_f}=0;0;({projected_qty_f})/({plan_qty_f}))'
        values[row_index - 1][15] = f'=ТЕКСТ({projected_sum_f};"# ##0")&" / "&ТЕКСТ({plan_sum_f};"# ##0")'
        values[row_index - 1][16] = f'=ЕСЛИ({plan_sum_f}=0;0;({projected_sum_f})/({plan_sum_f}))'

        # Keep the full monthly plan in the row, even when the current month
        # has only partial facts so summary blocks F:H and N:Q stay month-based.
        for day in range(1, days_in_month + 1):
            start_col = _day_block_start_col(day)
            plan_day_qty = int(item.plan_daily_qty[day - 1] if day - 1 < len(item.plan_daily_qty) else 0)
            plan_day_sum = round(plan_day_qty * plan_avg, 2) if plan_day_qty and plan_avg else ""
            values[row_index - 1][start_col - 1] = plan_day_qty or ""
            values[row_index - 1][start_col + 1] = plan_day_sum
            if day <= visible_days:
                fact_day_qty = int(item.fact_daily_qty.get(day, 0))
                fact_day_sum = round(float(item.fact_daily_sum.get(day, 0.0)), 2) if item.fact_daily_sum.get(day) else ""
                values[row_index - 1][start_col] = fact_day_qty or ""
                values[row_index - 1][start_col + 2] = fact_day_sum

    # Row 5 totals — SUM formulas referencing data rows (cover all 31 day blocks)
    last_data_row = DATA_START_ROW + len(rows) - 1
    for day in range(1, MAX_DAY_BLOCKS + 1):
        start_col = _day_block_start_col(day)
        for offset in range(4):
            col_letter = _col_letter(start_col + offset)
            values[4][start_col - 1 + offset] = f"=СУММ({col_letter}{DATA_START_ROW}:{col_letter}{last_data_row})"

    return values


async def _write_values(
    service,
    spreadsheet_id: str,
    values: list[list[Any]],
    data_row_count: int,
    *,
    row_count: int,
) -> None:
    """Full-sheet write used only when the sheet is first created."""
    last_col = _col_letter(MAX_COLS)
    write_end = max(5, min(DATA_START_ROW + data_row_count - 1, row_count))
    await _run_sync(
        service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!A1:{last_col}{write_end}",
            valueInputOption="USER_ENTERED",
            body={"values": values[:write_end]},
        ).execute
    )
    stale_start_row = max(DATA_START_ROW, write_end + 1)
    if stale_start_row <= row_count:
        await _run_sync(
            service.spreadsheets().values().clear(
                spreadsheetId=spreadsheet_id,
                range=f"'{TITLE}'!A{stale_start_row}:{last_col}{row_count}",
                body={},
            ).execute
        )


async def _write_refresh_values(
    service,
    spreadsheet_id: str,
    values: list[list[Any]],
    data_row_count: int,
    *,
    row_count: int,
) -> None:
    """Refresh header/data values in one request, preserving formatting."""
    last_col = _col_letter(MAX_COLS)
    last_row = max(DATA_START_ROW - 1, min(DATA_START_ROW + data_row_count - 1, row_count))
    data = [
        {
            "range": f"'{TITLE}'!A1:{last_col}5",
            "values": values[:5],
        }
    ]
    row_values = values[DATA_START_ROW - 1:last_row]
    if row_values:
        data.append(
            {
                "range": f"'{TITLE}'!A{DATA_START_ROW}:{last_col}{last_row}",
                "values": row_values,
            }
        )
    stale_start_row = max(DATA_START_ROW, last_row + 1)
    if stale_start_row <= row_count:
        empty_rows = [[""] * MAX_COLS for _ in range(row_count - stale_start_row + 1)]
        data.append(
            {
                "range": f"'{TITLE}'!A{stale_start_row}:{last_col}{row_count}",
                "values": empty_rows,
            }
        )
    await _run_sync(
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "valueInputOption": "USER_ENTERED",
                "data": data,
            },
        ).execute
    )

def _control_requests(sheet_id: int, anchor: date) -> list[dict[str, Any]]:
    years = [str(year) for year in range(anchor.year - 2, anchor.year + 5)]
    year_validation = {
        "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": value} for value in years]},
        "strict": True,
        "showCustomUi": True,
    }
    month_validation = {
        "condition": {
            "type": "ONE_OF_LIST",
            "values": [{"userEnteredValue": value} for value in RU_MONTHS[1:]],
        },
        "strict": True,
        "showCustomUi": True,
    }
    return [
        {
            "setDataValidation": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 1,
                    "endRowIndex": 3,
                    "startColumnIndex": 1,
                    "endColumnIndex": 2,
                },
                "rule": year_validation,
            }
        },
        {
            "setDataValidation": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 1,
                    "endRowIndex": 3,
                    "startColumnIndex": 2,
                    "endColumnIndex": 3,
                },
                "rule": month_validation,
            }
        },
    ]


def _conditional_format_requests(sheet_id: int, active_rows: int, visible_days: int) -> list[dict[str, Any]]:
    green = {"red": 217 / 255, "green": 234 / 255, "blue": 211 / 255}  # #D9EAD3
    yellow = {"red": 255 / 255, "green": 242 / 255, "blue": 204 / 255} # #FFF2CC
    red = {"red": 244 / 255, "green": 204 / 255, "blue": 204 / 255}    # #F4CCCC
    requests: list[dict[str, Any]] = []
    end_row = max(active_rows, DATA_START_ROW)

    def add_rule(fact_col: int, plan_col: int, formula: str, color: dict[str, float]) -> None:
        requests.append(
            {
                "addConditionalFormatRule": {
                    "rule": {
                        "ranges": [
                            {
                                "sheetId": sheet_id,
                                "startRowIndex": DATA_START_ROW - 1,
                                "endRowIndex": end_row,
                                "startColumnIndex": fact_col - 1,
                                "endColumnIndex": fact_col,
                            }
                        ],
                        "booleanRule": {
                            "condition": {
                                "type": "CUSTOM_FORMULA",
                                "values": [{"userEnteredValue": formula}],
                            },
                            "format": {"backgroundColor": color},
                        },
                    },
                    "index": 0,
                }
            }
        )

    for day in range(1, visible_days + 1):
        plan_col = _day_block_start_col(day)
        fact_col = plan_col + 1
        plan_letter = _col_letter(plan_col)
        fact_letter = _col_letter(fact_col)
        add_rule(fact_col, plan_col, f'=И(${plan_letter}6>0;{fact_letter}6>=${plan_letter}6)', green)
        add_rule(
            fact_col,
            plan_col,
            f'=И(${plan_letter}6>0;{fact_letter}6>=${plan_letter}6*0,65;{fact_letter}6<${plan_letter}6)',
            yellow,
        )
        add_rule(fact_col, plan_col, f'=И(${plan_letter}6>0;{fact_letter}6<${plan_letter}6*0,65)', red)
    return requests


async def main(
    template_json: str = DEFAULT_TEMPLATE_JSON,
    spreadsheet_id: str = DEFAULT_SPREADSHEET_ID,
    structural_refresh: bool = False,
) -> None:
    if not spreadsheet_id:
        raise SystemExit("spreadsheet id is required")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")

    template = _load_template(template_json)
    service = get_sheets_service()
    refresh_context = await _prepare_sheet_for_refresh(service, spreadsheet_id, template)
    latest_date = await _latest_funnel_date(spreadsheet_id)
    anchor = await _read_anchor(service, spreadsheet_id, latest_date, refresh_context.available_titles)
    month_start, month_end, days_in_month = _month_bounds(anchor)
    fact_date_to = min(latest_date, month_end, msk_yesterday())
    if month_end < msk_today():
        fact_date_to = min(latest_date, month_end)
    visible_days = _visible_day_count(month_start, fact_date_to, days_in_month)
    rows = await _build_rows(
        service,
        spreadsheet_id,
        month_start,
        fact_date_to,
        days_in_month,
        refresh_context.available_titles,
    )
    target_row_count = _target_row_count(len(rows))
    needs_grid_resize = (
        refresh_context.is_new_sheet
        or structural_refresh
        or refresh_context.row_count < target_row_count
        or refresh_context.col_count < MAX_COLS
    )
    if needs_grid_resize:
        await _ensure_grid_size(
            service,
            spreadsheet_id,
            refresh_context.sheet_id,
            row_count=target_row_count,
            col_count=MAX_COLS,
            frozen_rows=int(template.get("frozen_rows") or 0),
            frozen_cols=int(template.get("frozen_cols") or 0),
            title=TITLE,
        )
    build_row_count = target_row_count if refresh_context.is_new_sheet else max(5, DATA_START_ROW + len(rows) - 1)
    values = _build_values(
        template,
        rows,
        month_start,
        fact_date_to,
        days_in_month,
        row_count=build_row_count,
    )

    logger.info(
        f"Plan/Fact: rows={len(rows)}, month={month_start.year}-{month_start.month:02d}, "
        f"fact_period={month_start}..{fact_date_to}, visible_days={visible_days}"
    )
    if refresh_context.is_new_sheet:
        # Full setup: dimensions, styles, formats, groups
        dimension_reqs = _dimension_requests(
            refresh_context.sheet_id,
            template,
            days_in_month,
            row_count=target_row_count,
        )
        dimension_reqs += _unused_day_cleanup_requests(
            refresh_context.sheet_id,
            visible_days,
            row_count=target_row_count,
        )
        dimension_reqs.append(_hide_helper_cells_request(refresh_context.sheet_id))
        dimension_reqs += _conditional_format_requests(refresh_context.sheet_id, DATA_START_ROW + len(rows), visible_days)
        dimension_reqs += _control_requests(refresh_context.sheet_id, month_start)
        await _apply_requests(service, spreadsheet_id, dimension_reqs, "Plan/Fact init requests")
        await _write_values(service, spreadsheet_id, values, len(rows), row_count=target_row_count)
        await _apply_requests(
            service,
            spreadsheet_id,
            _style_requests(refresh_context.sheet_id, template, row_count=target_row_count),
            "Plan/Fact styles",
        )
        await _apply_requests(
            service,
            spreadsheet_id,
            _extended_day_format_requests(refresh_context.sheet_id, row_count=target_row_count),
            "Plan/Fact extended day formats",
        )
        await apply_prototype_tab_layout(service, spreadsheet_id)
    else:
        # Existing client sheets are template-owned: refresh only cell values.
        # Keep formatting/merges/groups/validation intact, but do refresh
        # service cells in the header because summary formulas depend on them.
        await _write_refresh_values(service, spreadsheet_id, values, len(rows), row_count=target_row_count)
        if target_row_count > MAX_ROWS:
            expanded_reqs = _refresh_safe_dimension_requests(
                _dimension_requests(
                    refresh_context.sheet_id,
                    template,
                    days_in_month,
                    row_count=target_row_count,
                )
            )
            expanded_reqs += _delete_conditional_format_requests(
                refresh_context.sheet_id,
                refresh_context.conditional_format_count,
            )
            expanded_reqs += _unused_day_cleanup_requests(
                refresh_context.sheet_id,
                visible_days,
                row_count=target_row_count,
            )
            expanded_reqs += _conditional_format_requests(
                refresh_context.sheet_id,
                DATA_START_ROW + len(rows),
                visible_days,
            )
            await _apply_requests(service, spreadsheet_id, expanded_reqs, "Plan/Fact expanded requests")
            await _apply_requests(
                service,
                spreadsheet_id,
                _style_requests(refresh_context.sheet_id, template, row_count=target_row_count),
                "Plan/Fact expanded styles",
            )
            await _apply_requests(
                service,
                spreadsheet_id,
                _extended_day_format_requests(refresh_context.sheet_id, row_count=target_row_count),
                "Plan/Fact expanded day formats",
            )

    logger.success(f"'{TITLE}' ready: https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build 'План/Факт' sheet from the planning sheet and DB facts.")
    parser.add_argument("--template-json", default=DEFAULT_TEMPLATE_JSON)
    parser.add_argument("--spreadsheet-id", default=DEFAULT_SPREADSHEET_ID)
    parser.add_argument("--structural-refresh", action="store_true")
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    asyncio.run(
        main(
            template_json=args.template_json,
            spreadsheet_id=args.spreadsheet_id,
            structural_refresh=args.structural_refresh,
        )
    )
