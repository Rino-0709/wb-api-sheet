from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from services.storage.ad_campaigns_db import AdCampaignsDbService
from services.storage.funnel_db import FunnelDbService
from services.storage.warehouses_db import WarehousesDbService


TOTAL_WAREHOUSE_NAME = "Всего находится на складах"
TO_CUSTOMER_WAREHOUSE_NAME = "В пути до получателей"
RETURN_WAREHOUSE_NAME = "В пути возвраты на склад WB"
FBS_WAREHOUSE_NAME = "FBS (свой склад)"


@dataclass
class RnpStoreTopSku:
    nm_id: int
    order_sum: float


@dataclass
class RnpStoreDayMetrics:
    order_sum: float = 0.0
    order_count: int = 0
    cart_count: int = 0
    open_count: int = 0
    buyout_sum: float = 0.0
    buyout_count: int = 0
    buyout_pct_avg: float = 0.0
    ad_spend_total: float = 0.0
    ad_spend_unified: float = 0.0
    ad_spend_manual: float = 0.0
    ad_views_total: int = 0
    ad_views_unified: int = 0
    ad_views_manual: int = 0
    ad_clicks_total: int = 0
    ad_clicks_unified: int = 0
    ad_clicks_manual: int = 0
    ad_orders_total: int = 0
    warehouse_has_data: bool = False
    warehouse_total_qty: int = 0
    warehouse_named_qty: dict[str, int] = field(default_factory=dict)
    warehouse_to_customer_qty: int = 0
    warehouse_return_qty: int = 0
    fbs_qty: int | None = None
    capital_in_stock_cost: float | None = None
    capital_in_transit_cost: float | None = None
    capital_in_stock: float | None = None
    capital_in_transit: float | None = None
    top_skus: list[RnpStoreTopSku] = field(default_factory=list)
    has_funnel_data: bool = False
    has_ad_data: bool = False
    has_buyout_data: bool = False

    @property
    def conv_cart_pct(self) -> float:
        return round(self.cart_count / self.open_count * 100, 2) if self.open_count > 0 else 0.0

    @property
    def conv_order_pct(self) -> float:
        return round(self.order_count / self.cart_count * 100, 2) if self.cart_count > 0 else 0.0


class RnpStoreMetricsService:
    async def build_funnel_metrics(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
        current_cost_by_nm: dict[int, float] | None = None,
        cost_by_nm_day: dict[tuple[int, date], float] | None = None,
    ) -> dict[str, RnpStoreDayMetrics]:
        funnel_db = FunnelDbService()
        ad_db = AdCampaignsDbService()
        warehouses_db = WarehousesDbService()
        current_cost_by_nm = current_cost_by_nm or {}
        cost_by_nm_day = cost_by_nm_day or {}

        funnel_rows = await funnel_db.get_rows_upto(spreadsheet_id, date_to)
        ad_rows = await ad_db.get_rows(spreadsheet_id, date_from, date_to)
        successful_ad_dates = await ad_db.get_successful_dates(
            spreadsheet_id,
            date_from,
            date_to,
        )
        # Read warehouse snapshots up to date_to, not only inside the visible
        # window. When a single daily snapshot is missing, we carry forward the
        # latest known stock state instead of rendering "-" gaps on the sheet.
        warehouse_rows = await warehouses_db.get_rows(spreadsheet_id, date_to=date_to)

        metrics = {
            (date_from + timedelta(days=offset)).isoformat(): RnpStoreDayMetrics()
            for offset in range((date_to - date_from).days + 1)
        }
        first_day_key = date_from.isoformat()
        top_accumulators: dict[str, dict[int, float]] = {key: {} for key in metrics}
        funnel_buyouts: dict[str, RnpStoreDayMetrics] = {key: RnpStoreDayMetrics() for key in metrics}
        funnel_price_updates: dict[str, list[tuple[int, float]]] = {key: [] for key in metrics}
        warehouse_rows_by_day: dict[str, list[dict[str, object]]] = {key: [] for key in metrics}
        latest_prices: dict[int, float] = {}
        # Per-day weighted buyout-percent: SUM(buyoutPercent_per_sku ×
        # buyoutCount_per_sku) / SUM(buyoutCount_per_sku). This matches
        # what the WB seller cabinet displays.
        buyout_pct_num: dict[str, float] = {key: 0.0 for key in metrics}
        buyout_pct_den: dict[str, int] = {key: 0 for key in metrics}

        for day_key in successful_ad_dates:
            day = metrics.get(day_key)
            if day is not None:
                day.has_ad_data = True

        for row in funnel_rows:
            if row.order_count > 0:
                # Cabinet's "сумма цен с учётом скидок продавца" is now
                # sourced from the funnel's average order price. This keeps
                # rows 87:89 populated for Basic tokens where orders-derived
                # SPP snapshots are unavailable.
                base_price = float(row.order_sum or 0.0) / float(row.order_count)
                if row.date < first_day_key:
                    latest_prices[row.nm_id] = round(base_price, 2)
                elif row.date in funnel_price_updates:
                    funnel_price_updates[row.date].append(
                        (row.nm_id, round(base_price, 2))
                    )

            day = metrics.get(row.date)
            if day is None:
                continue

            day.order_sum += row.order_sum
            day.order_count += row.order_count
            day.cart_count += row.cart_count
            day.open_count += row.open_count
            day.has_funnel_data = True
            funnel_buyouts[row.date].buyout_count += int(row.buyout_count or 0)
            funnel_buyouts[row.date].buyout_sum += float(row.buyout_sum or 0.0)

            bp = float(row.buyout_pct or 0.0)
            bc = int(row.buyout_count or 0)
            if bp and bc > 0:
                buyout_pct_num[row.date] += bp * bc
                buyout_pct_den[row.date] += bc

            top_accumulators[row.date][row.nm_id] = top_accumulators[row.date].get(row.nm_id, 0.0) + row.order_sum

        for row in ad_rows:
            day = metrics.get(row.date)
            if day is None:
                continue

            spend = float(row.spend or 0.0)
            views = int(row.views or 0)
            clicks = int(row.clicks or 0)
            orders = int(row.shks or 0)
            bid_type = (row.advert_type or "").strip().lower()

            day.ad_spend_total += spend
            day.ad_views_total += views
            day.ad_clicks_total += clicks
            day.ad_orders_total += orders

            if bid_type == "unified":
                day.ad_spend_unified += spend
                day.ad_views_unified += views
                day.ad_clicks_unified += clicks
            elif bid_type == "manual":
                day.ad_spend_manual += spend
                day.ad_views_manual += views
                day.ad_clicks_manual += clicks

        for row in warehouse_rows:
            day_key = str(row.get("reportDate") or "").strip()
            if day_key in warehouse_rows_by_day:
                warehouse_rows_by_day[day_key].append(row)

        ordered_days = [date_from + timedelta(days=offset) for offset in range((date_to - date_from).days + 1)]
        last_known_warehouse_rows: list[dict[str, object]] = []
        for day_date in ordered_days:
            day_key = day_date.isoformat()
            metric = metrics[day_key]

            for nm_id, base_price in funnel_price_updates.get(day_key, []):
                latest_prices[nm_id] = base_price

            stock_capital_acc = 0.0
            stock_capital_has_price = False
            stock_cost_capital_acc = 0.0
            stock_cost_capital_has_price = False
            transit_capital_acc = 0.0
            transit_capital_has_price = False
            transit_cost_capital_acc = 0.0
            transit_cost_capital_has_price = False

            current_warehouse_rows = warehouse_rows_by_day.get(day_key, [])
            if current_warehouse_rows:
                last_known_warehouse_rows = current_warehouse_rows
                metric.warehouse_has_data = True
            elif last_known_warehouse_rows:
                current_warehouse_rows = last_known_warehouse_rows
                metric.warehouse_has_data = True

            for row in current_warehouse_rows:
                warehouse_name = str(row.get("warehouseName", "") or "").strip()
                nm_id = int(row.get("nmId") or 0)
                quantity = int(row.get("quantity") or 0)
                if quantity == 0:
                    continue

                if warehouse_name == TOTAL_WAREHOUSE_NAME:
                    metric.warehouse_total_qty += quantity
                    price = latest_prices.get(nm_id)
                    if price and price > 0:
                        stock_capital_acc += quantity * price
                        stock_capital_has_price = True
                    unit_cost = cost_by_nm_day.get((nm_id, day_date)) or current_cost_by_nm.get(nm_id)
                    if unit_cost and unit_cost > 0:
                        stock_cost_capital_acc += quantity * unit_cost
                        stock_cost_capital_has_price = True
                elif warehouse_name == TO_CUSTOMER_WAREHOUSE_NAME:
                    metric.warehouse_to_customer_qty += quantity
                    price = latest_prices.get(nm_id)
                    if price and price > 0:
                        transit_capital_acc += quantity * price
                        transit_capital_has_price = True
                    unit_cost = cost_by_nm_day.get((nm_id, day_date)) or current_cost_by_nm.get(nm_id)
                    if unit_cost and unit_cost > 0:
                        transit_cost_capital_acc += quantity * unit_cost
                        transit_cost_capital_has_price = True
                elif warehouse_name == RETURN_WAREHOUSE_NAME:
                    metric.warehouse_return_qty += quantity
                    price = latest_prices.get(nm_id)
                    if price and price > 0:
                        transit_capital_acc += quantity * price
                        transit_capital_has_price = True
                    unit_cost = cost_by_nm_day.get((nm_id, day_date)) or current_cost_by_nm.get(nm_id)
                    if unit_cost and unit_cost > 0:
                        transit_cost_capital_acc += quantity * unit_cost
                        transit_cost_capital_has_price = True
                elif warehouse_name == FBS_WAREHOUSE_NAME:
                    metric.fbs_qty = (metric.fbs_qty or 0) + quantity
                    # FBS stock contributes to "revenue locked in stock":
                    # apply the latest known seller-discounted price.
                    price = latest_prices.get(nm_id)
                    if price and price > 0:
                        stock_capital_acc += quantity * price
                        stock_capital_has_price = True
                    unit_cost = cost_by_nm_day.get((nm_id, day_date)) or current_cost_by_nm.get(nm_id)
                    if unit_cost and unit_cost > 0:
                        stock_cost_capital_acc += quantity * unit_cost
                        stock_cost_capital_has_price = True
                else:
                    metric.warehouse_named_qty[warehouse_name] = (
                        metric.warehouse_named_qty.get(warehouse_name, 0) + quantity
                    )

            if metric.warehouse_has_data:
                metric.capital_in_stock_cost = (
                    round(stock_cost_capital_acc, 2) if stock_cost_capital_has_price else None
                )
                metric.capital_in_transit_cost = (
                    round(transit_cost_capital_acc, 2) if transit_cost_capital_has_price else None
                )
                metric.capital_in_stock = round(stock_capital_acc, 2) if stock_capital_has_price else None
                metric.capital_in_transit = round(transit_capital_acc, 2) if transit_capital_has_price else None

        for day_key, day in metrics.items():
            funnel_day = funnel_buyouts.get(day_key)
            if funnel_day and (funnel_day.buyout_count or funnel_day.buyout_sum):
                day.buyout_count = int(funnel_day.buyout_count)
                day.buyout_sum = float(funnel_day.buyout_sum)
                day.has_buyout_data = True
            else:
                day.buyout_count = 0
                day.buyout_sum = 0.0
                # Funnel gradually fills in buyouts as customers pick
                # up orders; absence of buyouts is real data only when
                # we have a funnel snapshot for the day.
                day.has_buyout_data = day.has_funnel_data
            # buyout_pct: weighted average of WB-reported `buyoutPercent`
            # per-SKU (weighted by each SKU's buyout_count). This matches
            # what the WB seller cabinet shows, and unlike a naive
            # buyouts/orders ratio it doesn't undercount when only the
            # most recently shipped SKUs have actual buyouts so far.
            den = buyout_pct_den.get(day_key, 0)
            if den > 0:
                day.buyout_pct_avg = round(
                    buyout_pct_num.get(day_key, 0.0) / den, 2
                )
            else:
                day.buyout_pct_avg = 0.0

            top_map = top_accumulators.get(day_key, {})
            ranked = sorted(top_map.items(), key=lambda item: (-item[1], item[0]))[:5]
            day.top_skus = [
                RnpStoreTopSku(nm_id=nm_id, order_sum=round(order_sum, 2))
                for nm_id, order_sum in ranked
            ]

            day.order_sum = round(day.order_sum, 2)
            day.buyout_sum = round(day.buyout_sum, 2)
            day.ad_spend_total = round(day.ad_spend_total, 2)
            day.ad_spend_unified = round(day.ad_spend_unified, 2)
            day.ad_spend_manual = round(day.ad_spend_manual, 2)

        return metrics
