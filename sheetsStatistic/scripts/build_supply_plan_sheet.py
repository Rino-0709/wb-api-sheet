from __future__ import annotations

import argparse
import asyncio
import gzip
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
from database.models import (
    FunnelDaily,
    ManualInputValue,
    SupplierSaleRaw,
    UserSheet,
    WarehouseRankingInfluence,
    WarehouseSnapshot,
)
from database.session import get_session
from services.sheets.auth import get_sheets_service
from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.storage.funnel_db import FunnelDbService
from services.storage.warehouses_sync import FBS_WAREHOUSE_NAME
from utils.encryption import decrypt_key
from services.wildberries.images import wb_image_formula
from services.wildberries.images import wb_product_link_formula
from utils.date_utils import msk_today


TOTAL_WAREHOUSE_NAME = "Всего находится на складах"
TO_CUSTOMER_WAREHOUSE_NAME = "В пути до получателей"
RETURN_WAREHOUSE_NAME = "В пути возвраты на склад WB"


TITLE = "План поставок"
DEFAULT_TEMPLATE_JSON = str(Path(__file__).resolve().parents[1] / "templates" / "supply_plan_template.json.gz")
DEFAULT_SPREADSHEET_ID = settings.master_template_spreadsheet_id

REQUEST_CHUNK = 900
STATIC_ROWS = 15
DATA_START_ROW = 16
SUPPLY_TARGET_DAYS = 30
DEFAULT_ANALYSIS_DATE_FROM = date(2026, 4, 1)
DEFAULT_ANALYSIS_DATE_TO = date(2026, 4, 30)

DISTRICTS = [
    "Центральный Федеральный округ",
    "Южный Федеральный округ",
    "Приволжский Федеральный округ",
    "Сибирский Федеральный округ",
    "Северо-Западный Федеральный округ",
    "Северо-Кавказский Федеральный округ",
    "Уральский Федеральный округ",
    "Дальневосточный Федеральный округ",
    "Белорусь",
    "Казахстан",
]

DISTRICT_TO_INFLUENCE_REGION = {
    "Центральный Федеральный округ": "Центральный",
    "Южный Федеральный округ": "Южный + Северо-Кавказский",
    "Приволжский Федеральный округ": "Приволжский",
    "Сибирский Федеральный округ": "Сибирский",
    "Северо-Западный Федеральный округ": "Северо-Западный",
    "Северо-Кавказский Федеральный округ": "Южный + Северо-Кавказский",
    "Уральский Федеральный округ": "Уральский",
    "Дальневосточный Федеральный округ": "Дальневосточный",
    "Белорусь": "Беларусь",
    "Беларусь": "Беларусь",
    "Казахстан": "Казахстан",
}

DISTRICT_WAREHOUSE_KEYS = {
    "Центральный Федеральный округ": {
        "алексин",
        "белаядача",
        "белыестолбы",
        "владимир",
        "воронеж",
        "коледино",
        "котовск",
        "подольск",
        "рязаньтюшевское",
        "тула",
        "электросталь",
    },
    "Южный Федеральный округ": {
        "волгоград",
        "краснодар",
    },
    "Приволжский Федеральный округ": {
        "казань",
        "новосемейкино",
        "пенза",
        "сарапул",
    },
    "Сибирский Федеральный округ": {
        "барнаул",
        "новосибирск",
        "сцбарнаул",
    },
    "Северо-Западный Федеральный округ": {
        "калининград",
        "обухово",
        "спбшушары",
    },
    "Северо-Кавказский Федеральный округ": {
        "невинномысск",
    },
    "Уральский Федеральный округ": {
        "перспективный",
    },
    "Дальневосточный Федеральный округ": {
        "владивосток",
    },
    "Белорусь": set(),
    "Беларусь": set(),
    "Казахстан": {
        "актобе",
        "алматыатакент",
        "астана",
    },
}

WAREHOUSE_ALIAS_BY_KEY = {
    "алексин": "тула",
    "астана": "астана",
    "белаядача": "белаядача",
    "белыестолбы": "белыестолбы",
    "владимир": "владимир",
    "волгоград": "волгоград",
    "воронеж": "воронеж",
    "владивосток": "владивосток",
    "екатеринбургперспективная14": "перспективный",
    "сцбарнаул": "сцбарнаул",
    "казань": "казань",
    "коледино": "коледино",
    "котовск": "котовск",
    "краснодар": "краснодар",
    "невинномысск": "невинномысск",
    "новосемейкино": "новосемейкино",
    "обухово": "обухово",
    "пенза": "пенза",
    "перспективный": "перспективный",
    "рязантьюшевское": "рязантьюшевское",
    "самарановосемейкино": "новосемейкино",
    "сарапул": "сарапул",
    "складспбшушарымосковск": "спбшушары",
    "спбшушары": "спбшушары",
    "тула": "тула",
    "электросталь": "электросталь",
}

FBS_COL = 22  # V — FBS stock column (seller-declared inventory)
REGION_START_COL = 24  # X (shifted +1 for FBS column)
DISTRICT_START_COLS = [REGION_START_COL + index * 3 for index in range(len(DISTRICTS))]
KPI_START_COL = REGION_START_COL + len(DISTRICTS) * 3
PLAN_START_COL = KPI_START_COL + 11
REGION_PRIORITY_COL = PLAN_START_COL + 9
TECH_SHEET = "_Технический"
TECH_HELPER_COST_COL = 6  # F on '_Технический'
TECH_HELPER_UNITS_COL = 7  # G on '_Технический'
MAX_COLS = REGION_PRIORITY_COL + 1
FIELD_OWN_STOCK = "Остаток на своем складе/ФФ"


async def _run_sync(func):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, func)


def _col_letter(n: int) -> str:
    result = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


async def _delete_sheet_if_exists(service, spreadsheet_id: str, title: str) -> None:
    meta = await _run_sync(
        service.spreadsheets().get(spreadsheetId=spreadsheet_id, fields="sheets.properties").execute
    )
    sheet_id = None
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        if props.get("title") == title:
            sheet_id = props.get("sheetId")
            break
    if sheet_id is None:
        return
    await _run_sync(
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": [{"deleteSheet": {"sheetId": sheet_id}}]},
        ).execute
    )
    logger.info(f"Deleted existing sheet '{title}'")


async def _get_sheet_properties(
    service,
    spreadsheet_id: str,
    title: str,
) -> dict[str, Any] | None:
    meta = await _run_sync(
        service.spreadsheets()
        .get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title,index,gridProperties(rowCount,columnCount)))",
        )
        .execute
    )
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        if props.get("title") == title:
            return props
    return None


async def _copy_sheet_from_prototype(
    service,
    *,
    prototype_spreadsheet_id: str,
    destination_spreadsheet_id: str,
    title: str,
) -> int | None:
    if (
        not prototype_spreadsheet_id
        or prototype_spreadsheet_id == destination_spreadsheet_id
    ):
        return None
    source_props = await _get_sheet_properties(service, prototype_spreadsheet_id, title)
    if not source_props:
        return None
    response = await _run_sync(
        service.spreadsheets()
        .sheets()
        .copyTo(
            spreadsheetId=prototype_spreadsheet_id,
            sheetId=int(source_props["sheetId"]),
            body={"destinationSpreadsheetId": destination_spreadsheet_id},
        )
        .execute
    )
    copied_sheet_id = int(response["sheetId"])
    copied_title = str(response.get("title") or "")
    if copied_title and copied_title != title:
        await _run_sync(
            service.spreadsheets()
            .batchUpdate(
                spreadsheetId=destination_spreadsheet_id,
                body={
                    "requests": [
                        {
                            "updateSheetProperties": {
                                "properties": {
                                    "sheetId": copied_sheet_id,
                                    "title": title,
                                },
                                "fields": "title",
                            }
                        }
                    ]
                },
            )
            .execute
        )
    return copied_sheet_id


@dataclass(slots=True)
class ArticleRecord:
    nm_id: int
    vendor_code: str
    cluster: str
    brand: str
    category: str
    own_stock: int = 0
    cost_per_unit: float = 0.0
    profit_sort: float = 0.0
    units_per_box: float = 0.0
    supplier_delivery_days: float = 0.0
    wb_delivery_days: float = 0.0
    decision_days: float = 0.0


@dataclass(slots=True)
class SupplyRow:
    article: ArticleRecord
    barcode: str
    size: str
    stock: int
    sales_count: int
    sales_sum: float
    weighted_speed: float
    stock_days_count: int
    warehouse_stock: dict[str, int]
    warehouse_buyouts: dict[str, int]
    warehouse_inbound: dict[str, int]


def _load_template(path: str) -> dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        template = json.load(fh)
    for style in (template.get("styles") or {}).values():
        if style.get("verticalAlignment") == "CENTER":
            style["verticalAlignment"] = "MIDDLE"
    return template


def _date_value(day: date) -> str:
    return day.strftime("%d.%m.%Y")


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


def _my_products_lookup_expr(row: int, target_col: str, fallback: Any = 0) -> str:
    fallback_value = str(fallback).replace(",", ".")
    return (
        f"ЕСЛИОШИБКА("
        f"ИНДЕКС('Мои товары'!${target_col}:${target_col};ПОИСКПОЗ($C{row};'Мои товары'!$B:$B;0));"
        f"ЕСЛИОШИБКА("
        f"ИНДЕКС('Мои товары'!${target_col}:${target_col};"
        f"ПОИСКПОЗ(1;('Мои товары'!$M:$M=$B{row})*('Мои товары'!$N:$N=$E{row});0));"
        f"ЕСЛИОШИБКА("
        f"ИНДЕКС('Мои товары'!${target_col}:${target_col};ПОИСКПОЗ($B{row};'Мои товары'!$M:$M;0));"
        f"{fallback_value}"
        f")"
        f")"
        f")"
    )


def _my_products_lookup_formula(row: int, target_col: str, fallback: Any = 0) -> str:
    return "=" + _my_products_lookup_expr(row, target_col, fallback)


def _my_products_positive_lookup_formula(row: int, target_col: str, fallback: Any = 1) -> str:
    lookup = _my_products_lookup_expr(row, target_col, fallback)
    fallback_value = str(fallback).replace(",", ".")
    return f'=ЕСЛИОШИБКА(ЕСЛИ({lookup}>0;{lookup};{fallback_value});{fallback_value})'


def _warehouse_key(value: str) -> str:
    text = str(value or "").casefold()
    for old, new in {
        "ё": "е",
        "...": "",
        "склад": "",
        "сц": "",
        "(": "",
        ")": "",
        "-": "",
        ".": "",
        ",": "",
        "/": "",
    }.items():
        text = text.replace(old, new)
    key = "".join(ch for ch in text if ch.isalnum())
    return WAREHOUSE_ALIAS_BY_KEY.get(key, key)


def _formula_number(value: float) -> str:
    return f"{float(value):.8f}".replace(".", ",")


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in {"false", "ложь", "нет", "0"}:
        return False
    return True


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    try:
        serial = int(float(text))
        return date(1899, 12, 30) + timedelta(days=serial)
    except Exception:
        return None


async def _read_start_date(service, spreadsheet_id: str) -> date:
    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range="'Дата'!B2",
            valueRenderOption="UNFORMATTED_VALUE",
        ).execute
    )
    rows = result.get("values", [])
    parsed = _parse_date(rows[0][0] if rows and rows[0] else "")
    if parsed is None:
        raise ValueError("Дата!B2 is empty or invalid")
    return parsed


async def _read_supply_plan_selected_period(
    service,
    spreadsheet_id: str,
    *,
    latest_date: date,
) -> tuple[date, date]:
    fallback_from = min(DEFAULT_ANALYSIS_DATE_FROM, latest_date)
    fallback_to = min(DEFAULT_ANALYSIS_DATE_TO, latest_date)
    if fallback_to < fallback_from:
        fallback_from = fallback_to

    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!B2:C2",
            valueRenderOption="UNFORMATTED_VALUE",
        ).execute
    )
    rows = result.get("values", [])
    cells = rows[0] if rows else []
    parsed_from = _parse_date(cells[0] if len(cells) > 0 else "")
    parsed_to = _parse_date(cells[1] if len(cells) > 1 else "")

    selected_from = parsed_from or fallback_from
    selected_to = parsed_to or fallback_to
    selected_from = min(selected_from, latest_date)
    selected_to = min(selected_to, latest_date)
    if selected_to < selected_from:
        selected_to = selected_from
    return selected_from, selected_to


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
    try:
        return (1, float(text.replace(",", ".")), text)
    except ValueError:
        return (2, 0.0, text.casefold())


async def _get_latest_inventory_date(spreadsheet_id: str) -> date | None:
    today = msk_today()
    async with get_session() as session:
        result = await session.execute(
            select(WarehouseSnapshot.report_date)
            .where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                WarehouseSnapshot.report_date <= today,
            )
            .order_by(WarehouseSnapshot.report_date.desc())
            .limit(1)
        )
        warehouse_date = result.scalar_one_or_none()
        if warehouse_date is not None:
            return warehouse_date
        result = await session.execute(
            select(SupplierSaleRaw.report_date)
            .where(
                SupplierSaleRaw.spreadsheet_id == spreadsheet_id,
                SupplierSaleRaw.report_date <= today,
            )
            .order_by(SupplierSaleRaw.report_date.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()


async def _load_latest_manual_own_stock(spreadsheet_id: str, date_to: date) -> dict[str, int]:
    values: dict[str, int] = {}
    async with get_session() as session:
        result = await session.execute(
            select(ManualInputValue).where(
                ManualInputValue.spreadsheet_id == spreadsheet_id,
                ManualInputValue.entity_type == "sku",
                ManualInputValue.field_key == FIELD_OWN_STOCK,
                ManualInputValue.report_date <= date_to,
            ).order_by(
                ManualInputValue.entity_key.asc(),
                ManualInputValue.report_date.desc(),
                ManualInputValue.updated_at.desc(),
            )
        )
        for row in result.scalars().all():
            if row.entity_key in values:
                continue
            try:
                raw = json.loads(row.value_json)
            except Exception:
                raw = row.value_json
            values[row.entity_key] = int(round(_number(raw)))
    return values


async def _read_article_state(service, spreadsheet_id: str) -> dict[int, dict[str, Any]]:
    try:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range="'Мои товары'!A4:P",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
    except Exception as exc:
        logger.warning(f"Cannot read 'Мои товары', using DB metadata only: {exc}")
        return {}
    state: dict[int, dict[str, Any]] = {}
    for row in result.get("values", []):
        try:
            nm_id = int(row[7]) if len(row) > 7 and str(row[7]).strip() else 0
        except (TypeError, ValueError):
            nm_id = 0
        if nm_id <= 0:
            continue
        active = _bool_value(row[15]) if len(row) > 15 else True
        if nm_id in state and state[nm_id].get("active"):
            if not active:
                continue
        elif nm_id in state and active:
            pass
        elif nm_id in state:
            continue
        groups = [str(row[idx]).strip() for idx in (4, 5, 6) if len(row) > idx and str(row[idx]).strip()]
        state[nm_id] = {
            "brand": str(row[2]).strip() if len(row) > 2 else "",
            "cluster": groups[0] if groups else "",
            "vendor_code": str(row[12]).strip() if len(row) > 12 else "",
            "active": active,
            "cost": _number(row[14]) if len(row) > 14 else 0.0,
            "units_per_box": _number(row[8]) if len(row) > 8 else 0.0,
            "supplier_delivery_days": _number(row[9]) if len(row) > 9 else 0.0,
            "wb_delivery_days": _number(row[10]) if len(row) > 10 else 0.0,
            "decision_days": _number(row[11]) if len(row) > 11 else 0.0,
        }
    return state


async def _load_article_records(service, spreadsheet_id: str, date_to: date) -> list[ArticleRecord]:
    article_state = await _read_article_state(service, spreadsheet_id)
    own_stock_by_vendor = await _load_latest_manual_own_stock(spreadsheet_id, date_to)
    funnel_articles = await FunnelDbService().get_unique_articles(spreadsheet_id)
    funnel_by_nm = {int(article.get("nmId") or 0): article for article in funnel_articles}
    records: dict[int, ArticleRecord] = {}

    for nm_id, state in article_state.items():
        if not state.get("active", True):
            continue
        article = funnel_by_nm.get(nm_id, {})
        vendor_code = str(state.get("vendor_code") or article.get("vendorCode") or "").strip()
        records[nm_id] = ArticleRecord(
            nm_id=nm_id,
            vendor_code=vendor_code,
            cluster=str(state.get("cluster") or article.get("subjectName") or "").strip(),
            brand=str(state.get("brand") or article.get("brandName") or "").strip(),
            category=str(article.get("subjectName") or "").strip(),
            own_stock=int(own_stock_by_vendor.get(vendor_code, 0)),
            cost_per_unit=float(state.get("cost") or 0.0),
            units_per_box=float(state.get("units_per_box") or 0.0),
            supplier_delivery_days=float(state.get("supplier_delivery_days") or 0.0),
            wb_delivery_days=float(state.get("wb_delivery_days") or 0.0),
            decision_days=float(state.get("decision_days") or 0.0),
        )

    if not records:
        for article in funnel_articles:
            nm_id = int(article.get("nmId") or 0)
            if nm_id <= 0:
                continue
            vendor_code = str(article.get("vendorCode") or "").strip()
            records[nm_id] = ArticleRecord(
                nm_id=nm_id,
                vendor_code=vendor_code,
                cluster=str(article.get("subjectName") or "").strip(),
                brand=str(article.get("brandName") or "").strip(),
                category=str(article.get("subjectName") or "").strip(),
                own_stock=int(own_stock_by_vendor.get(vendor_code, 0)),
            )

    return list(records.values())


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
        profit_by_nm[nm_id] += float(row.buyout_sum or 0.0) - int(row.buyout_count or 0) * cost_by_nm.get(nm_id, 0.0)
    return dict(profit_by_nm)


async def _load_funnel_weighted_order_speed(
    spreadsheet_id: str,
    date_to: date,
) -> dict[int, float]:
    date_from = date_to - timedelta(days=29)
    order_count_by_nm: dict[int, int] = defaultdict(int)
    order_count_7d_by_nm: dict[int, int] = defaultdict(int)
    order_count_3d_by_nm: dict[int, int] = defaultdict(int)
    order_count_1d_by_nm: dict[int, int] = defaultdict(int)
    date_from_7d = date_to - timedelta(days=6)
    date_from_3d = date_to - timedelta(days=2)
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
        order_count = int(row.order_count or 0)
        order_count_by_nm[nm_id] += order_count
        if row.report_date >= date_from_7d:
            order_count_7d_by_nm[nm_id] += order_count
        if row.report_date >= date_from_3d:
            order_count_3d_by_nm[nm_id] += order_count
        if row.report_date == date_to:
            order_count_1d_by_nm[nm_id] += order_count

    result_speed: dict[int, float] = {}
    all_nm_ids = (
        set(order_count_by_nm)
        | set(order_count_7d_by_nm)
        | set(order_count_3d_by_nm)
        | set(order_count_1d_by_nm)
    )
    for nm_id in all_nm_ids:
        speed_30d = order_count_by_nm.get(nm_id, 0) / 30
        speed_7d = order_count_7d_by_nm.get(nm_id, 0) / 7
        speed_3d = order_count_3d_by_nm.get(nm_id, 0) / 3
        speed_1d = float(order_count_1d_by_nm.get(nm_id, 0))
        result_speed[nm_id] = (
            speed_30d * 0.15
            + speed_7d * 0.30
            + speed_3d * 0.45
            + speed_1d * 0.10
        )
    return result_speed


async def _load_warehouse_influence() -> dict[str, dict[str, float]]:
    """Return influence fractions keyed by sheet district and normalized warehouse."""
    result: dict[str, dict[str, float]] = {district: {} for district in DISTRICTS}
    async with get_session() as session:
        rows_result = await session.execute(select(WarehouseRankingInfluence))
        rows = list(rows_result.scalars().all())

    by_source_region: dict[str, dict[str, float]] = defaultdict(dict)
    for row in rows:
        source_region = str(row.region_name or "").strip()
        warehouse_key = _warehouse_key(row.warehouse_name)
        if not source_region or not warehouse_key:
            continue
        by_source_region[source_region][warehouse_key] = float(row.influence_percent or 0.0) / 100.0

    for district in DISTRICTS:
        source_region = DISTRICT_TO_INFLUENCE_REGION.get(district, district)
        result[district] = dict(by_source_region.get(source_region, {}))
    return result


async def _load_warehouse_priority_rows(district: str) -> list[tuple[str, float]]:
    source_region = DISTRICT_TO_INFLUENCE_REGION.get(district, district)
    async with get_session() as session:
        result = await session.execute(
            select(
                WarehouseRankingInfluence.warehouse_name,
                WarehouseRankingInfluence.influence_percent,
            )
            .where(WarehouseRankingInfluence.region_name == source_region)
            .order_by(
                WarehouseRankingInfluence.influence_percent.desc(),
                WarehouseRankingInfluence.warehouse_name.asc(),
            )
        )
        return [(str(name), float(percent or 0.0) / 100.0) for name, percent in result.all()]


async def _read_selected_district(service, spreadsheet_id: str) -> str:
    selector_col = _col_letter(PLAN_START_COL + 3)
    try:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range=f"'{TITLE}'!{selector_col}16",
                valueRenderOption="FORMATTED_VALUE",
            ).execute
        )
    except Exception:
        return DISTRICTS[0]
    values = result.get("values") or []
    if not values or not values[0]:
        return DISTRICTS[0]
    selected = str(values[0][0] or "").strip()
    return selected if selected in DISTRICTS else DISTRICTS[0]


async def _load_spreadsheet_wb_api_key(spreadsheet_id: str) -> str:
    async with get_session() as session:
        encrypted_key = await session.scalar(
            select(UserSheet.wb_api_key_encrypted).where(
                UserSheet.spreadsheet_id == spreadsheet_id,
                UserSheet.is_active == True,
                UserSheet.wb_api_key_encrypted.is_not(None),
            ).limit(1)
        )
    if not encrypted_key:
        return ""
    try:
        return decrypt_key(str(encrypted_key))
    except Exception as exc:
        logger.warning(f"Supply plan: cannot decrypt WB API key for spreadsheet={spreadsheet_id}: {exc}")
        return ""


async def _load_fbs_stocks_by_nm(
    spreadsheet_id: str,
    latest_date: date,
) -> dict[int, int]:
    barcode_to_nm: dict[str, int] = {}
    async with get_session() as session:
        result = await session.execute(
            select(WarehouseSnapshot.barcode, WarehouseSnapshot.nm_id).where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                WarehouseSnapshot.report_date == latest_date,
                WarehouseSnapshot.barcode != "",
                WarehouseSnapshot.nm_id > 0,
            )
        )
        for barcode, nm_id in result.all():
            bc = str(barcode or "").strip()
            if bc:
                barcode_to_nm.setdefault(bc, int(nm_id))

    if not barcode_to_nm:
        logger.info(f"Supply plan: no barcode map for FBS lookup, spreadsheet={spreadsheet_id}")
        return {}

    wb_api_key = await _load_spreadsheet_wb_api_key(spreadsheet_id)
    if not wb_api_key:
        wb_api_key = str(settings.wb_test_api_key or "").strip()
        if wb_api_key:
            logger.info(
                f"Supply plan: no client WB API key for spreadsheet={spreadsheet_id}, "
                "falling back to wb_test_api_key"
            )
        else:
            logger.info(f"Supply plan: no client WB API key for FBS lookup, spreadsheet={spreadsheet_id}")
            return {}

    try:
        from services.wildberries.seller_stocks import SellerStocksService

        fbs_svc = SellerStocksService(api_key=wb_api_key, max_retry_wait_seconds=30)
        return await fbs_svc.get_stocks_by_nm(barcode_to_nm)
    except Exception as exc:
        logger.warning(f"Supply plan: FBS stocks fetch failed: {exc}")
        return {}


def _sale_amount(row: SupplierSaleRaw) -> float:
    for value in (row.finished_price, row.price_with_disc, row.for_pay, row.total_price):
        amount = float(value or 0.0)
        if amount > 0:
            return amount
    return 0.0


def _normalize_district(value: str) -> str:
    text = str(value or "").strip()
    low = text.lower().replace("ё", "е")
    aliases = {
        "централь": "Центральный Федеральный округ",
        "южн": "Южный Федеральный округ",
        "приволж": "Приволжский Федеральный округ",
        "сибир": "Сибирский Федеральный округ",
        "северо-запад": "Северо-Западный Федеральный округ",
        "северо-кавказ": "Северо-Кавказский Федеральный округ",
        "ураль": "Уральский Федеральный округ",
        "дальневост": "Дальневосточный Федеральный округ",
        "беларус": "Белорусь",
        "белорус": "Белорусь",
        "армени": "Армения",
        "казахстан": "Казахстан",
        "казах": "Казахстан",
    }
    for marker, district in aliases.items():
        if marker in low:
            return district
    return text if text in DISTRICTS else ""


async def _load_sales_context(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> tuple[
    dict[tuple[int, str, str], tuple[int, float]],
    dict[int, tuple[int, float]],
    dict[str, tuple[int, float]],
    dict[tuple[int, str], int],
]:
    sales_by_variant: dict[tuple[int, str, str], list[float]] = defaultdict(lambda: [0, 0.0])
    sales_by_nm: dict[int, list[float]] = defaultdict(lambda: [0, 0.0])
    sales_by_district: dict[str, list[float]] = defaultdict(lambda: [0, 0.0])
    sales_by_nm_district: dict[tuple[int, str], int] = defaultdict(int)

    async with get_session() as session:
        result = await session.execute(
            select(SupplierSaleRaw).where(
                SupplierSaleRaw.spreadsheet_id == spreadsheet_id,
                SupplierSaleRaw.report_date >= date_from,
                SupplierSaleRaw.report_date <= date_to,
            )
        )
        rows = list(result.scalars().all())

    for row in rows:
        sale_id = str(row.sale_id or "").upper()
        if not sale_id.startswith("S"):
            continue
        nm_id = int(row.nm_id or 0)
        if nm_id <= 0:
            continue
        amount = _sale_amount(row)
        label = _variant_label(row.tech_size, row.tech_size, row.barcode)
        barcode = str(row.barcode or "").strip()
        district = _normalize_district(row.oblast_okrug_name)

        sales_by_variant[(nm_id, label, barcode)][0] += 1
        sales_by_variant[(nm_id, label, barcode)][1] += amount
        sales_by_nm[nm_id][0] += 1
        sales_by_nm[nm_id][1] += amount
        if district:
            sales_by_district[district][0] += 1
            sales_by_district[district][1] += amount
            sales_by_nm_district[(nm_id, district)] += 1

    async with get_session() as session:
        result = await session.execute(
            select(FunnelDaily).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date >= date_from,
                FunnelDaily.report_date <= date_to,
            )
        )
        funnel_rows = list(result.scalars().all())

    for row in funnel_rows:
        nm_id = int(row.nm_id or 0)
        if nm_id <= 0 or nm_id in sales_by_nm:
            continue
        sales_by_nm[nm_id][0] += int(row.buyout_count or 0)
        sales_by_nm[nm_id][1] += float(row.buyout_sum or 0.0)

    return (
        {key: (int(values[0]), float(values[1])) for key, values in sales_by_variant.items()},
        {key: (int(values[0]), float(values[1])) for key, values in sales_by_nm.items()},
        {key: (int(values[0]), float(values[1])) for key, values in sales_by_district.items()},
        dict(sales_by_nm_district),
    )


async def _load_warehouse_movements(
    spreadsheet_id: str,
    articles: list[ArticleRecord],
    date_from: date,
    date_to: date,
) -> tuple[
    dict[tuple[int, str, str], dict[str, int]],
    dict[tuple[int, str, str], dict[str, int]],
]:
    article_ids = {article.nm_id for article in articles}
    buyouts_by_key_warehouse: dict[tuple[int, str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    buyouts_by_key_warehouse_day: dict[tuple[tuple[int, str, str], str, date], int] = defaultdict(int)
    returns_by_key_warehouse_day: dict[tuple[tuple[int, str, str], str, date], int] = defaultdict(int)

    async with get_session() as session:
        result = await session.execute(
            select(SupplierSaleRaw).where(
                SupplierSaleRaw.spreadsheet_id == spreadsheet_id,
                SupplierSaleRaw.report_date >= date_from,
                SupplierSaleRaw.report_date <= date_to,
            )
        )
        sale_rows = list(result.scalars().all())

    for row in sale_rows:
        nm_id = int(row.nm_id or 0)
        if nm_id not in article_ids:
            continue
        warehouse_key = _warehouse_key(row.warehouse_name)
        if not warehouse_key:
            continue
        key = (
            nm_id,
            _variant_label(row.tech_size, row.tech_size, row.barcode),
            str(row.barcode or "").strip(),
        )
        report_day = row.report_date
        sale_id = str(row.sale_id or "").upper()
        if sale_id.startswith("S"):
            buyouts_by_key_warehouse[key][warehouse_key] += 1
            buyouts_by_key_warehouse_day[(key, warehouse_key, report_day)] += 1
        elif sale_id.startswith("R"):
            returns_by_key_warehouse_day[(key, warehouse_key, report_day)] += 1

    async with get_session() as session:
        baseline_result = await session.execute(
            select(func.max(WarehouseSnapshot.report_date)).where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                WarehouseSnapshot.report_date < date_from,
            )
        )
        baseline_date = baseline_result.scalar_one_or_none()
        snapshot_start = baseline_date or date_from
        result = await session.execute(
            select(WarehouseSnapshot).where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                WarehouseSnapshot.report_date >= snapshot_start,
                WarehouseSnapshot.report_date <= date_to,
            )
        )
        snapshot_rows = list(result.scalars().all())

    snapshots: dict[tuple[tuple[int, str, str], str], dict[date, int]] = defaultdict(lambda: defaultdict(int))
    for row in snapshot_rows:
        nm_id = int(row.nm_id or 0)
        if nm_id not in article_ids:
            continue
        warehouse_name = str(row.warehouse_name or "").strip()
        if warehouse_name in {TOTAL_WAREHOUSE_NAME, TO_CUSTOMER_WAREHOUSE_NAME, RETURN_WAREHOUSE_NAME, FBS_WAREHOUSE_NAME}:
            continue
        warehouse_key = _warehouse_key(warehouse_name)
        if not warehouse_key:
            continue
        key = (
            nm_id,
            _variant_label(row.size, row.tech_size, row.barcode),
            str(row.barcode or "").strip(),
        )
        snapshots[(key, warehouse_key)][row.report_date] += int(row.quantity or 0)

    inbound_by_key_warehouse: dict[tuple[int, str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for (key, warehouse_key), qty_by_day in snapshots.items():
        previous_qty: int | None = None
        for snapshot_day in sorted(qty_by_day):
            current_qty = int(qty_by_day[snapshot_day] or 0)
            if previous_qty is None:
                # With the first snapshot we do not know the previous balance, so use the visible stock
                # plus same-day buyouts as a lower-bound estimate of seller-loaded goods.
                if snapshot_day >= date_from:
                    buyouts = buyouts_by_key_warehouse_day.get((key, warehouse_key, snapshot_day), 0)
                    returns = returns_by_key_warehouse_day.get((key, warehouse_key, snapshot_day), 0)
                    inbound_qty = current_qty + buyouts - returns
                    if inbound_qty > 0:
                        inbound_by_key_warehouse[key][warehouse_key] += int(inbound_qty)
                previous_qty = current_qty
                continue
            if snapshot_day < date_from:
                previous_qty = current_qty
                continue
            buyouts = buyouts_by_key_warehouse_day.get((key, warehouse_key, snapshot_day), 0)
            returns = returns_by_key_warehouse_day.get((key, warehouse_key, snapshot_day), 0)
            inbound_qty = current_qty - previous_qty + buyouts - returns
            if inbound_qty > 0:
                inbound_by_key_warehouse[key][warehouse_key] += int(inbound_qty)
            previous_qty = current_qty

    return (
        {key: dict(values) for key, values in buyouts_by_key_warehouse.items()},
        {key: dict(values) for key, values in inbound_by_key_warehouse.items()},
    )


async def _load_supply_rows(
    spreadsheet_id: str,
    articles: list[ArticleRecord],
    date_from: date,
    date_to: date,
    latest_date: date,
    sales_by_variant: dict[tuple[int, str, str], tuple[int, float]],
    sales_by_nm: dict[int, tuple[int, float]],
    weighted_speed_by_nm: dict[int, float],
    warehouse_buyouts: dict[tuple[int, str, str], dict[str, int]],
    warehouse_inbound: dict[tuple[int, str, str], dict[str, int]],
) -> list[SupplyRow]:
    articles_by_nm = {article.nm_id: article for article in articles}
    variant_stock_latest: dict[tuple[int, str, str], int] = defaultdict(int)
    variant_warehouse_stock_latest: dict[tuple[int, str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    variant_stock_days: dict[tuple[int, str, str], set[date]] = defaultdict(set)
    known_variants: dict[int, dict[tuple[str, str], tuple[int, float, str]]] = defaultdict(dict)

    async with get_session() as session:
        result = await session.execute(
            select(WarehouseSnapshot).where(
                WarehouseSnapshot.spreadsheet_id == spreadsheet_id,
                WarehouseSnapshot.report_date >= date_from,
                WarehouseSnapshot.report_date <= latest_date,
            )
        )
        rows = list(result.scalars().all())

    for row in rows:
        nm_id = int(row.nm_id or 0)
        if nm_id not in articles_by_nm:
            continue
        warehouse_name = str(row.warehouse_name or "").strip()
        if warehouse_name in {TOTAL_WAREHOUSE_NAME, TO_CUSTOMER_WAREHOUSE_NAME, RETURN_WAREHOUSE_NAME}:
            continue

        label = _variant_label(row.size, row.tech_size, row.barcode)
        barcode = str(row.barcode or "").strip()
        key = (nm_id, label, barcode)
        quantity = int(row.quantity or 0)
        if warehouse_name == FBS_WAREHOUSE_NAME:
            if quantity > 0:
                variant_stock_days[key].add(row.report_date)
            known_variants[nm_id][(label, barcode)] = _variant_sort_key(label)
            continue
        if row.report_date == latest_date:
            variant_stock_latest[key] += quantity
            variant_warehouse_stock_latest[key][_warehouse_key(warehouse_name)] += quantity
        if quantity > 0:
            variant_stock_days[key].add(row.report_date)
        known_variants[nm_id][(label, barcode)] = _variant_sort_key(label)

    # Sales may contain a size/barcode that is currently out of stock. Keep it in the plan.
    for nm_id, label, barcode in sales_by_variant:
        if nm_id in articles_by_nm:
            known_variants[nm_id][(label, barcode)] = _variant_sort_key(label)

    result_rows: list[SupplyRow] = []
    for article in articles:
        variants = known_variants.get(article.nm_id) or {("", ""): (9, 0.0, "")}
        has_variant_sales = any(
            sales_by_variant.get((article.nm_id, label, barcode), (0, 0.0))[0] > 0
            for label, barcode in variants
        )
        total_article_sales_count, total_article_sales_sum = sales_by_nm.get(article.nm_id, (0, 0.0))
        total_variant_stock = sum(
            max(0, int(variant_stock_latest.get((article.nm_id, label, barcode), 0)))
            for label, barcode in variants
        )
        for (label, barcode), sort_key in sorted(variants.items(), key=lambda item: item[1]):
            key = (article.nm_id, label, barcode)
            sale_count, sale_sum = sales_by_variant.get(key, (0, 0.0))
            if not has_variant_sales and total_article_sales_count:
                if len(variants) == 1:
                    share = 1.0
                elif total_variant_stock:
                    share = max(0, int(variant_stock_latest.get(key, 0))) / total_variant_stock
                else:
                    share = 1.0 / max(1, len(variants))
                sale_count = int(round(total_article_sales_count * share))
                sale_sum = float(total_article_sales_sum) * share
            elif total_article_sales_count:
                share = max(0.0, min(1.0, sale_count / total_article_sales_count))
            elif len(variants) == 1:
                share = 1.0
            elif total_variant_stock:
                share = max(0, int(variant_stock_latest.get(key, 0))) / total_variant_stock
            else:
                share = 1.0 / max(1, len(variants))
            result_rows.append(
                SupplyRow(
                    article=article,
                    barcode=barcode,
                    size=label,
                    stock=int(variant_stock_latest.get(key, 0)),
                    sales_count=int(sale_count),
                    sales_sum=float(sale_sum),
                    weighted_speed=float(weighted_speed_by_nm.get(article.nm_id, 0.0)) * share,
                    stock_days_count=len(variant_stock_days.get(key, set())),
                    warehouse_stock=dict(variant_warehouse_stock_latest.get(key, {})),
                    warehouse_buyouts=dict(warehouse_buyouts.get(key, {})),
                    warehouse_inbound=dict(warehouse_inbound.get(key, {})),
                )
            )
    return result_rows


def _blank_matrix(rows: int, cols: int) -> list[list[Any]]:
    return [["" for _ in range(cols)] for _ in range(rows)]


def _build_values(
    template: dict[str, Any],
    rows: list[SupplyRow],
    *,
    date_from: date,
    date_to: date,
    selected_district: str,
    district_sales: dict[str, tuple[int, float]],
    sales_by_nm_district: dict[tuple[int, str], int],
    warehouse_priority_rows: list[tuple[str, float]],
    fbs_stocks_by_nm: dict[int, int] | None = None,
) -> list[list[Any]]:
    fbs_stocks_by_nm = fbs_stocks_by_nm or {}
    total_rows = max(STATIC_ROWS, DATA_START_ROW + len(rows) - 1, 120)
    values = _blank_matrix(total_rows, MAX_COLS)

    for r_idx, source_row in enumerate(template.get("values", [])[:STATIC_ROWS], start=0):
        for c_idx, value in enumerate(source_row[:MAX_COLS], start=0):
            values[r_idx][c_idx] = value if value is not None else ""

    values[0][1] = "Анализировать период"
    values[1][1] = _date_value(date_from)
    values[1][2] = _date_value(date_to)
    today = msk_today()
    values[3][1] = "Дней доставка до склада WB"
    values[4][1] = values[4][1] or 2
    values[6][1] = "Дней собрать поставку у себя"
    values[7][1] = values[7][1] or 3
    for row_idx in range(2, 14):
        values[row_idx][1] = ""
        values[row_idx][2] = ""

    values[2][3] = "Федеральный округ"
    values[2][5] = "Сумма продаж (шт)"
    values[2][6] = "Сумма продаж (руб)"
    values[2][7] = "Дней в пути"
    values[2][8] = "% заказов"

    total_district_qty = sum(qty for qty, _ in district_sales.values())
    values[0][10] = "На складах"
    for offset, district in enumerate(DISTRICTS):
        row_idx = 3 + offset
        qty, amount = district_sales.get(district, (0, 0.0))
        share = qty / total_district_qty if total_district_qty else 0
        if row_idx < 13:
            values[row_idx][3] = district
            values[row_idx][5] = qty
            values[row_idx][6] = round(amount, 2)
            values[row_idx][7] = 2
            values[row_idx][8] = share
        values[0][11 + offset] = district
        values[13][DISTRICT_START_COLS[offset] - 1] = district
        values[14][DISTRICT_START_COLS[offset] - 1] = "с этого"
        values[14][DISTRICT_START_COLS[offset]] = "на этот"
        values[14][DISTRICT_START_COLS[offset] + 1] = "%"
    values[0][11 + len(DISTRICTS)] = "FBS"
    values[0][11 + len(DISTRICTS) + 1] = "Покрытие"
    values[0][PLAN_START_COL + 7] = "разверни\nсклады"
    values[1][PLAN_START_COL + 7] = ""

    headers = [
        (2, "Артикул продавца"),
        (3, "ШК товара"),
        (4, "Артикул WB"),
        (5, "Размер"),
        (6, "Категория"),
        (7, "Бренд"),
        (8, "Склейка"),
        (10, "Остатки"),
        (KPI_START_COL, "Дней наличия за последние 30 дней"),
        (KPI_START_COL + 1, "Скорость заказов в день"),
        (KPI_START_COL + 2, "Осталось дней в наличии"),
        (KPI_START_COL + 3, "Дата пустого склада"),
        (KPI_START_COL + 4, "Дата отгрузки новой партии (бронь на WB)"),
        (KPI_START_COL + 5, "Кол-во дней покрытия"),
        (KPI_START_COL + 6, "Необходимо поставить (шт)"),
        (KPI_START_COL + 7, "Необходимо поставить (коробов)"),
        (KPI_START_COL + 8, "Заморожено в себестоимости"),
        (KPI_START_COL + 9, "Необходимо себестоимости для поставки"),
        (PLAN_START_COL, "Расчет поставки на выбранный округ"),
        (REGION_PRIORITY_COL, "Склады этого региона по приоритету %"),
    ]
    for col, header in headers:
        values[14][col - 1] = header

    plan_headers = [
        "Фото",
        "Название",
        "Штрихкод",
        "Кол-во шт товара",
        "Кол-во коробов",
        "Приоритет по ABC XYZ",
        "Приоритет по остатку дней в наличии",
        "Дата начала сборки товара у себя на складе",
        "Дата брони поставки на WB",
    ]
    for offset, header in enumerate(plan_headers):
        values[16][PLAN_START_COL - 1 + offset] = header
    values[15][PLAN_START_COL + 2] = selected_district
    for offset, (warehouse_name, influence) in enumerate(warehouse_priority_rows, start=18):
        if offset > total_rows:
            break
        values[offset - 1][REGION_PRIORITY_COL - 1] = warehouse_name
        values[offset - 1][REGION_PRIORITY_COL] = influence

    district_total_qty = total_district_qty or 0
    plan_rows: list[tuple[int, float, float, SupplyRow, int]] = []

    def selected_district_need_qty_formula(source_row: int) -> str:
        region_selector_col = _col_letter(PLAN_START_COL + 3)
        speed_col_ref = _col_letter(KPI_START_COL + 1)
        coverage_col_ref = _col_letter(KPI_START_COL + 5)
        selected_index = f"ПОИСКПОЗ(${region_selector_col}$16;$L$1:$U$1;0)"
        selected_stock = f"ИНДЕКС($L{source_row}:$U{source_row};1;{selected_index})"
        buyout_cells = ";".join(
            f"{_col_letter(start_col)}{source_row}" for start_col in DISTRICT_START_COLS
        )
        buyout_array = f"{{{buyout_cells}}}"
        selected_buyouts = f"ИНДЕКС({buyout_array};{selected_index})"
        district_share = f"ЕСЛИОШИБКА({selected_buyouts}/СУММ({buyout_array});0)"
        target_qty = f"${coverage_col_ref}{source_row}*${speed_col_ref}{source_row}*{district_share}"
        return f'=ЕСЛИОШИБКА(МАКС(0;ОКРУГЛВВЕРХ({target_qty}-{selected_stock};0));0)'

    for idx, item in enumerate(rows, start=DATA_START_ROW):
        row = idx
        values[row - 1][1] = item.article.vendor_code
        values[row - 1][2] = item.barcode
        values[row - 1][3] = wb_product_link_formula(item.article.nm_id)
        values[row - 1][4] = item.size
        values[row - 1][5] = item.article.category
        values[row - 1][6] = item.article.brand
        values[row - 1][7] = item.article.cluster
        values[row - 1][9] = item.stock + fbs_stocks_by_nm.get(item.article.nm_id, 0)
        values[row - 1][FBS_COL - 1] = fbs_stocks_by_nm.get(item.article.nm_id, 0) or ""

        speed = item.weighted_speed
        stock_days_col = _col_letter(KPI_START_COL)
        speed_col = _col_letter(KPI_START_COL + 1)
        days_left_col = _col_letter(KPI_START_COL + 2)
        empty_date_col = _col_letter(KPI_START_COL + 3)
        ship_date_col = _col_letter(KPI_START_COL + 4)
        coverage_col = _col_letter(KPI_START_COL + 5)
        need_qty_col = _col_letter(KPI_START_COL + 6)
        need_boxes_col = _col_letter(KPI_START_COL + 7)
        lead_time_expr = (
            f"("
            f"{_my_products_lookup_expr(row, 'J', 0)}+"
            f"{_my_products_lookup_expr(row, 'K', 0)}+"
            f"{_my_products_lookup_expr(row, 'L', 0)}"
            f")"
        )
        helper_cost_ref = f"'{TECH_SHEET}'!${_col_letter(TECH_HELPER_COST_COL)}{row}"
        helper_units_ref = f"'{TECH_SHEET}'!${_col_letter(TECH_HELPER_UNITS_COL)}{row}"

        values[row - 1][0] = wb_image_formula(item.article.nm_id, image_size="c246x328", height=46, width=34)
        values[row - 1][KPI_START_COL - 1] = f"{min(30, item.stock_days_count)}/30"
        values[row - 1][KPI_START_COL] = round(speed, 3)
        values[row - 1][KPI_START_COL + 1] = f'=ЕСЛИОШИБКА(ЦЕЛОЕ(J{row}/{speed_col}{row});"")'
        values[row - 1][KPI_START_COL + 2] = f'=ЕСЛИОШИБКА(ЕСЛИ({speed_col}{row}>0;ЦЕЛОЕ(ДАТА({today.year};{today.month};{today.day})+{days_left_col}{row});"");"")'
        values[row - 1][KPI_START_COL + 3] = (
            f'=ЕСЛИОШИБКА(ЕСЛИ({speed_col}{row}>0;{empty_date_col}{row}-{lead_time_expr};"");"")'
        )
        values[row - 1][KPI_START_COL + 4] = SUPPLY_TARGET_DAYS
        values[row - 1][KPI_START_COL + 5] = f'=ЕСЛИОШИБКА(МАКС(0;ОКРУГЛВВЕРХ({coverage_col}{row}*{speed_col}{row};0));0)'
        values[row - 1][KPI_START_COL + 6] = f'=ЕСЛИОШИБКА(ОКРУГЛВВЕРХ({need_qty_col}{row}/{helper_units_ref};0);0)'
        values[row - 1][KPI_START_COL + 7] = f'=ЕСЛИОШИБКА(J{row}*{helper_cost_ref};0)'
        values[row - 1][KPI_START_COL + 8] = f'=ЕСЛИОШИБКА({need_qty_col}{row}*{helper_cost_ref};0)'

        total_nm_district_sales = sum(sales_by_nm_district.get((item.article.nm_id, district), 0) for district in DISTRICTS)
        for district_index, district in enumerate(DISTRICTS):
            start_col = DISTRICT_START_COLS[district_index]
            qty = sales_by_nm_district.get((item.article.nm_id, district), 0)
            if total_nm_district_sales:
                share = qty / total_nm_district_sales
            elif district_total_qty:
                share = district_sales.get(district, (0, 0.0))[0] / district_total_qty
            else:
                share = 0
            district_warehouse_keys = DISTRICT_WAREHOUSE_KEYS.get(district, set())
            physical_region_stock = sum(
                stock_qty
                for warehouse_key, stock_qty in item.warehouse_stock.items()
                if warehouse_key in district_warehouse_keys
            )
            values[row - 1][11 + district_index] = physical_region_stock or ""
            buyout_qty = sum(
                qty
                for warehouse_key, qty in item.warehouse_buyouts.items()
                if warehouse_key in district_warehouse_keys
            )
            inbound_qty = sum(
                qty
                for warehouse_key, qty in item.warehouse_inbound.items()
                if warehouse_key in district_warehouse_keys
            )
            if inbound_qty == 0 and (physical_region_stock or buyout_qty):
                inbound_qty = physical_region_stock + buyout_qty
            if buyout_qty == inbound_qty:
                balance_percent = 1
            elif buyout_qty == 0 or inbound_qty == 0:
                balance_percent = 0
            else:
                balance_percent = min(buyout_qty, inbound_qty) / max(buyout_qty, inbound_qty)
            values[row - 1][start_col - 1] = buyout_qty
            values[row - 1][start_col] = inbound_qty
            values[row - 1][start_col + 1] = balance_percent

        priority_score = (speed * 1000) - item.stock
        required_qty = max(0, math.ceil(SUPPLY_TARGET_DAYS * speed - item.stock))
        days_left = item.stock / speed if speed > 0 else 999999.0
        if speed > 0:
            plan_rows.append((required_qty, days_left, priority_score, item, row))

    plan_rows.sort(key=lambda part: (-part[0], part[1], -part[2], part[3].article.vendor_code, part[3].size))
    for offset, (_, _, _, item, source_row) in enumerate(plan_rows[: max(0, total_rows - 17)], start=18):
        days_left_col = _col_letter(KPI_START_COL + 2)
        ship_date_col = _col_letter(KPI_START_COL + 4)
        helper_units_ref = f"'{TECH_SHEET}'!${_col_letter(TECH_HELPER_UNITS_COL)}{source_row}"
        district_need_qty_col = _col_letter(PLAN_START_COL + 3)
        plan_base = PLAN_START_COL - 1
        values[offset - 1][plan_base] = wb_image_formula(item.article.nm_id, image_size="c246x328", height=46, width=34)
        name = item.article.vendor_code
        if item.size:
            name = f"{name} размер {item.size}"
        values[offset - 1][plan_base + 1] = name
        values[offset - 1][plan_base + 2] = item.barcode
        values[offset - 1][plan_base + 3] = selected_district_need_qty_formula(source_row)
        values[offset - 1][plan_base + 4] = f'=ЕСЛИОШИБКА(ОКРУГЛВВЕРХ({district_need_qty_col}{offset}/{helper_units_ref};0);0)'
        values[offset - 1][plan_base + 5] = f'=ЕСЛИОШИБКА(ВПР(D{source_row};\'ABC Анализ\'!$C:$F;4;ЛОЖЬ);"")'
        values[offset - 1][plan_base + 6] = f"={days_left_col}{source_row}"
        values[offset - 1][plan_base + 7] = f'=ЕСЛИОШИБКА(ЕСЛИ({ship_date_col}{source_row}<>"";{ship_date_col}{source_row}-2;"");"")'
        values[offset - 1][plan_base + 8] = f'=ЕСЛИОШИБКА({ship_date_col}{source_row};"")'

    return values


# Layout, merges, widths, frozen panes, header notes and static formatting
# belong to the prototype/template sheet. This builder should only write
# values and preserve formatting when appending new data rows.

def _parse_a1(a1: str) -> tuple[int, int]:
    letters = "".join(ch for ch in a1 if ch.isalpha())
    digits = "".join(ch for ch in a1 if ch.isdigit())
    row = int(digits)
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch.upper()) - 64)
    return row, col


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


async def _write_values(service, spreadsheet_id: str, values: list[list[Any]]) -> None:
    last_col = _col_letter(MAX_COLS)
    await _run_sync(
        service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!A1:{last_col}{len(values)}",
            valueInputOption="USER_ENTERED",
            body={"values": values},
        ).execute
    )


async def _write_technical_helper_values(
    service,
    spreadsheet_id: str,
    *,
    active_rows: int,
) -> None:
    if active_rows < DATA_START_ROW:
        return
    helper_cost_col = _col_letter(TECH_HELPER_COST_COL)
    helper_units_col = _col_letter(TECH_HELPER_UNITS_COL)
    header_range = (
        f"'{TECH_SHEET}'!{helper_cost_col}{DATA_START_ROW - 1}:{helper_units_col}{DATA_START_ROW - 1}"
    )
    await _run_sync(
        service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=header_range,
            valueInputOption="USER_ENTERED",
            body={"values": [["Себестоимость", "Шт в коробе"]]},
        ).execute
    )

    helper_rows: list[dict[str, Any]] = []
    for row in range(DATA_START_ROW, active_rows + 1):
        plan_nm_ref = f"'{TITLE}'!$C{row}"
        plan_vendor_ref = f"'{TITLE}'!$B{row}"
        helper_rows.append(
            {
                "range": f"'{TECH_SHEET}'!{helper_cost_col}{row}:{helper_units_col}{row}",
                "values": [[
                    (
                        f'=ЕСЛИОШИБКА('
                        f'ИНДЕКС(\'Мои товары\'!$O:$O;ПОИСКПОЗ({plan_nm_ref};\'Мои товары\'!$B:$B;0));'
                        f'ЕСЛИОШИБКА('
                        f'ИНДЕКС(\'Мои товары\'!$O:$O;ПОИСКПОЗ({plan_vendor_ref};\'Мои товары\'!$M:$M;0));'
                        f'0'
                        f')'
                        f')'
                    ),
                    (
                        f'=ЕСЛИОШИБКА(ЕСЛИ('
                        f'ЕСЛИОШИБКА('
                        f'ИНДЕКС(\'Мои товары\'!$I:$I;ПОИСКПОЗ({plan_nm_ref};\'Мои товары\'!$B:$B;0));'
                        f'ЕСЛИОШИБКА('
                        f'ИНДЕКС(\'Мои товары\'!$I:$I;ПОИСКПОЗ({plan_vendor_ref};\'Мои товары\'!$M:$M;0));'
                        f'1'
                        f')'
                        f')>0;'
                        f'ЕСЛИОШИБКА('
                        f'ИНДЕКС(\'Мои товары\'!$I:$I;ПОИСКПОЗ({plan_nm_ref};\'Мои товары\'!$B:$B;0));'
                        f'ЕСЛИОШИБКА('
                        f'ИНДЕКС(\'Мои товары\'!$I:$I;ПОИСКПОЗ({plan_vendor_ref};\'Мои товары\'!$M:$M;0));'
                        f'1'
                        f')'
                        f');'
                        f'1'
                        f');1)'
                    ),
                ]],
            }
        )

    for start in range(0, len(helper_rows), REQUEST_CHUNK):
        chunk = helper_rows[start : start + REQUEST_CHUNK]
        await _run_sync(
            service.spreadsheets().values().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={
                    "valueInputOption": "USER_ENTERED",
                    "data": chunk,
                },
            ).execute
        )
    logger.info(
        f"Supply technical helpers written: {TECH_SHEET}!{helper_cost_col}{DATA_START_ROW - 1}:{helper_units_col}{active_rows}"
    )


async def _clear_tail_rows(service, spreadsheet_id: str, start_row: int, end_row: int) -> None:
    if end_row < start_row:
        return
    last_col = _col_letter(MAX_COLS)
    await _run_sync(
        service.spreadsheets().values().clear(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!A{start_row}:{last_col}{end_row}",
            body={},
        ).execute
    )


async def _clear_technical_helper_tail(
    service,
    spreadsheet_id: str,
    *,
    start_row: int,
    end_row: int,
) -> None:
    if end_row < start_row:
        return
    helper_cost_col = _col_letter(TECH_HELPER_COST_COL)
    helper_units_col = _col_letter(TECH_HELPER_UNITS_COL)
    await _run_sync(
        service.spreadsheets().values().clear(
            spreadsheetId=spreadsheet_id,
            range=f"'{TECH_SHEET}'!{helper_cost_col}{start_row}:{helper_units_col}{end_row}",
            body={},
        ).execute
    )


async def _trim_extra_sheet_columns(
    service,
    spreadsheet_id: str,
    *,
    sheet_id: int,
    current_col_count: int,
) -> None:
    if current_col_count <= MAX_COLS:
        return
    await _run_sync(
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "deleteDimension": {
                            "range": {
                                "sheetId": sheet_id,
                                "dimension": "COLUMNS",
                                "startIndex": MAX_COLS,
                                "endIndex": current_col_count,
                            }
                        }
                    }
                ]
            },
        ).execute
    )
    logger.info(
        f"Supply plan: removed extra columns {_col_letter(MAX_COLS + 1)}:{_col_letter(current_col_count)}"
    )


def _expanded_data_row_format_requests(
    sheet_id: int,
    *,
    start_row: int,
    end_row: int,
) -> list[dict[str, Any]]:
    if end_row < start_row:
        return []

    requests: list[dict[str, Any]] = [
        {
            "updateDimensionProperties": {
                "range": {
                    "sheetId": sheet_id,
                    "dimension": "ROWS",
                    "startIndex": start_row - 1,
                    "endIndex": end_row,
                },
                "properties": {"pixelSize": 52},
                "fields": "pixelSize",
            }
        }
    ]
    source_start_row = DATA_START_ROW + ((start_row - DATA_START_ROW) % 2)
    requests.append(
        {
            "copyPaste": {
                "source": {
                    "sheetId": sheet_id,
                    "startRowIndex": source_start_row - 1,
                    "endRowIndex": source_start_row + 1,
                    "startColumnIndex": 0,
                    "endColumnIndex": MAX_COLS,
                },
                "destination": {
                    "sheetId": sheet_id,
                    "startRowIndex": start_row - 1,
                    "endRowIndex": end_row,
                    "startColumnIndex": 0,
                    "endColumnIndex": MAX_COLS,
                },
                "pasteType": "PASTE_FORMAT",
                "pasteOrientation": "NORMAL",
            }
        }
    )

    return requests


async def main(template_json: str = DEFAULT_TEMPLATE_JSON, spreadsheet_id: str = DEFAULT_SPREADSHEET_ID) -> None:
    if not spreadsheet_id:
        raise SystemExit("spreadsheet id is required")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")

    template = _load_template(template_json)
    service = get_sheets_service()

    latest_date = await _get_latest_inventory_date(spreadsheet_id) or msk_today()
    selected_date_from, selected_date_to = await _read_supply_plan_selected_period(
        service,
        spreadsheet_id,
        latest_date=latest_date,
    )
    inventory_date_from = latest_date - timedelta(days=29)
    movement_date_from = inventory_date_from
    movement_date_to = latest_date

    articles = await _load_article_records(service, spreadsheet_id, latest_date)

    # Parallel DB queries (all depend on articles being loaded)
    profit_task = _load_profit_sort_values(spreadsheet_id, articles, inventory_date_from, latest_date)
    sales_context_task = _load_sales_context(spreadsheet_id, selected_date_from, selected_date_to)
    sales_movement_task = _load_sales_context(spreadsheet_id, movement_date_from, movement_date_to)
    speed_task = _load_funnel_weighted_order_speed(spreadsheet_id, latest_date)
    warehouse_task = _load_warehouse_movements(spreadsheet_id, articles, movement_date_from, movement_date_to)

    profit_by_nm, (_, _, district_sales, sales_by_nm_district), (sales_by_variant, sales_by_nm, _, _), weighted_speed_by_nm, (warehouse_buyouts, warehouse_inbound) = await asyncio.gather(
        profit_task, sales_context_task, sales_movement_task, speed_task, warehouse_task
    )

    for article in articles:
        article.profit_sort = float(profit_by_nm.get(article.nm_id, 0.0))
    rows = await _load_supply_rows(
        spreadsheet_id,
        articles,
        inventory_date_from,
        latest_date,
        latest_date,
        sales_by_variant,
        sales_by_nm,
        weighted_speed_by_nm,
        warehouse_buyouts,
        warehouse_inbound,
    )

    def sort_key(item: SupplyRow) -> tuple[int, float, float, str, str]:
        speed = item.weighted_speed
        days_left = item.stock / speed if speed > 0 else 999999.0
        required_qty = max(0, math.ceil(SUPPLY_TARGET_DAYS * speed - item.stock))
        return (-required_qty, days_left, -speed, item.article.vendor_code, item.size)

    rows.sort(key=lambda item: (
        -(1 if item.stock > 0 or item.weighted_speed > 0 else 0),
        -float(item.article.profit_sort or 0.0),
        item.article.vendor_code,
        item.size,
    ))
    selected_district = await _read_selected_district(service, spreadsheet_id)
    warehouse_priority_rows = await _load_warehouse_priority_rows(selected_district)

    # Fetch FBS stocks for the current client spreadsheet, not the global test cabinet.
    fbs_stocks_by_nm = await _load_fbs_stocks_by_nm(spreadsheet_id, latest_date)

    values = _build_values(
        template,
        rows,
        date_from=selected_date_from,
        date_to=selected_date_to,
        selected_district=selected_district,
        district_sales=district_sales,
        sales_by_nm_district=sales_by_nm_district,
        warehouse_priority_rows=warehouse_priority_rows,
        fbs_stocks_by_nm=fbs_stocks_by_nm,
    )
    active_rows = len(values)

    logger.info(
        f"Supply plan: articles={len(articles)}, rows={len(rows)}, selected_period={selected_date_from}..{selected_date_to}, "
        f"latest_date={latest_date}, "
        f"districts_with_sales={sum(1 for qty, _ in district_sales.values() if qty)}"
    )

    # Reuse existing template-owned sheet if possible.
    existing_sheet_props = await _get_sheet_properties(service, spreadsheet_id, TITLE)
    existing_sheet_id = int(existing_sheet_props["sheetId"]) if existing_sheet_props else None

    if existing_sheet_id is not None:
        # Refresh: ensure grid size, write values only (skip dimensions/styles)
        previous_row_count = max(active_rows, 100)
        previous_col_count = MAX_COLS
        if existing_sheet_props:
            previous_row_count = int(
                existing_sheet_props.get("gridProperties", {}).get("rowCount")
                or previous_row_count
            )
            previous_col_count = int(
                existing_sheet_props.get("gridProperties", {}).get("columnCount")
                or previous_col_count
            )
        await _trim_extra_sheet_columns(
            service,
            spreadsheet_id,
            sheet_id=existing_sheet_id,
            current_col_count=previous_col_count,
        )
        await _run_sync(
            service.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"requests": [{
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": existing_sheet_id,
                            "gridProperties": {
                                "rowCount": max(active_rows, 100),
                                "columnCount": MAX_COLS,
                            },
                        },
                        "fields": "gridProperties.rowCount,gridProperties.columnCount",
                    }
                }]},
            ).execute
        )
        await _write_values(service, spreadsheet_id, values)
        await _write_technical_helper_values(
            service,
            spreadsheet_id,
            active_rows=active_rows,
        )
        if active_rows > previous_row_count:
            await _apply_requests(
                service,
                spreadsheet_id,
                _expanded_data_row_format_requests(
                    existing_sheet_id,
                    start_row=previous_row_count + 1,
                    end_row=active_rows,
                ),
                "Supply expanded row formats",
            )
        await _clear_tail_rows(service, spreadsheet_id, active_rows + 1, previous_row_count)
        await _clear_technical_helper_tail(
            service,
            spreadsheet_id,
            start_row=active_rows + 1,
            end_row=previous_row_count,
        )
    else:
        # Missing tab in a client workbook: prefer copying the formatted sheet
        # from the master prototype instead of reconstructing visual layout in code.
        prototype_spreadsheet_id = settings.master_template_spreadsheet_id or DEFAULT_SPREADSHEET_ID
        sheet_id = await _copy_sheet_from_prototype(
            service,
            prototype_spreadsheet_id=prototype_spreadsheet_id,
            destination_spreadsheet_id=spreadsheet_id,
            title=TITLE,
        )
        if sheet_id is not None:
            copied_props = await _get_sheet_properties(service, spreadsheet_id, TITLE)
            copied_row_count = max(active_rows, 100)
            copied_col_count = MAX_COLS
            if copied_props:
                copied_row_count = int(
                    copied_props.get("gridProperties", {}).get("rowCount")
                    or copied_row_count
                )
                copied_col_count = int(
                    copied_props.get("gridProperties", {}).get("columnCount")
                    or copied_col_count
                )
            await _trim_extra_sheet_columns(
                service,
                spreadsheet_id,
                sheet_id=sheet_id,
                current_col_count=copied_col_count,
            )
            await _run_sync(
                service.spreadsheets().batchUpdate(
                    spreadsheetId=spreadsheet_id,
                    body={"requests": [{
                        "updateSheetProperties": {
                            "properties": {
                                "sheetId": sheet_id,
                                "gridProperties": {
                                    "rowCount": max(active_rows, copied_row_count, 100),
                                    "columnCount": MAX_COLS,
                                },
                            },
                            "fields": "gridProperties.rowCount,gridProperties.columnCount",
                        }
                    }]},
            ).execute
            )
            await _write_values(service, spreadsheet_id, values)
            await _write_technical_helper_values(
                service,
                spreadsheet_id,
                active_rows=active_rows,
            )
            if active_rows > copied_row_count:
                await _apply_requests(
                    service,
                    spreadsheet_id,
                    _expanded_data_row_format_requests(
                        sheet_id,
                        start_row=copied_row_count + 1,
                        end_row=active_rows,
                    ),
                    "Supply copied-sheet expanded row formats",
                )
            await _clear_tail_rows(service, spreadsheet_id, active_rows + 1, copied_row_count)
            await _clear_technical_helper_tail(
                service,
                spreadsheet_id,
                start_row=active_rows + 1,
                end_row=copied_row_count,
            )
            await apply_prototype_tab_layout(service, spreadsheet_id)
        else:
            raise RuntimeError(
                "Supply plan sheet is missing and could not be copied from the prototype. "
                "This builder no longer recreates header/layout in code; restore the tab "
                "from the master template first."
            )

    logger.success(f"'{TITLE}' ready: https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build 'План поставок' in an existing spreadsheet")
    parser.add_argument("--template-json", default=DEFAULT_TEMPLATE_JSON)
    parser.add_argument("--spreadsheet-id", default=DEFAULT_SPREADSHEET_ID)
    args = parser.parse_args()
    asyncio.run(main(args.template_json, args.spreadsheet_id))
