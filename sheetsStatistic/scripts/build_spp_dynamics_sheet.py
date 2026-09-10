from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.sheets.auth import get_sheets_service
from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.storage.funnel_db import FunnelDbService
from utils.date_utils import msk_today, msk_yesterday

from scripts.build_drr_dynamics_sheet import (
    STATIC_LEFT_WIDTH,
    DATE_START_COL,
    _add_sheet,
    _apply_requests,
    _article_display,
    _average_from_values,
    _average_sort_key,
    _build_color_scale_requests,
    _build_date_header_style_requests,
    _build_dimension_requests,
    _build_number_format_requests,
    _build_style_requests,
    _col_letter,
    _clear_conditional_format_rules,
    _ensure_grid_size,
    _get_sheet_id_by_name,
    _load_articles,
    _load_template,
    _read_start_date,
    _read_existing_date_count,
    _read_existing_vendor_codes,
    _run_sync,
    _write_articles,
    _cell_a1,
    _article_row_pixel_size,
)


DEFAULT_TEMPLATE_JSON = str(Path(__file__).resolve().parents[1] / "templates" / "spp_dynamics_template.json.gz")
TITLE = "Динамика СПП"
FORMULA_ROW_CHUNK = 60


def _build_header_formulas(
    max_col: int,
    article_count: int,
    *,
    start_date: date | None = None,
) -> list[dict[str, Any]]:
    """Build runtime header rows.

    By default H1 is wired to ``=Дата!B2`` so the timeline always starts from
    the spreadsheet's base date. When ``start_date`` is provided (e.g. when
    the user picks a later month on the Дата sheet), the header is written
    as explicit dd.mm.yyyy values from ``start_date`` to ``start_date + days``.
    """
    if max_col < DATE_START_COL:
        return []

    date_row: list[Any] = []
    weekday_row: list[str] = []
    avg_row: list[str] = []
    data_end_row = 3 + article_count

    for col in range(DATE_START_COL, max_col + 1):
        current = _cell_a1(1, col)
        previous = _cell_a1(1, col - 1)
        if start_date is not None:
            offset = col - DATE_START_COL
            day = start_date + timedelta(days=offset)
            date_row.append(day.strftime("%d.%m.%Y"))
        else:
            date_row.append("=Дата!B2" if col == DATE_START_COL else f"={previous}+1")
        weekday_row.append(f'=ТЕКСТ({current};"dddd")')
        if article_count > 0:
            avg_row.append(
                f'=ЕСЛИ(СЧЁТ({_cell_a1(4, col)}:{_cell_a1(data_end_row, col)})>0;'
                f'СРЗНАЧ({_cell_a1(4, col)}:{_cell_a1(data_end_row, col)});"-")'
            )
        else:
            avg_row.append("-")

    last_col = _col_letter(max_col)
    return [
        {"range": f"'{TITLE}'!H1:{last_col}1", "values": [date_row]},
        {"range": f"'{TITLE}'!H2:{last_col}2", "values": [weekday_row]},
        {"range": f"'{TITLE}'!H3:{last_col}3", "values": [avg_row]},
    ]


async def _write_runtime_headers(
    service,
    spreadsheet_id: str,
    max_col: int,
    article_count: int,
    *,
    start_date: date | None = None,
) -> None:
    data = _build_header_formulas(max_col, article_count, start_date=start_date)
    if not data:
        logger.info("Runtime headers skipped: no date columns")
        return
    await _run_sync(
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"valueInputOption": "USER_ENTERED", "data": data},
        ).execute
    )
    logger.info("Runtime headers written")


async def _write_static_header(service, spreadsheet_id: str, title: str, template: dict[str, Any]) -> None:
    values = template.get("values", [])
    data = [
        {"range": f"'{title}'!A1", "values": [[values[0][0]]]},
        {"range": f"'{title}'!B1", "values": [["Динамика СПП по дням у каждого артикула"]]},
        {"range": f"'{title}'!C1", "values": [[values[0][2]]]},
        {"range": f"'{title}'!D1", "values": [[values[0][3]]]},
        {"range": f"'{title}'!E1", "values": [[values[0][4]]]},
        {"range": f"'{title}'!F1", "values": [[values[0][5]]]},
        {"range": f"'{title}'!G1", "values": [[values[0][6]]]},
        {"range": f"'{title}'!F3", "values": [["динамика изменения СПП"]]},
    ]
    await _run_sync(
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"valueInputOption": "RAW", "data": data},
        ).execute
    )
    logger.info("Static header written")


def _build_static_header_data(title: str, template: dict[str, Any]) -> list[dict[str, Any]]:
    values = template.get("values", [])
    return [
        {"range": f"'{title}'!A1", "values": [[values[0][0]]]},
        {"range": f"'{title}'!B1", "values": [["Динамика СПП по дням у каждого артикула"]]},
        {"range": f"'{title}'!C1", "values": [[values[0][2]]]},
        {"range": f"'{title}'!D1", "values": [[values[0][3]]]},
        {"range": f"'{title}'!E1", "values": [[values[0][4]]]},
        {"range": f"'{title}'!F1", "values": [[values[0][5]]]},
        {"range": f"'{title}'!G1", "values": [[values[0][6]]]},
        {"range": f"'{title}'!F3", "values": [["динамика изменения СПП"]]},
    ]


async def _apply_value_updates(
    service,
    spreadsheet_id: str,
    data: list[dict[str, Any]],
    *,
    value_input_option: str,
    label: str,
) -> None:
    if not data:
        logger.info(f"{label}: nothing to write")
        return
    await _run_sync(
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"valueInputOption": value_input_option, "data": data},
        ).execute
    )
    logger.info(f"{label}: wrote {len(data)} range(s)")


async def _load_daily_spp_matrix(
    spreadsheet_id: str,
    articles: list[dict[str, Any]],
    date_from: date,
    date_to: date,
) -> list[list[Any]]:
    nm_ids = {int(article.get("nmId") or 0) for article in articles if int(article.get("nmId") or 0) > 0}
    if not nm_ids:
        logger.info("Daily SPP matrix: no nmIds to calculate")
        return []

    funnel_rows = await FunnelDbService().get_rows(spreadsheet_id, date_from, date_to)
    logger.info(f"Daily SPP source rows: funnel={len(funnel_rows)}, nm_ids={len(nm_ids)}")

    spp_values_by_key: dict[tuple[int, str], list[float]] = {}
    for row in funnel_rows:
        if row.nm_id not in nm_ids:
            continue
        if float(row.spp_price or 0.0) <= 0:
            continue
        if int(row.order_count or 0) <= 0:
            continue
        key = (int(row.nm_id), str(row.date))
        spp_values_by_key.setdefault(key, []).append(float(row.spp_discount or 0.0))

    date_keys = [(date_from + timedelta(days=offset)).isoformat() for offset in range((date_to - date_from).days + 1)]

    matrix: list[list[Any]] = []
    for article in articles:
        nm_id = int(article.get("nmId") or 0)
        row_values: list[Any] = []
        for day_key in date_keys:
            values = spp_values_by_key.get((nm_id, day_key))
            if not values:
                row_values.append("-")
                continue
            row_values.append(round((sum(values) / len(values)) / 100.0, 4))
        matrix.append(row_values)
    return matrix


def _filled_days_count(daily_values: list[Any]) -> int:
    return sum(1 for value in daily_values if isinstance(value, (int, float)))


def _spp_sort_key(daily_values: list[Any]) -> tuple[int, float]:
    return (_filled_days_count(daily_values), _average_sort_key(daily_values))


def _sparkline_formula_for_values(row: int, daily_values: list[Any]) -> str:
    """Build a SPARKLINE formula in the РНП-sheet style.

    Uses an A1 range reference, blue palette, axis enabled and ymin=0 so the
    visual matches the РНП-by-cluster / РНП-by-SKU sheets. Empty/text days
    are flattened to zero so the timeline stays continuous.
    """
    if not daily_values:
        return ""
    start_col_letter = _col_letter(DATE_START_COL)
    end_col_letter = _col_letter(DATE_START_COL + len(daily_values) - 1)
    range_expr = f"{start_col_letter}{row}:{end_col_letter}{row}"
    return (
        f'=ЕСЛИОШИБКА(SPARKLINE({range_expr};'
        f'{{"charttype"\\"column";"color"\\"#2F6BFF";"highcolor"\\"#0B5394";'
        f'"lowcolor"\\"#9AA0A6";"empty"\\"zero";"nan"\\"convert";'
        f'"ymin"\\0;"axis"\\ИСТИНА;"axiscolor"\\"#BDBDBD"}});"")'
    )


def _build_article_data(title: str, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not articles:
        return []
    values = [_article_display(4 + idx, article) for idx, article in enumerate(articles)]
    end_row = 3 + len(articles)
    return [
        {
            "range": f"'{title}'!A4:E{end_row}",
            "values": values,
        }
    ]


async def _write_formula_rows(
    service,
    spreadsheet_id: str,
    title: str,
    max_col: int,
    articles: list[dict[str, Any]],
    daily_matrix: list[list[Any]],
) -> None:
    article_count = len(articles)
    if article_count <= 0 or max_col < DATE_START_COL:
        logger.info("Runtime formulas skipped: no articles or no date columns")
        return
    last_col = _col_letter(max_col)
    total_chunks = (article_count + FORMULA_ROW_CHUNK - 1) // FORMULA_ROW_CHUNK

    for chunk_index, start_row in enumerate(range(4, 4 + article_count, FORMULA_ROW_CHUNK), start=1):
        end_row = min(start_row + FORMULA_ROW_CHUNK - 1, 3 + article_count)
        values: list[list[Any]] = []
        for row in range(start_row, end_row + 1):
            article_index = row - 4
            daily_values = daily_matrix[article_index] if article_index < len(daily_matrix) else []
            values.append([
                _sparkline_formula_for_values(row, daily_values),
                _average_from_values(daily_values),
                *daily_values,
            ])
        await _run_sync(
            service.spreadsheets().values().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={
                    "valueInputOption": "USER_ENTERED",
                    "data": [
                        {
                            "range": f"'{title}'!F{start_row}:{last_col}{end_row}",
                            "values": values,
                        }
                    ],
                },
            ).execute
        )
        logger.info(f"Data rows written: {start_row}-{end_row} ({chunk_index}/{total_chunks})")


def _build_formula_row_data(
    title: str,
    max_col: int,
    articles: list[dict[str, Any]],
    daily_matrix: list[list[Any]],
) -> list[dict[str, Any]]:
    article_count = len(articles)
    if article_count <= 0 or max_col < DATE_START_COL:
        return []
    last_col = _col_letter(max_col)
    values: list[list[Any]] = []
    for row_num in range(4, 4 + article_count):
        article_index = row_num - 4
        daily_values = daily_matrix[article_index] if article_index < len(daily_matrix) else []
        values.append([
            _sparkline_formula_for_values(row_num, daily_values),
            _average_from_values(daily_values),
            *daily_values,
        ])
    end_row = 3 + article_count
    return [
        {
            "range": f"'{title}'!F4:{last_col}{end_row}",
            "values": values,
        }
    ]


async def _read_growth_state(
    service,
    spreadsheet_id: str,
    sheet_id: int,
    *,
    existing_row_count: int,
    existing_col_count: int,
) -> dict[str, int]:
    source_row = max(existing_row_count, 4)
    source_col = max(existing_col_count, DATE_START_COL)
    source_row_a1 = f"A{source_row}:A{source_row}"
    source_col_letter = _col_letter(source_col)
    source_col_a1 = f"{source_col_letter}1:{source_col_letter}1"
    response = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            ranges=[f"'{TITLE}'!{source_row_a1}", f"'{TITLE}'!{source_col_a1}"],
            includeGridData=True,
            fields=(
                "sheets(properties(sheetId,gridProperties(rowCount,columnCount)),"
                "data(startRow,startColumn,rowMetadata.pixelSize,columnMetadata.pixelSize))"
            ),
        ).execute
    )

    result = {
        "grid_row_count": max(existing_row_count, 4),
        "grid_col_count": max(existing_col_count, DATE_START_COL),
        "row_pixel_size": 31,
        "col_pixel_size": 90,
    }
    for sheet in response.get("sheets", []):
        props = sheet.get("properties", {})
        if int(props.get("sheetId") or -1) != sheet_id:
            continue
        grid = props.get("gridProperties", {})
        result["grid_row_count"] = int(grid.get("rowCount") or result["grid_row_count"])
        result["grid_col_count"] = int(grid.get("columnCount") or result["grid_col_count"])
        for data in sheet.get("data", []):
            start_row = int(data.get("startRow", 0) or 0)
            start_col = int(data.get("startColumn", 0) or 0)
            row_meta = data.get("rowMetadata", []) or []
            col_meta = data.get("columnMetadata", []) or []
            if start_row == source_row - 1 and start_col == 0 and row_meta:
                result["row_pixel_size"] = int(row_meta[0].get("pixelSize") or result["row_pixel_size"])
            if start_col == source_col - 1 and col_meta:
                result["col_pixel_size"] = int(col_meta[0].get("pixelSize") or result["col_pixel_size"])
        break
    return result


async def _inherit_growth_formatting(
    service,
    spreadsheet_id: str,
    sheet_id: int,
    *,
    existing_article_count: int,
    existing_date_count: int,
    active_row_count: int,
    active_col_count: int,
) -> None:
    existing_active_row_count = max(3, 3 + existing_article_count)
    existing_active_col_count = max(
        STATIC_LEFT_WIDTH,
        DATE_START_COL + existing_date_count - 1 if existing_date_count > 0 else STATIC_LEFT_WIDTH,
    )
    needs_new_rows = active_row_count > existing_active_row_count
    needs_new_cols = active_col_count > existing_active_col_count
    if not needs_new_rows and not needs_new_cols:
        return

    growth_state = await _read_growth_state(
        service,
        spreadsheet_id,
        sheet_id,
        existing_row_count=existing_active_row_count,
        existing_col_count=existing_active_col_count,
    )
    grid_row_count = growth_state["grid_row_count"]
    grid_col_count = growth_state["grid_col_count"]
    row_pixel_size = growth_state["row_pixel_size"]
    col_pixel_size = growth_state["col_pixel_size"]

    target_grid_row_count = max(grid_row_count, active_row_count)
    target_grid_col_count = max(grid_col_count, active_col_count)
    requests: list[dict[str, Any]] = []

    if target_grid_row_count > grid_row_count or target_grid_col_count > grid_col_count:
        requests.append(
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "gridProperties": {
                            "rowCount": target_grid_row_count,
                            "columnCount": target_grid_col_count,
                        },
                    },
                    "fields": "gridProperties.rowCount,gridProperties.columnCount",
                }
            }
        )

    if needs_new_rows:
        source_row_index = max(existing_active_row_count, 4) - 1
        destination_end_col = max(existing_active_col_count, active_col_count)
        requests.extend(
            [
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": source_row_index,
                            "endRowIndex": source_row_index + 1,
                            "startColumnIndex": 0,
                            "endColumnIndex": destination_end_col,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": existing_active_row_count,
                            "endRowIndex": active_row_count,
                            "startColumnIndex": 0,
                            "endColumnIndex": destination_end_col,
                        },
                        "pasteType": "PASTE_FORMAT",
                    }
                },
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": source_row_index,
                            "endRowIndex": source_row_index + 1,
                            "startColumnIndex": 0,
                            "endColumnIndex": destination_end_col,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": existing_active_row_count,
                            "endRowIndex": active_row_count,
                            "startColumnIndex": 0,
                            "endColumnIndex": destination_end_col,
                        },
                        "pasteType": "PASTE_CONDITIONAL_FORMATTING",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": existing_active_row_count,
                            "endIndex": active_row_count,
                        },
                        "properties": {"pixelSize": row_pixel_size},
                        "fields": "pixelSize",
                    }
                },
            ]
        )

    if needs_new_cols:
        source_col_index = max(existing_active_col_count, DATE_START_COL) - 1
        destination_end_row = max(existing_active_row_count, active_row_count)
        requests.extend(
            [
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": destination_end_row,
                            "startColumnIndex": source_col_index,
                            "endColumnIndex": source_col_index + 1,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": destination_end_row,
                            "startColumnIndex": existing_active_col_count,
                            "endColumnIndex": active_col_count,
                        },
                        "pasteType": "PASTE_FORMAT",
                    }
                },
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": destination_end_row,
                            "startColumnIndex": source_col_index,
                            "endColumnIndex": source_col_index + 1,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": destination_end_row,
                            "startColumnIndex": existing_active_col_count,
                            "endColumnIndex": active_col_count,
                        },
                        "pasteType": "PASTE_CONDITIONAL_FORMATTING",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "COLUMNS",
                            "startIndex": existing_active_col_count,
                            "endIndex": active_col_count,
                        },
                        "properties": {"pixelSize": col_pixel_size},
                        "fields": "pixelSize",
                    }
                },
            ]
        )

    await _apply_requests(service, spreadsheet_id, requests, f"{TITLE}: inherit growth formatting")


async def _read_sheet_runtime_state(
    service,
    spreadsheet_id: str,
    title: str,
    *,
    date_start_col: int,
) -> dict[str, Any]:
    start_col = _col_letter(date_start_col)
    response = await _run_sync(
        service.spreadsheets().values().batchGet(
            spreadsheetId=spreadsheet_id,
            ranges=[
                f"'{title}'!B4:B",
                f"'{title}'!{start_col}1:ZZ1",
            ],
            valueRenderOption="FORMATTED_VALUE",
        ).execute
    )
    ranges = response.get("valueRanges", []) or []
    vendor_rows = ranges[0].get("values", []) if len(ranges) > 0 else []
    date_row = (ranges[1].get("values", []) or [[]])[0] if len(ranges) > 1 else []
    vendor_codes = [str(row[0]).strip() for row in vendor_rows if row and str(row[0]).strip()]
    return {
        "vendor_codes": vendor_codes,
        "last_filled_data_row": 3 + len(vendor_codes),
        "existing_date_count": sum(1 for value in date_row if str(value).strip()),
    }


async def main(
    template_json: str,
    spreadsheet_id: str,
    *,
    end_date: date | None = None,
    start_date_override: date | None = None,
) -> None:
    if not spreadsheet_id:
        raise SystemExit("MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")

    template = _load_template(template_json)
    service = get_sheets_service()
    start_date = start_date_override or await _read_start_date(service, spreadsheet_id)
    today = min(end_date or msk_today(), msk_today())
    if start_date > today:
        start_date = today
    day_count = max(1, (today - start_date).days + 1)
    articles = await _load_articles(spreadsheet_id, service)
    daily_matrix = await _load_daily_spp_matrix(
        spreadsheet_id=spreadsheet_id,
        articles=articles,
        date_from=start_date,
        date_to=today,
    )
    paired = list(zip(articles, daily_matrix, strict=False))
    paired.sort(key=lambda item: _spp_sort_key(item[1]), reverse=True)
    articles = [item[0] for item in paired]
    daily_matrix = [item[1] for item in paired]
    article_count = len(articles)
    active_row_count = max(3, 3 + article_count)
    active_col_count = min(STATIC_LEFT_WIDTH + day_count, int(template["max_col"]))
    nonzero_rows = sum(1 for row in daily_matrix if _average_sort_key(row) > 0)

    logger.info(
        f"Build plan: start_date={start_date.isoformat()}, today={today.isoformat()}, "
        f"day_count={day_count}, article_count={article_count}, "
        f"active_rows={active_row_count}, active_cols={active_col_count}, "
        f"rows_with_nonzero_avg={nonzero_rows}"
    )

    sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    is_new_sheet = sheet_id is None

    if is_new_sheet:
        sheet_id = await _add_sheet(
            service,
            spreadsheet_id,
            TITLE,
            template,
            active_row_count=active_row_count,
            active_col_count=active_col_count,
        )
        await _apply_requests(
            service,
            spreadsheet_id,
            _build_dimension_requests(
                sheet_id,
                template,
                active_row_count=active_row_count,
                active_col_count=active_col_count,
            ),
            f"{TITLE}: initial dimensions/merges",
        )
        await _apply_requests(
            service,
            spreadsheet_id,
            _build_style_requests(
                sheet_id,
                template,
                active_row_count=active_row_count,
                active_col_count=active_col_count,
            ),
            f"{TITLE}: initial styles",
        )
        await _apply_requests(
            service,
            spreadsheet_id,
            _build_number_format_requests(
                sheet_id,
                active_row_count=active_row_count,
                active_col_count=active_col_count,
            ),
            f"{TITLE}: initial number formats",
        )
        await _apply_requests(
            service,
            spreadsheet_id,
            _build_color_scale_requests(
                sheet_id,
                active_row_count=active_row_count,
                active_col_count=active_col_count,
                mode="spp",
                average_col=7,
                date_start_col=DATE_START_COL,
            ),
            f"{TITLE}: initial conditional formats",
        )
        await _apply_requests(
            service,
            spreadsheet_id,
            _build_date_header_style_requests(
                sheet_id,
                start_col=DATE_START_COL,
                end_col=active_col_count,
            ),
            f"{TITLE}: initial date header styles",
        )
    else:
        runtime_state = await _read_sheet_runtime_state(
            service,
            spreadsheet_id,
            TITLE,
            date_start_col=DATE_START_COL,
        )
        await _inherit_growth_formatting(
            service,
            spreadsheet_id,
            sheet_id,
            existing_article_count=len(runtime_state["vendor_codes"]),
            existing_date_count=int(runtime_state["existing_date_count"]),
            active_row_count=max(active_row_count, 4),
            active_col_count=active_col_count,
        )

        existing_active_col_count = max(
            STATIC_LEFT_WIDTH,
            DATE_START_COL + int(runtime_state["existing_date_count"]) - 1
            if int(runtime_state["existing_date_count"]) > 0
            else STATIC_LEFT_WIDTH,
        )
        clear_last_col = max(existing_active_col_count, active_col_count)
        clear_last_row = max(int(runtime_state["last_filled_data_row"]), 3 + article_count)
        clear_ranges = [f"'{TITLE}'!H1:{_col_letter(clear_last_col)}3"]
        if clear_last_row >= 4:
            clear_ranges.append(f"'{TITLE}'!F4:{_col_letter(clear_last_col)}{clear_last_row}")
        if int(runtime_state["last_filled_data_row"]) > 3 + article_count:
            clear_ranges.append(
                f"'{TITLE}'!A{4 + article_count}:{_col_letter(clear_last_col)}{int(runtime_state['last_filled_data_row'])}"
            )
        await _run_sync(
            service.spreadsheets().values().batchClear(
                spreadsheetId=spreadsheet_id,
                body={"ranges": clear_ranges},
            ).execute
        )

    value_updates: list[dict[str, Any]] = []
    value_updates.extend(_build_static_header_data(TITLE, template))
    value_updates.extend(
        _build_header_formulas(
            active_col_count,
            article_count,
            start_date=start_date if start_date_override is not None else None,
        )
    )
    value_updates.extend(_build_article_data(TITLE, articles))
    value_updates.extend(_build_formula_row_data(TITLE, active_col_count, articles, daily_matrix))
    await _apply_value_updates(
        service,
        spreadsheet_id,
        value_updates,
        value_input_option="USER_ENTERED",
        label=f"{TITLE}: main values",
    )

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 62)
    if is_new_sheet:
        await apply_prototype_tab_layout(service, spreadsheet_id)
    print(f"'{TITLE}' ready!")
    print(f"    URL : {url}")
    print("=" * 62)


async def append_one_day(
    spreadsheet_id: str,
    *,
    target_date: date,
    template_json: str = DEFAULT_TEMPLATE_JSON,
) -> None:
    if not spreadsheet_id:
        raise SystemExit("MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")

    service = get_sheets_service()
    sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    if sheet_id is None:
        logger.info(f"{TITLE}: sheet missing, fallback to full build")
        await main(template_json, spreadsheet_id, end_date=target_date)
        return

    start_date = await _read_start_date(service, spreadsheet_id)
    if target_date < start_date:
        logger.info(f"{TITLE}: target_date before start_date, fallback to full build")
        await main(template_json, spreadsheet_id, end_date=target_date)
        return

    articles = await _load_articles(spreadsheet_id, service)
    daily_matrix = await _load_daily_spp_matrix(
        spreadsheet_id=spreadsheet_id,
        articles=articles,
        date_from=start_date,
        date_to=target_date,
    )
    paired = list(zip(articles, daily_matrix, strict=False))
    article_map = {str(article.get("vendorCode") or ""): (article, values) for article, values in paired}
    runtime_state = await _read_sheet_runtime_state(
        service,
        spreadsheet_id,
        TITLE,
        date_start_col=DATE_START_COL,
    )
    existing_vendor_codes = runtime_state["vendor_codes"]
    if len(existing_vendor_codes) != len(articles) or any(code not in article_map for code in existing_vendor_codes):
        logger.info(f"{TITLE}: article order/count changed, fallback to full build")
        await main(template_json, spreadsheet_id, end_date=target_date)
        return

    ordered_articles = [article_map[code][0] for code in existing_vendor_codes]
    ordered_matrix = [article_map[code][1] for code in existing_vendor_codes]
    article_count = len(ordered_articles)
    active_row_count = max(3, 3 + article_count)
    target_col = DATE_START_COL + (target_date - start_date).days
    active_col_count = max(STATIC_LEFT_WIDTH, target_col)

    existing_date_count = int(runtime_state["existing_date_count"])
    expected_existing = target_col - DATE_START_COL
    if existing_date_count not in {expected_existing, expected_existing + 1}:
        logger.info(f"{TITLE}: unexpected date layout, fallback to full build")
        await main(template_json, spreadsheet_id, end_date=target_date)
        return

    await _inherit_growth_formatting(
        service,
        spreadsheet_id,
        sheet_id,
        existing_article_count=len(existing_vendor_codes),
        existing_date_count=existing_date_count,
        active_row_count=max(active_row_count, 4),
        active_col_count=active_col_count,
    )

    is_new_column = existing_date_count == expected_existing
    target_col_letter = _col_letter(target_col)

    day_index = target_col - DATE_START_COL
    day_values = [row[day_index] if day_index < len(row) else "-" for row in ordered_matrix]
    day_numeric = [float(value) for value in day_values if isinstance(value, (int, float))]
    avg_day_value: Any = round(sum(day_numeric) / len(day_numeric), 4) if day_numeric else "-"

    value_updates: list[dict[str, Any]] = []
    if is_new_column:
        if target_col == DATE_START_COL:
            value_updates.append(
                {"range": f"'{TITLE}'!{target_col_letter}1", "values": [["='Дата'!B2"]]}
            )
        else:
            prev_col_letter = _col_letter(target_col - 1)
            value_updates.append(
                {"range": f"'{TITLE}'!{target_col_letter}1", "values": [[f"={prev_col_letter}1+1"]]}
            )
        value_updates.append(
            {"range": f"'{TITLE}'!{target_col_letter}2", "values": [[f'=ТЕКСТ({target_col_letter}1;"dddd")']]}
        )
    value_updates.append(
        {"range": f"'{TITLE}'!{target_col_letter}3", "values": [[avg_day_value]]}
    )
    if article_count > 0:
        end_row = 3 + article_count
        values_fg: list[list[Any]] = []
        values_day: list[list[Any]] = []
        for row_num in range(4, 4 + article_count):
            article_index = row_num - 4
            daily_values = ordered_matrix[article_index]
            values_fg.append([
                _sparkline_formula_for_values(row_num, daily_values),
                _average_from_values(daily_values),
            ])
            values_day.append([day_values[article_index]])
        value_updates.extend(
            [
                {
                    "range": f"'{TITLE}'!F4:G{end_row}",
                    "values": values_fg,
                },
                {
                    "range": f"'{TITLE}'!{target_col_letter}4:{target_col_letter}{end_row}",
                    "values": values_day,
                },
            ]
        )
    await _apply_value_updates(
        service,
        spreadsheet_id,
        value_updates,
        value_input_option="USER_ENTERED",
        label=f"{TITLE}: append_one_day values",
    )


# ─── New constructors ────────────────────────────────────────────────────────
# Two surgical builders that work on top of an already-formatted template.
# Mirror the pattern used in build_drr_dynamics_sheet / build_ad_expenses_sheet.


async def _read_last_filled_data_row(service, spreadsheet_id: str, title: str) -> int:
    """Return the index of the last row with any vendor code in column B (>=4),
    or 3 if the article block is empty."""
    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{title}'!B4:B",
            valueRenderOption="FORMATTED_VALUE",
        ).execute
    )
    rows = result.get("values", []) or []
    last = 3
    for offset, row in enumerate(rows, start=4):
        if row and str(row[0]).strip():
            last = offset
    return last


async def rebuild_date_range(
    spreadsheet_id: str,
    *,
    date_from: date,
    date_to: date,
    template_json: str = DEFAULT_TEMPLATE_JSON,
) -> None:
    """Rewrite the date axis + СПП matrix for a new analytics period.

    Used when the user changes the month/year selector on 'Дата'!B3:C3.
    Logic mirrors ``rebuild_date_range`` in build_drr_dynamics_sheet:
      • If sheet is missing → fall back to a full ``main()`` build.
      • Reconcile the article list (existing kept-in-order + new active appended).
      • Resize the grid so it has exactly H..end columns for the new period.
      • Rewrite H1 (dd.mm.yyyy values), H2 (weekdays), H3 (per-day averages).
      • Recompute F (sparkline) + G (avg) + H..end matrix per article.
      • Header (A:G1, A2:E3) and styling stay untouched.
    """
    if not spreadsheet_id:
        raise SystemExit("spreadsheet_id is required")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")
    if date_from > date_to:
        raise ValueError(f"date_from {date_from} must be <= date_to {date_to}")

    service = get_sheets_service()

    sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    if sheet_id is None:
        logger.info(f"{TITLE}: sheet missing, falling back to full build")
        await main(
            template_json,
            spreadsheet_id,
            end_date=date_to,
            start_date_override=date_from,
        )
        return

    day_count = (date_to - date_from).days + 1
    new_max_col = STATIC_LEFT_WIDTH + day_count

    runtime_state = await _read_sheet_runtime_state(
        service,
        spreadsheet_id,
        TITLE,
        date_start_col=DATE_START_COL,
    )
    existing_vendor_codes = runtime_state["vendor_codes"]
    fresh_articles = await _load_articles(spreadsheet_id, service)
    fresh_by_code: dict[str, dict[str, Any]] = {}
    for article in fresh_articles:
        code = str(article.get("vendorCode") or "").strip()
        if code:
            fresh_by_code[code] = article

    ordered_articles: list[dict[str, Any]] = []
    seen: set[str] = set()
    for code in existing_vendor_codes:
        if code in fresh_by_code and code not in seen:
            ordered_articles.append(fresh_by_code[code])
            seen.add(code)
    for article in fresh_articles:
        code = str(article.get("vendorCode") or "").strip()
        if code and code not in seen:
            ordered_articles.append(article)
            seen.add(code)

    article_count = len(ordered_articles)
    daily_matrix = await _load_daily_spp_matrix(
        spreadsheet_id=spreadsheet_id,
        articles=ordered_articles,
        date_from=date_from,
        date_to=date_to,
    )

    active_row_count = max(3, 3 + article_count)
    active_col_count = new_max_col

    await _inherit_growth_formatting(
        service,
        spreadsheet_id,
        sheet_id,
        existing_article_count=len(existing_vendor_codes),
        existing_date_count=int(runtime_state["existing_date_count"]),
        active_row_count=max(active_row_count, 4),
        active_col_count=active_col_count,
    )

    existing_active_col_count = max(
        STATIC_LEFT_WIDTH,
        DATE_START_COL + int(runtime_state["existing_date_count"]) - 1
        if int(runtime_state["existing_date_count"]) > 0
        else STATIC_LEFT_WIDTH,
    )
    clear_last_col = max(existing_active_col_count, active_col_count)
    clear_last_row = max(int(runtime_state["last_filled_data_row"]), 3 + article_count)
    clear_ranges = [f"'{TITLE}'!H1:{_col_letter(clear_last_col)}3"]
    if clear_last_row >= 4:
        clear_ranges.append(f"'{TITLE}'!F4:{_col_letter(clear_last_col)}{clear_last_row}")
    if int(runtime_state["last_filled_data_row"]) > 3 + article_count:
        clear_ranges.append(
            f"'{TITLE}'!A{4 + article_count}:{_col_letter(clear_last_col)}{int(runtime_state['last_filled_data_row'])}"
        )
    await _run_sync(
        service.spreadsheets().values().batchClear(
            spreadsheetId=spreadsheet_id,
            body={"ranges": clear_ranges},
        ).execute
    )

    value_updates: list[dict[str, Any]] = []
    value_updates.extend(
        _build_header_formulas(
            active_col_count,
            article_count,
            start_date=date_from,
        )
    )
    value_updates.extend(_build_article_data(TITLE, ordered_articles))
    value_updates.extend(
        _build_formula_row_data(
            TITLE,
            active_col_count,
            ordered_articles,
            daily_matrix,
        )
    )
    await _apply_value_updates(
        service,
        spreadsheet_id,
        value_updates,
        value_input_option="USER_ENTERED",
        label=f"{TITLE}: rebuild_date_range values",
    )

    logger.info(
        f"{TITLE}: rebuild_date_range complete "
        f"({date_from.isoformat()}..{date_to.isoformat()}, "
        f"articles={article_count}, days={day_count})"
    )


async def nightly_refresh(
    spreadsheet_id: str,
    *,
    target_date: date | None = None,
    template_json: str = DEFAULT_TEMPLATE_JSON,
) -> None:
    """Reconcile articles + append today's column.

    Differences from ``append_one_day``:
      • Always reconciles the article list: new active articles get appended
        to the bottom; articles deactivated (P=FALSE in 'Мои товары') are
        removed entirely (their row is wiped).
      • Appends ``target_date`` (default: yesterday) as the next date column.
      • Falls back to a full ``main()`` build if the sheet does not yet exist
        or the existing layout cannot be patched in place.
    """
    if not spreadsheet_id:
        raise SystemExit("spreadsheet_id is required")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")

    service = get_sheets_service()
    target_date = target_date or msk_yesterday()

    sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    if sheet_id is None:
        logger.info(f"{TITLE}: sheet missing, falling back to full build")
        await main(template_json, spreadsheet_id, end_date=target_date)
        return

    start_date = await _read_start_date(service, spreadsheet_id)
    if target_date < start_date:
        logger.info(
            f"{TITLE}: target_date {target_date} < start_date {start_date}, "
            f"falling back to full build"
        )
        await main(template_json, spreadsheet_id, end_date=target_date)
        return

    runtime_state = await _read_sheet_runtime_state(
        service,
        spreadsheet_id,
        TITLE,
        date_start_col=DATE_START_COL,
    )
    existing_vendor_codes = runtime_state["vendor_codes"]
    fresh_articles = await _load_articles(spreadsheet_id, service)
    fresh_by_code: dict[str, dict[str, Any]] = {}
    for article in fresh_articles:
        code = str(article.get("vendorCode") or "").strip()
        if code:
            fresh_by_code[code] = article

    ordered_articles: list[dict[str, Any]] = []
    seen: set[str] = set()
    for code in existing_vendor_codes:
        if code in fresh_by_code and code not in seen:
            ordered_articles.append(fresh_by_code[code])
            seen.add(code)
    for article in fresh_articles:
        code = str(article.get("vendorCode") or "").strip()
        if code and code not in seen:
            ordered_articles.append(article)
            seen.add(code)

    article_list_changed = (
        [str(a.get("vendorCode") or "").strip() for a in ordered_articles]
        != [str(c).strip() for c in existing_vendor_codes]
    )

    daily_matrix = await _load_daily_spp_matrix(
        spreadsheet_id=spreadsheet_id,
        articles=ordered_articles,
        date_from=start_date,
        date_to=target_date,
    )

    article_count = len(ordered_articles)
    active_row_count = max(3, 3 + article_count)
    target_col = DATE_START_COL + (target_date - start_date).days
    active_col_count = max(STATIC_LEFT_WIDTH, target_col)

    existing_date_count = int(runtime_state["existing_date_count"])
    expected_existing = target_col - DATE_START_COL
    if existing_date_count not in {expected_existing, expected_existing + 1}:
        logger.info(
            f"{TITLE}: unexpected date layout (have {existing_date_count}, expected "
            f"{expected_existing} or {expected_existing + 1}), "
            f"falling back to full build"
        )
        await main(template_json, spreadsheet_id, end_date=target_date)
        return

    await _inherit_growth_formatting(
        service,
        spreadsheet_id,
        sheet_id,
        existing_article_count=len(existing_vendor_codes),
        existing_date_count=existing_date_count,
        active_row_count=max(active_row_count, 4),
        active_col_count=active_col_count,
    )

    is_new_column = existing_date_count == expected_existing
    target_col_letter = _col_letter(target_col)

    day_index = target_col - DATE_START_COL
    day_values = [
        row[day_index] if day_index < len(row) else "-" for row in daily_matrix
    ]
    day_numeric = [float(value) for value in day_values if isinstance(value, (int, float))]
    avg_day_value: Any = (
        round(sum(day_numeric) / len(day_numeric), 4) if day_numeric else "-"
    )

    existing_active_col_count = max(
        STATIC_LEFT_WIDTH,
        DATE_START_COL + existing_date_count - 1 if existing_date_count > 0 else STATIC_LEFT_WIDTH,
    )
    clear_last_col = max(existing_active_col_count, active_col_count)
    clear_ranges: list[str] = []
    if int(runtime_state["last_filled_data_row"]) > 3 + article_count:
        clear_ranges.append(
            f"'{TITLE}'!A{4 + article_count}:{_col_letter(clear_last_col)}{int(runtime_state['last_filled_data_row'])}"
        )
    if clear_ranges:
        await _run_sync(
            service.spreadsheets().values().batchClear(
                spreadsheetId=spreadsheet_id,
                body={"ranges": clear_ranges},
            ).execute
        )

    value_updates: list[dict[str, Any]] = []
    if article_list_changed:
        value_updates.extend(_build_article_data(TITLE, ordered_articles))
    if is_new_column:
        if target_col == DATE_START_COL:
            value_updates.append(
                {"range": f"'{TITLE}'!{target_col_letter}1", "values": [["='Дата'!B2"]]}
            )
        else:
            prev_col_letter = _col_letter(target_col - 1)
            value_updates.append(
                {"range": f"'{TITLE}'!{target_col_letter}1", "values": [[f"={prev_col_letter}1+1"]]}
            )
        value_updates.append(
            {"range": f"'{TITLE}'!{target_col_letter}2", "values": [[f'=ТЕКСТ({target_col_letter}1;"dddd")']]}
        )
    value_updates.append(
        {"range": f"'{TITLE}'!{target_col_letter}3", "values": [[avg_day_value]]}
    )
    if article_count > 0:
        end_row = 3 + article_count
        values_fg: list[list[Any]] = []
        values_day: list[list[Any]] = []
        for row_num in range(4, 4 + article_count):
            article_index = row_num - 4
            daily_values = daily_matrix[article_index]
            values_fg.append([
                _sparkline_formula_for_values(row_num, daily_values),
                _average_from_values(daily_values),
            ])
            values_day.append([day_values[article_index]])
        value_updates.extend(
            [
                {
                    "range": f"'{TITLE}'!F4:G{end_row}",
                    "values": values_fg,
                },
                {
                    "range": f"'{TITLE}'!{target_col_letter}4:{target_col_letter}{end_row}",
                    "values": values_day,
                },
            ]
        )
    await _apply_value_updates(
        service,
        spreadsheet_id,
        value_updates,
        value_input_option="USER_ENTERED",
        label=f"{TITLE}: nightly_refresh values",
    )

    logger.info(
        f"{TITLE}: nightly_refresh complete "
        f"(target_date={target_date.isoformat()}, articles={article_count})"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build 'Динамика СПП' from the internal template")
    parser.add_argument("--template-json", default=DEFAULT_TEMPLATE_JSON)
    parser.add_argument("--spreadsheet-id", default=settings.master_template_spreadsheet_id or "")
    args = parser.parse_args()
    asyncio.run(main(args.template_json, args.spreadsheet_id))
