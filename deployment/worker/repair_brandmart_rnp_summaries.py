"""Worker-only BrandMart summary repair; inspect by default, --apply writes.

No WB requests, DB writes, input edits or full report rebuilds. Run from the
worker working directory with its Python, including when piped through stdin.
"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import subprocess
import time

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from config import settings
from services.sheets.rnp_sku_builder import RnpSkuBuilder, _col_letter


SPREADSHEET_ID = "1fYiBIYyfmBdV2CIpH4CxSm-srgQvS4-mD2RDk0zr2GM"
SKU = "РНП по SKU"
CLUSTER = "РНП по склейке"


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def cell_map(value_range):
    return {(row, col): value for row, values in enumerate(value_range.get("values", []), 1)
            for col, value in enumerate(values, 1) if value != ""}


def expected_sku_summaries(cells, last_col):
    """Independent arithmetic check using existing daily cells, not formula output."""
    daily_cols = [col for col in range(5, last_col + 1) if cells.get((5, col)) != "неделя"]
    result = {}

    def values(row):
        return [cells[row, col] for col in daily_cols if numeric(cells.get((row, col)))]

    for row in range(6, 127):
        if row in RnpSkuBuilder.BLANK_SUMMARY_ROWS:
            total, average = "", ""
        elif row == 21:
            revenue, orders = values(9), values(6)
            total, average = "", sum(revenue) / sum(orders) if revenue and orders and sum(orders) else "-"
        else:
            days = values(row)
            fallback = 0 if row in {18, 19, 69, 95} else "-"
            total = sum(days) if days else fallback
            average = sum(days) / len(days) if days else fallback
            if row in RnpSkuBuilder.C_ONLY_BLANK_ROWS or row == 95:
                total = ""
        result[row, 3], result[row, 4] = total, average
    return result


def weekly_logistics_changes(cells, last_col):
    changes, expected = [], {}
    start = 5
    for col in range(5, last_col + 1):
        if cells.get((5, col)) != "неделя":
            continue
        assert col > start, "Empty week"
        formulas = []
        for row in (136, 137, 138):
            first, last = _col_letter(start - 1), _col_letter(col - 2)
            span = f"{first}{row}:{last}{row}" if first != last else f"{first}{row}"
            formulas.append([f'=IF($A$1="";"";IF(COUNT({span})>0;SUM({span});"-"))'])
            days = [cells[row, day] for day in range(start, col) if numeric(cells.get((row, day)))]
            expected[row, col] = sum(days) if days else "-"
        letter = _col_letter(col - 1)
        changes.append({"range": f"'{CLUSTER}'!{letter}136:{letter}138", "values": formulas})
        start = col + 1
    assert changes, "No weekly columns"
    return changes, expected


def verify_cells(actual, expected):
    for position, value in expected.items():
        observed = actual.get(position, "")
        if numeric(value):
            if not numeric(observed) or abs(observed - value) > 1e-6:
                return False
        elif observed != value:
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    assert socket.gethostname() == "31562.example.ru", "Wrong worker"
    sql = (
        "BEGIN READ ONLY; SELECT json_build_object('id',id,'client_id',client_id,"
        "'name',cabinet_name,'spreadsheet_id',spreadsheet_id) FROM user_sheets "
        "WHERE id=8 AND client_id=11 AND is_active; "
        "SELECT count(*) FROM client_sync_job WHERE status::text='running'; COMMIT;"
    )
    lines = subprocess.check_output(
        ["runuser", "-u", "postgres", "--", "psql", "-X", "-qAt", "-d", "wbstatistic", "-c", sql],
        text=True,
    ).strip().splitlines()
    binding = json.loads(lines[0])
    assert binding["spreadsheet_id"] == SPREADSHEET_ID and binding["name"].lower() == "brandmart"
    assert lines[1] == "0", "Wait for running sync jobs"
    credentials = Credentials.from_authorized_user_file(settings.google_token_file)
    if not credentials.valid:
        credentials.refresh(Request())
    service = build("sheets", "v4", credentials=credentials, cache_discovery=False)

    def read(ranges, render="FORMULA"):
        return service.spreadsheets().values().batchGet(
            spreadsheetId=SPREADSHEET_ID, ranges=ranges, valueRenderOption=render,
        ).execute()["valueRanges"]

    meta = service.spreadsheets().get(spreadsheetId=SPREADSHEET_ID, fields="sheets(properties)").execute()
    props = {sheet["properties"]["title"]: sheet["properties"] for sheet in meta["sheets"]}
    assert props[CLUSTER]["sheetId"] == 4 and props[CLUSTER]["gridProperties"]["rowCount"] == 141
    assert props[SKU]["gridProperties"]["rowCount"] == 126
    reports = [f"'{title}'!A1:{_col_letter(props[title]['gridProperties']['columnCount'] - 1)}{rows}"
               for title, rows in ((SKU, 126), (CLUSTER, 141))]
    inputs = ["'Внешняя реклама и самовыкупы'!A1:M1000", "'Мои товары'!B4:P2502",
              "'Планирование'!A1:BA1002", "'План/Факт'!B2:C3", "'Дата'!A1:C5", "'_Технический'!B4:B33"]
    before_inputs, before_reports = read(inputs), read(reports)
    source_values = read(reports, "UNFORMATTED_VALUE")
    sku, cluster = [cell_map(item) for item in source_values]
    assert sku.get((1, 2)) and cluster.get((1, 1)), "Select a SKU and group first"
    assert sku.get((18, 1)) == "Конверсия в корзину (Общая)"
    assert sku.get((19, 1)) == "Конверсия в заказ (Общая)"
    assert cluster.get((136, 1)) == "Логистика до клиента"
    assert cluster.get((137, 1)) == "Обратная логистика"
    assert cluster.get((138, 1)) == "Итоговая логистика"
    last_sku = max(col for row, col in sku if row == 4 and col >= 5)
    last_cluster = max(col for row, col in cluster if row == 4 and col >= 5)
    builder = RnpSkuBuilder()
    changes = [{"range": f"'{SKU}'!C6:D126", "values": [
        list(builder._summary_formulas_for_row(row, _col_letter(last_sku - 1))[1:]) for row in range(6, 127)
    ]}]
    weekly_changes, cluster_expected = weekly_logistics_changes(cluster, last_cluster)
    changes.extend(weekly_changes)
    expected = [expected_sku_summaries(sku, last_sku), cluster_expected]
    body = {"valueInputOption": "USER_ENTERED", "data": changes}
    preview = {"spreadsheet_id": SPREADSHEET_ID, "sku_summary_cells": len(expected[0]),
               "cluster_weekly_cells": len(expected[1]), "payload_bytes": len(json.dumps(body).encode())}
    print(json.dumps(preview), flush=True)
    if not args.apply:
        return
    backup = Path("/root/wbstatistic-releases") / (
        "rnp-summaries-brandmart-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    backup.mkdir(mode=0o700, exist_ok=False)
    targets = read([item["range"] for item in changes])
    snapshot = {"binding": binding, "reports": before_reports, "inputs": before_inputs,
                "effective_reports": source_values, "targets": targets, "changes": changes}
    (backup / "before.json").write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    (backup / "before.json").chmod(0o600)
    print(json.dumps({"backup": str(backup)}), flush=True)
    assert read(inputs) == before_inputs and read(reports) == before_reports, "Concurrent edits; no write"
    started = time.monotonic()
    service.spreadsheets().values().batchUpdate(spreadsheetId=SPREADSHEET_ID, body=body).execute()
    write_seconds = time.monotonic() - started
    valid = False
    for attempt in range(6):
        actual = [cell_map(item) for item in read(reports, "UNFORMATTED_VALUE")]
        valid = all(verify_cells(cells, expected_cells) for cells, expected_cells in zip(actual, expected))
        if valid:
            break
        time.sleep(5)
    assert valid, f"Calculated totals differ from daily cells; inspect backup {backup}"
    assert read(inputs) == before_inputs, "Inputs changed; do not restore over user edits"
    after_reports = read(reports)
    for before, after, allowed in zip(before_reports, after_reports, expected):
        before_cells, after_cells = cell_map(before), cell_map(after)
        assert {key: value for key, value in before_cells.items() if key not in allowed} == {
            key: value for key, value in after_cells.items() if key not in allowed
        }, "Cells outside repair changed"
    for _, col in cluster_expected:
        parts = [actual[1].get((row, col)) for row in (136, 137, 138)]
        assert all(numeric(value) for value in parts), "Week has unavailable logistics; inspect explicitly"
        assert abs(parts[0] + parts[1] - parts[2]) < 1e-6, "Weekly logistics does not reconcile"
    report = {**preview, "verified": True, "inputs_and_other_cells_unchanged": True,
              "write_seconds": round(write_seconds, 2), "verification_seconds": round(time.monotonic() - started, 2),
              "sku_results": {str(row): [actual[0].get((row, col), "") for col in (3, 4)]
                              for row in (18, 19, 21, 27, 44, 47, 57, 58, 61, 110, 112)},
              "cluster_first_week": [actual[1][row, min(col for _, col in cluster_expected)] for row in (136, 137, 138)]}
    (backup / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (backup / "result.json").chmod(0o600)
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
