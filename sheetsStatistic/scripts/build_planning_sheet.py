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
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from googleapiclient.errors import HttpError
from loguru import logger
from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import insert

from config import settings
from database.models import AdCampaignDaily, FunnelDaily, ManualInputValue
from database.session import get_session
from services.sheets.auth import get_sheets_service
from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.storage.funnel_db import FunnelDbService
from services.wildberries.images import wb_image_formula
from utils.date_utils import msk_today, msk_yesterday


DEFAULT_TEMPLATE_JSON = str(Path(__file__).resolve().parents[1] / "templates" / "planning_template.json.gz")
DEFAULT_SPREADSHEET_ID = settings.master_template_spreadsheet_id
TITLE = "Планирование"

REQUEST_CHUNK = 700
MAX_ROWS = 1002
MAX_COLS = 58
DATA_START_ROW = 7
DAILY_START_COL = 10  # J
DAILY_END_COL = 40  # AN
PLANNING_DAYS = DAILY_END_COL - DAILY_START_COL + 1
EXPENSE_START_ROW = 7
BUYOUT_MATURITY_DAYS = 21
BUYOUT_LOOKBACK_DAYS = 90

INSERTED_DAY_COL = 40  # AN, day 31 is inserted before the prototype metrics.
AVG_CHECK_COL = 41  # AO
COST_COL = 42  # AP
BUYOUT_PCT_COL = 43  # AQ
DRR_PCT_COL = 44  # AR
INTERNAL_ADS_COL = 45  # AS
EXTERNAL_ADS_COL = 46  # AT
PLAN_COST_COL = 48  # AV
ORDER_REVENUE_COL = 49  # AW
SALES_QTY_COL = 50  # AX
SALES_REVENUE_COL = 51  # AY
PROFIT_COL = 52  # AZ
MARGIN_COL = 53  # BA
ROI_COL = 54  # BB
EXPENSE_LABEL_COL = 56  # BD
EXPENSE_VALUE_COL = 58  # BF
PLANNING_NOTES = {
    "C5": "снизу в таблице можно добалвять новые еще не созданные артикулы",
    "I5": "можно изменить и на месяц и раскрыть изменить каждый день, если изменили каждый день то на месяц пересчитается",
    "AO5": "можно изменить",
    "AP5": "берется формулой из листа Мои товары",
    "AQ5": "можно изменить",
    "AR5": "можно изменить",
    "AS5": "можно изменить",
    "AT5": "можно изменить",
}
PLANNING_SETTINGS_ENTITY = "planning"
PLANNING_SETTINGS_KEY = "__settings__"
PLANNING_VARIANT_ENTITY = "planning_variant"
PLANNING_EXPENSE_ENTITY = "planning_expense"
PLANNING_SNAPSHOT_SETTINGS_ENTITY = "planning_snapshot"
PLANNING_SNAPSHOT_SETTINGS_KEY = "__settings__"
PLANNING_SNAPSHOT_VARIANT_ENTITY = "planning_snapshot_variant"
FIELD_DRR_MODE = "drr_mode"
FIELD_MONTH_PLAN = "month_plan_qty"
FIELD_AVG_CHECK = "avg_check"
FIELD_COST = "cost"
FIELD_BUYOUT_PCT = "buyout_pct"
FIELD_DRR_PCT = "drr_pct"
FIELD_INTERNAL_ADS = "internal_ads"
FIELD_EXTERNAL_ADS = "external_ads"
FIELD_OPERATION_EXPENSE = "operation_expense"
DEFAULT_PLANNED_BUYOUT_PCT = 0.9
DEFAULT_PLANNING_DRR_PCT = 0.10
DEFAULT_PLANNING_INTERNAL_ADS = 0.0
DEFAULT_PLANNING_EXTERNAL_ADS = 0.0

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
RU_WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
OPERATION_EXPENSES: list[tuple[str, list[str]]] = [
    ("Затраты на персонал (ФОТ)", ["*ЗП*"]),
    ("Затраты на самовыкупы", ["*самовыкуп*"]),
    ("Административные расходы", ["*адм*", "*Аренда*", "*Коммунальные*", "*Комиссии*", "*Расчетно*", "*Бухгалтер*", "*Связь*", "*оргтехник*", "*Поиск персонала*", "*Командировк*", "*Обучение*", "*Офисные*", "*Корпоративн*", "*Ремонт*", "*Услуги IT*", "*Товарные знаки*", "*Документы качества*"]),
    ("Коммерческие расходы", ["*маркетинг*", "*Реклама*", "*контент*", "*хостинг*", "*Пополнение рекламных*"]),
    ("прочие операционные расходы", ["*Прочие расходы себест*", "*Прочие производственн*", "*Прочие расходы на адм*", "*Прочие на маркетинг*", "*Прочие налоги*"]),
    ("Расходы на обсуживание долга", ["*кредит*", "*процент*"]),
    ("Амортизация и лизинг", ["*Лизинг*", "*ОС*"]),
    ("Прочие доходы", ["(+)*"]),
    ("Прочие расходы", ["*Налог на прибыль*", "*Налоги с ФОТ*"]),
]


@dataclass
class PlanningRow:
    nm_id: int
    vendor_code: str
    barcode: str
    size: str
    brand: str
    category: str
    cluster: str
    cost: float
    advice_qty: int
    avg_check: float
    buyout_pct: float
    drr_pct: float
    actual_orders: int


async def _run_sync(func):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, func)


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


def _shift_template_col(col: int) -> int:
    return col + 1 if col >= INSERTED_DAY_COL else col


def _shift_template_col_for_row(col: int, row: int) -> int:
    if row <= 3:
        return col + 1 if col >= DAILY_END_COL else col
    return _shift_template_col(col)


def _shift_template_values_row(row: list[Any], row_number: int) -> list[Any]:
    result = ["" for _ in range(MAX_COLS)]
    for idx, value in enumerate(row[: MAX_COLS - 1], start=1):
        target_col = _shift_template_col_for_row(idx, row_number)
        if target_col <= MAX_COLS:
            result[target_col - 1] = value
    return result


def _shift_template_merged_range(a1_range: str) -> str:
    start, end = a1_range.split(":")
    sr, sc = _parse_a1(start)
    er, ec = _parse_a1(end)
    if er <= 3:
        return (
            f"{_col_letter(_shift_template_col_for_row(sc, sr))}{sr}:"
            f"{_col_letter(_shift_template_col_for_row(ec, er))}{er}"
        )
    return f"{_col_letter(_shift_template_col(sc))}{sr}:{_col_letter(_shift_template_col(ec))}{er}"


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
    return str(value).strip().lower() not in {"", "false", "0", "нет", "no"}


def _number(value: Any) -> float:
    if value in ("", None):
        return 0.0
    try:
        return float(str(value).replace("\xa0", "").replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def _normalize_ratio(value: float) -> float:
    return value / 100.0 if value > 1 else value


def _planning_variant_key(nm_id: int, vendor_code: str, barcode: str, size: str = "") -> str:
    if barcode:
        return f"{nm_id}|barcode:{barcode}"
    normalized_size = "" if str(size or "").strip() == "-" else str(size or "").strip()
    return f"{nm_id}|vendor:{vendor_code}|size:{normalized_size}"


def _planning_vendor_key(nm_id: int, vendor_code: str) -> str:
    return _planning_variant_key(nm_id, vendor_code, "", "")


def _planning_variant_manual(
    manual_by_variant: dict[str, dict[str, Any]],
    nm_id: int,
    vendor_code: str,
    barcode: str,
    size: str = "",
) -> dict[str, Any]:
    primary_key = _planning_variant_key(nm_id, vendor_code, barcode, size)
    if primary_key in manual_by_variant:
        return manual_by_variant[primary_key]
    if barcode:
        legacy_barcode_key = f"|barcode:{barcode}"
        if legacy_barcode_key in manual_by_variant:
            return manual_by_variant[legacy_barcode_key]
    legacy_vendor_key = f"{nm_id}|vendor:{vendor_code}|size:"
    if legacy_vendor_key in manual_by_variant:
        return manual_by_variant[legacy_vendor_key]
    return {}


def _aggregate_planning_variants(
    nm_id: int,
    variants: list[dict[str, Any]],
    article: dict[str, Any],
) -> list[dict[str, Any]]:
    by_vendor: dict[str, dict[str, Any]] = {}
    for variant in variants:
        vendor_code = str(variant.get("vendor_code") or article.get("vendorCode") or "").strip()
        if not vendor_code:
            continue
        aggregated = by_vendor.setdefault(
            vendor_code,
            {
                "vendor_code": vendor_code,
                "barcode": "",
                "size": "",
                "brand": "",
                "cluster": "",
                "cost": 0.0,
            },
        )
        if not aggregated["brand"]:
            aggregated["brand"] = str(
                variant.get("brand") or article.get("brandName") or article.get("brand") or ""
            ).strip()
        if not aggregated["cluster"]:
            aggregated["cluster"] = str(
                variant.get("cluster") or article.get("subjectName") or article.get("subject") or ""
            ).strip()
        if not aggregated["cost"]:
            aggregated["cost"] = float(variant.get("cost") or 0.0)

    if by_vendor:
        return list(by_vendor.values())

    fallback_vendor = str(article.get("vendorCode") or "").strip()
    if not fallback_vendor:
        return []
    return [{
        "vendor_code": fallback_vendor,
        "barcode": "",
        "size": "",
        "brand": str(article.get("brandName") or article.get("brand") or "").strip(),
        "cluster": str(article.get("subjectName") or article.get("subject") or "").strip(),
        "cost": 0.0,
    }]


def _planning_expense_value(label: str, manual_expenses: dict[str, Any]) -> Any:
    if label in manual_expenses:
        return manual_expenses[label]
    return ""


def _extract_nm_id_from_image_formula(value: Any) -> int:
    text = str(value or "").strip()
    if not text:
        return 0
    match = re.search(r"catalog/(\d+)/", text)
    if match:
        return int(match.group(1))
    match = re.search(r"part\d+/(\d+)/images", text)
    if match:
        return int(match.group(1))
    return 0


def _manual_number(value: Any, default: float = 0.0) -> float:
    if value in ("", None):
        return default
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    return _number(value)


def _resolved_planning_snapshot(
    rows: list[PlanningRow],
    month_start: date,
    days_in_month: int,
    *,
    manual_settings: dict[str, Any] | None = None,
    manual_by_variant: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    manual_settings = manual_settings or {}
    manual_by_variant = manual_by_variant or {}
    plan_days = min(days_in_month, PLANNING_DAYS)
    settings_snapshot = {
        FIELD_DRR_MODE: str(manual_settings.get(FIELD_DRR_MODE) or "percent").strip().lower() or "percent",
    }
    variant_snapshot: dict[str, dict[str, Any]] = {}
    for item in rows:
        manual = _planning_variant_manual(
            manual_by_variant, item.nm_id, item.vendor_code, item.barcode, item.size
        )
        entity_key = _planning_variant_key(item.nm_id, item.vendor_code, item.barcode, item.size)
        month_plan = int(round(_manual_number(manual.get(FIELD_MONTH_PLAN), item.advice_qty)))
        base_daily_qty = month_plan // plan_days if plan_days else 0
        remainder = month_plan % plan_days if plan_days else 0
        resolved: dict[str, Any] = {
            FIELD_MONTH_PLAN: month_plan,
            FIELD_AVG_CHECK: _manual_number(manual.get(FIELD_AVG_CHECK), item.avg_check),
            FIELD_BUYOUT_PCT: _manual_ratio(manual.get(FIELD_BUYOUT_PCT), DEFAULT_PLANNED_BUYOUT_PCT),
            FIELD_DRR_PCT: _manual_ratio(manual.get(FIELD_DRR_PCT), DEFAULT_PLANNING_DRR_PCT),
            FIELD_INTERNAL_ADS: int(round(_manual_number(manual.get(FIELD_INTERNAL_ADS), DEFAULT_PLANNING_INTERNAL_ADS))),
            FIELD_EXTERNAL_ADS: int(round(_manual_number(manual.get(FIELD_EXTERNAL_ADS), DEFAULT_PLANNING_EXTERNAL_ADS))),
        }
        for index in range(plan_days):
            field_key = f"day_{index + 1:02d}"
            default_day = base_daily_qty + (1 if index < remainder else 0)
            resolved[field_key] = int(round(_manual_number(manual.get(field_key), default_day)))
        variant_snapshot[entity_key] = resolved
    return settings_snapshot, variant_snapshot


async def _upsert_planning_snapshot(
    spreadsheet_id: str,
    month_start: date,
    rows: list[PlanningRow],
    days_in_month: int,
    *,
    manual_settings: dict[str, Any] | None = None,
    manual_by_variant: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    settings_snapshot, variant_snapshot = _resolved_planning_snapshot(
        rows,
        month_start,
        days_in_month,
        manual_settings=manual_settings,
        manual_by_variant=manual_by_variant,
    )
    payload: list[dict[str, Any]] = [
        {
            "spreadsheet_id": spreadsheet_id,
            "telegram_id": None,
            "entity_type": PLANNING_SNAPSHOT_SETTINGS_ENTITY,
            "entity_key": PLANNING_SNAPSHOT_SETTINGS_KEY,
            "field_key": FIELD_DRR_MODE,
            "report_date": month_start,
            "value_json": json.dumps(settings_snapshot[FIELD_DRR_MODE], ensure_ascii=False),
        }
    ]
    for entity_key, fields in variant_snapshot.items():
        for field_key, value in fields.items():
            payload.append(
                {
                    "spreadsheet_id": spreadsheet_id,
                    "telegram_id": None,
                    "entity_type": PLANNING_SNAPSHOT_VARIANT_ENTITY,
                    "entity_key": entity_key,
                    "field_key": field_key,
                    "report_date": month_start,
                    "value_json": json.dumps(value, ensure_ascii=False),
                }
            )
    batch_size = 2000
    async with get_session() as session:
        for start in range(0, len(payload), batch_size):
            chunk = payload[start:start + batch_size]
            stmt = insert(ManualInputValue).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_manual_input_value_sheet_scope",
                set_={
                    "telegram_id": stmt.excluded.telegram_id,
                    "value_json": stmt.excluded.value_json,
                    "updated_at": func.now(),
                },
            )
            await session.execute(stmt)
    return settings_snapshot, variant_snapshot


def _manual_ratio(value: Any, default: float = 0.0) -> float:
    return max(0.0, min(1.0, _normalize_ratio(_manual_number(value, default))))


def _my_products_lookup_formula(row: int, target_col: str, fallback: Any = 0) -> str:
    fallback_value = str(fallback).replace(",", ".")
    return (
        f"=ЕСЛИОШИБКА("
        f"ИНДЕКС('Мои товары'!${target_col}:${target_col};ПОИСКПОЗ($D{row};'Мои товары'!$B:$B;0));"
        f"ЕСЛИОШИБКА("
        f"ИНДЕКС('Мои товары'!${target_col}:${target_col};ПОИСКПОЗ($C{row};'Мои товары'!$M:$M;0));"
        f"{fallback_value}"
        f")"
        f")"
    )


def _my_products_average_cost_formula(row: int) -> str:
    return (
        f'=IFERROR('
        f'AVERAGE('
        f'FILTER('
        f"'Мои товары'!$O$4:$O;"
        f"'Мои товары'!$M$4:$M=$C{row};"
        f"'Мои товары'!$O$4:$O<>\"\";"
        f"(('Мои товары'!$P$4:$P=TRUE)+('Мои товары'!$P$4:$P=\"\"))>0"
        f')'
        f');'
        f'0'
        f')'
    )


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


async def _ensure_grid_size(
    service,
    spreadsheet_id: str,
    sheet_id: int,
    *,
    row_count: int,
    col_count: int,
    frozen_rows: int,
    frozen_cols: int,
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
                                "title": TITLE,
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
                                    "frozenRowCount": min(int(template.get("frozen_rows", 0)), row_count),
                                    "frozenColumnCount": min(int(template.get("frozen_cols", 0)), MAX_COLS),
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


async def _prepare_sheet_for_refresh(
    service,
    spreadsheet_id: str,
    template: dict[str, Any],
    *,
    row_count: int,
) -> tuple[int, bool]:
    existing_sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    if existing_sheet_id is None:
        sheet_id = await _add_sheet(service, spreadsheet_id, template, row_count=row_count)
        return sheet_id, True

    await _ensure_grid_size(
        service,
        spreadsheet_id,
        existing_sheet_id,
        row_count=row_count,
        col_count=MAX_COLS,
        frozen_rows=min(int(template.get("frozen_rows", 0)), row_count),
        frozen_cols=min(int(template.get("frozen_cols", 0)), MAX_COLS),
    )
    logger.info(f"Planning: reused existing sheet (sheetId={existing_sheet_id})")
    return existing_sheet_id, False


def _refresh_safe_dimension_requests(requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        request
        for request in requests
        if "mergeCells" not in request and "addDimensionGroup" not in request
    ]


def _dimension_requests(sheet_id: int, template: dict[str, Any], *, row_count: int) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    for run in template.get("row_height_runs", []):
        if run.get("size") is None:
            continue
        pixel_size = int(round(float(run["size"]) * 1.3333333333))
        start_idx = int(run["start"]) - 1
        end_idx = min(int(run["end"]), row_count)
        # Apply +10% to row 3
        if start_idx <= 2 < end_idx:
            # Split: before row 3, row 3 with +10%, after row 3
            if start_idx < 2:
                requests.append({
                    "updateDimensionProperties": {
                        "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": start_idx, "endIndex": 2},
                        "properties": {"pixelSize": pixel_size},
                        "fields": "pixelSize",
                    }
                })
            requests.append({
                "updateDimensionProperties": {
                    "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 2, "endIndex": 3},
                    "properties": {"pixelSize": int(round(pixel_size * 1.32))},
                    "fields": "pixelSize",
                }
            })
            if end_idx > 3:
                requests.append({
                    "updateDimensionProperties": {
                        "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 3, "endIndex": end_idx},
                        "properties": {"pixelSize": pixel_size},
                        "fields": "pixelSize",
                    }
                })
        else:
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": start_idx,
                            "endIndex": end_idx,
                        },
                        "properties": {"pixelSize": pixel_size},
                        "fields": "pixelSize",
                    }
                }
            )
    for run in template.get("col_width_runs", []):
        if run.get("size") is None:
            continue
        start_col = int(run["start"])
        end_col = int(run["end"])
        if start_col <= DAILY_END_COL and end_col >= DAILY_START_COL:
            continue
        start_col = _shift_template_col(start_col)
        end_col = _shift_template_col(end_col)
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": start_col - 1,
                        "endIndex": min(end_col, MAX_COLS),
                    },
                    "properties": {"pixelSize": int(round(float(run["size"]) * 7.2))},
                    "fields": "pixelSize",
                }
            }
        )
    requests.append(
        {
            "updateDimensionProperties": {
                "range": {
                    "sheetId": sheet_id,
                    "dimension": "COLUMNS",
                    "startIndex": DAILY_START_COL - 1,
                    "endIndex": DAILY_END_COL,
                },
                "properties": {"pixelSize": 34},
                "fields": "pixelSize",
            }
        }
    )
    for start_col, end_col, pixel_size in (
        (AVG_CHECK_COL, ROI_COL, 86),
        (47, 47, 28),
        (55, 55, 28),
        (EXPENSE_LABEL_COL, EXPENSE_LABEL_COL + 1, 92),
        (EXPENSE_VALUE_COL, EXPENSE_VALUE_COL, 116),
    ):
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": start_col - 1,
                        "endIndex": end_col,
                    },
                    "properties": {"pixelSize": pixel_size},
                    "fields": "pixelSize",
                }
            }
        )
    # Override specific columns: H (+15%), AV (+15%)
    for col, base_px in [(8, 86), (PLAN_COST_COL, 86)]:
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": col - 1,
                        "endIndex": col,
                    },
                    "properties": {"pixelSize": int(round(base_px * 1.15))},
                    "fields": "pixelSize",
                }
            }
        )
    for merged in template.get("merged_ranges", []):
        shifted_merged = _shift_template_merged_range(merged)
        start, end = shifted_merged.split(":")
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
    requests.append(
        {
            "updateSheetProperties": {
                "properties": {
                    "sheetId": sheet_id,
                    "gridProperties": {"columnGroupControlAfter": False},
                },
                "fields": "gridProperties.columnGroupControlAfter",
            }
        }
    )
    for start_col, end_col in ((4, 7), (10, 40)):
        requests.append(
            {
                "addDimensionGroup": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": start_col - 1,
                        "endIndex": end_col,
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
                        "endIndex": end_col,
                    },
                    "properties": {"hiddenByUser": True},
                    "fields": "hiddenByUser",
                }
            }
        )
    return requests


def _white_border_requests(sheet_id: int) -> list[dict[str, Any]]:
    white = {"red": 1, "green": 1, "blue": 1}
    border = {"style": "SOLID", "width": 1, "color": white}
    return [
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 0,
                    "endRowIndex": 3,
                    "startColumnIndex": INSERTED_DAY_COL - 1,
                    "endColumnIndex": INSERTED_DAY_COL,
                },
                "cell": {
                    "userEnteredFormat": {
                        "borders": {
                            "top": border,
                            "bottom": border,
                            "left": border,
                            "right": border,
                        }
                    }
                },
                "fields": "userEnteredFormat.borders",
            }
        }
    ]


def _article_fill_requests(sheet_id: int, *, row_count: int) -> list[dict[str, Any]]:
    return [
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": DATA_START_ROW - 1,
                    "endRowIndex": row_count,
                    "startColumnIndex": 2,
                    "endColumnIndex": 3,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {
                            "red": 0.91764706,
                            "green": 0.81960785,
                            "blue": 0.8627451,
                        }
                    }
                },
                "fields": "userEnteredFormat.backgroundColor",
            }
        }
    ]


def _note_requests(sheet_id: int) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    for a1, note in PLANNING_NOTES.items():
        row, col = _parse_a1(a1)
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row - 1,
                        "endRowIndex": row,
                        "startColumnIndex": col - 1,
                        "endColumnIndex": col,
                    },
                    "cell": {"note": note},
                    "fields": "note",
                }
            }
        )
    return requests


def _style_requests(sheet_id: int, template: dict[str, Any], *, row_count: int) -> list[dict[str, Any]]:
    styles: dict[str, dict[str, Any]] = template.get("styles", {})
    requests: list[dict[str, Any]] = []

    def add_style_run(row: int, start_col: int, end_col: int, style: dict[str, Any]) -> None:
        if row > row_count or start_col > MAX_COLS or end_col < 1:
            return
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
                    "cell": {"userEnteredFormat": copy.deepcopy(style)},
                    "fields": (
                        "userEnteredFormat.backgroundColor,"
                        "userEnteredFormat.textFormat,"
                        "userEnteredFormat.horizontalAlignment,"
                        "userEnteredFormat.verticalAlignment,"
                        "userEnteredFormat.wrapStrategy,"
                        "userEnteredFormat.numberFormat,"
                        "userEnteredFormat.textRotation,"
                        "userEnteredFormat.borders"
                    ),
                }
            }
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
        if row <= 3:
            add_style_run(
                row,
                _shift_template_col_for_row(start_col, row),
                _shift_template_col_for_row(end_col, row),
                style,
            )
            continue
        if end_col == INSERTED_DAY_COL - 1 and start_col <= end_col:
            add_style_run(row, start_col, INSERTED_DAY_COL, style)
        elif end_col < INSERTED_DAY_COL:
            add_style_run(row, start_col, end_col, style)
        elif start_col >= INSERTED_DAY_COL:
            add_style_run(row, start_col + 1, end_col + 1, style)
        else:
            add_style_run(row, start_col, INSERTED_DAY_COL - 1, style)
            add_style_run(row, INSERTED_DAY_COL + 1, end_col + 1, style)
    return requests


def _number_format_requests(sheet_id: int, *, row_count: int) -> list[dict[str, Any]]:
    def repeat_format(
        start_row: int,
        end_row: int,
        start_col: int,
        end_col: int,
        number_format: dict[str, str],
    ) -> dict[str, Any]:
        return {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": start_row - 1,
                    "endRowIndex": end_row,
                    "startColumnIndex": start_col - 1,
                    "endColumnIndex": end_col,
                },
                "cell": {"userEnteredFormat": {"numberFormat": number_format}},
                "fields": "userEnteredFormat.numberFormat",
            }
        }

    integer_format = {"type": "NUMBER", "pattern": "0"}
    money_format = {"type": "CURRENCY", "pattern": '#,##0" руб"'}
    percent_format = {"type": "PERCENT", "pattern": "0%"}
    qty_cols = [
        (8, 9),  # advice + monthly plan
        (DAILY_START_COL, DAILY_END_COL),
        (SALES_QTY_COL, SALES_QTY_COL),
    ]
    money_cols = [
        (AVG_CHECK_COL, COST_COL),
        (INTERNAL_ADS_COL, EXTERNAL_ADS_COL),
        (PLAN_COST_COL, PLAN_COST_COL),
        (ORDER_REVENUE_COL, ORDER_REVENUE_COL),
        (SALES_REVENUE_COL, PROFIT_COL),
        (EXPENSE_VALUE_COL, EXPENSE_VALUE_COL),
    ]
    percent_cols = [
        (BUYOUT_PCT_COL, DRR_PCT_COL),
        (MARGIN_COL, ROI_COL),
    ]

    requests: list[dict[str, Any]] = []
    for start_col, end_col in qty_cols:
        requests.append(repeat_format(DATA_START_ROW, row_count, start_col, end_col, integer_format))
    for start_col, end_col in money_cols:
        requests.append(repeat_format(DATA_START_ROW, row_count, start_col, end_col, money_format))
    for start_col, end_col in percent_cols:
        requests.append(repeat_format(DATA_START_ROW, row_count, start_col, end_col, percent_format))
    return requests


async def _read_article_state(service, spreadsheet_id: str) -> dict[int, list[dict[str, Any]]]:
    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range="'Мои товары'!A4:P",
            valueRenderOption="UNFORMATTED_VALUE",
        ).execute
    )
    rows_by_nm: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in result.get("values", []):
        try:
            nm_id = int(row[7]) if len(row) > 7 and str(row[7]).strip() else 0
        except (TypeError, ValueError):
            nm_id = 0
        if nm_id <= 0:
            continue
        active = _bool_value(row[15]) if len(row) > 15 else True
        if not active:
            continue
        groups = [str(row[idx]).strip() for idx in (4, 5, 6) if len(row) > idx and str(row[idx]).strip()]
        rows_by_nm[nm_id].append(
            {
                "barcode": str(row[1]).strip() if len(row) > 1 else "",
                "brand": str(row[2]).strip() if len(row) > 2 else "",
                "cluster": groups[0] if groups else "",
                "vendor_code": str(row[12]).strip() if len(row) > 12 else "",
                "size": str(row[13]).strip() if len(row) > 13 else "",
                "cost": _number(row[14]) if len(row) > 14 else 0.0,
            }
        )
    return rows_by_nm


def _parse_existing_planning_sheet_rows(
    rows: list[list[Any]],
) -> tuple[dict[int, list[dict[str, Any]]], list[str]]:
    rows_by_nm: dict[int, list[dict[str, Any]]] = defaultdict(list)
    ordered_keys: list[str] = []
    seen_keys: set[str] = set()
    for row in rows:
        nm_id = _extract_nm_id_from_image_formula(row[0] if len(row) > 0 else "")
        vendor_code = str(row[1]).strip() if len(row) > 1 else ""
        if nm_id <= 0 or not vendor_code:
            continue
        entity_key = _planning_vendor_key(nm_id, vendor_code)
        if entity_key in seen_keys:
            continue
        seen_keys.add(entity_key)
        rows_by_nm[nm_id].append(
            {
                "barcode": "",
                "brand": str(row[3]).strip() if len(row) > 3 else "",
                "cluster": str(row[5]).strip() if len(row) > 5 else "",
                "vendor_code": vendor_code,
                "size": "",
                "cost": 0.0,
            }
        )
        ordered_keys.append(entity_key)
    return dict(rows_by_nm), ordered_keys


def _reorder_planning_rows(
    rows: list[PlanningRow],
    ordered_keys: list[str],
    *,
    append_new_rows: bool = True,
) -> list[PlanningRow]:
    if not ordered_keys:
        return rows

    rows_by_key: dict[str, PlanningRow] = {
        _planning_variant_key(item.nm_id, item.vendor_code, item.barcode, item.size): item
        for item in rows
    }
    ordered_rows: list[PlanningRow] = []
    used_keys: set[str] = set()
    for key in ordered_keys:
        item = rows_by_key.get(key)
        if item is None:
            continue
        ordered_rows.append(item)
        used_keys.add(key)
    if not append_new_rows:
        return ordered_rows
    for item in rows:
        key = _planning_variant_key(item.nm_id, item.vendor_code, item.barcode, item.size)
        if key not in used_keys:
            ordered_rows.append(item)
    return ordered_rows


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


def _month_bounds(anchor: date) -> tuple[date, date, int]:
    days_in_month = calendar.monthrange(anchor.year, anchor.month)[1]
    return date(anchor.year, anchor.month, 1), date(anchor.year, anchor.month, min(days_in_month, PLANNING_DAYS)), days_in_month


async def _read_planning_anchor(service, spreadsheet_id: str, fallback: date) -> date:
    try:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range=f"'{TITLE}'!AO2:AQ2",
                valueRenderOption="FORMATTED_VALUE",
            ).execute
        )
    except Exception:
        return fallback
    row = (result.get("values") or [[]])[0]
    if len(row) < 2:
        return fallback
    try:
        year = int(float(str(row[0]).strip()))
    except (TypeError, ValueError):
        year = fallback.year
    month_name = str(row[1]).strip().lower()
    month = next((idx for idx, name in enumerate(RU_MONTHS) if name.lower() == month_name), fallback.month)
    try:
        return date(year, month, 1)
    except ValueError:
        return fallback


async def _load_funnel_metrics(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> tuple[dict[int, dict[str, float]], dict[int, dict[int, int]]]:
    metrics: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    daily_orders: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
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
        metrics[nm_id]["order_count"] += int(row.order_count or 0)
        metrics[nm_id]["order_sum"] += float(row.order_sum or 0.0)
        metrics[nm_id]["buyout_count"] += int(row.buyout_count or 0)
        metrics[nm_id]["buyout_sum"] += float(row.buyout_sum or 0.0)
        if row.spp_price:
            metrics[nm_id]["spp_price_sum"] += float(row.spp_price or 0.0)
            metrics[nm_id]["spp_price_days"] += 1
        if row.buyout_pct:
            metrics[nm_id]["buyout_pct_sum"] += float(row.buyout_pct or 0.0)
            metrics[nm_id]["buyout_pct_days"] += 1
        daily_orders[nm_id][int(row.report_date.day)] += int(row.order_count or 0)
    return ({key: dict(value) for key, value in metrics.items()}, {key: dict(value) for key, value in daily_orders.items()})


async def _load_ad_spend(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> dict[int, float]:
    spend: dict[int, float] = defaultdict(float)
    async with get_session() as session:
        result = await session.execute(
            select(AdCampaignDaily.nm_id, func.sum(AdCampaignDaily.spend)).where(
                AdCampaignDaily.spreadsheet_id == spreadsheet_id,
                AdCampaignDaily.report_date >= date_from,
                AdCampaignDaily.report_date <= date_to,
            ).group_by(AdCampaignDaily.nm_id)
        )
        for nm_id, value in result.all():
            spend[int(nm_id or 0)] += float(value or 0.0)
    return dict(spend)


async def _load_mature_buyout_pct(
    spreadsheet_id: str,
    latest_date: date,
) -> dict[int, float]:
    mature_to = latest_date - timedelta(days=BUYOUT_MATURITY_DAYS)
    mature_from = mature_to - timedelta(days=BUYOUT_LOOKBACK_DAYS - 1)
    if mature_to < mature_from:
        return {}

    sums: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    async with get_session() as session:
        result = await session.execute(
            select(FunnelDaily).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date >= mature_from,
                FunnelDaily.report_date <= mature_to,
            )
        )
        rows = list(result.scalars().all())

    for row in rows:
        nm_id = int(row.nm_id or 0)
        if nm_id <= 0:
            continue
        sums[nm_id]["buyout_count"] += int(row.buyout_count or 0)
        sums[nm_id]["cancel_count"] += int(row.cancel_count or 0)
        if row.buyout_pct:
            sums[nm_id]["buyout_pct_sum"] += _normalize_ratio(float(row.buyout_pct or 0.0))
            sums[nm_id]["buyout_pct_days"] += 1

    result: dict[int, float] = {}
    for nm_id, data in sums.items():
        decided_qty = data["buyout_count"] + data["cancel_count"]
        if decided_qty > 0:
            result[nm_id] = max(0.0, min(1.0, data["buyout_count"] / decided_qty))
        elif data["buyout_pct_days"] > 0:
            result[nm_id] = max(0.0, min(1.0, data["buyout_pct_sum"] / data["buyout_pct_days"]))
    return result


async def _load_planning_manual_values(
    spreadsheet_id: str,
    month_start: date,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, Any]]:
    rows = await _fetch_planning_manual_rows(spreadsheet_id, month_start)
    return _split_planning_manual_rows(rows)


async def _fetch_planning_snapshot_rows(
    spreadsheet_id: str,
    month_start: date,
) -> list[ManualInputValue]:
    async with get_session() as session:
        result = await session.execute(
            select(ManualInputValue).where(
                ManualInputValue.spreadsheet_id == spreadsheet_id,
                ManualInputValue.report_date == month_start,
                ManualInputValue.entity_type.in_(
                    [PLANNING_SNAPSHOT_SETTINGS_ENTITY, PLANNING_SNAPSHOT_VARIANT_ENTITY]
                ),
            )
        )
        return list(result.scalars().all())


def _split_planning_snapshot_rows(
    rows: list[ManualInputValue],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    settings_values: dict[str, Any] = {}
    variant_values: dict[str, dict[str, Any]] = defaultdict(dict)
    for row in rows:
        try:
            value = json.loads(row.value_json)
        except Exception:
            value = row.value_json
        if row.entity_type == PLANNING_SNAPSHOT_SETTINGS_ENTITY and row.entity_key == PLANNING_SNAPSHOT_SETTINGS_KEY:
            settings_values[row.field_key] = value
        elif row.entity_type == PLANNING_SNAPSHOT_VARIANT_ENTITY:
            variant_values[row.entity_key][row.field_key] = value
    return settings_values, dict(variant_values)


def _overlay_planning_manual_values(
    snapshot_settings: dict[str, Any],
    snapshot_variants: dict[str, dict[str, Any]],
    manual_settings: dict[str, Any],
    manual_variants: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    merged_settings = dict(snapshot_settings)
    merged_settings.update(manual_settings)

    merged_variants = {
        entity_key: dict(field_values)
        for entity_key, field_values in snapshot_variants.items()
    }
    for entity_key, field_values in manual_variants.items():
        merged_variants.setdefault(entity_key, {}).update(field_values)
    return merged_settings, merged_variants


async def _fetch_planning_manual_rows(
    spreadsheet_id: str,
    month_start: date,
) -> list[ManualInputValue]:
    async with get_session() as session:
        result = await session.execute(
            select(ManualInputValue).where(
                ManualInputValue.spreadsheet_id == spreadsheet_id,
                ManualInputValue.report_date == month_start,
                ManualInputValue.entity_type.in_(
                    [PLANNING_SETTINGS_ENTITY, PLANNING_VARIANT_ENTITY, PLANNING_EXPENSE_ENTITY]
                ),
            )
        )
        return list(result.scalars().all())


def _split_planning_manual_rows(
    rows: list[ManualInputValue],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, Any]]:
    settings_values: dict[str, Any] = {}
    variant_values: dict[str, dict[str, Any]] = defaultdict(dict)
    expense_values: dict[str, Any] = {}
    for row in rows:
        try:
            value = json.loads(row.value_json)
        except Exception:
            value = row.value_json
        if row.entity_type == PLANNING_SETTINGS_ENTITY and row.entity_key == PLANNING_SETTINGS_KEY:
            settings_values[row.field_key] = value
        elif row.entity_type == PLANNING_VARIANT_ENTITY:
            variant_values[row.entity_key][row.field_key] = value
        elif row.entity_type == PLANNING_EXPENSE_ENTITY:
            expense_values[row.entity_key] = value
    return settings_values, dict(variant_values), expense_values


async def _find_previous_planning_month(
    spreadsheet_id: str,
    month_start: date,
) -> date | None:
    async with get_session() as session:
        result = await session.execute(
            select(func.max(ManualInputValue.report_date)).where(
                ManualInputValue.spreadsheet_id == spreadsheet_id,
                ManualInputValue.report_date < month_start,
                ManualInputValue.entity_type.in_(
                    [PLANNING_SETTINGS_ENTITY, PLANNING_VARIANT_ENTITY, PLANNING_EXPENSE_ENTITY]
                ),
            )
        )
        return result.scalar_one_or_none()


async def _clone_planning_manual_rows_to_month(
    rows: list[ManualInputValue],
    *,
    target_month: date,
) -> None:
    if not rows:
        return

    payload = [
        {
            "spreadsheet_id": row.spreadsheet_id,
            "telegram_id": row.telegram_id,
            "entity_type": row.entity_type,
            "entity_key": row.entity_key,
            "field_key": row.field_key,
            "report_date": target_month,
            "value_json": row.value_json,
        }
        for row in rows
    ]
    batch_size = 2000
    async with get_session() as session:
        for start in range(0, len(payload), batch_size):
            chunk = payload[start:start + batch_size]
            stmt = insert(ManualInputValue).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_manual_input_value_sheet_scope",
                set_={
                    "telegram_id": stmt.excluded.telegram_id,
                    "value_json": stmt.excluded.value_json,
                    "updated_at": func.now(),
                },
            )
            await session.execute(stmt)


async def _load_planning_manual_values_with_fallback(
    spreadsheet_id: str,
    month_start: date,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, Any], date | None, bool]:
    month_local_variant_fields = {
        FIELD_DRR_PCT,
        FIELD_INTERNAL_ADS,
        FIELD_EXTERNAL_ADS,
    }

    def _is_month_local_only_row(row: ManualInputValue) -> bool:
        return (
            (row.entity_type == PLANNING_SETTINGS_ENTITY and row.field_key == FIELD_DRR_MODE)
            or (row.entity_type == PLANNING_VARIANT_ENTITY and row.field_key in month_local_variant_fields)
        )

    current_rows = await _fetch_planning_manual_rows(spreadsheet_id, month_start)
    if current_rows:
        settings_values, variant_values, expense_values = _split_planning_manual_rows(current_rows)
        if variant_values or expense_values:
            return settings_values, variant_values, expense_values, month_start, False
    else:
        settings_values, variant_values, expense_values = {}, {}, {}

    fallback_month = await _find_previous_planning_month(spreadsheet_id, month_start)
    if fallback_month is None:
        return settings_values, variant_values, expense_values, month_start, False

    fallback_rows = await _fetch_planning_manual_rows(spreadsheet_id, fallback_month)
    if not fallback_rows:
        return settings_values, variant_values, expense_values, month_start, False

    existing_keys = {
        (row.entity_type, row.entity_key, row.field_key)
        for row in current_rows
    }
    rows_to_clone = [
        row
        for row in fallback_rows
        if (row.entity_type, row.entity_key, row.field_key) not in existing_keys
        and not _is_month_local_only_row(row)
    ]
    await _clone_planning_manual_rows_to_month(rows_to_clone, target_month=month_start)

    merged_rows_by_key: dict[tuple[str, str, str], ManualInputValue] = {
        (row.entity_type, row.entity_key, row.field_key): row
        for row in fallback_rows
        if not _is_month_local_only_row(row)
    }
    for row in current_rows:
        merged_rows_by_key[(row.entity_type, row.entity_key, row.field_key)] = row

    merged_settings, merged_variant, merged_expenses = _split_planning_manual_rows(list(merged_rows_by_key.values()))
    return merged_settings, merged_variant, merged_expenses, fallback_month, bool(rows_to_clone)


def _resolve_planning_source_period(planning_month_start: date, latest_date: date) -> tuple[date, date]:
    planning_month_start, planning_month_end, _ = _month_bounds(planning_month_start)
    today = msk_today()
    current_month_start, _, _ = _month_bounds(today)
    latest_month_start, _, _ = _month_bounds(latest_date)
    if planning_month_start < current_month_start:
        return planning_month_start, planning_month_end
    if planning_month_start == current_month_start:
        source_date_to = min(planning_month_end, msk_yesterday())
        if source_date_to < planning_month_start:
            source_date_to = planning_month_start
        return planning_month_start, source_date_to
    if planning_month_start <= latest_date:
        return planning_month_start, min(latest_date, planning_month_end)
    return latest_month_start, latest_date


async def load_or_build_planning_snapshot(
    service,
    spreadsheet_id: str,
    month_start: date,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    month_start = date(month_start.year, month_start.month, 1)
    existing_rows = await _fetch_planning_snapshot_rows(spreadsheet_id, month_start)
    if existing_rows:
        snapshot_settings, snapshot_variants = _split_planning_snapshot_rows(existing_rows)
        manual_settings, manual_variants, _ = await _load_planning_manual_values(
            spreadsheet_id,
            month_start,
        )
        return _overlay_planning_manual_values(
            snapshot_settings,
            snapshot_variants,
            manual_settings,
            manual_variants,
        )

    _, _, days_in_month = _month_bounds(month_start)
    latest_date = await _latest_funnel_date(spreadsheet_id)
    source_month_start, source_date_to = _resolve_planning_source_period(month_start, latest_date)
    rows, planning_manual_payload = await asyncio.gather(
        _build_planning_rows(service, spreadsheet_id, source_month_start, source_date_to, days_in_month),
        _load_planning_manual_values_with_fallback(spreadsheet_id, month_start),
    )
    manual_settings, manual_by_variant, _, _, _ = planning_manual_payload
    return await _upsert_planning_snapshot(
        spreadsheet_id,
        month_start,
        rows,
        days_in_month,
        manual_settings=manual_settings,
        manual_by_variant=manual_by_variant,
    )


async def _build_planning_rows(
    service,
    spreadsheet_id: str,
    month_start: date,
    date_to: date,
    days_in_month: int,
    *,
    article_state_override: dict[int, list[dict[str, Any]]] | None = None,
) -> list[PlanningRow]:
    article_state = article_state_override if article_state_override is not None else await _read_article_state(service, spreadsheet_id)
    # Run all DB queries in parallel — they're independent
    funnel_articles_task = FunnelDbService().get_unique_articles(spreadsheet_id)
    metrics_task = _load_funnel_metrics(spreadsheet_id, month_start, date_to)
    ad_spend_task = _load_ad_spend(spreadsheet_id, month_start, date_to)
    buyout_task = _load_mature_buyout_pct(spreadsheet_id, date_to)
    funnel_articles, (metrics_by_nm, _), ad_spend_by_nm, mature_buyout_pct_by_nm = await asyncio.gather(
        funnel_articles_task, metrics_task, ad_spend_task, buyout_task
    )
    funnel_by_nm = {int(article.get("nmId") or 0): article for article in funnel_articles}
    elapsed_days = max(1, (date_to - month_start).days + 1)
    plan_days = min(days_in_month, PLANNING_DAYS)

    rows: list[PlanningRow] = []
    source_nm_ids = sorted(set(article_state) if article_state else set(funnel_by_nm))
    for nm_id in source_nm_ids:
        article = funnel_by_nm.get(nm_id, {})
        variants = _aggregate_planning_variants(nm_id, article_state.get(nm_id) or [{}], article)
        metrics = metrics_by_nm.get(nm_id, {})
        order_count = int(metrics.get("order_count", 0))
        order_sum = float(metrics.get("order_sum", 0.0))
        buyout_count = int(metrics.get("buyout_count", 0))
        projected_qty = math.ceil(order_count / elapsed_days * plan_days) if order_count else 0
        if not projected_qty:
            projected_qty = max(0, int(round(float(article.get("ordersCount") or 0))))
        variant_count = max(1, len(variants))
        for variant in variants:
            vendor_code = str(variant.get("vendor_code") or "").strip()
            if not vendor_code:
                continue
            avg_check = order_sum / order_count if order_count else 0.0
            if not avg_check and metrics.get("spp_price_days"):
                avg_check = float(metrics.get("spp_price_sum", 0.0)) / float(metrics.get("spp_price_days", 1.0))
            raw_buyout_pct = float(mature_buyout_pct_by_nm.get(nm_id, 0.0))
            if not raw_buyout_pct:
                decided_qty = buyout_count + int(metrics.get("cancel_count", 0))
                raw_buyout_pct = buyout_count / decided_qty if decided_qty else 0.0
            if not raw_buyout_pct and metrics.get("buyout_pct_days"):
                raw_buyout_pct = _normalize_ratio(
                    float(metrics.get("buyout_pct_sum", 0.0)) / float(metrics.get("buyout_pct_days", 1.0))
                )
            buyout_pct = raw_buyout_pct or 0.8
            drr_pct = 0.0
            if order_sum:
                drr_pct = min(1.0, float(ad_spend_by_nm.get(nm_id, 0.0)) / order_sum)
            rows.append(
                PlanningRow(
                    nm_id=nm_id,
                    vendor_code=vendor_code,
                    barcode="",
                    size="",
                    brand=str(variant.get("brand") or article.get("brandName") or "").strip(),
                    category=str(article.get("subjectName") or article.get("subject") or "").strip(),
                    cluster=str(variant.get("cluster") or article.get("subjectName") or "").strip(),
                    cost=float(variant.get("cost") or 0.0),
                    advice_qty=max(0, int(round(projected_qty / variant_count))),
                    avg_check=round(avg_check, 2),
                    buyout_pct=max(0.0, min(1.0, buyout_pct)),
                    drr_pct=max(0.0, min(1.0, drr_pct)),
                    actual_orders=order_count,
                )
            )
    rows.sort(key=lambda item: (-item.advice_qty, item.vendor_code))
    return rows


def _blank_values(template: dict[str, Any], *, row_count: int) -> list[list[Any]]:
    source = template.get("values") or []
    values = [["" for _ in range(MAX_COLS)] for _ in range(row_count)]
    for r in range(min(6, len(source))):
        shifted = _shift_template_values_row(source[r], r + 1)
        for c in range(MAX_COLS):
            values[r][c] = shifted[c]
    return values


def _build_values(
    template: dict[str, Any],
    rows: list[PlanningRow],
    anchor: date,
    days_in_month: int,
    *,
    row_count: int,
    manual_settings: dict[str, Any] | None = None,
    manual_by_variant: dict[str, dict[str, Any]] | None = None,
    manual_expenses: dict[str, Any] | None = None,
) -> list[list[Any]]:
    manual_settings = manual_settings or {}
    manual_by_variant = manual_by_variant or {}
    manual_expenses = manual_expenses or {}
    values = _blank_values(template, row_count=row_count)
    values[1][40] = anchor.year
    values[1][41] = RU_MONTHS[anchor.month]
    values[3][BUYOUT_PCT_COL - 1] = ""
    drr_mode = str(manual_settings.get(FIELD_DRR_MODE) or "percent").strip().lower()
    use_fixed_internal_ads = drr_mode == "fixed"
    values[3][DRR_PCT_COL - 1] = not use_fixed_internal_ads
    values[3][INTERNAL_ADS_COL - 1] = use_fixed_internal_ads
    plan_days = min(days_in_month, PLANNING_DAYS)
    for index in range(PLANNING_DAYS):
        day = index + 1
        col = DAILY_START_COL + index
        values[4][col - 1] = day if day <= plan_days else ""
        if day <= plan_days:
            values[5][col - 1] = RU_WEEKDAYS[date(anchor.year, anchor.month, day).weekday()]
        else:
            values[5][col - 1] = ""

    for row_offset, item in enumerate(rows[: _data_capacity(row_count)], start=DATA_START_ROW):
        row = row_offset
        manual = _planning_variant_manual(
            manual_by_variant, item.nm_id, item.vendor_code, item.barcode, item.size
        )
        values[row - 1][1] = wb_image_formula(item.nm_id, image_size="c246x328", height=40, width=30)
        values[row - 1][2] = item.vendor_code
        values[row - 1][3] = item.barcode
        values[row - 1][4] = item.brand
        values[row - 1][5] = item.category
        values[row - 1][6] = item.cluster
        values[row - 1][7] = item.advice_qty
        month_plan = int(round(_manual_number(manual.get(FIELD_MONTH_PLAN), item.advice_qty)))
        values[row - 1][8] = month_plan
        base_daily_qty = month_plan // plan_days if plan_days else 0
        remainder = month_plan % plan_days if plan_days else 0
        for index in range(PLANNING_DAYS):
            col = DAILY_START_COL + index
            field_key = f"day_{index + 1:02d}"
            if index < plan_days:
                default_day = base_daily_qty + (1 if index < remainder else 0)
                values[row - 1][col - 1] = int(round(_manual_number(manual.get(field_key), default_day)))
            else:
                values[row - 1][col - 1] = ""
        avg_check = _manual_number(manual.get(FIELD_AVG_CHECK), item.avg_check)
        buyout_pct = _manual_ratio(manual.get(FIELD_BUYOUT_PCT), DEFAULT_PLANNED_BUYOUT_PCT)
        drr_pct = _manual_ratio(manual.get(FIELD_DRR_PCT), DEFAULT_PLANNING_DRR_PCT)
        internal_ads = int(round(_manual_number(manual.get(FIELD_INTERNAL_ADS), DEFAULT_PLANNING_INTERNAL_ADS)))
        external_ads = int(round(_manual_number(manual.get(FIELD_EXTERNAL_ADS), DEFAULT_PLANNING_EXTERNAL_ADS)))
        values[row - 1][AVG_CHECK_COL - 1] = avg_check
        values[row - 1][COST_COL - 1] = _my_products_average_cost_formula(row)
        values[row - 1][BUYOUT_PCT_COL - 1] = buyout_pct
        values[row - 1][DRR_PCT_COL - 1] = drr_pct
        values[row - 1][INTERNAL_ADS_COL - 1] = internal_ads
        values[row - 1][EXTERNAL_ADS_COL - 1] = external_ads
        values[row - 1][PLAN_COST_COL - 1] = f'=ЕСЛИОШИБКА($AX{row}*$AP{row};0)'
        values[row - 1][ORDER_REVENUE_COL - 1] = f'=ЕСЛИОШИБКА($I{row}*$AO{row};0)'
        values[row - 1][SALES_QTY_COL - 1] = f'=ЕСЛИОШИБКА(ОКРУГЛВНИЗ($I{row}*$AQ{row};0);0)'
        values[row - 1][SALES_REVENUE_COL - 1] = f'=ЕСЛИОШИБКА($AX{row}*$AO{row};0)'
        values[row - 1][PROFIT_COL - 1] = f'=ЕСЛИОШИБКА($AY{row}-$AV{row}-$AS{row}-$AT{row};0)'
        values[row - 1][MARGIN_COL - 1] = f'=ЕСЛИОШИБКА($AZ{row}/$AY{row};0)'
        values[row - 1][ROI_COL - 1] = f'=ЕСЛИОШИБКА($AZ{row}/$AV{row};0)'

    for offset, (label, _patterns) in enumerate(OPERATION_EXPENSES, start=EXPENSE_START_ROW):
        values[offset - 1][EXPENSE_LABEL_COL - 1] = label
        values[offset - 1][EXPENSE_VALUE_COL - 1] = _planning_expense_value(label, manual_expenses)
    return values


async def _write_values(service, spreadsheet_id: str, values: list[list[Any]]) -> None:
    """Full write — used only on sheet creation."""
    last_col = _col_letter(MAX_COLS)
    await _run_sync(
        service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!A1:{last_col}{len(values)}",
            valueInputOption="USER_ENTERED",
            body={"values": values},
        ).execute
    )


async def _write_data_only(
    service,
    spreadsheet_id: str,
    rows: list,
    anchor: date,
    days_in_month: int,
    manual_settings: dict,
    manual_by_variant: dict,
    manual_expenses: dict,
    *,
    row_count: int,
    structural_refresh: bool = False,
) -> None:
    """Refresh write — update month-dependent values only, keep row order and static metadata."""
    plan_days = min(days_in_month, PLANNING_DAYS)
    use_fixed_internal_ads = str(manual_settings.get(FIELD_DRR_MODE) or "percent").strip().lower() == "fixed"
    control_data = [
        {
            "range": f"'{TITLE}'!AR4:AS4",
            "values": [[not use_fixed_internal_ads, use_fixed_internal_ads]],
        }
    ]
    data_row_count = min(len(rows), _data_capacity(row_count))
    if data_row_count <= 0:
        await _run_sync(
            service.spreadsheets().values().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"valueInputOption": "USER_ENTERED", "data": control_data},
            ).execute
        )
        return
    last_row = DATA_START_ROW + data_row_count - 1

    # Prepare column data
    bg_data = []       # B:G metadata; only for structural refresh
    h_data = []        # H (advice_qty): always refresh
    i_data = []        # I (col 9): monthly plan qty
    jan_data = []      # J:AN (cols 10-40): daily plan
    ao_data = []       # AO (col 41): avg_check
    ap_data = []       # AP (col 42): cost formula
    aq_data = []       # AQ (col 43): buyout_pct
    ar_data = []       # AR (col 44): manual percent mode value
    as_at_data = []    # AS:AT (cols 45-46): manual fixed + external ads
    av_bb_data = []    # AV:BB (cols 48-54): derived formulas
    bd_data = []       # BD (col 56): static expense labels (BE is merged with BD)
    bf_data = []       # BF (col 58): manual/month expense values

    for idx, item in enumerate(rows[:data_row_count]):
        row_num = DATA_START_ROW + idx
        manual = _planning_variant_manual(
            manual_by_variant, item.nm_id, item.vendor_code, item.barcode, item.size
        )
        month_plan = int(round(_manual_number(manual.get(FIELD_MONTH_PLAN), item.advice_qty)))
        base_daily_qty = month_plan // plan_days if plan_days else 0
        remainder = month_plan % plan_days if plan_days else 0

        if structural_refresh:
            bg_data.append([
                wb_image_formula(item.nm_id, image_size="c246x328", height=40, width=30),
                item.vendor_code,
                item.barcode,
                item.brand,
                item.category,
                item.cluster,
            ])
        h_data.append([item.advice_qty])

        # I
        i_data.append([month_plan])

        # J:AN (daily)
        daily = []
        for index in range(PLANNING_DAYS):
            field_key = f"day_{index + 1:02d}"
            if index < plan_days:
                default_day = base_daily_qty + (1 if index < remainder else 0)
                daily.append(int(round(_manual_number(manual.get(field_key), default_day))))
            else:
                daily.append("")
        jan_data.append(daily)

        # AO
        avg_check = _manual_number(manual.get(FIELD_AVG_CHECK), item.avg_check)
        ao_data.append([avg_check])
        ap_data.append([_my_products_average_cost_formula(row_num)])

        # AQ
        buyout_pct = _manual_ratio(manual.get(FIELD_BUYOUT_PCT), DEFAULT_PLANNED_BUYOUT_PCT)
        aq_data.append([buyout_pct])

        # AR:AT are always manual, with defaults for untouched months.
        drr_pct = _manual_ratio(manual.get(FIELD_DRR_PCT), DEFAULT_PLANNING_DRR_PCT)
        internal_ads = int(round(_manual_number(manual.get(FIELD_INTERNAL_ADS), DEFAULT_PLANNING_INTERNAL_ADS)))
        external_ads = int(round(_manual_number(manual.get(FIELD_EXTERNAL_ADS), DEFAULT_PLANNING_EXTERNAL_ADS)))
        ar_data.append([drr_pct])
        as_at_data.append([internal_ads, external_ads])
        av_bb_data.append([
            f'=ЕСЛИОШИБКА($AX{row_num}*$AP{row_num};0)',
            f'=ЕСЛИОШИБКА($I{row_num}*$AO{row_num};0)',
            f'=ЕСЛИОШИБКА(ОКРУГЛВНИЗ($I{row_num}*$AQ{row_num};0);0)',
            f'=ЕСЛИОШИБКА($AX{row_num}*$AO{row_num};0)',
            f'=ЕСЛИОШИБКА($AY{row_num}-$AV{row_num}-$AS{row_num}-$AT{row_num};0)',
            f'=ЕСЛИОШИБКА($AZ{row_num}/$AY{row_num};0)',
            f'=ЕСЛИОШИБКА($AZ{row_num}/$AV{row_num};0)',
        ])

    for label, _patterns in OPERATION_EXPENSES:
        bd_data.append([label])
        bf_data.append([_planning_expense_value(label, manual_expenses)])

    batch_data = list(control_data)
    if structural_refresh:
        batch_data.append({"range": f"'{TITLE}'!B{DATA_START_ROW}:G{last_row}", "values": bg_data})
    batch_data.extend([
        {"range": f"'{TITLE}'!H{DATA_START_ROW}:H{last_row}", "values": h_data},
        {"range": f"'{TITLE}'!I{DATA_START_ROW}:I{last_row}", "values": i_data},
        {"range": f"'{TITLE}'!J{DATA_START_ROW}:AN{last_row}", "values": jan_data},
        {"range": f"'{TITLE}'!AO{DATA_START_ROW}:AO{last_row}", "values": ao_data},
        {"range": f"'{TITLE}'!AP{DATA_START_ROW}:AP{last_row}", "values": ap_data},
    ])
    batch_data.append({"range": f"'{TITLE}'!AQ{DATA_START_ROW}:AQ{last_row}", "values": aq_data})
    batch_data.append({"range": f"'{TITLE}'!AR{DATA_START_ROW}:AR{last_row}", "values": ar_data})
    batch_data.append({"range": f"'{TITLE}'!AS{DATA_START_ROW}:AT{last_row}", "values": as_at_data})
    batch_data.append({"range": f"'{TITLE}'!AV{DATA_START_ROW}:BB{last_row}", "values": av_bb_data})
    batch_data.append({
        "range": f"'{TITLE}'!BD{EXPENSE_START_ROW}:BD{EXPENSE_START_ROW + len(OPERATION_EXPENSES) - 1}",
        "values": bd_data,
    })
    batch_data.append({
        "range": f"'{TITLE}'!BF{EXPENSE_START_ROW}:BF{EXPENSE_START_ROW + len(OPERATION_EXPENSES) - 1}",
        "values": bf_data,
    })
    if structural_refresh and last_row < row_count:
        tail_width = ROI_COL - 2 + 1  # B:BB
        batch_data.append({
            "range": f"'{TITLE}'!B{last_row + 1}:BB{row_count}",
            "values": [[""] * tail_width for _ in range(row_count - last_row)],
        })

    await _run_sync(
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"valueInputOption": "USER_ENTERED", "data": batch_data},
        ).execute
    )


def _control_requests(sheet_id: int, anchor: date) -> list[dict[str, Any]]:
    checkbox_validation = {
        "condition": {"type": "BOOLEAN"},
        "strict": True,
        "showCustomUi": True,
    }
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
    requests: list[dict[str, Any]] = []
    for row, col in ((4, DRR_PCT_COL), (4, INTERNAL_ADS_COL)):
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row - 1,
                        "endRowIndex": row,
                        "startColumnIndex": col - 1,
                        "endColumnIndex": col,
                    },
                    "cell": {"dataValidation": checkbox_validation},
                    "fields": "dataValidation",
                }
            }
        )
    for start_row, end_row, start_col, end_col, validation in (
        (2, 3, 41, 41, year_validation),
        (2, 3, 42, 43, month_validation),
    ):
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row - 1,
                        "endRowIndex": end_row,
                        "startColumnIndex": start_col - 1,
                        "endColumnIndex": end_col,
                    },
                    "cell": {"dataValidation": validation},
                    "fields": "dataValidation",
                }
            }
        )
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

    # Fast path for month-switch refresh: 1 batchGet read, no metadata fetch.
    # Structural refresh (nightly) intentionally bypasses this path so that the
    # row set is re-synced with active items from "Мои товары":
    #   - inactive items disappear
    #   - new active items are appended
    latest_date_task = _latest_funnel_date(spreadsheet_id)
    sheet_id = None
    is_new_sheet = False
    rows_by_nm: dict[int, list[dict[str, Any]]] = defaultdict(list)
    ordered_variant_keys: list[str] = []
    metadata_refresh_needed = structural_refresh
    if structural_refresh:
        batch_get_task = _run_sync(
            service.spreadsheets().values().batchGet(
                spreadsheetId=spreadsheet_id,
                ranges=[f"'{TITLE}'!AO2:AP2", "'Мои товары'!A4:P"],
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
        latest_date, batch_result = await asyncio.gather(latest_date_task, batch_get_task)
        ranges = batch_result.get("valueRanges", [])
        anchor_row = (ranges[0].get("values") or [[]])[0] if len(ranges) > 0 else []
        article_rows = (ranges[1].get("values") or []) if len(ranges) > 1 else []
        for row in article_rows:
            try:
                nm_id = int(row[7]) if len(row) > 7 and str(row[7]).strip() else 0
            except (TypeError, ValueError):
                nm_id = 0
            if nm_id <= 0:
                continue
            active = True
            if len(row) > 15:
                active_raw = row[15]
                if isinstance(active_raw, bool):
                    active = active_raw
                else:
                    active = str(active_raw).strip().lower() not in {"false", "0", "нет", "no", "ложь", ""}
            if not active:
                continue
            groups = [str(row[idx]).strip() for idx in (4, 5, 6) if len(row) > idx and str(row[idx]).strip()]
            vendor_code = str(row[12]).strip() if len(row) > 12 else ""
            barcode = str(row[1]).strip() if len(row) > 1 else ""
            size = str(row[13]).strip() if len(row) > 13 else ""
            rows_by_nm[nm_id].append({
                "barcode": barcode,
                "brand": str(row[2]).strip() if len(row) > 2 else "",
                "cluster": groups[0] if groups else "",
                "vendor_code": vendor_code,
                "size": size,
                "cost": _number(row[14]) if len(row) > 14 else 0.0,
            })
            if vendor_code:
                vendor_key = _planning_vendor_key(nm_id, vendor_code)
                if vendor_key not in ordered_variant_keys:
                    ordered_variant_keys.append(vendor_key)
    else:
        try:
            batch_result = await _run_sync(
                service.spreadsheets().values().batchGet(
                    spreadsheetId=spreadsheet_id,
                    ranges=[f"'{TITLE}'!AO2:AP2", f"'{TITLE}'!B{DATA_START_ROW}:C"],
                    valueRenderOption="FORMULA",
                ).execute
            )
            latest_date = await latest_date_task
            ranges = batch_result.get("valueRanges", [])
            anchor_row = (ranges[0].get("values") or [[]])[0] if len(ranges) > 0 else []
            existing_rows = (ranges[1].get("values") or []) if len(ranges) > 1 else []
            rows_by_nm, ordered_variant_keys = _parse_existing_planning_sheet_rows(existing_rows)
            if not rows_by_nm or not ordered_variant_keys:
                metadata_refresh_needed = True
        except HttpError:
            is_new_sheet = True
    if is_new_sheet:
        batch_get_task = _run_sync(
            service.spreadsheets().values().batchGet(
                spreadsheetId=spreadsheet_id,
                ranges=[f"'{TITLE}'!AO2:AP2", "'Мои товары'!A4:P"],
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
        latest_date, batch_result = await asyncio.gather(latest_date_task, batch_get_task)
        ranges = batch_result.get("valueRanges", [])
        anchor_row = (ranges[0].get("values") or [[]])[0] if len(ranges) > 0 else []
        article_rows = (ranges[1].get("values") or []) if len(ranges) > 1 else []
        rows_by_nm: dict[int, list[dict[str, Any]]] = defaultdict(list)
        ordered_variant_keys: list[str] = []
        for row in article_rows:
            try:
                nm_id = int(row[7]) if len(row) > 7 and str(row[7]).strip() else 0
            except (TypeError, ValueError):
                nm_id = 0
            if nm_id <= 0:
                continue
            active = True
            if len(row) > 15:
                active_raw = row[15]
                if isinstance(active_raw, bool):
                    active = active_raw
                else:
                    active = str(active_raw).strip().lower() not in {"false", "0", "нет", "no", "ложь", ""}
            if not active:
                continue
            groups = [str(row[idx]).strip() for idx in (4, 5, 6) if len(row) > idx and str(row[idx]).strip()]
            vendor_code = str(row[12]).strip() if len(row) > 12 else ""
            barcode = str(row[1]).strip() if len(row) > 1 else ""
            size = str(row[13]).strip() if len(row) > 13 else ""
            rows_by_nm[nm_id].append({
                "barcode": barcode,
                "brand": str(row[2]).strip() if len(row) > 2 else "",
                "cluster": groups[0] if groups else "",
                "vendor_code": vendor_code,
                "size": size,
                "cost": _number(row[14]) if len(row) > 14 else 0.0,
            })
            if vendor_code:
                vendor_key = _planning_vendor_key(nm_id, vendor_code)
                if vendor_key not in ordered_variant_keys:
                    ordered_variant_keys.append(vendor_key)

    if len(anchor_row) >= 2 and anchor_row[0] and anchor_row[1]:
        try:
            year = int(float(str(anchor_row[0]).strip()))
        except (TypeError, ValueError):
            year = latest_date.year
        month_name = str(anchor_row[1]).strip().lower()
        month = next((idx for idx, name in enumerate(RU_MONTHS) if name.lower() == month_name), latest_date.month)
        try:
            planning_anchor = date(year, month, 1)
        except ValueError:
            planning_anchor = date(latest_date.year, latest_date.month, 1)
    else:
        planning_anchor = date(latest_date.year, latest_date.month, 1)

    planning_month_start, planning_month_end, days_in_month = _month_bounds(planning_anchor)
    source_month_start, source_date_to = _resolve_planning_source_period(planning_month_start, latest_date)
    rows, planning_manual_payload = await asyncio.gather(
        _build_planning_rows(service, spreadsheet_id, source_month_start, source_date_to, days_in_month, article_state_override=rows_by_nm),
        _load_planning_manual_values_with_fallback(spreadsheet_id, planning_month_start),
    )
    rows = _reorder_planning_rows(
        rows,
        ordered_variant_keys,
        append_new_rows=is_new_sheet or metadata_refresh_needed,
    )
    target_row_count = _target_row_count(len(rows))
    sheet_id: int | None = None
    needs_sheet_prepare = is_new_sheet or target_row_count > MAX_ROWS
    if needs_sheet_prepare:
        sheet_id, is_new_sheet = await _prepare_sheet_for_refresh(
            service,
            spreadsheet_id,
            template,
            row_count=target_row_count,
        )
    manual_settings, manual_by_variant, manual_expenses, manual_source_month, copied_from_previous_month = planning_manual_payload

    logger.info(
        f"Planning: rows={len(rows)}, month={planning_anchor.year}-{planning_anchor.month:02d}, "
        f"source_period={source_month_start}..{source_date_to}"
    )
    if copied_from_previous_month and manual_source_month is not None:
        logger.info(
            f"Planning: no manual data for {planning_month_start}, "
            f"copied previous month state from {manual_source_month}"
        )
    if is_new_sheet:
        values = _build_values(
            template,
            rows,
            planning_anchor,
            days_in_month,
            row_count=target_row_count,
            manual_settings=manual_settings,
            manual_by_variant=manual_by_variant,
            manual_expenses=manual_expenses,
        )
        await _apply_requests(
            service,
            spreadsheet_id,
            _dimension_requests(sheet_id, template, row_count=target_row_count),
            "Planning dimensions",
        )
        await _write_values(service, spreadsheet_id, values)
        await _apply_requests(
            service,
            spreadsheet_id,
            _style_requests(sheet_id, template, row_count=target_row_count),
            "Planning styles",
        )
        await _apply_requests(service, spreadsheet_id, _white_border_requests(sheet_id), "Planning white borders")
        await _apply_requests(
            service,
            spreadsheet_id,
            _article_fill_requests(sheet_id, row_count=target_row_count),
            "Planning article fill",
        )
        await _apply_requests(service, spreadsheet_id, _note_requests(sheet_id), "Planning notes")
        await _apply_requests(
            service,
            spreadsheet_id,
            _number_format_requests(sheet_id, row_count=target_row_count),
            "Planning number formats",
        )
        await _apply_requests(service, spreadsheet_id, _control_requests(sheet_id, planning_anchor), "Planning controls")
        await apply_prototype_tab_layout(service, spreadsheet_id)
    else:
        # Interactive refresh writes only month-dependent values.
        # Structural refresh (nightly) also re-syncs B:H/AP and clears stale rows,
        # but still does not re-apply formatting.
        await _write_data_only(
            service, spreadsheet_id, rows, planning_anchor, days_in_month,
            manual_settings, manual_by_variant, manual_expenses,
            row_count=target_row_count,
            structural_refresh=metadata_refresh_needed,
        )
        if target_row_count > MAX_ROWS:
            await _apply_requests(
                service,
                spreadsheet_id,
                _refresh_safe_dimension_requests(
                    _dimension_requests(sheet_id, template, row_count=target_row_count)
                ),
                "Planning expanded dimensions",
            )
            await _apply_requests(
                service,
                spreadsheet_id,
                _style_requests(sheet_id, template, row_count=target_row_count),
                "Planning expanded styles",
            )
            await _apply_requests(
                service,
                spreadsheet_id,
                _article_fill_requests(sheet_id, row_count=target_row_count),
                "Planning expanded article fill",
            )
            await _apply_requests(
                service,
                spreadsheet_id,
                _number_format_requests(sheet_id, row_count=target_row_count),
                "Planning expanded number formats",
            )
    await _upsert_planning_snapshot(
        spreadsheet_id,
        planning_month_start,
        rows,
        days_in_month,
        manual_settings=manual_settings,
        manual_by_variant=manual_by_variant,
    )
    logger.success(f"'{TITLE}' ready: https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build 'Планирование' sheet from DB-backed client data.")
    parser.add_argument("--template-json", default=DEFAULT_TEMPLATE_JSON)
    parser.add_argument("--spreadsheet-id", default=settings.master_template_spreadsheet_id or DEFAULT_SPREADSHEET_ID)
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
