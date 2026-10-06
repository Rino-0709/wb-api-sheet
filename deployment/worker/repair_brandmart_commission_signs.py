"""Scoped signed-commission repair for the verified BrandMart report.

Inspect by default. No WB calls, DB writes, selector changes or full rebuilds.
SKU profit is adjusted only by the commission delta, preserving other inputs.
This is deliberately restricted to the observed blank-cost BrandMart state.
"""

import argparse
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
from services.sheets.rnp_sku_builder import RnpSkuBuilder, _col_letter


SID = "1fYiBIYyfmBdV2CIpH4CxSm-srgQvS4-mD2RDk0zr2GM"
SKU, CLUSTER = "РНП по SKU", "РНП по склейке"
VENDOR, NM_ID = "Альгитин_1л", 412496871
MEMBERS = {"Альгитин_1л": 412496871, "Лонгафор_50таблеток": 412498207}


def sql_rows(query):
    result = subprocess.check_output([
        "runuser", "-u", "postgres", "--", "psql", "-X", "-qAt", "-d", "wbstatistic",
        "-c", "BEGIN READ ONLY; " + query + " COMMIT;",
    ], text=True)
    return result.strip().splitlines()


def db_snapshot():
    return sql_rows(
        "SELECT json_build_object('day',rr_date,'nm',nm_id,'commission',"
        "SUM(COALESCE(vw,0)+COALESCE(vw_nds,0)),'acquiring',SUM(COALESCE(acquiring_fee,0)),"
        f"'count',count(*)) FROM finance_detailed_daily WHERE spreadsheet_id='{SID}' "
        f"AND nm_id IN ({','.join(str(nm) for nm in MEMBERS.values())}) GROUP BY rr_date,nm_id ORDER BY rr_date,nm_id; "
        "SELECT json_build_object('manual_digest',md5(COALESCE(string_agg(to_jsonb(p)::text,'' ORDER BY id),''))) "
        f"FROM manual_input_value p WHERE spreadsheet_id='{SID}';"
    )


def cells(value_range):
    return {(r, c): value for r, row in enumerate(value_range.get("values", []), 1)
            for c, value in enumerate(row, 1) if value != ""}


def header_day(value):
    if isinstance(value, (int, float)):
        return date(1899, 12, 30) + timedelta(days=int(value))
    return datetime.strptime(value, "%d.%m.%Y").date()


def close(actual, expected):
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return abs(actual - expected) < 1e-5
    return actual == expected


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
    snapshot = db_snapshot()
    finance = [json.loads(row) for row in snapshot[:-1]]
    credentials = Credentials.from_authorized_user_file(settings.google_token_file)
    if not credentials.valid:
        credentials.refresh(Request())
    service = build("sheets", "v4", credentials=credentials, cache_discovery=False)

    def read(ranges, render="FORMULA"):
        return service.spreadsheets().values().batchGet(
            spreadsheetId=SID, ranges=ranges, valueRenderOption=render,
        ).execute()["valueRanges"]

    metadata = service.spreadsheets().get(spreadsheetId=SID, fields="sheets(properties)").execute()
    props = {item["properties"]["title"]: item["properties"] for item in metadata["sheets"]}
    assert props[SKU]["gridProperties"]["rowCount"] == 126
    assert props[CLUSTER]["gridProperties"]["rowCount"] == 141
    titles = (SKU, CLUSTER)
    reports = [f"'{title}'!A1:{_col_letter(props[title]['gridProperties']['columnCount'] - 1)}"
               f"{props[title]['gridProperties']['rowCount']}" for title in titles]
    inputs = ["'Мои товары'!B4:P2502", "'_Технический'!B4:B33",
              "'Внешняя реклама и самовыкупы'!A1:M1000", "'Планирование'!A1:BA1002",
              "'Дата'!A1:C5", "'План/Факт'!B2:C3"]
    before_inputs, before = read(inputs), read(reports)
    effective = read(reports, "UNFORMATTED_VALUE")
    raw_maps, value_maps = list(map(cells, before)), list(map(cells, effective))
    assert value_maps[0].get((1, 2)) == VENDOR and str(value_maps[1].get((1, 1))) == "1"
    effective_inputs = read(inputs[:2], "UNFORMATTED_VALUE")
    selected_members = {row[0] for row in effective_inputs[1].get("values", []) if row and row[0]}
    assert selected_members == set(MEMBERS), "Cluster members changed"
    for row in effective_inputs[0].get("values", []):
        if len(row) > 11 and row[11] == VENDOR:
            assert len(row) <= 13 or row[13] == "", "Cost filled; use a separately reviewed repair"

    changes, expected, preview = [], [{}, {}], {}
    for index, (title, first_row) in enumerate(zip(titles, (118, 133))):
        raw, actual = raw_maps[index], value_maps[index]
        last_col = max(c for r, c in actual if r == 4 and c >= 5)
        daily = {c: header_day(actual[4, c]) for c in range(5, last_col + 1)
                 if actual.get((5, c)) != "неделя"}
        assert list(daily.values()) == [min(daily.values()) + timedelta(days=i) for i in range(len(daily))]
        by_day = {}
        for item in finance:
            if index == 0 and item["nm"] != NM_ID:
                continue
            pair = by_day.setdefault(item["day"], [0.0, 0.0])
            pair[0] += item["commission"] or 0
            pair[1] += item["acquiring"] or 0
        updated = dict(raw)
        deltas, week_start = {}, 5
        for col in range(5, last_col + 1):
            if col in daily:
                day = daily[col].isoformat()
                pair = by_day.get(day)
                values = [round(v, 2) for v in pair] if pair else ([0, 0] if index == 0 else ["-", "-"])
                total = round(sum(values), 2) if isinstance(values[0], (int, float)) else "-"
                for offset, value in enumerate([*values, total]):
                    pos = first_row + offset, col
                    expected[index][pos] = value
                    if index == 0 and offset == 2:
                        assert raw.get(pos) == f'=IFERROR({_col_letter(col - 1)}118+{_col_letter(col - 1)}119;"")'
                    else:
                        updated[pos] = value
                if index == 0:
                    assert actual.get((117, col), "") in ("", "-"), "Cost no longer blank"
                    for offset, value in enumerate(values):
                        old = actual.get((first_row + offset, col))
                        assert close(old, abs(value)) or close(old, value), "Finance changed since report build"
                    deltas[col] = round(actual[first_row, col] + actual[first_row + 1, col] - total, 2)
            else:
                for row in range(first_row, first_row + 3):
                    formula = raw.get((row, col), "")
                    assert "ABS(" not in formula.upper() and ("SUM(" in formula or "СУММ(" in formula)
                    values = [expected[index][row, c] for c in range(week_start, col)]
                    numbers = [v for v in values if isinstance(v, (int, float))]
                    expected[index][row, col] = sum(numbers) if numbers or index == 0 else "-"
                if index == 0:
                    deltas[col] = round(sum(deltas[c] for c in range(week_start, col)), 2)
                week_start = col + 1

            if index == 0 and deltas[col]:
                profit = actual.get((126, col))
                assert isinstance(profit, (int, float)), "Cannot adjust an unknown profit"
                if isinstance(raw.get((126, col)), (int, float)):
                    updated[126, col] = round(profit + deltas[col], 2)
                else:
                    assert "SUM(" in raw.get((126, col), ""), "Unexpected profit formula"
                expected[index][126, col] = round(profit + deltas[col], 2)
                count = actual.get((66, col), 0)
                if isinstance(count, (int, float)) and count > 0:
                    average = actual.get((125, col))
                    assert isinstance(raw.get((125, col)), (int, float)), "Unexpected average profit"
                    updated[125, col] = round(average + deltas[col] / count, 6)
                    expected[index][125, col] = updated[125, col]

        rows = list(range(first_row, first_row + 3)) + ([125, 126] if index == 0 else [])
        for row in rows:
            if index == 0:
                _, total_formula, average_formula = RnpSkuBuilder()._summary_formulas_for_row(row, _col_letter(last_col - 1))
                updated[row, 3], updated[row, 4] = total_formula, average_formula
            values = [expected[index].get((row, c), actual.get((row, c), "")) for c in daily]
            numbers = [v for v in values if isinstance(v, (int, float))]
            expected[index][row, 3] = "" if row == 125 else sum(numbers) if numbers else "-"
            if index == 1:
                assert "<>0" in raw.get((row, 4), ""), "Unexpected cluster average policy"
                numbers = [v for v in numbers if v != 0]
            expected[index][row, 4] = sum(numbers) / len(numbers) if numbers else "-"
            for c in (3, 4):
                if updated.get((row, c)):
                    assert "ABS(" not in str(updated[row, c]).upper()
            changes.append({"range": f"'{title}'!C{row}:{_col_letter(last_col - 1)}{row}",
                            "values": [[updated.get((row, c), "") for c in range(3, last_col + 1)]]})
        sample_col = next(c for c, day in daily.items() if day == date(2026, 7, 8))
        preview[title] = {"days": len(daily), "weeks": last_col - 4 - len(daily),
                          "july_8": [expected[index][r, sample_col] for r in range(first_row, first_row + 3)]}

    print(json.dumps(preview, ensure_ascii=False), flush=True)
    if not args.apply:
        return
    backup = Path("/root/wbstatistic-releases") / ("commission-signs-brandmart-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    backup.mkdir(mode=0o700, exist_ok=False)
    saved = {"binding": binding, "db": snapshot, "inputs": before_inputs, "reports": before,
             "effective": effective, "targets": read([item["range"] for item in changes]), "changes": changes}
    path = backup / "before.json"
    path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)
    print(json.dumps({"backup": str(backup)}), flush=True)
    assert read(inputs) == before_inputs and read(reports) == before and db_snapshot() == snapshot, "Concurrent changes; no write"
    assert sql_rows("SELECT count(*) FROM client_sync_job WHERE status::text='running';") == ["0"]
    started = time.monotonic()
    service.spreadsheets().values().batchUpdate(
        spreadsheetId=SID, body={"valueInputOption": "USER_ENTERED", "data": changes},
    ).execute()
    verified = False
    for _ in range(6):
        values = list(map(cells, read(reports, "UNFORMATTED_VALUE")))
        errors = [(titles[i], r, c, values[i].get((r, c), ""), value)
                  for i in range(2) for (r, c), value in expected[i].items()
                  if not close(values[i].get((r, c), ""), value)]
        if not errors:
            verified = True
            break
        time.sleep(5)
    assert verified, f"Readback mismatch: {errors[:8]}; inspect {backup}"
    assert read(inputs) == before_inputs and db_snapshot() == snapshot, "Inputs/DB changed; do not overwrite concurrent edits"
    for i, after in enumerate(map(cells, read(reports))):
        allowed = set(expected[i])
        assert {k: v for k, v in raw_maps[i].items() if k not in allowed} == {
            k: v for k, v in after.items() if k not in allowed
        }, "Other cells changed"
    result = {"verified": True, "inputs_db_and_other_cells_unchanged": True,
              "seconds": round(time.monotonic() - started, 2), **preview}
    path = backup / "result.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    path.chmod(0o600)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
