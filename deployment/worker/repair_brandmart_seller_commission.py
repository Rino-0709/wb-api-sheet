"""Guarded fee-only BrandMart refresh using the real constructors in capture mode.

Inspect first, then --apply. No WB calls, DB writes or full workbook refreshes.
Run beside repair_brandmart_commission_signs.py with the worker on PYTHONPATH.
"""

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import socket
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from sqlalchemy import event
from sqlalchemy.orm import Session

from config import settings
from database.engine import engine
from services.sheets import rnp_cluster_builder as cluster
from services.sheets.rnp_sku_builder import (
    RnpSkuBuilder, Period, _build_header_columns, _col_letter, _col_idx,
)
from services.storage import rnp_sku_metrics as sku
from services.wb_commission import sale_fees
from repair_brandmart_commission_signs import (
    SID, SKU, CLUSTER, VENDOR, NM_ID, MEMBERS, sql_rows, cells, header_day, close,
)


def read_only(session, transaction, connection):
    connection.exec_driver_sql("SET TRANSACTION READ ONLY")


event.listen(Session, "after_begin", read_only)


def fingerprint():
    result = []
    for table in ("finance_detailed_daily", "funnel_daily", "manual_input_value"):
        result += sql_rows(
            "SELECT md5(COALESCE(string_agg(to_jsonb(p)::text,'' ORDER BY id),'')) "
            f"FROM {table} p WHERE spreadsheet_id='{SID}';"
        )
    return result


class CaptureSheets:
    def __init__(self, service):
        self.service = service
        self.cells = {}

    def spreadsheets(self):
        return self

    def values(self):
        return self

    def get(self, **kwargs):
        assert kwargs["spreadsheetId"] == SID
        return self.service.spreadsheets().get(**kwargs)

    def batchGet(self, **kwargs):
        assert kwargs["spreadsheetId"] == SID
        return self.service.spreadsheets().values().batchGet(**kwargs)

    def batchUpdate(self, **kwargs):
        assert kwargs["spreadsheetId"] == SID
        for item in kwargs["body"].get("data", []):
            if not item["range"].startswith(f"'{CLUSTER}'!"):
                continue
            match = re.match(r"'[^']+'!([A-Z]+)(\d+)", item["range"])
            assert match, item["range"]
            col, row = _col_idx(match[1]) + 1, int(match[2])
            for y, values in enumerate(item["values"]):
                for x, value in enumerate(values):
                    if value is not None:
                        self.cells[row + y, col + x] = value
        return SimpleNamespace(execute=lambda: {})


async def run_sync(callback):
    return callback()


async def predict(service, cluster_id, periods):
    old_fees = lambda row: (float(row.get("vw") or 0) + float(row.get("vwNds") or 0),
                            float(row.get("acquiringFee") or 0))
    predictions = []
    try:
        for calculator in (old_fees, sale_fees):
            with patch.object(sku, "sale_fees", calculator):
                sku_metrics = await sku.RnpSkuMetricsService().build_metrics(
                    SID, NM_ID, VENDOR, *periods[0], {},
                )
            captured = CaptureSheets(service)
            # Planning is unrelated to these target rows; suppress snapshot writes.
            with patch.object(cluster, "sale_fees", calculator), patch(
                "scripts.build_planning_sheet.load_or_build_planning_snapshot",
                AsyncMock(return_value=({}, {})),
            ):
                await cluster.create_rnp_cluster_sheet(
                    SimpleNamespace(_svc=captured, _run_sync=run_sync), SID, cluster_id,
                    *periods[1], fast_values_only=True, skip_formatting=True,
                )
            predictions.append((sku_metrics, captured.cells))
        return predictions
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    assert socket.gethostname() == "31562.example.ru"
    binding, running = sql_rows(
        "SELECT json_build_object('id',id,'client_id',client_id,'name',cabinet_name,"
        "'spreadsheet_id',spreadsheet_id) FROM user_sheets WHERE id=8 AND client_id=11 AND is_active; "
        "SELECT count(*) FROM client_sync_job WHERE status::text='running';"
    )
    binding = json.loads(binding)
    assert binding["spreadsheet_id"] == SID and binding["name"].lower() == "brandmart"
    assert running == "0", "Wait for sync jobs"
    before_db = fingerprint()
    credentials = Credentials.from_authorized_user_file(settings.google_token_file)
    if not credentials.valid:
        credentials.refresh(Request())
    service = build("sheets", "v4", credentials=credentials, cache_discovery=False)

    def read(ranges, render="FORMULA"):
        return service.spreadsheets().values().batchGet(
            spreadsheetId=SID, ranges=ranges, valueRenderOption=render,
        ).execute()["valueRanges"]

    meta = service.spreadsheets().get(spreadsheetId=SID, fields="sheets(properties)").execute()
    props = {item["properties"]["title"]: item["properties"] for item in meta["sheets"]}
    assert props[SKU]["gridProperties"]["rowCount"] == 126
    assert props[CLUSTER]["gridProperties"]["rowCount"] == 141
    reports = [f"'{title}'!A1:{_col_letter(props[title]['gridProperties']['columnCount'] - 1)}"
               f"{props[title]['gridProperties']['rowCount']}" for title in (SKU, CLUSTER)]
    inputs = ["'Мои товары'!B4:P2502", "'_Технический'!B4:B33",
              "'Внешняя реклама и самовыкупы'!A1:M1000", "'Планирование'!A1:BA1002",
              "'Дата'!A1:C5", "'План/Факт'!B2:C3"]
    before_inputs, before = read(inputs), read(reports)
    effective = read(reports, "UNFORMATTED_VALUE")
    raw, actual = list(map(cells, before)), list(map(cells, effective))
    assert actual[0].get((1, 2)) == VENDOR and str(actual[1].get((1, 1))) == "1"
    product_rows, member_rows = read(inputs[:2], "UNFORMATTED_VALUE")
    assert {r[0] for r in member_rows.get("values", []) if r and r[0]} == set(MEMBERS)
    for row in product_rows.get("values", []):
        if len(row) > 11 and row[11] in MEMBERS:
            assert len(row) <= 13 or row[13] == "", "Scoped repair requires the verified blank costs"

    last_cols = [max(c for r, c in report if r == 4 and c >= 5) for report in actual]
    days = [{c: header_day(report[4, c]) for c in range(5, last + 1)
             if report.get((5, c)) != "неделя"} for report, last in zip(actual, last_cols)]
    periods = [(min(day_map.values()), max(day_map.values())) for day_map in days]
    old, new = asyncio.run(predict(service, props[CLUSTER]["sheetId"], periods))

    targets = ((118, 119, 120, 125, 126), (133, 134, 135, 141))
    updated = [dict(report) for report in raw]
    expected = [{}, {}]
    for c, day in days[0].items():
        previous, current = old[0][day.isoformat()], new[0][day.isoformat()]
        for row, field in ((118, "wb_commission_rub"), (119, "acquiring_rub"),
                           (125, "avg_profit_per_sale_rub"), (126, "profit_day_rub")):
            prior, value = getattr(previous, field), getattr(current, field)
            observed = actual[0].get((row, c), "")
            if value is None:
                if prior is None:
                    assert observed in ("", "-"), (row, c, observed)
                else:
                    updated[0][row, c] = "-" if row == 125 else ""
                    assert close(observed, prior) or observed == updated[0][row, c], (row, c, observed, prior)
                    expected[0][row, c] = updated[0][row, c]
                continue
            # Only replace values reproduced by the previous or new calculation.
            assert close(observed, prior) or close(observed, value), (SKU, row, c, observed, prior, value)
            if isinstance(raw[0].get((row, c)), str) and raw[0][row, c].startswith("="):
                assert row == 126 and not value and not prior
                continue
            updated[0][row, c] = value
            expected[0][row, c] = value
        expected[0][120, c] = round(current.wb_commission_rub + current.acquiring_rub, 2)

    for c in days[1]:
        for row in targets[1]:
            prior, value = old[1].get((row, c), ""), new[1].get((row, c), "")
            observed = actual[1].get((row, c), "")
            assert close(observed, prior) or close(observed, value), (CLUSTER, row, c, observed, prior, value)
            updated[1][row, c] = value
            expected[1][row, c] = value

    # Keep the report's established weekly and overall formulas. SKU profits are numeric.
    columns = _build_header_columns(Period(*periods[0]))
    matrix = [[""] * len(columns) for _ in range(121)]
    week_start = 5
    for c in range(5, last_cols[0] + 1):
        if c in days[0]:
            continue
        RnpSkuBuilder()._fill_weekly_column(matrix, c - 5, columns, week_start - 5, new[0])
        updated[0][126, c] = matrix[126 - 6][c - 5]
        updated[0][125, c] = matrix[125 - 6][c - 5]
        expected[0][126, c], expected[0][125, c] = updated[0][126, c], updated[0][125, c]
        week_start = c + 1

    changes = []
    for i, title in enumerate((SKU, CLUSTER)):
        for row in targets[i]:
            if i == 0:
                _, total, average = RnpSkuBuilder()._summary_formulas_for_row(row, _col_letter(last_cols[i] - 1))
                updated[i][row, 3], updated[i][row, 4] = total, average
            changes.append({"range": f"'{title}'!C{row}:{_col_letter(last_cols[i] - 1)}{row}",
                            "values": [[updated[i].get((row, c), "") for c in range(3, last_cols[i] + 1)]]})

        week_start = 5
        for c in range(5, last_cols[i] + 1):
            if c in days[i]:
                continue
            for row in targets[i]:
                if i == 0 and row in (125, 126):
                    continue
                formula = str(updated[i].get((row, c), ""))
                assert "ABS(" not in formula.upper() and ("SUM(" in formula or "СУММ(" in formula)
                values = [expected[i].get((row, dc), actual[i].get((row, dc), ""))
                          for dc in range(week_start, c)]
                numbers = [v for v in values if isinstance(v, (int, float))]
                expected[i][row, c] = sum(numbers) if numbers or i == 0 else "-"
            week_start = c + 1
        for row in targets[i]:
            values = [expected[i].get((row, c), actual[i].get((row, c), "")) for c in days[i]]
            numbers = [v for v in values if isinstance(v, (int, float))]
            expected[i][row, 3] = "" if row == 125 else sum(numbers) if numbers else "-"
            if "<>0" in str(updated[i].get((row, 4), "")):
                numbers = [v for v in numbers if v != 0]
            expected[i][row, 4] = sum(numbers) / len(numbers) if numbers else "-"

    preview = {title: {"days": len(day_map), "period": [str(v) for v in periods[i]],
                       "first_fees": [expected[i][row, min(day_map)] for row in targets[i][:3]]}
               for i, (title, day_map) in enumerate(zip((SKU, CLUSTER), days))}
    assert read(inputs) == before_inputs and read(reports) == before and fingerprint() == before_db
    print(json.dumps({"preview": preview, "apply": args.apply}, ensure_ascii=False), flush=True)
    if not args.apply:
        return
    backup = Path("/root/wbstatistic-releases") / ("seller-commission-brandmart-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    backup.mkdir(mode=0o700, exist_ok=False)
    path = backup / "before.json"
    path.write_text(json.dumps({"binding": binding, "db": before_db, "reports": before,
                               "effective": effective, "inputs": before_inputs, "changes": changes}, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)
    assert sql_rows("SELECT count(*) FROM client_sync_job WHERE status::text='running';") == ["0"]
    started = time.monotonic()
    service.spreadsheets().values().batchUpdate(
        spreadsheetId=SID, body={"valueInputOption": "USER_ENTERED", "data": changes},
    ).execute()
    for _ in range(8):
        after_values = list(map(cells, read(reports, "UNFORMATTED_VALUE")))
        errors = [(i, pos, after_values[i].get(pos, ""), value) for i in range(2)
                  for pos, value in expected[i].items() if not close(after_values[i].get(pos, ""), value)]
        if not errors:
            break
        time.sleep(4)
    assert not errors, f"Readback mismatch {errors[:5]}; backup: {backup}"
    assert read(inputs) == before_inputs and fingerprint() == before_db
    for i, after in enumerate(map(cells, read(reports))):
        untouched = lambda values: {pos: v for pos, v in values.items()
                                   if not (pos[0] in targets[i] and 3 <= pos[1] <= last_cols[i])}
        assert untouched(after) == untouched(raw[i]), "Out-of-scope cells changed"
    result = {"verified": True, "manual_data_db_and_other_cells_unchanged": True,
              "seconds": round(time.monotonic() - started, 2), "preview": preview}
    path = backup / "result.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    path.chmod(0o600)
    print(json.dumps({"backup": str(backup), **result}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
