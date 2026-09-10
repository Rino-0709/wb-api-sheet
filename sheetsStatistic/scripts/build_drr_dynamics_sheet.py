from __future__ import annotations

import argparse
import asyncio
import copy
import gzip
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.sheets.auth import get_sheets_service
from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.storage.ad_campaigns_db import AdCampaignsDbService
from services.storage.funnel_db import FunnelDbService
from services.wildberries.images import wb_image_url, wb_product_link_formula
from utils.date_utils import msk_today, msk_yesterday


DEFAULT_TEMPLATE_JSON = str(Path(__file__).resolve().parents[1] / "templates" / "drr_dynamics_template.json.gz")
TITLE = "Динамика ДРР"
STATIC_LEFT_WIDTH = 7  # A:G
DATE_START_COL = 8  # H
REQUEST_CHUNK = 300
ARTICLE_ROW_CHUNK = 200
FORMULA_ROW_CHUNK = 60
DEFAULT_FONT_SIZE = 12
TEXT_FIT_PIXEL_SIZE = 126


async def _run_sync(func):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, func)


def _col_letter(n: int) -> str:
    result = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _cell_a1(row: int, col: int) -> str:
    return f"{_col_letter(col)}{row}"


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


def _article_row_pixel_size(template: dict[str, Any]) -> int:
    for run in template.get("row_height_runs", []):
        if int(run["start"]) <= 4 <= int(run["end"]) and run.get("size") is not None:
            return int(round(float(run["size"]) * 1.3333333333))
    return 31


async def _get_sheet_id_by_name(service, spreadsheet_id: str, title: str) -> int | None:
    meta = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title,index))",
        ).execute
    )
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        if props.get("title") == title:
            return int(props["sheetId"])
    return None


async def _clear_conditional_format_rules(
    service,
    spreadsheet_id: str,
    sheet_id: int,
    *,
    label: str = "Conditional formats reset",
) -> None:
    meta = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId),conditionalFormats)",
        ).execute
    )
    conditional_count = 0
    for sheet in meta.get("sheets", []):
        if int(sheet.get("properties", {}).get("sheetId") or -1) != sheet_id:
            continue
        conditional_count = len(sheet.get("conditionalFormats") or [])
        break

    if conditional_count <= 0:
        logger.info(f"{label}: nothing to clear")
        return

    requests = [
        {"deleteConditionalFormatRule": {"sheetId": sheet_id, "index": idx}}
        for idx in range(conditional_count - 1, -1, -1)
    ]
    await _apply_requests(service, spreadsheet_id, requests, label)


async def _ensure_grid_size(
    service,
    spreadsheet_id: str,
    sheet_id: int,
    *,
    row_count: int,
    col_count: int,
    frozen_row_count: int | None = None,
    frozen_col_count: int | None = None,
) -> None:
    grid_props: dict[str, Any] = {
        "rowCount": row_count,
        "columnCount": col_count,
    }
    fields = ["gridProperties.rowCount", "gridProperties.columnCount"]
    if frozen_row_count is not None:
        grid_props["frozenRowCount"] = frozen_row_count
        fields.append("gridProperties.frozenRowCount")
    if frozen_col_count is not None:
        grid_props["frozenColumnCount"] = frozen_col_count
        fields.append("gridProperties.frozenColumnCount")
    await _run_sync(
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "updateSheetProperties": {
                            "properties": {
                                "sheetId": sheet_id,
                                "gridProperties": grid_props,
                            },
                            "fields": ",".join(fields),
                        }
                    }
                ]
            },
        ).execute
    )


async def _read_existing_vendor_codes(
    service,
    spreadsheet_id: str,
    title: str,
) -> list[str]:
    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{title}'!B4:B",
            valueRenderOption="FORMATTED_VALUE",
        ).execute
    )
    return [str(row[0]).strip() for row in result.get("values", []) if row and str(row[0]).strip()]


async def _read_existing_date_count(
    service,
    spreadsheet_id: str,
    title: str,
    *,
    date_start_col: int,
) -> int:
    start_col = _col_letter(date_start_col)
    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{title}'!{start_col}1:ZZ1",
            valueRenderOption="FORMATTED_VALUE",
        ).execute
    )
    row = (result.get("values") or [[]])[0]
    return sum(1 for value in row if str(value).strip())


def _date_column_pixel_size(template: dict[str, Any], *, date_start_col: int) -> int:
    for run in template.get("col_width_runs", []):
        start = int(run["start"])
        end = int(run["end"])
        if start <= date_start_col <= end and run.get("size") is not None:
            return int(round(float(run["size"]) * 7.2))
    return 90


async def _read_start_date(service, spreadsheet_id: str) -> date:
    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range="'Дата'!B2",
            valueRenderOption="FORMATTED_VALUE",
        ).execute
    )
    values = result.get("values", [])
    raw = values[0][0] if values and values[0] else ""
    text = str(raw).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise RuntimeError(f"Cannot parse start date from 'Дата'!B2: {raw!r}")


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"", "false", "0", "нет", "no"}


async def _load_active_nm_ids(service, spreadsheet_id: str) -> set[int] | None:
    try:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range="'Мои товары'!H4:P",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
    except Exception as exc:
        logger.warning(f"Cannot read active flags from 'Мои товары', using all articles: {exc}")
        return None

    active_nm_ids: set[int] = set()
    for row in result.get("values", []):
        try:
            nm_id = int(row[0]) if len(row) > 0 and str(row[0]).strip() else 0
        except (TypeError, ValueError):
            nm_id = 0
        if nm_id <= 0:
            continue
        is_active = _bool_value(row[8]) if len(row) > 8 else True
        if is_active:
            active_nm_ids.add(nm_id)
    return active_nm_ids


async def _load_articles(spreadsheet_id: str, service=None) -> list[dict[str, Any]]:
    articles = await FunnelDbService().get_unique_articles(spreadsheet_id)
    if service is None:
        return articles
    active_nm_ids = await _load_active_nm_ids(service, spreadsheet_id)
    if active_nm_ids is None:
        return articles
    return [
        article
        for article in articles
        if int(article.get("nmId") or 0) in active_nm_ids
    ]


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
    logger.info(f"Deleted existing sheet '{title}' (sheetId={sheet_id})")


async def _reset_sheet_for_refresh(service, spreadsheet_id: str, sheet_id: int) -> None:
    meta = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields=(
                "sheets(properties(sheetId,gridProperties(rowCount,columnCount)),"
                "conditionalFormats,rowGroups(range(startIndex,endIndex,dimension),depth),"
                "columnGroups(range(startIndex,endIndex,dimension),depth))"
            ),
        ).execute
    )

    target_sheet: dict[str, Any] | None = None
    for sheet in meta.get("sheets", []):
        if int(sheet.get("properties", {}).get("sheetId") or -1) == sheet_id:
            target_sheet = sheet
            break
    if target_sheet is None:
        return

    props = target_sheet.get("properties", {})
    grid = props.get("gridProperties", {})
    row_count = int(grid.get("rowCount") or 1)
    col_count = int(grid.get("columnCount") or 1)
    conditional_count = len(target_sheet.get("conditionalFormats") or [])

    groups: list[dict[str, Any]] = []
    for key in ("rowGroups", "columnGroups"):
        for group in target_sheet.get(key, []) or []:
            group_range = dict(group.get("range", {}) or {})
            if not group_range:
                continue
            group_range["sheetId"] = sheet_id
            groups.append(
                {
                    "depth": int(group.get("depth", 0) or 0),
                    "range": group_range,
                }
            )
    groups.sort(key=lambda item: item["depth"], reverse=True)

    requests: list[dict[str, Any]] = [
        {
            "unmergeCells": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 0,
                    "endRowIndex": row_count,
                    "startColumnIndex": 0,
                    "endColumnIndex": col_count,
                }
            }
        }
    ]
    requests.extend(
        {"deleteDimensionGroup": {"range": item["range"]}}
        for item in groups
    )
    requests.extend(
        {"deleteConditionalFormatRule": {"sheetId": sheet_id, "index": idx}}
        for idx in range(conditional_count - 1, -1, -1)
    )

    await _apply_requests(service, spreadsheet_id, requests, f"{TITLE} reset")


async def _add_sheet(
    service,
    spreadsheet_id: str,
    title: str,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
) -> int:
    result = await _run_sync(
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "addSheet": {
                            "properties": {
                                "title": title,
                                "gridProperties": {
                                    "rowCount": active_row_count,
                                    "columnCount": active_col_count,
                                    "frozenRowCount": min(int(template.get("frozen_rows", 0)), active_row_count),
                                    "frozenColumnCount": min(int(template.get("frozen_cols", 0)), active_col_count),
                                },
                            }
                        }
                    }
                ]
            },
        ).execute
    )
    sheet_id = int(result["replies"][0]["addSheet"]["properties"]["sheetId"])
    logger.info(f"Added sheet '{title}' (sheetId={sheet_id})")
    return sheet_id


async def _prepare_sheet_for_refresh(
    service,
    spreadsheet_id: str,
    title: str,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
) -> tuple[int, bool]:
    sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, title)
    if sheet_id is None:
        sheet_id = await _add_sheet(
            service,
            spreadsheet_id,
            title,
            template,
            active_row_count=active_row_count,
            active_col_count=active_col_count,
        )
        return sheet_id, True

    await _reset_sheet_for_refresh(service, spreadsheet_id, sheet_id)
    await _ensure_grid_size(
        service,
        spreadsheet_id,
        sheet_id,
        row_count=active_row_count,
        col_count=active_col_count,
        frozen_row_count=min(int(template.get("frozen_rows", 0)), active_row_count),
        frozen_col_count=min(int(template.get("frozen_cols", 0)), active_col_count),
    )
    logger.info(f"{title}: reused existing sheet (sheetId={sheet_id})")
    return sheet_id, False


def _build_dimension_requests(
    sheet_id: int,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []

    for run in template.get("row_height_runs", []):
        if run.get("size") is None or int(run["start"]) > active_row_count:
            continue
        if int(run["start"]) >= 4:
            continue
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "ROWS",
                        "startIndex": int(run["start"]) - 1,
                        "endIndex": min(int(run["end"]), active_row_count),
                    },
                    "properties": {"pixelSize": int(round(float(run["size"]) * 1.3333333333))},
                    "fields": "pixelSize",
                }
            }
        )

    if active_row_count >= 4:
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "ROWS",
                        "startIndex": 3,
                        "endIndex": active_row_count,
                    },
                    "properties": {"pixelSize": _article_row_pixel_size(template)},
                    "fields": "pixelSize",
                }
            }
        )

    for run in template.get("col_width_runs", []):
        if run.get("size") is None or int(run["start"]) > active_col_count:
            continue
        pixel_size = int(round(float(run["size"]) * 7.2))
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": int(run["start"]) - 1,
                        "endIndex": min(int(run["end"]), active_col_count),
                    },
                    "properties": {"pixelSize": pixel_size},
                    "fields": "pixelSize",
                }
            }
        )

    for col in (4, 5):  # D:E need a little more room for category/brand text.
        if col <= active_col_count:
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "COLUMNS",
                            "startIndex": col - 1,
                            "endIndex": col,
                        },
                        "properties": {"pixelSize": TEXT_FIT_PIXEL_SIZE},
                        "fields": "pixelSize",
                    }
                }
            )

    for merged in template.get("merged_ranges", []):
        start, end = merged.split(":")
        sr, sc = _parse_a1(start)
        er, ec = _parse_a1(end)
        if sr > active_row_count or sc > active_col_count:
            continue
        requests.append(
            {
                "mergeCells": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": sr - 1,
                        "endRowIndex": min(er, active_row_count),
                        "startColumnIndex": sc - 1,
                        "endColumnIndex": min(ec, active_col_count),
                    },
                    "mergeType": "MERGE_ALL",
                }
            }
        )

    if active_col_count >= 7:
        # NOTE: column grouping for D:G is part of the template that the user
        # maintains manually — we never recreate it on rebuild. Adding the same
        # group on every refresh would create stacked duplicates.
        pass

    return requests


def _rgb(hex_value: str) -> dict[str, float]:
    value = hex_value.strip().lstrip("#")
    return {
        "red": int(value[0:2], 16) / 255.0,
        "green": int(value[2:4], 16) / 255.0,
        "blue": int(value[4:6], 16) / 255.0,
    }


def _metric_ranges(
    sheet_id: int,
    *,
    active_row_count: int,
    active_col_count: int,
    start_col: int = 6,
) -> list[dict[str, int]]:
    if active_row_count < 4 or active_col_count < start_col:
        return []
    return [
        {
            "sheetId": sheet_id,
            "startRowIndex": 3,
            "endRowIndex": active_row_count,
            "startColumnIndex": start_col - 1,
            "endColumnIndex": active_col_count,
        }
    ]


def _build_color_scale_requests(
    sheet_id: int,
    *,
    active_row_count: int,
    active_col_count: int,
    mode: str = "",
    average_col: int = 0,
    date_start_col: int = 0,
    include_total_col: int | None = None,
) -> list[dict[str, Any]]:
    ranges = _metric_ranges(
        sheet_id,
        active_row_count=active_row_count,
        active_col_count=active_col_count,
        start_col=6,
    )
    if not ranges:
        return ranges
    minpoint: dict[str, Any] = {
        "type": "MIN",
        "color": _rgb("#57BB8A"),
    }
    maxpoint: dict[str, Any] = {
        "type": "MAX",
        "color": _rgb("#E67C73"),
    }
    midpoint: dict[str, Any] = {
        "type": "PERCENTILE",
        "value": "90",
        "color": _rgb("#FFD666"),
    }
    if mode == "spp":
        # Preserve the hand-tuned live-sheet rule for SPP exactly so
        # refreshes keep the same visual thresholds and colors.
        minpoint = {
            "type": "PERCENT",
            "value": "1",
            "color": _rgb("#E06666"),
        }
        midpoint = {
            "type": "PERCENTILE",
            "value": "20",
            "color": _rgb("#FFE599"),
        }
        maxpoint = {
            "type": "PERCENT",
            "value": "40",
            "color": _rgb("#57BB8A"),
        }
    return [
        {
            "addConditionalFormatRule": {
                "rule": {
                    "ranges": ranges,
                    "gradientRule": {
                        "minpoint": minpoint,
                        "midpoint": midpoint,
                        "maxpoint": maxpoint,
                    },
                },
                "index": 0,
            }
        }
    ]


def _build_style_requests(
    sheet_id: int,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
) -> list[dict[str, Any]]:
    style_map: dict[str, dict[str, Any]] = template.get("styles", {})
    requests: list[dict[str, Any]] = []
    for run in template.get("style_runs", []):
        row = int(run["row"])
        start_col = int(run["start_col"])
        end_col = int(run["end_col"])
        if row > active_row_count or start_col > active_col_count:
            continue
        style = style_map.get(str(run["style_id"])) or {}
        if not style:
            continue
        style = copy.deepcopy(style)
        # Keep angle rotation as-is (angle: 90 = rotated sideways, not vertical text)
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row - 1,
                        "endRowIndex": row,
                        "startColumnIndex": start_col - 1,
                        "endColumnIndex": min(end_col, active_col_count),
                    },
                    "cell": {"userEnteredFormat": style},
                    "fields": (
                        "userEnteredFormat.backgroundColor,"
                        "userEnteredFormat.textFormat,"
                        "userEnteredFormat.horizontalAlignment,"
                        "userEnteredFormat.verticalAlignment,"
                        "userEnteredFormat.wrapStrategy,"
                        "userEnteredFormat.numberFormat,"
                        "userEnteredFormat.textRotation"
                    ),
                }
            }
        )
    # Override column A (photo) rotation: angle=90 (rotated sideways, not vertical text)
    requests.append({
        "repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 3,
                      "startColumnIndex": 0, "endColumnIndex": 1},
            "cell": {"userEnteredFormat": {"textRotation": {"angle": 90}}},
            "fields": "userEnteredFormat.textRotation",
        }
    })
    return requests


def _build_number_format_requests(
    sheet_id: int,
    *,
    active_row_count: int,
    active_col_count: int,
) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    percent_pattern = "0.00%;-0.00%;0.00%"
    if active_col_count >= DATE_START_COL:
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 2,
                        "endRowIndex": active_row_count,
                        "startColumnIndex": DATE_START_COL - 1,
                        "endColumnIndex": active_col_count,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "PERCENT", "pattern": percent_pattern}
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            }
        )
    if active_row_count >= 4:
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 3,
                        "endRowIndex": active_row_count,
                        "startColumnIndex": 6,  # G
                        "endColumnIndex": 7,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "PERCENT", "pattern": percent_pattern}
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            }
        )
    return requests


def _build_date_header_style_requests(
    sheet_id: int,
    *,
    start_col: int,
    end_col: int,
) -> list[dict[str, Any]]:
    if end_col < start_col:
        return []

    header_style = {
        "backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
        "horizontalAlignment": "CENTER",
        "textFormat": {
            "fontFamily": "Montserrat",
            "fontSize": 9,
            "italic": True,
            "bold": False,
        },
    }

    return [
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 1,
                    "endRowIndex": 2,
                    "startColumnIndex": start_col - 1,
                    "endColumnIndex": end_col,
                },
                "cell": {"userEnteredFormat": header_style},
                "fields": (
                    "userEnteredFormat.backgroundColor,"
                    "userEnteredFormat.horizontalAlignment,"
                    "userEnteredFormat.textFormat"
                ),
            }
        },
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 2,
                    "endRowIndex": 3,
                    "startColumnIndex": start_col - 1,
                    "endColumnIndex": end_col,
                },
                "cell": {"userEnteredFormat": header_style},
                "fields": (
                    "userEnteredFormat.backgroundColor,"
                    "userEnteredFormat.horizontalAlignment,"
                    "userEnteredFormat.textFormat"
                ),
            }
        },
    ]


async def _apply_requests(
    service,
    spreadsheet_id: str,
    requests: list[dict[str, Any]],
    label: str,
) -> None:
    if not requests:
        logger.info(f"{label}: nothing to apply")
        return
    total_chunks = (len(requests) + REQUEST_CHUNK - 1) // REQUEST_CHUNK
    for chunk_index, start in enumerate(range(0, len(requests), REQUEST_CHUNK), start=1):
        chunk = requests[start : start + REQUEST_CHUNK]
        await _run_sync(
            service.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"requests": chunk},
            ).execute
        )
        logger.info(f"{label}: requests {start + 1}-{start + len(chunk)} ({chunk_index}/{total_chunks})")


async def _write_static_header(service, spreadsheet_id: str, title: str, template: dict[str, Any]) -> None:
    values = template.get("values", [])
    data = [
        {"range": f"'{title}'!A1", "values": [[values[0][0]]]},
        {"range": f"'{title}'!B1", "values": [[values[0][1]]]},
        {"range": f"'{title}'!C1", "values": [[values[0][2]]]},
        {"range": f"'{title}'!D1", "values": [[values[0][3]]]},
        {"range": f"'{title}'!E1", "values": [[values[0][4]]]},
        {"range": f"'{title}'!F1", "values": [[values[0][5]]]},
        {"range": f"'{title}'!G1", "values": [[values[0][6]]]},
        {"range": f"'{title}'!F3", "values": [[values[2][5]]]},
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
        {"range": f"'{title}'!B1", "values": [[values[0][1]]]},
        {"range": f"'{title}'!C1", "values": [[values[0][2]]]},
        {"range": f"'{title}'!D1", "values": [[values[0][3]]]},
        {"range": f"'{title}'!E1", "values": [[values[0][4]]]},
        {"range": f"'{title}'!F1", "values": [[values[0][5]]]},
        {"range": f"'{title}'!G1", "values": [[values[0][6]]]},
        {"range": f"'{title}'!F3", "values": [[values[2][5]]]},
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
    as explicit dd.mm dates from ``start_date`` to ``start_date + (max_col-DATE_START_COL)``.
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


def _product_link_formula(nm_id: int | str) -> str:
    return wb_product_link_formula(nm_id)


def _photo_formula(nm_id: int | str) -> str:
    return f'=ЕСЛИОШИБКА(IMAGE("{wb_image_url(nm_id, image_size="c246x328")}");"")'


def _article_display(row: int, article: dict[str, Any]) -> list[Any]:
    nm_id = article.get("nmId") or ""
    return [
        _photo_formula(nm_id),
        str(article.get("vendorCode") or ""),
        _product_link_formula(nm_id),
        str(article.get("subjectName") or ""),
        str(article.get("brandName") or article.get("brand") or ""),
    ]


async def _write_articles(service, spreadsheet_id: str, title: str, articles: list[dict[str, Any]]) -> None:
    if not articles:
        logger.info("Article rows skipped: no articles in PostgreSQL")
        return
    total_chunks = (len(articles) + ARTICLE_ROW_CHUNK - 1) // ARTICLE_ROW_CHUNK
    for chunk_index, start in enumerate(range(0, len(articles), ARTICLE_ROW_CHUNK), start=1):
        chunk = articles[start : start + ARTICLE_ROW_CHUNK]
        start_row = 4 + start
        end_row = start_row + len(chunk) - 1
        values = [_article_display(start_row + idx, article) for idx, article in enumerate(chunk)]
        await _run_sync(
            service.spreadsheets().values().update(
                spreadsheetId=spreadsheet_id,
                range=f"'{title}'!A{start_row}:E{end_row}",
                valueInputOption="USER_ENTERED",
                body={"values": values},
            ).execute
        )
        logger.info(f"Article rows written: {start_row}-{end_row} ({chunk_index}/{total_chunks})")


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


async def _load_daily_drr_matrix(
    spreadsheet_id: str,
    articles: list[dict[str, Any]],
    date_from: date,
    date_to: date,
) -> list[list[Any]]:
    nm_ids = {int(article.get("nmId") or 0) for article in articles if int(article.get("nmId") or 0) > 0}
    if not nm_ids:
        logger.info("Daily DRR matrix: no nmIds to calculate")
        return []

    funnel_rows = await FunnelDbService().get_rows(spreadsheet_id, date_from, date_to)
    ad_rows = await AdCampaignsDbService().get_rows(spreadsheet_id, date_from, date_to)
    logger.info(f"Daily DRR source rows: funnel={len(funnel_rows)}, ads={len(ad_rows)}, nm_ids={len(nm_ids)}")

    order_sum_by_key: dict[tuple[int, str], float] = {}
    ad_spend_by_key: dict[tuple[int, str], float] = {}

    for row in funnel_rows:
        if row.nm_id not in nm_ids:
            continue
        key = (int(row.nm_id), str(row.date))
        order_sum_by_key[key] = order_sum_by_key.get(key, 0.0) + float(row.order_sum or 0.0)

    for row in ad_rows:
        if row.nm_id not in nm_ids:
            continue
        key = (int(row.nm_id), str(row.date))
        ad_spend_by_key[key] = ad_spend_by_key.get(key, 0.0) + float(row.spend or 0.0)

    date_keys = [(date_from + timedelta(days=offset)).isoformat() for offset in range((date_to - date_from).days + 1)]
    matrix: list[list[Any]] = []
    for article in articles:
        nm_id = int(article.get("nmId") or 0)
        row_values: list[Any] = []
        for day_key in date_keys:
            order_sum = order_sum_by_key.get((nm_id, day_key), 0.0)
            if order_sum <= 0:
                row_values.append("-")
                continue
            ad_spend = ad_spend_by_key.get((nm_id, day_key), 0.0)
            row_values.append(round(ad_spend / order_sum, 4))
        matrix.append(row_values)
    return matrix


def _average_from_values(daily_values: list[Any]) -> Any:
    numeric = [float(value) for value in daily_values if isinstance(value, (int, float))]
    if not numeric:
        return "-"
    return round(sum(numeric) / len(numeric), 4)


def _average_sort_key(daily_values: list[Any]) -> float:
    numeric = [float(value) for value in daily_values if isinstance(value, (int, float))]
    if not numeric:
        return -1.0
    return sum(numeric) / len(numeric)


def _sparkline_formula_for_values(row: int, daily_values: list[Any]) -> str:
    """Build a SPARKLINE formula in the РНП-sheet style.

    Uses an A1 range reference (faster to render and matches the РНП sheets
    visually). For DRR the empty/dash days are passed through SPARKLINE's
    own empty-handling: ``"empty"\\"zero"`` paints them as a 0-height bar so
    the timeline stays continuous, and ``"nan"\\"convert"`` keeps text values
    from breaking the chart.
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
    daily_matrix = await _load_daily_drr_matrix(
        spreadsheet_id=spreadsheet_id,
        articles=articles,
        date_from=start_date,
        date_to=today,
    )
    paired = list(zip(articles, daily_matrix, strict=False))
    paired.sort(key=lambda item: _average_sort_key(item[1]), reverse=True)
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
    runtime_state: dict[str, Any] | None = None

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
                mode="drr",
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
    daily_matrix = await _load_daily_drr_matrix(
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
# Two surgical builders that work on top of an already-formatted template:
#   • rebuild_date_range — invoked when 'Дата'!B3:C3 selector changes.
#   • nightly_refresh — invoked nightly to add today's column and reconcile
#     the article list (new active → bottom, inactive → row removed).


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
    """Rewrite the date axis + DRR matrix for a new analytics period.

    Used when the user changes the month/year selector on 'Дата'!B3:C3.

    Logic:
      1. If the sheet does not exist → fall back to a full ``main()`` build.
      2. Reconcile the article list: keep existing active articles in their
         current order, drop inactive, append new active ones at the bottom.
      3. Truncate or extend the grid so it has exactly the columns H..end
         needed for ``date_from..date_to``.
      4. Rewrite H1 (dd.mm.yyyy values for the new period), H2 (weekdays),
         H3 (per-day averages).
      5. Recompute F (sparkline), G (average) and the per-day matrix
         H..end for every article row.

    Header (A:G1, A2:E3) and styling are not touched — the template base
    is assumed to be intact.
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
    daily_matrix = await _load_daily_drr_matrix(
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

    # Reconcile article order.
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

    daily_matrix = await _load_daily_drr_matrix(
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
    parser = argparse.ArgumentParser(description="Build 'Динамика ДРР' from the internal template")
    parser.add_argument("--template-json", default=DEFAULT_TEMPLATE_JSON)
    parser.add_argument("--spreadsheet-id", default=settings.master_template_spreadsheet_id or "")
    args = parser.parse_args()
    asyncio.run(main(args.template_json, args.spreadsheet_id))
