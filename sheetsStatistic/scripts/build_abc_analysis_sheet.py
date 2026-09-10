from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import re
import statistics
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
from database.models import FunnelDaily, ManualInputValue
from database.session import get_session
from services.sheets.auth import get_sheets_service
from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.storage.ad_campaigns_db import AdCampaignsDbService
from services.storage.finance_db import FinanceDbService
from services.storage.funnel_db import FunnelDbService
from services.storage.nm_cost_history_db import NmCostHistoryService
from services.storage.paid_storage_db import PaidStorageDbService
from services.storage.warehouses_db import WarehousesDbService
from utils.date_utils import msk_yesterday
from database.models import SupplierSaleRaw
from database.session import get_session as get_session_ctx

from scripts.build_drr_dynamics_sheet import (
    _add_sheet,
    _apply_requests,
    _cell_a1,
    _col_letter,
    _delete_sheet_if_exists,
    _ensure_grid_size,
    _get_sheet_id_by_name,
    _load_template,
    _parse_a1,
    _photo_formula,
    _product_link_formula,
    _run_sync,
    _read_start_date,
)


DEFAULT_TEMPLATE_JSON = str(Path(__file__).resolve().parents[1] / "templates" / "abc_analysis_template.json.gz")
TITLE = "ABC Анализ"
DATA_START_ROW = 6
STATIC_ROW_COUNT = 5
REQUEST_CHUNK = 300
ROW_CHUNK = 25

_FIELD_EXTERNAL_MARKETING = "Затраты на внешний маркетинг"
_FIELD_OWN_STOCK = "Остаток на своем складе/ФФ"

_CURRENT_PERIOD_CELLS = ("A2", "B2")
_COMPARE_PERIOD_CELLS = ("D2", "E2")

_PERCENT_PATTERN = "0.00%;-0.00%;0.00%"
_INTEGER_PATTERN = "# ##0"
_NUMBER_PATTERN = "# ##0.00"
_CHANGE_PERCENT_PATTERN = '0.00"%";-0.00"%";0.00"%"'

_ABC_THRESHOLDS = (0.80, 0.95)
_XYZ_X_MAX = 0.10
_XYZ_Y_MAX = 0.35
_SPARKLINE_WINDOW_DAYS = 30
_COLUMN_GROUP_RANGES = [
    (3, 9),    # C:I
    (11, 35),  # K:AI
    (37, 51),  # AK:AY
    (53, 97),  # BA:CS
    (99, 155), # CU:EY
]
_ROTATED_HEADER_COLUMNS = [10, 36, 52, 98]  # J, AJ, AZ, CT
_CHANGE_SENTINEL = "__ABC_CHANGE__"
_CHANGE_COLUMNS = [
    13, 16, 19, 22, 25, 28, 32, 35,
    39, 42, 45, 48, 51, 55, 58, 61, 64, 67, 70, 73, 76, 79, 82, 85, 88, 91, 94,
    97, 101, 104, 107, 110, 113, 116, 119, 122, 125, 128, 131, 134, 137, 140, 143, 146, 149, 152, 155,
]
_COMPARE_VALUE_COLUMNS = [col - 2 for col in _CHANGE_COLUMNS]
_TRIPLET_START_COLUMNS = [col - 2 for col in _CHANGE_COLUMNS]
_CURRENT_VALUE_COLUMNS = [col - 1 for col in _CHANGE_COLUMNS]
_POSITIVE_GOOD_CHANGE_COLUMNS = [
    16, 19, 22, 32, 35,
    39, 42, 45, 48, 51,
    55, 61, 64, 82, 94,
    97, 101, 107, 149, 152, 155,
]
_NEGATIVE_GOOD_CHANGE_COLUMNS = [
    25, 28, 58,
    73, 76, 79, 85, 88, 91, 94,
    104, 110, 113, 116, 119, 122, 125,
    128, 131, 134, 137, 140, 143, 146,
]
_CHANGE_GOOD_COLOR = {"red": 0.0, "green": 0.45, "blue": 0.20}
_CHANGE_BAD_COLOR = {"red": 0.75, "green": 0.12, "blue": 0.12}


@dataclass(slots=True)
class PeriodMetrics:
    opens: int = 0
    carts: int = 0
    orders: int = 0
    order_sum_after_spp: float = 0.0
    buyouts: int = 0
    buyout_sum: float = 0.0
    ad_spend_internal: float = 0.0
    ad_spend_external: float = 0.0
    storage_wb: float = 0.0
    spp_discount_weighted: float = 0.0
    spp_discount_weight: int = 0
    spp_price_weighted: float = 0.0
    spp_price_weight: int = 0
    buyout_pct_weighted: float = 0.0
    buyout_pct_weight: int = 0
    buyout_pct_sum: float = 0.0
    buyout_pct_days: int = 0
    daily_orders: list[int] | None = None


@dataclass(slots=True)
class ArticleRecord:
    nm_id: int
    vendor_code: str
    source_cluster: str
    group_keys: tuple[str, ...]
    brand: str
    name: str
    cost_per_unit: float
    available_to_order: int


def _parse_sheet_date(raw: Any) -> date | None:
    if isinstance(raw, date):
        return raw
    text = str(raw or "").strip()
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
    except (OverflowError, ValueError):
        return None


def _number(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = (
        str(value or "")
        .replace("\xa0", "")
        .replace(" ", "")
        .replace("₽", "")
        .replace("%", "")
        .replace(",", ".")
        .strip()
    )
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
    if text in {"true", "истина", "да", "1"}:
        return True
    if text in {"false", "ложь", "нет", "0"}:
        return False
    return True


def _date_string(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _safe_div(numerator: float, denominator: float) -> Any:
    if abs(denominator) < 1e-9:
        return "-"
    return numerator / denominator


def _pct_change(compare_value: Any, current_value: Any) -> Any:
    if not isinstance(compare_value, (int, float)):
        return "-"
    if not isinstance(current_value, (int, float)):
        return "-"
    if abs(compare_value) < 1e-9:
        return "-"
    return (current_value / compare_value) - 1.0


def _sum_or_dash(value: float) -> Any:
    return round(value, 2) if abs(value) > 1e-9 else 0.0


def _avg_or_dash(weighted_sum: float, weight: int) -> Any:
    if weight <= 0:
        return "-"
    return weighted_sum / weight


def _average_per_day(values: list[int]) -> Any:
    if not values:
        return "-"
    return sum(values) / len(values)


def _sigma(values: list[int]) -> Any:
    if not values or len(values) <= 1:
        return "-"
    return statistics.pstdev(values)


def _cv(values: list[int]) -> Any:
    average = _average_per_day(values)
    if not isinstance(average, (int, float)) or abs(average) < 1e-9:
        return "-"
    sigma = _sigma(values)
    if not isinstance(sigma, (int, float)):
        return "-"
    return sigma / average


def _weighted_spp_discount(metrics: PeriodMetrics) -> Any:
    if metrics.spp_discount_weight <= 0:
        return "-"
    return (metrics.spp_discount_weighted / metrics.spp_discount_weight) / 100.0


def _normalize_ratio(value: float) -> float:
    return value / 100.0 if value > 1 else value


def _weighted_buyout_pct(metrics: PeriodMetrics) -> Any:
    if metrics.buyout_pct_weight > 0:
        return metrics.buyout_pct_weighted / metrics.buyout_pct_weight
    if metrics.buyout_pct_days > 0:
        return metrics.buyout_pct_sum / metrics.buyout_pct_days
    return "-"


def _average_price_after_spp(metrics: PeriodMetrics) -> Any:
    if metrics.spp_price_weight > 0:
        return metrics.spp_price_weighted / metrics.spp_price_weight
    if metrics.buyouts > 0:
        return metrics.buyout_sum / metrics.buyouts
    return "-"


def _average_price_before_spp(metrics: PeriodMetrics) -> Any:
    price_after = _average_price_after_spp(metrics)
    spp_discount = _weighted_spp_discount(metrics)
    if isinstance(price_after, (int, float)) and isinstance(spp_discount, (int, float)) and spp_discount < 1:
        return price_after / (1 - spp_discount)
    if metrics.buyouts > 0:
        return metrics.buyout_sum / metrics.buyouts
    return "-"


def _revenue_before_spp(metrics: PeriodMetrics) -> Any:
    price_before = _average_price_before_spp(metrics)
    if not isinstance(price_before, (int, float)):
        return "-"
    return price_before * metrics.buyouts


def _sort_number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def _cost_sum(metrics: PeriodMetrics, cost_per_unit: float) -> float:
    return float(cost_per_unit or 0.0) * float(metrics.buyouts or 0)


def _simplified_profit(metrics: PeriodMetrics, cost_per_unit: float) -> float:
    return (
        float(metrics.buyout_sum or 0.0)
        - _cost_sum(metrics, cost_per_unit)
        - float(metrics.ad_spend_internal or 0.0)
        - float(metrics.ad_spend_external or 0.0)
    )


def _profitability(metrics: PeriodMetrics, cost_per_unit: float) -> Any:
    profit = _simplified_profit(metrics, cost_per_unit)
    return _safe_div(profit, float(metrics.buyout_sum or 0.0))


def _roi(metrics: PeriodMetrics, cost_per_unit: float) -> Any:
    investment = (
        _cost_sum(metrics, cost_per_unit)
        + float(metrics.ad_spend_internal or 0.0)
        + float(metrics.ad_spend_external or 0.0)
    )
    profit = _simplified_profit(metrics, cost_per_unit)
    return _safe_div(profit, investment)


def _sparkline_formula(values: list[int]) -> str:
    """Render a column-bar sparkline for the 30-day orders window.

    Sparkline options were expanded compared to the legacy one-line variant:
    - ``ymin=0`` keeps empty days as short bars, not invisible.
    - ``empty=zero`` prevents gaps for missing days.
    - ``lowcolor`` is a neutral gray so zero days do not look like a bug.
    - ``axis=true`` with an unobtrusive ``axiscolor`` makes the zero line
      legible in narrow columns.
    """

    if not values:
        return ""
    refs_expr = "\\".join(str(int(value)) for value in values)
    options = (
        '{"charttype"\\"column";'
        '"color"\\"#2F6BFF";'
        '"highcolor"\\"#0B5394";'
        '"lowcolor"\\"#9AA0A6";'
        '"empty"\\"zero";'
        '"nan"\\"convert";'
        '"ymin"\\0;'
        '"axis"\\TRUE;'
        '"axiscolor"\\"#BDBDBD"}'
    )
    return f'=ЕСЛИОШИБКА(SPARKLINE({{{refs_expr}}};{options});"")'


def _format_change_triplet(compare_value: Any, current_value: Any) -> list[Any]:
    return [compare_value, current_value, _pct_change(compare_value, current_value)]


def _advice(abc_profit: str, xyz: str) -> str:
    if xyz == _XYZ_NO_DATA:
        return "Недостаточно данных: дождаться заказов или расширить период анализа"
    if abc_profit == "A" and xyz == "X":
        return "Держать высокий остаток, масштабировать рекламу аккуратно"
    if abc_profit == "A" and xyz == "Y":
        return "Контролировать остатки, усиливать рекламу точечно"
    if abc_profit == "A" and xyz == "Z":
        return "Закупать осторожно, держать запас только под спрос"
    if abc_profit == "B" and xyz == "X":
        return "Поддерживать в наличии, проверять рост маржи"
    if abc_profit == "B" and xyz == "Y":
        return "Работать по умеренному запасу и тестам рекламы"
    if abc_profit == "B" and xyz == "Z":
        return "Минимизировать риск по запасу, следить за динамикой"
    if xyz == "Z":
        return "Снижать остаток и не разгонять рекламу без сигнала спроса"
    return "Держать минимальный остаток и пересматривать стратегию"


_XYZ_NO_DATA = "—"
_ABC_ZERO = "0"
_ABC_LOSS = "L"


def _xyz_class(cv_value: Any) -> str:
    if not isinstance(cv_value, (int, float)):
        return _XYZ_NO_DATA
    if cv_value <= _XYZ_X_MAX:
        return "X"
    if cv_value <= _XYZ_Y_MAX:
        return "Y"
    return "Z"


def _classify_abc(
    metric_by_nm: dict[int, float],
    *,
    zero_label: str = _ABC_ZERO,
    negative_label: str | None = None,
) -> dict[int, str]:
    positive_items = [(nm_id, value) for nm_id, value in metric_by_nm.items() if value > 0]
    result: dict[int, str] = {}

    for nm_id, value in metric_by_nm.items():
        if value > 0:
            result[nm_id] = "C"
        elif value < 0 and negative_label:
            result[nm_id] = negative_label
        else:
            result[nm_id] = zero_label

    if not positive_items:
        return result

    positive_items.sort(key=lambda item: item[1], reverse=True)
    total = sum(value for _, value in positive_items)
    if total <= 0:
        return result

    running_share = 0.0
    for nm_id, value in positive_items:
        running_share += value / total
        if running_share <= _ABC_THRESHOLDS[0]:
            result[nm_id] = "A"
        elif running_share <= _ABC_THRESHOLDS[1]:
            result[nm_id] = "B"
        else:
            result[nm_id] = "C"
    return result


async def _read_period_ranges(service, spreadsheet_id: str) -> tuple[tuple[date, date], tuple[date, date]]:
    """Read the user-configured analysis and comparison periods from the sheet.

    The user enters dates in A2:B2 (current period) and D2:E2 (compare period).
    We respect whatever the user typed. The only corrections applied:
    - If a cell is empty or unparseable, fall back to a sensible default.
    - ``end`` is clamped to yesterday (no future dates).
    - If ``start > end`` after clamping, auto-compute a 7-day window ending yesterday.
    """

    yesterday = msk_yesterday()
    default_current_end = yesterday
    default_current_start = yesterday - timedelta(days=6)
    default_compare_end = default_current_start - timedelta(days=1)
    default_compare_start = default_compare_end - timedelta(days=6)

    existing_sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    if existing_sheet_id is None:
        return (default_current_start, default_current_end), (default_compare_start, default_compare_end)

    result = await _run_sync(
        service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!A2:E2",
            valueRenderOption="FORMATTED_VALUE",
        ).execute
    )
    values = (result.get("values") or [[]])[0]
    raw_current_start = values[0] if len(values) > 0 else ""
    raw_current_end = values[1] if len(values) > 1 else ""
    raw_compare_start = values[3] if len(values) > 3 else ""
    raw_compare_end = values[4] if len(values) > 4 else ""

    current_start = _parse_sheet_date(raw_current_start) or default_current_start
    current_end = _parse_sheet_date(raw_current_end) or default_current_end
    compare_start = _parse_sheet_date(raw_compare_start) or default_compare_start
    compare_end = _parse_sheet_date(raw_compare_end) or default_compare_end

    # Clamp to yesterday
    current_end = min(current_end, yesterday)
    compare_end = min(compare_end, yesterday)

    # Fix reversed ranges
    if current_start > current_end:
        current_start = current_end - timedelta(days=6)
    if compare_start > compare_end:
        compare_start = compare_end - timedelta(days=6)

    return (current_start, current_end), (compare_start, compare_end)


async def _get_latest_funnel_date(spreadsheet_id: str) -> date | None:
    async with get_session() as session:
        result = await session.execute(
            select(func.max(FunnelDaily.report_date)).where(FunnelDaily.spreadsheet_id == spreadsheet_id)
        )
        return result.scalar_one_or_none()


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
    except Exception:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range="'Артикулы'!A2:H",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
        rows = result.get("values", [])
        layout = "old"
    state: dict[int, dict[str, Any]] = {}
    for row in rows:
        if layout == "new":
            try:
                nm_id = int(row[7]) if len(row) > 7 and str(row[7]).strip() else 0
            except (TypeError, ValueError):
                nm_id = 0
            groups = [str(row[idx]).strip() for idx in (4, 5, 6) if len(row) > idx and str(row[idx]).strip()]
            cluster = str(row[4]).strip() if len(row) > 4 else ""
            vendor_code = str(row[12]).strip() if len(row) > 12 else ""
            active = _bool_value(row[15]) if len(row) > 15 and str(row[15]).strip() else False
            brand = str(row[2]).strip() if len(row) > 2 else ""
            cost = round(_number(row[14]) if len(row) > 14 else 0.0, 2)
        else:
            try:
                nm_id = int(row[4]) if len(row) > 4 and str(row[4]).strip() else 0
            except (TypeError, ValueError):
                nm_id = 0
            groups = [str(row[idx]).strip() for idx in (1, 2, 3) if len(row) > idx and str(row[idx]).strip()]
            cluster = str(row[1]).strip() if len(row) > 1 else ""
            vendor_code = str(row[5]).strip() if len(row) > 5 else ""
            active = _bool_value(row[6]) if len(row) > 6 and str(row[6]).strip() else False
            brand = str(row[0]).strip() if row else ""
            cost = round(_number(row[7]) if len(row) > 7 else 0.0, 2)
        if nm_id <= 0:
            continue
        state[nm_id] = {
            "brand": brand,
            "cluster": cluster,
            "groups": groups,
            "vendor_code": vendor_code,
            "active": active,
            "cost": cost,
        }
    return state


async def _load_buyouts_from_sales_report(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> dict[int, int]:
    """Count buyouts per nm_id from supplier_sale_raw for the period.

    Only rows with sale_id starting with 'S' are counted (sales, not returns).
    This gives the actual buyout count that may exceed orders in the funnel
    because WB updates buyout data retroactively.
    """

    async with get_session_ctx() as session:
        result = await session.execute(
            select(
                SupplierSaleRaw.nm_id,
                func.count(SupplierSaleRaw.id),
            )
            .where(
                SupplierSaleRaw.spreadsheet_id == spreadsheet_id,
                SupplierSaleRaw.report_date >= date_from,
                SupplierSaleRaw.report_date <= date_to,
                SupplierSaleRaw.sale_id.like("S%"),
            )
            .group_by(SupplierSaleRaw.nm_id)
        )
        return {int(row[0]): int(row[1]) for row in result.all()}


async def _load_buyouts_from_sales_report_for_window(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> list[tuple[date, int, int]]:
    """Load raw buyout counts per day and nm_id once for an arbitrary window."""
    async with get_session_ctx() as session:
        result = await session.execute(
            select(
                SupplierSaleRaw.report_date,
                SupplierSaleRaw.nm_id,
                func.count(SupplierSaleRaw.id),
            )
            .where(
                SupplierSaleRaw.spreadsheet_id == spreadsheet_id,
                SupplierSaleRaw.report_date >= date_from,
                SupplierSaleRaw.report_date <= date_to,
                SupplierSaleRaw.sale_id.like("S%"),
            )
            .group_by(SupplierSaleRaw.report_date, SupplierSaleRaw.nm_id)
        )
        return [
            (_parse_sheet_date(row[0]), int(row[1]), int(row[2]))
            for row in result.all()
            if _parse_sheet_date(row[0]) is not None and int(row[1] or 0) > 0
        ]


_EXTERNAL_MARKETING_CATEGORIES = frozenset({
    "(-) Пополнение рекламных кабинетов",
    "(-) Прочие на маркетинг и рекламу",
    "(-) Реклама в интернете",
    "(-) Оплата сервисов для маркетинга",
    "(-) Услуги по созданию контента",
    "(-) Логистика по самовыкупам",
    "(-) Оплата самовыкупов товара",
    "(-) Сервисы для самовыкупов",
})


async def _load_operations_tax_and_marketing(
    service,
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
) -> tuple[float, float]:
    """Load tax rate from R2 and sum external marketing spend for the period.

    Returns (tax_rate_decimal, marketing_spend_rub).
    Tax rate is read from 'Операции'!R2 as a percentage (e.g. 7% → 0.07).
    Marketing spend is the absolute sum of column D where column E matches
    one of the external marketing categories and column B date falls within
    [date_from, date_to].
    """

    try:
        resp = await _run_sync(
            service.spreadsheets().values().batchGet(
                spreadsheetId=spreadsheet_id,
                ranges=[
                    "'Операции'!R2",
                    "'Операции'!B2:I5000",
                ],
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
    except Exception as exc:
        logger.warning(f"ABC: cannot read Операции sheet: {exc}")
        return 0.0, 0.0

    # Tax rate
    tax_raw = (resp.get("valueRanges", [{}])[0].get("values") or [[0]])[0]
    tax_value = tax_raw[0] if tax_raw else 0
    if isinstance(tax_value, str):
        tax_value = tax_value.replace("%", "").replace(",", ".").replace(" ", "").strip()
        try:
            tax_value = float(tax_value)
        except ValueError:
            tax_value = 0.0
    tax_rate = float(tax_value)
    # If > 1, it's a percentage like 7 → convert to 0.07
    if tax_rate > 1:
        tax_rate = tax_rate / 100.0

    # Marketing spend
    rows = resp.get("valueRanges", [{}])[1].get("values") or []
    marketing_total = 0.0
    for row in rows:
        if len(row) < 4:
            continue
        # Skip rows marked "Не учитывать" (column I = True)
        if len(row) > 7 and row[7] is True:
            continue
        row_date = _parse_sheet_date(row[0])
        if row_date is None or row_date < date_from or row_date > date_to:
            continue
        category = str(row[3]).strip() if row[3] else ""
        if category not in _EXTERNAL_MARKETING_CATEGORIES:
            continue
        amount_raw = row[2]
        if isinstance(amount_raw, (int, float)):
            amount = abs(float(amount_raw))
        else:
            text = str(amount_raw or "").replace("\xa0", "").replace(" ", "").replace(",", ".").replace("₽", "").strip()
            try:
                amount = abs(float(text))
            except ValueError:
                amount = 0.0
        marketing_total += amount

    return tax_rate, round(marketing_total, 2)


async def _load_manual_series(spreadsheet_id: str) -> dict[str, dict[str, dict[date, float]]]:
    async with get_session() as session:
        result = await session.execute(
            select(ManualInputValue)
            .where(
                ManualInputValue.spreadsheet_id == spreadsheet_id,
                ManualInputValue.entity_type == "sku",
                ManualInputValue.field_key.in_([_FIELD_EXTERNAL_MARKETING, _FIELD_OWN_STOCK]),
            )
            .order_by(
                ManualInputValue.field_key.asc(),
                ManualInputValue.entity_key.asc(),
                ManualInputValue.report_date.asc(),
            )
        )
        rows = list(result.scalars().all())

    series: dict[str, dict[str, dict[date, float]]] = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        try:
            value = json.loads(row.value_json)
        except Exception:
            value = row.value_json
        series[row.field_key][row.entity_key][row.report_date] = _number(value)
    return series


def _sum_manual_period(
    manual_series: dict[str, dict[str, dict[date, float]]],
    field_key: str,
    vendor_code: str,
    date_from: date,
    date_to: date,
) -> float:
    values = manual_series.get(field_key, {}).get(vendor_code, {})
    return sum(value for day, value in values.items() if date_from <= day <= date_to)


def _latest_manual_value(
    manual_series: dict[str, dict[str, dict[date, float]]],
    field_key: str,
    vendor_code: str,
    date_to: date,
) -> float:
    values = manual_series.get(field_key, {}).get(vendor_code, {})
    candidates = [(day, value) for day, value in values.items() if day <= date_to]
    if not candidates:
        return 0.0
    candidates.sort(key=lambda item: item[0], reverse=True)
    return float(candidates[0][1] or 0.0)


def _sum_external_sheet_period(
    external_rows: list[list[Any]],
    article: ArticleRecord,
    group_article_count: dict[str, int],
    date_from: date,
    date_to: date,
) -> float:
    def _normalize_target(value: Any) -> str:
        return " ".join(str(value or "").strip().lower().split())

    vendor_key = _normalize_target(article.vendor_code)
    group_keys = tuple(_normalize_target(value) for value in article.group_keys if _normalize_target(value))
    if not vendor_key:
        return 0.0

    total = 0.0
    for row in external_rows:
        if len(row) < 8:
            continue
        start_date = _parse_sheet_date(row[1] if len(row) > 1 else "")
        end_date = _parse_sheet_date(row[2] if len(row) > 2 else "")
        if start_date is None:
            continue
        if end_date is None:
            end_date = start_date
        if end_date < start_date:
            start_date, end_date = end_date, start_date

        raw_targets = str(row[7] if len(row) > 7 else "").strip()
        if not raw_targets:
            continue
        target_candidates = [
            _normalize_target(part)
            for part in re.split(r"[\n,;]+", raw_targets)
            if _normalize_target(part)
        ]
        if not target_candidates:
            normalized_full = _normalize_target(raw_targets)
            target_candidates = [normalized_full] if normalized_full else []
        direct_match = vendor_key in target_candidates
        matched_group_keys = [group_key for group_key in group_keys if group_key in target_candidates]
        if not direct_match and not matched_group_keys:
            continue

        amount = _number(row[6] if len(row) > 6 else 0)
        total_days = (end_date - start_date).days + 1
        if total_days <= 0 or abs(amount) < 1e-9:
            continue

        overlap_start = max(start_date, date_from)
        overlap_end = min(end_date, date_to)
        if overlap_end < overlap_start:
            continue

        overlap_days = (overlap_end - overlap_start).days + 1
        row_amount = float(amount) * overlap_days / total_days
        if direct_match:
            total += row_amount
            continue
        cluster_size = max(1, int(max(group_article_count.get(group_key, 0) for group_key in matched_group_keys) or 0))
        total += row_amount / cluster_size

    return round(total, 2)


async def _load_external_ads_rows_from_db(spreadsheet_id: str) -> list[list[Any]]:
    """Load raw rows of the sheet 'Внешняя реклама и самовыкупы' from DB.

    We intentionally read the DB-backed manual rows here instead of the
    spreadsheet itself so ABC uses the same source of truth as SKU/cluster
    calculations and does not depend on a fresh sheet read.
    """

    async with get_session() as session:
        rows = (
            await session.execute(
                select(ManualInputValue.value_json).where(
                    ManualInputValue.spreadsheet_id == spreadsheet_id,
                    ManualInputValue.entity_type == "external_ads_self_buyouts",
                    ManualInputValue.entity_key == "__rows__",
                )
            )
        ).scalars().all()

    restored: list[list[Any]] = []
    for raw in rows:
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue

        left = payload.get("left") or []
        right = payload.get("right") or []
        if not isinstance(left, list):
            left = []
        if not isinstance(right, list):
            right = []

        row = list(left[:9])
        while len(row) < 9:
            row.append("")
        row.append("")
        row.extend(list(right[:3]))
        while len(row) < 13:
            row.append("")
        restored.append(row)

    return restored


async def _load_latest_warehouse_totals(spreadsheet_id: str, date_to: date) -> dict[int, int]:
    rows = await WarehousesDbService().get_rows(spreadsheet_id, date_to=date_to)
    latest_date_by_nm: dict[int, date] = {}
    totals_by_key: dict[tuple[int, date], int] = defaultdict(int)

    for row in rows:
        nm_id = int(row.get("nmId") or 0)
        report_date = _parse_sheet_date(row.get("reportDate"))
        if nm_id <= 0 or report_date is None:
            continue
        totals_by_key[(nm_id, report_date)] += int(row.get("quantity") or 0)
        if nm_id not in latest_date_by_nm or report_date > latest_date_by_nm[nm_id]:
            latest_date_by_nm[nm_id] = report_date

    return {
        nm_id: totals_by_key[(nm_id, report_date)]
        for nm_id, report_date in latest_date_by_nm.items()
    }


def _init_metrics(day_count: int) -> PeriodMetrics:
    return PeriodMetrics(daily_orders=[0 for _ in range(day_count)])


def _aggregate_funnel_period(
    rows: list[Any],
    date_from: date,
    date_to: date,
) -> dict[int, PeriodMetrics]:
    day_count = max(1, (date_to - date_from).days + 1)
    metrics_by_nm: dict[int, PeriodMetrics] = defaultdict(lambda: _init_metrics(day_count))

    for row in rows:
        row_date = _parse_sheet_date(row.date)
        if row_date is None or row_date < date_from or row_date > date_to:
            continue
        nm_id = int(row.nm_id or 0)
        if nm_id <= 0:
            continue
        metrics = metrics_by_nm[nm_id]
        day_index = (row_date - date_from).days
        metrics.opens += int(row.open_count or 0)
        metrics.carts += int(row.cart_count or 0)
        metrics.orders += int(row.order_count or 0)
        metrics.order_sum_after_spp += float(row.order_sum or 0.0)
        metrics.buyouts += int(row.buyout_count or 0)
        metrics.buyout_sum += float(row.buyout_sum or 0.0)
        metrics.daily_orders[day_index] += int(row.order_count or 0)
        if float(row.spp_price or 0.0) > 0 and int(row.buyout_count or 0) > 0:
            metrics.spp_discount_weighted += float(row.spp_discount or 0.0) * int(row.buyout_count or 0)
            metrics.spp_discount_weight += int(row.buyout_count or 0)
            metrics.spp_price_weighted += float(row.spp_price or 0.0) * int(row.buyout_count or 0)
            metrics.spp_price_weight += int(row.buyout_count or 0)

    return dict(metrics_by_nm)


def _aggregate_funnel_windows(
    rows: list[Any],
    *,
    current_period: tuple[date, date],
    compare_period: tuple[date, date],
    sparkline_period: tuple[date, date],
) -> tuple[dict[int, PeriodMetrics], dict[int, PeriodMetrics], dict[int, list[int]]]:
    current_day_count = max(1, (current_period[1] - current_period[0]).days + 1)
    compare_day_count = max(1, (compare_period[1] - compare_period[0]).days + 1)
    sparkline_day_count = max(1, (sparkline_period[1] - sparkline_period[0]).days + 1)
    current_metrics_by_nm: dict[int, PeriodMetrics] = defaultdict(lambda: _init_metrics(current_day_count))
    compare_metrics_by_nm: dict[int, PeriodMetrics] = defaultdict(lambda: _init_metrics(compare_day_count))
    sparkline_series_by_nm: dict[int, list[int]] = defaultdict(lambda: [0] * sparkline_day_count)

    current_start, current_end = current_period
    compare_start, compare_end = compare_period
    sparkline_start, sparkline_end = sparkline_period

    for row in rows:
        row_date = _parse_sheet_date(row.date)
        if row_date is None:
            continue
        nm_id = int(row.nm_id or 0)
        if nm_id <= 0:
            continue

        if current_start <= row_date <= current_end:
            metrics = current_metrics_by_nm[nm_id]
            day_index = (row_date - current_start).days
            metrics.opens += int(row.open_count or 0)
            metrics.carts += int(row.cart_count or 0)
            metrics.orders += int(row.order_count or 0)
            metrics.order_sum_after_spp += float(row.order_sum or 0.0)
            metrics.buyouts += int(row.buyout_count or 0)
            metrics.buyout_sum += float(row.buyout_sum or 0.0)
            metrics.daily_orders[day_index] += int(row.order_count or 0)
            if float(row.spp_price or 0.0) > 0 and int(row.buyout_count or 0) > 0:
                buyout_count = int(row.buyout_count or 0)
                metrics.spp_discount_weighted += float(row.spp_discount or 0.0) * buyout_count
                metrics.spp_discount_weight += buyout_count
                metrics.spp_price_weighted += float(row.spp_price or 0.0) * buyout_count
                metrics.spp_price_weight += buyout_count
            buyout_pct_raw = float(row.buyout_pct or 0.0)
            if buyout_pct_raw:
                buyout_pct_value = _normalize_ratio(buyout_pct_raw)
                metrics.buyout_pct_sum += buyout_pct_value
                metrics.buyout_pct_days += 1
                buyout_count = int(row.buyout_count or 0)
                if buyout_count > 0:
                    metrics.buyout_pct_weighted += buyout_pct_value * buyout_count
                    metrics.buyout_pct_weight += buyout_count

        if compare_start <= row_date <= compare_end:
            metrics = compare_metrics_by_nm[nm_id]
            day_index = (row_date - compare_start).days
            metrics.opens += int(row.open_count or 0)
            metrics.carts += int(row.cart_count or 0)
            metrics.orders += int(row.order_count or 0)
            metrics.order_sum_after_spp += float(row.order_sum or 0.0)
            metrics.buyouts += int(row.buyout_count or 0)
            metrics.buyout_sum += float(row.buyout_sum or 0.0)
            metrics.daily_orders[day_index] += int(row.order_count or 0)
            if float(row.spp_price or 0.0) > 0 and int(row.buyout_count or 0) > 0:
                buyout_count = int(row.buyout_count or 0)
                metrics.spp_discount_weighted += float(row.spp_discount or 0.0) * buyout_count
                metrics.spp_discount_weight += buyout_count
                metrics.spp_price_weighted += float(row.spp_price or 0.0) * buyout_count
                metrics.spp_price_weight += buyout_count
            buyout_pct_raw = float(row.buyout_pct or 0.0)
            if buyout_pct_raw:
                buyout_pct_value = _normalize_ratio(buyout_pct_raw)
                metrics.buyout_pct_sum += buyout_pct_value
                metrics.buyout_pct_days += 1
                buyout_count = int(row.buyout_count or 0)
                if buyout_count > 0:
                    metrics.buyout_pct_weighted += buyout_pct_value * buyout_count
                    metrics.buyout_pct_weight += buyout_count

        if sparkline_start <= row_date <= sparkline_end:
            sparkline_series_by_nm[nm_id][(row_date - sparkline_start).days] += int(row.order_count or 0)

    return dict(current_metrics_by_nm), dict(compare_metrics_by_nm), dict(sparkline_series_by_nm)


def _aggregate_buyouts_by_periods(
    rows: list[tuple[date, int, int]],
    *,
    current_period: tuple[date, date],
    compare_period: tuple[date, date],
) -> tuple[dict[int, int], dict[int, int]]:
    current: dict[int, int] = defaultdict(int)
    compare: dict[int, int] = defaultdict(int)
    current_start, current_end = current_period
    compare_start, compare_end = compare_period
    for report_date, nm_id, qty in rows:
        if compare_start <= report_date <= compare_end:
            compare[nm_id] += qty
        if current_start <= report_date <= current_end:
            current[nm_id] += qty
    return dict(current), dict(compare)


def _aggregate_daily_orders_window(
    rows: list[Any],
    date_from: date,
    date_to: date,
) -> dict[int, list[int]]:
    """Return orders per day per nm_id for an arbitrary window.

    Missing days are filled with zero so the resulting list length equals
    ``(date_to - date_from).days + 1``. Used for the 30-day AC sparkline,
    independently of the ABC ``current`` period length.
    """

    day_count = max(1, (date_to - date_from).days + 1)
    result: dict[int, list[int]] = defaultdict(lambda: [0] * day_count)
    for row in rows:
        row_date = _parse_sheet_date(row.date)
        if row_date is None or row_date < date_from or row_date > date_to:
            continue
        nm_id = int(row.nm_id or 0)
        if nm_id <= 0:
            continue
        idx = (row_date - date_from).days
        result[nm_id][idx] += int(row.order_count or 0)
    return dict(result)


def _aggregate_ads_period(
    rows: list[Any],
    date_from: date,
    date_to: date,
) -> dict[int, float]:
    spend_by_nm: dict[int, float] = defaultdict(float)
    for row in rows:
        row_date = _parse_sheet_date(row.date)
        if row_date is None or row_date < date_from or row_date > date_to:
            continue
        nm_id = int(row.nm_id or 0)
        if nm_id <= 0:
            continue
        spend_by_nm[nm_id] += float(row.spend or 0.0)
    return dict(spend_by_nm)


def _aggregate_paid_storage_period(
    rows: list[dict[str, Any]],
    date_from: date,
    date_to: date,
) -> dict[int, float]:
    storage_by_nm: dict[int, float] = defaultdict(float)
    for row in rows:
        row_date = _parse_sheet_date(row.get("date"))
        if row_date is None or row_date < date_from or row_date > date_to:
            continue
        nm_id = int(row.get("nmId") or 0)
        if nm_id <= 0:
            continue
        warehouse_price = float(row.get("warehousePrice") or 0.0)
        loyalty_discount = float(row.get("loyaltyDiscount") or 0.0)
        storage_by_nm[nm_id] += max(0.0, warehouse_price - loyalty_discount)
    return {nm_id: round(total, 2) for nm_id, total in storage_by_nm.items()}


@dataclass(slots=True)
class FinancePeriodMetrics:
    """Aggregated finance metrics per nm_id for a given period."""

    commission_rub: float = 0.0
    logistics_rub: float = 0.0
    acceptance_rub: float = 0.0
    acquiring_rub: float = 0.0
    for_pay_rub: float = 0.0
    buyouts_qty: float = 0.0
    buyout_sum_after_spp: float = 0.0


def _finance_metrics_from_dict(values: dict[str, float] | None) -> FinancePeriodMetrics:
    values = values or {}
    return FinancePeriodMetrics(
        commission_rub=float(values.get("commission_rub") or 0.0),
        logistics_rub=float(values.get("logistics_rub") or 0.0),
        acceptance_rub=float(values.get("acceptance_rub") or 0.0),
        acquiring_rub=float(values.get("acquiring_rub") or 0.0),
        for_pay_rub=float(values.get("for_pay_rub") or 0.0),
        buyouts_qty=float(values.get("buyouts_qty") or 0.0),
        buyout_sum_after_spp=float(values.get("buyout_sum_after_spp") or 0.0),
    )


def _aggregate_finance_period(
    rows: list[dict[str, Any]],
    date_from: date,
    date_to: date,
) -> dict[int, FinancePeriodMetrics]:
    """Aggregate finance detailed rows per nm_id for the ABC builder.

    All money fields come pre-parsed as floats from ``FinanceDbService.get_rows``.

    ``buyouts_qty`` counts net buyouts: quantity where docTypeName == "Продажа"
    minus quantity where docTypeName == "Возврат".

    ``buyout_sum_after_spp`` sums retailPriceWithDisc × quantity_sign where
    quantity_sign is +1 for sales and -1 for returns.
    """

    metrics_by_nm: dict[int, FinancePeriodMetrics] = defaultdict(FinancePeriodMetrics)
    for row in rows:
        rr_date = _parse_sheet_date(row.get("rrDate"))
        if rr_date is None or rr_date < date_from or rr_date > date_to:
            continue
        nm_id = int(row.get("nmId") or 0)
        if nm_id <= 0:
            continue
        m = metrics_by_nm[nm_id]
        m.commission_rub += float(row.get("vw") or 0.0) + float(row.get("vwNds") or 0.0)
        m.logistics_rub += float(row.get("deliveryService") or 0.0)
        m.acceptance_rub += float(row.get("paidAcceptance") or 0.0)
        m.acquiring_rub += float(row.get("acquiringFee") or 0.0)
        m.for_pay_rub += float(row.get("forPay") or 0.0)

        doc_type = str(row.get("docTypeName") or "")
        qty = float(row.get("quantity") or 0)
        retail_price_disc = float(row.get("retailPriceWithDisc") or 0.0)

        if doc_type == "Продажа":
            m.buyouts_qty += qty
            m.buyout_sum_after_spp += retail_price_disc * qty
        elif doc_type == "Возврат":
            m.buyouts_qty -= qty
            m.buyout_sum_after_spp -= retail_price_disc * qty
    return dict(metrics_by_nm)


_TAX_CATEGORY_PREFIX = "(-) Налог"


def _allocate_tax_from_operations(
    ops_rows: list[list[Any]],
    finance_by_nm: dict[int, FinancePeriodMetrics],
    date_from: date,
    date_to: date,
) -> dict[int, float]:
    """Allocate tax from the 'Операции' sheet proportionally to buyout_sum_after_spp.

    Sums all rows in ``ops_rows`` whose category starts with ``(-) Налог``
    and whose date falls within [date_from, date_to]. The total is then
    distributed across SKUs in proportion to each SKU's ``buyout_sum_after_spp``.

    Returns a dict mapping nm_id → allocated tax in RUB.
    If no tax entries exist for the period, returns an empty dict (callers
    should render ``"-"`` for missing keys).
    """

    tax_total = 0.0
    for row in ops_rows:
        if len(row) < 4:
            continue
        # Skip rows marked "Не учитывать" (column I = True)
        if len(row) > 7 and row[7] is True:
            continue
        row_date = _parse_sheet_date(row[0])
        if row_date is None or row_date < date_from or row_date > date_to:
            continue
        category = str(row[3]).strip() if row[3] else ""
        if not category.startswith(_TAX_CATEGORY_PREFIX):
            continue
        amount_raw = row[2]
        if isinstance(amount_raw, (int, float)):
            amount = abs(float(amount_raw))
        else:
            text = str(amount_raw or "").replace("\xa0", "").replace(" ", "").replace(",", ".").replace("₽", "").strip()
            try:
                amount = abs(float(text))
            except ValueError:
                amount = 0.0
        tax_total += amount

    if tax_total < 1e-9:
        return {}

    # Allocate proportionally to buyout_sum_after_spp
    total_revenue = sum(
        abs(m.buyout_sum_after_spp) for m in finance_by_nm.values()
        if m.buyout_sum_after_spp
    )
    if total_revenue < 1e-9:
        return {}

    allocation: dict[int, float] = {}
    for nm_id, m in finance_by_nm.items():
        sku_revenue = abs(m.buyout_sum_after_spp)
        if sku_revenue < 1e-9:
            continue
        allocation[nm_id] = round(tax_total * sku_revenue / total_revenue, 2)
    return allocation


async def _load_article_records(
    service,
    spreadsheet_id: str,
    current_end: date,
) -> list[ArticleRecord]:
    articles = await FunnelDbService().get_unique_articles(spreadsheet_id)
    article_meta_by_nm = {
        int(article.get("nmId") or 0): article
        for article in articles
        if int(article.get("nmId") or 0) > 0
    }
    article_state = await _read_article_state(service, spreadsheet_id)
    manual_series = await _load_manual_series(spreadsheet_id)
    warehouse_totals = await _load_latest_warehouse_totals(spreadsheet_id, current_end)

    records: list[ArticleRecord] = []
    for nm_id, state in sorted(article_state.items()):
        if not state.get("active", False):
            continue
        article = article_meta_by_nm.get(nm_id, {})
        vendor_code = str(state.get("vendor_code") or article.get("vendorCode") or "").strip()
        brand = str(state.get("brand") or article.get("brandName") or "").strip()
        own_stock = int(round(_latest_manual_value(manual_series, _FIELD_OWN_STOCK, vendor_code, current_end)))
        warehouse_qty = int(warehouse_totals.get(nm_id, 0))
        records.append(
            ArticleRecord(
                nm_id=nm_id,
                vendor_code=vendor_code,
                source_cluster=str(state.get("cluster") or "").strip(),
                group_keys=tuple(str(value).strip() for value in (state.get("groups") or []) if str(value).strip()),
                brand=brand,
                name=vendor_code or str(article.get("subjectName") or ""),
                cost_per_unit=float(state.get("cost") or 0.0),
                available_to_order=warehouse_qty + own_stock,
            )
        )
    return records


async def _load_period_end_costs(
    spreadsheet_id: str,
    nm_ids: list[int],
    compare_end: date,
    current_end: date,
) -> tuple[dict[int, float], dict[int, float]]:
    service = NmCostHistoryService()
    compare_by_day, current_by_day = await asyncio.gather(
        service.get_costs_for_period(spreadsheet_id, nm_ids, compare_end, compare_end),
        service.get_costs_for_period(spreadsheet_id, nm_ids, current_end, current_end),
    )
    compare_cost_by_nm = {
        int(nm_id): float(cost)
        for (nm_id, day), cost in compare_by_day.items()
        if day == compare_end
    }
    current_cost_by_nm = {
        int(nm_id): float(cost)
        for (nm_id, day), cost in current_by_day.items()
        if day == current_end
    }
    return compare_cost_by_nm, current_cost_by_nm


def _extract_nm_id_from_formula(value: Any) -> int | None:
    text = str(value or "")
    match = re.search(r"/catalog/(\d+)/", text)
    if match:
        return int(match.group(1))
    match = re.search(r'";"(\d+)"', text)
    if match:
        return int(match.group(1))
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits) if digits else None


async def _read_existing_article_order(service, spreadsheet_id: str) -> list[int]:
    try:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range=f"'{TITLE}'!C{DATA_START_ROW}:C",
                valueRenderOption="FORMULA",
            ).execute
        )
    except Exception as exc:
        logger.warning(f"Cannot read existing ABC article order, using builder order: {exc}")
        return []

    order: list[int] = []
    seen: set[int] = set()
    for row in result.get("values", []):
        value = row[0] if row else ""
        nm_id = _extract_nm_id_from_formula(value)
        if not nm_id or nm_id in seen:
            continue
        seen.add(nm_id)
        order.append(nm_id)
    return order


def _order_articles(
    articles: list[ArticleRecord],
    sort_revenue_by_nm: dict[int, float],
) -> list[ArticleRecord]:
    """Sort articles by current-period total revenue from column BB.

    We always rebuild the full data block, so sorting here is the safest way to
    keep nightly refreshes and interactive rebuilds consistent without relying
    on in-sheet sort operations.
    """

    return sorted(
        articles,
        key=lambda article: (
            -float(sort_revenue_by_nm.get(article.nm_id, 0.0) or 0.0),
            article.vendor_code,
            article.nm_id,
        ),
    )


def _blank_row() -> list[Any]:
    return ["" for _ in range(155)]


def _set_triplet(row: list[Any], start_col_1based: int, compare_value: Any, current_value: Any) -> None:
    idx = start_col_1based - 1
    row[idx : idx + 3] = [compare_value, current_value, _CHANGE_SENTINEL]


def _abc_cell(row_number: int | str, col_1based: int) -> str:
    if isinstance(row_number, int):
        return _cell_a1(row_number, col_1based)
    return f"{_col_letter(col_1based)}{row_number}"


def _abc_cost_lookup_formula(row_number: int | str, date_cell: str) -> str:
    def _mp_index(col: str) -> str:
        return (
            f'INDEX(\'Мои товары\'!${col}:${col};'
            f'MATCH($B{row_number};\'Мои товары\'!$M:$M;0))'
        )

    cost_array = "{" + ";".join(_mp_index(col) for col in ("S", "U", "W", "Y", "AA", "AC", "AE", "AG", "AI", "AK", "AM", "AO", "AQ", "AS", "AU")) + "}"
    date_array = "{" + ";".join(_mp_index(col) for col in ("T", "V", "X", "Z", "AB", "AD", "AF", "AH", "AJ", "AL", "AN", "AP", "AR", "AT", "AV")) + "}"
    return (
        f'=IFERROR('
        f'INDEX(FILTER({cost_array};{cost_array}<>"";{date_array}<>"";{date_array}<={date_cell});1);'
        f'0)'
    )


def _abc_cost_sum_formula(row_number: int | str, *, current: bool) -> str:
    buyouts_cell = _abc_cell(row_number, 31 if current else 30)
    cost_cell = _abc_cell(row_number, 109 if current else 108)
    return f'=IFERROR(N({buyouts_cell})*N({cost_cell});0)'


def _abc_profit_formula(row_number: int | str, *, current: bool) -> str:
    revenue_cell = _abc_cell(row_number, 15 if current else 14)
    cost_cell = _abc_cell(row_number, 72 if current else 71)
    internal_ads_cell = _abc_cell(row_number, 75 if current else 74)
    external_ads_cell = _abc_cell(row_number, 78 if current else 77)
    return (
        f'=IFERROR('
        f'N({revenue_cell})-N({cost_cell})-N({internal_ads_cell})-N({external_ads_cell});'
        f'"-")'
    )


def _abc_cost_pct_formula(row_number: int | str, *, current: bool) -> str:
    cost_cell = _abc_cell(row_number, 109 if current else 108)
    price_cell = _abc_cell(row_number, 106 if current else 105)
    return f'=IFERROR({cost_cell}/{price_cell};"-")'


def _abc_margin_formula(row_number: int | str, *, current: bool) -> str:
    profit_cell = _abc_cell(row_number, 81 if current else 80)
    revenue_cell = _abc_cell(row_number, 15 if current else 14)
    return f'=IFERROR({profit_cell}/{revenue_cell};"-")'


def _abc_tax_formula(row_number: int | str, *, current: bool) -> str:
    buyouts_cell = _abc_cell(row_number, 31 if current else 30)
    price_after_cell = _abc_cell(row_number, 63 if current else 62)
    return (
        f'=IFERROR(ROUND(N({buyouts_cell})*N({price_after_cell})*N(\'Операции\'!$R$2);2);0)'
    )


def _abc_tax_per_unit_formula(row_number: int | str, *, current: bool) -> str:
    total_tax_cell = _abc_cell(row_number, 93 if current else 92)
    buyouts_cell = _abc_cell(row_number, 31 if current else 30)
    return (
        f'=IF(N({buyouts_cell})<=0;"-";IFERROR(N({total_tax_cell})/N({buyouts_cell});"-"))'
    )


def _abc_net_profit_total_formula(row_number: int | str, *, current: bool) -> str:
    revenue_cell = _abc_cell(row_number, 15 if current else 14)
    cost_cell = _abc_cell(row_number, 72 if current else 71)
    internal_ads_cell = _abc_cell(row_number, 75 if current else 74)
    external_ads_cell = _abc_cell(row_number, 78 if current else 77)
    storage_cell = _abc_cell(row_number, 84 if current else 83)
    acceptance_cell = _abc_cell(row_number, 87 if current else 86)
    acquiring_cell = _abc_cell(row_number, 90 if current else 89)
    tax_cell = _abc_cell(row_number, 93 if current else 92)
    commission_cell = _abc_cell(row_number, 66 if current else 65)
    logistics_cell = _abc_cell(row_number, 69 if current else 68)
    return (
        f'=ROUND('
        f'N({revenue_cell})'
        f'-N({internal_ads_cell})'
        f'-N({external_ads_cell})'
        f'-N({tax_cell})'
        f'-N({cost_cell})'
        f'-N({commission_cell})'
        f'-N({acquiring_cell})'
        f'-N({logistics_cell})'
        f'-N({storage_cell})'
        f'-N({acceptance_cell})'
        f';2)'
    )


def _abc_net_profit_per_unit_formula(row_number: int | str, *, current: bool) -> str:
    total_profit_cell = _abc_cell(row_number, 96 if current else 95)
    buyouts_cell = _abc_cell(row_number, 31 if current else 30)
    return (
        f'=IF(N({buyouts_cell})<=0;"-";IFERROR(N({total_profit_cell})/N({buyouts_cell});"-"))'
    )


def _abc_roi_formula(row_number: int | str, *, current: bool) -> str:
    profit_cell = _abc_cell(row_number, 96 if current else 95)
    cost_sum_cell = _abc_cell(row_number, 72 if current else 71)
    return (
        f'=IF(N({cost_sum_cell})<=0;'
        f'"-";'
        f'IFERROR(({profit_cell}/N({cost_sum_cell}))*100;"-"))'
    )


def _write_top_period_values(
    template_values: list[list[Any]],
    current_period: tuple[date, date],
    compare_period: tuple[date, date],
) -> list[list[Any]]:
    static_values = copy.deepcopy(template_values[:STATIC_ROW_COUNT])
    static_values[1][0] = _date_string(current_period[0])
    static_values[1][1] = _date_string(current_period[1])
    static_values[1][3] = _date_string(compare_period[0])
    static_values[1][4] = _date_string(compare_period[1])
    return static_values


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
        pixel_size = int(round(float(run["size"]) * 1.3333333333))
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "ROWS",
                        "startIndex": int(run["start"]) - 1,
                        "endIndex": min(int(run["end"]), active_row_count),
                    },
                    "properties": {"pixelSize": pixel_size},
                    "fields": "pixelSize",
                }
            }
        )

    for run in template.get("col_width_runs", []):
        if run.get("size") is None or int(run["start"]) > active_col_count:
            continue
        pixel_size = int(round(float(run["size"]) * 7.2))
        if int(run["start"]) == int(run["end"]) and int(run["start"]) in _COMPARE_VALUE_COLUMNS:
            pixel_size = int(round(pixel_size * 1.10))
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

    for start_col, end_col in _COLUMN_GROUP_RANGES:
        if start_col > active_col_count:
            continue
        visible_end = min(end_col, active_col_count)
        requests.append(
            {
                "addDimensionGroup": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": start_col - 1,
                        "endIndex": visible_end,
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
                        "endIndex": visible_end,
                    },
                    "properties": {"hiddenByUser": True},
                    "fields": "hiddenByUser",
                }
            }
        )

    return requests


def _build_style_requests(
    sheet_id: int,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
    include_header_rows: bool = True,
) -> list[dict[str, Any]]:
    styles = template.get("styles", {})
    requests: list[dict[str, Any]] = []

    # Exact formatting for header rows only.
    header_rows = {1, 2, 3, 4, 5}
    # All data rows in the prototype share the same visual structure, so we use
    # row 6 as a compact style prototype instead of replaying ~80k style runs.
    data_row_prototype = 6

    for run in template.get("style_runs", []):
        row = int(run["row"])
        start_col = int(run["start_col"])
        end_col = int(run["end_col"])
        if start_col > active_col_count:
            continue
        if not include_header_rows and row in header_rows:
            continue
        if row not in header_rows and row != data_row_prototype:
            continue

        style = styles.get(str(run["style_id"])) or {}
        if not style:
            continue
        style = copy.deepcopy(style)
        if style.get("verticalAlignment") == "CENTER":
            style["verticalAlignment"] = "MIDDLE"

        if row in header_rows:
            start_row_index = row - 1
            end_row_index = min(row, active_row_count)
        else:
            if active_row_count < DATA_START_ROW:
                continue
            start_row_index = DATA_START_ROW - 1
            end_row_index = active_row_count

        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row_index,
                        "endRowIndex": end_row_index,
                        "startColumnIndex": start_col - 1,
                        "endColumnIndex": min(end_col, active_col_count),
                    },
                    "cell": {"userEnteredFormat": style},
                    "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy,numberFormat)",
                }
            }
        )
    return requests


def _build_number_format_requests(sheet_id: int, *, active_row_count: int) -> list[dict[str, Any]]:
    """Apply per-column number formats across the ABC data area.

    Format policy (agreed with the product owner):
    - Unit counts stay as integers (# ##0): I, AD:AE, AK:AL, AN:AO, AQ:AR.
    - Percentage columns use PERCENT pattern (0.00%): H, AG:AH, AT:AU, AW:AX,
      BD:BE, CX:CY, DG:DH, DM:DN, DS:DT, DY:DZ, EE:EF, EK:EL, ET:EU, EW:EX.
    - Change-triplet % columns (third cell in every triplet) use the explicit
      sign pattern from ``_CHANGE_PERCENT_PATTERN``.
    - Every other data column becomes NUMBER with two decimals.
    """
    if active_row_count < DATA_START_ROW:
        return []

    integer_columns: list[int] = [
        9,   # I   Доступно к заказу шт
        30,  # AD  Продано шт (прошлый)
        31,  # AE  Продано шт (текущий)
        37,  # AK  Перешли в карточку (прошлый)
        38,  # AL  Перешли в карточку (текущий)
        40,  # AN  Корзины (прошлый)
        41,  # AO  Корзины (текущий)
        43,  # AQ  Заказы (прошлый)
        44,  # AR  Заказы (текущий)
    ]

    percent_ranges: list[tuple[int, int]] = [
        (8, 8),      # H     ROI %
        (33, 34),    # AG:AH Процент выкупа %
        (46, 47),    # AT:AU Процент выкупа %
        (49, 50),    # AW:AX Конверсия в продажу
        (56, 57),    # BD:BE СПП %
        (99, 100),   # CU:CV СПП (was 102:103)
        (108, 109),  # DD:DE % себестоимости (was 111:112)
        (114, 115),  # DJ:DK % комиссии от продаж (was 117:118)
        (120, 121),  # DP:DQ % логистики от продаж (was 123:124)
        (126, 127),  # DV:DW ДРР (was 129:130)
        (132, 133),  # EB:EC % хранения от продаж (was 135:136)
        (138, 139),  # EH:EI % эквайринга (was 141:142)
        (150, 151),  # ET:EU Маржинальность %
        (153, 154),  # EW:EX ROI %
    ]
    percent_columns: set[int] = set()
    for start_col, end_col in percent_ranges:
        percent_columns.update(range(start_col, end_col + 1))

    change_columns = set(_CHANGE_COLUMNS)
    integer_column_set = set(integer_columns)

    # Column 10 (J), 36 (AJ), 52 (AZ), 95 (CQ) hold rotated section headers
    # only. Leaving them untouched avoids clobbering a static header cell.
    skip_header_cols = {10, 36, 52, 95}

    requests: list[dict[str, Any]] = []

    def _repeat_cell(start_col: int, end_col: int, pattern: str, type_: str) -> dict[str, Any]:
        return {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": DATA_START_ROW - 1,
                    "endRowIndex": active_row_count,
                    "startColumnIndex": start_col - 1,
                    "endColumnIndex": end_col,
                },
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {"type": type_, "pattern": pattern}
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        }

    # Baseline: two-decimal NUMBER for every column in the data area that
    # is not an integer column, a percent column, a change column, or a
    # rotated-header column. Compress contiguous runs into single requests.
    last_col = 155
    number_columns = [
        col
        for col in range(3, last_col + 1)
        if col not in skip_header_cols
        and col not in integer_column_set
        and col not in percent_columns
        and col not in change_columns
    ]
    run_start: int | None = None
    prev: int | None = None
    for col in number_columns:
        if run_start is None:
            run_start = col
        elif prev is not None and col != prev + 1:
            requests.append(_repeat_cell(run_start, prev, _NUMBER_PATTERN, "NUMBER"))
            run_start = col
        prev = col
    if run_start is not None and prev is not None:
        requests.append(_repeat_cell(run_start, prev, _NUMBER_PATTERN, "NUMBER"))

    for col in integer_columns:
        requests.append(_repeat_cell(col, col, _INTEGER_PATTERN, "NUMBER"))

    for start_col, end_col in percent_ranges:
        requests.append(_repeat_cell(start_col, end_col, _PERCENT_PATTERN, "PERCENT"))

    for col in _CHANGE_COLUMNS:
        requests.append(_repeat_cell(col, col, _CHANGE_PERCENT_PATTERN, "NUMBER"))

    return requests


def _change_color_rule(
    sheet_id: int,
    col: int,
    active_row_count: int,
    *,
    condition_type: str,
    color: dict[str, float],
) -> dict[str, Any]:
    return {
        "addConditionalFormatRule": {
            "rule": {
                "ranges": [
                    {
                        "sheetId": sheet_id,
                        "startRowIndex": DATA_START_ROW - 1,
                        "endRowIndex": active_row_count,
                        "startColumnIndex": col - 1,
                        "endColumnIndex": col,
                    }
                ],
                "booleanRule": {
                    "condition": {
                        "type": condition_type,
                        "values": [{"userEnteredValue": "0"}],
                    },
                    "format": {"textFormat": {"foregroundColor": color}},
                },
            },
            "index": 0,
        }
    }


def _build_change_color_rule_requests(sheet_id: int, *, active_row_count: int) -> list[dict[str, Any]]:
    if active_row_count < DATA_START_ROW:
        return []

    requests: list[dict[str, Any]] = []
    for col in _POSITIVE_GOOD_CHANGE_COLUMNS:
        requests.append(
            _change_color_rule(
                sheet_id,
                col,
                active_row_count,
                condition_type="NUMBER_GREATER",
                color=_CHANGE_GOOD_COLOR,
            )
        )
        requests.append(
            _change_color_rule(
                sheet_id,
                col,
                active_row_count,
                condition_type="NUMBER_LESS",
                color=_CHANGE_BAD_COLOR,
            )
        )

    for col in _NEGATIVE_GOOD_CHANGE_COLUMNS:
        requests.append(
            _change_color_rule(
                sheet_id,
                col,
                active_row_count,
                condition_type="NUMBER_GREATER",
                color=_CHANGE_BAD_COLOR,
            )
        )
        requests.append(
            _change_color_rule(
                sheet_id,
                col,
                active_row_count,
                condition_type="NUMBER_LESS",
                color=_CHANGE_GOOD_COLOR,
            )
        )

    return requests


def _build_delete_conditional_format_requests(sheet_id: int, rule_count: int) -> list[dict[str, Any]]:
    return [
        {
            "deleteConditionalFormatRule": {
                "sheetId": sheet_id,
                "index": idx,
            }
        }
        for idx in range(rule_count - 1, -1, -1)
    ]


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


async def _get_sheet_row_count(service, spreadsheet_id: str, sheet_id: int) -> int:
    response = await _run_sync(
        service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,gridProperties(rowCount)))",
        ).execute
    )
    for sheet in response.get("sheets", []):
        properties = sheet.get("properties", {})
        if properties.get("sheetId") == sheet_id:
            return int((properties.get("gridProperties") or {}).get("rowCount") or 0)
    return 0


def _build_rotated_header_requests(sheet_id: int) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    for col in _ROTATED_HEADER_COLUMNS:
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "endRowIndex": 4,
                        "startColumnIndex": col - 1,
                        "endColumnIndex": col,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "textRotation": {"angle": 90},
                            "horizontalAlignment": "CENTER",
                            "verticalAlignment": "MIDDLE",
                            "wrapStrategy": "OVERFLOW_CELL",
                        }
                    },
                    "fields": "userEnteredFormat.textRotation,userEnteredFormat.horizontalAlignment,userEnteredFormat.verticalAlignment,userEnteredFormat.wrapStrategy",
                }
            }
        )
    return requests


def _build_new_row_format_inheritance_requests(
    sheet_id: int,
    *,
    previous_row_count: int,
    active_row_count: int,
    active_col_count: int,
) -> list[dict[str, Any]]:
    if active_row_count <= previous_row_count:
        return []

    source_row = max(DATA_START_ROW, min(previous_row_count, active_row_count - 1))
    if source_row < DATA_START_ROW:
        source_row = DATA_START_ROW
    destination_start = max(previous_row_count + 1, DATA_START_ROW + 1)
    if destination_start > active_row_count:
        return []

    return [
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
                    "startRowIndex": destination_start - 1,
                    "endRowIndex": active_row_count,
                    "startColumnIndex": 0,
                    "endColumnIndex": active_col_count,
                },
                "pasteType": "PASTE_FORMAT",
                "pasteOrientation": "NORMAL",
            }
        }
    ]


def _build_static_header_values(
    template: dict[str, Any],
    current_period: tuple[date, date],
    compare_period: tuple[date, date],
) -> list[list[Any]]:
    return _write_top_period_values(template.get("values", []), current_period, compare_period)


def _build_article_rows(
    articles: list[ArticleRecord],
    current_metrics_by_nm: dict[int, PeriodMetrics],
    compare_metrics_by_nm: dict[int, PeriodMetrics],
    abc_profit_by_nm: dict[int, str],
    abc_sales_by_nm: dict[int, str],
    abc_orders_by_nm: dict[int, str],
    sparkline_series_by_nm: dict[int, list[int]] | None = None,
    current_finance_by_nm: dict[int, FinancePeriodMetrics] | None = None,
    compare_finance_by_nm: dict[int, FinancePeriodMetrics] | None = None,
    tax_rate: float = 0.0,
    current_buyouts_from_sales: dict[int, int] | None = None,
    compare_buyouts_from_sales: dict[int, int] | None = None,
    current_tax_allocation: dict[int, float] | None = None,
    compare_tax_allocation: dict[int, float] | None = None,
    current_cost_by_nm: dict[int, float] | None = None,
    compare_cost_by_nm: dict[int, float] | None = None,
) -> list[list[Any]]:
    rows: list[list[Any]] = []
    sparkline_series_by_nm = sparkline_series_by_nm or {}
    current_finance_by_nm = current_finance_by_nm or {}
    compare_finance_by_nm = compare_finance_by_nm or {}
    current_buyouts_from_sales = current_buyouts_from_sales or {}
    compare_buyouts_from_sales = compare_buyouts_from_sales or {}
    current_tax_allocation = current_tax_allocation or {}
    compare_tax_allocation = compare_tax_allocation or {}
    current_cost_by_nm = current_cost_by_nm or {}
    compare_cost_by_nm = compare_cost_by_nm or {}

    for article in articles:
        row_number = "__ROW__"
        current = current_metrics_by_nm.get(article.nm_id, _init_metrics(1))
        compare = compare_metrics_by_nm.get(article.nm_id, _init_metrics(1))

        current_cv = _cv(current.daily_orders or [])
        compare_cv = _cv(compare.daily_orders or [])
        current_avg_orders = _average_per_day(current.daily_orders or [])
        compare_avg_orders = _average_per_day(compare.daily_orders or [])
        current_sigma = _sigma(current.daily_orders or [])
        compare_sigma = _sigma(compare.daily_orders or [])

        current_spp = _weighted_spp_discount(current)
        compare_spp = _weighted_spp_discount(compare)
        current_price_after = _average_price_after_spp(current)
        compare_price_after = _average_price_after_spp(compare)
        current_price_before = _average_price_before_spp(current)
        compare_price_before = _average_price_before_spp(compare)
        current_revenue_before = _revenue_before_spp(current)
        compare_revenue_before = _revenue_before_spp(compare)

        current_cost_sum = _cost_sum(current, article.cost_per_unit)
        compare_cost_sum = _cost_sum(compare, article.cost_per_unit)
        current_profit = _simplified_profit(current, article.cost_per_unit)
        compare_profit = _simplified_profit(compare, article.cost_per_unit)
        current_profitability = _profitability(current, article.cost_per_unit)
        compare_profitability = _profitability(compare, article.cost_per_unit)
        current_roi = _roi(current, article.cost_per_unit)
        compare_roi = _roi(compare, article.cost_per_unit)

        current_buyout_pct = _weighted_buyout_pct(current)
        compare_buyout_pct = _weighted_buyout_pct(compare)
        current_conversion = _safe_div(float(current.buyouts), float(current.opens))
        compare_conversion = _safe_div(float(compare.buyouts), float(compare.opens))

        current_cost_pct = (
            _safe_div(article.cost_per_unit, float(current_price_after))
            if isinstance(current_price_after, (int, float))
            else "-"
        )
        compare_cost_pct = (
            _safe_div(article.cost_per_unit, float(compare_price_after))
            if isinstance(compare_price_after, (int, float))
            else "-"
        )

        current_ad_unit = _safe_div(float(current.ad_spend_internal), float(current.buyouts))
        compare_ad_unit = _safe_div(float(compare.ad_spend_internal), float(compare.buyouts))
        current_drr = _safe_div(float(current.ad_spend_internal), float(current.buyout_sum))
        compare_drr = _safe_div(float(compare.ad_spend_internal), float(compare.buyout_sum))

        # EB:ED — хранение в "на единицу" секции (рубль на проданную штуку).
        # EE:EG — % хранения от продаж (buyout_sum).
        current_storage_per_unit = _safe_div(float(current.storage_wb), float(current.buyouts))
        compare_storage_per_unit = _safe_div(float(compare.storage_wb), float(compare.buyouts))
        current_storage_pct = _safe_div(float(current.storage_wb), float(current.buyout_sum))
        compare_storage_pct = _safe_div(float(compare.storage_wb), float(compare.buyout_sum))

        # Finance metrics from WB realization report
        cur_fin = current_finance_by_nm.get(article.nm_id, FinancePeriodMetrics())
        cmp_fin = compare_finance_by_nm.get(article.nm_id, FinancePeriodMetrics())

        cur_commission_abs = abs(float(cur_fin.commission_rub or 0.0))
        cmp_commission_abs = abs(float(cmp_fin.commission_rub or 0.0))
        cur_fin_commission = round(cur_commission_abs, 2) if cur_commission_abs else "-"
        cmp_fin_commission = round(cmp_commission_abs, 2) if cmp_commission_abs else "-"
        cur_fin_logistics = round(cur_fin.logistics_rub, 2) if cur_fin.logistics_rub else "-"
        cmp_fin_logistics = round(cmp_fin.logistics_rub, 2) if cmp_fin.logistics_rub else "-"
        cur_fin_acceptance = round(float(cur_fin.acceptance_rub or 0.0), 2)
        cmp_fin_acceptance = round(float(cmp_fin.acceptance_rub or 0.0), 2)
        cur_fin_acquiring = round(cur_fin.acquiring_rub, 2) if cur_fin.acquiring_rub else "-"
        cmp_fin_acquiring = round(cmp_fin.acquiring_rub, 2) if cmp_fin.acquiring_rub else "-"

        # Per-unit finance metrics
        cur_buyouts_fin = cur_fin.buyouts_qty if cur_fin.buyouts_qty else 0
        cmp_buyouts_fin = cmp_fin.buyouts_qty if cmp_fin.buyouts_qty else 0
        cur_revenue_fin = cur_fin.buyout_sum_after_spp if cur_fin.buyout_sum_after_spp else 0

        # Tax: from allocation (proportional to buyout_sum_after_spp) or rate fallback
        if current_tax_allocation:
            cur_tax_rub = round(current_tax_allocation[article.nm_id], 2) if article.nm_id in current_tax_allocation else "-"
        else:
            cur_tax_rub = round(cur_fin.for_pay_rub * tax_rate, 2) if cur_fin.for_pay_rub and tax_rate else "-"
        if compare_tax_allocation:
            cmp_tax_rub = round(compare_tax_allocation[article.nm_id], 2) if article.nm_id in compare_tax_allocation else "-"
        else:
            cmp_tax_rub = round(cmp_fin.for_pay_rub * tax_rate, 2) if cmp_fin.for_pay_rub and tax_rate else "-"
        cur_tax_per_unit = _safe_div(cur_tax_rub, cur_buyouts_fin) if isinstance(cur_tax_rub, (int, float)) else "-"
        cmp_tax_per_unit = _safe_div(cmp_tax_rub, cmp_buyouts_fin) if isinstance(cmp_tax_rub, (int, float)) else "-"

        # Net profit = forPay - cost - internal ads - external ads - tax
        def _net_profit(fin: FinancePeriodMetrics, metrics: PeriodMetrics, tax_rub: Any) -> Any:
            if not fin.for_pay_rub:
                return "-"
            tax_amount = tax_rub if isinstance(tax_rub, (int, float)) else 0.0
            return round(
                fin.for_pay_rub
                - _cost_sum(metrics, article.cost_per_unit)
                - float(metrics.ad_spend_internal or 0.0)
                - float(metrics.ad_spend_external or 0.0)
                - tax_amount,
                2,
            )

        cur_net_profit = _net_profit(cur_fin, current, cur_tax_rub)
        cmp_net_profit = _net_profit(cmp_fin, compare, cmp_tax_rub)
        cur_net_profit_per_unit = _safe_div(cur_net_profit, cur_buyouts_fin) if isinstance(cur_net_profit, (int, float)) else "-"
        cmp_net_profit_per_unit = _safe_div(cmp_net_profit, cmp_buyouts_fin) if isinstance(cmp_net_profit, (int, float)) else "-"

        cur_commission_per_unit = _safe_div(cur_commission_abs, cur_buyouts_fin) if cur_commission_abs else "-"
        cmp_commission_per_unit = _safe_div(cmp_commission_abs, cmp_buyouts_fin) if cmp_commission_abs else "-"
        cur_commission_pct = _safe_div(cur_commission_abs, cur_revenue_fin) if cur_commission_abs else "-"
        cmp_commission_pct = _safe_div(cmp_commission_abs, cmp_fin.buyout_sum_after_spp) if cmp_commission_abs else "-"
        cur_logistics_per_unit = _safe_div(cur_fin.logistics_rub, cur_buyouts_fin) if cur_fin.logistics_rub else "-"
        cmp_logistics_per_unit = _safe_div(cmp_fin.logistics_rub, cmp_buyouts_fin) if cmp_fin.logistics_rub else "-"
        cur_logistics_pct = _safe_div(cur_fin.logistics_rub, cur_revenue_fin) if cur_fin.logistics_rub else "-"
        cmp_logistics_pct = _safe_div(cmp_fin.logistics_rub, cmp_fin.buyout_sum_after_spp) if cmp_fin.logistics_rub else "-"
        cur_acquiring_per_unit = _safe_div(cur_fin.acquiring_rub, cur_buyouts_fin) if cur_fin.acquiring_rub else "-"
        cmp_acquiring_per_unit = _safe_div(cmp_fin.acquiring_rub, cmp_buyouts_fin) if cmp_fin.acquiring_rub else "-"
        cur_acquiring_pct = _safe_div(cur_fin.acquiring_rub, cur_revenue_fin) if cur_fin.acquiring_rub else "-"
        cmp_acquiring_pct = _safe_div(cmp_fin.acquiring_rub, cmp_fin.buyout_sum_after_spp) if cmp_fin.acquiring_rub else "-"

        cur_ext_mkt_share = round(float(current.ad_spend_external or 0.0), 2)
        cmp_ext_mkt_share = round(float(compare.ad_spend_external or 0.0), 2)
        cur_cost_on_period_end = float(current_cost_by_nm.get(article.nm_id, article.cost_per_unit or 0.0) or 0.0)
        cmp_cost_on_period_end = float(compare_cost_by_nm.get(article.nm_id, article.cost_per_unit or 0.0) or 0.0)

        abc_profit = abc_profit_by_nm.get(article.nm_id, _ABC_ZERO)
        abc_sales = abc_sales_by_nm.get(article.nm_id, _ABC_ZERO)
        abc_orders = abc_orders_by_nm.get(article.nm_id, _ABC_ZERO)
        xyz = _xyz_class(current_cv)
        # F-column cluster: three ABC letters (profit + sales + orders) plus
        # one XYZ letter by demand stability. Shape: "AAB-Y", "CBC-X", etc.
        cluster = f"{abc_profit}{abc_sales}{abc_orders}-{xyz}"

        row = _blank_row()
        row[0] = _photo_formula(article.nm_id)
        row[1] = article.vendor_code
        row[2] = _product_link_formula(article.nm_id)
        row[3] = article.brand
        row[4] = article.name
        row[5] = cluster
        # Column G is intentionally kept empty now.
        row[6] = ""
        row[7] = f'=IFERROR(EX{row_number}/100;"")'
        row[8] = article.available_to_order

        _set_triplet(
            row,
            11,
            _abc_profit_formula(row_number, current=False),
            _abc_profit_formula(row_number, current=True),
        )
        _set_triplet(row, 14, float(compare.buyout_sum), float(current.buyout_sum))
        _set_triplet(row, 17, float(compare.order_sum_after_spp), float(current.order_sum_after_spp))
        _set_triplet(row, 20, compare_avg_orders, current_avg_orders)
        _set_triplet(row, 23, compare_sigma, current_sigma)
        _set_triplet(row, 26, compare_cv, current_cv)
        # AC gets the 30-day sparkline if available; the shorter current-period
        # series is used as a fallback for missing data.
        sparkline_values = sparkline_series_by_nm.get(article.nm_id) or (current.daily_orders or [])
        row[28] = _sparkline_formula(sparkline_values)
        _set_triplet(row, 30, float(compare.buyouts), float(current.buyouts))
        _set_triplet(row, 33, compare_buyout_pct, current_buyout_pct)

        _set_triplet(row, 37, float(compare.opens), float(current.opens))
        _set_triplet(row, 40, float(compare.carts), float(current.carts))
        _set_triplet(row, 43, float(compare.orders), float(current.orders))
        _set_triplet(row, 46, compare_buyout_pct, current_buyout_pct)
        _set_triplet(row, 49, compare_conversion, current_conversion)

        _set_triplet(row, 53, compare_revenue_before, current_revenue_before)
        _set_triplet(row, 56, compare_spp, current_spp)
        _set_triplet(row, 59, compare_price_before, current_price_before)
        _set_triplet(row, 62, compare_price_after, current_price_after)
        _set_triplet(row, 65, cmp_fin_commission, cur_fin_commission)
        _set_triplet(row, 68, cmp_fin_logistics, cur_fin_logistics)
        _set_triplet(
            row,
            71,
            _abc_cost_sum_formula(row_number, current=False),
            _abc_cost_sum_formula(row_number, current=True),
        )
        _set_triplet(row, 74, float(compare.ad_spend_internal), float(current.ad_spend_internal))
        _set_triplet(row, 77, cmp_ext_mkt_share, cur_ext_mkt_share)
        row[78] = (
            f'=IF(AND(N(BY{row_number})=0;N(BZ{row_number})=0);0;'
            f'IF(OR(NOT(ISNUMBER(BY{row_number}));NOT(ISNUMBER(BZ{row_number}));BY{row_number}=0);"-";'
            f'(BZ{row_number}/BY{row_number}-1)*100))'
        )
        _set_triplet(
            row,
            80,
            _abc_profit_formula(row_number, current=False),
            _abc_profit_formula(row_number, current=True),
        )
        _set_triplet(row, 83, float(compare.storage_wb), float(current.storage_wb))
        _set_triplet(row, 86, cmp_fin_acceptance, cur_fin_acceptance)
        _set_triplet(row, 89, cmp_fin_acquiring, cur_fin_acquiring)
        _set_triplet(
            row,
            92,
            _abc_tax_formula(row_number, current=False),
            _abc_tax_formula(row_number, current=True),
        )
        _set_triplet(
            row,
            95,
            _abc_net_profit_total_formula(row_number, current=False),
            _abc_net_profit_total_formula(row_number, current=True),
        )

        _set_triplet(row, 99, compare_price_before, current_price_before)
        _set_triplet(row, 102, compare_spp, current_spp)
        _set_triplet(row, 105, compare_price_after, current_price_after)
        _set_triplet(row, 108, cmp_cost_on_period_end, cur_cost_on_period_end)
        _set_triplet(
            row,
            111,
            _abc_cost_pct_formula(row_number, current=False),
            _abc_cost_pct_formula(row_number, current=True),
        )
        _set_triplet(row, 114, cmp_commission_per_unit, cur_commission_per_unit)
        _set_triplet(row, 117, cmp_commission_pct, cur_commission_pct)
        _set_triplet(row, 120, cmp_logistics_per_unit, cur_logistics_per_unit)
        _set_triplet(row, 123, cmp_logistics_pct, cur_logistics_pct)
        _set_triplet(row, 126, compare_ad_unit, current_ad_unit)
        _set_triplet(row, 129, compare_drr, current_drr)
        _set_triplet(row, 132, compare_storage_per_unit, current_storage_per_unit)
        _set_triplet(row, 135, compare_storage_pct, current_storage_pct)
        _set_triplet(row, 138, cmp_acquiring_per_unit, cur_acquiring_per_unit)
        _set_triplet(row, 141, cmp_acquiring_pct, cur_acquiring_pct)
        _set_triplet(
            row,
            144,
            _abc_tax_per_unit_formula(row_number, current=False),
            _abc_tax_per_unit_formula(row_number, current=True),
        )
        _set_triplet(
            row,
            147,
            _abc_net_profit_per_unit_formula(row_number, current=False),
            _abc_net_profit_per_unit_formula(row_number, current=True),
        )
        _set_triplet(
            row,
            150,
            _abc_margin_formula(row_number, current=False),
            _abc_margin_formula(row_number, current=True),
        )
        _set_triplet(
            row,
            153,
            _abc_roi_formula(row_number, current=False),
            _abc_roi_formula(row_number, current=True),
        )

        rows.append(row)

    for row_number, row in enumerate(rows, start=DATA_START_ROW):
        for idx, value in enumerate(row):
            if isinstance(value, str) and "__ROW__" in value:
                value = value.replace("__ROW__", str(row_number))
                row[idx] = value
            if value != _CHANGE_SENTINEL:
                continue
            current_ref = _cell_a1(row_number, idx)
            compare_ref = _cell_a1(row_number, idx - 1)
            row[idx] = (
                f'=ЕСЛИ(ИЛИ(НЕ(ЕЧИСЛО({compare_ref}));НЕ(ЕЧИСЛО({current_ref}));{compare_ref}=0);'
                f'"-";({current_ref}/{compare_ref}-1)*100)'
            )
    return rows


async def _write_sheet_values(
    service,
    spreadsheet_id: str,
    template: dict[str, Any],
    current_period: tuple[date, date],
    compare_period: tuple[date, date],
    rows: list[list[Any]],
    *,
    write_static_header: bool,
    refresh_scope: str,
    existing_article_count: int,
) -> None:
    """Write all ABC data in a single batchUpdate call.

    Since we always re-sort by profitability, we always rewrite the full
    data area. This is simpler and produces exactly one API call.
    """

    last_col = _col_letter(155)
    data: list[dict[str, Any]] = []

    if write_static_header:
        data.append({
            "range": f"'{TITLE}'!A1:{last_col}{STATIC_ROW_COUNT}",
            "values": _build_static_header_values(template, current_period, compare_period),
        })
    else:
        # Always update period cells so the user sees what was actually used
        data.append({
            "range": f"'{TITLE}'!A2:B2",
            "values": [[_date_string(current_period[0]), _date_string(current_period[1])]],
        })
        data.append({
            "range": f"'{TITLE}'!D2:E2",
            "values": [[_date_string(compare_period[0]), _date_string(compare_period[1])]],
        })

    if rows:
        start_row = DATA_START_ROW
        end_row = DATA_START_ROW + len(rows) - 1
        data.append({
            "range": f"'{TITLE}'!A{start_row}:{last_col}{end_row}",
            "values": rows,
        })

    if data:
        await _run_sync(
            service.spreadsheets().values().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"valueInputOption": "USER_ENTERED", "data": data},
            ).execute
        )
    if rows:
        start_row = DATA_START_ROW
        end_row = DATA_START_ROW + len(rows) - 1
        # Column H is a compact "current ROI" shortcut shown near the left
        # side of the sheet. Update it in a dedicated call after the main
        # matrix write so the final formula is deterministic on existing
        # spreadsheets after right-side metric shifts.
        await _run_sync(
            service.spreadsheets().values().update(
                spreadsheetId=spreadsheet_id,
                range=f"'{TITLE}'!H{start_row}:H{end_row}",
                valueInputOption="USER_ENTERED",
                body={"values": [[row[7]] for row in rows]},
            ).execute
        )
    logger.info(f"ABC values written: {len(rows)} rows, {len(data)} ranges")


async def _prepare_sheet_for_refresh(
    service,
    spreadsheet_id: str,
    template: dict[str, Any],
    *,
    active_row_count: int,
    active_col_count: int,
) -> tuple[int, bool]:
    existing_sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    if existing_sheet_id is None:
        sheet_id = await _add_sheet(
            service,
            spreadsheet_id,
            TITLE,
            template,
            active_row_count=active_row_count,
            active_col_count=active_col_count,
        )
        return sheet_id, True

    await _ensure_grid_size(
        service,
        spreadsheet_id,
        existing_sheet_id,
        row_count=active_row_count,
        col_count=active_col_count,
    )
    logger.info(f"ABC: reused existing sheet (sheetId={existing_sheet_id})")
    return existing_sheet_id, False


def _refresh_safe_dimension_requests(requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        request
        for request in requests
        if "mergeCells" not in request and "addDimensionGroup" not in request
    ]


async def main(template_json: str, spreadsheet_id: str, refresh_scope: str = "all") -> None:
    if not spreadsheet_id:
        raise SystemExit("MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")
    if refresh_scope not in {"all", "current", "compare"}:
        refresh_scope = "all"

    template = _load_template(template_json)
    service = get_sheets_service()

    # ── SINGLE batchGet: read all needed sheet data in one API call ────────
    existing_sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    read_ranges = [
        "'Мои товары'!A4:P",
    ]
    if existing_sheet_id is not None:
        read_ranges.extend([
            f"'{TITLE}'!A2:E2",
        ])
    read_ranges.append("'Операции'!R2")
    read_ranges.append("'Операции'!B2:I5000")

    batch_read = await _run_sync(
        service.spreadsheets().values().batchGet(
            spreadsheetId=spreadsheet_id,
            ranges=read_ranges,
            valueRenderOption="FORMATTED_VALUE",
        ).execute
    )
    range_data = {r["range"].split("!")[1] if "!" in r.get("range", "") else r.get("range", ""): r.get("values", []) for r in batch_read.get("valueRanges", [])}

    # Parse periods from the batch read
    yesterday = msk_yesterday()
    default_current_end = yesterday
    default_current_start = yesterday - timedelta(days=6)
    default_compare_end = default_current_start - timedelta(days=1)
    default_compare_start = default_compare_end - timedelta(days=6)

    if existing_sheet_id is not None:
        period_values = []
        for key, vals in range_data.items():
            if "A2" in key and TITLE.replace("'", "") in key.replace("'", ""):
                period_values = vals[0] if vals else []
                break
            if key.startswith("A2"):
                period_values = vals[0] if vals else []
                break
        # Try to find by checking all ranges
        if not period_values:
            for r in batch_read.get("valueRanges", []):
                if TITLE in r.get("range", "") and "A2" in r.get("range", ""):
                    period_values = (r.get("values") or [[]])[0]
                    break

        raw_current_start = period_values[0] if len(period_values) > 0 else ""
        raw_current_end = period_values[1] if len(period_values) > 1 else ""
        raw_compare_start = period_values[3] if len(period_values) > 3 else ""
        raw_compare_end = period_values[4] if len(period_values) > 4 else ""

        current_period = (
            _parse_sheet_date(raw_current_start) or default_current_start,
            _parse_sheet_date(raw_current_end) or default_current_end,
        )
        compare_period = (
            _parse_sheet_date(raw_compare_start) or default_compare_start,
            _parse_sheet_date(raw_compare_end) or default_compare_end,
        )
    else:
        current_period = (default_current_start, default_current_end)
        compare_period = (default_compare_start, default_compare_end)

    # Clamp to yesterday
    current_period = (current_period[0], min(current_period[1], yesterday))
    compare_period = (compare_period[0], min(compare_period[1], yesterday))
    if current_period[0] > current_period[1]:
        current_period = (current_period[1] - timedelta(days=6), current_period[1])
    if compare_period[0] > compare_period[1]:
        compare_period = (compare_period[1] - timedelta(days=6), compare_period[1])
    latest_funnel_date = await _get_latest_funnel_date(spreadsheet_id)
    if latest_funnel_date is not None:
        current_period = (current_period[0], min(current_period[1], latest_funnel_date))
        compare_period = (compare_period[0], min(compare_period[1], latest_funnel_date))
        if current_period[0] > current_period[1]:
            current_period = (current_period[0], current_period[0])
        if compare_period[0] > compare_period[1]:
            compare_period = (compare_period[0], compare_period[0])
    logger.info(
        f"ABC periods: current={current_period[0]}..{current_period[1]} "
        f"compare={compare_period[0]}..{compare_period[1]}"
    )

    current_end = current_period[1]
    sort_date = latest_funnel_date or current_end
    # 30-day window for the AC sparkline, clamped not to go before the
    # comparison period start so we do not pull extra data we would not
    # already have in memory for small test spreadsheets.
    sparkline_window_end = current_end
    sparkline_window_start = min(
        compare_period[0],
        sparkline_window_end - timedelta(days=_SPARKLINE_WINDOW_DAYS - 1),
    )
    articles = await _load_article_records(service, spreadsheet_id, sort_date)
    article_nm_ids = [article.nm_id for article in articles if article.nm_id > 0]
    compare_cost_by_nm, current_cost_by_nm = await _load_period_end_costs(
        spreadsheet_id,
        article_nm_ids,
        compare_period[1],
        current_period[1],
    )
    # ── Parallel DB fetches ───────────────────────────────────────────────────
    (
        funnel_rows,
        ads_by_period,
        storage_by_period,
        finance_by_period,
        buyouts_from_sales_rows,
    ) = await asyncio.gather(
        FunnelDbService().get_rows(spreadsheet_id, sparkline_window_start, current_period[1]),
        AdCampaignsDbService().get_spend_by_nm_for_periods(
            spreadsheet_id, compare_period[0], compare_period[1], current_period[0], current_period[1],
        ),
        PaidStorageDbService().get_storage_by_nm_for_periods(
            spreadsheet_id, compare_period[0], compare_period[1], current_period[0], current_period[1],
        ),
        FinanceDbService().get_metrics_by_nm_for_periods(
            spreadsheet_id, compare_period[0], compare_period[1], current_period[0], current_period[1],
        ),
        _load_buyouts_from_sales_report_for_window(spreadsheet_id, compare_period[0], current_period[1]),
    )
    # Load tax rate from batch-read Operations data and external spend from
    # the dedicated 'Внешняя реклама и самовыкупы' sheet.
    ops_tax_raw = []
    ops_rows_raw = []
    for r in batch_read.get("valueRanges", []):
        rng = r.get("range", "")
        if "Операции" in rng and "R2" in rng:
            ops_tax_raw = (r.get("values") or [[]])[0]
        elif "Операции" in rng and "B2" in rng:
            ops_rows_raw = r.get("values") or []

    external_sheet_rows = await _load_external_ads_rows_from_db(spreadsheet_id)

    # Parse tax rate
    tax_value = ops_tax_raw[0] if ops_tax_raw else 0
    if isinstance(tax_value, str):
        tax_value = tax_value.replace("%", "").replace(",", ".").replace(" ", "").strip()
        try:
            tax_value = float(tax_value)
        except ValueError:
            tax_value = 0.0
    tax_rate = float(tax_value)
    if tax_rate > 1:
        tax_rate = tax_rate / 100.0

    current_metrics_by_nm, compare_metrics_by_nm, sparkline_series_by_nm = _aggregate_funnel_windows(
        funnel_rows,
        current_period=current_period,
        compare_period=compare_period,
        sparkline_period=(sparkline_window_start, sparkline_window_end),
    )
    current_ads_by_nm, compare_ads_by_nm = ads_by_period
    current_storage_by_nm, compare_storage_by_nm = storage_by_period
    current_finance_raw_by_nm, compare_finance_raw_by_nm = finance_by_period
    current_finance_by_nm = {
        nm_id: _finance_metrics_from_dict(values)
        for nm_id, values in current_finance_raw_by_nm.items()
    }
    compare_finance_by_nm = {
        nm_id: _finance_metrics_from_dict(values)
        for nm_id, values in compare_finance_raw_by_nm.items()
    }
    group_article_count: dict[str, int] = defaultdict(int)
    for article in articles:
        for raw_group in article.group_keys:
            group_key = " ".join(str(raw_group or "").strip().lower().split())
            if group_key:
                group_article_count[group_key] += 1

    for article in articles:
        current_metrics = current_metrics_by_nm.setdefault(article.nm_id, _init_metrics(max(1, (current_period[1] - current_period[0]).days + 1)))
        compare_metrics = compare_metrics_by_nm.setdefault(article.nm_id, _init_metrics(max(1, (compare_period[1] - compare_period[0]).days + 1)))
        current_metrics.ad_spend_internal = round(float(current_ads_by_nm.get(article.nm_id, 0.0)), 2)
        compare_metrics.ad_spend_internal = round(float(compare_ads_by_nm.get(article.nm_id, 0.0)), 2)
        current_metrics.ad_spend_external = _sum_external_sheet_period(
            external_sheet_rows, article, group_article_count, current_period[0], current_period[1]
        )
        compare_metrics.ad_spend_external = _sum_external_sheet_period(
            external_sheet_rows, article, group_article_count, compare_period[0], compare_period[1]
        )
        current_metrics.storage_wb = round(float(current_storage_by_nm.get(article.nm_id, 0.0)), 2)
        compare_metrics.storage_wb = round(float(compare_storage_by_nm.get(article.nm_id, 0.0)), 2)

    metric_profit = {
        article.nm_id: _simplified_profit(current_metrics_by_nm[article.nm_id], article.cost_per_unit)
        for article in articles
    }
    metric_sales = {
        article.nm_id: float(current_metrics_by_nm[article.nm_id].buyout_sum or 0.0)
        for article in articles
    }
    metric_orders = {
        article.nm_id: float(current_metrics_by_nm[article.nm_id].orders or 0.0)
        for article in articles
    }
    abc_profit_by_nm = _classify_abc(metric_profit, negative_label=_ABC_LOSS)
    abc_sales_by_nm = _classify_abc(metric_sales)
    abc_orders_by_nm = _classify_abc(metric_orders)
    sort_revenue_by_nm = {
        article.nm_id: _sort_number(
            _revenue_before_spp(current_metrics_by_nm.get(article.nm_id, _init_metrics(1)))
        )
        for article in articles
    }
    ordered_articles = _order_articles(articles, sort_revenue_by_nm)

    current_buyouts_from_sales, compare_buyouts_from_sales = _aggregate_buyouts_by_periods(
        buyouts_from_sales_rows,
        current_period=current_period,
        compare_period=compare_period,
    )

    # Tax allocation from 'Операции' proportional to buyout_sum_after_spp
    current_tax_allocation = _allocate_tax_from_operations(
        ops_rows_raw, current_finance_by_nm, current_period[0], current_period[1],
    )
    compare_tax_allocation = _allocate_tax_from_operations(
        ops_rows_raw, compare_finance_by_nm, compare_period[0], compare_period[1],
    )

    rows = _build_article_rows(
        ordered_articles,
        current_metrics_by_nm,
        compare_metrics_by_nm,
        abc_profit_by_nm,
        abc_sales_by_nm,
        abc_orders_by_nm,
        sparkline_series_by_nm=sparkline_series_by_nm,
        current_finance_by_nm=current_finance_by_nm,
        compare_finance_by_nm=compare_finance_by_nm,
        tax_rate=tax_rate,
        current_buyouts_from_sales=current_buyouts_from_sales,
        compare_buyouts_from_sales=compare_buyouts_from_sales,
        current_tax_allocation=current_tax_allocation,
        compare_tax_allocation=compare_tax_allocation,
        current_cost_by_nm=current_cost_by_nm,
        compare_cost_by_nm=compare_cost_by_nm,
    )
    active_row_count = max(STATIC_ROW_COUNT + 1, STATIC_ROW_COUNT + len(rows))
    active_col_count = 155

    logger.info(
        f"ABC build plan: articles={len(articles)}, rows={len(rows)}, "
        f"funnel_rows={len(funnel_rows)}, ad_articles={len(current_ads_by_nm)}/{len(compare_ads_by_nm)}, "
        f"storage_articles={len(current_storage_by_nm)}/{len(compare_storage_by_nm)}, "
        f"finance_articles={len(current_finance_by_nm)}/{len(compare_finance_by_nm)}, "
        f"active_rows={active_row_count}, active_cols={active_col_count}, refresh_scope={refresh_scope}, "
        f"sort_date={sort_date}"
    )

    # We already know the sheet_id from the initial check
    if existing_sheet_id is not None:
        sheet_id = existing_sheet_id
        is_new_sheet = False
        previous_row_count = await _get_sheet_row_count(service, spreadsheet_id, sheet_id)
        # Ensure grid is exactly active_col_count (removes extra columns like EW:EY)
        await _ensure_grid_size(service, spreadsheet_id, sheet_id, row_count=active_row_count, col_count=active_col_count)
    else:
        sheet_id = await _add_sheet(
            service, spreadsheet_id, TITLE, template,
            active_row_count=active_row_count, active_col_count=active_col_count,
        )
        is_new_sheet = True
        previous_row_count = 0
    if is_new_sheet:
        await _apply_requests(
            service,
            spreadsheet_id,
            _build_dimension_requests(
                sheet_id,
                template,
                active_row_count=active_row_count,
                active_col_count=active_col_count,
            ),
            "ABC dimensions",
        )
    await _write_sheet_values(
        service,
        spreadsheet_id,
        template,
        current_period,
        compare_period,
        rows,
        write_static_header=is_new_sheet,
        refresh_scope="all" if is_new_sheet else refresh_scope,
        existing_article_count=0,
    )
    if is_new_sheet:
        await _apply_requests(
            service,
            spreadsheet_id,
            _build_style_requests(
                sheet_id,
                template,
                active_row_count=active_row_count,
                active_col_count=active_col_count,
            ),
            "ABC styles",
        )
        await _apply_requests(
            service,
            spreadsheet_id,
            _build_rotated_header_requests(sheet_id),
            "ABC rotated headers",
        )
        # Number formats and conditional format rules only need to be set once
        # when the sheet is created. On refresh they persist automatically.
        conditional_format_count = await _get_conditional_format_count(service, spreadsheet_id, sheet_id)
        all_format_requests = (
            _build_number_format_requests(sheet_id, active_row_count=active_row_count)
            + _build_delete_conditional_format_requests(sheet_id, conditional_format_count)
            + _build_change_color_rule_requests(sheet_id, active_row_count=active_row_count)
        )
        await _apply_requests(service, spreadsheet_id, all_format_requests, "ABC formats+colors")

        # Date validation: all period date cells must be >= 'Дата'!B2
        date_validation_requests: list[dict[str, Any]] = []
        for start_col, end_col in ((0, 2), (3, 5)):  # A2:B2 and D2:E2
            date_validation_requests.append({
                "setDataValidation": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 1,
                        "endRowIndex": 2,
                        "startColumnIndex": start_col,
                        "endColumnIndex": end_col,
                    },
                    "rule": {
                        "condition": {
                            "type": "DATE_ON_OR_AFTER",
                            "values": [{"userEnteredValue": "='Дата'!B2"}],
                        },
                        "strict": True,
                        "inputMessage": "Дата не может быть раньше даты начала аналитики",
                    },
                }
            })
        await _apply_requests(service, spreadsheet_id, date_validation_requests, "ABC date validation")
    else:
        new_row_format_requests = _build_new_row_format_inheritance_requests(
            sheet_id,
            previous_row_count=previous_row_count,
            active_row_count=active_row_count,
            active_col_count=active_col_count,
        )
        if new_row_format_requests:
            await _apply_requests(
                service,
                spreadsheet_id,
                new_row_format_requests,
                "ABC new row format inheritance",
            )

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    if is_new_sheet:
        await apply_prototype_tab_layout(service, spreadsheet_id)
    else:
        logger.info("ABC static layout preserved on refresh")
    logger.success(f"'{TITLE}' ready: {url}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build 'ABC Анализ' in an existing spreadsheet")
    parser.add_argument("--template-json", default=DEFAULT_TEMPLATE_JSON)
    parser.add_argument("--spreadsheet-id", default=settings.master_template_spreadsheet_id or "")
    parser.add_argument("--refresh-scope", choices=["all", "current", "compare"], default="all")
    args = parser.parse_args()
    asyncio.run(main(args.template_json, args.spreadsheet_id, args.refresh_scope))
