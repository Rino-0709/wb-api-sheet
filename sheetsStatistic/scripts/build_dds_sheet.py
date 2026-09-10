"""Constructor for the 'ДДС' sheet.

Writes row 5 ("Выручка от продаж WB") using only the finance detailed
endpoint so the logic works even for clients with a Basic WB token.

Nightly logic:
  * enqueue exactly one finance-detailed collection step into the shared
    background queue;
  * the queue later decides whether the next request should be weekly fact
    or daily open-week forecast, strictly respecting the Basic-token
    12-hour policy;
  * the sheet itself is always rebuilt from PostgreSQL only.

Queue logic:
  * if the latest closed weekly finance report is still missing, the queue
    fetches it first;
  * once that fact is cached, the queue waits for the next allowed slot and
    then fetches daily finance detailed rows for the still-open tail;
  * compute row 5 from grouped finance reports:
      - weekly groups are treated as final fact,
      - daily groups are treated as temporary forecast,
      - once the weekly report appears, it overwrites the daily rows for
        the same report dates in PostgreSQL and automatically replaces the
        forecast in row 5.

Year-switch logic:
  * rewrite only values in row 5 and fill any missing formulas for the
    selected year;
  * never touch formatting, widths, merges or colors.

The
header, formulas in other rows, merges, colors and column widths are
provided by the template that the orchestration layer copies into a fresh
client spreadsheet — this builder MUST NOT touch any of that.

Two entry points:

* :func:`rebuild_year` — full rewrite of all 12 month cells for a chosen
  year. Called when the spreadsheet is provisioned and when the user
  changes ``B1`` (year selector).
* :func:`nightly_refresh` — rewrites only the cell of the month that the
  given ``target_date`` falls in, but only when ``target_date.year``
  matches the year chosen in ``B1``. Called from the nightly master
  refresh.

Both entry points additionally run :func:`_extend_formulas_for_year` —
it adds SUMPRODUCT/SUM formulas for any month that has *already started*
relative to the chosen year. This is needed because the template only
ships with formulas for months Jan..May; without this step, a fresh
client spreadsheet would never accumulate June-December data.

Receipt approximation from ``sales-reports/detailed``:
  * group rows by ``reportId/dateFrom/dateTo/createDate/reportType``;
  * compute payout-like amount as
    ``forPay - deliveryService - paidStorage - paidAcceptance - deduction
    - penalty + additionalPayment``.

For closed weekly reports this reconstruction matches the payout field from
WB's weekly report list on the tested data. For open weeks the same formula
over daily groups acts as a rolling forecast until the weekly report lands.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from sqlalchemy import func, select

from database.models import FinanceDetailedDaily
from database.session import get_session
from services.sheets.auth import get_sheets_service
from services.dds_finance_queue import enqueue_nightly_dds_finance_refresh
from utils.date_utils import msk_today


TITLE = "ДДС"

# Year selector cell.
B1_YEAR_RANGE = f"'{TITLE}'!B1"

# Row 5 columns where each month's WB receipts/forecast are written. The remaining
# columns (B = year value, F/J/N/R = quarter formulas) MUST stay untouched.
MONTH_COLUMN_BY_INDEX: dict[int, str] = {
    1: "C",
    2: "D",
    3: "E",
    4: "G",
    5: "H",
    6: "I",
    7: "K",
    8: "L",
    9: "M",
    10: "O",
    11: "P",
    12: "Q",
}

REVENUE_ROW = 5

# Allowed years on the dropdown (kept in sync with the helper that placed
# the data validation rule on B1). Used as a sanity check.
ALLOWED_YEARS = {2026, 2027, 2028}


# Sheet layout: 4 groups of 4 columns each. Inside one group: position 0
# is the first month of a quarter, 1 — second, 2 — third, 3 — quarter
# total. The whole-year column is B. Used by the formula-extension
# helper to clone Q1 formulas into Q2/Q3/Q4.
QUARTER_GROUPS: list[tuple[str, str, str, str]] = [
    ("C", "D", "E", "F"),  # Q1
    ("G", "H", "I", "J"),  # Q2
    ("K", "L", "M", "N"),  # Q3
    ("O", "P", "Q", "R"),  # Q4
]
COLUMN_TO_INDEX: dict[str, int] = {
    "B": 0,
    "C": 1, "D": 2, "E": 3, "F": 4,
    "G": 5, "H": 6, "I": 7, "J": 8,
    "K": 9, "L": 10, "M": 11, "N": 12,
    "O": 13, "P": 14, "Q": 15, "R": 16,
}
# Columns we MUST NOT touch with the formula-extension pass even when
# their cells are empty: B is the yearly total formula (always set in
# the template), and row 5 holds raw WB receipt values written elsewhere.
EXTEND_SKIP_ROWS: set[int] = {5}


# ─── helpers ────────────────────────────────────────────────────────────────


async def _run_sync(func_call):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, func_call)


async def _read_year_from_sheet(service, spreadsheet_id: str) -> int | None:
    """Return the integer in ``'ДДС'!B1`` or ``None`` if the cell is
    empty / non-numeric.
    """
    resp = await _run_sync(
        service.spreadsheets()
        .values()
        .get(spreadsheetId=spreadsheet_id, range=B1_YEAR_RANGE)
        .execute
    )
    values = resp.get("values") or []
    if not values or not values[0]:
        return None
    raw = str(values[0][0]).strip()
    if not raw:
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    raw = str(value).strip().replace(" ", "").replace(",", ".")
    if not raw:
        return 0.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    raw = str(value).strip()
    if not raw:
        return None
    raw = raw.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(raw).date()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _payment_like_amount(row: FinanceDetailedDaily) -> float:
    return (
        float(row.for_pay or 0.0)
        - float(row.delivery_service or 0.0)
        - float(row.paid_storage or 0.0)
        - float(row.paid_acceptance or 0.0)
        - float(row.deduction or 0.0)
        - float(row.penalty or 0.0)
        + float(row.additional_payment or 0.0)
    )


async def _collect_dds_receipts_by_month_from_db(
    spreadsheet_id: str,
    year: int,
) -> dict[int, float]:
    """Aggregate row 5 from finance-detailed rows already cached in PostgreSQL.

    Weekly reports and provisional daily reports are both grouped by
    ``reportId/dateFrom/dateTo/createDate/reportType``. When a weekly report
    later replaces the daily rows for the same dates, this aggregation
    automatically switches from forecast to fact.
    """
    fetch_from = date(year, 1, 1) - timedelta(days=7)
    fetch_to = date(year, 12, 31)

    async with get_session() as session:
        result = await session.execute(
            select(FinanceDetailedDaily).where(
                FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                FinanceDetailedDaily.report_date >= fetch_from,
                FinanceDetailedDaily.report_date <= fetch_to,
            )
        )
        rows = list(result.scalars().all())

    groups: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        report_id = int(row.report_id or 0)
        report_type = int(row.report_type or 0)
        report_date = row.report_date
        date_from = row.date_from or report_date
        date_to = row.date_to or report_date
        create_date = row.create_date or date_to or report_date
        key = (
            report_id if report_id > 0 else f"date:{date_from.isoformat()}:{report_type}",
            date_from,
            date_to,
            create_date,
            report_type,
        )
        bucket = groups.get(key)
        if bucket is None:
            bucket = {
                "cash_date": create_date,
                "amount": 0.0,
            }
            groups[key] = bucket
        bucket["amount"] += _payment_like_amount(row)

    by_month: dict[int, float] = defaultdict(float)
    for bucket in groups.values():
        cash_date = bucket["cash_date"]
        if cash_date is None or cash_date.year != year:
            continue
        by_month[cash_date.month] += float(bucket["amount"] or 0.0)

    return {month: round(amount, 2) for month, amount in by_month.items()}


async def _enqueue_dds_finance_refresh_for_nightly(
    spreadsheet_id: str,
    target_date: date,
) -> None:
    enqueued = await enqueue_nightly_dds_finance_refresh(spreadsheet_id, target_date)
    if enqueued:
        logger.info(
            f"ДДС nightly: enqueued finance refresh for spreadsheet={spreadsheet_id} target_date={target_date}"
        )


def _round_or_zero(value: float) -> float:
    if value is None:
        return 0.0
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


# ─── formula extension (lazy by month) ──────────────────────────────────────


def _shift_formula(
    formula: str, src_quarter_idx: int, dst_quarter_idx: int, target_month: int
) -> str:
    """Translate a formula written for quarter ``src_quarter_idx`` (0..3)
    into the same formula for quarter ``dst_quarter_idx``.

    Two transforms are applied:

    1. Self-references to Q1's columns are remapped column-by-column.
       Example for src=0, dst=1: ``C8:E8`` → ``G8:I8``,
       ``F4`` → ``J4``.
    2. The hard-coded month number inside ``DATE($B$1;<n>;1)`` is
       replaced with ``target_month``.
    """
    src_cols = QUARTER_GROUPS[src_quarter_idx]
    dst_cols = QUARTER_GROUPS[dst_quarter_idx]
    column_map = dict(zip(src_cols, dst_cols))

    # Step 1: remap column letters used as A1 references to other cells
    # on the ДДС sheet itself. We must NOT touch references inside
    # 'Операции'!... (single-quoted) — only bare column letters.
    # The simplest correct approach: tokenize the formula by quoted
    # segments and only rewrite the unquoted parts.
    out_parts: list[str] = []
    i = 0
    n = len(formula)
    while i < n:
        ch = formula[i]
        if ch == "'":
            j = formula.find("'", i + 1)
            if j == -1:
                out_parts.append(formula[i:])
                break
            out_parts.append(formula[i : j + 1])
            i = j + 1
            continue
        if ch == '"':
            j = formula.find('"', i + 1)
            if j == -1:
                out_parts.append(formula[i:])
                break
            out_parts.append(formula[i : j + 1])
            i = j + 1
            continue
        # Bare segment: collect until next quote
        j = i
        while j < n and formula[j] not in ("'", '"'):
            j += 1
        segment = formula[i:j]
        # Replace whole-letter references like C, D, E, F when followed
        # by a digit or colon, and that letter is in our src column
        # map. Use word-boundary regex to avoid partial hits.
        def _replace(match: re.Match) -> str:
            letter = match.group(0)
            return column_map.get(letter, letter)

        pattern = r"(?<![A-Za-z\$])(" + "|".join(src_cols) + r")(?=\d|:|\$)"
        segment = re.sub(pattern, _replace, segment)
        out_parts.append(segment)
        i = j

    shifted = "".join(out_parts)

    # Step 2: replace the month number inside DATE(...)
    # Q1 formulas use months 1, 2, 3 — we need to figure out the
    # original month and replace it. Original month is determined by
    # which column inside Q1 the formula lives:
    #   src=0 cols C,D,E -> months 1,2,3
    #   src=0 quarter col F -> SUM, no DATE
    # For shifting Q1 col M (1..3) to dst quarter col target_month, we
    # know exactly which DATE(...;<n>;1) to look for. The
    # substitution is targeted: replace any DATE($B$1;<src_month>;1)
    # with DATE($B$1;<target_month>;1). Source month is implicit in
    # the formula and matches its quarter slot.
    # Determine src_month from the column index: src cols C/D/E are
    # months 1/2/3; for quarter total (F) there is no DATE. Caller
    # passes target_month directly; for src month we use the position
    # within the quarter group.
    # Actually the formula in C uses month=1, in D month=2, in E
    # month=3 — so the position-to-month map for Q1 is 1,2,3. The
    # caller provides position (column inside src quarter) implicitly
    # via the formula content. We extract it with regex.
    def _replace_date(match: re.Match) -> str:
        return f"DATE($B$1;{target_month};1)"

    shifted = re.sub(r"DATE\(\$B\$1;\d+;1\)", _replace_date, shifted)
    return shifted


def _months_available(year: int, today: date) -> set[int]:
    """Return the set of months 1..12 in ``year`` that have already
    started on or before ``today``. A month is considered available
    once its first day is in the past.
    """
    if year < today.year:
        return set(range(1, 13))
    if year > today.year:
        return set()
    return set(range(1, today.month + 1))


def _src_quarter_index_of(month: int) -> int:
    """Position of ``month`` inside its quarter (0..2). Used to pick
    the right Q1 column to clone."""
    return (month - 1) % 3


async def _read_formulas_block(
    service, spreadsheet_id: str, *, last_row: int = 87
) -> list[list[str]]:
    """Read the full formula matrix for B1..R{last_row} of the ДДС
    sheet so we can clone Q1 patterns into the rest.
    """
    resp = await _run_sync(
        service.spreadsheets()
        .values()
        .get(
            spreadsheetId=spreadsheet_id,
            range=f"'{TITLE}'!B1:R{last_row}",
            valueRenderOption="FORMULA",
        )
        .execute
    )
    rows = resp.get("values", []) or []
    # Pad rows up to last_row so callers can index by row directly.
    while len(rows) < last_row:
        rows.append([])
    return rows


async def _extend_formulas_for_year(
    service,
    spreadsheet_id: str,
    year: int,
    today: date,
    *,
    last_row: int = 87,
) -> int:
    """Ensure that every already-started month in ``year`` has a
    formula in row ``r`` whose Q1 sibling already has one. Empty cells
    of months that have NOT started stay empty.

    Returns the number of cell updates applied. Idempotent — re-running
    on a fully-extended sheet writes nothing.
    """
    available = _months_available(year, today)
    formulas = await _read_formulas_block(service, spreadsheet_id, last_row=last_row)

    cell_updates: list[dict] = []

    for row_idx in range(1, last_row + 1):
        if row_idx in EXTEND_SKIP_ROWS:
            continue
        row = formulas[row_idx - 1] if row_idx - 1 < len(formulas) else []

        # We index by column letter via COLUMN_TO_INDEX; row is 0-indexed
        # within B..R (so col B = index 0, C = 1, ...).
        def cell(letter: str) -> str:
            idx = COLUMN_TO_INDEX[letter]
            return row[idx] if idx < len(row) else ""

        for q_idx, (m1, m2, m3, qtot) in enumerate(QUARTER_GROUPS):
            target_months = (q_idx * 3 + 1, q_idx * 3 + 2, q_idx * 3 + 3)
            for col_pos, target_col in enumerate((m1, m2, m3)):
                target_month = target_months[col_pos]
                if target_month not in available:
                    continue
                src_col = QUARTER_GROUPS[0][col_pos]
                src_value = cell(src_col)
                dst_value = cell(target_col)
                # Only fill if the target is empty AND the source has a
                # formula to clone. We never overwrite a non-empty cell.
                if not isinstance(src_value, str) or not src_value.startswith("="):
                    continue
                if isinstance(dst_value, str) and dst_value.strip():
                    continue
                # Skip if Q1 itself is the target (q_idx == 0).
                if q_idx == 0:
                    continue
                shifted = _shift_formula(src_value, 0, q_idx, target_month)
                cell_updates.append(
                    {
                        "range": f"'{TITLE}'!{target_col}{row_idx}",
                        "values": [[shifted]],
                    }
                )

            # Quarter total column (F/J/N/R) — clone from F when the
            # quarter has at least one available month.
            if q_idx == 0:
                continue
            if not any(m in available for m in target_months):
                continue
            src_qtot_value = cell("F")
            dst_qtot_value = cell(qtot)
            if not isinstance(src_qtot_value, str) or not src_qtot_value.startswith("="):
                continue
            if isinstance(dst_qtot_value, str) and dst_qtot_value.strip():
                continue
            shifted_q = _shift_formula(src_qtot_value, 0, q_idx, target_months[0])
            cell_updates.append(
                {
                    "range": f"'{TITLE}'!{qtot}{row_idx}",
                    "values": [[shifted_q]],
                }
            )

    if cell_updates:
        await _run_sync(
            service.spreadsheets()
            .values()
            .batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={
                    "valueInputOption": "USER_ENTERED",
                    "data": cell_updates,
                },
            )
            .execute
        )
        logger.info(
            "ДДС formula extension: spreadsheet={} year={} added {} cells "
            "for months {}",
            spreadsheet_id,
            year,
            len(cell_updates),
            sorted(available),
        )
    return len(cell_updates)


# ─── public entry points ────────────────────────────────────────────────────


async def rebuild_year(
    spreadsheet_id: str,
    year: int | None = None,
    *,
    service=None,
) -> dict[str, float]:
    """Rewrite all 12 month cells of row 5 for the chosen year.

    If ``year`` is ``None``, the value is read from ``'ДДС'!B1``. Returns
    a dict ``{column: value}`` that was written, for logging/tests.
    """
    svc = service or get_sheets_service()

    if year is None:
        year = await _read_year_from_sheet(svc, spreadsheet_id)
        if year is None:
            raise ValueError(f"ДДС!B1 is empty or non-numeric in {spreadsheet_id}")

    if year not in ALLOWED_YEARS:
        logger.warning(
            "ДДС rebuild_year: year={} is outside the dropdown set {} — "
            "writing anyway",
            year,
            sorted(ALLOWED_YEARS),
        )

    receipts_by_month = await _collect_dds_receipts_by_month_from_db(spreadsheet_id, year)
    written: dict[str, float] = {}
    cell_updates: list[dict] = []
    for month in range(1, 13):
        col = MONTH_COLUMN_BY_INDEX[month]
        revenue = _round_or_zero(receipts_by_month.get(month, 0.0))
        written[col] = revenue
        cell_updates.append(
            {
                "range": f"'{TITLE}'!{col}{REVENUE_ROW}",
                "values": [[revenue]],
            }
        )

    if cell_updates:
        await _run_sync(
            svc.spreadsheets()
            .values()
            .batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={
                    "valueInputOption": "USER_ENTERED",
                    "data": cell_updates,
                },
            )
            .execute
        )

    # Make sure every month that has already started has its formulas
    # populated. The template only ships Q1 (Jan..Mar) and most of Q2,
    # so a fresh client sheet would otherwise miss June..December
    # forever. Idempotent — only fills empty cells.
    await _extend_formulas_for_year(svc, spreadsheet_id, year, msk_today())

    logger.info(
        "ДДС rebuild_year: spreadsheet={} year={} months={} row5_sum={:.2f}",
        spreadsheet_id,
        year,
        len(written),
        sum(written.values()),
    )
    return written


async def nightly_refresh(
    spreadsheet_id: str,
    target_date: date | None = None,
    *,
    service=None,
    enqueue_api: bool = True,
) -> dict[str, float] | None:
    """Update only the month cell that ``target_date`` falls in, and only
    when the year selector ``B1`` matches ``target_date.year``.

    Idempotent: rewriting the same value is a no-op. Returns the same
    structure as :func:`rebuild_year` (single-entry dict) or ``None`` if
    nothing was written (year mismatch).
    """
    svc = service or get_sheets_service()

    sheet_year = await _read_year_from_sheet(svc, spreadsheet_id)
    if sheet_year is None:
        logger.info(
            "ДДС nightly_refresh skipped: B1 has no usable year in {}",
            spreadsheet_id,
        )
        return None

    if target_date is None:
        target_date = msk_today()

    if target_date.year != sheet_year:
        logger.info(
            "ДДС nightly_refresh skipped: B1={} != target_date.year={} for {}",
            sheet_year,
            target_date.year,
            spreadsheet_id,
        )
        return None

    month = target_date.month
    col = MONTH_COLUMN_BY_INDEX[month]
    if enqueue_api:
        await _enqueue_dds_finance_refresh_for_nightly(spreadsheet_id, target_date)
    receipts_by_month = await _collect_dds_receipts_by_month_from_db(spreadsheet_id, sheet_year)
    revenue = _round_or_zero(receipts_by_month.get(month, 0.0))

    await _run_sync(
        svc.spreadsheets()
        .values()
        .batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "valueInputOption": "USER_ENTERED",
                "data": [
                    {
                        "range": f"'{TITLE}'!{col}{REVENUE_ROW}",
                        "values": [[revenue]],
                    }
                ],
            },
        )
        .execute
    )

    # Make sure that any newly-started month has its formulas in place.
    # On the night the calendar rolls over to a new month, this is the
    # only place that adds the formulas for it.
    await _extend_formulas_for_year(svc, spreadsheet_id, sheet_year, target_date)

    logger.info(
        "ДДС nightly_refresh: spreadsheet={} year={} month={} cell={}{} row5_value={:.2f}",
        spreadsheet_id,
        sheet_year,
        month,
        col,
        REVENUE_ROW,
        revenue,
    )
    return {col: revenue}


# ─── CLI ────────────────────────────────────────────────────────────────────


def _build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Rebuild the 'ДДС' sheet row 5 with real WB receipts.")
    p.add_argument("--spreadsheet-id", required=True)
    p.add_argument(
        "--mode",
        choices=("rebuild-year", "nightly"),
        default="rebuild-year",
    )
    p.add_argument(
        "--year",
        type=int,
        default=None,
        help="Override the year (default: read from B1).",
    )
    p.add_argument(
        "--target-date",
        type=date.fromisoformat,
        default=None,
        help="ISO date for nightly mode (default: today).",
    )
    return p


def _main() -> None:
    args = _build_argparser().parse_args()

    if args.mode == "rebuild-year":
        result = asyncio.run(rebuild_year(args.spreadsheet_id, args.year))
        for col, value in result.items():
            print(f"  {col}{REVENUE_ROW} = {value}")
    else:
        result = asyncio.run(
            nightly_refresh(args.spreadsheet_id, args.target_date)
        )
        if result is None:
            print("nightly skipped (year mismatch or no B1)")
        else:
            for col, value in result.items():
                print(f"  {col}{REVENUE_ROW} = {value}")


if __name__ == "__main__":
    _main()
