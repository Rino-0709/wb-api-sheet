"""Run on the worker with its Python/environment; inspect by default, --apply writes.

Only the two external-marketing rows in the verified BrandMart workbook change.
No WB requests, DB writes, full-sheet rebuilds or Apps Script updates are made.
"""

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import socket
import subprocess
import time

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from config import settings
from services.external_marketing import external_marketing_formula, normalize_external_target


SPREADSHEET_ID = "1fYiBIYyfmBdV2CIpH4CxSm-srgQvS4-mD2RDk0zr2GM"
SKU = "РНП по SKU"
CLUSTER = "РНП по склейке"
EXTERNAL = "Внешняя реклама и самовыкупы"
LABEL = "Затраты на внешний маркетинг"


def col_letter(number):
    result = ""
    while number:
        number, rest = divmod(number - 1, 26)
        result = chr(65 + rest) + result
    return result


def as_date(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return date(1899, 12, 30) + timedelta(days=int(value))
    return datetime.strptime(str(value), "%d.%m.%Y").date()


def daily_budget(placements, targets, day):
    targets = {normalize_external_target(target) for target in targets if target != ""}
    total = Decimal(0)
    for source in placements:
        row = list(source) + [""] * 13
        if not row[1] or not row[2] or not row[7]:
            continue
        if normalize_external_target(row[7]) not in targets:
            continue
        start, end = as_date(row[1]), as_date(row[2])
        budget = Decimal(str(row[6] or 0))
        if start <= day <= end and budget > 0:
            total += budget / Decimal((end - start).days + 1)
    return float(total)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    assert socket.gethostname() == "31562.example.ru", "Wrong worker"
    sql = (
        "BEGIN READ ONLY; SELECT json_build_object('id', id, 'client_id', client_id, "
        "'name', cabinet_name, 'spreadsheet_id', spreadsheet_id) FROM user_sheets "
        "WHERE id=8 AND client_id=11 AND is_active; COMMIT;"
    )
    output = subprocess.check_output(
        ["runuser", "-u", "postgres", "--", "psql", "-X", "-qAt", "-d", "wbstatistic", "-c", sql],
        text=True,
    )
    binding = json.loads(output)
    assert binding["spreadsheet_id"] == SPREADSHEET_ID
    assert binding["name"].lower() == "brandmart"
    credentials = Credentials.from_authorized_user_file(settings.google_token_file)
    if not credentials.valid:
        credentials.refresh(Request())
    service = build("sheets", "v4", credentials=credentials, cache_discovery=False)

    def read(ranges, render="FORMULA"):
        return service.spreadsheets().values().batchGet(
            spreadsheetId=SPREADSHEET_ID, ranges=ranges, valueRenderOption=render,
        ).execute()["valueRanges"]

    meta = service.spreadsheets().get(
        spreadsheetId=SPREADSHEET_ID, fields="sheets(properties)",
    ).execute()
    properties = {sheet["properties"]["title"]: sheet["properties"] for sheet in meta["sheets"]}
    assert properties[CLUSTER]["sheetId"] == 4
    assert properties[CLUSTER]["gridProperties"]["rowCount"] == 141
    inputs = [
        f"'{EXTERNAL}'!A1:M1000", "'Мои товары'!B4:P2502",
        "'Планирование'!A1:BA1002", "'План/Факт'!B2:C3", "'Дата'!A1:C5",
        f"'{SKU}'!B1:D4", f"'{CLUSTER}'!A1:D4", "'_Технический'!B4:B33",
    ]
    for title in (SKU, CLUSTER):
        last = col_letter(properties[title]["gridProperties"]["columnCount"])
        inputs += [f"'{title}'!E1:{last}5"]
    before_inputs = read(inputs)
    selectors = read([f"'{SKU}'!B1", f"'{CLUSTER}'!A1", "'_Технический'!B4:B33"], "UNFORMATTED_VALUE")
    selected_sku = selectors[0]["values"][0][0]
    selected_cluster = selectors[1]["values"][0][0]
    members = [row[0] for row in selectors[2].get("values", []) if row and row[0] != ""]
    assert selected_sku and selected_cluster and members, "Select a SKU and a populated group first"
    placements = read([f"'{EXTERNAL}'!A5:M1000"], "UNFORMATTED_VALUE")[0].get("values", [])
    changes, expected_rows, daily_counts = [], [], {}
    for title, row_number, targets in (
        (SKU, 110, [selected_sku]), (CLUSTER, 125, [selected_cluster, *members]),
    ):
        label = read([f"'{title}'!A{row_number}"], "UNFORMATTED_VALUE")[0]["values"][0][0]
        assert label == LABEL, "Unexpected row layout"
        max_col = col_letter(properties[title]["gridProperties"]["columnCount"])
        headers = read([f"'{title}'!E4:{max_col}5"], "UNFORMATTED_VALUE")[0]["values"]
        assert len(headers) == 2 and len(headers[0]) == len(headers[1])
        dates, weekdays = headers
        row_values, expected = [], []
        week_start, week_total, period_total, days = 5, 0.0, 0.0, 0
        refs = ["$B$1"] if title == SKU else ["$A$1"] + [
            f'IFERROR(INDEX(\'_Технический\'!$B$4:$B$33;{index});"")' for index in range(1, 31)
        ]
        for number, (day, weekday) in enumerate(zip(dates, weekdays), 5):
            col = col_letter(number)
            if weekday == "неделя":
                assert number > week_start, "Empty week"
                formula = f"=SUM({col_letter(week_start)}{row_number}:{col_letter(number - 1)}{row_number})"
                amount = week_total
                week_start, week_total = number + 1, 0.0
            else:
                formula = external_marketing_formula(f"{col}$4", refs)
                amount = daily_budget(placements, targets, as_date(day))
                period_total += amount
                week_total += amount
                days += 1
            if title == CLUSTER:
                formula = '=IF($A$1="";"";' + formula[1:] + ')'
            row_values.append(formula)
            expected.append(amount)
        assert days > 0
        daily_counts[title] = days
        last = col_letter(4 + len(dates))
        if title == SKU:
            # The old constructor froze C:D at zero; restore live summaries too.
            total = f'=IFERROR(SUMPRODUCT((E$5:{last}$5<>"неделя")*(ISNUMBER(E110:{last}110))*E110:{last}110);"-")'
            average = f'=IFERROR(IF(C110="-";"-";C110/SUMPRODUCT((E$5:{last}$5<>"неделя")*(ISNUMBER(E110:{last}110))));"-")'
            changes.append({"range": f"'{title}'!C110:{last}110", "values": [[total, average, *row_values]]})
            expected_rows.append([period_total, period_total / days, *expected])
        else:
            changes.append({"range": f"'{title}'!E125:{last}125", "values": [row_values]})
            expected_rows.append(expected)
    ranges = [item["range"] for item in changes]
    before_targets = read(ranges)
    batches = [{"valueInputOption": "USER_ENTERED", "data": [item]} for item in changes]
    batch_bytes = [len(json.dumps(body).encode()) for body in batches]
    assert max(batch_bytes) < 2_000_000, "Split large formula requests before applying"
    preview = {"spreadsheet_id": SPREADSHEET_ID, "ranges": ranges, "daily_columns": daily_counts,
               "request_bytes": batch_bytes}
    print(json.dumps(preview, ensure_ascii=False), flush=True)
    if not args.apply:
        return
    backup = Path("/root/wbstatistic-releases") / (
        "external-marketing-brandmart-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    )
    backup.mkdir(mode=0o700, exist_ok=False)
    snapshot = {"binding": binding, "inputs": before_inputs, "targets": before_targets, "changes": changes}
    with (backup / "before.json").open("x", encoding="utf-8") as stream:
        json.dump(snapshot, stream, ensure_ascii=False)
    (backup / "before.json").chmod(0o600)
    print(json.dumps({"backup": str(backup)}), flush=True)
    assert read(inputs) == before_inputs, "Inputs changed during preflight; not writing"
    assert read(ranges) == before_targets, "Target formulas changed during preflight; not writing"
    started = time.monotonic()
    for body in batches:
        service.spreadsheets().values().batchUpdate(spreadsheetId=SPREADSHEET_ID, body=body).execute()
    write_seconds = time.monotonic() - started
    valid = False
    for attempt in range(6):
        observed = read(ranges, "UNFORMATTED_VALUE")
        valid = True
        for actual_row, expected in zip(observed, expected_rows):
            actual = actual_row.get("values", [[]])[0]
            valid = valid and len(actual) == len(expected) and all(
                isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value - expected_value) < 1e-6
                for value, expected_value in zip(actual, expected)
            )
        if valid:
            break
        time.sleep(5)
    assert valid, f"Formula verification failed; inspect backup at {backup} before restoring targets"
    assert read(inputs) == before_inputs, "Inputs changed; do not overwrite concurrent user edits"
    totals = read([f"'{SKU}'!C110:D110", f"'{CLUSTER}'!C125:D125", f"'{CLUSTER}'!C127"], "UNFORMATTED_VALUE")
    assert abs(totals[1]["values"][0][0] - sum(
        value for value, weekday in zip(expected_rows[1], weekdays) if weekday != "неделя"
    )) < 1e-6
    report = {**preview, "verified": True, "inputs_unchanged": True, "write_seconds": round(write_seconds, 2),
              "verification_seconds": round(time.monotonic() - started, 2), "totals": totals,
              "apps_script_updated": False}
    (backup / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (backup / "result.json").chmod(0o600)
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
