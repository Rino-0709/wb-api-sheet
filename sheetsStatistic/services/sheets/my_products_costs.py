from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any


NM_ID_COL = 7       # H
VENDOR_COL = 12     # M
CURRENT_COST_COL = 14  # O
ACTIVE_COL = 15     # P
HISTORY_FIRST_COL = 16  # Q, then S/U/... after the temporary input pair


def _parse_cost(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if parsed > 0 else None
    text = str(value or "").replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # Google Sheets serial date, 1899-12-30 epoch.
        try:
            return (datetime(1899, 12, 30) + timedelta(days=float(value))).date()
        except (OverflowError, ValueError):
            return None
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _parse_nm_id(value: Any) -> int:
    text = str(value or "").replace(" ", "").strip()
    if not text:
        return 0
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return 0


def _is_active(value: Any) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return True
    return text not in {"false", "0", "нет", "no", "ложь"}


def _cost_on_day(history: list[tuple[date, float]], day: date) -> float | None:
    result: float | None = None
    for effective_date, cost in history:
        if effective_date <= day:
            result = cost
        else:
            break
    return result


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
        if not _is_active(row[ACTIVE_COL] if len(row) > ACTIVE_COL else ""):
            continue
        nm_id = _parse_nm_id(row[NM_ID_COL] if len(row) > NM_ID_COL else "")
        vendor = str(row[VENDOR_COL] if len(row) > VENDOR_COL else "").strip().lower()
        if nm_id <= 0 and not vendor:
            continue

        history: list[tuple[date, float]] = []
        for idx in range(HISTORY_FIRST_COL, len(row) - 1, 2):
            cost = _parse_cost(row[idx])
            effective_date = _parse_date(row[idx + 1])
            if cost is None or effective_date is None:
                continue
            history.append((effective_date, cost))

        if not history:
            # Legacy fallback for rows that only have the current O value.
            current_cost = _parse_cost(row[CURRENT_COST_COL] if len(row) > CURRENT_COST_COL else "")
            if current_cost is not None:
                history.append((date_from, current_cost))

        if not history:
            continue

        history.sort(key=lambda item: item[0])
        for day in days:
            cost = _cost_on_day(history, day)
            if cost is None:
                continue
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
