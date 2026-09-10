from __future__ import annotations

import argparse
import asyncio
import copy
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from sqlalchemy import func, select

from config import settings
from database.models import FunnelDaily, ManualInputValue, WarehouseSnapshot
from database.session import get_session
from services.sheets.auth import get_sheets_service
from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.storage.funnel_db import FunnelDbService
from services.wildberries.images import wb_product_link_formula
from utils.date_utils import msk_today
from scripts.build_drr_dynamics_sheet import (
    _add_sheet,
    _cell_a1,
    _col_letter,
    _load_template,
    _run_sync,
)


DEFAULT_TEMPLATE_JSON = str(Path(__file__).resolve().parents[1] / "templates" / "warehouse_accounting_template.json.gz")
TITLE = "Складской учет"

STATIC_ROW_COUNT = 7
DATA_START_ROW = 8
ROWS_PER_ARTICLE = 3
STATIC_LEFT_WIDTH = 10
DATE_START_COL = 11
LOOKBACK_SALES_DAYS = 14
REQUEST_CHUNK = 1000
DEFAULT_SPREADSHEET_ID = settings.master_template_spreadsheet_id

_FIELD_OWN_STOCK = "Остаток на своем складе/ФФ"
_WAREHOUSE_OWN_STOCK_ENTITY = "warehouse_accounting_stock"
_WAREHOUSE_OWN_STOCK_FIELD = "own_stock"
_WAREHOUSE_NO_SIZE = "__no_size__"
TOTAL_WAREHOUSE_NAME = "Всего находится на складах"
TO_CUSTOMER_WAREHOUSE_NAME = "В пути до получателей"
RETURN_WAREHOUSE_NAME = "В пути возвраты на склад WB"
# Synthetic name we now persist into warehouse_snapshot to keep a
# history of FBS (seller-warehouse) totals. See
# services/storage/warehouses_sync.py. We must skip rows with this
# name when aggregating WB-warehouse stock — the live FBS number is
# added separately via `article.fbs_stock` further down.
FBS_WAREHOUSE_NAME = "FBS (свой склад)"
_WEEKDAYS_RU = [
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
]
_SIGNAL_COLORS: dict[str, dict[str, float]] = {
    "Дефицит": {"red": 0.956, "green": 0.8, "blue": 0.8},
    "Баланс": {"red": 0.851, "green": 0.918, "blue": 0.827},
    "Профицит": {"red": 1.0, "green": 0.949, "blue": 0.8},
}


@dataclass(slots=True)
class ArticleRecord:
    nm_id: int
    vendor_code: str
    cluster: str
    brand: str
    category: str
    fbs_stock: int = 0          # WB FBS API — counted in total stock
    cost_per_unit: float = 0.0
    profit_sort: float = 0.0
    units_per_box: float = 0.0
    supplier_delivery_days: float = 0.0
    wb_delivery_days: float = 0.0
    decision_days: float = 0.0


@dataclass(slots=True)
class VariantRecord:
    nm_id: int
    label: str
    sort_key: tuple[int, float, str]


@dataclass(slots=True)
class StockBlockRecord:
    article: ArticleRecord
    size_label: str


@dataclass(slots=True)
class ArticleBlockMeta:
    start_row: int
    detail_count: int
    signal: str = ""


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _number(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").replace(" ", "").replace(",", ".").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in {"false", "ложь", "нет", "0"}:
        return False
    return True


def _variant_label(size: Any, tech_size: Any, barcode: Any) -> str:
    del barcode
    for value in (size, tech_size):
        text = str(value or "").strip()
        if text and text not in {"0", "0000"}:
            return text
    return ""


def _variant_sort_key(label: str) -> tuple[int, float, str]:
    text = str(label or "").strip()
    order = {
        "XXS": 1,
        "XS": 2,
        "S": 3,
        "M": 4,
        "L": 5,
        "XL": 6,
        "XXL": 7,
        "2XL": 7,
        "XXXL": 8,
        "3XL": 8,
        "4XL": 9,
        "5XL": 10,
        "6XL": 11,
    }
    upper = text.upper().replace(" ", "")
    if upper in order:
        return (0, float(order[upper]), upper)
    normalized = text.replace(",", ".")
    try:
        return (1, float(normalized), text)
    except ValueError:
        return (2, 0.0, text.casefold())


def _warehouse_own_stock_key(vendor_code: str, size_label: str) -> str:
    vendor = str(vendor_code or "").strip()
    size = str(size_label or "").strip() or _WAREHOUSE_NO_SIZE
    return f"{vendor}|size:{size}" if vendor else ""


def _date_display(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def _image_url(nm_id: int) -> str:
    from services.wildberries.images import wb_image_url

    return wb_image_url(nm_id, image_size="c246x328")


def _photo_formula(nm_id: int) -> str:
    return f'=ЕСЛИОШИБКА(IMAGE("{_image_url(nm_id)}";1);"")'


def _product_link_formula(nm_id: int) -> str:
    return wb_product_link_formula(nm_id)


def _sparkline_formula(row: int, first_col: int, last_col: int) -> str:
    """Build a SPARKLINE formula in the РНП-sheet style (matches
    Динамика ДРР / СПП / Рекламные расходы)."""
    if last_col < first_col:
        return ""
    start = _cell_a1(row, first_col)
    end = _cell_a1(row, last_col)
    filtered = f"FILTER({start}:{end};ЕЧИСЛО({start}:{end});{start}:{end}<>0)"
    return (
        f'=ЕСЛИОШИБКА(SPARKLINE({filtered};'
        f'{{"charttype"\\"column";"color"\\"#2F6BFF";"highcolor"\\"#0B5394";'
        f'"lowcolor"\\"#9AA0A6";"empty"\\"zero";"nan"\\"convert";'
        f'"ymin"\\0;"axis"\\ИСТИНА;"axiscolor"\\"#BDBDBD"}});"")'
    )


async def _read_article_state(service, spreadsheet_id: str) -> dict[int, dict[str, Any]]:
    try:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range="'Мои товары'!A4:P",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
        rows = result.get("values", [])
        layout = "new"
    except Exception as exc:
        try:
            result = await _run_sync(
                service.spreadsheets().values().get(
                    spreadsheetId=spreadsheet_id,
                    range="'Артикулы'!A2:H",
                    valueRenderOption="UNFORMATTED_VALUE",
                ).execute
            )
            rows = result.get("values", [])
            layout = "old"
        except Exception:
            logger.warning(f"Cannot read article registry sheet, using DB metadata only: {exc}")
            return {}

    state: dict[int, dict[str, Any]] = {}
    for row in rows:
        if layout == "new":
            try:
                nm_id = int(row[7]) if len(row) > 7 and str(row[7]).strip() else 0
            except (TypeError, ValueError):
                nm_id = 0
            groups = [str(row[idx]).strip() for idx in (4, 5, 6) if len(row) > idx and str(row[idx]).strip()]
            brand = str(row[2]).strip() if len(row) > 2 else ""
            vendor_code = str(row[12]).strip() if len(row) > 12 else ""
            active = _bool_value(row[15]) if len(row) > 15 else True
            cost = _number(row[14]) if len(row) > 14 else 0.0
            units_per_box = _number(row[8]) if len(row) > 8 else 0.0
            supplier_delivery_days = _number(row[9]) if len(row) > 9 else 0.0
            wb_delivery_days = _number(row[10]) if len(row) > 10 else 0.0
            decision_days = _number(row[11]) if len(row) > 11 else 0.0
        else:
            try:
                nm_id = int(row[4]) if len(row) > 4 and str(row[4]).strip() else 0
            except (TypeError, ValueError):
                nm_id = 0
            groups = [str(row[idx]).strip() for idx in (1, 2, 3) if len(row) > idx and str(row[idx]).strip()]
            brand = str(row[0]).strip() if row else ""
            vendor_code = str(row[5]).strip() if len(row) > 5 else ""
            active = _bool_value(row[6]) if len(row) > 6 else True
            cost = _number(row[7]) if len(row) > 7 else 0.0
            units_per_box = 0.0
            supplier_delivery_days = 0.0
            wb_delivery_days = 0.0
            decision_days = 0.0
        if nm_id <= 0:
            continue
        state[nm_id] = {
            "brand": brand,
            "cluster": groups[0] if groups else "",
            "vendor_code": vendor_code,
            "active": active,
            "cost": cost,
            "units_per_box": units_per_box,
            "supplier_delivery_days": supplier_delivery_days,
            "wb_delivery_days": wb_delivery_days,
            "decision_days": decision_days,
        }
    return state


async def _load_latest_manual_own_stock(spreadsheet_id: str, date_to: date) -> dict[str, int]:
    async with get_session() as session:
        result = await session.execute(
            select(ManualInputValue)
            .where(
                ManualInputValue.spreadsheet_id == spreadsheet_id,
                ManualInputValue.entity_type == _WAREHOUSE_OWN_STOCK_ENTITY,
                ManualInputValue.field_key == _WAREHOUSE_OWN_STOCK_FIELD,
                ManualInputValue.report_date <= date_to,
            )
            .order_by(
                ManualInputValue.entity_key.asc(),
                ManualInputValue.report_date.desc(),
                ManualInputValue.id.desc(),
            )
        )
        rows = list(result.scalars().all())

    values: dict[str, int] = {}
    for row in rows:
        if row.entity_key in values:
            continue
        try:
            raw = json.loads(row.value_json)
        except Exception:
            raw = row.value_json
        values[row.entity_key] = int(round(_number(raw)))
    return values


async def _read_supply_plan_speed_by_vendor(
    service,
    spreadsheet_id: str,
) -> dict[str, float]:
    try:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range="'План поставок'!B16:BC",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
    except Exception as exc:
        logger.info(f"{TITLE}: cannot read supply plan speeds ({exc})")
        return {}

    rows = result.get("values", []) or []
    speeds: dict[str, float] = {}
    for row in rows:
        vendor_code = str(row[0]).strip() if len(row) > 0 else ""
        if not vendor_code:
            continue
        speed = _number(row[53]) if len(row) > 53 else 0.0
        speeds[vendor_code] = speed
    return speeds


async def _read_date_and_existing_sheet_values_state(
    service,
    spreadsheet_id: str,
) -> dict[str, Any]:
    """Read current sheet values state in one request.

    Returns:
      • last_data_row from used vendor rows in column B
      • existing_date_count from the date header row
      • selected start date from sheet 'Дата'
    """
    try:
        result = await _run_sync(
            service.spreadsheets().values().batchGet(
                spreadsheetId=spreadsheet_id,
                ranges=[
                    "'Дата'!B2",
                    "'Дата'!B3:C3",
                    f"'{TITLE}'!B{DATA_START_ROW}:I",
                    f"'{TITLE}'!{_col_letter(DATE_START_COL)}5:ZZ5",
                ],
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
    except Exception as exc:
        logger.info(f"{TITLE}: cannot read date/existing sheet values state ({exc})")
        return {
            "start_date": msk_today() - timedelta(days=30),
            "last_data_row": DATA_START_ROW - 1,
            "existing_date_count": 0,
        }

    ranges = result.get("valueRanges", []) or []
    b2_rows = ranges[0].get("values", []) if len(ranges) > 0 else []
    b3c3_rows = ranges[1].get("values", []) if len(ranges) > 1 else []
    data_rows = ranges[2].get("values", []) if len(ranges) > 2 else []
    date_row = (ranges[3].get("values", []) or [[]])[0] if len(ranges) > 3 else []
    months_ru = {
        "январь": 1, "февраль": 2, "март": 3, "апрель": 4,
        "май": 5, "июнь": 6, "июль": 7, "август": 8,
        "сентябрь": 9, "октябрь": 10, "ноябрь": 11, "декабрь": 12,
    }

    def _parse_text_or_serial(value: Any) -> date | None:
        text = str(value or "").strip()
        if not text:
            return None
        for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        try:
            serial = int(float(text))
            return date(1899, 12, 30) + timedelta(days=serial)
        except (ValueError, OverflowError):
            return None

    b2_text = b2_rows[0][0] if b2_rows and b2_rows[0] else ""
    base_date = _parse_text_or_serial(b2_text) or (msk_today() - timedelta(days=30))
    b3c3 = b3c3_rows[0] if b3c3_rows and b3c3_rows[0] else []
    month_str = str(b3c3[0]).strip().lower() if len(b3c3) > 0 else ""
    year_str = str(b3c3[1]).strip() if len(b3c3) > 1 else ""
    selected_month = months_ru.get(month_str)
    try:
        selected_year = int(year_str)
    except (ValueError, TypeError):
        selected_year = None
    if selected_month and selected_year:
        if selected_year == base_date.year and selected_month == base_date.month:
            chosen = base_date
        else:
            chosen = date(selected_year, selected_month, 1)
    else:
        chosen = base_date
    if chosen < base_date:
        chosen = base_date
    return {
        "start_date": chosen,
        "last_data_row": DATA_START_ROW - 1 + len(data_rows),
        "existing_date_count": sum(1 for value in date_row if str(value).strip()),
    }


def _default_growth_format_state() -> dict[str, Any]:
    template = _load_template(DEFAULT_TEMPLATE_JSON)
    return {
        "row_px": {
            8: _template_row_height_px(template, 8),
            9: _template_row_height_px(template, 9),
            10: _template_row_height_px(template, 10),
            11: _template_row_height_px(template, 11),
        },
        "col_px": 90,
    }


async def _read_sheet_meta_state(
    service,
    spreadsheet_id: str,
    title: str,
    *,
    existing_active_col_count: int | None = None,
) -> dict[str, Any]:
    ranges: list[str] = []
    if existing_active_col_count is not None:
        source_col = max(DATE_START_COL, existing_active_col_count)
        source_col_letter = _col_letter(source_col)
        ranges = [
            f"'{TITLE}'!A8:A11",
            f"'{TITLE}'!{source_col_letter}1:{source_col_letter}1",
        ]
    meta = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            ranges=ranges or None,
            includeGridData=bool(ranges),
            fields=(
                "sheets(properties(sheetId,title,gridProperties),"
                "rowGroups(range(startIndex,endIndex,dimension),depth),"
                "conditionalFormats(ranges,booleanRule),"
                "data(startRow,startColumn,rowMetadata.pixelSize,columnMetadata.pixelSize))"
            ),
        ).execute
    )
    result: dict[str, Any] = {
        "sheet_id": None,
        "grid_row_count": 0,
        "grid_col_count": 0,
        "row_groups": [],
        "conditional_formats": [],
        "growth_state": _default_growth_format_state(),
    }
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        if str(props.get("title") or "") != title:
            continue
        result["sheet_id"] = int(props.get("sheetId") or 0)
        gp = props.get("gridProperties") or {}
        result["grid_row_count"] = int(gp.get("rowCount") or 0)
        result["grid_col_count"] = int(gp.get("columnCount") or 0)
        result["row_groups"] = sheet.get("rowGroups", []) or []
        result["conditional_formats"] = sheet.get("conditionalFormats", []) or []
        growth_state = result["growth_state"]
        if ranges:
            for data in sheet.get("data", []):
                start_row = int(data.get("startRow", 0) or 0)
                start_col = int(data.get("startColumn", 0) or 0)
                row_meta = data.get("rowMetadata", []) or []
                col_meta = data.get("columnMetadata", []) or []
                if start_row == 7 and start_col == 0 and row_meta:
                    for idx, meta_row in enumerate(row_meta[:4], start=8):
                        if meta_row.get("pixelSize") is not None:
                            growth_state["row_px"][idx] = int(meta_row["pixelSize"])
                if (
                    existing_active_col_count is not None
                    and start_col == max(DATE_START_COL, existing_active_col_count) - 1
                    and col_meta
                ):
                    growth_state["col_px"] = int(col_meta[0].get("pixelSize") or growth_state["col_px"])
        break
    return result


async def _prepare_sheet_for_refresh_template_safe(
    service,
    spreadsheet_id: str,
    title: str,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
    existing_active_col_count: int | None = None,
) -> tuple[int, bool, int, int, dict[str, Any]]:
    """Template-aware variant of ``_prepare_sheet_for_refresh``.

    Differences from the drr_dynamics version:
      • Does NOT call ``_reset_sheet_for_refresh`` — that wipes ALL merges,
        rowGroups, columnGroups and conditionalFormats from the entire
        sheet, including the ones that come from the template (D, G, J
        column groups, header band merges, header fill rules, etc.).
      • Only unmerges the data area (A8:J{active_row_count}) so we can
        safely re-create per-article merges.
      • Resizes grid to fit articles, but never shrinks below the template
        column count to keep the static header columns intact.
    """
    structure_state = await _read_sheet_meta_state(
        service,
        spreadsheet_id,
        title,
        existing_active_col_count=existing_active_col_count,
    )
    sheet_id = structure_state.get("sheet_id")
    if sheet_id is None:
        sheet_id = await _add_sheet(
            service,
            spreadsheet_id,
            title,
            template,
            active_row_count=active_row_count,
            active_col_count=active_col_count,
        )
        return sheet_id, True, active_row_count, active_col_count, {
            "grid_row_count": active_row_count,
            "grid_col_count": active_col_count,
            "row_groups": [],
            "conditional_formats": [],
        }

    actual_rows = int(structure_state["grid_row_count"] or 0)
    last_data_col = min(10, max(active_col_count, 10))
    end_row = max(active_row_count, actual_rows)
    requests: list[dict[str, Any]] = []
    if last_data_col >= 1 and end_row >= DATA_START_ROW:
        requests.append(
            {
                "unmergeCells": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": DATA_START_ROW - 1,
                        "endRowIndex": end_row,
                        "startColumnIndex": 0,
                        "endColumnIndex": last_data_col,
                    }
                }
            }
        )

    target_groups: list[dict[str, Any]] = []
    for group in structure_state.get("row_groups", []) or []:
        range_obj = group.get("range") or {}
        start_index = int(range_obj.get("startIndex", -1))
        end_index = int(range_obj.get("endIndex", -1))
        if start_index < 0 or end_index <= start_index:
            continue
        if end_index <= STATIC_ROW_COUNT:
            continue
        target_groups.append(
            {
                "depth": int(group.get("depth", 0) or 0),
                "range": {
                    "sheetId": sheet_id,
                    "dimension": "ROWS",
                    "startIndex": start_index,
                    "endIndex": end_index,
                },
            }
        )
    target_groups.sort(key=lambda g: g["depth"], reverse=True)
    requests.extend(
        {"deleteDimensionGroup": {"range": item["range"]}}
        for item in target_groups
    )
    if target_groups:
        logger.info(f"{TITLE}: removed {len(target_groups)} stale row group(s) before rebuild")

    # Don't shrink below the template's static column count; date columns
    # may grow, but the static header is fixed.
    template_cols = max(STATIC_LEFT_WIDTH, int(template.get("max_col", STATIC_LEFT_WIDTH)))
    target_cols = max(active_col_count, template_cols)
    requests.append(
        {
            "updateSheetProperties": {
                "properties": {
                    "sheetId": sheet_id,
                    "gridProperties": {
                        "rowCount": active_row_count,
                        "columnCount": target_cols,
                        "frozenRowCount": min(int(template.get("frozen_rows", 0)), active_row_count),
                        "frozenColumnCount": min(int(template.get("frozen_cols", 0)), target_cols),
                    },
                },
                "fields": (
                    "gridProperties.rowCount,"
                    "gridProperties.columnCount,"
                    "gridProperties.frozenRowCount,"
                    "gridProperties.frozenColumnCount"
                ),
            }
        }
    )
    await _apply_requests(service, spreadsheet_id, requests, f"{TITLE}: prepare")
    logger.info(f"{title}: reused existing sheet (sheetId={sheet_id})")
    return sheet_id, False, active_row_count, target_cols, structure_state


async def _load_fbs_stocks_by_nm(spreadsheet_id: str) -> dict[int, int]:
    """Fetch FBS (seller-warehouse) stocks for the given spreadsheet's articles.

    Source of barcode→nm_id map: ``warehouse_snapshots`` (every article that
    has appeared on a WB warehouse has a barcode here, and the table also
    captures FBS-only items via the regular nightly sync — even items that
    never lived on FBO have at least one barcode).

    The WB Marketplace ``/api/v3/stocks/{warehouseId}`` endpoint accepts
    ``{"skus": [barcode...]}`` (despite legacy docs that mention ``chrtIds``)
    and returns ``{sku, chrtId, amount}`` entries. We aggregate ``amount``
    per ``nm_id`` via the barcode map.

    Returns ``{}`` on any error (FBS is best-effort additive data).
    """
    try:
        from services.wildberries.seller_stocks import SellerStocksService
        from sqlalchemy import distinct

        async with get_session() as session:
            barcode_result = await session.execute(
                select(
                    distinct(WarehouseSnapshot.barcode),
                    WarehouseSnapshot.nm_id,
                ).where(
                    WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                    WarehouseSnapshot.barcode != "",
                    WarehouseSnapshot.nm_id > 0,
                )
            )
            barcode_to_nm: dict[str, int] = {}
            for barcode, nm_id in barcode_result.all():
                barcode = str(barcode).strip()
                if not barcode:
                    continue
                # Multiple snapshots may report the same barcode; first wins
                # (they should all map to the same nm_id by definition).
                barcode_to_nm.setdefault(barcode, int(nm_id))

        if not barcode_to_nm:
            logger.info(f"{TITLE}: no barcode→nm_id map, FBS stocks skipped")
            return {}

        api_key = settings.wb_test_api_key
        if not api_key:
            logger.info(f"{TITLE}: no WB API key configured, FBS stocks skipped")
            return {}

        fbs_svc = SellerStocksService(api_key=api_key, max_retry_wait_seconds=30)
        return await fbs_svc.get_stocks_by_nm(barcode_to_nm)
    except Exception as exc:
        logger.warning(f"{TITLE}: FBS stocks fetch failed: {exc}")
        return {}


async def _load_article_records(
    service,
    spreadsheet_id: str,
    date_to: date,
    *,
    fbs_stocks_by_nm: dict[int, int] | None = None,
) -> list[ArticleRecord]:
    """Load article metadata + per-article FBS / own-stock numbers.

    The manual J column is persisted separately in ManualInputValue under
    a warehouse-specific `vendor+size` key and is applied later per block.
    """
    article_state = await _read_article_state(service, spreadsheet_id)
    fbs_stocks_by_nm = fbs_stocks_by_nm or {}
    funnel_articles = await FunnelDbService().get_unique_articles(spreadsheet_id)
    funnel_by_nm = {int(article.get("nmId") or 0): article for article in funnel_articles}

    records_by_nm: dict[int, ArticleRecord] = {}
    if article_state:
        for nm_id, state in article_state.items():
            if not state.get("active", True):
                continue
            article = funnel_by_nm.get(nm_id, {})
            records_by_nm[nm_id] = ArticleRecord(
                nm_id=nm_id,
                vendor_code=str(state.get("vendor_code") or article.get("vendorCode") or "").strip(),
                cluster=str(state.get("cluster") or "").strip(),
                brand=str(state.get("brand") or article.get("brandName") or "").strip(),
                category=str(article.get("subjectName") or "").strip(),
                cost_per_unit=float(state.get("cost") or 0.0),
                units_per_box=float(state.get("units_per_box") or 0.0),
                supplier_delivery_days=float(state.get("supplier_delivery_days") or 0.0),
                wb_delivery_days=float(state.get("wb_delivery_days") or 0.0),
                decision_days=float(state.get("decision_days") or 0.0),
            )
    else:
        for article in funnel_articles:
            nm_id = int(article.get("nmId") or 0)
            if nm_id <= 0:
                continue
            records_by_nm[nm_id] = ArticleRecord(
                nm_id=nm_id,
                vendor_code=str(article.get("vendorCode") or "").strip(),
                cluster="",
                brand=str(article.get("brandName") or "").strip(),
                category=str(article.get("subjectName") or "").strip(),
            )

    async with get_session() as session:
        warehouse_result = await session.execute(
            select(WarehouseSnapshot)
            .where(WarehouseSnapshot.spreadsheet_id == spreadsheet_id)
            .order_by(
                WarehouseSnapshot.nm_id.asc(),
                WarehouseSnapshot.report_date.desc(),
                WarehouseSnapshot.id.desc(),
            )
            .distinct(WarehouseSnapshot.nm_id)
        )
        warehouse_models = list(warehouse_result.scalars().all())

    for row in warehouse_models:
        if article_state and row.nm_id not in records_by_nm:
            continue
        record = records_by_nm.setdefault(row.nm_id, ArticleRecord(nm_id=row.nm_id, vendor_code="", cluster="", brand="", category=""))
        record.vendor_code = record.vendor_code or row.vendor_code or row.sa
        record.brand = record.brand or row.brand
        record.category = record.category or row.subject_name

    records: list[ArticleRecord] = []
    for nm_id, record in records_by_nm.items():
        state = article_state.get(nm_id, {})
        record.vendor_code = str(state.get("vendor_code") or record.vendor_code or "").strip()
        record.brand = str(state.get("brand") or record.brand or "").strip()
        record.cluster = str(state.get("cluster") or record.cluster or record.category or "").strip()
        record.fbs_stock = int(fbs_stocks_by_nm.get(nm_id, 0))
        record.cost_per_unit = float(state.get("cost") or record.cost_per_unit or 0.0)
        record.units_per_box = float(state.get("units_per_box") or record.units_per_box or 0.0)
        record.supplier_delivery_days = float(state.get("supplier_delivery_days") or record.supplier_delivery_days or 0.0)
        record.wb_delivery_days = float(state.get("wb_delivery_days") or record.wb_delivery_days or 0.0)
        record.decision_days = float(state.get("decision_days") or record.decision_days or 0.0)
        records.append(record)
    return records


async def _get_latest_inventory_date(spreadsheet_id: str) -> date | None:
    async with get_session() as session:
        warehouse_result = await session.execute(
            select(func.max(WarehouseSnapshot.report_date)).where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id
            )
        )
        funnel_result = await session.execute(
            select(func.max(FunnelDaily.report_date)).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id
            )
        )
        dates = [
            warehouse_result.scalar_one_or_none(),
            funnel_result.scalar_one_or_none(),
        ]
    if dates[0] is not None:
        return dates[0]
    dates = [value for value in dates if value is not None]
    return max(dates) if dates else None


async def _load_inventory_sources(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> tuple[
    dict[tuple[int, date], int],
    dict[tuple[int, date], int],
    dict[tuple[int, str, date], int],
    dict[tuple[int, str, date], int],
    dict[int, list[VariantRecord]],
    dict[tuple[int, date], int],
    set[date],
    dict[int, dict[date, int]],
]:
    sales_from = date_from - timedelta(days=LOOKBACK_SALES_DAYS - 1)
    wb_stock_by_key: dict[tuple[int, date], int] = defaultdict(int)
    fbo_return_by_key: dict[tuple[int, date], int] = defaultdict(int)
    variant_stock_by_key: dict[tuple[int, str, date], int] = defaultdict(int)
    variant_return_by_key: dict[tuple[int, str, date], int] = defaultdict(int)
    variant_labels_by_nm: dict[int, dict[str, tuple[int, float, str]]] = defaultdict(dict)
    sales_by_key: dict[tuple[int, date], int] = defaultdict(int)
    # Persisted FBS history per nm_id × date — populated from rows
    # whose warehouse_name == FBS_WAREHOUSE_NAME.
    fbs_history_by_key: dict[int, dict[date, int]] = defaultdict(dict)

    async with get_session() as session:
        warehouse_result = await session.execute(
            select(WarehouseSnapshot).where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                WarehouseSnapshot.report_date >= date_from,
                WarehouseSnapshot.report_date <= date_to,
            )
        )
        funnel_result = await session.execute(
            select(FunnelDaily.report_date, FunnelDaily.nm_id, FunnelDaily.buyout_count).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date >= sales_from,
                FunnelDaily.report_date <= date_to,
            )
        )
        warehouse_rows = list(warehouse_result.scalars().all())
        funnel_rows = funnel_result.all()

    for row in warehouse_rows:
        nm_id = int(row.nm_id)
        quantity = int(row.quantity or 0)
        warehouse_name = str(row.warehouse_name or "").strip()
        label = _variant_label(row.size, row.tech_size, row.barcode)
        if warehouse_name == RETURN_WAREHOUSE_NAME:
            fbo_return_by_key[(nm_id, row.report_date)] += quantity
            if label:
                variant_return_by_key[(nm_id, label, row.report_date)] += quantity
            continue
        if warehouse_name in {TOTAL_WAREHOUSE_NAME, TO_CUSTOMER_WAREHOUSE_NAME}:
            continue
        if warehouse_name == FBS_WAREHOUSE_NAME:
            # Track the persisted FBS history so the rebuild can use
            # actual past values instead of repeating today's live total
            # for every day in the period.
            fbs_history_by_key[nm_id][row.report_date] = (
                fbs_history_by_key[nm_id].get(row.report_date, 0) + quantity
            )
            continue

        wb_stock_by_key[(nm_id, row.report_date)] += quantity
        if label:
            variant_stock_by_key[(nm_id, label, row.report_date)] += quantity
            variant_labels_by_nm[nm_id][label] = _variant_sort_key(label)

    for report_date, nm_id, buyout_count in funnel_rows:
        if not report_date or not nm_id:
            continue
        sales_by_key[(int(nm_id), report_date)] += int(buyout_count or 0)

    warehouse_dates = {row.report_date for row in warehouse_rows}
    variants_by_nm = {
        nm_id: [
            VariantRecord(nm_id=nm_id, label=label, sort_key=sort_key)
            for label, sort_key in sorted(labels.items(), key=lambda item: item[1])
        ]
        for nm_id, labels in variant_labels_by_nm.items()
    }
    return (
        dict(wb_stock_by_key),
        dict(fbo_return_by_key),
        dict(variant_stock_by_key),
        dict(variant_return_by_key),
        variants_by_nm,
        dict(sales_by_key),
        warehouse_dates,
        {nm: dict(by_day) for nm, by_day in fbs_history_by_key.items()},
    )


async def _load_profit_sort_values(
    spreadsheet_id: str,
    articles: list[ArticleRecord],
    date_from: date,
    date_to: date,
) -> dict[int, float]:
    cost_by_nm = {article.nm_id: float(article.cost_per_unit or 0.0) for article in articles}
    if not cost_by_nm:
        return {}

    profit_by_nm: dict[int, float] = defaultdict(float)
    async with get_session() as session:
        result = await session.execute(
            select(FunnelDaily).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date >= date_from,
                FunnelDaily.report_date <= date_to,
                FunnelDaily.nm_id.in_(list(cost_by_nm)),
            )
        )
        rows = list(result.scalars().all())

    for row in rows:
        nm_id = int(row.nm_id or 0)
        buyout_sum = float(row.buyout_sum or 0.0)
        buyouts = int(row.buyout_count or 0)
        profit_by_nm[nm_id] += buyout_sum - buyouts * cost_by_nm.get(nm_id, 0.0)
    return {nm_id: round(value, 2) for nm_id, value in profit_by_nm.items()}


def _average_sales(
    sales_by_key: dict[tuple[int, date], int],
    nm_id: int,
    day: date,
) -> float:
    start = day - timedelta(days=LOOKBACK_SALES_DAYS - 1)
    total = 0
    for offset in range(LOOKBACK_SALES_DAYS):
        total += int(sales_by_key.get((nm_id, start + timedelta(days=offset)), 0))
    return total / LOOKBACK_SALES_DAYS


def _turnover_value(stock: int, avg_sales: float) -> Any:
    if stock <= 0 or avg_sales <= 0:
        return "0"
    return f"{_turnover_days_int(stock, avg_sales)} дней"


def _turnover_days_int(stock: int, avg_sales: float) -> int:
    if stock <= 0 or avg_sales <= 0:
        return 0
    return int(math.ceil(stock / avg_sales))


def _supply_plan_speed_expr(stock_row_number: int) -> str:
    return (
        f'СУММЕСЛИ(\'План поставок\'!$B:$B;$B{stock_row_number};\'План поставок\'!$BC:$BC)'
    )


def _turnover_formula(stock_cell_ref: str, stock_row_number: int) -> str:
    speed_expr = _supply_plan_speed_expr(stock_row_number)
    return (
        f'=ЕСЛИОШИБКА('
        f'ЕСЛИ(ИЛИ({stock_cell_ref}<=0;{speed_expr}<=0);"0";ОКРУГЛВВЕРХ({stock_cell_ref}/{speed_expr};0)&" дней")'
        f';"0")'
    )


def _signal_formula(
    latest_stock_cell_ref: str,
    turnover_cell_ref: str,
    *,
    min_days: float,
    surplus_days: float,
) -> str:
    min_days_text = str(float(min_days)).replace(".", ",")
    surplus_days_text = str(float(surplus_days)).replace(".", ",")
    turnover_days_expr = f'ЗНАЧЕН(ПОДСТАВИТЬ({turnover_cell_ref};" дней";""))'
    return (
        f'=ЕСЛИ('
        f'{latest_stock_cell_ref}<=0;"Дефицит";'
        f'ЕСЛИ({turnover_cell_ref}="-";"Профицит";'
        f'ЕСЛИОШИБКА('
        f'ЕСЛИ({turnover_days_expr}<{min_days_text};"Дефицит";'
        f'ЕСЛИ({turnover_days_expr}>{surplus_days_text};"Профицит";"Баланс"));"Баланс")))'
    )


def _signal(total_stock: int, avg_sales: float) -> str:
    if total_stock <= 0:
        return "Дефицит"
    if avg_sales <= 0:
        return "Профицит"
    days = total_stock / avg_sales
    if days < 10:
        return "Дефицит"
    if days > 120:
        return "Профицит"
    return "Баланс"


def _article_supply_days(article: ArticleRecord) -> float:
    return float(article.decision_days or 0.0) + float(article.supplier_delivery_days or 0.0) + float(article.wb_delivery_days or 0.0)


def _signal_for_article(article: ArticleRecord, total_stock: int, avg_sales: float) -> str:
    if total_stock <= 0:
        return "Дефицит"
    if avg_sales <= 0:
        return "Профицит"
    stock_days = total_stock / avg_sales
    min_days = max(10.0, _article_supply_days(article))
    surplus_days = max(120.0, min_days * 3)
    if stock_days < min_days:
        return "Дефицит"
    if stock_days > surplus_days:
        return "Профицит"
    return "Баланс"


def _signal_for_supply_speed(article: ArticleRecord, total_stock: int, supply_speed: float) -> str:
    if total_stock <= 0:
        return "Дефицит"
    if supply_speed <= 0:
        return "Профицит"
    stock_days = total_stock / supply_speed
    min_days = max(10.0, _article_supply_days(article))
    surplus_days = max(120.0, min_days * 3)
    if stock_days < min_days:
        return "Дефицит"
    if stock_days > surplus_days:
        return "Профицит"
    return "Баланс"


def _article_sort_key(
    article: ArticleRecord,
    signal: str,
    total_stock: int,
    avg_sales: float,
) -> tuple[int, float, str]:
    signal_rank = {
        "Дефицит": 0,
        "Баланс": 1,
        "Профицит": 2,
    }.get(str(signal or "").strip(), 3)
    days = _turnover_days_int(max(total_stock, 0), avg_sales)
    return (days, signal_rank, article.vendor_code)


def _build_values(
    template: dict[str, Any],
    articles: list[ArticleRecord],
    dates: list[date],
    wb_stock_by_key: dict[tuple[int, date], int],
    fbo_return_by_key: dict[tuple[int, date], int],
    variant_stock_by_key: dict[tuple[int, str, date], int],
    variant_return_by_key: dict[tuple[int, str, date], int],
    variants_by_nm: dict[int, list[VariantRecord]],
    sales_by_key: dict[tuple[int, date], int],
    warehouse_dates: set[date],
    fbs_history_by_key: dict[int, dict[date, int]],
    supply_plan_speed_by_vendor: dict[str, float],
    own_stock_by_variant_key: dict[str, int],
    active_col_count: int,
) -> tuple[list[list[Any]], list[list[Any]], list[tuple[ArticleRecord, str, int, float]], list[ArticleBlockMeta]]:
    header_width = active_col_count
    header = [
        list(row[:header_width]) + ["" for _ in range(max(0, header_width - len(row)))]
        for row in template.get("values", [])[:STATIC_ROW_COUNT]
    ]
    while len(header) < STATIC_ROW_COUNT:
        header.append(["" for _ in range(header_width)])

    # Clear the legacy AI-summary text that lives in the original template's
    # K1 ("Персональный Аналитик склада AI") and K2 (auto-generated paragraph).
    # The user removed AI from this sheet — keep its cells empty.
    if header_width > DATE_START_COL - 1:
        header[0][DATE_START_COL - 1] = ""
        header[1][DATE_START_COL - 1] = ""

    for idx, day in enumerate(dates):
        col_idx = DATE_START_COL - 1 + idx
        header[4][col_idx] = _date_display(day)
        header[5][col_idx] = _WEEKDAYS_RU[day.weekday()]
        if day in warehouse_dates:
            def _day_fbs(article: ArticleRecord) -> int:
                fbs_for_nm = fbs_history_by_key.get(article.nm_id, {})
                return int(fbs_for_nm.get(day, 0))

            header[6][col_idx] = sum(
                int(wb_stock_by_key.get((article.nm_id, day), 0)) + _day_fbs(article)
                for article in articles
            )
        else:
            header[6][col_idx] = "-"

    rows_with_sort: list[tuple[tuple[float, int, float, str], list[list[Any]], tuple[ArticleRecord, str, int, float]]] = []
    last_date = dates[-1] if dates else msk_today()
    last_col = DATE_START_COL + len(dates) - 1

    for article in articles:
        latest_avg_sales = _average_sales(sales_by_key, article.nm_id, last_date)
        sort_speed = float(supply_plan_speed_by_vendor.get(article.vendor_code, 0.0) or 0.0)

        variant_records = variants_by_nm.get(article.nm_id, [])
        block_records = (
            [StockBlockRecord(article=article, size_label=variant.label) for variant in variant_records]
            if variant_records
            else [StockBlockRecord(article=article, size_label="")]
        )
        fbs_per_day: dict[date, int] = fbs_history_by_key.get(article.nm_id, {})

        for block_record in block_records:
            size_label = block_record.size_label
            latest_stock = (
                int(variant_stock_by_key.get((article.nm_id, size_label, last_date), 0))
                if size_label
                else int(wb_stock_by_key.get((article.nm_id, last_date), 0))
            )
            latest_fbs_stock = int(fbs_per_day.get(last_date, 0)) if not size_label else 0
            total_available = latest_stock + latest_fbs_stock
            signal = _signal_for_supply_speed(article, total_available, sort_speed)

            stock_row = ["" for _ in range(active_col_count)]
            returns_row = ["" for _ in range(active_col_count)]
            turnover_row = ["" for _ in range(active_col_count)]

            stock_row[0] = _photo_formula(article.nm_id)
            stock_row[1] = article.vendor_code
            stock_row[2] = _product_link_formula(article.nm_id)
            stock_row[3] = size_label
            stock_row[4] = article.brand
            stock_row[5] = article.category
            stock_row[7] = signal
            stock_row[8] = "Остатки FBO+FBS"
            stock_row[9] = int(own_stock_by_variant_key.get(_warehouse_own_stock_key(article.vendor_code, size_label), 0))

            returns_row[8] = "В пути обратно на склад"
            turnover_row[8] = "Оборачиваемость (дней)"

            for idx, day in enumerate(dates):
                col_idx = DATE_START_COL - 1 + idx
                if day not in warehouse_dates:
                    stock_row[col_idx] = "-"
                    returns_row[col_idx] = "-"
                    turnover_row[col_idx] = "0"
                    continue

                if size_label:
                    stock = int(variant_stock_by_key.get((article.nm_id, size_label, day), 0))
                    fbo_return_count = int(variant_return_by_key.get((article.nm_id, size_label, day), 0))
                    day_fbs = 0
                else:
                    stock = int(wb_stock_by_key.get((article.nm_id, day), 0))
                    fbo_return_count = int(fbo_return_by_key.get((article.nm_id, day), 0))
                    day_fbs = int(fbs_per_day.get(day, 0))

                stock_with_fbs = stock + day_fbs
                stock_row[col_idx] = stock_with_fbs
                returns_row[col_idx] = fbo_return_count
                turnover_row[col_idx] = _turnover_value(stock_with_fbs, sort_speed)

            rows_with_sort.append(
                (
                    _article_sort_key(article, signal, total_available, sort_speed),
                    [stock_row, returns_row, turnover_row],
                    (article, signal, total_available, latest_avg_sales),
                )
            )

    rows_with_sort.sort(key=lambda item: item[0])

    data_rows: list[list[Any]] = []
    sorted_records: list[tuple[ArticleRecord, str, int, float]] = []
    block_metas: list[ArticleBlockMeta] = []
    current_row = DATA_START_ROW
    for _, block, record in rows_with_sort:
        row_number = current_row
        article = record[0]
        min_days = max(10.0, _article_supply_days(article))
        surplus_days = max(120.0, min_days * 3)
        block[0][7] = record[1]
        if block:
            # Column G is merged across the 3-row block, so only the
            # top-left cell should contain the stock sparkline.
            block[0][6] = _sparkline_formula(row_number, DATE_START_COL, last_col)
        data_rows.extend(block)
        sorted_records.append(record)
        block_metas.append(
            ArticleBlockMeta(
                start_row=row_number,
                detail_count=0,
                signal=record[1],
            )
        )
        current_row += len(block)

    # AI summary header cell (row 2) is no longer auto-filled — the block was
    # removed from the design.
    return header, data_rows, sorted_records, block_metas


def _template_style_for_row(template: dict[str, Any], row_number: int) -> list[dict[str, Any]]:
    return [run for run in template.get("style_runs", []) if int(run["row"]) == row_number]


def _template_row_height_px(template: dict[str, Any], row_number: int) -> int | None:
    for run in template.get("row_height_runs", []):
        size = run.get("size")
        if size is None:
            continue
        if int(run["start"]) <= row_number <= int(run["end"]):
            return int(round(float(size) * 1.3333333333))
    return None


def _repeat_style_request(
    sheet_id: int,
    row: int,
    start_col: int,
    end_col: int,
    style: dict[str, Any],
) -> dict[str, Any]:
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": row - 1,
                "endRowIndex": row,
                "startColumnIndex": start_col - 1,
                "endColumnIndex": end_col,
            },
            "cell": {"userEnteredFormat": style},
            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy,numberFormat,textRotation)",
        }
    }


def _build_style_requests(
    sheet_id: int,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
    block_metas: list[ArticleBlockMeta],
) -> list[dict[str, Any]]:
    style_map: dict[str, dict[str, Any]] = template.get("styles", {})
    requests: list[dict[str, Any]] = []

    for run in template.get("style_runs", []):
        row = int(run["row"])
        if row > STATIC_ROW_COUNT:
            continue
        start_col = int(run["start_col"])
        end_col = int(run["end_col"])
        if start_col > active_col_count:
            continue
        style = copy.deepcopy(style_map.get(str(run["style_id"])) or {})
        if not style:
            continue
        requests.append(_repeat_style_request(sheet_id, row, start_col, min(end_col, active_col_count), style))

    data_patterns = {
        0: _template_style_for_row(template, 8),
        1: _template_style_for_row(template, 9),
        2: _template_style_for_row(template, 10),
    }
    detail_pattern = _template_style_for_row(template, 11)
    for meta in block_metas:
        for offset in range(ROWS_PER_ARTICLE):
            row = meta.start_row + offset
            if row > active_row_count:
                continue
            for run in data_patterns[offset]:
                start_col = int(run["start_col"])
                end_col = int(run["end_col"])
                if start_col > active_col_count:
                    continue
                style = copy.deepcopy(style_map.get(str(run["style_id"])) or {})
                if not style:
                    continue
                requests.append(_repeat_style_request(sheet_id, row, start_col, min(end_col, active_col_count), style))
        for offset in range(meta.detail_count):
            row = meta.start_row + ROWS_PER_ARTICLE + offset
            if row > active_row_count:
                continue
            for run in detail_pattern:
                start_col = int(run["start_col"])
                end_col = int(run["end_col"])
                if start_col > active_col_count:
                    continue
                style = copy.deepcopy(style_map.get(str(run["style_id"])) or {})
                if not style:
                    continue
                requests.append(_repeat_style_request(sheet_id, row, start_col, min(end_col, active_col_count), style))

    return requests


def _build_data_block_format_requests(
    sheet_id: int,
    template: dict[str, Any],
    *,
    active_col_count: int,
    block_metas: list[ArticleBlockMeta],
) -> list[dict[str, Any]]:
    """Fast data-area formatting pass.

    We keep the static header formatting from the template sheet and only
    refresh the per-article block pattern, because block positions shift
    when variant counts change.

    Strategy:
      1. Reapply the template styles to rows 8..11 once so they become the
         canonical source pattern on the current sheet.
      2. Copy formats from rows 8/9/10/11 to every article block with
         ``copyPaste(PASTE_FORMAT)``.
      3. Explicitly restore row heights: the first row of each block
         ("Остатки WB") is taller than the others.
    """
    requests: list[dict[str, Any]] = []

    # 1) Restore the canonical source pattern in rows 8..11.
    style_map: dict[str, dict[str, Any]] = template.get("styles", {})
    for row_number in (8, 9, 10, 11):
        for run in _template_style_for_row(template, row_number):
            start_col = int(run["start_col"])
            end_col = min(int(run["end_col"]), active_col_count)
            if start_col > active_col_count:
                continue
            style = copy.deepcopy(style_map.get(str(run["style_id"])) or {})
            if not style:
                continue
            requests.append(
                _repeat_style_request(sheet_id, row_number, start_col, end_col, style)
            )

    stock_row_px = _template_row_height_px(template, 8)
    regular_row_px = _template_row_height_px(template, 9)
    detail_row_px = _template_row_height_px(template, 11) or regular_row_px

    # 2) Copy row formats to every block and 3) restore row heights.
    for meta in block_metas:
        start_row = meta.start_row

        for source_row, target_row in (
            (8, start_row),
            (9, start_row + 1),
            (10, start_row + 2),
        ):
            if source_row == target_row:
                continue
            requests.append(
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": source_row - 1,
                            "endRowIndex": source_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": active_col_count,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": target_row - 1,
                            "endRowIndex": target_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": active_col_count,
                        },
                        "pasteType": "PASTE_FORMAT",
                        "pasteOrientation": "NORMAL",
                    }
                }
            )

        if meta.detail_count > 0:
            requests.append(
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": 10,
                            "endRowIndex": 11,
                            "startColumnIndex": 0,
                            "endColumnIndex": active_col_count,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": start_row - 1 + ROWS_PER_ARTICLE,
                            "endRowIndex": start_row - 1 + ROWS_PER_ARTICLE + meta.detail_count,
                            "startColumnIndex": 0,
                            "endColumnIndex": active_col_count,
                        },
                        "pasteType": "PASTE_FORMAT",
                        "pasteOrientation": "NORMAL",
                    }
                }
            )

        if stock_row_px is not None:
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": start_row - 1,
                            "endIndex": start_row,
                        },
                        "properties": {"pixelSize": stock_row_px},
                        "fields": "pixelSize",
                    }
                }
            )

        trailing_end = start_row + ROWS_PER_ARTICLE - 1 + meta.detail_count
        trailing_px = detail_row_px if meta.detail_count > 0 else regular_row_px
        if trailing_px is not None and trailing_end > start_row:
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": start_row,
                            "endIndex": trailing_end,
                        },
                        "properties": {"pixelSize": trailing_px},
                        "fields": "pixelSize",
                    }
                }
            )

        # In the date/value area (K:... and further right) only the first
        # row of each 3-row block should stay bold. This makes
        # "Остатки FBO+FBS" and its numbers stand out, while the return /
        # turnover rows remain regular-weight regardless of the template copy.
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row - 1,
                        "endRowIndex": start_row,
                        "startColumnIndex": DATE_START_COL - 1,
                        "endColumnIndex": active_col_count,
                    },
                    "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                    "fields": "userEnteredFormat.textFormat.bold",
                }
            }
        )
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row,
                        "endRowIndex": start_row + 2,
                        "startColumnIndex": DATE_START_COL - 1,
                        "endColumnIndex": active_col_count,
                    },
                    "cell": {"userEnteredFormat": {"textFormat": {"bold": False}}},
                    "fields": "userEnteredFormat.textFormat.bold",
                }
            }
        )

    return requests


def _build_growth_formatting_requests(
    sheet_id: int,
    *,
    block_metas: list[ArticleBlockMeta],
    active_col_count: int,
    existing_last_data_row: int,
    existing_date_count: int,
    active_row_count: int,
    growth_state: dict[str, Any],
) -> list[dict[str, Any]]:
    existing_active_col_count = max(
        STATIC_LEFT_WIDTH,
        DATE_START_COL + existing_date_count - 1 if existing_date_count > 0 else STATIC_LEFT_WIDTH,
    )
    needs_new_rows = active_row_count > existing_last_data_row
    needs_new_cols = active_col_count > existing_active_col_count
    if not needs_new_rows and not needs_new_cols:
        return []

    row_px = growth_state["row_px"]
    default_row_px = int(
        row_px.get(8)
        or row_px.get(9)
        or row_px.get(10)
        or row_px.get(11)
        or 21
    )
    col_px = int(growth_state["col_px"] or 90)
    requests: list[dict[str, Any]] = []

    if needs_new_cols:
        source_col_index = max(existing_active_col_count, DATE_START_COL) - 1
        requests.extend(
            [
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": active_row_count,
                            "startColumnIndex": source_col_index,
                            "endColumnIndex": source_col_index + 1,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": active_row_count,
                            "startColumnIndex": existing_active_col_count,
                            "endColumnIndex": active_col_count,
                        },
                        "pasteType": "PASTE_FORMAT",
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
                        "properties": {"pixelSize": col_px},
                        "fields": "pixelSize",
                    }
                },
            ]
        )

    if needs_new_rows:
        for meta in block_metas:
            start_row = meta.start_row
            total_rows = ROWS_PER_ARTICLE + meta.detail_count
            for offset in range(total_rows):
                target_row = start_row + offset
                if target_row <= existing_last_data_row:
                    continue
                source_row = 8 if offset == 0 else 9 if offset == 1 else 10 if offset == 2 else 11
                requests.append(
                    {
                        "copyPaste": {
                            "source": {
                                "sheetId": sheet_id,
                                "startRowIndex": source_row - 1,
                                "endRowIndex": source_row,
                                "startColumnIndex": 0,
                                "endColumnIndex": active_col_count,
                            },
                            "destination": {
                                "sheetId": sheet_id,
                                "startRowIndex": target_row - 1,
                                "endRowIndex": target_row,
                                "startColumnIndex": 0,
                                "endColumnIndex": active_col_count,
                            },
                            "pasteType": "PASTE_FORMAT",
                        }
                    }
                )
                if default_row_px:
                    requests.append(
                        {
                            "updateDimensionProperties": {
                                "range": {
                                    "sheetId": sheet_id,
                                    "dimension": "ROWS",
                                    "startIndex": target_row - 1,
                                    "endIndex": target_row,
                                },
                                "properties": {"pixelSize": default_row_px},
                                "fields": "pixelSize",
                            }
                        }
                    )

    return requests


def _row_group_request(sheet_id: int, start_row: int, detail_count: int) -> dict[str, Any] | None:
    if detail_count <= 0:
        return None
    return {
        "addDimensionGroup": {
            "range": {
                "sheetId": sheet_id,
                "dimension": "ROWS",
                "startIndex": start_row - 1 + ROWS_PER_ARTICLE,
                "endIndex": start_row - 1 + ROWS_PER_ARTICLE + detail_count,
            }
        }
    }


def _build_dimension_requests(
    sheet_id: int,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
    block_metas: list[ArticleBlockMeta],
) -> list[dict[str, Any]]:
    """Build the bare minimum of structural requests that depend on the
    article count.

    Per the user's rule: width / height / fill / merges / column-groups for
    the static header area come from the template — we never reapply them.

    What this function still produces:
      • Per-article merges (columns A..H + J merged across the 3 main rows
        of each article block, so the article photo / vendor / sparkline /
        signal cell spans all three rows).

    Everything else (col widths, row heights, header merges, fill colors,
    column groups for D, G, J, the static-header style runs) lives in the
    template and is preserved across rebuilds.
    """
    del active_row_count
    requests: list[dict[str, Any]] = []

    merge_cols = [1, 2, 3, 4, 5, 6, 7, 8, 10]
    for meta in block_metas:
        start_row = meta.start_row
        total_rows = ROWS_PER_ARTICLE + meta.detail_count
        for col in merge_cols:
            requests.append(
                {
                    "mergeCells": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": start_row - 1,
                            "endRowIndex": start_row + ROWS_PER_ARTICLE - 1,
                            "startColumnIndex": col - 1,
                            "endColumnIndex": col,
                        },
                        "mergeType": "MERGE_ALL",
                    }
                }
            )
        # Column I: only the main "Остатки WB" row stays bold.
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row - 1,
                        "endRowIndex": start_row,
                        "startColumnIndex": 8,
                        "endColumnIndex": 9,
                    },
                    "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                    "fields": "userEnteredFormat.textFormat.bold",
                }
            }
        )
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row,
                        "endRowIndex": start_row - 1 + total_rows,
                        "startColumnIndex": 8,
                        "endColumnIndex": 9,
                    },
                    "cell": {"userEnteredFormat": {"textFormat": {"bold": False}}},
                    "fields": "userEnteredFormat.textFormat.bold",
                }
            }
        )
        if meta.detail_count > 0:
            requests.append(
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": start_row - 1 + ROWS_PER_ARTICLE,
                            "endRowIndex": start_row - 1 + ROWS_PER_ARTICLE + meta.detail_count,
                            "startColumnIndex": 7,
                            "endColumnIndex": 8,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0}
                            }
                        },
                        "fields": "userEnteredFormat.backgroundColor",
                    }
                }
            )
    return requests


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


async def _build_detail_signal_fill_requests(
    service,
    spreadsheet_id: str,
    *,
    sheet_id: int,
    active_row_count: int,
    block_metas: list[ArticleBlockMeta],
) -> list[dict[str, Any]]:
    if not block_metas or active_row_count < DATA_START_ROW:
        return []
    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!H{DATA_START_ROW}:H{active_row_count}",
            valueRenderOption="FORMATTED_VALUE",
        ).execute
    )
    h_values = [row[0] if row else "" for row in (result.get("values") or [])]
    requests: list[dict[str, Any]] = []
    for meta in block_metas:
        if meta.detail_count <= 0:
            continue
        parent_index = meta.start_row - DATA_START_ROW
        parent_signal = str(h_values[parent_index]).strip() if 0 <= parent_index < len(h_values) else ""
        signal_color = _SIGNAL_COLORS.get(parent_signal)
        if not signal_color:
            continue
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": meta.start_row - 1 + ROWS_PER_ARTICLE,
                        "endRowIndex": meta.start_row - 1 + ROWS_PER_ARTICLE + meta.detail_count,
                        "startColumnIndex": 7,
                        "endColumnIndex": 8,
                    },
                    "cell": {"userEnteredFormat": {"backgroundColor": signal_color}},
                    "fields": "userEnteredFormat.backgroundColor",
                }
            }
        )
    return requests


def _build_date_area_bold_requests(
    sheet_id: int,
    *,
    active_col_count: int,
    block_metas: list[ArticleBlockMeta],
) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    if active_col_count < DATE_START_COL:
        return requests

    for meta in block_metas:
        start_row = meta.start_row
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row - 1,
                        "endRowIndex": start_row,
                        "startColumnIndex": DATE_START_COL - 1,
                        "endColumnIndex": active_col_count,
                    },
                    "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                    "fields": "userEnteredFormat.textFormat.bold",
                }
            }
        )
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row,
                        "endRowIndex": start_row + 2,
                        "startColumnIndex": DATE_START_COL - 1,
                        "endColumnIndex": active_col_count,
                    },
                    "cell": {"userEnteredFormat": {"textFormat": {"bold": False}}},
                    "fields": "userEnteredFormat.textFormat.bold",
                }
            }
        )
    return requests


def _signal_column_range(
    sheet_id: int,
    *,
    active_row_count: int,
) -> dict[str, int]:
    return {
        "sheetId": sheet_id,
        "startRowIndex": DATA_START_ROW - 1,
        "endRowIndex": max(active_row_count, DATA_START_ROW),
        "startColumnIndex": 7,   # H
        "endColumnIndex": 8,
    }


def _same_dimension_range(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return (
        int(left.get("sheetId", -1)) == int(right.get("sheetId", -2))
        and int(left.get("startRowIndex", -1)) == int(right.get("startRowIndex", -2))
        and int(left.get("endRowIndex", -1)) == int(right.get("endRowIndex", -2))
        and int(left.get("startColumnIndex", -1)) == int(right.get("startColumnIndex", -2))
        and int(left.get("endColumnIndex", -1)) == int(right.get("endColumnIndex", -2))
    )


def _signal_conditional_format_requests(
    sheet_id: int,
    *,
    active_row_count: int,
) -> list[dict[str, Any]]:
    signal_range = _signal_column_range(sheet_id, active_row_count=active_row_count)
    light_red = {"red": 0.956, "green": 0.8, "blue": 0.8}
    yellow = {"red": 1.0, "green": 0.949, "blue": 0.8}
    green = {"red": 0.851, "green": 0.918, "blue": 0.827}
    return [
        {
            "addConditionalFormatRule": {
                "rule": {
                    "ranges": [signal_range],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_EQ",
                            "values": [{"userEnteredValue": "Дефицит"}],
                        },
                        "format": {"backgroundColor": light_red},
                    },
                },
                "index": 0,
            }
        },
        {
            "addConditionalFormatRule": {
                "rule": {
                    "ranges": [signal_range],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_EQ",
                            "values": [{"userEnteredValue": "Баланс"}],
                        },
                        "format": {"backgroundColor": green},
                    },
                },
                "index": 0,
            }
        },
        {
            "addConditionalFormatRule": {
                "rule": {
                    "ranges": [signal_range],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_EQ",
                            "values": [{"userEnteredValue": "Профицит"}],
                        },
                        "format": {"backgroundColor": yellow},
                    },
                },
                "index": 0,
            }
        },
    ]


def _build_signal_conditional_format_sync_requests(
    sheet_id: int,
    *,
    active_row_count: int,
    conditional_formats: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    signal_range = _signal_column_range(sheet_id, active_row_count=active_row_count)
    delete_requests: list[dict[str, Any]] = []
    rules = conditional_formats or []
    for idx in range(len(rules) - 1, -1, -1):
        rule = rules[idx] or {}
        ranges = rule.get("ranges") or []
        if len(ranges) != 1:
            continue
        if _same_dimension_range(ranges[0], signal_range):
            delete_requests.append(
                {"deleteConditionalFormatRule": {"sheetId": sheet_id, "index": idx}}
            )
    return delete_requests + _signal_conditional_format_requests(
        sheet_id,
        active_row_count=active_row_count,
    )


async def _write_values(
    service,
    spreadsheet_id: str,
    header_rows: list[list[Any]],
    data_rows: list[list[Any]],
    active_col_count: int,
    grid_row_count: int,
    grid_col_count: int,
) -> None:
    """Write the header + per-article block, then blank leftovers from a
    previous larger build in the same values.batchUpdate call.

    Why the explicit clear:
      • Each rebuild may shrink the date axis (e.g. when the user picks a
        narrower month). Old K..ZZ data from the previous wider period
        must be wiped or the user sees stale dates / numbers in columns
        beyond the new ``active_col_count``.
      • We blank *user-entered values* only, not formats — the template's
        header band style stays intact.
    """
    def _blank_matrix(row_count: int, col_count: int) -> list[list[str]]:
        return [[""] * col_count for _ in range(row_count)]

    last_col = _col_letter(active_col_count)
    data: list[dict[str, Any]] = []
    if active_col_count >= DATE_START_COL:
        header_dynamic = [row[DATE_START_COL - 1 : active_col_count] for row in header_rows]
        data.append(
            {
                "range": f"'{TITLE}'!{_col_letter(DATE_START_COL)}1:{last_col}{STATIC_ROW_COUNT}",
                "values": header_dynamic,
            }
        )
    end_row = DATA_START_ROW - 1
    if data_rows:
        end_row = DATA_START_ROW + len(data_rows) - 1
        data.append(
            {
                "range": f"'{TITLE}'!A{DATA_START_ROW}:{last_col}{end_row}",
                "values": data_rows,
            }
        )
    clear_ranges: list[dict[str, Any]] = []
    # Right of the active period: clear the date band (rows 1..end_row)
    # from active_col_count+1 .. grid_col_count.
    if grid_col_count > active_col_count:
        right_start = _col_letter(active_col_count + 1)
        right_end = _col_letter(grid_col_count)
        last_active_row = max(end_row, STATIC_ROW_COUNT)
        clear_ranges.append(
            {
                "range": f"'{TITLE}'!{right_start}1:{right_end}{last_active_row}",
                "values": _blank_matrix(last_active_row, grid_col_count - active_col_count),
            }
        )
    # Below the active article block: clear leftover rows from a previous
    # larger build (when the article count shrank).
    if grid_row_count > end_row:
        clear_ranges.append(
            {
                "range": f"'{TITLE}'!A{end_row + 1}:{_col_letter(max(active_col_count, 1))}{grid_row_count}",
                "values": _blank_matrix(grid_row_count - end_row, max(active_col_count, 1)),
            }
        )
    if clear_ranges:
        data.extend(clear_ranges)

    await _run_sync(
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"valueInputOption": "USER_ENTERED", "data": data},
        ).execute
    )


async def main(
    template_json: str,
    spreadsheet_id: str,
    *,
    start_date_override: date | None = None,
) -> None:
    if not spreadsheet_id:
        raise SystemExit("spreadsheet id is required")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")

    template = _load_template(template_json)
    service = get_sheets_service()
    existing_values_state = await _read_date_and_existing_sheet_values_state(service, spreadsheet_id)

    latest_date = await _get_latest_inventory_date(spreadsheet_id)
    if latest_date is None:
        latest_date = msk_today()
    if start_date_override is not None:
        start_date = start_date_override
    else:
        start_date = existing_values_state.get("start_date") or (latest_date - timedelta(days=30))
    if start_date > latest_date:
        start_date = latest_date

    max_day_count = int(template["max_col"]) - STATIC_LEFT_WIDTH
    day_count = min(max_day_count, max(1, (latest_date - start_date).days + 1))
    if day_count < (latest_date - start_date).days + 1:
        start_date = latest_date - timedelta(days=day_count - 1)
    dates = [start_date + timedelta(days=offset) for offset in range(day_count)]

    own_stock_by_variant_key = await _load_latest_manual_own_stock(spreadsheet_id, latest_date)

    # Rebuilds are DB-only: FBS stock history is loaded from
    # warehouse_snapshot rows written by the nightly sync. No daytime WB API
    # calls are allowed during sheet refreshes.
    fbs_stocks_by_nm: dict[int, int] = {}

    articles = await _load_article_records(
        service,
        spreadsheet_id,
        latest_date,
        fbs_stocks_by_nm=fbs_stocks_by_nm,
    )
    wb_stock_by_key, fbo_return_by_key, variant_stock_by_key, variant_return_by_key, variants_by_nm, sales_by_key, warehouse_dates, fbs_history_by_key = await _load_inventory_sources(
        spreadsheet_id,
        dates[0],
        dates[-1],
    )
    supply_plan_speed_by_vendor = await _read_supply_plan_speed_by_vendor(service, spreadsheet_id)
    profit_by_nm = await _load_profit_sort_values(spreadsheet_id, articles, dates[0], dates[-1])
    for article in articles:
        article.profit_sort = float(profit_by_nm.get(article.nm_id, 0.0))
    block_count = sum(max(1, len(variants_by_nm.get(article.nm_id, []))) for article in articles)
    active_row_count = max(STATIC_ROW_COUNT, STATIC_ROW_COUNT + block_count * ROWS_PER_ARTICLE)
    active_col_count = STATIC_LEFT_WIDTH + len(dates)
    header_rows, data_rows, signals, block_metas = _build_values(
        template,
        articles,
        dates,
        wb_stock_by_key,
        fbo_return_by_key,
        variant_stock_by_key,
        variant_return_by_key,
        variants_by_nm,
        sales_by_key,
        warehouse_dates,
        fbs_history_by_key,
        supply_plan_speed_by_vendor,
        own_stock_by_variant_key,
        active_col_count,
    )
    logger.info(
        f"Warehouse accounting plan: articles={len(articles)}, rows={len(data_rows)}, "
        f"dates={dates[0]}..{dates[-1]}, active_rows={active_row_count}, active_cols={active_col_count}, "
        f"signals={{deficit:{sum(1 for _, signal, _, _ in signals if signal == 'Дефицит')}, "
        f"surplus:{sum(1 for _, signal, _, _ in signals if signal == 'Профицит')}, "
        f"balance:{sum(1 for _, signal, _, _ in signals if signal == 'Баланс')}}}"
    )

    sheet_id, is_new_sheet, grid_row_count, grid_col_count, structure_state = await _prepare_sheet_for_refresh_template_safe(
        service,
        spreadsheet_id,
        TITLE,
        template,
        active_row_count=active_row_count,
        active_col_count=active_col_count,
        existing_active_col_count=max(
            STATIC_LEFT_WIDTH,
            DATE_START_COL + int(existing_values_state["existing_date_count"]) - 1
            if int(existing_values_state["existing_date_count"]) > 0
            else STATIC_LEFT_WIDTH,
        ),
    )
    await _write_values(
        service,
        spreadsheet_id,
        header_rows,
        data_rows,
        active_col_count,
        grid_row_count,
        grid_col_count,
    )
    structural_requests = _build_growth_formatting_requests(
        sheet_id,
        block_metas=block_metas,
        active_col_count=active_col_count,
        existing_last_data_row=int(existing_values_state["last_data_row"]),
        existing_date_count=int(existing_values_state["existing_date_count"]),
        active_row_count=active_row_count,
        growth_state=structure_state.get("growth_state") or _default_growth_format_state(),
    )
    structural_requests.extend(_build_dimension_requests(
        sheet_id,
        template,
        active_row_count=active_row_count,
        active_col_count=active_col_count,
        block_metas=block_metas,
    ))
    structural_requests.extend(
        _build_date_area_bold_requests(
            sheet_id,
            active_col_count=active_col_count,
            block_metas=block_metas,
        )
    )
    structural_requests.extend(
        _build_signal_conditional_format_sync_requests(
            sheet_id,
            active_row_count=active_row_count,
            conditional_formats=structure_state.get("conditional_formats", []) or [],
        )
    )
    await _apply_requests(
        service,
        spreadsheet_id,
        structural_requests,
        "Warehouse accounting structural (growth + merges + row groups + signal formats)",
    )
    detail_signal_fill_requests = await _build_detail_signal_fill_requests(
        service,
        spreadsheet_id,
        sheet_id=sheet_id,
        active_row_count=active_row_count,
        block_metas=block_metas,
    )
    await _apply_requests(
        service,
        spreadsheet_id,
        detail_signal_fill_requests,
        "Warehouse accounting detail signal fills",
    )
    # NOTE: column widths, row heights, fill colors, font styles, header
    # merges and the column-level groupings (D, G, J) all come from the
    # template and are preserved across rebuilds. Per the user's rule we
    # never reapply them on rebuild — they live in the template.

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    if is_new_sheet:
        await apply_prototype_tab_layout(service, spreadsheet_id)
    logger.success(f"'{TITLE}' ready: {url}")


# ─── New constructors ────────────────────────────────────────────────────────
# 'Складской учёт' has a complex per-article block layout (3 rows + N variant
# rows, merges, row groups). The cheapest correct implementation for both
# rebuild-on-date-change and nightly-refresh is to delegate to ``main`` —
# which rebuilds the entire date range from current DB-backed data, including
# the manual J values persisted under vendor+size keys.


async def rebuild_date_range(
    spreadsheet_id: str,
    *,
    date_from: date,
    date_to: date,
    template_json: str = DEFAULT_TEMPLATE_JSON,
) -> None:
    """Rebuild the sheet for a new analytics period.

    Triggered when 'Дата'!B3:C3 changes. Uses ``main`` with
    ``start_date_override=date_from`` so the entire date axis matches the
    period the user selected. ``date_to`` is currently used only as a
    sanity check — actual upper bound is ``min(today, latest inventory
    date in DB)`` because warehouse_snapshot is the source of truth and
    we cannot show data later than it has.
    """
    if not spreadsheet_id:
        raise SystemExit("spreadsheet_id is required")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")
    if date_from > date_to:
        raise ValueError(f"date_from {date_from} must be <= date_to {date_to}")

    logger.info(
        f"{TITLE}: rebuild_date_range {date_from.isoformat()}..{date_to.isoformat()}"
    )
    await main(template_json, spreadsheet_id, start_date_override=date_from)


async def nightly_refresh(
    spreadsheet_id: str,
    *,
    target_date: date | None = None,
    template_json: str = DEFAULT_TEMPLATE_JSON,
) -> None:
    """Nightly refresh.

    Recomputes WB-warehouse stocks, signals and turnover for every day in the
    existing analytics period using only persisted DB snapshots, reconciles
    the article list (new active in 'Мои товары' → added, deactivated →
    removed), and restores the manual J values from DB by vendor+size.

    target_date is unused for this sheet because ``main`` always rebuilds
    up to the latest inventory date in the DB (which is what we want).
    """
    del target_date  # explicitly unused; we always go up to latest_inventory_date
    if not spreadsheet_id:
        raise SystemExit("spreadsheet_id is required")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")

    logger.info(f"{TITLE}: nightly_refresh starting")
    await main(template_json, spreadsheet_id)
    logger.info(f"{TITLE}: nightly_refresh complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build 'Складской учет' in an existing spreadsheet")
    parser.add_argument("--template-json", default=DEFAULT_TEMPLATE_JSON)
    parser.add_argument("--spreadsheet-id", default=DEFAULT_SPREADSHEET_ID)
    args = parser.parse_args()
    asyncio.run(main(args.template_json, args.spreadsheet_id))
