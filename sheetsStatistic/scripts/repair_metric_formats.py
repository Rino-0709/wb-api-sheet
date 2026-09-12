"""Audit/apply number formats only. Apply requires a new private backup file.

Example: python scripts/repair_metric_formats.py --spreadsheet-id ID
Add --apply --backup /private/formats-before.json to modify the workbook.
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.sheets.number_formats import (
    metric_format_requests, column_format_requests,
)

ANCHORS = {
    "РНП по кабинету": {"A4": "Сумма заказов", "A105": "сумма заказов за день"},
    "РНП по SKU": {"A6": "Заказов (шт)", "A126": "ЧП за день"},
    "РНП по склейке": {"A240": "Расходы на рекламу", "A253": "Процент выкупа (%)",
                       "A552": "ROI % за день", "A584": "ЧП за день по склейке"},
    "Мои товары": {"O3": "Актуальная Себестоимость"},
    "Планирование": {"AO5": "План средний чек (руб)", "AQ5": "% выкупа",
                     "BA5": "Плановый ROI %"},
    "План/Факт": {"D4": "Средний чек ПЛАН", "E4": "Средний чек ФАКТ"},
    "Внешняя реклама и самовыкупы": {"G3": "Цена рекламы", "M3": "Кол-во штук"},
}
MIN_SIZE = {
    "РНП по кабинету": (105, 6), "РНП по SKU": (126, 5),
    "РНП по склейке": (614, 5), "Мои товары": (4, 16),
    "Планирование": (7, 53), "План/Факт": (6, 173),
    "Внешняя реклама и самовыкупы": (5, 13),
}


def read_snapshot(service, sid):
    request = service.spreadsheets().get(
        spreadsheetId=sid, ranges=[f"'{title}'" for title in ANCHORS],
        includeGridData=True,
        fields="spreadsheetId,sheets(properties,data(startRow,startColumn,rowData(values(userEnteredValue,userEnteredFormat(numberFormat)))))",
    )
    # Large, mostly empty templates exceed httplib2's decompression ratio guard.
    request.headers["Accept-Encoding"] = "identity"
    return request.execute()


def cells(snapshot):
    result = {}
    for sheet in snapshot["sheets"]:
        title = sheet["properties"]["title"]
        for grid in sheet.get("data", []):
            for r, row in enumerate(grid.get("rowData", []), grid.get("startRow", 0)):
                for c, cell in enumerate(row.get("values", []), grid.get("startColumn", 0)):
                    result[title, r, c] = cell
    return result


def values(snapshot):
    return {key: cell["userEnteredValue"] for key, cell in cells(snapshot).items()
            if cell.get("userEnteredValue")}


def prepare(snapshot):
    lookup = cells(snapshot)
    requests = []
    titles = {s["properties"]["title"] for s in snapshot["sheets"]}
    if titles != set(ANCHORS):
        raise ValueError("Workbook is missing required working sheets")
    for sheet in snapshot["sheets"]:
        props = sheet["properties"]
        title, sheet_id = props["title"], props["sheetId"]
        rows, cols = props["gridProperties"]["rowCount"], props["gridProperties"]["columnCount"]
        min_rows, min_cols = MIN_SIZE[title]
        if rows < min_rows or cols < min_cols:
            raise ValueError(f"Unexpected layout size: {title}")
        for a1, expected in ANCHORS[title].items():
            letters = ''.join(ch for ch in a1 if ch.isalpha())
            col = 0
            for ch in letters:
                col = col * 26 + ord(ch) - ord('A') + 1
            row = int(a1[len(letters):])
            actual = lookup.get((title, row - 1, col - 1), {}).get("userEnteredValue", {}).get("stringValue", "")
            if actual.strip() != expected:
                raise ValueError(f"Unexpected label at {title}!{a1}: {actual!r}")
        if title.startswith("РНП"):
            requests.extend(metric_format_requests(title, sheet_id, cols))
        else:
            requests.extend(column_format_requests(title, sheet_id, rows, cols))
    return requests


def verify(snapshot, requests):
    lookup = cells(snapshot)
    titles = {s["properties"]["sheetId"]: s["properties"]["title"] for s in snapshot["sheets"]}
    expected = {}
    for request in requests:
        cell = request["repeatCell"]
        bounds = cell["range"]
        for row in range(bounds["startRowIndex"], bounds["endRowIndex"]):
            for col in range(bounds["startColumnIndex"], bounds["endColumnIndex"]):
                expected[titles[bounds["sheetId"]], row, col] = cell["cell"]["userEnteredFormat"]["numberFormat"]
    for key, fmt in expected.items():
        actual = lookup.get(key, {}).get("userEnteredFormat", {}).get("numberFormat")
        if actual != fmt:
            raise ValueError(f"Number format verification failed at {key}")
    return len(expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spreadsheet-id", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup")
    args = parser.parse_args()
    if args.apply and not args.backup:
        parser.error("--apply requires --backup (new file, outside the repository)")
    from services.sheets.auth import get_sheets_service
    service = get_sheets_service()
    before = read_snapshot(service, args.spreadsheet_id)
    requests = prepare(before)
    print(f"Validated {len(before['sheets'])} sheets; {len(requests)} number-only requests")
    if not args.apply:
        print("Dry run: no changes made")
        return
    fd = os.open(args.backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(before, f, ensure_ascii=False)
    service.spreadsheets().batchUpdate(
        spreadsheetId=args.spreadsheet_id, body={"requests": requests},
    ).execute()
    after = read_snapshot(service, args.spreadsheet_id)
    if values(before) != values(after):
        raise RuntimeError("Workbook values changed during repair; inspect backup before proceeding")
    checked = verify(after, requests)
    print(f"Verified {checked} cell formats; all stored values/formulas unchanged")


if __name__ == "__main__":
    main()
