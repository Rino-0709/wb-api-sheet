from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select

from database.models import ManualInputValue
from database.session import get_session
from services.storage.ad_campaigns_db import AdCampaignsDbService
from services.storage.feedbacks_db import FeedbacksDbService
from services.storage.finance_db import FinanceDbService
from services.storage.funnel_db import FunnelDbService
from services.storage.nm_cost_history_db import NmCostHistoryService
from services.storage.warehouses_db import WarehousesDbService


TOTAL_WAREHOUSE_NAME = "Всего находится на складах"
TO_CUSTOMER_WAREHOUSE_NAME = "В пути до получателей"
RETURN_WAREHOUSE_NAME = "В пути возвраты на склад WB"
FBS_WAREHOUSE_NAME = "FBS (свой склад)"


@dataclass
class RnpSkuDayMetrics:
    order_count: int = 0
    order_sum: float = 0.0
    cart_count: int = 0
    open_count: int = 0
    buyout_count: int = 0
    buyout_sum: float = 0.0
    buyout_pct_avg: float | None = None
    latest_price_no_spp: float | None = None
    latest_spp_pct: float | None = None
    latest_price_with_spp: float | None = None
    latest_feedback_rating: float | None = None
    avg_last_10_feedback_rating: float | None = None
    ad_spend_total: float = 0.0
    ad_spend_manual: float = 0.0
    ad_spend_unified: float = 0.0
    ad_avg_cpm_total: float | None = None
    ad_avg_cpm_manual: float | None = None
    ad_avg_cpm_unified: float | None = None
    ad_views_total: int = 0
    ad_views_manual: int = 0
    ad_views_unified: int = 0
    ad_clicks_total: int = 0
    ad_clicks_manual: int = 0
    ad_clicks_unified: int = 0
    ad_atbs_total: int = 0
    ad_atbs_manual: int = 0
    ad_atbs_unified: int = 0
    ad_orders_total: int = 0
    ad_orders_manual: int = 0
    ad_orders_unified: int = 0
    has_ad_data: bool = False
    warehouse_has_data: bool = False
    warehouse_total_qty: int = 0
    warehouse_named_qty: dict[str, int] = field(default_factory=dict)
    warehouse_to_customer_qty: int = 0
    warehouse_return_qty: int = 0
    fbs_qty: int = 0
    warehouse_sizes_count: int = 0
    capital_total: float | None = None
    capital_frozen: float | None = None
    cost_on_day: float | None = None  # row 117 — себестоимость на этот день из nm_cost_history
    marketing_share: float | None = None  # row 114 — % маркетинга от заказов руб
    logistics_to_customer_rub: float = 0.0  # row 121 — доставка к клиенту из finance.deliveryService
    logistics_return_rub: float = 0.0  # row 122 — доставка от клиента из finance.deliveryService
    wb_commission_rub: float = 0.0  # total WB commission from finance for the day
    acquiring_rub: float = 0.0  # total acquiring fee from finance for the day
    paid_storage_rub: float = 0.0  # total storage from finance for the day
    paid_acceptance_rub: float = 0.0  # total acceptance from finance for the day
    revenue_after_spp_rub: float = 0.0  # actual buyout revenue reported by WB
    external_ad_spend_rub: float = 0.0  # server-side copy of row 110
    tax_rate: float | None = None  # decimal, e.g. 0.07
    tax_rub: float = 0.0
    roi_pct: float | None = None  # decimal, e.g. 0.25 => 25%
    avg_profit_per_sale_rub: float | None = None
    profit_day_rub: float | None = None


class RnpSkuMetricsService:
    async def build_metrics(
        self,
        spreadsheet_id: str,
        nm_id: int,
        vendor_code: str,
        date_from: date,
        date_to: date,
        unit_cost_by_day: dict[date, float] | None = None,
    ) -> dict[str, RnpSkuDayMetrics]:
        metrics = {
            (date_from + timedelta(days=offset)).isoformat(): RnpSkuDayMetrics()
            for offset in range((date_to - date_from).days + 1)
        }
        if nm_id <= 0:
            return metrics

        funnel_rows = await FunnelDbService().get_rows_upto_nm(spreadsheet_id, nm_id, date_to)
        ad_db = AdCampaignsDbService()
        ad_rows = await ad_db.get_rows_for_nm(spreadsheet_id, nm_id, date_from, date_to)
        successful_ad_dates = await ad_db.get_successful_dates(
            spreadsheet_id,
            date_from,
            date_to,
        )
        warehouses_db = WarehousesDbService()
        warehouse_rows = await warehouses_db.get_rows_for_nm(
            spreadsheet_id,
            nm_id,
            date_to=date_to,
        )
        warehouse_snapshot_dates = await warehouses_db.get_snapshot_dates(
            spreadsheet_id,
            date_to=date_to,
        )
        finance_rows = await FinanceDbService().get_rows_for_nm(
            spreadsheet_id,
            nm_id,
            date_from,
            date_to,
        )
        feedback_rows = await FeedbacksDbService().get_rows_for_nm(spreadsheet_id, nm_id)
        tax_rate = await _load_operations_tax_rate(spreadsheet_id)
        external_ads_by_day = await _load_external_ads_by_day(
            spreadsheet_id=spreadsheet_id,
            vendor_code=vendor_code,
            date_from=date_from,
            date_to=date_to,
        )

        # RNP SKU represents a whole vendor article across all sizes. Use the
        # per-day historical average from "Мои товары" when available, so rows
        # 117/124:126 respect cost changes over time.
        unit_cost_by_day = unit_cost_by_day or {}
        if unit_cost_by_day:
            for offset in range((date_to - date_from).days + 1):
                day = date_from + timedelta(days=offset)
                cost = unit_cost_by_day.get(day)
                if cost is not None:
                    metrics[day.isoformat()].cost_on_day = float(cost)
        else:
            cost_by_day = await NmCostHistoryService().get_costs_for_period(
                spreadsheet_id=spreadsheet_id,
                nm_ids=[nm_id],
                date_from=date_from,
                date_to=date_to,
            )
            for offset in range((date_to - date_from).days + 1):
                day = date_from + timedelta(days=offset)
                day_key = day.isoformat()
                cost = cost_by_day.get((nm_id, day))
                if cost is not None:
                    metrics[day_key].cost_on_day = float(cost)

        latest_price_no_spp: float | None = None
        latest_spp_pct: float | None = None
        latest_price_with_spp: float | None = None
        latest_feedback_rating: float | None = None
        feedback_values = [
            int(row.get("productValuation") or 0)
            for row in feedback_rows
            if int(row.get("nmId") or 0) == nm_id and int(row.get("productValuation") or 0) > 0
        ][:10]
        avg_last_10_feedback_rating = (
            round(sum(feedback_values) / len(feedback_values), 2) if feedback_values else None
        )

        cpm_acc: dict[str, list[float]] = {key: [] for key in metrics}
        cpm_acc_manual: dict[str, list[float]] = {key: [] for key in metrics}
        cpm_acc_unified: dict[str, list[float]] = {key: [] for key in metrics}
        funnel_buyouts: dict[str, RnpSkuDayMetrics] = {key: RnpSkuDayMetrics() for key in metrics}

        for day_key in successful_ad_dates:
            day = metrics.get(day_key)
            if day is not None:
                day.has_ad_data = True

        for row in funnel_rows:
            if row.nm_id != nm_id:
                continue

            if row.order_count > 0:
                latest_price_no_spp = round(float(row.order_sum or 0.0) / float(row.order_count), 2)
            if row.spp_price > 0:
                latest_price_with_spp = round(float(row.spp_price), 2)
                latest_spp_pct = round(float(row.spp_discount or 0.0), 2)
            if row.feedback_rating > 0:
                latest_feedback_rating = round(float(row.feedback_rating), 2)

            day = metrics.get(row.date)
            if day is None:
                continue

            day.order_count += int(row.order_count or 0)
            day.order_sum += float(row.order_sum or 0.0)
            day.cart_count += int(row.cart_count or 0)
            day.open_count += int(row.open_count or 0)
            funnel_buyouts[row.date].buyout_count += int(row.buyout_count or 0)
            funnel_buyouts[row.date].buyout_sum += float(row.buyout_sum or 0.0)
            day.latest_price_no_spp = latest_price_no_spp
            day.latest_spp_pct = latest_spp_pct
            day.latest_price_with_spp = latest_price_with_spp
            day.latest_feedback_rating = latest_feedback_rating
            day.avg_last_10_feedback_rating = avg_last_10_feedback_rating

        for row in ad_rows:
            if row.nm_id != nm_id:
                continue
            day = metrics.get(row.date)
            if day is None:
                continue
            spend = float(row.spend or 0.0)
            views = int(row.views or 0)
            clicks = int(row.clicks or 0)
            atbs = int(row.atbs or 0)
            orders = int(row.shks or 0)
            cpm = float(row.cpm or 0.0)
            bid_type = (row.advert_type or "").strip().lower()

            day.ad_spend_total += spend
            day.ad_views_total += views
            day.ad_clicks_total += clicks
            day.ad_atbs_total += atbs
            day.ad_orders_total += orders
            cpm_acc[row.date].append(cpm)

            if bid_type == "manual":
                day.ad_spend_manual += spend
                day.ad_views_manual += views
                day.ad_clicks_manual += clicks
                day.ad_atbs_manual += atbs
                day.ad_orders_manual += orders
                cpm_acc_manual[row.date].append(cpm)
            elif bid_type == "unified":
                day.ad_spend_unified += spend
                day.ad_views_unified += views
                day.ad_clicks_unified += clicks
                day.ad_atbs_unified += atbs
                day.ad_orders_unified += orders
                cpm_acc_unified[row.date].append(cpm)

        warehouse_rows_by_day: dict[str, list[dict]] = {}
        for row in warehouse_rows:
            day_key = str(row.get("reportDate") or "").strip()
            warehouse_rows_by_day.setdefault(day_key, []).append(row)

        rows_by_visible_day = _warehouse_rows_by_visible_day(
            warehouse_rows_by_day,
            warehouse_snapshot_dates,
            {date.fromisoformat(day_key) for day_key in metrics},
        )
        for day_key, day in metrics.items():
            _apply_warehouse_rows(day, rows_by_visible_day[day_key], nm_id)

        for row in finance_rows:
            day_key = str(row.get("rrDate") or "").strip()
            day = metrics.get(day_key)
            if day is None:
                continue
            delivery_service = float(row.get("deliveryService") or 0.0)
            delivery_amount = float(row.get("deliveryAmount") or 0.0)
            return_amount = float(row.get("returnAmount") or 0.0)
            wb_commission = float(row.get("vw") or 0.0) + float(row.get("vwNds") or 0.0)
            acquiring = float(row.get("acquiringFee") or 0.0)
            paid_storage = float(row.get("paidStorage") or 0.0)
            paid_acceptance = float(row.get("paidAcceptance") or 0.0)
            # deliveryService carries the money, while deliveryAmount /
            # returnAmount tell us whether the row belongs to the "to
            # customer" or "from customer" bucket. rebillLogisticCost is a
            # separate reimbursement line and must not be treated as reverse
            # logistics in rows 121:123.
            if delivery_service:
                if delivery_amount > 0 and return_amount <= 0:
                    day.logistics_to_customer_rub += delivery_service
                elif return_amount > 0 and delivery_amount <= 0:
                    day.logistics_return_rub += delivery_service
                elif delivery_amount > 0 and return_amount > 0:
                    total_amount = delivery_amount + return_amount
                    day.logistics_to_customer_rub += delivery_service * (delivery_amount / total_amount)
                    day.logistics_return_rub += delivery_service * (return_amount / total_amount)
                else:
                    # Legacy rows fetched before deliveryAmount/returnAmount
                    # were persisted. Keep them in the old single bucket
                    # instead of silently dropping logistics.
                    day.logistics_to_customer_rub += delivery_service
            day.wb_commission_rub += wb_commission
            day.acquiring_rub += acquiring
            day.paid_storage_rub += paid_storage
            day.paid_acceptance_rub += paid_acceptance

        for day_key, day in metrics.items():
            # Always source buyouts from the funnel snapshot — they are
            # attributed to the order date and gradually fill in as
            # customers pick up their orders.
            funnel_day = funnel_buyouts.get(day_key)
            day.buyout_count = int(funnel_day.buyout_count if funnel_day else 0)
            day.buyout_sum = float(funnel_day.buyout_sum if funnel_day else 0.0)
            day.buyout_pct_avg = round(day.buyout_count / day.order_count * 100, 2) if day.order_count > 0 else None
            day.order_sum = round(day.order_sum, 2)
            day.buyout_sum = round(day.buyout_sum, 2)
            day.ad_spend_total = round(day.ad_spend_total, 2)
            day.ad_spend_manual = round(day.ad_spend_manual, 2)
            day.ad_spend_unified = round(day.ad_spend_unified, 2)
            day.logistics_to_customer_rub = abs(round(day.logistics_to_customer_rub, 2))
            day.logistics_return_rub = abs(round(day.logistics_return_rub, 2))
            day.wb_commission_rub = abs(round(day.wb_commission_rub, 2))
            day.acquiring_rub = abs(round(day.acquiring_rub, 2))
            day.paid_storage_rub = abs(round(day.paid_storage_rub, 2))
            day.paid_acceptance_rub = abs(round(day.paid_acceptance_rub, 2))
            day.external_ad_spend_rub = round(float(external_ads_by_day.get(day_key, 0.0)), 2)
            day.tax_rate = tax_rate

            if day.latest_price_with_spp is not None:
                day.latest_price_with_spp = round(float(day.latest_price_with_spp), 2)

            # buyoutSum is WB's actual revenue for the day's buyouts. The
            # latest price snapshot can differ from the historical sale price.
            day.revenue_after_spp_rub = round(float(day.buyout_sum or 0.0), 2)

            if day.tax_rate and day.revenue_after_spp_rub > 0:
                day.tax_rub = round(day.revenue_after_spp_rub * day.tax_rate, 2)

            total_ads = float(day.ad_spend_total or 0.0) + float(day.external_ad_spend_rub or 0.0)
            unit_cost_total = float(day.cost_on_day or 0.0) * float(day.buyout_count or 0)
            profit_before_roi = (
                day.revenue_after_spp_rub
                - unit_cost_total
                - day.wb_commission_rub
                - day.acquiring_rub
                - day.logistics_to_customer_rub
                - day.logistics_return_rub
                - day.paid_storage_rub
                - day.paid_acceptance_rub
                - day.tax_rub
                - total_ads
            )
            has_financial_activity = any(
                abs(float(value or 0.0)) > 0
                for value in (
                    day.revenue_after_spp_rub,
                    unit_cost_total,
                    day.wb_commission_rub,
                    day.acquiring_rub,
                    day.logistics_to_customer_rub,
                    day.logistics_return_rub,
                    day.paid_storage_rub,
                    day.paid_acceptance_rub,
                    day.tax_rub,
                    total_ads,
                )
            )
            if has_financial_activity:
                day.profit_day_rub = round(profit_before_roi, 2)
                if day.buyout_count > 0:
                    day.avg_profit_per_sale_rub = round(profit_before_roi / float(day.buyout_count), 6)
                roi_base = 0.0
                if unit_cost_total > 0:
                    roi_base = unit_cost_total
                elif float(day.cost_on_day or 0.0) > 0:
                    roi_base = float(day.cost_on_day or 0.0)
                if roi_base > 0:
                    day.roi_pct = round(profit_before_roi / roi_base, 6)

            if cpm_acc[day_key]:
                day.ad_avg_cpm_total = round(sum(cpm_acc[day_key]) / len(cpm_acc[day_key]), 2)
            if cpm_acc_manual[day_key]:
                day.ad_avg_cpm_manual = round(sum(cpm_acc_manual[day_key]) / len(cpm_acc_manual[day_key]), 2)
            if cpm_acc_unified[day_key]:
                day.ad_avg_cpm_unified = round(sum(cpm_acc_unified[day_key]) / len(cpm_acc_unified[day_key]), 2)

            size_keys = [key for key in day.warehouse_named_qty if key.startswith("__size__:")]
            day.warehouse_sizes_count = len(size_keys)
            for key in size_keys:
                day.warehouse_named_qty.pop(key, None)

        # Marketing share (row 114) — берём из планинга через manual_input_value.
        try:
            await _enrich_marketing_share(
                metrics, spreadsheet_id=spreadsheet_id, nm_id=nm_id,
                date_from=date_from, date_to=date_to,
            )
        except Exception:
            from loguru import logger as _logger
            _logger.exception("marketing_share enrichment failed silently")

        return metrics


def _apply_warehouse_rows(
    day: RnpSkuDayMetrics,
    rows: list[dict],
    nm_id: int,
) -> None:
    for row in rows:
        if int(row.get("nmId") or 0) != nm_id:
            continue

        warehouse_name = str(row.get("warehouseName", "") or "").strip()
        quantity = int(row.get("quantity") or 0)
        tech_size = str(row.get("techSize", "") or "").strip()
        day.warehouse_has_data = True

        if warehouse_name == TOTAL_WAREHOUSE_NAME:
            day.warehouse_total_qty += quantity
        elif warehouse_name == TO_CUSTOMER_WAREHOUSE_NAME:
            day.warehouse_to_customer_qty += quantity
        elif warehouse_name == RETURN_WAREHOUSE_NAME:
            day.warehouse_return_qty += quantity
        elif warehouse_name == FBS_WAREHOUSE_NAME:
            day.fbs_qty += quantity
        else:
            day.warehouse_named_qty[warehouse_name] = (
                day.warehouse_named_qty.get(warehouse_name, 0) + quantity
            )

        if quantity > 0 and warehouse_name not in {
            TOTAL_WAREHOUSE_NAME,
            TO_CUSTOMER_WAREHOUSE_NAME,
            RETURN_WAREHOUSE_NAME,
            FBS_WAREHOUSE_NAME,
        } and tech_size:
            day.warehouse_named_qty.setdefault(f"__size__:{tech_size}", 0)


def _warehouse_rows_by_visible_day(
    rows_by_day: dict[str, list[dict]],
    snapshot_dates: set[date],
    visible_dates: set[date],
) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}
    last_known_rows: list[dict] = []

    for current_date in sorted(snapshot_dates | visible_dates):
        day_key = current_date.isoformat()
        if current_date in snapshot_dates:
            # An existing snapshot without this SKU is a real zero, not a gap.
            last_known_rows = rows_by_day.get(day_key, [])
        if current_date in visible_dates:
            result[day_key] = last_known_rows

    return result


def _parse_manual_date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_manual_number(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


async def _load_operations_tax_rate(spreadsheet_id: str) -> float:
    async with get_session() as session:
        result = await session.execute(
            select(ManualInputValue.value_json).where(
                ManualInputValue.spreadsheet_id == spreadsheet_id,
                ManualInputValue.entity_type == "operations_sheet",
                ManualInputValue.entity_key == "__rows__",
                ManualInputValue.field_key == "row_0002",
            ).limit(1)
        )
        raw = result.scalar_one_or_none()
    if not raw:
        return 0.0
    try:
        row_values = json.loads(raw)
    except Exception:
        row_values = raw
    if not isinstance(row_values, list) or len(row_values) <= 16:
        return 0.0
    tax_rate = _parse_manual_number(row_values[16])
    if tax_rate > 1.0:
        tax_rate = tax_rate / 100.0
    return round(max(tax_rate, 0.0), 6)


async def _load_external_ads_by_day(
    *,
    spreadsheet_id: str,
    vendor_code: str,
    date_from: date,
    date_to: date,
) -> dict[str, float]:
    result = {
        (date_from + timedelta(days=offset)).isoformat(): 0.0
        for offset in range((date_to - date_from).days + 1)
    }
    if not vendor_code:
        return result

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

    vendor_code_lc = vendor_code.lower()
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
        if not isinstance(left, list) or len(left) < 8:
            continue
        start_date = _parse_manual_date(left[1])
        end_date = _parse_manual_date(left[2])
        total_budget = _parse_manual_number(left[6])
        # Column H on "Внешняя реклама и самовыкупы" is optional.
        # If it is empty, the row is treated as cabinet-wide advertising
        # spend and must NOT be allocated to any конкретный SKU.
        vendors_blob = str(left[7] or "").strip().lower()
        if not start_date or not end_date or total_budget <= 0:
            continue
        if not vendors_blob:
            continue
        if vendor_code_lc not in vendors_blob:
            continue
        days_count = max((end_date - start_date).days + 1, 1)
        daily_budget = total_budget / days_count
        overlap_start = max(start_date, date_from)
        overlap_end = min(end_date, date_to)
        if overlap_start > overlap_end:
            continue
        for offset in range((overlap_end - overlap_start).days + 1):
            day_key = (overlap_start + timedelta(days=offset)).isoformat()
            result[day_key] += daily_budget

    for day_key in list(result.keys()):
        result[day_key] = round(result[day_key], 2)
    return result



# ──────────────────────────────────────────────────────────────────
# Marketing share (row 114 в РНП по SKU)
# ──────────────────────────────────────────────────────────────────


def _planning_variant_values_with_snapshot_fallback(
    rows: list[tuple[str, str, str, str]],
    *,
    nm_id: int,
    barcode: str,
) -> dict[str, float]:
    values: dict[str, float] = {}
    priorities: dict[str, int] = {}

    for entity_type, entity_key, field_key, value_raw in rows:
        if value_raw in (None, ""):
            continue
        try:
            value = json.loads(value_raw)
        except Exception:
            value = value_raw
        if isinstance(value, str):
            normalized = value.replace("\xa0", "").replace(" ", "").replace(",", ".")
            try:
                value = float(normalized) if normalized else None
            except ValueError:
                value = None
        if not isinstance(value, (int, float)):
            continue

        key_priority = 1
        if barcode and entity_key == f"{nm_id}|barcode:{barcode}":
            key_priority = 3
        elif barcode and entity_key == f"|barcode:{barcode}":
            key_priority = 2

        # Explicit user edits always beat generated snapshot defaults.
        source_priority = 10 if entity_type == "planning_variant" else 0
        priority = source_priority + key_priority
        if priority >= priorities.get(field_key, -1):
            values[field_key] = float(value)
            priorities[field_key] = priority

    return values


async def _enrich_marketing_share(
    metrics: dict[str, RnpSkuDayMetrics],
    *,
    spreadsheet_id: str,
    nm_id: int,
    date_from: date,
    date_to: date,
) -> None:
    """
    Заполняет `metrics[day_key].marketing_share` для каждого дня периода.

    Источник — `manual_input_value` (его пишет Apps Script на листе
    «Планирование»):

      • entity_type='planning', entity_key='__settings__',
        field_key='drr_mode', report_date=<месяц>, value_text='percent'|'fixed'
        — режим месяца (по умолчанию 'percent').

      • entity_type='planning_variant',
        entity_key='{nm_id}|barcode:{bc}' либо '|barcode:{bc}'
                   либо '{nm_id}|vendor:{vc}|size:'
        field_key in ('drr_pct', 'internal_ads', 'external_ads'),
        report_date=<месяц>.

    Логика:
      - Режим 'percent': share[day] = drr_pct (один и тот же на все дни месяца).
      - Режим 'fixed':
            monthly_budget = internal_ads + external_ads
            daily_budget   = monthly_budget / days_in_month
            share[day]     = daily_budget / order_sum[day]   (если order_sum>0)
                             иначе None.

    Никогда не падает: при любой ошибке поле просто остаётся None.
    """
    if nm_id <= 0:
        return

    from datetime import date as _date, timedelta as _td
    import json as _json

    from sqlalchemy import or_, select as _select

    from database.models import ManualInputValue, SupplierOrderRaw
    from database.session import get_session

    # ── 1. Узнаём barcode для nm_id ──────────────────────────────
    barcode = ""
    async with get_session() as session:
        row = await session.execute(
            _select(SupplierOrderRaw.barcode)
            .where(
                SupplierOrderRaw.spreadsheet_id == spreadsheet_id,
                SupplierOrderRaw.nm_id == nm_id,
                SupplierOrderRaw.barcode != "",
            )
            .limit(1)
        )
        barcode = (row.scalar() or "").strip()

    # Кандидаты entity_key (как в _load_planning_qty).
    candidates: list[str] = []
    if barcode:
        candidates.append(f"{nm_id}|barcode:{barcode}")
        candidates.append(f"|barcode:{barcode}")
    candidates.append(f"{nm_id}|vendor:")  # LIKE prefix

    # ── 2. Месяцы которые покрывает период ──────────────────────
    months: list[_date] = []
    cur = _date(date_from.year, date_from.month, 1)
    last_month = _date(date_to.year, date_to.month, 1)
    while cur <= last_month:
        months.append(cur)
        next_y = cur.year + (1 if cur.month == 12 else 0)
        next_m = 1 if cur.month == 12 else cur.month + 1
        cur = _date(next_y, next_m, 1)

    # ── 3. Загружаем данные планинга на эти месяцы ──────────────
    # Структуры: drr_mode_by_month[m] = "percent" | "fixed"
    #            variant_by_month[m] = {"drr_pct": x, "internal_ads": y, "external_ads": z}
    drr_mode_by_month: dict[_date, str] = {}
    variant_by_month: dict[_date, dict[str, float]] = {m: {} for m in months}

    async with get_session() as session:
        for m_start in months:
            # 3a. drr_mode
            mode_row = await session.execute(
                _select(ManualInputValue.value_json)
                .where(
                    ManualInputValue.spreadsheet_id == spreadsheet_id,
                    ManualInputValue.entity_type == "planning",
                    ManualInputValue.entity_key == "__settings__",
                    ManualInputValue.field_key == "drr_mode",
                    ManualInputValue.report_date == m_start,
                )
                .limit(1)
            )
            mode_raw = mode_row.scalar()
            if mode_raw:
                try:
                    mode_val = _json.loads(mode_raw)
                except Exception:
                    mode_val = mode_raw
                drr_mode_by_month[m_start] = (
                    "fixed" if str(mode_val).lower() == "fixed" else "percent"
                )
            else:
                drr_mode_by_month[m_start] = "percent"  # default

            # 3b. variant поля (drr_pct, internal_ads, external_ads)
            cond = or_(
                *[
                    (ManualInputValue.entity_key == cand)
                    if not cand.endswith("|vendor:")
                    else ManualInputValue.entity_key.like(f"{cand}%")
                    for cand in candidates
                ]
            )
            stmt = (
                _select(
                    ManualInputValue.entity_type,
                    ManualInputValue.entity_key,
                    ManualInputValue.field_key,
                    ManualInputValue.value_json,
                )
                .where(
                    ManualInputValue.spreadsheet_id == spreadsheet_id,
                    ManualInputValue.entity_type.in_(
                        ["planning_variant", "planning_snapshot_variant"]
                    ),
                    ManualInputValue.report_date == m_start,
                    ManualInputValue.field_key.in_(
                        ["drr_pct", "internal_ads", "external_ads"]
                    ),
                    cond,
                )
            )
            variant_by_month[m_start] = _planning_variant_values_with_snapshot_fallback(
                (await session.execute(stmt)).all(),
                nm_id=nm_id,
                barcode=barcode,
            )

    # ── 4. Применяем к metrics ─────────────────────────────────
    def _days_in_month(m_start: _date) -> int:
        next_m = _date(
            m_start.year + (1 if m_start.month == 12 else 0),
            1 if m_start.month == 12 else m_start.month + 1,
            1,
        )
        return (next_m - m_start).days

    for m_start in months:
        mode = drr_mode_by_month.get(m_start, "percent")
        variant = variant_by_month.get(m_start, {})

        if mode == "percent":
            drr_pct = variant.get("drr_pct")
            if drr_pct is None:
                continue
            # drr_pct ожидается в виде доли 0..1 (Apps Script пишет
            # напрямую из ячейки с форматом 0.00% — там значение в долях).
            # Heuristic для случая, когда клиент впишет голое число (5
            # вместо 5% / 0.05): любое значение > 1 считаем процентами
            # и делим на 100.
            share = float(drr_pct)
            if share > 1.0:
                share = share / 100.0
        else:
            internal = float(variant.get("internal_ads") or 0.0)
            external = float(variant.get("external_ads") or 0.0)
            monthly_budget = internal + external
            if monthly_budget <= 0:
                continue
            daily_budget = monthly_budget / _days_in_month(m_start)
            share = None  # помечаем что считаем per-day
            # Применяем per-day:
            for offset in range((date_to - date_from).days + 1):
                d = date_from + _td(days=offset)
                if d.year != m_start.year or d.month != m_start.month:
                    continue
                day_key = d.isoformat()
                day = metrics.get(day_key)
                if day is None or day.order_sum <= 0:
                    continue
                day.marketing_share = round(daily_budget / day.order_sum, 6)
            continue

        # mode='percent': share один на весь месяц
        for offset in range((date_to - date_from).days + 1):
            d = date_from + _td(days=offset)
            if d.year != m_start.year or d.month != m_start.month:
                continue
            day_key = d.isoformat()
            day = metrics.get(day_key)
            if day is None:
                continue
            day.marketing_share = share
