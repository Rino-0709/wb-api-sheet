"""Column A boundaries read from template gid=4 on 2026-10-06 (141 rows)."""

DETAIL_RANGES = {
    "organic_qty": (9, 38),
    "organic_rub": (42, 71),
}

TEMPLATE_ANCHORS = {
    90: "Расходы на рекламу",
    103: "Процент выкупа (%)",
    113: "Заморожено в себестоимости",
    114: "Деньги в товаре на складах",
    115: "Деньги в товаре катаются",
    117: "Заморожено в выручке",
    118: "Деньги в товаре на складах",
    119: "Деньги в товаре катаются",
    121: "Заморожено в прибыли",
    122: "Деньги в товаре на складах",
    123: "Деньги в товаре катаются",
    125: "Затраты на внешний маркетинг",
    139: "ROI % за день",
    141: "ЧП за день по склейке",
}


def is_legacy_layout(rows, first_row=6):
    anchors = {240: "Расходы на рекламу", 253: "Процент выкупа (%)",
               346: "Заморожено в себестоимости", 584: "ЧП за день по склейке"}
    return all(row - first_row < len(rows) and rows[row - first_row]
               and str(rows[row - first_row][0]).strip() == label
               for row, label in anchors.items())


def validate_sheet_labels(rows, first_row=6):
    for row, expected in TEMPLATE_ANCHORS.items():
        index = row - first_row
        actual = str(rows[index][0] or "").strip() if index < len(rows) and rows[index] else ""
        if actual != expected:
            raise ValueError(
                f"Cluster template must have the compact 141-row layout (anchor A{row}). "
                "Update the template and recreate the workbook before using this builder."
            )


def validate_label_layout(entries, detail_ranges, first_row=6):
    # Fail before any Google writes if a future row deletion shifts detail labels.
    if first_row != 6 or len(entries) != 136 or detail_ranges != DETAIL_RANGES:
        raise ValueError("Cluster layout differs from the 141-row template")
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
