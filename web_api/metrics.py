"""Pure projections of stored observations; no invented costs or profitability."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from web_api.schemas import Cell, MetricDefinition

CALCULATION_VERSION = "db-observations-2026-10-01"
DEFINITIONS: dict[str, MetricDefinition] = {}


def define(code: str, title: str, unit: str, aggregation: str, sources: list[str],
           formula: str, date_basis: str = "order_cohort", ready: bool = True) -> None:
    DEFINITIONS[code] = MetricDefinition(
        code=code, title=title, unit=unit, scale=0 if unit == "count" else 2 if unit == "RUB" else 6,
        aggregation=aggregation, description=title, formula_description=formula,
        source_datasets=sources, allowed_dimensions=["cabinet", "product", "date"],
        required_actions=["analytics.read"], date_basis=date_basis,
        calculation_version=CALCULATION_VERSION, availability="available" if ready else "not_ready",
    )


FIELDS = {"orders_qty": "order_count", "orders_amount": "order_sum", "carts_qty": "cart_count",
          "card_opens_qty": "open_count", "buyouts_qty": "buyout_count", "buyouts_amount": "buyout_sum",
          "cancellations_qty": "cancel_count"}
for code, title in [("orders_qty", "Заказы, шт."), ("orders_amount", "Заказы, руб."),
                    ("carts_qty", "Корзины"), ("card_opens_qty", "Переходы в карточку"),
                    ("buyouts_qty", "Выкупы, шт."), ("buyouts_amount", "Выкупы, руб."),
                    ("cancellations_qty", "Отмены")]:
    define(code, title, "RUB" if code.endswith("amount") else "count", "sum", ["funnel"], "Sum of stored funnel observations; buyouts mature by order date.")
for code, title, formula in [
    ("cart_conversion", "Конверсия в корзину", "carts_qty / card_opens_qty"),
    ("order_conversion", "Конверсия в заказ", "orders_qty / carts_qty"),
    ("buyout_ratio", "Выкуп когорты заказов", "buyouts_qty / orders_qty; not final for recent orders"),
    ("average_order_value", "Средний чек заказа", "orders_amount / orders_qty"),
]:
    define(code, title, "RUB" if code == "average_order_value" else "ratio", "ratio", ["funnel"], formula)
for code, title, unit in [("price_before_spp", "Цена до СПП", "RUB"),
                           ("price_after_spp", "Цена после СПП", "RUB"), ("spp_ratio", "СПП", "ratio")]:
    define(code, title, unit, "snapshot", ["funnel"],
           "Last priced funnel observation per product in the selected period; weighted by that day's orders.", "snapshot")

AD_FIELDS = {"spend": "spend", "impressions": "views", "clicks": "clicks", "carts": "atbs", "orders": "orders"}
for suffix, label in [("all", "Все РК"), ("manual", "Ручная РК"), ("unified", "Единая РК")]:
    for metric, field in AD_FIELDS.items():
        define(f"ad_{metric}_{suffix}", f"{label}: {metric}", "RUB" if metric == "spend" else "count",
               "sum", ["ads"], f"Sum of {field} for {suffix} campaigns", "event")
    for metric, unit, formula in [("cpc", "RUB", "spend/clicks"), ("ctr", "ratio", "clicks/impressions"),
                                   ("cpm_bid", "RUB", "Mean of recorded campaign-product bid observations, not effective CPM")]:
        define(f"ad_{metric}_{suffix}", f"{label}: {metric}", unit, "weighted" if metric == "cpm_bid" else "ratio", ["ads"], formula, "event")
for code, title, unit, formula in [
    ("ad_ecpm_all", "Эффективный CPM", "RUB", "ad_spend_all/ad_impressions_all*1000"),
    ("ad_cpo", "CPO рекламных заказов", "RUB", "ad_spend_all/ad_orders_all"),
    ("cpo_all_orders", "CPO всех заказов", "RUB", "ad_spend_all/orders_qty"),
    ("cps_all_buyouts", "Расход рекламы на выкуп когорты", "RUB", "ad_spend_all/buyouts_qty; mixed date bases"),
    ("drr_orders", "ДРР от заказов", "ratio", "ad_spend_all/orders_amount"),
    ("drr_buyouts", "ДРР от выкупов", "ratio", "ad_spend_all/buyouts_amount; mixed date bases"),
]:
    ad_only = code in {"ad_ecpm_all", "ad_cpo"}
    define(code, title, unit, "ratio", ["ads"] if ad_only else ["ads", "funnel"], formula, "event" if ad_only else "mixed")

# Explicitly unavailable fields let the frontend retain the complete RNP layout.
for code, title, unit in [
    ("current_unit_cost", "Текущая себестоимость", "RUB"), ("cogs_amount", "Себестоимость выкупов", "RUB"),
    ("frozen_cost_total", "Замороженная себестоимость", "RUB"),
    ("frozen_revenue_total", "Потенциальная выручка остатков", "RUB"),
    ("potential_profit_total", "Потенциальная прибыль остатков", "RUB"),
    ("operational_profit", "Операционный результат до налога", "RUB"),
    ("operational_roi", "ROI", "ratio"), ("operational_margin", "Маржинальность", "ratio"),
    ("storage_amount", "Хранение", "RUB"), ("acceptance_amount", "Приёмка", "RUB"),
    ("commission_amount", "Комиссия", "RUB"), ("acquiring_amount", "Эквайринг", "RUB"),
    ("logistics_total_amount", "Логистика", "RUB"), ("stock_wb_qty", "Остаток WB", "count"),
    ("stock_fbs_qty", "Остаток FBS", "count"), ("stock_cover_days", "Запас в днях", "days"),
    ("plan_orders_qty", "План заказов", "count"), ("plan_orders_amount", "План заказов, руб.", "RUB"),
    ("external_marketing_amount", "Внешний маркетинг", "RUB"),
]:
    define(code, title, unit, "sum", ["manual"], "Requires the canonical manual/stock/finance bridge; not calculated in this pilot.", ready=False)

DEFAULT_METRICS = ["orders_qty", "orders_amount", "buyouts_qty", "buyouts_amount", "buyout_ratio",
                   "spp_ratio", "ad_spend_all", "drr_orders", "operational_profit", "frozen_cost_total"]


def decimal(value) -> Decimal:
    return Decimal(str(value or 0))


def missing(reason: str = "no_observations") -> Cell:
    return Cell(value=None, status="missing", reason=reason)


def result(value: Decimal | int, code: str, as_of: str | None = None) -> Cell:
    definition = DEFINITIONS[code]
    if definition.unit == "count":
        formatted = int(value)
    else:
        scale = Decimal("0.01") if definition.unit == "RUB" else Decimal("0.000001")
        formatted = str(decimal(value).quantize(scale, rounding=ROUND_HALF_UP))
    return Cell(value=formatted, status="partial", reason="legacy_coverage_unverified", as_of=as_of,
                maturity="maturing" if definition.date_basis == "order_cohort" else None)


def values(rows: list[dict], codes: list[str]) -> dict[str, Cell]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    has_funnel = False
    has_ads = False
    latest: dict[tuple, dict] = {}
    for row in rows:
        if "order_count" in row:
            has_funnel = True
            for code, field in FIELDS.items():
                totals[code] += decimal(row[field])
            key = (row["cabinet_id"], row["nm_id"])
            if row["order_count"] > 0 and (key not in latest or row["day"] > latest[key]["day"]):
                latest[key] = row
        for ad in row.get("ads", []):
            has_ads = True
            suffixes = ["all"] + ([ad["ad_type"]] if ad["ad_type"] in {"manual", "unified"} else [])
            for suffix in suffixes:
                for metric, field in AD_FIELDS.items():
                    totals[f"ad_{metric}_{suffix}"] += decimal(ad[field])
                totals[f"cpm_sum_{suffix}"] += decimal(ad["cpm_sum"])
                totals[f"cpm_count_{suffix}"] += decimal(ad["cpm_count"])

    ratios = {"cart_conversion": ("carts_qty", "card_opens_qty"),
              "order_conversion": ("orders_qty", "carts_qty"),
              "buyout_ratio": ("buyouts_qty", "orders_qty"),
              "average_order_value": ("orders_amount", "orders_qty"),
              "ad_ecpm_all": ("ad_spend_all", "ad_impressions_all"),
              "ad_cpo": ("ad_spend_all", "ad_orders_all"),
              "cpo_all_orders": ("ad_spend_all", "orders_qty"),
              "cps_all_buyouts": ("ad_spend_all", "buyouts_qty"),
              "drr_orders": ("ad_spend_all", "orders_amount"),
              "drr_buyouts": ("ad_spend_all", "buyouts_amount")}
    for suffix in ("all", "manual", "unified"):
        ratios[f"ad_cpc_{suffix}"] = (f"ad_spend_{suffix}", f"ad_clicks_{suffix}")
        ratios[f"ad_ctr_{suffix}"] = (f"ad_clicks_{suffix}", f"ad_impressions_{suffix}")
        ratios[f"ad_cpm_bid_{suffix}"] = (f"cpm_sum_{suffix}", f"cpm_count_{suffix}")

    cells = {}
    for code in codes:
        definition = DEFINITIONS[code]
        if definition.availability == "not_ready":
            cells[code] = missing("canonical_source_not_ready")
        elif ("funnel" in definition.source_datasets and not has_funnel) or ("ads" in definition.source_datasets and not has_ads):
            cells[code] = missing()
        elif code in {"price_before_spp", "price_after_spp", "spp_ratio"}:
            samples = list(latest.values())
            if code != "price_before_spp":
                samples = [r for r in samples if decimal(r["spp_price"]) > 0]
            weight = sum((decimal(r["order_count"]) for r in samples), Decimal(0))
            if not weight:
                cells[code] = missing()
                continue
            if code == "price_before_spp":
                total = sum((decimal(r["order_sum"]) for r in samples), Decimal(0))
            else:
                field = "spp_price" if code == "price_after_spp" else "spp_discount"
                total = sum((decimal(r[field]) * decimal(r["order_count"]) for r in samples), Decimal(0))
                if code == "spp_ratio":
                    total /= 100
            as_of = datetime.combine(max(r["day"] for r in samples), time.max, ZoneInfo("Europe/Moscow")).isoformat()
            cells[code] = result(total / weight, code, as_of)
        elif code in ratios:
            numerator, denominator = ratios[code]
            if not totals[denominator]:
                cells[code] = Cell(value=None, status="not_applicable", reason="zero_denominator")
            else:
                multiplier = 1000 if code == "ad_ecpm_all" else 1
                cells[code] = result(totals[numerator] / totals[denominator] * multiplier, code)
        else:
            cells[code] = result(totals[code], code)
    return cells
