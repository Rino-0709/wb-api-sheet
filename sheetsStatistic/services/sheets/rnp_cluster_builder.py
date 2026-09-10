"""RNP по склейке — выделенный конструктор листа."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from database.models import ManualInputValue
from database.session import get_session
from services.sheets.my_products_costs import build_my_products_cost_lookup
from services.storage.finance_db import FinanceDbService
from services.storage.nm_cost_history_db import NmCostHistoryService
from services.storage.rnp_cluster_metrics import ClusterDayMetrics, RnpClusterMetricsService
from services.storage.rnp_sku_metrics import _load_operations_tax_rate


def _rgb(r: int, g: int, b: int) -> dict[str, float]:
    return {"red": r / 255.0, "green": g / 255.0, "blue": b / 255.0}


async def create_rnp_cluster_sheet(

    self,

    sid: str,

    sheet_id: int,

    date_from: date,

    date_to: date,

    *,

    fast_values_only: bool = False,
    skip_formatting: bool = False,

) -> None:

    """

    Group RNP sheet.


    The user chooses a group from `Артикулы`, and the sheet aggregates

    metrics over up to 30 active articles inside that group.

    """

    MAX_MEMBERS = 30

    DATA_START_ROW = 6

    DATE_START = 5

    CLUSTER_EMPTY_PROMPT = (
        "на листе «Мои товары» — сформируйте ваши склейки. "
        "После выберите склейку в ячейке выше чтобы получить её анализ"
    )

    def _col(n: int) -> str:

        s = ""

        while n:

            n, r = divmod(n - 1, 26)

            s = chr(65 + r) + s

        return s


    def _member_label_formula(index: int) -> str:

        return (

            f'=IF($A$1="";"";'

            f'IFERROR(INDEX(\'_Технический\'!$B$4:$B$33;{index});""))'

        )


    def _member_vendor_expr(index: int) -> str:

        return f'IFERROR(INDEX(\'_Технический\'!$B$4:$B$33;{index});"")'


    def _member_nmid_expr(index: int) -> str:

        return f'IFERROR(INDEX(\'_Технический\'!$C$4:$C$33;{index});"")'


    def _member_cost_expr(index: int) -> str:

        return f'N(IFERROR(INDEX(\'_Технический\'!$D$4:$D$33;{index});0))'


    def _safe_div(num: str, den: str, scale: str = "") -> str:

        return f'IF(AND(ISNUMBER({num});ISNUMBER({den});{den}>0);{num}/{den}{scale};"-")'

    def _safe_ad_drr(spend: str, den: str) -> str:

        return f'IF(ISNUMBER({spend});IF({spend}=0;0;IF(AND(ISNUMBER({den});{den}>0);{spend}/{den}*100;"-"));"-")'


    def _external_self_buyout_qty(vendor_expr: str, col: str) -> str:
        blogger_order_date_expr = _sheet_date_value_expr("'Внешняя реклама и самовыкупы'!$A$5:$A$1000")
        target_date_expr = _sheet_date_value_expr(f"{col}$4")

        return (

            f'IF({vendor_expr}="";"-";'

            f'IFERROR(SUMIFS(\'Внешняя реклама и самовыкупы\'!$M:$M;'

            f'\'Внешняя реклама и самовыкупы\'!$K:$K;{col}$4;'

            f'\'Внешняя реклама и самовыкупы\'!$L:$L;{vendor_expr});0)+'
            f'IFERROR(SUMPRODUCT('
            f'(\'Внешняя реклама и самовыкупы\'!$A$5:$A$1000<>"")*'
            f'({blogger_order_date_expr}={target_date_expr})*'
            f'(\'Внешняя реклама и самовыкупы\'!$E$5:$E$1000=TRUE)*'
            f'ISNUMBER(SEARCH({vendor_expr};\'Внешняя реклама и самовыкупы\'!$H$5:$H$1000))'
            f');0))'

        )

    def _sheet_date_value_expr(ref: str) -> str:
        return (
            f'IFERROR({ref}+0;'
            f'IFERROR(DATE(VALUE(RIGHT({ref};4));VALUE(MID({ref};4;2));VALUE(LEFT({ref};2)));0))'
        )

    def _external_marketing_per_day(vendor_expr: str, col: str) -> str:
        """External-marketing spend on day {col}$4 for one
        vendor/cluster, taken from the 'Внешняя реклама и самовыкупы'
        sheet. Each row's price (G) is spread evenly across [B..C]
        and rows where H contains the vendor are kept.
        Returns 0 (number) when the vendor cell is empty so callers
        can sum it across cluster members."""
        start_ref = "'Внешняя реклама и самовыкупы'!$B$5:$B$1000"
        end_ref = "'Внешняя реклама и самовыкупы'!$C$5:$C$1000"
        start_date_expr = _sheet_date_value_expr(start_ref)
        end_date_expr = _sheet_date_value_expr(end_ref)
        target_date_expr = _sheet_date_value_expr(f"{col}$4")
        return (
            f'IF({vendor_expr}="";0;'
            f'IFERROR(SUMPRODUCT('
            f'({start_ref}<>"")*'
            f'({end_ref}<>"")*'
            f'({start_date_expr}<={target_date_expr})*'
            f'({end_date_expr}>={target_date_expr})*'
            f'ISNUMBER(SEARCH({vendor_expr};\'Внешняя реклама и самовыкупы\'!$H$5:$H$1000))*'
            f'IFERROR(\'Внешняя реклама и самовыкупы\'!$G$5:$G$1000/'
            f'({end_date_expr}-{start_date_expr}+1);0)'
            f');0))'
        )


    def _funnel_group_sum(src_col: str, col: str) -> str:

        return '""'


    def _funnel_member_sum(src_col: str, col: str, index: int) -> str:

        return '""'


    def _funnel_group_weighted_avg(value_expr: str, weight_col: str, col: str, value_positive: bool = False) -> str:

        return '""'


    def _ad_group_sum(src_col: str, col: str) -> str:

        return '""'


    def _ad_member_sum(src_col: str, col: str, index: int) -> str:

        return '""'


    def _ad_group_avg(src_col: str, col: str) -> str:

        return '""'


    def _ad_member_avg(src_col: str, col: str, index: int) -> str:

        return '""'


    def _warehouse_sum(warehouse_name: str, col: str) -> str:

        return '""'


    def _warehouse_sum_member(warehouse_name: str, col: str, index: int) -> str:

        return '""'


    entries: list[dict[str, Any]] = []

    detail_ranges: dict[str, tuple[int, int]] = {}


    def add_row(key: str, label: str, row_type: str = "metric", member_index: int | None = None) -> None:

        entries.append({"key": key, "label": label, "type": row_type, "member_index": member_index})


    def add_detail_block(key: str, label: str) -> None:

        add_row(key, label)

        start_row = DATA_START_ROW + len(entries)

        for idx in range(1, MAX_MEMBERS + 1):

            add_row(f"{key}__detail_{idx}", "", member_index=idx)

        end_row = DATA_START_ROW + len(entries) - 1

        detail_ranges[key] = (start_row, end_row)


    add_row("orders_qty", "Заказов сумма (шт)")

    add_detail_block("artificial_qty", "Искусственные заказы (шт)")

    add_detail_block("organic_qty", "Органические заказы (шт)")

    add_row("orders_rub", "Заказов сумма (руб)")

    add_detail_block("artificial_rub", "Искусственные заказы (руб)")

    add_detail_block("organic_rub", "Органические заказы (руб)")

    add_row("plan_section", "Плановые показатели ↓", row_type="section")

    add_detail_block("plan_qty", "Заказов сумма (шт) План")

    add_detail_block("plan_rub", "Заказов сумма (руб) План")

    add_row("blank_before_carts", "", row_type="blank")

    add_detail_block("carts_qty", "Корзины (шт)")

    add_row("blank_after_carts", "", row_type="blank")

    add_row("conv_cart", "Конверсия в корзину (Общая)")

    add_row("conv_order", "Конверсия в заказ (Общая)")

    add_row("blank_before_price", "", row_type="blank")

    add_row("avg_price_before", "Средняя цена до СПП")

    add_row("spp_pct", "% СПП")

    add_row("avg_price_after", "Средяняя цена после СПП")

    add_row("blank_before_rating", "", row_type="blank")

    add_row("avg_rating", "Средний рейтинг склейки")

    add_row("blank_before_drr", "", row_type="blank")

    add_row("drr_orders", "ДРР от Заказов")

    add_detail_block("drr_organic", "ДРР от Органики (%)")

    add_detail_block("drr_orders_detail", "ДРР от Органики+Искуств (%)")

    add_detail_block("drr_buyouts", "ДРР от Выкупов")

    add_row("blank_before_ads", "", row_type="blank")

    add_detail_block("ad_spend", "Расходы на рекламу")

    add_detail_block("ad_bid", "Рекламная ставка")

    add_detail_block("ad_views", "Показы из рекламы")

    add_detail_block("ad_clicks", "Клики из рекламы")

    add_detail_block("ad_ctr", "CTR из рекламы")

    add_detail_block("ad_cpc", "СРС из рекламы")

    add_detail_block("ad_baskets", "Корзины из рекламы")

    add_detail_block("ad_orders", "Заказы из рекламы")

    add_row("blank_before_cpo_1", "", row_type="blank")

    add_row("blank_before_cpo_2", "", row_type="blank")

    add_detail_block("cpo", "CPO")

    add_detail_block("cps", "CPS")

    add_row("blank_before_buyouts_1", "", row_type="blank")

    add_row("blank_before_buyouts_2", "", row_type="blank")

    add_row("buyout_pct", "Процент выкупа (%)")

    add_detail_block("buyouts_qty", "Выкупов шт")

    add_detail_block("buyouts_rub", "Выкупов руб")

    add_row("fbs_stock", "Остатки FBS")

    add_row("wb_stock", "Остаток на складах WB (шт)")

    warehouse_names = [

        "Электросталь", "Казань", "Котовск", "Краснодар", "Новосемейкино",

        "Новосибирск", "СПБ Шушары", "Коледино", "Подольск", "Воронеж",

    ] + ["-"] * 11

    for idx, warehouse_name in enumerate(warehouse_names, start=1):

        add_row(f"warehouse_{idx}", warehouse_name)

    add_row("days_to_oos", "Дней до OOS")

    add_row("moving_total", "Еще катается (шт)")

    add_row("moving_to_customer", "В пути к покупателю")

    add_row("moving_from_customer", "В пути от покупателя")

    add_row("capitalization", "Капитализация остаков")

    add_row("frozen_money", "Денег заморожено в товаре")

    add_row("blank_before_frozen_cost", "", row_type="blank")

    add_row("frozen_cost", "Заморожено в себестоимости")

    add_detail_block("frozen_cost_stock", "Деньги в товаре на складах")

    add_detail_block("frozen_cost_transit", "Деньги в товаре катаются")

    add_row("blank_before_frozen_revenue", "", row_type="blank")

    add_row("frozen_revenue", "Заморожено в выручке")

    add_detail_block("frozen_revenue_stock", "Деньги в товаре на складах")

    add_detail_block("frozen_revenue_transit", "Деньги в товаре катаются")

    add_row("blank_before_frozen_profit", "", row_type="blank")

    add_row("frozen_profit", "Заморожено в прибыли")

    add_detail_block("frozen_profit_stock", "Деньги в товаре на складах")

    add_detail_block("frozen_profit_transit", "Деньги в товаре катаются")

    add_row("blank_before_external_marketing", "", row_type="blank")

    add_row("external_marketing", "Затраты на внешний маркетинг")

    add_row("blank_1", "", row_type="blank")

    add_row("total_marketing", "Расходы на весь маркетинг")

    add_row("blank_2", "", row_type="blank")

    add_row("marketing_pct", "Процент заложенный на маркетинг")

    add_row("should_spend", "Должны потратить на маркетинг")

    add_row("marketing_diff", "Разница (если -, то вышли из финмодели по маркетингу)")

    add_row("cost_sum", "Себестоимость товара в сумме")

    add_row("commission_avg", "Комиссия WB (руб)")

    add_row("commission_pct", "Эквайринг (руб)")

    add_row("commission_rub", "Комиссия WB + эквайринг (руб)")

    add_row("logistics_to", "Логистика до клиента")

    add_row("logistics_back", "Обратная логистика")

    add_row("logistics_total", "Итоговая логистика")

    add_detail_block("roi_day", "ROI за день")

    add_row("avg_profit_per_sale", "Средняя по склейке ЧП с 1 продажи")

    add_row("profit_day", "ЧП за день по склейке")

    start_row = DATA_START_ROW + len(entries)

    for idx in range(1, MAX_MEMBERS + 1):

        add_row(f"profit_day__detail_{idx}", "", member_index=idx)

    end_row = DATA_START_ROW + len(entries) - 1

    detail_ranges["profit_day"] = (start_row, end_row)

    # Keep the sheet tall enough for the reference row-group layout.
    CLUSTER_TARGET_ROW_COUNT = 1007
    while DATA_START_ROW + len(entries) - 1 < CLUSTER_TARGET_ROW_COUNT:

        add_row(f"padding_{len(entries)}", "", row_type="blank")


    total_rows = DATA_START_ROW + len(entries) - 1

    n_days = (date_to - date_from).days + 1

    last_col = _col(DATE_START + n_days - 1)

    last_col_idx = DATE_START + n_days - 1


    row_by_key: dict[str, int] = {

        entry["key"]: DATA_START_ROW + idx

        for idx, entry in enumerate(entries)

    }

    initial_fetch_ranges = [
        "'РНП по склейке'!A1",
        "'Мои товары'!B4:P",
        "'РНП по склейке'!E5:ZZ5",
        "'Мои товары'!A4:AZ",
    ]

    initial_ranges = await self._run_sync(
        self._svc.spreadsheets().values().batchGet(
            spreadsheetId=sid,
            ranges=initial_fetch_ranges,
            valueRenderOption="UNFORMATTED_VALUE",
        ).execute
    )
    value_ranges = initial_ranges.get("valueRanges", [])
    selection_values = ((value_ranges[0] or {}).get("values", []) if len(value_ranges) > 0 else [])
    articles_rows = ((value_ranges[1] or {}).get("values", []) if len(value_ranges) > 1 else [])
    existing_dow_values = (
        ((value_ranges[2] or {}).get("values", []) or [[]])[0]
        if len(value_ranges) > 2
        else []
    )
    cost_rows = ((value_ranges[3] or {}).get("values", []) if len(value_ranges) > 3 else [])

    selected_group = ""
    if selection_values and selection_values[0]:
        selected_group = str(selection_values[0][0]).strip()

    existing_week_col_indices = {
        DATE_START - 1 + idx
        for idx, value in enumerate(existing_dow_values)
        if str(value or "").strip().lower() == "неделя"
    }
    existing_last_used_col_idx = DATE_START - 2
    for idx, value in enumerate(existing_dow_values):
        if str(value or "").strip():
            existing_last_used_col_idx = DATE_START - 1 + idx

    def _parse_cost_value(raw_value: Any) -> float | None:
        if raw_value in ("", None):
            return None
        if isinstance(raw_value, (int, float)):
            value = float(raw_value)
            return value if value > 0 else None
        normalized = str(raw_value).replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
        if not normalized:
            return None
        try:
            value = float(normalized)
        except ValueError:
            return None
        return value if value > 0 else None

    selected_member_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    selected_member_order: list[tuple[int, str]] = []

    for row in articles_rows:

        if len(row) < 14:

            continue

        group_1 = str(row[3]).strip() if len(row) > 3 and row[3] not in ("", None) else ""

        group_2 = str(row[4]).strip() if len(row) > 4 and row[4] not in ("", None) else ""

        cluster = str(row[5]).strip() if len(row) > 5 and row[5] not in ("", None) else ""

        nm_id_raw = row[6] if len(row) > 6 else ""

        vendor_code = str(row[11]).strip() if len(row) > 11 and row[11] not in ("", None) else ""

        active_raw = row[14] if len(row) > 14 else True

        cost_raw = row[13] if len(row) > 13 else ""


        nm_id_str = str(nm_id_raw).strip()

        if not nm_id_str.isdigit():

            continue


        if isinstance(active_raw, bool):

            is_active = active_raw

        else:

            active_str = str(active_raw).strip().lower()

            is_active = active_str not in {"false", "0", "нет", "no"}


        if not is_active:

            continue

        if not selected_group or (group_1 != selected_group and group_2 != selected_group and cluster != selected_group):

            continue


        nm_id = int(nm_id_str)
        member_key = (nm_id, vendor_code.strip().lower())
        barcode = str(row[0]).strip() if len(row) > 0 and row[0] not in ("", None) else ""
        size = str(row[12]).strip() if len(row) > 12 and row[12] not in ("", None) else ""
        if member_key not in selected_member_by_key:
            if len(selected_member_order) >= MAX_MEMBERS:
                continue
            selected_member_order.append(member_key)
            selected_member_by_key[member_key] = {
                "nm_id": nm_id,
                "vendor_code": vendor_code,
                "barcode": barcode,
                "barcodes": [],
                "size": size,
                "sizes": [],
                "cost": 0.0,
                "_cost_values": [],
            }

        member = selected_member_by_key[member_key]
        if barcode and barcode not in member["barcodes"]:
            member["barcodes"].append(barcode)
        if size and size not in member["sizes"]:
            member["sizes"].append(size)
        cost_value = _parse_cost_value(cost_raw)
        if cost_value is not None:
            member["_cost_values"].append(cost_value)

    selected_members: list[dict[str, Any]] = []
    for member_key in selected_member_order:
        member = selected_member_by_key[member_key]
        cost_values = member.pop("_cost_values", [])
        if cost_values:
            member["cost"] = round(sum(cost_values) / len(cost_values), 2)
        selected_members.append(member)

    def _parse_manual_number(value: Any) -> float:
        if value in ("", None, False):
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        normalized = str(value).replace(" ", "").replace(",", ".").replace("%", "").strip()
        if not normalized:
            return 0.0
        try:
            return float(normalized)
        except ValueError:
            return 0.0

    def _parse_manual_date(value: Any) -> date | None:
        if isinstance(value, date):
            return value
        raw = str(value or "").strip()
        if not raw:
            return None
        for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(raw, fmt).date()
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
        except ValueError:
            return None

    def _parse_manual_checkbox(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        raw = str(value or "").strip().lower()
        return raw in {"true", "1", "yes", "y", "да", "истина"}

    external_marketing_by_vendor_day: dict[str, dict[str, float]] = {}
    external_self_buyout_by_vendor_day: dict[str, dict[str, float]] = {}
    if fast_values_only and selected_members:
        vendor_codes_lc = {
            str(item.get("vendor_code") or "").strip().lower()
            for item in selected_members
            if str(item.get("vendor_code") or "").strip()
        }
        if vendor_codes_lc:
            async with get_session() as session:
                manual_rows = (
                    await session.execute(
                        select(ManualInputValue.value_json).where(
                            ManualInputValue.spreadsheet_id == sid,
                            ManualInputValue.entity_type == "external_ads_self_buyouts",
                            ManualInputValue.entity_key == "__rows__",
                        )
                    )
                ).scalars().all()

            for day_offset in range((date_to - date_from).days + 1):
                day_key = (date_from + timedelta(days=day_offset)).isoformat()
                for vendor_lc in vendor_codes_lc:
                    external_marketing_by_vendor_day.setdefault(vendor_lc, {})[day_key] = 0.0
                    external_self_buyout_by_vendor_day.setdefault(vendor_lc, {})[day_key] = 0.0

            for raw in manual_rows:
                if not raw:
                    continue
                try:
                    payload = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(payload, dict):
                    continue

                left = payload.get("left") or []
                if isinstance(left, list) and len(left) >= 8:
                    blogger_order_date = _parse_manual_date(left[0] if len(left) > 0 else None)
                    start_date = _parse_manual_date(left[1])
                    end_date = _parse_manual_date(left[2])
                    blogger_ordered = _parse_manual_checkbox(left[4] if len(left) > 4 else False)
                    total_budget = _parse_manual_number(left[6])
                    # Column H on "Внешняя реклама и самовыкупы" is optional.
                    # Empty H means cabinet-wide spend: keep the row in DB/sheet,
                    # but do not allocate it to SKU/cluster-level marketing.
                    vendors_blob = str(left[7] or "").strip().lower()
                    matched_vendors = [vendor_lc for vendor_lc in vendor_codes_lc if vendor_lc in vendors_blob]
                    if (
                        blogger_ordered
                        and blogger_order_date is not None
                        and date_from <= blogger_order_date <= date_to
                        and matched_vendors
                    ):
                        day_key = blogger_order_date.isoformat()
                        for vendor_lc in matched_vendors:
                            external_self_buyout_by_vendor_day.setdefault(vendor_lc, {}).setdefault(day_key, 0.0)
                            external_self_buyout_by_vendor_day[vendor_lc][day_key] += 1.0
                    if start_date and end_date and total_budget > 0 and vendors_blob:
                        overlap_start = max(start_date, date_from)
                        overlap_end = min(end_date, date_to)
                        if overlap_start <= overlap_end:
                            days_count = max((end_date - start_date).days + 1, 1)
                            daily_budget = total_budget / days_count
                            if matched_vendors:
                                for offset in range((overlap_end - overlap_start).days + 1):
                                    day_key = (overlap_start + timedelta(days=offset)).isoformat()
                                    for vendor_lc in matched_vendors:
                                        external_marketing_by_vendor_day.setdefault(vendor_lc, {}).setdefault(day_key, 0.0)
                                        external_marketing_by_vendor_day[vendor_lc][day_key] += daily_budget

                right = payload.get("right") or []
                if isinstance(right, list) and len(right) >= 3:
                    report_date = _parse_manual_date(right[0])
                    vendor_lc = str(right[1] or "").strip().lower()
                    qty = _parse_manual_number(right[2])
                    if (
                        report_date is not None
                        and date_from <= report_date <= date_to
                        and vendor_lc in vendor_codes_lc
                        and qty > 0
                    ):
                        day_key = report_date.isoformat()
                        external_self_buyout_by_vendor_day.setdefault(vendor_lc, {}).setdefault(day_key, 0.0)
                        external_self_buyout_by_vendor_day[vendor_lc][day_key] += qty

            for vendor_lc, by_day in external_marketing_by_vendor_day.items():
                for day_key, value in list(by_day.items()):
                    by_day[day_key] = round(value, 2)
            for vendor_lc, by_day in external_self_buyout_by_vendor_day.items():
                for day_key, value in list(by_day.items()):
                    by_day[day_key] = round(value, 2)


    cluster_db_metrics = await RnpClusterMetricsService().build_metrics(

        spreadsheet_id=sid,

        nm_ids=[member["nm_id"] for member in selected_members],

        date_from=date_from,

        date_to=date_to,

    )


    # Exact row-group layout from the reference 'РНП по склейке' sheet.
    # Tuples are raw Sheets API indices: (startIndex, endIndex, depth, collapsed).
    cluster_row_groups: list[tuple[int, int, int, bool]] = [
        (6, 68, 1, True),
        (7, 37, 2, True),
        (38, 68, 2, True),
        (69, 131, 1, True),
        (70, 100, 2, True),
        (101, 131, 2, True),
        (132, 194, 1, True),
        (133, 163, 2, True),
        (164, 194, 2, True),
        (196, 226, 1, True),
        (237, 299, 1, True),
        (238, 268, 2, True),
        (269, 299, 2, True),
        (300, 330, 1, True),
        (332, 362, 1, True),
        (363, 393, 1, True),
        (394, 424, 1, True),
        (425, 455, 1, True),
        (456, 486, 1, True),
        (487, 517, 1, True),
        (518, 548, 1, True),
        (549, 580, 1, True),
        (582, 612, 1, True),
        (613, 643, 1, True),
        (646, 708, 1, True),
        (647, 677, 2, True),
        (678, 708, 2, True),
        (710, 731, 1, True),
        (733, 735, 1, False),
        (739, 801, 1, True),
        (740, 770, 2, True),
        (771, 801, 2, True),
        (803, 865, 1, True),
        (804, 834, 2, True),
        (835, 865, 2, True),
        (867, 929, 1, True),
        (868, 898, 2, True),
        (899, 929, 2, True),
        (945, 975, 1, True),
        (977, 1007, 1, True),
    ]


    rows_with_details = {key for key in detail_ranges}

    section_rows = {row_by_key["plan_section"]}


    column_specs: list[dict[str, Any]] = []

    daily_blocks: list[tuple[str, str]] = []

    current_col_idx = DATE_START

    block_start_col: str | None = None

    week_start_date: date | None = None

    for i in range(n_days):

        current_date = date_from + timedelta(days=i)

        col_letter = _col(current_col_idx)

        if block_start_col is None:

            block_start_col = col_letter

        if week_start_date is None:

            week_start_date = current_date

        column_specs.append({

            "kind": "day",

            "col": col_letter,

            "date": current_date,

        })

        current_col_idx += 1

        if current_date.weekday() == 6:

            block_end_col = col_letter

            daily_blocks.append((block_start_col, block_end_col))

            week_col = _col(current_col_idx)

            column_specs.append({

                "kind": "week",

                "col": week_col,

                "start_date": week_start_date,

                "end_date": current_date,

                "start_col": block_start_col,

                "end_col": block_end_col,

            })

            current_col_idx += 1

            block_start_col = None

            week_start_date = None

    if block_start_col is not None:

        daily_blocks.append((block_start_col, _col(current_col_idx - 1)))


    last_col_idx = current_col_idx - 1

    last_col = _col(last_col_idx)

    # Helper data lives on the hidden technical sheet '_Технический'.
    # That sheet must already exist (created from the template). Its layout:
    #   A4:A...   — UNIQUE list of group ids
    #   B4:B33    — vendor codes of the currently selected cluster (TEXTJOIN source for A3)
    #   C4:C33    — nm_ids of the currently selected cluster
    #   D4:D33    — cost prices of the currently selected cluster
    # Bounds match the project rule: "no more than 30 articles per cluster".
    TECH_SHEET = "_Технический"
    TECH_VENDOR_RANGE = f"'{TECH_SHEET}'!$B$4:$B$33"
    TECH_NMID_RANGE = f"'{TECH_SHEET}'!$C$4:$C$33"
    TECH_COST_RANGE = f"'{TECH_SHEET}'!$D$4:$D$33"

    tech_helper_formulas = [
        {
            "range": f"'{TECH_SHEET}'!A4",
            "values": [[
                '=ARRAY_CONSTRAIN(UNIQUE({IFERROR(FILTER(TO_TEXT(\'Мои товары\'!$E$4:$E);TO_TEXT(\'Мои товары\'!$E$4:$E)<>"";\'Мои товары\'!$P$4:$P=TRUE);"");IFERROR(FILTER(TO_TEXT(\'Мои товары\'!$F$4:$F);TO_TEXT(\'Мои товары\'!$F$4:$F)<>"";\'Мои товары\'!$P$4:$P=TRUE);"");IFERROR(FILTER(TO_TEXT(\'Мои товары\'!$G$4:$G);TO_TEXT(\'Мои товары\'!$G$4:$G)<>"";\'Мои товары\'!$P$4:$P=TRUE);"")});500;1)'
            ]],
        },
        {
            "range": f"'{TECH_SHEET}'!B4",
            "values": [[
                '=IF(TO_TEXT(\'РНП по склейке\'!$A$1)="";"";ARRAY_CONSTRAIN(IFERROR(UNIQUE(FILTER(\'Мои товары\'!$M$4:$M;((TO_TEXT(\'Мои товары\'!$E$4:$E)=TO_TEXT(\'РНП по склейке\'!$A$1))+(TO_TEXT(\'Мои товары\'!$F$4:$F)=TO_TEXT(\'РНП по склейке\'!$A$1))+(TO_TEXT(\'Мои товары\'!$G$4:$G)=TO_TEXT(\'РНП по склейке\'!$A$1)))>0;\'Мои товары\'!$P$4:$P=TRUE;\'Мои товары\'!$M$4:$M<>""));"");30;1))'
            ]],
        },
        {
            "range": f"'{TECH_SHEET}'!C4",
            "values": [[
                '=IF(TO_TEXT(\'РНП по склейке\'!$A$1)="";"";ARRAY_CONSTRAIN(MAP(B4:B33;LAMBDA(v;IF(v="";"";IFERROR(INDEX(FILTER(\'Мои товары\'!$H$4:$H;\'Мои товары\'!$M$4:$M=v;((TO_TEXT(\'Мои товары\'!$E$4:$E)=TO_TEXT(\'РНП по склейке\'!$A$1))+(TO_TEXT(\'Мои товары\'!$F$4:$F)=TO_TEXT(\'РНП по склейке\'!$A$1))+(TO_TEXT(\'Мои товары\'!$G$4:$G)=TO_TEXT(\'РНП по склейке\'!$A$1)))>0;\'Мои товары\'!$P$4:$P=TRUE);1);""))));30;1))'
            ]],
        },
        {
            "range": f"'{TECH_SHEET}'!D4",
            "values": [[
                '=IF(TO_TEXT(\'РНП по склейке\'!$A$1)="";"";ARRAY_CONSTRAIN(MAP(B4:B33;LAMBDA(v;IF(v="";"";IFERROR(AVERAGE(FILTER(\'Мои товары\'!$O$4:$O;\'Мои товары\'!$M$4:$M=v;((TO_TEXT(\'Мои товары\'!$E$4:$E)=TO_TEXT(\'РНП по склейке\'!$A$1))+(TO_TEXT(\'Мои товары\'!$F$4:$F)=TO_TEXT(\'РНП по склейке\'!$A$1))+(TO_TEXT(\'Мои товары\'!$G$4:$G)=TO_TEXT(\'РНП по склейке\'!$A$1)))>0;\'Мои товары\'!$P$4:$P=TRUE;\'Мои товары\'!$O$4:$O<>""));0))));30;1))'
            ]],
        },
    ]
    # We intentionally keep the empty tail columns on this sheet so the
    # latest day does not stick to the screen edge when the period narrows.


    date_values = [[

        (

            spec["date"].strftime("%d.%m.%Y")

            if spec["kind"] == "day"

            else f'{spec["start_date"].strftime("%d.%m")}-{spec["end_date"].strftime("%d.%m")}'

        )

        for spec in column_specs

    ]]

    dow_formulas = [[

        (f'=TEXT({spec["col"]}4;"dddd")' if spec["kind"] == "day" else "")

        for spec in column_specs

    ]]

    cluster_note_by_date: dict[str, Any] = {}
    cluster_header_data = [{
        "range": "'РНП по склейке'!A3",
        "values": [[
            f'=IF(OR(TO_TEXT(\'РНП по склейке\'!$A$1)="";TO_TEXT(\'РНП по склейке\'!$A$1)="Выберите склейку");"{CLUSTER_EMPTY_PROMPT}";TEXTJOIN(", ";TRUE;UNIQUE(FILTER(\'_Технический\'!$B$4:$B$33;\'_Технический\'!$B$4:$B$33<>""))))'
        ]],
    }]


    def _row_block_expr(row_num: int) -> str:
        # Sparklines must ignore synthetic weekly columns while still using
        # the current dynamic right edge of the sheet.
        return (
            f'FILTER({_col(DATE_START)}{row_num}:{last_col}{row_num};'
            f'{_col(DATE_START)}$5:{last_col}$5<>"неделя")'
        )

    def _localize_formula_number_literals(formula: str) -> str:
        # The spreadsheet locale is ru_RU: function names may stay English, but decimal
        # literals inside USER_ENTERED formulas must use a comma instead of a dot.
        return re.sub(r"(?<=\d)\.(?=\d)", ",", formula)


    def _col_to_index(col: str) -> int:

        idx = 0

        for ch in col:

            idx = idx * 26 + (ord(ch.upper()) - 64)

        return idx


    week_specs = [spec for spec in column_specs if spec["kind"] == "week"]
    weekday_names = (
        "понедельник",
        "вторник",
        "среда",
        "четверг",
        "пятница",
        "суббота",
        "воскресенье",
    )
    expected_dow_values = [
        "неделя" if spec["kind"] == "week" else weekday_names[spec["date"].weekday()]
        for spec in column_specs
    ]

    def _normalized_header(values: list[Any]) -> list[str]:
        normalized = [str(value or "").strip().lower() for value in values]
        while normalized and not normalized[-1]:
            normalized.pop()
        return normalized

    layout_changed = _normalized_header(existing_dow_values) != expected_dow_values
    if layout_changed:
        logger.info(
            "РНП по склейке: date-column layout changed "
            f"({len(_normalized_header(existing_dow_values))} -> {len(expected_dow_values)} columns); "
            "extending formats and shared formulas"
        )

    async def _load_cluster_planning_state() -> tuple[dict[int, dict[str, float]], dict[str, float], dict[str, float]]:
        if not selected_members:
            return {}, {}, {}
        from scripts.build_planning_sheet import load_or_build_planning_snapshot

        def _parse_number(raw_value: Any) -> float | None:
            if raw_value in (None, ""):
                return None
            if isinstance(raw_value, bool):
                return 1.0 if raw_value else 0.0
            if isinstance(raw_value, (int, float)):
                return float(raw_value)
            normalized = str(raw_value).replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
            if not normalized:
                return None
            try:
                return float(normalized)
            except ValueError:
                return None

        planning_qty_by_nm: dict[int, dict[str, float]] = {}
        marketing_denominator_by_day: dict[str, float] = {}
        marketing_numerator_by_day: dict[str, float] = {}
        marketing_amount_by_day: dict[str, float] = {}

        def _normalize_ratio(raw_value: Any, default_value: float) -> float:
            parsed = _parse_number(raw_value)
            if parsed is None:
                return default_value
            return parsed / 100.0 if parsed > 1 else parsed

        def _member_variant_candidates(item: dict[str, Any]) -> list[str]:
            nm_id = int(item.get("nm_id") or 0)
            vendor_code = str(item.get("vendor_code") or "").strip()
            candidates: list[str] = []
            if nm_id <= 0 or not vendor_code:
                return candidates
            barcodes = list(item.get("barcodes") or [])
            fallback_barcode = str(item.get("barcode") or "").strip()
            if fallback_barcode and fallback_barcode not in barcodes:
                barcodes.append(fallback_barcode)
            for barcode in barcodes:
                candidates.append(f"{nm_id}|barcode:{barcode}")
                candidates.append(f"|barcode:{barcode}")
            sizes = list(item.get("sizes") or [])
            fallback_size = str(item.get("size") or "").strip()
            if fallback_size and fallback_size not in sizes:
                sizes.append(fallback_size)
            for size in sizes:
                normalized_size = "" if size == "-" else size
                candidates.append(f"{nm_id}|vendor:{vendor_code}|size:{normalized_size}")
            candidates.append(f"{nm_id}|vendor:{vendor_code}|size:")
            return candidates

        month_starts: list[date] = []
        current_month = date(date_from.year, date_from.month, 1)
        last_month = date(date_to.year, date_to.month, 1)
        while current_month <= last_month:
            month_starts.append(current_month)
            current_month = date(
                current_month.year + (1 if current_month.month == 12 else 0),
                1 if current_month.month == 12 else current_month.month + 1,
                1,
            )

        try:
            snapshot_by_month = await asyncio.gather(
                *[
                    load_or_build_planning_snapshot(self._svc, sid, month_start)
                    for month_start in month_starts
                ]
            )
        except Exception as exc:
            logger.warning(
                "РНП по склейке: planning snapshot unavailable, falling back to empty planning state "
                f"spreadsheet_id={sid} error={exc}"
            )
            return {}, {}, {}

        for month_start, (settings_snapshot, variant_snapshot) in zip(month_starts, snapshot_by_month):
            next_month_start = date(
                month_start.year + (1 if month_start.month == 12 else 0),
                1 if month_start.month == 12 else month_start.month + 1,
                1,
            )
            days_in_month = (next_month_start - month_start).days
            drr_mode = str(settings_snapshot.get("drr_mode") or "percent").strip().lower()
            use_percent_mode = drr_mode != "fixed"

            for item in selected_members:
                nm_id = int(item.get("nm_id") or 0)
                if nm_id <= 0:
                    continue
                variant_values: dict[str, Any] = {}
                for candidate in _member_variant_candidates(item):
                    if candidate in variant_snapshot:
                        variant_values = variant_snapshot[candidate]
                        break
                if not variant_values:
                    continue

                avg_check = _parse_number(variant_values.get("avg_check")) or 0.0
                buyout_pct = _normalize_ratio(variant_values.get("buyout_pct"), 0.9)
                drr_pct = _normalize_ratio(variant_values.get("drr_pct"), 0.10)
                internal_ads = _parse_number(variant_values.get("internal_ads")) or 0.0
                external_ads = _parse_number(variant_values.get("external_ads")) or 0.0
                daily_external_ads = external_ads / days_in_month if days_in_month > 0 else 0.0
                daily_internal_ads = internal_ads / days_in_month if days_in_month > 0 else 0.0

                for day_idx in range(min(days_in_month, 31)):
                    day_date = month_start + timedelta(days=day_idx)
                    day_key = day_date.isoformat()
                    qty = _parse_number(variant_values.get(f"day_{day_idx + 1:02d}"))
                    if qty is None:
                        continue
                    planning_qty_by_nm.setdefault(nm_id, {})[day_key] = qty

                    if not (date_from <= day_date <= date_to):
                        continue

                    planned_buyout_revenue = float(qty) * avg_check * buyout_pct
                    if planned_buyout_revenue <= 0:
                        continue

                    if use_percent_mode:
                        day_marketing = planned_buyout_revenue * drr_pct + daily_external_ads
                    else:
                        day_marketing = daily_internal_ads + daily_external_ads

                    marketing_denominator_by_day[day_key] = marketing_denominator_by_day.get(day_key, 0.0) + planned_buyout_revenue
                    marketing_numerator_by_day[day_key] = marketing_numerator_by_day.get(day_key, 0.0) + max(day_marketing, 0.0)
                    marketing_amount_by_day[day_key] = marketing_amount_by_day.get(day_key, 0.0) + max(day_marketing, 0.0)

        marketing_pct_by_day: dict[str, float] = {}
        for day_key, denominator in marketing_denominator_by_day.items():
            if denominator <= 0:
                continue
            numerator = marketing_numerator_by_day.get(day_key, 0.0)
            marketing_pct_by_day[day_key] = numerator / denominator * 100.0

        return planning_qty_by_nm, marketing_pct_by_day, marketing_amount_by_day

    planning_qty_by_nm, planning_marketing_pct_by_day, planning_marketing_amount_by_day = await _load_cluster_planning_state()


    # helper_data was here — now lives on '_Технический' sheet.
    # See tech_helper_formulas earlier in this method.


    avg_like_keys = {

        "avg_price_before", "spp_pct", "avg_price_after", "avg_rating",

        "drr_orders", "drr_organic", "drr_orders_detail", "drr_buyouts", "ad_bid", "ad_ctr",

        "ad_cpc", "cpo", "cps", "buyout_pct", "marketing_pct", "days_to_oos", "cost_sum", "fbs_stock",

        "logistics_to", "logistics_back", "roi_day", "avg_profit_per_sale",

    }


    def _cluster_week_formula(spec: dict[str, Any], row_num: int) -> str:
        entry = entries[row_num - DATA_START_ROW]
        key = entry["key"]
        row_type = entry["type"]
        if row_type in ("blank", "empty", "section"):
            return ""

        week_range = (
            f'{spec["start_col"]}{row_num}:{spec["end_col"]}{row_num}'
            if spec["start_col"] != spec["end_col"]
            else f'{spec["start_col"]}{row_num}'
        )

        roi_weekly_avg_start = row_by_key["roi_day"]
        roi_weekly_avg_end = detail_ranges["roi_day"][1]

        if key == "conv_cart":
            carts_row = row_by_key["carts_qty"]
            carts_range = f'{spec["start_col"]}{carts_row}:{spec["end_col"]}{carts_row}'
            open_count = sum(
                float(cluster_db_metrics.get(day.isoformat(), ClusterDayMetrics()).open_count or 0)
                for day in (
                    spec["start_date"] + timedelta(days=offset)
                    for offset in range((spec["end_date"] - spec["start_date"]).days + 1)
                )
            )
            formula = (
                f'=ЕСЛИ($A$1="";"";ЕСЛИ({open_count}>0;'
                f'СУММ({carts_range})/{open_count}*100;"-"))'
            )
        elif key == "conv_order":
            orders_row = row_by_key["orders_qty"]
            carts_row = row_by_key["carts_qty"]
            orders_range = f'{spec["start_col"]}{orders_row}:{spec["end_col"]}{orders_row}'
            carts_range = f'{spec["start_col"]}{carts_row}:{spec["end_col"]}{carts_row}'
            formula = (
                f'=ЕСЛИ($A$1="";"";ЕСЛИ(СУММ({carts_range})>0;'
                f'СУММ({orders_range})/СУММ({carts_range})*100;"-"))'
            )
        elif key in avg_like_keys or (roi_weekly_avg_start <= row_num <= roi_weekly_avg_end):
            formula = f'=ЕСЛИ($A$1="";"";ЕСЛИ(СЧЁТ({week_range})>0;СРЗНАЧ({week_range});"-"))'
        elif key.startswith("warehouse_") or key.startswith("frozen_") or key in {
            "wb_stock", "moving_total", "moving_to_customer", "moving_from_customer",
            "capitalization", "frozen_money",
            "frozen_cost", "frozen_cost_stock", "frozen_cost_transit",
            "frozen_revenue", "frozen_revenue_stock", "frozen_revenue_transit",
            "frozen_profit", "frozen_profit_stock", "frozen_profit_transit",
        }:
            formula = f'=ЕСЛИ($A$1="";"";ЕСЛИ(СЧЁТ({week_range})>0;МАКС({week_range});"-"))'
        else:
            formula = f'=ЕСЛИ($A$1="";"";ЕСЛИ(СЧЁТ({week_range})>0;СУММ({week_range});"-"))'
        return _localize_formula_number_literals(formula)

    formula_rows: list[dict[str, Any]] = []
    n_formula_rows = total_rows - DATA_START_ROW + 1
    n_formula_cols = len(column_specs)
    first_col = column_specs[0]["col"]
    formula_matrix: list[list[str]] | None = None
    weekly_formula_data: list[dict[str, Any]] = []
    day_col_letters = [spec["col"] for spec in column_specs if spec["kind"] == "day"]

    def _weighted_orders_speed_formula(current_date: date) -> str:
        day_position = (current_date - date_from).days
        if day_position < 0 or day_position >= len(day_col_letters):
            return "0"

        def _window_avg(window_size: int) -> str:
            start_pos = max(0, day_position - window_size + 1)
            refs = [f'{day_col_letters[idx]}{row_by_key["orders_qty"]}' for idx in range(start_pos, day_position + 1)]
            if not refs:
                return "0"
            if len(refs) == 1:
                return f'N({refs[0]})'
            return f'AVERAGE({";".join(refs)})'

        avg_30 = _window_avg(30)
        avg_7 = _window_avg(7)
        avg_3 = _window_avg(3)
        avg_1 = _window_avg(1)
        return f'(({avg_30})*0.15+({avg_7})*0.30+({avg_3})*0.45+({avg_1})*0.10)'

    if True:
        # Build the day-formula grid in both paths. Fast refreshes overwrite
        # DB-backed day rows afterwards, but we still need the formula layer
        # for summary/detail sections that are not part of the fast raw matrix.
        formula_matrix = [[""] * n_formula_cols for _ in range(n_formula_rows)]

        for col_idx, spec in enumerate(column_specs):

            col = spec["col"]

            for row_num in range(DATA_START_ROW, total_rows + 1):

                key = entries[row_num - DATA_START_ROW]["key"]

                member_index = entries[row_num - DATA_START_ROW].get("member_index")

                # Blank/empty divider rows must remain visually empty (no "-" in daily cells)
                row_type = entries[row_num - DATA_START_ROW]["type"]
                if row_type in ("blank", "empty"):
                    formula_matrix[row_num - DATA_START_ROW][col_idx] = ""
                    continue
                formula = ""


                if spec["kind"] == "week":
                    formula_matrix[row_num - DATA_START_ROW][col_idx] = ""
                    continue


                if key == "orders_qty":

                    formula = '=""'

                elif key.startswith("artificial_qty__detail_"):

                    formula = f'=IFERROR(N({_external_self_buyout_qty(_member_vendor_expr(member_index), col)});0)'

                elif key == "artificial_qty":

                    start_row, end_row = detail_ranges["artificial_qty"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key.startswith("organic_qty__detail_"):

                    formula = '="-"'

                elif key == "organic_qty":

                    start_row, end_row = detail_ranges["organic_qty"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key == "orders_rub":

                    formula = '=""'

                elif key.startswith("artificial_rub__detail_"):

                    formula = '="-"'

                elif key == "artificial_rub":

                    start_row, end_row = detail_ranges["artificial_rub"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key.startswith("organic_rub__detail_"):

                    formula = '="-"'

                elif key == "organic_rub":

                    start_row, end_row = detail_ranges["organic_rub"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key.startswith("plan_qty__detail_") or key.startswith("plan_rub__detail_"):

                    formula = '=0'

                elif key == "plan_qty":

                    start_row, end_row = detail_ranges["plan_qty"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key == "plan_rub":

                    start_row, end_row = detail_ranges["plan_rub"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key.startswith("carts_qty__detail_"):

                    formula = '="-"'

                elif key == "carts_qty":

                    start_row, end_row = detail_ranges["carts_qty"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key == "conv_cart":

                    formula = '=""'

                elif key == "conv_order":

                    formula = '=""'

                elif key == "avg_price_before":

                    formula = '=""'

                elif key == "spp_pct":

                    formula = f'=IF(AND(ISNUMBER({col}{row_by_key["avg_price_before"]});ISNUMBER({col}{row_by_key["avg_price_after"]});{col}{row_by_key["avg_price_before"]}>0);({col}{row_by_key["avg_price_before"]}-{col}{row_by_key["avg_price_after"]})/{col}{row_by_key["avg_price_before"]}*100;"-")'

                elif key == "avg_price_after":

                    formula = '=""'

                elif key == "avg_rating":

                    formula = '=""'

                elif key == "drr_orders":

                    formula = "=" + _safe_ad_drr(f"{col}{row_by_key['ad_spend']}", f"{col}{row_by_key['orders_rub']}")

                elif key.startswith("drr_organic__detail_"):

                    formula = "=" + _safe_div(f"{col}{row_by_key[f'ad_spend__detail_{member_index}']}", f"{col}{row_by_key[f'organic_rub__detail_{member_index}']}", "*100")

                elif key == "drr_organic":

                    start_row, end_row = detail_ranges["drr_organic"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;AVERAGE({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("drr_orders_detail__detail_"):

                    formula = '="-"'

                elif key == "drr_orders_detail":

                    start_row, end_row = detail_ranges["drr_orders_detail"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;AVERAGE({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("drr_buyouts__detail_"):

                    formula = '="-"'

                elif key == "drr_buyouts":

                    start_row, end_row = detail_ranges["drr_buyouts"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;AVERAGE({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("ad_spend__detail_"):

                    formula = '="-"'

                elif key == "ad_spend":

                    start_row, end_row = detail_ranges["ad_spend"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;SUM({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("ad_bid__detail_"):

                    formula = '="-"'

                elif key == "ad_bid":

                    start_row, end_row = detail_ranges["ad_bid"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;AVERAGE({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("ad_views__detail_"):

                    formula = '="-"'

                elif key == "ad_views":

                    start_row, end_row = detail_ranges["ad_views"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;SUM({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("ad_clicks__detail_"):

                    formula = '="-"'

                elif key == "ad_clicks":

                    start_row, end_row = detail_ranges["ad_clicks"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;SUM({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("ad_ctr__detail_"):

                    formula = "=" + _safe_div(f"{col}{row_by_key[f'ad_clicks__detail_{member_index}']}", f"{col}{row_by_key[f'ad_views__detail_{member_index}']}", "*100")

                elif key == "ad_ctr":

                    formula = "=" + _safe_div(f"{col}{row_by_key['ad_clicks']}", f"{col}{row_by_key['ad_views']}", "*100")

                elif key.startswith("ad_cpc__detail_"):

                    formula = "=" + _safe_div(f"{col}{row_by_key[f'ad_spend__detail_{member_index}']}", f"{col}{row_by_key[f'ad_clicks__detail_{member_index}']}")

                elif key == "ad_cpc":

                    formula = "=" + _safe_div(f"{col}{row_by_key['ad_spend']}", f"{col}{row_by_key['ad_clicks']}")

                elif key.startswith("ad_baskets__detail_"):

                    formula = '="-"'

                elif key == "ad_baskets":

                    start_row, end_row = detail_ranges["ad_baskets"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;SUM({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("ad_orders__detail_"):

                    formula = '="-"'

                elif key == "ad_orders":

                    start_row, end_row = detail_ranges["ad_orders"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;SUM({col}{start_row}:{col}{end_row});"-")'

                elif key.startswith("cpo__detail_"):

                    formula = "=" + _safe_div(f"{col}{row_by_key[f'ad_spend__detail_{member_index}']}", f"{col}{row_by_key[f'ad_orders__detail_{member_index}']}")

                elif key == "cpo":

                    formula = "=" + _safe_div(f"{col}{row_by_key['ad_spend']}", f"{col}{row_by_key['ad_orders']}")

                elif key.startswith("cps__detail_"):

                    ad_spend_ref = f"{col}{row_by_key[f'ad_spend__detail_{member_index}']}"

                    ad_orders_ref = f"{col}{row_by_key[f'ad_orders__detail_{member_index}']}"

                    buyout_pct_ref = f"{col}{row_by_key['buyout_pct']}"

                    formula = f'={_safe_div(ad_spend_ref, f"(N({ad_orders_ref})*N({buyout_pct_ref})/100)")}'

                elif key == "cps":

                    ad_spend_ref = f"{col}{row_by_key['ad_spend']}"

                    ad_orders_ref = f"{col}{row_by_key['ad_orders']}"

                    buyout_pct_ref = f"{col}{row_by_key['buyout_pct']}"

                    formula = f'={_safe_div(ad_spend_ref, f"(N({ad_orders_ref})*N({buyout_pct_ref})/100)")}'

                elif key == "buyout_pct":

                    formula = '=""'

                elif key.startswith("buyouts_qty__detail_"):

                    formula = '="-"'

                elif key == "buyouts_qty":

                    start_row, end_row = detail_ranges["buyouts_qty"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key.startswith("buyouts_rub__detail_"):

                    formula = '="-"'

                elif key == "buyouts_rub":

                    start_row, end_row = detail_ranges["buyouts_rub"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key == "fbs_stock":

                    formula = '=""'

                elif key == "wb_stock":

                    named_rows = [row_by_key[f"warehouse_{i}"] for i in range(1, 11)]

                    formula = "=IF($A$1=\"\";\"\";" + "+".join(f'N({col}{r})' for r in named_rows) + ")"

                elif key.startswith("warehouse_"):

                    formula = '="-"'

                elif key == "moving_to_customer":

                    formula = '=""'

                elif key == "moving_from_customer":

                    formula = '=""'

                elif key == "moving_total":

                    formula = f'=N({col}{row_by_key["moving_to_customer"]})+N({col}{row_by_key["moving_from_customer"]})'

                elif key == "days_to_oos":

                    weighted_speed = _weighted_orders_speed_formula(spec["date"])
                    total_stock_ref = f'N({col}{row_by_key["fbs_stock"]})+N({col}{row_by_key["wb_stock"]})'
                    formula = (
                        f'=IF(AND(({weighted_speed})>0;'
                        f'ISNUMBER({col}{row_by_key["fbs_stock"]});'
                        f'ISNUMBER({col}{row_by_key["wb_stock"]}));'
                        f'({total_stock_ref})/({weighted_speed});"-")'
                    )

                elif key == "capitalization":

                    formula = f'={col}{row_by_key["frozen_revenue_stock"]}'

                elif key == "frozen_money":

                    formula = f'={col}{row_by_key["frozen_revenue"]}'

                elif key == "frozen_cost":

                    formula = f'=IF(OR({col}{row_by_key["frozen_cost_stock"]}="-";{col}{row_by_key["frozen_cost_transit"]}="-");"-";N({col}{row_by_key["frozen_cost_stock"]})+N({col}{row_by_key["frozen_cost_transit"]}))'

                elif key == "frozen_cost_stock":

                    start_row, end_row = detail_ranges["frozen_cost_stock"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key == "frozen_cost_transit":

                    start_row, end_row = detail_ranges["frozen_cost_transit"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key == "frozen_revenue":

                    formula = f'=IF(OR({col}{row_by_key["frozen_revenue_stock"]}="-";{col}{row_by_key["frozen_revenue_transit"]}="-");"-";N({col}{row_by_key["frozen_revenue_stock"]})+N({col}{row_by_key["frozen_revenue_transit"]}))'

                elif key == "frozen_revenue_stock":

                    start_row, end_row = detail_ranges["frozen_revenue_stock"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key == "frozen_revenue_transit":

                    start_row, end_row = detail_ranges["frozen_revenue_transit"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'

                elif key == "frozen_profit":

                    formula = f'=IF(OR({col}{row_by_key["frozen_revenue"]}="-";{col}{row_by_key["frozen_cost"]}="-");"-";N({col}{row_by_key["frozen_revenue"]})-N({col}{row_by_key["frozen_cost"]}))'

                elif key == "frozen_profit_stock":

                    formula = f'=IF(OR({col}{row_by_key["frozen_revenue_stock"]}="-";{col}{row_by_key["frozen_cost_stock"]}="-");"-";N({col}{row_by_key["frozen_revenue_stock"]})-N({col}{row_by_key["frozen_cost_stock"]}))'

                elif key == "frozen_profit_transit":

                    formula = f'=IF(OR({col}{row_by_key["frozen_revenue_transit"]}="-";{col}{row_by_key["frozen_cost_transit"]}="-");"-";N({col}{row_by_key["frozen_revenue_transit"]})-N({col}{row_by_key["frozen_cost_transit"]}))'

                elif key == "external_marketing":

                    terms = [
                        _external_marketing_per_day("$A$1", col)
                    ]
                    # External marketing is sourced only from the
                    # dedicated sheet and DB-backed manual inputs.
                    # Cluster-wide rows are matched by the cluster
                    # name ($A$1), vendor rows by each member vendor code.
                    for i in range(1, MAX_MEMBERS + 1):
                        terms.append(_external_marketing_per_day(_member_vendor_expr(i), col))

                    formula = "=IF($A$1=\"\";\"\";" + "+".join(f'N({term})' for term in terms) + ")"

                elif key == "total_marketing":

                    formula = f'=IF(OR({col}{row_by_key["external_marketing"]}="-";{col}{row_by_key["ad_spend"]}="-");"-";N({col}{row_by_key["external_marketing"]})+N({col}{row_by_key["ad_spend"]}))'

                elif key == "marketing_pct":
                    marketing_pct_value = planning_marketing_pct_by_day.get(spec["date"].isoformat())
                    if marketing_pct_value is None:
                        formula = '="-"'
                    else:
                        formula = f'={marketing_pct_value}'

                elif key == "should_spend":
                    should_spend_value = planning_marketing_amount_by_day.get(spec["date"].isoformat())
                    if should_spend_value is None:
                        formula = '="-"'
                    else:
                        formula = f'={should_spend_value}'

                elif key == "marketing_diff":

                    formula = f'=IF(OR({col}{row_by_key["should_spend"]}="-";{col}{row_by_key["total_marketing"]}="-");"-";{col}{row_by_key["should_spend"]}-{col}{row_by_key["total_marketing"]})'

                elif key == "cost_sum":
                    formula = ""

                elif key == "commission_avg":

                    formula = ""

                elif key == "commission_pct":

                    formula = ""

                elif key == "commission_rub":

                    formula = ""

                elif key == "logistics_to":

                    formula = (

                        f'=IF(AND(ISNUMBER({col}{row_by_key["avg_price_after"]});'

                        f'{col}{row_by_key["avg_price_after"]}>0);'

                        f'MAX(50;N({col}{row_by_key["avg_price_after"]})*0,06);"-")'

                    )

                elif key == "logistics_back":

                    formula = (

                        f'=IF(AND(ISNUMBER({col}{row_by_key["logistics_to"]});'

                        f'{col}{row_by_key["logistics_to"]}>0);'

                        f'N({col}{row_by_key["logistics_to"]})*0,5;"-")'

                    )

                elif key == "logistics_total":

                    formula = f'=IF(OR({col}{row_by_key["logistics_to"]}="-";{col}{row_by_key["logistics_back"]}="-");"-";{col}{row_by_key["logistics_to"]}+{col}{row_by_key["logistics_back"]})'

                elif key.startswith("roi_day__detail_"):

                    profit_detail_row = row_by_key.get(f"profit_day__detail_{member_index}")

                    if profit_detail_row is None:

                        formula = '="-"'

                    else:

                        ext_marketing_detail = f'N({_external_marketing_per_day(_member_vendor_expr(member_index), col)})'

                        formula = (

                            f'=IF(AND(ISNUMBER({col}{profit_detail_row});'

                            f'(N({col}{row_by_key[f"ad_spend__detail_{member_index}"]})+N({ext_marketing_detail}))>0);'

                            f'{col}{profit_detail_row}/'

                            f'(N({col}{row_by_key[f"ad_spend__detail_{member_index}"]})+N({ext_marketing_detail}))*100;"-")'

                        )

                elif key == "roi_day":

                    start_row, end_row = detail_ranges["roi_day"]

                    formula = f'=IF(COUNT({col}{start_row}:{col}{end_row})>0;AVERAGE({col}{start_row}:{col}{end_row});"-")'

                elif key == "avg_profit_per_sale":

                    formula = "=" + _safe_div(f"{col}{row_by_key['profit_day']}", f"{col}{row_by_key['buyouts_qty']}")

                elif key.startswith("profit_day__detail_"):

                    formula = '="-"'

                elif key == "profit_day":

                    start_row, end_row = detail_ranges["profit_day"]

                    formula = f'=SUM({col}{start_row}:{col}{end_row})'


                if (

                    entries[row_num - DATA_START_ROW]["type"] != "blank"

                    and formula.startswith("=")

                    and not formula.startswith('=IF($A$1="";')

                ):

                    formula = f'=IF($A$1="";"";{formula[1:]})'


                formula_matrix[row_num - DATA_START_ROW][col_idx] = _localize_formula_number_literals(formula)

        # Single range for all formulas
        formula_rows = [{
            "range": f"'РНП по склейке'!{first_col}{DATA_START_ROW}:{last_col}{total_rows}",
            "values": formula_matrix,
        }]
    if layout_changed or not fast_values_only:
        sheet_grid = await self._run_sync(
            self._svc.spreadsheets().get(
                spreadsheetId=sid,
                fields="sheets.properties(sheetId,gridProperties(rowCount,columnCount))",
            ).execute
        )
        current_row_count = 0
        current_column_count = 0
        for sheet_info in sheet_grid.get("sheets", []):
            properties = sheet_info.get("properties", {})
            if int(properties.get("sheetId", -1)) != sheet_id:
                continue
            grid = properties.get("gridProperties", {})
            current_row_count = int(grid.get("rowCount", 0) or 0)
            current_column_count = int(grid.get("columnCount", 0) or 0)
            break

        resize_properties: dict[str, int] = {}
        resize_fields: list[str] = []
        if current_column_count < last_col_idx:
            resize_properties["columnCount"] = last_col_idx
            resize_fields.append("gridProperties.columnCount")
        if current_row_count < CLUSTER_TARGET_ROW_COUNT:
            resize_properties["rowCount"] = CLUSTER_TARGET_ROW_COUNT
            resize_fields.append("gridProperties.rowCount")
        if resize_properties:
            await self._run_sync(
                self._svc.spreadsheets().batchUpdate(
                    spreadsheetId=sid,
                    body={
                        "requests": [{
                            "updateSheetProperties": {
                                "properties": {
                                    "sheetId": sheet_id,
                                    "gridProperties": resize_properties,
                                },
                                "fields": ",".join(resize_fields),
                            }
                        }]
                    },
                ).execute
            )

    if not fast_values_only:

        await self._run_sync(

            self._svc.spreadsheets().values().clear(

                spreadsheetId=sid,

                range=f"'РНП по склейке'!B{DATA_START_ROW}:{last_col}{total_rows}",

            ).execute

        )

        pass


    def _num_value(value: Any, digits: int = 2) -> Any:

        if value is None:

            return "-"

        if isinstance(value, float):

            rounded = round(value, digits)

            if abs(rounded - round(rounded)) < 1e-9:

                return int(round(rounded))

            return rounded

        return value

    async def _batch_update_values_in_chunks(
        data: list[dict[str, Any]],
        *,
        value_input_option: str,
        chunk_size: int = 500,
        max_payload_bytes: int = 2_000_000,
    ) -> None:
        if not data:
            return

        current_chunk: list[dict[str, Any]] = []
        current_bytes = 64
        chunk_count = 0

        async def _flush_chunk() -> None:
            nonlocal current_chunk, current_bytes, chunk_count
            if not current_chunk:
                return
            chunk = current_chunk
            current_chunk = []
            current_bytes = 64
            chunk_count += 1
            await self._run_sync(
                self._svc.spreadsheets().values().batchUpdate(
                    spreadsheetId=sid,
                    body={"valueInputOption": value_input_option, "data": chunk},
                ).execute
            )

        for item in data:
            item_bytes = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
            should_flush = (
                current_chunk
                and (
                    len(current_chunk) >= chunk_size
                    or current_bytes + item_bytes > max_payload_bytes
                )
            )
            if should_flush:
                await _flush_chunk()
            current_chunk.append(item)
            current_bytes += item_bytes

        await _flush_chunk()
        if chunk_count > 1:
            logger.info(
                f"РНП по склейке: split values.batchUpdate into {chunk_count} chunks "
                f"({len(data)} ranges, option={value_input_option})"
            )

    async def _write_formula_matrix_in_chunks() -> None:
        if formula_matrix is None:
            return
        # Fast refreshes must also rewrite the full formula grid. Otherwise
        # former week/day columns can keep stale plain numbers or old
        # formulas from the previous month layout.
        chunk_rows = 500
        for chunk_start in range(0, n_formula_rows, chunk_rows):
            chunk_end = min(chunk_start + chunk_rows, n_formula_rows)
            row_start = DATA_START_ROW + chunk_start
            row_end = DATA_START_ROW + chunk_end - 1
            await self._run_sync(
                self._svc.spreadsheets().values().batchUpdate(
                    spreadsheetId=sid,
                    body={
                        "valueInputOption": "USER_ENTERED",
                        "data": [{
                            "range": f"'РНП по склейке'!{first_col}{row_start}:{last_col}{row_end}",
                            "values": formula_matrix[chunk_start:chunk_end],
                        }],
                    },
                ).execute
            )


    def _member_info(index: int) -> dict[str, Any] | None:

        if not selected_group or index < 1 or index > len(selected_members):

            return None

        return selected_members[index - 1]

    def _member_label(index: int) -> str:

        info = _member_info(index)

        if not info:

            return ""

        vendor_code = str(info.get("vendor_code") or "").strip()

        if vendor_code:

            return vendor_code

        nm_id = int(info.get("nm_id") or 0)

        return str(nm_id) if nm_id > 0 else ""

    detail_label_data: list[dict[str, Any]] = []
    for detail_key, (start_row, end_row) in detail_ranges.items():

        row_count = end_row - start_row + 1

        detail_label_values = [[_member_label(index)] for index in range(1, row_count + 1)]

        detail_label_data.append({

            "range": f"'РНП по склейке'!A{start_row}:A{end_row}",

            "values": detail_label_values,

        })

    section_blank_data = [
        {
            "range": f"'РНП по склейке'!B{row_num}:D{row_num}",
            "values": [["", "", ""]],
        }
        for row_num in sorted(section_rows)
    ]
    removed_cluster_rows = sorted({736, 737})
    removed_cluster_row_clear_data: list[dict[str, Any]] = []
    if removed_cluster_rows:
        group_start = removed_cluster_rows[0]
        group_end = removed_cluster_rows[0]
        for row_num in removed_cluster_rows[1:]:
            if row_num == group_end + 1:
                group_end = row_num
                continue
            removed_cluster_row_clear_data.append({
                "range": f"'РНП по склейке'!A{group_start}:{last_col}{group_end}",
                "values": [["" for _ in range(last_col_idx)] for _ in range(group_end - group_start + 1)],
            })
            group_start = row_num
            group_end = row_num
        removed_cluster_row_clear_data.append({
            "range": f"'РНП по склейке'!A{group_start}:{last_col}{group_end}",
            "values": [["" for _ in range(last_col_idx)] for _ in range(group_end - group_start + 1)],
        })


    summary_row_keys = (
        "orders_qty",
        "artificial_qty",
        "organic_qty",
        "orders_rub",
        "artificial_rub",
        "organic_rub",
        "avg_price_before",
        "spp_pct",
        "avg_price_after",
        "avg_rating",
        "buyout_pct",
        "conv_cart",
        "conv_order",
        "fbs_stock",
        "moving_to_customer",
        "moving_from_customer",
        "cost_sum",
        "commission_avg",
        "commission_pct",
        "commission_rub",
        "logistics_to",
        "logistics_back",
        "logistics_total",
    )
    detail_block_keys = (
        "plan_qty",
        "plan_rub",
        "artificial_qty",
        "organic_qty",
        "artificial_rub",
        "organic_rub",
        "carts_qty",
        "drr_orders_detail",
        "drr_buyouts",
        "ad_spend",
        "ad_bid",
        "ad_views",
        "ad_clicks",
        "ad_baskets",
        "ad_orders",
        "buyouts_qty",
        "buyouts_rub",
        "frozen_cost_stock",
        "frozen_cost_transit",
        "frozen_revenue_stock",
        "frozen_revenue_transit",
        "frozen_profit_stock",
        "frozen_profit_transit",
        "roi_day",
        "profit_day",
    )
    summary_matrix_by_key: dict[str, list[list[Any]]] = {
        key: [[""] * n_formula_cols]
        for key in summary_row_keys
    }
    days_to_oos_matrix = [[""] * n_formula_cols]
    detail_matrix_by_key: dict[str, list[list[Any]]] = {
        key: [[""] * n_formula_cols for _ in range(detail_ranges[key][1] - detail_ranges[key][0] + 1)]
        for key in detail_block_keys
    }
    warehouse_matrix = [[""] * n_formula_cols for _ in warehouse_names]

    def _fit_detail_values(detail_key: str, values: list[list[Any]]) -> list[list[Any]]:

        start_row, end_row = detail_ranges[detail_key]

        expected = end_row - start_row + 1

        fitted = list(values[:expected])

        while len(fitted) < expected:

            fitted.append([""])

        return fitted

    def _set_summary_value(row_key: str, col_idx: int, value: Any) -> None:
        summary_matrix_by_key[row_key][0][col_idx] = value

    def _set_detail_column(detail_key: str, col_idx: int, values: list[list[Any]]) -> None:
        fitted_values = _fit_detail_values(detail_key, values)
        for row_idx, row_values in enumerate(fitted_values):
            detail_matrix_by_key[detail_key][row_idx][col_idx] = row_values[0] if row_values else ""

    day_specs = [
        (col_idx, spec)
        for col_idx, spec in enumerate(column_specs)
        if spec["kind"] == "day"
    ]
    cluster_daily_order_counts: list[float] = []

    member_cost_history_by_day: dict[tuple[int, date], float] = {}
    my_products_cost_lookup = build_my_products_cost_lookup(cost_rows, date_from, date_to)
    if selected_group and selected_members:
        try:
            member_cost_history_by_day = await NmCostHistoryService().get_costs_for_period(
                spreadsheet_id=sid,
                nm_ids=[int(member.get("nm_id") or 0) for member in selected_members],
                date_from=date_from,
                date_to=date_to,
            )
        except Exception as exc:
            logger.warning(f"РНП по склейке: failed to load nm_cost_history for cost_sum: {exc}")
            member_cost_history_by_day = {}

    def _member_average_cost(member: dict[str, Any]) -> float | None:
        try:
            cost_value = float(member.get("cost") or 0.0)
        except (TypeError, ValueError):
            return None
        return cost_value if cost_value > 0 else None

    def _member_cost_for_day(member: dict[str, Any], target_date: date) -> float:
        nm_id = int(member.get("nm_id") or 0)
        vendor_code = str(member.get("vendor_code") or "").strip()
        historical_average = my_products_cost_lookup.for_member(nm_id, vendor_code, target_date)
        if historical_average is not None and historical_average > 0:
            return float(historical_average)
        if nm_id > 0:
            history_cost = member_cost_history_by_day.get((nm_id, target_date))
            if history_cost is not None and history_cost > 0:
                return float(history_cost)
        average_cost = _member_average_cost(member)
        return float(average_cost or 0.0)

    finance_totals_by_day: dict[str, dict[str, float]] = {}
    finance_totals_by_nm_day: dict[tuple[int, str], dict[str, float]] = {}
    if selected_group and selected_members:
        try:
            finance_rows = await FinanceDbService().get_rows_for_nms(
                spreadsheet_id=sid,
                nm_ids=[int(member.get("nm_id") or 0) for member in selected_members],
                date_from=date_from,
                date_to=date_to,
            )
            for row in finance_rows:
                day_key = str(row.get("rrDate") or "").strip()
                if not day_key:
                    continue
                nm_id = int(row.get("nmId") or 0)
                totals = finance_totals_by_day.setdefault(day_key, {
                    "wb_commission_rub": 0.0,
                    "acquiring_rub": 0.0,
                    "logistics_to_rub": 0.0,
                    "logistics_back_rub": 0.0,
                    "quantity": 0.0,
                })
                member_totals = finance_totals_by_nm_day.setdefault((nm_id, day_key), {
                    "wb_commission_rub": 0.0,
                    "acquiring_rub": 0.0,
                    "logistics_to_rub": 0.0,
                    "logistics_back_rub": 0.0,
                    "paid_storage_rub": 0.0,
                    "paid_acceptance_rub": 0.0,
                    "quantity": 0.0,
                })
                commission_value = float(row.get("vw") or 0.0) + float(row.get("vwNds") or 0.0)
                acquiring_value = float(row.get("acquiringFee") or 0.0)
                delivery_service_value = abs(float(row.get("deliveryService") or 0.0))
                delivery_amount_value = abs(float(row.get("deliveryAmount") or 0.0))
                return_amount_value = abs(float(row.get("returnAmount") or 0.0))
                logistics_to_value = 0.0
                logistics_back_value = 0.0
                if delivery_service_value > 0:
                    if delivery_amount_value > 0 and return_amount_value <= 0:
                        logistics_to_value = delivery_service_value
                    elif return_amount_value > 0 and delivery_amount_value <= 0:
                        logistics_back_value = delivery_service_value
                    elif delivery_amount_value > 0 and return_amount_value > 0:
                        total_amount_value = delivery_amount_value + return_amount_value
                        logistics_to_value = delivery_service_value * (delivery_amount_value / total_amount_value)
                        logistics_back_value = delivery_service_value * (return_amount_value / total_amount_value)
                    else:
                        logistics_to_value = delivery_service_value
                paid_storage_value = abs(float(row.get("paidStorage") or 0.0))
                paid_acceptance_value = abs(float(row.get("paidAcceptance") or 0.0))
                quantity_value = abs(float(row.get("quantity") or 0.0))
                member_totals["wb_commission_rub"] += commission_value
                member_totals["acquiring_rub"] += acquiring_value
                member_totals["logistics_to_rub"] += logistics_to_value
                member_totals["logistics_back_rub"] += logistics_back_value
                member_totals["paid_storage_rub"] += paid_storage_value
                member_totals["paid_acceptance_rub"] += paid_acceptance_value
                member_totals["quantity"] += quantity_value
                totals["wb_commission_rub"] += commission_value
                totals["acquiring_rub"] += acquiring_value
                totals["logistics_to_rub"] += logistics_to_value
                totals["logistics_back_rub"] += logistics_back_value
                totals["quantity"] += quantity_value
        except Exception as exc:
            logger.warning(f"РНП по склейке: failed to load finance totals for commission rows: {exc}")
            finance_totals_by_day = {}
            finance_totals_by_nm_day = {}

    tax_rate = 0.0
    try:
        tax_rate = await _load_operations_tax_rate(sid)
    except Exception as exc:
        logger.warning(f"РНП по склейке: failed to load operations tax rate for ROI: {exc}")
        tax_rate = 0.0

    for col_idx, spec in day_specs:

        col = spec["col"]

        day_key = spec["date"].isoformat()

        day_metrics = cluster_db_metrics.get(day_key, ClusterDayMetrics())


        if selected_group:

            _set_summary_value("orders_qty", col_idx, day_metrics.order_count)
            _set_summary_value("orders_rub", col_idx, _num_value(day_metrics.order_sum))
            _set_summary_value("avg_price_before", col_idx, _num_value(day_metrics.avg_price_before))
            _set_summary_value("spp_pct", col_idx, _num_value(day_metrics.spp_pct))
            _set_summary_value("avg_price_after", col_idx, _num_value(day_metrics.avg_price_after))
            _set_summary_value("avg_rating", col_idx, _num_value(day_metrics.avg_rating))
            _set_summary_value("buyout_pct", col_idx, _num_value(day_metrics.buyout_pct))
            _set_summary_value(
                "conv_cart",
                col_idx,
                round(day_metrics.cart_count / day_metrics.open_count * 100, 2)
                if day_metrics.open_count > 0 else "-",
            )
            _set_summary_value(
                "conv_order",
                col_idx,
                round(day_metrics.order_count / day_metrics.cart_count * 100, 2)
                if day_metrics.cart_count > 0 else "-",
            )
            _set_summary_value("fbs_stock", col_idx, day_metrics.fbs_qty)
            _set_summary_value("moving_to_customer", col_idx, day_metrics.warehouse_to_customer_qty)
            _set_summary_value("moving_from_customer", col_idx, day_metrics.warehouse_return_qty)
            day_cost_sum = 0.0
            has_any_cost = False
            for member in selected_members:
                nm_id = int(member.get("nm_id") or 0)
                if nm_id <= 0:
                    continue
                cost_value = _member_cost_for_day(member, spec["date"])
                if cost_value <= 0:
                    continue
                day_cost_sum += float(cost_value)
                has_any_cost = True
            _set_summary_value("cost_sum", col_idx, _num_value(round(day_cost_sum, 2)) if has_any_cost else "")

            finance_totals = finance_totals_by_day.get(day_key)
            wb_commission_total = float((finance_totals or {}).get("wb_commission_rub") or 0.0)
            acquiring_total = float((finance_totals or {}).get("acquiring_rub") or 0.0)
            logistics_to_total = float((finance_totals or {}).get("logistics_to_rub") or 0.0)
            logistics_back_total = float((finance_totals or {}).get("logistics_back_rub") or 0.0)
            commission_total_rub = wb_commission_total + acquiring_total
            has_finance = bool(finance_totals)

            if has_finance:
                _set_summary_value("commission_avg", col_idx, _num_value(abs(wb_commission_total)))
                _set_summary_value("commission_pct", col_idx, _num_value(abs(acquiring_total)))
            else:
                _set_summary_value("commission_avg", col_idx, "-")
                _set_summary_value("commission_pct", col_idx, "-")
            _set_summary_value("commission_rub", col_idx, _num_value(abs(commission_total_rub)) if has_finance else "-")
            _set_summary_value("logistics_to", col_idx, _num_value(logistics_to_total) if logistics_to_total > 0 else "-")
            _set_summary_value("logistics_back", col_idx, _num_value(logistics_back_total))
            if (logistics_to_total + logistics_back_total) > 0:
                _set_summary_value("logistics_total", col_idx, _num_value(logistics_to_total + logistics_back_total))
            else:
                _set_summary_value("logistics_total", col_idx, "-")

            cluster_daily_order_counts.append(float(day_metrics.order_count or 0))
            def _weighted_cluster_speed() -> float:
                if not cluster_daily_order_counts:
                    return 0.0
                def _window_avg(window_size: int) -> float:
                    values = cluster_daily_order_counts[-window_size:]
                    if not values:
                        return 0.0
                    return sum(values) / len(values)
                return (
                    _window_avg(30) * 0.15
                    + _window_avg(7) * 0.30
                    + _window_avg(3) * 0.45
                    + _window_avg(1) * 0.10
                )

            weighted_speed = _weighted_cluster_speed()
            total_stock_qty = float(day_metrics.fbs_qty or 0) + float(day_metrics.warehouse_total_qty or 0)
            days_to_oos_matrix[0][col_idx] = (
                round(total_stock_qty / weighted_speed, 6)
                if weighted_speed > 0
                else "-"
            )


        artificial_qty_values: list[list[Any]] = []

        organic_qty_values: list[list[Any]] = []

        artificial_rub_values: list[list[Any]] = []

        organic_rub_values: list[list[Any]] = []

        carts_values: list[list[Any]] = []

        drr_orders_detail_values: list[list[Any]] = []

        drr_buyouts_values: list[list[Any]] = []

        ad_spend_values: list[list[Any]] = []

        ad_bid_values: list[list[Any]] = []

        ad_views_values: list[list[Any]] = []

        ad_clicks_values: list[list[Any]] = []

        ad_baskets_values: list[list[Any]] = []

        ad_orders_values: list[list[Any]] = []

        buyouts_qty_values: list[list[Any]] = []

        buyouts_rub_values: list[list[Any]] = []

        frozen_cost_stock_values: list[list[Any]] = []

        frozen_cost_transit_values: list[list[Any]] = []

        frozen_revenue_stock_values: list[list[Any]] = []

        frozen_revenue_transit_values: list[list[Any]] = []

        frozen_profit_stock_values: list[list[Any]] = []

        frozen_profit_transit_values: list[list[Any]] = []

        roi_day_values: list[list[Any]] = []

        profit_day_values: list[list[Any]] = []
        plan_qty_values: list[list[Any]] = []
        plan_rub_values: list[list[Any]] = []
        artificial_qty_total = 0.0
        organic_qty_total = 0.0
        artificial_rub_total = 0.0
        organic_rub_total = 0.0


        for member_index in range(1, MAX_MEMBERS + 1):

            info = _member_info(member_index)

            metric = day_metrics.members.get(info["nm_id"]) if info else None


            if not selected_group:

                artificial_qty_values.append([""])

                organic_qty_values.append([""])

                artificial_rub_values.append([""])

                organic_rub_values.append([""])

                carts_values.append([""])

                drr_orders_detail_values.append([""])

                drr_buyouts_values.append([""])

                ad_spend_values.append([""])

                ad_bid_values.append([""])

                ad_views_values.append([""])

                ad_clicks_values.append([""])

                ad_baskets_values.append([""])

                ad_orders_values.append([""])

                buyouts_qty_values.append([""])

                buyouts_rub_values.append([""])

                frozen_cost_stock_values.append([""])

                frozen_cost_transit_values.append([""])

                frozen_revenue_stock_values.append([""])

                frozen_revenue_transit_values.append([""])

                frozen_profit_stock_values.append([""])

                frozen_profit_transit_values.append([""])

                profit_day_values.append([""])
                plan_qty_values.append([""])
                plan_rub_values.append([""])

                continue


            if not info:

                artificial_qty_values.append(['="-"'])

                organic_qty_values.append(['="-"'])

                artificial_rub_values.append(['="-"'])

                organic_rub_values.append(['="-"'])

                carts_values.append(['="-"'])

                drr_orders_detail_values.append(['="-"'])

                drr_buyouts_values.append(['="-"'])

                ad_spend_values.append(['="-"'])

                ad_bid_values.append(['="-"'])

                ad_views_values.append(['="-"'])

                ad_clicks_values.append(['="-"'])

                ad_baskets_values.append(['="-"'])

                ad_orders_values.append(['="-"'])

                buyouts_qty_values.append(['="-"'])

                buyouts_rub_values.append(['="-"'])

                frozen_cost_stock_values.append(['="-"'])

                frozen_cost_transit_values.append(['="-"'])

                frozen_revenue_stock_values.append(['="-"'])

                frozen_revenue_transit_values.append(['="-"'])

                frozen_profit_stock_values.append(['="-"'])

                frozen_profit_transit_values.append(['="-"'])

                profit_day_values.append(['="-"'])
                plan_qty_values.append(['="-"'])
                plan_rub_values.append(['="-"'])

                continue

            order_count = metric.order_count if metric else 0

            order_sum = round(metric.order_sum, 2) if metric else 0

            cart_count = metric.cart_count if metric else 0

            has_ad_data = day_metrics.has_ad_data
            ad_spend = round(metric.ad_spend, 2) if metric else 0

            ad_avg_cpm = _num_value(metric.ad_avg_cpm) if metric and metric.ad_avg_cpm is not None else "-"

            ad_views = metric.ad_views if metric else 0

            ad_clicks = metric.ad_clicks if metric else 0

            ad_baskets = metric.ad_baskets if metric else 0

            ad_orders = metric.ad_orders if metric else 0

            buyout_count = metric.buyout_count if metric else 0

            buyout_sum = round(metric.buyout_sum, 2) if metric else 0

            avg_price_before_member = round(metric.avg_price_before, 2) if metric and metric.avg_price_before is not None else 0

            avg_price_after_member = round(metric.avg_price_after, 2) if metric and metric.avg_price_after is not None else 0

            member_stock_qty = (
                (metric.warehouse_total_qty + metric.fbs_qty)
                if metric else 0
            )

            member_transit_qty = (
                (metric.warehouse_to_customer_qty + metric.warehouse_return_qty)
                if metric else 0
            )

            cost_on_day_for_member = _member_cost_for_day(info, spec["date"])

            frozen_cost_stock = round(member_stock_qty * float(cost_on_day_for_member or 0.0), 2)

            frozen_cost_transit = round(member_transit_qty * float(cost_on_day_for_member or 0.0), 2)

            frozen_revenue_stock = round(member_stock_qty * avg_price_before_member, 2)

            frozen_revenue_transit = round(member_transit_qty * avg_price_before_member, 2)

            vendor_code_lc = str(info.get("vendor_code") or "").strip().lower()
            plan_qty_num = planning_qty_by_nm.get(int(info["nm_id"]), {}).get(day_key)
            storage_artificial_qty = (
                external_self_buyout_by_vendor_day.get(vendor_code_lc, {}).get(day_key, 0.0)
                if fast_values_only else None
            )
            storage_external_rub = (
                external_marketing_by_vendor_day.get(vendor_code_lc, {}).get(day_key, 0.0)
                if fast_values_only else None
            )
            storage_artificial = _external_self_buyout_qty(_member_vendor_expr(member_index), col)

            storage_external = f'N({_external_marketing_per_day(_member_vendor_expr(member_index), col)})'

            artificial_rub_row = row_by_key[f"artificial_rub__detail_{member_index}"]

            ad_spend_row = row_by_key[f"ad_spend__detail_{member_index}"]

            buyouts_qty_row = row_by_key[f"buyouts_qty__detail_{member_index}"]

            buyouts_rub_row = row_by_key[f"buyouts_rub__detail_{member_index}"]


            avg_order_price = (round(order_sum / order_count, 6) if order_count > 0 else 0.0)
            artificial_qty_num = float(storage_artificial_qty or 0.0) if fast_values_only else 0.0
            organic_qty_num = max(0.0, order_count - artificial_qty_num)
            artificial_rub_num = (artificial_qty_num * avg_order_price) if artificial_qty_num > 0 else 0.0
            organic_rub_num = max(0.0, order_sum - artificial_rub_num)
            artificial_qty_total += artificial_qty_num
            organic_qty_total += organic_qty_num
            artificial_rub_total += artificial_rub_num
            organic_rub_total += organic_rub_num

            if fast_values_only:
                cost_on_day = cost_on_day_for_member
                member_finance = finance_totals_by_nm_day.get((int(info["nm_id"]), day_key), {})
                commission_total_member = float(member_finance.get("wb_commission_rub") or 0.0) + float(member_finance.get("acquiring_rub") or 0.0)
                logistics_total_member = float(member_finance.get("logistics_to_rub") or 0.0) + float(member_finance.get("logistics_back_rub") or 0.0)
                revenue_after_spp = buyout_sum
                buyout_cost_total_member = buyout_count * float(cost_on_day or 0.0)
                tax_rub = revenue_after_spp * tax_rate if revenue_after_spp > 0 and tax_rate > 0 else 0.0
                ads_total_member = ad_spend + float(storage_external_rub or 0.0)
                storage_total_member = float(member_finance.get("paid_storage_rub") or 0.0)
                acceptance_total_member = float(member_finance.get("paid_acceptance_rub") or 0.0)
                profit_day_num = None
                roi_day_num = None
                if buyout_count > 0:
                    profit_day_num = (
                        revenue_after_spp
                        - buyout_cost_total_member
                        - commission_total_member
                        - logistics_total_member
                        - storage_total_member
                        - acceptance_total_member
                        - tax_rub
                        - ads_total_member
                    )
                    if buyout_cost_total_member > 0:
                        roi_day_num = (profit_day_num / buyout_cost_total_member) * 100.0
                plan_rub_num = (
                    round(plan_qty_num * avg_price_after_member, 2)
                    if plan_qty_num is not None and avg_price_after_member > 0
                    else None
                )

                artificial_qty_values.append([_num_value(artificial_qty_num, 6)])
                organic_qty_values.append([_num_value(organic_qty_num, 6)])
                artificial_rub_values.append([_num_value(artificial_rub_num)])
                organic_rub_values.append([_num_value(organic_rub_num)])
                carts_values.append([cart_count])
                drr_orders_detail_values.append([
                    _num_value(0 if has_ad_data and ad_spend == 0 else (
                        ad_spend / order_sum * 100 if has_ad_data and order_sum > 0 else None
                    ))
                ])
                drr_buyouts_values.append([
                    _num_value(0 if has_ad_data and ad_spend == 0 else (
                        ad_spend / buyout_sum * 100 if has_ad_data and buyout_sum > 0 else None
                    ))
                ])
                ad_spend_values.append([_num_value(ad_spend) if has_ad_data else "-"])
                ad_bid_values.append([ad_avg_cpm if has_ad_data else "-"])
                ad_views_values.append([ad_views if has_ad_data else "-"])
                ad_clicks_values.append([ad_clicks if has_ad_data else "-"])
                ad_baskets_values.append([ad_baskets if has_ad_data else "-"])
                ad_orders_values.append([ad_orders if has_ad_data else "-"])
                buyouts_qty_values.append([buyout_count])
                buyouts_rub_values.append([_num_value(buyout_sum)])
                frozen_cost_stock_values.append([_num_value(frozen_cost_stock)])
                frozen_cost_transit_values.append([_num_value(frozen_cost_transit)])
                frozen_revenue_stock_values.append([_num_value(frozen_revenue_stock)])
                frozen_revenue_transit_values.append([_num_value(frozen_revenue_transit)])
                frozen_profit_stock_values.append([_num_value(round(frozen_revenue_stock - frozen_cost_stock, 2))])
                frozen_profit_transit_values.append([_num_value(round(frozen_revenue_transit - frozen_cost_transit, 2))])
                roi_day_values.append([_num_value(roi_day_num)])
                profit_day_values.append([_num_value(profit_day_num)])
                plan_qty_values.append([_num_value(plan_qty_num)])
                plan_rub_values.append([_num_value(plan_rub_num)])
                continue

            artificial_qty_values.append([f'=IFERROR(N({storage_artificial});0)'])
            organic_qty_values.append([f'=IFERROR(MAX(0;{order_count}-N({storage_artificial}));"-")'])

            artificial_rub_values.append([

                f'=IFERROR(IF(N({storage_artificial})>0;N({storage_artificial})*{(round(order_sum / order_count, 6) if order_count > 0 else 0)};0);"-")'

            ])

            organic_rub_values.append([f'=IFERROR(MAX(0;{order_sum}-N({col}{artificial_rub_row}));"-")'])

            carts_values.append([cart_count])

            drr_orders_detail_values.append([
                _num_value(0 if has_ad_data and ad_spend == 0 else (
                    ad_spend / order_sum * 100 if has_ad_data and order_sum > 0 else None
                ))
            ])

            drr_buyouts_values.append([
                _num_value(0 if has_ad_data and ad_spend == 0 else (
                    ad_spend / buyout_sum * 100 if has_ad_data and buyout_sum > 0 else None
                ))
            ])

            ad_spend_values.append([_num_value(ad_spend) if has_ad_data else "-"])

            ad_bid_values.append([ad_avg_cpm if has_ad_data else "-"])

            ad_views_values.append([ad_views if has_ad_data else "-"])

            ad_clicks_values.append([ad_clicks if has_ad_data else "-"])

            ad_baskets_values.append([ad_baskets if has_ad_data else "-"])

            ad_orders_values.append([ad_orders if has_ad_data else "-"])

            buyouts_qty_values.append([buyout_count])

            buyouts_rub_values.append([_num_value(buyout_sum)])

            frozen_cost_stock_values.append([_num_value(frozen_cost_stock)])

            frozen_cost_transit_values.append([_num_value(frozen_cost_transit)])

            frozen_revenue_stock_values.append([_num_value(frozen_revenue_stock)])

            frozen_revenue_transit_values.append([_num_value(frozen_revenue_transit)])

            frozen_profit_stock_values.append([_num_value(round(frozen_revenue_stock - frozen_cost_stock, 2))])

            frozen_profit_transit_values.append([_num_value(round(frozen_revenue_transit - frozen_cost_transit, 2))])

            cost_on_day = _member_cost_for_day(info, spec["date"])
            member_finance = finance_totals_by_nm_day.get((int(info["nm_id"]), day_key), {})
            commission_total_member = float(member_finance.get("wb_commission_rub") or 0.0) + float(member_finance.get("acquiring_rub") or 0.0)
            logistics_total_member = float(member_finance.get("logistics_to_rub") or 0.0) + float(member_finance.get("logistics_back_rub") or 0.0)
            revenue_after_spp = buyout_sum
            buyout_cost_total_member = buyout_count * float(cost_on_day or 0.0)
            tax_rub = revenue_after_spp * tax_rate if revenue_after_spp > 0 and tax_rate > 0 else 0.0
            ads_total_member = ad_spend + float(storage_external_rub or 0.0)
            storage_total_member = float(member_finance.get("paid_storage_rub") or 0.0)
            acceptance_total_member = float(member_finance.get("paid_acceptance_rub") or 0.0)
            profit_day_num = None
            roi_day_num = None
            if buyout_count > 0:
                profit_day_num = (
                    revenue_after_spp
                    - buyout_cost_total_member
                    - commission_total_member
                    - logistics_total_member
                    - storage_total_member
                    - acceptance_total_member
                    - tax_rub
                    - ads_total_member
                )
                if buyout_cost_total_member > 0:
                    roi_day_num = (profit_day_num / buyout_cost_total_member) * 100.0

            roi_day_values.append([_num_value(roi_day_num)])
            profit_day_values.append([_num_value(profit_day_num)])
            plan_qty_values.append([_num_value(plan_qty_num)])
            plan_rub_values.append([
                _num_value(round(plan_qty_num * avg_price_after_member, 2))
                if plan_qty_num is not None and avg_price_after_member > 0
                else "-"
            ])

        if selected_group and fast_values_only:
            _set_summary_value("artificial_qty", col_idx, _num_value(artificial_qty_total, 6))
            _set_summary_value("organic_qty", col_idx, _num_value(organic_qty_total, 6))
            _set_summary_value("artificial_rub", col_idx, _num_value(artificial_rub_total))
            _set_summary_value("organic_rub", col_idx, _num_value(organic_rub_total))

        _set_detail_column("plan_qty", col_idx, plan_qty_values)
        _set_detail_column("plan_rub", col_idx, plan_rub_values)
        _set_detail_column("artificial_qty", col_idx, artificial_qty_values)
        _set_detail_column("organic_qty", col_idx, organic_qty_values)
        _set_detail_column("artificial_rub", col_idx, artificial_rub_values)
        _set_detail_column("organic_rub", col_idx, organic_rub_values)
        _set_detail_column("carts_qty", col_idx, carts_values)
        _set_detail_column("drr_orders_detail", col_idx, drr_orders_detail_values)
        _set_detail_column("drr_buyouts", col_idx, drr_buyouts_values)
        _set_detail_column("ad_spend", col_idx, ad_spend_values)
        _set_detail_column("ad_bid", col_idx, ad_bid_values)
        _set_detail_column("ad_views", col_idx, ad_views_values)
        _set_detail_column("ad_clicks", col_idx, ad_clicks_values)
        _set_detail_column("ad_baskets", col_idx, ad_baskets_values)
        _set_detail_column("ad_orders", col_idx, ad_orders_values)
        _set_detail_column("buyouts_qty", col_idx, buyouts_qty_values)
        _set_detail_column("buyouts_rub", col_idx, buyouts_rub_values)
        _set_detail_column("frozen_cost_stock", col_idx, frozen_cost_stock_values)
        _set_detail_column("frozen_cost_transit", col_idx, frozen_cost_transit_values)
        _set_detail_column("frozen_revenue_stock", col_idx, frozen_revenue_stock_values)
        _set_detail_column("frozen_revenue_transit", col_idx, frozen_revenue_transit_values)
        _set_detail_column("frozen_profit_stock", col_idx, frozen_profit_stock_values)
        _set_detail_column("frozen_profit_transit", col_idx, frozen_profit_transit_values)
        _set_detail_column("roi_day", col_idx, roi_day_values)
        _set_detail_column("profit_day", col_idx, profit_day_values)


        warehouse_values = []

        for warehouse_name in warehouse_names:

            if not selected_group:

                warehouse_values.append([""])

            elif warehouse_name == "-":

                warehouse_values.append(['="-"'])

            else:

                warehouse_values.append([[day_metrics.warehouse_named_qty.get(warehouse_name, 0)]][0])

        for row_idx, row_values in enumerate(warehouse_values):
            warehouse_matrix[row_idx][col_idx] = row_values[0] if row_values else ""

    day_col_indices = [col_idx for col_idx, _ in day_specs]
    day_segments: list[tuple[int, int]] = []
    if day_col_indices:
        seg_start = day_col_indices[0]
        prev_idx = day_col_indices[0]
        for col_idx in day_col_indices[1:]:
            if col_idx == prev_idx + 1:
                prev_idx = col_idx
                continue
            day_segments.append((seg_start, prev_idx))
            seg_start = prev_idx = col_idx
        day_segments.append((seg_start, prev_idx))

    def _has_any_value(matrix_values: list[list[Any]]) -> bool:
        for row in matrix_values:
            for cell in row:
                if cell not in ("", None):
                    return True
        return False

    def _segment_override_ranges(start_row: int, end_row: int, values: list[list[Any]]) -> list[dict[str, Any]]:
        if not _has_any_value(values):
            return []

        if not fast_values_only:
            return [{
                "range": f"'РНП по склейке'!{first_col}{start_row}:{last_col}{end_row}",
                "values": values,
            }]

        segmented: list[dict[str, Any]] = []
        for seg_start_idx, seg_end_idx in day_segments:
            seg_start_col = column_specs[seg_start_idx]["col"]
            seg_end_col = column_specs[seg_end_idx]["col"]
            seg_values = [
                row[seg_start_idx:seg_end_idx + 1]
                for row in values
            ]
            if not _has_any_value(seg_values):
                continue
            segmented.append({
                "range": f"'РНП по склейке'!{seg_start_col}{start_row}:{seg_end_col}{end_row}",
                "values": seg_values,
            })
        return segmented

    db_override_data: list[dict[str, Any]] = []
    for row_key in summary_row_keys:
        row_num = row_by_key[row_key]
        db_override_data.extend(_segment_override_ranges(
            row_num,
            row_num,
            summary_matrix_by_key[row_key],
        ))
    db_override_data.extend(_segment_override_ranges(
        row_by_key["days_to_oos"],
        row_by_key["days_to_oos"],
        days_to_oos_matrix,
    ))
    for detail_key in detail_block_keys:
        start_row, end_row = detail_ranges[detail_key]
        db_override_data.extend(_segment_override_ranges(
            start_row,
            end_row,
            detail_matrix_by_key[detail_key],
        ))
    db_override_data.extend(_segment_override_ranges(
        row_by_key['warehouse_1'],
        row_by_key[f'warehouse_{len(warehouse_names)}'],
        warehouse_matrix,
    ))


    if db_override_data:

        formula_override_data: list[dict[str, Any]] = []
        raw_override_data: list[dict[str, Any]] = []
        for item in db_override_data:
            values = item.get("values", [])
            has_formula = any(
                isinstance(cell, str) and cell.startswith("=")
                for row in values
                for cell in row
            )
            if has_formula:
                formula_override_data.append(item)
            else:
                raw_override_data.append(item)

        if formula_override_data:

            for item in formula_override_data:
                item["values"] = [
                    [
                        _localize_formula_number_literals(cell)
                        if isinstance(cell, str) and cell.startswith("=")
                        else cell
                        for cell in row
                    ]
                    for row in item.get("values", [])
                ]

            if not fast_values_only:
                # Will be merged with spark_data + cd_data below
                pass
            else:
                # Fast path writes the full formula matrix first, then
                # explicit day-cell overrides and finally re-applies week
                # formulas below.
                pass
    else:
        raw_override_data = []
        formula_override_data = []

    async def _apply_cluster_minimal_formatting() -> None:
        current_week_col_indices = {
            _col_to_index(spec["col"]) - 1
            for spec in column_specs
            if spec["kind"] == "week"
        }
        requests: list[dict[str, Any]] = []
        week_fill = _rgb(182, 215, 168)
        white_bg = {"backgroundColor": {"red": 1, "green": 1, "blue": 1}}
        week_bg = {"backgroundColor": week_fill}
        text_fmt = {"numberFormat": {"type": "TEXT", "pattern": "@"}}
        header_date_cells: list[dict[str, Any]] = []
        header_dow_cells: list[dict[str, Any]] = []
        for spec in column_specs:
            if spec["kind"] == "week":
                header_date_cells.append({
                    "userEnteredValue": {
                        "stringValue": f'{spec["start_date"].strftime("%d.%m")}-{spec["end_date"].strftime("%d.%m")}'
                    },
                    "userEnteredFormat": {**week_bg, **text_fmt},
                })
                header_dow_cells.append({
                    "userEnteredValue": {"stringValue": "неделя"},
                    "userEnteredFormat": {**week_bg, **text_fmt},
                })
                continue

            header_date_cells.append({
                "userEnteredValue": {"stringValue": spec["date"].strftime("%d.%m.%Y")},
                "userEnteredFormat": {**white_bg, **text_fmt},
            })
            header_dow_cells.append({
                "userEnteredValue": {"stringValue": weekday_names[spec["date"].weekday()]},
                "userEnteredFormat": {**white_bg, **text_fmt},
            })

        requests.append({
            "updateCells": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 3,
                    "endRowIndex": 5,
                    "startColumnIndex": DATE_START - 1,
                    "endColumnIndex": last_col_idx,
                },
                "rows": [
                    {"values": header_date_cells},
                    {"values": header_dow_cells},
                ],
                "fields": "userEnteredValue,userEnteredFormat.backgroundColor,userEnteredFormat.numberFormat",
            }
        })
        selector_validation_range = {
            "sheetId": sheet_id,
            "startRowIndex": 0,
            "endRowIndex": 1,
            "startColumnIndex": 0,
            "endColumnIndex": 1,
        }
        requests.append({
            "setDataValidation": {
                "range": selector_validation_range,
                "rule": {
                    "condition": {
                        "type": "ONE_OF_RANGE",
                        "values": [
                            {"userEnteredValue": "='_Технический'!$A$4:$A$500"}
                        ],
                    },
                    "inputMessage": "Выберите склейку из списка или введите новую, если она только что появилась в 'Мои товары'.",
                    "strict": False,
                    "showCustomUi": True,
                },
            }
        })

        next_new_col_idx = existing_last_used_col_idx + 1
        if next_new_col_idx < last_col_idx:
            requests.append({
                "copyPaste": {
                    "source": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "endRowIndex": CLUSTER_TARGET_ROW_COUNT,
                        "startColumnIndex": DATE_START - 1,
                        "endColumnIndex": DATE_START,
                    },
                    "destination": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "endRowIndex": CLUSTER_TARGET_ROW_COUNT,
                        "startColumnIndex": next_new_col_idx,
                        "endColumnIndex": last_col_idx,
                    },
                    "pasteType": "PASTE_FORMAT",
                    "pasteOrientation": "NORMAL",
                }
            })

        marketing_money_rows = [
            row_by_key["should_spend"],
            row_by_key["marketing_diff"],
        ]
        for spec in week_specs:
            week_col_idx = _col_to_index(spec["col"]) - 1
            for row_num in marketing_money_rows:
                requests.append({
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": row_num - 1,
                            "endRowIndex": row_num,
                            "startColumnIndex": week_col_idx,
                            "endColumnIndex": week_col_idx + 1,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {
                                    "type": "NUMBER",
                                    "pattern": "0.00",
                                }
                            }
                        },
                        "fields": "userEnteredFormat.numberFormat",
                    }
                })

        cols_to_unstyle = sorted(existing_week_col_indices - current_week_col_indices)
        cols_to_green = sorted(current_week_col_indices)

        for col_idx in cols_to_unstyle:
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 3,
                        "endRowIndex": total_rows,
                        "startColumnIndex": col_idx,
                        "endColumnIndex": col_idx + 1,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 1, "green": 1, "blue": 1},
                        }
                    },
                    "fields": "userEnteredFormat.backgroundColor",
                }
            })

        for col_idx in cols_to_green:
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 3,
                        "endRowIndex": total_rows,
                        "startColumnIndex": col_idx,
                        "endColumnIndex": col_idx + 1,
                    },
                    "cell": {"userEnteredFormat": {"backgroundColor": week_fill}},
                    "fields": "userEnteredFormat.backgroundColor",
                }
            })

        percent_like_row_ranges = [
            (row_by_key["conv_cart"], row_by_key["conv_cart"]),
            (row_by_key["conv_order"], row_by_key["conv_order"]),
            (row_by_key["spp_pct"], row_by_key["spp_pct"]),
            (row_by_key["buyout_pct"], row_by_key["buyout_pct"]),
            (row_by_key["marketing_pct"], row_by_key["marketing_pct"]),
            (row_by_key["roi_day"], detail_ranges["roi_day"][1]),
            (237, 330),
        ]
        percent_like_fmt = {
            "numberFormat": {"type": "NUMBER", "pattern": '0.00"%"'},
        }
        for start_row_num, end_row_num in percent_like_row_ranges:
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row_num - 1,
                        "endRowIndex": end_row_num,
                        "startColumnIndex": 2,
                        "endColumnIndex": last_col_idx,
                    },
                    "cell": {"userEnteredFormat": percent_like_fmt},
                    "fields": "userEnteredFormat.numberFormat",
                }
            })

        money_like_row_ranges = [
            (row_by_key["commission_avg"], row_by_key["logistics_total"]),
        ]
        money_like_fmt = {
            "numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"},
        }
        for start_row_num, end_row_num in money_like_row_ranges:
            requests.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": start_row_num - 1,
                        "endRowIndex": end_row_num,
                        "startColumnIndex": 2,
                        "endColumnIndex": last_col_idx,
                    },
                    "cell": {"userEnteredFormat": money_like_fmt},
                    "fields": "userEnteredFormat.numberFormat",
                }
            })

        if requests:
            await self._run_sync(
                self._svc.spreadsheets().batchUpdate(
                    spreadsheetId=sid,
                    body={"requests": requests},
                ).execute
            )

    cd_data: list[dict[str, Any]] = []
    spark_data: list[dict[str, Any]] = []
    marketing_pct_fast_data: list[dict[str, Any]] = []
    should_spend_fast_data: list[dict[str, Any]] = []

    avg_like_rows = {row_by_key[key] for key in avg_like_keys}
    d_only_average_rows = set()
    for start_row, end_row in (
        (228, 229),
        (231, 233),
        (235, 235),
        (237, 330),
        (364, 393),
        (456, 487),
        (488, 517),
        (582, 613),
    ):
        d_only_average_rows.update(range(start_row, end_row + 1))
    d_only_average_rows.update({
        row_by_key["buyout_pct"],
        row_by_key["marketing_pct"],
        row_by_key["cost_sum"],
        row_by_key["fbs_stock"],
        row_by_key["days_to_oos"],
    })
    d_only_average_rows.update(range(row_by_key["roi_day"], detail_ranges["roi_day"][1] + 1))
    d_only_average_rows.update(range(row_by_key["avg_profit_per_sale"], row_by_key["avg_profit_per_sale"] + 1))

    sum_and_average_rows = {
        row_by_key["ad_bid"],
        row_by_key["commission_avg"],
        row_by_key["commission_pct"],
        row_by_key["commission_rub"],
        row_by_key["logistics_to"],
        row_by_key["logistics_back"],
        row_by_key["logistics_total"],
    }

    c_suppressed_rows = {
        *range(710, 732),
        *range(733, 736),
        *range(739, 741),
        771,
        *range(803, 805),
        867,
        868,
        899,
    }

    d_average_only_rows = {
        row_by_key["capitalization"],
        row_by_key["frozen_money"],
    }

    no_summary_rows = section_rows | {

        row_by_key["blank_1"], row_by_key["blank_2"],
        *removed_cluster_rows,

    }


    for row_num in range(DATA_START_ROW, total_rows + 1):

        label = entries[row_num - DATA_START_ROW]["label"]
        row_type = entries[row_num - DATA_START_ROW]["type"]

        if (
            (not fast_values_only or layout_changed)
            and row_num not in removed_cluster_rows
            and label
            and row_type not in {"section", "blank", "empty"}
        ):

            spark_formula = (

                f'=IF($A$1="";"";IFERROR(SPARKLINE({_row_block_expr(row_num)};'

                f'{{"charttype"\\"column";"color"\\"#2F6BFF";"highcolor"\\"#0B5394";"lowcolor"\\"#9AA0A6";"empty"\\"zero";"nan"\\"convert";"ymin"\\0;"axis"\\TRUE;"axiscolor"\\"#BDBDBD"}});"")'

                f')'

            )

            spark_data.append({

                "range": f"'РНП по склейке'!B{row_num}",

                "values": [[spark_formula]],

            })

        if row_num in no_summary_rows or not label:

            continue

        cd_data.append({
            "range": f"'РНП по склейке'!C{row_num}:D{row_num}",
            "values": [["", ""]],
        })

    if fast_values_only and day_segments:
        marketing_pct_row_num = row_by_key["marketing_pct"]
        should_spend_row_num = row_by_key["should_spend"]
        for seg_start_idx, seg_end_idx in day_segments:
            seg_start_col = column_specs[seg_start_idx]["col"]
            seg_end_col = column_specs[seg_end_idx]["col"]
            seg_values = [[
                (
                    planning_marketing_pct_by_day.get(column_specs[col_idx]["date"].isoformat())
                    if planning_marketing_pct_by_day.get(column_specs[col_idx]["date"].isoformat()) is not None
                    else "-"
                )
                for col_idx in range(seg_start_idx, seg_end_idx + 1)
            ]]
            marketing_pct_fast_data.append({
                "range": f"'РНП по склейке'!{seg_start_col}{marketing_pct_row_num}:{seg_end_col}{marketing_pct_row_num}",
                "values": seg_values,
            })
            should_spend_values = [[
                (
                    planning_marketing_amount_by_day.get(column_specs[col_idx]["date"].isoformat())
                    if planning_marketing_amount_by_day.get(column_specs[col_idx]["date"].isoformat()) is not None
                    else "-"
                )
                for col_idx in range(seg_start_idx, seg_end_idx + 1)
            ]]
            should_spend_fast_data.append({
                "range": f"'РНП по склейке'!{seg_start_col}{should_spend_row_num}:{seg_end_col}{should_spend_row_num}",
                "values": should_spend_values,
            })

    def _cluster_day_numeric_filter_expr(row_num: int, *, exclude_zero: bool = False) -> str:
        row_range = f"{_col(DATE_START)}{row_num}:{last_col}{row_num}"
        filters = [
            f'{_col(DATE_START)}$5:{last_col}$5<>"неделя"',
            f"ISNUMBER({row_range})",
        ]
        if exclude_zero:
            filters.append(f"{row_range}<>0")
        return f'FILTER({row_range};{";".join(filters)})'

    def _cluster_cd_sum_formula(row_num: int) -> str:
        expr = _cluster_day_numeric_filter_expr(row_num)
        return _localize_formula_number_literals(
            f'=IF($A$1="";"";IFERROR(SUM({expr});"-"))'
        )

    def _cluster_cd_avg_formula(row_num: int, *, exclude_zero: bool) -> str:
        expr = _cluster_day_numeric_filter_expr(row_num, exclude_zero=exclude_zero)
        return _localize_formula_number_literals(
            f'=IF($A$1="";"";IFERROR(AVERAGE({expr});"-"))'
        )

    def _build_cluster_week_formula_data() -> list[dict[str, Any]]:
        if not week_specs:
            return []

        update_data: list[dict[str, Any]] = []
        for spec in week_specs:
            col_values = [[_cluster_week_formula(spec, row_num)] for row_num in range(DATA_START_ROW, total_rows + 1)]
            update_data.append({
                "range": f"'РНП по склейке'!{spec['col']}{DATA_START_ROW}:{spec['col']}{total_rows}",
                "values": col_values,
            })
        return update_data

    def _build_cluster_cd_formula_data() -> list[dict[str, Any]]:
        update_data: list[dict[str, Any]] = []
        for row_num in range(DATA_START_ROW, total_rows + 1):
            label = entries[row_num - DATA_START_ROW]["label"]
            if row_num in no_summary_rows or not label:
                continue

            total_value: Any = ""
            one_order_value: Any = "-"

            if row_num in d_only_average_rows:
                total_value = ""
                one_order_value = _cluster_cd_avg_formula(row_num, exclude_zero=True)
            elif row_num in d_average_only_rows:
                total_value = ""
                one_order_value = _cluster_cd_avg_formula(row_num, exclude_zero=False)
            elif row_num in sum_and_average_rows:
                total_value = _cluster_cd_sum_formula(row_num)
                one_order_value = _cluster_cd_avg_formula(row_num, exclude_zero=True)
            elif row_num in avg_like_rows:
                total_value = _cluster_cd_avg_formula(row_num, exclude_zero=True)
                one_order_value = "-"
            else:
                total_value = _cluster_cd_sum_formula(row_num)
                one_order_value = _cluster_cd_avg_formula(row_num, exclude_zero=False)

            if row_num == row_by_key["marketing_pct"] or row_num == row_by_key["cost_sum"]:
                total_value = ""
                one_order_value = _cluster_cd_avg_formula(row_num, exclude_zero=True)
            if row_num == row_by_key["fbs_stock"]:
                total_value = ""
                one_order_value = _cluster_cd_avg_formula(row_num, exclude_zero=False)
            if row_num in c_suppressed_rows:
                total_value = ""
                one_order_value = _cluster_cd_avg_formula(row_num, exclude_zero=False)

            update_data.append({
                "range": f"'РНП по склейке'!C{row_num}:D{row_num}",
                "values": [[total_value, one_order_value]],
            })
        return update_data

    if fast_values_only:
        await _write_formula_matrix_in_chunks()
        week_formula_data = _build_cluster_week_formula_data()
        cd_formula_data = _build_cluster_cd_formula_data()
        combined_user_entered = (
            tech_helper_formulas
            + cluster_header_data
            + raw_override_data
            + formula_override_data
            + spark_data
            + marketing_pct_fast_data
            + should_spend_fast_data
            + detail_label_data
            + section_blank_data
            + week_formula_data
            + cd_formula_data
            + removed_cluster_row_clear_data
        )
        if combined_user_entered:
            await _batch_update_values_in_chunks(
                combined_user_entered,
                value_input_option="USER_ENTERED",
            )
        if layout_changed or not skip_formatting:
            await _apply_cluster_minimal_formatting()
        logger.success(f"РНП по склейке: fast values ready ({n_days} date columns, {len(selected_members)} members)")
        return

    await _write_formula_matrix_in_chunks()
    week_formula_data = _build_cluster_week_formula_data()
    cd_formula_data = _build_cluster_cd_formula_data()
    combined_user_entered = (
        tech_helper_formulas
        + cluster_header_data
        + raw_override_data
        + formula_override_data
        + spark_data
        + detail_label_data
        + section_blank_data
        + week_formula_data
        + cd_formula_data
        + removed_cluster_row_clear_data
    )
    if combined_user_entered:
        await _batch_update_values_in_chunks(
            combined_user_entered,
            value_input_option="USER_ENTERED",
        )
    if not spark_data:
        await _batch_update_values_in_chunks(
            removed_cluster_row_clear_data,
            value_input_option="USER_ENTERED",
        )
    if not skip_formatting:
        await _apply_cluster_minimal_formatting()
    logger.success(f"РНП по склейке: values ready ({n_days} date columns, {len(entries)} metric rows)")
    return
