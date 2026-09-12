"""Column A write boundaries verified against the 614-row cluster template."""

DETAIL_RANGES = {
    "artificial_qty": (8, 37),
    "organic_qty": (39, 68),
    "artificial_rub": (71, 100),
    "organic_rub": (102, 131),
    "plan_qty": (134, 163),
    "plan_rub": (165, 194),
    "carts_qty": (197, 226),
    "buyouts_qty": (255, 284),
    "buyouts_rub": (286, 315),
    "frozen_cost_stock": (348, 377),
    "frozen_cost_transit": (379, 408),
    "frozen_revenue_stock": (412, 441),
    "frozen_revenue_transit": (443, 472),
    "frozen_profit_stock": (476, 505),
    "frozen_profit_transit": (507, 536),
    "roi_day": (553, 582),
    "profit_day": (585, 614),
}


def validate_label_layout(entries, detail_ranges, first_row=6):
    # Fail before any Google writes if a future row deletion shifts detail labels.
    if first_row != 6 or len(entries) != 609 or detail_ranges != DETAIL_RANGES:
        raise ValueError("Cluster layout differs from the verified 614-row template")
    detail_rows = set()
    for key, (start, end) in DETAIL_RANGES.items():
        for index, row in enumerate(range(start, end + 1), 1):
            entry = entries[row - first_row]
            if (entry["key"] != f"{key}__detail_{index}"
                    or entry.get("member_index") != index or entry.get("label")):
                raise ValueError(f"Cluster detail label would overwrite a static row: {row}")
            detail_rows.add(row)
    for row, entry in enumerate(entries, first_row):
        if entry.get("member_index") is not None and row not in detail_rows:
            raise ValueError(f"Unexpected cluster member label at row {row}")
