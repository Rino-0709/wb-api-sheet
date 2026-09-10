from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, timedelta

from services.storage.ad_campaigns_db import AdCampaignsDbService
from services.storage.feedbacks_db import FeedbacksDbService
from services.storage.funnel_db import FunnelDbService
from services.storage.rnp_event_metrics import RnpEventDayMetrics
from services.storage.warehouses_db import WarehousesDbService


TOTAL_WAREHOUSE_NAME = "Всего находится на складах"
TO_CUSTOMER_WAREHOUSE_NAME = "В пути до получателей"
RETURN_WAREHOUSE_NAME = "В пути возвраты на склад WB"
FBS_WAREHOUSE_NAME = "FBS (свой склад)"


@dataclass
class ClusterMemberMetrics:
    nm_id: int
    order_count: int = 0
    order_sum: float = 0.0
    cart_count: int = 0
    open_count: int = 0
    buyout_count: int = 0
    cancel_count: int = 0
    buyout_sum: float = 0.0
    buyout_pct: float | None = None
    avg_price_before: float | None = None
    spp_pct: float | None = None
    avg_price_after: float | None = None
    feedback_rating: float | None = None
    ad_spend: float = 0.0
    ad_views: int = 0
    ad_clicks: int = 0
    ad_baskets: int = 0
    ad_orders: int = 0
    ad_avg_cpm: float | None = None
    has_ad_data: bool = False
    warehouse_named_qty: dict[str, int] = field(default_factory=dict)
    warehouse_total_qty: int = 0
    warehouse_to_customer_qty: int = 0
    warehouse_return_qty: int = 0
    fbs_qty: int = 0


@dataclass
class ClusterDayMetrics:
    order_count: int = 0
    order_sum: float = 0.0
    cart_count: int = 0
    open_count: int = 0
    buyout_count: int = 0
    cancel_count: int = 0
    buyout_sum: float = 0.0
    ad_spend: float = 0.0
    ad_views: int = 0
    ad_clicks: int = 0
    ad_baskets: int = 0
    ad_orders: int = 0
    ad_avg_cpm: float | None = None
    has_ad_data: bool = False
    avg_price_before: float | None = None
    spp_pct: float | None = None
    avg_price_after: float | None = None
    avg_rating: float | None = None
    buyout_pct: float | None = None
    warehouse_named_qty: dict[str, int] = field(default_factory=dict)
    warehouse_total_qty: int = 0
    warehouse_to_customer_qty: int = 0
    warehouse_return_qty: int = 0
    fbs_qty: int = 0
    members: dict[int, ClusterMemberMetrics] = field(default_factory=dict)


class RnpClusterMetricsService:
    async def build_metrics(
        self,
        spreadsheet_id: str,
        nm_ids: list[int],
        date_from: date,
        date_to: date,
    ) -> dict[str, ClusterDayMetrics]:
        metrics = {
            (date_from + timedelta(days=offset)).isoformat(): ClusterDayMetrics()
            for offset in range((date_to - date_from).days + 1)
        }
        nm_id_set = {int(nm_id) for nm_id in nm_ids if int(nm_id) > 0}
        if not nm_id_set:
            return metrics

        ad_db = AdCampaignsDbService()
        funnel_rows, ad_rows, successful_ad_dates, warehouse_rows, feedback_rows = await asyncio.gather(
            FunnelDbService().get_rows_upto_nms(spreadsheet_id, nm_id_set, date_to),
            ad_db.get_rows_for_nms(spreadsheet_id, nm_id_set, date_from, date_to),
            ad_db.get_successful_dates(spreadsheet_id, date_from, date_to),
            WarehousesDbService().get_rows_for_nms(
                spreadsheet_id,
                nm_id_set,
                date_from=date_from,
                date_to=date_to,
            ),
            FeedbacksDbService().get_rows_for_nms(spreadsheet_id, nm_id_set),
        )

        latest_price_before: dict[int, float] = {}
        latest_spp_pct: dict[int, float] = {}
        latest_price_after: dict[int, float] = {}
        latest_feedback_rating: dict[int, float] = {}
        funnel_buyouts: dict[str, dict[int, RnpEventDayMetrics]] = {
            key: {} for key in metrics
        }
        member_cpm_values: dict[str, dict[int, list[float]]] = {key: {} for key in metrics}
        member_rating_history: dict[int, list[int]] = {}

        for day_key in successful_ad_dates:
            day = metrics.get(day_key)
            if day is not None:
                day.has_ad_data = True

        for row in feedback_rows:
            nm_id = int(row.get("nmId") or 0)
            if nm_id not in nm_id_set:
                continue
            valuation = int(row.get("productValuation") or 0)
            if valuation > 0:
                member_rating_history.setdefault(nm_id, []).append(valuation)

        for values in member_rating_history.values():
            values[:] = values[:10]

        for row in funnel_rows:
            if row.nm_id not in nm_id_set:
                continue

            if row.spp_price > 0:
                factor = 1 - (row.spp_discount or 0.0) / 100
                latest_price_after[row.nm_id] = round(float(row.spp_price), 2)
                latest_spp_pct[row.nm_id] = round(float(row.spp_discount or 0.0), 2)
                latest_price_before[row.nm_id] = round((row.spp_price / factor) if factor > 0 else row.spp_price, 2)
            if row.feedback_rating > 0:
                latest_feedback_rating[row.nm_id] = round(float(row.feedback_rating), 2)

            day = metrics.get(row.date)
            if day is None:
                continue

            member = day.members.setdefault(row.nm_id, ClusterMemberMetrics(nm_id=row.nm_id))
            member.has_ad_data = day.has_ad_data
            member.order_count += int(row.order_count or 0)
            member.order_sum += float(row.order_sum or 0.0)
            member.cart_count += int(row.cart_count or 0)
            member.open_count += int(row.open_count or 0)
            funnel_member = funnel_buyouts.setdefault(row.date, {}).setdefault(row.nm_id, RnpEventDayMetrics())
            funnel_member.buyout_count += int(row.buyout_count or 0)
            funnel_member.buyout_sum += float(row.buyout_sum or 0.0)
            funnel_member.cancel_count += int(row.cancel_count or 0)
            funnel_member.cancel_sum += float(row.cancel_sum or 0.0)
            member.avg_price_before = latest_price_before.get(row.nm_id)
            member.spp_pct = latest_spp_pct.get(row.nm_id)
            member.avg_price_after = latest_price_after.get(row.nm_id)
            member.feedback_rating = latest_feedback_rating.get(row.nm_id)

            day.order_count += int(row.order_count or 0)
            day.order_sum += float(row.order_sum or 0.0)
            day.cart_count += int(row.cart_count or 0)
            day.open_count += int(row.open_count or 0)

        for row in ad_rows:
            if row.nm_id not in nm_id_set:
                continue
            day = metrics.get(row.date)
            if day is None:
                continue

            member = day.members.setdefault(row.nm_id, ClusterMemberMetrics(nm_id=row.nm_id))
            member.has_ad_data = day.has_ad_data
            spend = float(row.spend or 0.0)
            views = int(row.views or 0)
            clicks = int(row.clicks or 0)
            baskets = int(row.atbs or 0)
            orders = int(row.shks or 0)
            cpm = float(row.cpm or 0.0)

            member.ad_spend += spend
            member.ad_views += views
            member.ad_clicks += clicks
            member.ad_baskets += baskets
            member.ad_orders += orders
            member_cpm_values.setdefault(row.date, {}).setdefault(row.nm_id, []).append(cpm)

            day.ad_spend += spend
            day.ad_views += views
            day.ad_clicks += clicks
            day.ad_baskets += baskets
            day.ad_orders += orders

        for row in warehouse_rows:
            nm_id = int(row.get("nmId") or 0)
            if nm_id not in nm_id_set:
                continue
            day_key = str(row.get("reportDate") or "").strip()
            day = metrics.get(day_key)
            if day is None:
                continue

            member = day.members.setdefault(nm_id, ClusterMemberMetrics(nm_id=nm_id))
            member.has_ad_data = day.has_ad_data
            warehouse_name = str(row.get("warehouseName", "") or "").strip()
            quantity = int(row.get("quantity") or 0)

            if warehouse_name == TOTAL_WAREHOUSE_NAME:
                member.warehouse_total_qty += quantity
                day.warehouse_total_qty += quantity
            elif warehouse_name == TO_CUSTOMER_WAREHOUSE_NAME:
                member.warehouse_to_customer_qty += quantity
                day.warehouse_to_customer_qty += quantity
            elif warehouse_name == RETURN_WAREHOUSE_NAME:
                member.warehouse_return_qty += quantity
                day.warehouse_return_qty += quantity
            elif warehouse_name == FBS_WAREHOUSE_NAME:
                member.fbs_qty += quantity
                day.fbs_qty += quantity
            else:
                member.warehouse_named_qty[warehouse_name] = member.warehouse_named_qty.get(warehouse_name, 0) + quantity
                day.warehouse_named_qty[warehouse_name] = day.warehouse_named_qty.get(warehouse_name, 0) + quantity

        # Always source buyouts from the funnel snapshot — they are
        # attributed to the order date and gradually fill in as
        # customers pick up their orders.
        source_by_day = {
            day_key: funnel_buyouts.get(day_key, {})
            for day_key in metrics
        }
        for day_key, members in source_by_day.items():
            day = metrics.get(day_key)
            if day is None:
                continue
            for nm_id, event_day in members.items():
                if nm_id not in nm_id_set:
                    continue
                member = day.members.setdefault(nm_id, ClusterMemberMetrics(nm_id=nm_id))
                member.has_ad_data = day.has_ad_data
                member.buyout_count = int(event_day.buyout_count or 0)
                member.cancel_count = int(event_day.cancel_count or 0)
                member.buyout_sum = float(event_day.buyout_sum or 0.0)
                day.buyout_count += member.buyout_count
                day.cancel_count += member.cancel_count
                day.buyout_sum += member.buyout_sum

        for day_key, day in metrics.items():
            price_before_values = [m.avg_price_before for m in day.members.values() if m.avg_price_before is not None]
            price_after_values = [m.avg_price_after for m in day.members.values() if m.avg_price_after is not None]
            spp_values = [m.spp_pct for m in day.members.values() if m.spp_pct is not None]
            rating_values = []
            for nm_id, member in day.members.items():
                if member.feedback_rating is not None:
                    rating_values.append(member.feedback_rating)
                elif member_rating_history.get(nm_id):
                    rating_values.append(round(sum(member_rating_history[nm_id]) / len(member_rating_history[nm_id]), 2))

            weighted_price_before = [
                m.avg_price_before * m.order_count
                for m in day.members.values()
                if m.avg_price_before is not None and m.order_count > 0
            ]
            weighted_price_after = [
                m.avg_price_after * m.order_count
                for m in day.members.values()
                if m.avg_price_after is not None and m.order_count > 0
            ]
            weighted_spp = [
                m.spp_pct * m.order_count
                for m in day.members.values()
                if m.spp_pct is not None and m.order_count > 0
            ]
            total_order_weight = sum(
                m.order_count
                for m in day.members.values()
                if m.order_count > 0
            )
            if total_order_weight > 0 and weighted_price_before:
                day.avg_price_before = round(sum(weighted_price_before) / total_order_weight, 2)
            elif price_before_values:
                day.avg_price_before = round(sum(price_before_values) / len(price_before_values), 2)
            if total_order_weight > 0 and weighted_price_after:
                day.avg_price_after = round(sum(weighted_price_after) / total_order_weight, 2)
            elif price_after_values:
                day.avg_price_after = round(sum(price_after_values) / len(price_after_values), 2)
            if total_order_weight > 0 and weighted_spp:
                day.spp_pct = round(sum(weighted_spp) / total_order_weight, 2)
            elif spp_values:
                day.spp_pct = round(sum(spp_values) / len(spp_values), 2)
            if rating_values:
                day.avg_rating = round(sum(rating_values) / len(rating_values), 2)

            day_cpm_values: list[float] = []
            for nm_id, member in day.members.items():
                member.order_sum = round(member.order_sum, 2)
                member.buyout_sum = round(member.buyout_sum, 2)
                member.ad_spend = round(member.ad_spend, 2)
                cpm_values = member_cpm_values.get(day_key, {}).get(nm_id, [])
                if cpm_values:
                    member.ad_avg_cpm = round(sum(cpm_values) / len(cpm_values), 2)
                    day_cpm_values.extend(cpm_values)
                if member.order_count > 0:
                    member.buyout_pct = round((member.buyout_count / member.order_count) * 100, 2)

            day.order_sum = round(day.order_sum, 2)
            day.buyout_sum = round(day.buyout_sum, 2)
            day.ad_spend = round(day.ad_spend, 2)
            if day_cpm_values:
                day.ad_avg_cpm = round(sum(day_cpm_values) / len(day_cpm_values), 2)
            if day.order_count > 0:
                day.buyout_pct = round((day.buyout_count / day.order_count) * 100, 2)

        return metrics
