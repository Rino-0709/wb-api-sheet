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

# Compatibility adapter for the pre-migration builder (source: 533985a).
from services.sheets.number_formats import (
    _rows, COUNT, MONEY, PERCENT_POINTS, CPC, DECIMAL, repeat_number_format,
)

LEGACY_PERCENT = _rows((228, 229), (232, 232), (237, 238), (244, 244),
                      (253, 253), (542, 542), (552, 582))
LEGACY_MONEY = _rows((69, 131), (164, 194), (231, 231), (233, 233),
                    (240, 241), (249, 250), (285, 315), (343, 344),
                    (346, 408), (410, 472), (474, 536), (538, 538),
                    (540, 540), (543, 551), (583, 614))
LEGACY_COUNT = _rows((6, 68), (133, 163), (196, 226), (242, 243),
                    (246, 247), (254, 284), (316, 338), (340, 342))


def metric_format_requests(title, sheet_id, last_col):
    if title != "РНП по склейке":
        raise ValueError("Legacy formatter is only for the cluster sheet")
    formats = {}
    for rows, fmt in [(LEGACY_COUNT, COUNT), (LEGACY_MONEY, MONEY),
                      (LEGACY_PERCENT, PERCENT_POINTS), ({245}, CPC), ({235}, DECIMAL)]:
        for row in rows:
            if row in formats:
                raise ValueError("Overlapping legacy formats")
            formats[row] = fmt
    runs = []
    for row, fmt in sorted(formats.items()):
        if runs and runs[-1][1] == row - 1 and runs[-1][2] == fmt:
            runs[-1][1] = row
        else:
            runs.append([row, row, fmt])
    result = [repeat_number_format(sheet_id, start, end, 3, last_col, fmt)
              for start, end, fmt in runs]
    result.extend(repeat_number_format(sheet_id, row, row, 4, 4, DECIMAL)
                  for row in sorted(LEGACY_COUNT))
    return result
