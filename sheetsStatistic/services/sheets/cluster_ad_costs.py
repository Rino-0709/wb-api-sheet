"""Advertising cost metrics, preserving the sheet's missing-value semantics."""

SERVER_AD_KEYS = ("ad_spend", "ad_bid", "ad_views", "ad_clicks",
                  "ad_ctr", "ad_cpc", "ad_baskets", "ad_orders")
SERVER_DRR_KEYS = ("drr_orders", "drr_buyouts")


def advertising_drr(spend, revenue):
    if not isinstance(spend, (int, float)):
        return "-"
    if spend == 0:
        return 0
    return spend / revenue * 100 if isinstance(revenue, (int, float)) and revenue > 0 else "-"


def numeric_sum(values):
    numbers = [v for v in values if isinstance(v, (int, float))]
    return sum(numbers) if numbers else "-"


def advertising_totals(spend, bid, views, clicks, baskets, orders):
    rows = dict(zip(("ad_spend", "ad_bid", "ad_views", "ad_clicks",
                     "ad_baskets", "ad_orders"), (spend, bid, views, clicks, baskets, orders)))
    totals = {key: (average_cost if key == "ad_bid" else numeric_sum)(
        [row[0] for row in values if row]) for key, values in rows.items()}
    def ratio(numerator, denominator, scale=1):
        return numerator / denominator * scale if (
            isinstance(numerator, (int, float)) and isinstance(denominator, (int, float))
            and denominator > 0) else "-"
    totals["ad_ctr"] = ratio(totals["ad_clicks"], totals["ad_views"], 100)
    totals["ad_cpc"] = ratio(totals["ad_spend"], totals["ad_clicks"])
    return totals


def average_cost(values, *, exclude_zero=False):
    numbers = [v for v in values if isinstance(v, (int, float))
               and (not exclude_zero or v != 0)]
    return sum(numbers) / len(numbers) if numbers else "-"


def advertising_unit_costs(spend_rows, order_rows, buyout_pct):
    spend = [r[0] for r in spend_rows if r and isinstance(r[0], (int, float))]
    orders = [r[0] for r in order_rows if r and isinstance(r[0], (int, float))]
    if not spend or not orders or sum(orders) <= 0:
        return "-", "-"
    cpo = sum(spend) / sum(orders)
    cps = cpo * 100 / buyout_pct if isinstance(buyout_pct, (int, float)) and buyout_pct > 0 else "-"
    return cpo, cps
