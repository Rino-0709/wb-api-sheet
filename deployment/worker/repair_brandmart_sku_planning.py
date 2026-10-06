"""Repair only BrandMart SKU row 13 and Planning calendar; inspect by default.

Run using the worker venv from sheetsStatistic, optionally piping through stdin.
No WB requests, DB writes, full report rebuilds or changes to user inputs.
"""

import argparse
import asyncio
import calendar
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import subprocess
import time

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from config import settings
from scripts.build_planning_sheet import RU_MONTHS, _planning_day_headers
from services.sheets.rnp_sku_builder import Period, RnpSkuBuilder, _col_letter


SID = "1fYiBIYyfmBdV2CIpH4CxSm-srgQvS4-mD2RDk0zr2GM"
SKU = "РНП по SKU"
PLANNING = "Планирование"
VENDOR = "Альгитин_1л"
NM_ID = 412496871


def sql_rows(query):
    output = subprocess.check_output(
        ["runuser", "-u", "postgres", "--", "psql", "-X", "-qAt", "-d", "wbstatistic",
         "-c", "BEGIN READ ONLY; " + query + " COMMIT;"], text=True,
    )
    return output.strip().splitlines()


def planning_records():
    rows = sql_rows(
        "SELECT COALESCE(jsonb_agg(to_jsonb(p) ORDER BY p.id),'[]'::jsonb) "
        f"FROM manual_input_value p WHERE spreadsheet_id='{SID}' "
        "AND entity_type IN ('planning','planning_variant','planning_snapshot','planning_snapshot_variant');"
    )
    return json.loads(rows[0])


def cell_map(value_range):
    return {(row, col): value for row, values in enumerate(value_range.get("values", []), 1)
            for col, value in enumerate(values, 1) if value != ""}


def header_day(value):
    if isinstance(value, (int, float)):
        return date(1899, 12, 30) + timedelta(days=int(value))
    return datetime.strptime(value, "%d.%m.%Y").date()


def expected_plans(records, days):
    key = f"{NM_ID}|vendor:{VENDOR}|size:"
    fields = {}
    for kind in ("planning_snapshot_variant", "planning_variant"):
        for row in records:
            if row["entity_type"] == kind and row["entity_key"] == key:
                raw = row["value_json"]
                try:
                    raw = json.loads(raw)
                except (ValueError, TypeError):
                    pass
                fields[row["report_date"], row["field_key"]] = raw
    result = {}
    for day in days:
        raw = fields.get((day.replace(day=1).isoformat(), f"day_{day.day:02d}"))
        if raw not in (None, ""):
            result[day.isoformat()] = round(float(str(raw).replace(" ", "").replace("\u00a0", "").replace(",", ".")))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    assert socket.gethostname() == "31562.example.ru", "Wrong worker"
    binding, running = sql_rows(
        "SELECT json_build_object('id',id,'client_id',client_id,'name',cabinet_name,"
        "'spreadsheet_id',spreadsheet_id) FROM user_sheets WHERE id=8 AND client_id=11 AND is_active; "
        "SELECT count(*) FROM client_sync_job WHERE status::text='running';"
    )
    binding = json.loads(binding)
    assert binding["spreadsheet_id"] == SID and binding["name"].lower() == "brandmart"
    assert running == "0", "Wait for running sync jobs"
    records = planning_records()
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
    reports = [f"'{title}'!A1:{_col_letter(props[title]['gridProperties']['columnCount'] - 1)}"
               f"{props[title]['gridProperties']['rowCount']}" for title in (SKU, PLANNING)]
    inputs = ["'Внешняя реклама и самовыкупы'!A1:M1000", "'Мои товары'!B4:P2502",
              "'РНП по склейке'!A1:DC141", "'План/Факт'!B2:C3", "'Дата'!A1:C5", "'_Технический'!B4:B33"]
    before_inputs, before_reports = read(inputs), read(reports)
    effective = read(reports, "UNFORMATTED_VALUE")
    sku, planning = map(cell_map, effective)
    assert sku.get((1, 2)) == VENDOR, "Selected SKU changed"
    last_col = max(col for row, col in sku if row == 4 and col >= 5)
    daily = {col: header_day(sku[4, col]) for col in range(5, last_col + 1) if sku.get((5, col)) != "неделя"}
    days = list(daily.values())
    period = Period(min(days), max(days))
    assert days == [period.date_from + timedelta(days=i) for i in range((period.date_to - period.date_from).days + 1)]
    months = {day.replace(day=1).isoformat() for day in days}
    assert months <= {row["report_date"] for row in records if row["entity_type"] == "planning_snapshot_variant"}, "Missing snapshots; no DB writes allowed"
    builder = RnpSkuBuilder()
    builder._svc = service
    plans = asyncio.run(builder._load_planning_qty(SID, NM_ID, period, vendor_code=VENDOR))
    assert plans == expected_plans(records, days), "Resolved plans differ from independent DB check"
    assert records == planning_records(), "Planning records changed"
    anchor = date(int(planning[2, 41]), RU_MONTHS.index(planning[2, 42]), 1)
    days_in_month = calendar.monthrange(anchor.year, anchor.month)[1]
    headers = _planning_day_headers(anchor, days_in_month)
    selected_rows = [row for row, col in planning if col == 3 and planning[row, col] == VENDOR and row >= 7]
    assert len(selected_rows) == 1, "Ambiguous planning article"
    plan_row = selected_rows[0]
    for day in range(1, days_in_month + 1):
        key = anchor.replace(day=day).isoformat()
        assert planning.get((plan_row, 9 + day), "") == plans.get(key, ""), "Existing daily planning values differ"

    values = list(builder._summary_formulas_for_row(13, _col_letter(last_col - 1))[1:])
    numeric_plans = list(plans.values())
    expected = {(13, 3): sum(numeric_plans), (13, 4): sum(numeric_plans) / len(numeric_plans)}
    week_start, weeks = 5, 0
    for col in range(5, last_col + 1):
        if col in daily:
            value = plans.get(daily[col].isoformat(), "")
            values.append(value)
            expected[13, col] = value
        else:
            first, last = _col_letter(week_start - 1), _col_letter(col - 2)
            values.append(f'=IFERROR(SUM({first}13:{last}13);"")')
            expected[13, col] = sum(plans.get(daily[c].isoformat(), 0) for c in range(week_start, col))
            week_start, weeks = col + 1, weeks + 1
    expected_headers = {(row + 5, col + 10): value for row, items in enumerate(headers) for col, value in enumerate(items)}
    changes = [{"range": f"'{SKU}'!C13:{_col_letter(last_col - 1)}13", "values": [values]},
               {"range": f"'{PLANNING}'!J5:AN6", "values": headers}]
    preview = {"spreadsheet_id": SID, "sku": VENDOR, "days": len(days), "weeks": weeks,
               "date_from": str(period.date_from), "date_to": str(period.date_to),
               "plan_total": sum(numeric_plans), "planning_month": str(anchor),
               "month_plan": planning.get((plan_row, 9)), "first_weekday": headers[1][0]}
    print(json.dumps(preview, ensure_ascii=False), flush=True)
    if not args.apply:
        return
    backup = Path("/root/wbstatistic-releases") / (
        "sku-planning-brandmart-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    backup.mkdir(mode=0o700, exist_ok=False)
    snapshot = {"binding": binding, "records": records, "reports": before_reports, "inputs": before_inputs,
                "effective_reports": effective, "targets": read([item["range"] for item in changes]), "changes": changes}
    (backup / "before.json").write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    (backup / "before.json").chmod(0o600)
    print(json.dumps({"backup": str(backup)}), flush=True)
    assert read(inputs) == before_inputs and read(reports) == before_reports and planning_records() == records, "Concurrent edits; no write"
    started = time.monotonic()
    service.spreadsheets().values().batchUpdate(
        spreadsheetId=SID, body={"valueInputOption": "USER_ENTERED", "data": changes},
    ).execute()
    write_seconds = time.monotonic() - started
    valid = False
    for attempt in range(6):
        actual = list(map(cell_map, read(reports, "UNFORMATTED_VALUE")))
        valid = all(
            abs(actual[index].get(position, float("inf")) - value) < 1e-6
            if isinstance(value, (int, float)) and isinstance(actual[index].get(position), (int, float))
            else actual[index].get(position, "") == value
            for index, expected_cells in enumerate((expected, expected_headers))
            for position, value in expected_cells.items()
        )
        if valid:
            break
        time.sleep(5)
    assert valid, f"Readback differs; inspect backup {backup}"
    assert read(inputs) == before_inputs and planning_records() == records, "Inputs or DB changed; do not overwrite concurrent edits"
    after_reports = read(reports)
    for before, after, allowed in zip(before_reports, after_reports, (expected, expected_headers)):
        assert {k: v for k, v in cell_map(before).items() if k not in allowed} == {
            k: v for k, v in cell_map(after).items() if k not in allowed
        }, "Cells outside repair changed"
    result = {**preview, "verified": True, "inputs_db_and_other_cells_unchanged": True,
              "write_seconds": round(write_seconds, 2), "verification_seconds": round(time.monotonic() - started, 2)}
    (backup / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (backup / "result.json").chmod(0o600)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
