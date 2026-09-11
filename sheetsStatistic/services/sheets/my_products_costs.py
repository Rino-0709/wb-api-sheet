from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite
from typing import Any


NM_ID_COL = 7       # H
VENDOR_COL = 12     # M
CURRENT_COST_COL = 14  # O


def _parse_cost(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if isfinite(parsed) and parsed >= 0 else None
    text = str(value or "").replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if isfinite(parsed) and parsed >= 0 else None


def _parse_nm_id(value: Any) -> int:
    text = str(value or "").replace(" ", "").strip()
    if not text:
        return 0
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return 0


def _average(values: list[float]) -> float:
    return round(sum(values) / len(values), 2)


@dataclass(frozen=True)
class MyProductsCostLookup:
    by_nm_day: dict[tuple[int, date], float]
    by_vendor_day: dict[tuple[str, date], float]
    by_nm_vendor_day: dict[tuple[int, str, date], float]

    def for_nm(self, nm_id: int, day: date) -> float | None:
        return self.by_nm_day.get((int(nm_id), day))

    def for_vendor(self, vendor_code: str, day: date) -> float | None:
        vendor = str(vendor_code or "").strip().lower()
        if not vendor:
            return None
        return self.by_vendor_day.get((vendor, day))

    def for_member(self, nm_id: int, vendor_code: str, day: date) -> float | None:
        nm_id = int(nm_id or 0)
        vendor = str(vendor_code or "").strip().lower()
        if nm_id > 0 and vendor:
            value = self.by_nm_vendor_day.get((nm_id, vendor, day))
            if value is not None:
                return value
        if vendor:
            value = self.by_vendor_day.get((vendor, day))
            if value is not None:
                return value
        if nm_id > 0:
            return self.by_nm_day.get((nm_id, day))
        return None


def build_my_products_cost_lookup(
    rows: list[list[Any]],
    date_from: date,
    date_to: date,
) -> MyProductsCostLookup:
    nm_values: dict[tuple[int, date], list[float]] = defaultdict(list)
    vendor_values: dict[tuple[str, date], list[float]] = defaultdict(list)
    nm_vendor_values: dict[tuple[int, str, date], list[float]] = defaultdict(list)

    if date_from > date_to:
        return MyProductsCostLookup({}, {}, {})

    days = [date_from + timedelta(days=offset) for offset in range((date_to - date_from).days + 1)]

    for row in rows or []:
        nm_id = _parse_nm_id(row[NM_ID_COL] if len(row) > NM_ID_COL else "")
        vendor = str(row[VENDOR_COL] if len(row) > VENDOR_COL else "").strip().lower()
        if nm_id <= 0 and not vendor:
            continue

        # O is the sole cost source, shared by every day in the report.
        cost = _parse_cost(row[CURRENT_COST_COL] if len(row) > CURRENT_COST_COL else "")
        if cost is None:
            continue
        for day in days:
            if nm_id > 0:
                nm_values[(nm_id, day)].append(cost)
            if vendor:
                vendor_values[(vendor, day)].append(cost)
            if nm_id > 0 and vendor:
                nm_vendor_values[(nm_id, vendor, day)].append(cost)

    return MyProductsCostLookup(
        by_nm_day={key: _average(values) for key, values in nm_values.items() if values},
        by_vendor_day={key: _average(values) for key, values in vendor_values.items() if values},
        by_nm_vendor_day={key: _average(values) for key, values in nm_vendor_values.items() if values},
    )
