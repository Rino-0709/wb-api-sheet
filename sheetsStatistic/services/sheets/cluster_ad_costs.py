"""Advertising cost metrics, preserving the sheet's missing-value semantics."""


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
