from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from sqlalchemy import select

from config import settings
from database.models import SupplierOrderRaw
from database.session import get_session
from services.sheets.auth import get_sheets_service
from utils.date_utils import msk_yesterday


DEFAULT_TEMPLATE_JSON = str(Path(__file__).resolve().parents[1] / "templates" / "heatmap_template.json.gz")
TITLE = "Тепловая карта"
REQUEST_CHUNK = 300
HOURS = list(range(1, 24)) + [0]
WEEKDAYS = [
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
]
PERIOD_OPTIONS = ["Неделя"] + [f"{weeks} недели" for weeks in range(2, 5)] + [
    f"{weeks} недель" for weeks in range(5, 13)
]
FILTER_DEFAULTS = ["Все товары", "Все бренды", "Все категории", "Все склейки"]


async def _read_analytics_start_date(service, spreadsheet_id: str) -> date | None:
    """Read 'Дата'!B2 — the day analytics started for this spreadsheet.

    Returns ``None`` when the sheet is missing or the cell is unparseable —
    callers should treat that as 'no constraint' and accept the full
    PERIOD_OPTIONS list.
    """
    try:
        result = await _run_sync(
            service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range="'Дата'!B2",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
    except Exception:
        return None
    rows = result.get("values", []) or []
    if not rows or not rows[0]:
        return None
    raw = rows[0][0]
    # Google Sheets returns dates as serial numbers when UNFORMATTED_VALUE.
    if isinstance(raw, (int, float)):
        try:
            return date(1899, 12, 30) + timedelta(days=int(raw))
        except (OverflowError, ValueError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _available_periods(analytics_start: date | None, last_complete_day: date | None = None) -> list[str]:
    """Return the prefix of PERIOD_OPTIONS that fits inside [analytics_start, last_complete_day].

    Rule (per user spec):
      A period of N weeks is available iff (last_complete_day - N*7 + 1) >= analytics_start.
      I.e. the period's first day must be on or after the analytics start.

    Always returns at least one option (the first PERIOD_OPTIONS entry =
    'Неделя'), even when analytics_start is in the future or unparseable —
    a 1-week window is the minimum the heatmap supports.
    """
    if analytics_start is None:
        return list(PERIOD_OPTIONS)
    last_complete_day = last_complete_day or msk_yesterday()
    available: list[str] = []
    for option in PERIOD_OPTIONS:
        weeks = _weeks_from_label(option)
        first_day = last_complete_day - timedelta(days=weeks * 7 - 1)
        if first_day >= analytics_start:
            available.append(option)
        else:
            # PERIOD_OPTIONS is monotonically increasing in weeks, so once
            # one option falls outside, all longer ones do too.
            break
    if not available:
        available = [PERIOD_OPTIONS[0]]
    return available


@dataclass
class OrderPoint:
    dt: datetime
    nm_id: int
    brand: str
    subject: str
    vendor: str
    cluster: str
    price: float


async def _run_sync(func):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, func)


async def _get_sheet_id_by_name(service, spreadsheet_id: str, title: str) -> int | None:
    meta = await _run_sync(
        service.spreadsheets()
        .get(spreadsheetId=spreadsheet_id, fields="sheets(properties(sheetId,title))")
        .execute
    )
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        if props.get("title") == title:
            return int(props["sheetId"])
    return None


async def _apply_requests(service, spreadsheet_id: str, requests: list[dict[str, Any]], label: str) -> None:
    for start in range(0, len(requests), REQUEST_CHUNK):
        batch = requests[start : start + REQUEST_CHUNK]
        if not batch:
            continue
        await _run_sync(
            service.spreadsheets()
            .batchUpdate(spreadsheetId=spreadsheet_id, body={"requests": batch})
            .execute
        )
    logger.info(f"{label}: {len(requests)} request(s)")


async def _load_orders(spreadsheet_id: str, date_from: date, date_to: date) -> list[OrderPoint]:
    async with get_session() as session:
        result = await session.execute(
            select(SupplierOrderRaw)
            .where(
                SupplierOrderRaw.spreadsheet_id == spreadsheet_id,
                SupplierOrderRaw.report_date >= date_from,
                SupplierOrderRaw.report_date <= date_to,
                SupplierOrderRaw.is_cancel.is_(False),
            )
            .order_by(SupplierOrderRaw.order_datetime.asc())
        )
        rows = list(result.scalars().all())
    return [
        OrderPoint(
            dt=row.order_datetime,
            nm_id=row.nm_id,
            brand=row.brand or "",
            subject=row.subject or row.category or "",
            vendor=row.supplier_article or "",
            cluster="",
            price=float(row.finished_price or row.price_with_disc or row.total_price or 0),
        )
        for row in rows
    ]

async def _load_filter_catalog(service, spreadsheet_id: str) -> tuple[dict[str, list[str]], dict[str, str]]:
    result = await _run_sync(
        service.spreadsheets()
        .values()
        .batchGet(
            spreadsheetId=spreadsheet_id,
            ranges=[
                "'Мои товары'!C4:C3000",
                "'Мои товары'!D4:D3000",
                "'Мои товары'!G4:G3000",
                "'Мои товары'!M4:M3000",
                "'Мои товары'!P4:P3000",
            ],
            valueRenderOption="FORMATTED_VALUE",
        )
        .execute
    )
    ranges = result.get("valueRanges", [])
    brands_col = (ranges[0].get("values") or []) if len(ranges) > 0 else []
    categories_col = (ranges[1].get("values") or []) if len(ranges) > 1 else []
    clusters_col = (ranges[2].get("values") or []) if len(ranges) > 2 else []
    vendors_col = (ranges[3].get("values") or []) if len(ranges) > 3 else []
    active_col = (ranges[4].get("values") or []) if len(ranges) > 4 else []
    row_count = max(len(brands_col), len(categories_col), len(clusters_col), len(vendors_col), len(active_col))
    brands: set[str] = set()
    categories: set[str] = set()
    clusters: set[str] = set()
    vendors: set[str] = set()
    vendor_to_cluster: dict[str, str] = {}
    for idx in range(row_count):
        brand = str(brands_col[idx][0]).strip() if idx < len(brands_col) and brands_col[idx] and brands_col[idx][0] else ""
        category = str(categories_col[idx][0]).strip() if idx < len(categories_col) and categories_col[idx] and categories_col[idx][0] else ""
        cluster = str(clusters_col[idx][0]).strip() if idx < len(clusters_col) and clusters_col[idx] and clusters_col[idx][0] else ""
        vendor = str(vendors_col[idx][0]).strip() if idx < len(vendors_col) and vendors_col[idx] and vendors_col[idx][0] else ""
        active_raw = active_col[idx][0] if idx < len(active_col) and active_col[idx] else True
        active_text = str(active_raw).strip().lower()
        is_active = active_text not in {"false", "0", "нет", "no"} if not isinstance(active_raw, bool) else active_raw
        if not is_active:
            continue
        if brand:
            brands.add(brand)
        if category:
            categories.add(category)
        if cluster:
            clusters.add(cluster)
        if vendor:
            vendors.add(vendor)
            vendor_to_cluster[vendor] = cluster
    return (
        {
            "brands": sorted(brands),
            "categories": sorted(categories),
            "clusters": sorted(clusters),
            "vendors": sorted(vendors),
        },
        vendor_to_cluster,
    )


def _parse_filter_catalog_from_ranges(ranges: list[dict[str, Any]]) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Parse filter catalog from pre-fetched batchGet value ranges (same logic as _load_filter_catalog)."""
    brands_col = (ranges[0].get("values") or []) if len(ranges) > 0 else []
    categories_col = (ranges[1].get("values") or []) if len(ranges) > 1 else []
    clusters_col = (ranges[2].get("values") or []) if len(ranges) > 2 else []
    vendors_col = (ranges[3].get("values") or []) if len(ranges) > 3 else []
    active_col = (ranges[4].get("values") or []) if len(ranges) > 4 else []
    row_count = max(len(brands_col), len(categories_col), len(clusters_col), len(vendors_col), len(active_col))
    brands: set[str] = set()
    categories: set[str] = set()
    clusters: set[str] = set()
    vendors: set[str] = set()
    vendor_to_cluster: dict[str, str] = {}
    for idx in range(row_count):
        brand = str(brands_col[idx][0]).strip() if idx < len(brands_col) and brands_col[idx] and brands_col[idx][0] else ""
        category = str(categories_col[idx][0]).strip() if idx < len(categories_col) and categories_col[idx] and categories_col[idx][0] else ""
        cluster = str(clusters_col[idx][0]).strip() if idx < len(clusters_col) and clusters_col[idx] and clusters_col[idx][0] else ""
        vendor = str(vendors_col[idx][0]).strip() if idx < len(vendors_col) and vendors_col[idx] and vendors_col[idx][0] else ""
        active_raw = active_col[idx][0] if idx < len(active_col) and active_col[idx] else True
        active_text = str(active_raw).strip().lower()
        is_active = active_text not in {"false", "0", "нет", "no"} if not isinstance(active_raw, bool) else active_raw
        if not is_active:
            continue
        if brand:
            brands.add(brand)
        if category:
            categories.add(category)
        if cluster:
            clusters.add(cluster)
        if vendor:
            vendors.add(vendor)
            vendor_to_cluster[vendor] = cluster
    return (
        {
            "brands": sorted(brands),
            "categories": sorted(categories),
            "clusters": sorted(clusters),
            "vendors": sorted(vendors),
        },
        vendor_to_cluster,
    )


async def _read_existing_controls(service, spreadsheet_id: str) -> tuple[str, str, list[bool], list[str]] | None:
    try:
        result = await _run_sync(
            service.spreadsheets()
            .values()
            .batchGet(
                spreadsheetId=spreadsheet_id,
                ranges=[f"'{TITLE}'!B3:C3", f"'{TITLE}'!A4:C7"],
                valueRenderOption="UNFORMATTED_VALUE",
            )
            .execute
        )
    except Exception:
        logger.exception("Could not read existing heatmap controls")
        return None

    ranges = result.get("valueRanges", [])
    selector_row = (ranges[0].get("values") or [[]])[0] if ranges else []
    filters = (ranges[1].get("values") or []) if len(ranges) > 1 else []
    period_label = str(selector_row[0]).strip() if len(selector_row) > 0 and selector_row[0] else "2 недели"
    mode_label = str(selector_row[1]).strip() if len(selector_row) > 1 and selector_row[1] else "Заказы"
    checks: list[bool] = []
    filter_values: list[str] = []
    for idx in range(4):
        row = filters[idx] if idx < len(filters) else []
        checks.append(bool(row[0]) if row else False)
        filter_values.append(str(row[1]).strip() if len(row) > 1 and row[1] else "")
    while len(filter_values) < 4:
        filter_values.append("")
    return period_label, mode_label, checks, filter_values


def _weeks_from_label(label: str) -> int:
    if label.strip().lower() == "неделя":
        return 1
    for token in label.split():
        if token.isdigit():
            return max(1, min(12, int(token)))
    return 2


def _filter_points(points: list[OrderPoint], checks: list[bool], filter_values: list[str]) -> list[OrderPoint]:
    if not checks:
        return points
    filtered = points
    # WB API returns supplier_article values with trailing whitespace/tabs
    # for some SKUs ("ЖилетРозМ ", "набор_...\t\t"). The dropdown on the
    # heatmap sheet shows the trimmed form, so we strip both sides before
    # comparing — otherwise the filter silently matches nothing.
    def _eq(a: str, b: str) -> bool:
        return (a or "").strip() == (b or "").strip()

    predicates = [
        lambda point, value: _eq(point.vendor, value),
        lambda point, value: _eq(point.brand, value),
        lambda point, value: _eq(point.subject, value),
        lambda point, value: _eq(point.cluster, value),
    ]
    for idx, default_value in enumerate(FILTER_DEFAULTS):
        if idx >= len(checks) or not checks[idx]:
            continue
        filter_value = (filter_values[idx] if idx < len(filter_values) else "").strip()
        if not filter_value or filter_value == default_value:
            continue
        filtered = [point for point in filtered if predicates[idx](point, filter_value)]
    return filtered


def _normalize_filter_values(filter_values: list[str]) -> list[str]:
    normalized: list[str] = []
    for idx, default_value in enumerate(FILTER_DEFAULTS):
        raw_value = (filter_values[idx] if idx < len(filter_values) else "").strip()
        normalized.append(raw_value or default_value)
    return normalized


def _build_matrix(points: list[OrderPoint]) -> list[list[int]]:
    matrix = [[0 for _ in HOURS] for _ in WEEKDAYS]
    for point in points:
        local_dt = point.dt.astimezone(timezone(timedelta(hours=3))) if point.dt.tzinfo else point.dt
        if local_dt.hour not in HOURS:
            continue
        matrix[local_dt.weekday()][HOURS.index(local_dt.hour)] += 1
    return matrix


async def _write_values(
    service,
    spreadsheet_id: str,
    *,
    matrix: list[list[int]],
) -> None:
    """Push the heatmap matrix into the sheet.

    Everything else on the sheet (B1:C1 title, B2:C2 labels, F2:AC2 hour
    headers, A4:B7 filter rows including the client's selections, column
    widths, alignment, conditional formatting) lives in the master
    template and is owned by the user. The constructor never touches it.
    """
    heatmap_values = [[WEEKDAYS[idx], *matrix[idx]] for idx in range(7)]
    data: list[dict[str, Any]] = [
        {"range": f"'{TITLE}'!E3:AC9", "values": heatmap_values},
    ]
    await _run_sync(
        service.spreadsheets()
        .values()
        .batchUpdate(spreadsheetId=spreadsheet_id, body={"valueInputOption": "USER_ENTERED", "data": data})
        .execute
    )


async def main(
    template_json: str = DEFAULT_TEMPLATE_JSON,
    spreadsheet_id: str = "",
    *,
    period_label: str | None = None,
    mode_label: str | None = None,
    filter_checks: list[bool] | None = None,
    filter_values: list[str] | None = None,
) -> None:
    if not spreadsheet_id:
        spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        raise SystemExit("spreadsheet_id is required")
    if not Path(template_json).exists():
        raise SystemExit(f"Template file does not exist: {template_json}")

    service = get_sheets_service()

    # Single GET: find sheet + read controls + read filter catalog in parallel
    sheet_id = await _get_sheet_id_by_name(service, spreadsheet_id, TITLE)
    is_refresh = sheet_id is not None

    # Read controls and catalog in ONE batchGet call
    if is_refresh:
        combined_result = await _run_sync(
            service.spreadsheets()
            .values()
            .batchGet(
                spreadsheetId=spreadsheet_id,
                ranges=[
                    f"'{TITLE}'!B3:C3",
                    f"'{TITLE}'!A4:C7",
                    "'Мои товары'!C4:C3000",
                    "'Мои товары'!D4:D3000",
                    "'Мои товары'!G4:G3000",
                    "'Мои товары'!M4:M3000",
                    "'Мои товары'!P4:P3000",
                ],
                valueRenderOption="UNFORMATTED_VALUE",
            )
            .execute
        )
        ranges = combined_result.get("valueRanges", [])
        # Parse controls (ranges 0-1)
        selector_row = (ranges[0].get("values") or [[]])[0] if len(ranges) > 0 else []
        filters_raw = (ranges[1].get("values") or []) if len(ranges) > 1 else []
        existing_period = str(selector_row[0]).strip() if len(selector_row) > 0 and selector_row[0] else "2 недели"
        existing_checks: list[bool] = []
        existing_values: list[str] = []
        for idx in range(4):
            row = filters_raw[idx] if idx < len(filters_raw) else []
            existing_checks.append(bool(row[0]) if row else False)
            existing_values.append(str(row[1]).strip() if len(row) > 1 and row[1] else "")
        # Parse filter catalog (ranges 2-6)
        filter_options, vendor_to_cluster = _parse_filter_catalog_from_ranges(ranges[2:7])
        period_label = period_label or existing_period
        filter_checks = filter_checks or existing_checks
        filter_values = filter_values or existing_values
    else:
        filter_options, vendor_to_cluster = await _load_filter_catalog(service, spreadsheet_id)

    period_label = period_label or "2 недели"
    mode_label = "Заказы"
    filter_checks = filter_checks or [False, False, False, False]
    filter_values = _normalize_filter_values(filter_values or FILTER_DEFAULTS.copy())

    # Compute the dropdown options that fit inside [analytics_start, last complete day].
    # ``date_to`` here mirrors the period window's upper bound (yesterday). If
    # the user previously selected a period that has now become unavailable
    # (e.g. they picked '12 недель' but only 10 weeks of analytics history
    # are available), we fall back to the longest available option.
    analytics_start = await _read_analytics_start_date(service, spreadsheet_id)
    last_complete_day = msk_yesterday()
    available_periods = _available_periods(analytics_start, last_complete_day=last_complete_day)
    if period_label not in available_periods:
        period_label = available_periods[-1]

    weeks = _weeks_from_label(period_label)
    date_to = last_complete_day
    date_from = date_to - timedelta(days=weeks * 7 - 1)

    points = await _load_orders(spreadsheet_id, date_from, date_to)
    for point in points:
        point.cluster = vendor_to_cluster.get(point.vendor, "")
    filtered_points = _filter_points(points, filter_checks, filter_values)
    matrix = _build_matrix(filtered_points)

    if not is_refresh:
        # The 'Тепловая карта' tab must come from the master template.
        # If a client somehow lost it (manual deletion), the recovery path
        # is to copy the tab back from the template — not to rebuild it
        # here. Refusing to no-op silently surfaces the problem so support
        # can re-share the template instead of producing a half-formed
        # constructor-rendered sheet.
        raise RuntimeError(
            f"'{TITLE}' tab is missing for spreadsheet {spreadsheet_id}. "
            "Copy the tab from the master template and try again — there "
            "is no constructor for this sheet."
        )

    # On refresh, refresh ONLY the period dropdown so newly-available
    # week options (added as analytics history grows) become selectable.
    # Everything else (column widths, fonts, alignment, filter dropdowns,
    # backgrounds, conditional formatting, hour headers, day-of-week
    # labels) lives in the master template and must not be touched.
    await _apply_requests(
        service, spreadsheet_id,
        [
            {
                "setDataValidation": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 2,
                        "endRowIndex": 3,
                        "startColumnIndex": 1,
                        "endColumnIndex": 2,
                    },
                    "rule": {
                        "condition": {
                            "type": "ONE_OF_LIST",
                            "values": [{"userEnteredValue": v} for v in available_periods],
                        },
                        "showCustomUi": True,
                        "strict": True,
                    },
                }
            }
        ],
        "Period dropdown refresh",
    )

    # Push the matrix only — never rewrite labels, headers or filter rows.
    await _write_values(
        service,
        spreadsheet_id,
        matrix=matrix,
    )

    logger.success(
        f"'{TITLE}' ready: orders={len(filtered_points)}/{len(points)}, "
        f"period={date_from}..{date_to}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build 'Тепловая карта' from WB raw order events")
    parser.add_argument("--template-json", default=DEFAULT_TEMPLATE_JSON)
    parser.add_argument("--spreadsheet-id", default=settings.master_template_spreadsheet_id or "")
    args = parser.parse_args()
    asyncio.run(main(args.template_json, args.spreadsheet_id))
