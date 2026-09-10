"""
Одноразовый скрипт: фиксирует numberFormat на ВСЕХ строках листа
"РНП по SKU" в шаблонной таблице, чтобы конструктор RnpSkuBuilder мог
писать только значения и не трогать форматирование.

Запускается локально или на сервере для каждой таблицы клиента ОДИН РАЗ.

Установленные форматы:
  - Default для всего E6:BE126   = "#,##0.##"  (целые без копеек, дробные с)
  - PERCENT_ROWS                  = "0.00%"
  - RUBLE_ROWS                    = "#,##0.00"
  - COUNT_ROWS (шт, заказы, склад) = "#,##0"
  - Также B/C/D в percent rows    = "0.00%"
            B/C/D в ruble rows    = "#,##0.00"
            B/C/D в count rows    = "#,##0"

Запуск:
    python scripts/_freeze_rnp_sku_formats.py --spreadsheet-id <SID>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Add sheetsStatistic root to sys.path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.sheets.auth import get_sheets_service  # noqa: E402

SHEET_TITLE = "РНП по SKU"
DATA_FIRST_ROW = 6
DATA_LAST_ROW = 126
FIRST_DATA_COL_IDX = 4   # column E
LAST_DATA_COL_IDX = 56   # column BE (50+ columns of headroom)

# % rows
PERCENT_ROWS = {18, 19, 22, 27, 28, 29, 30, 44, 45, 46, 61, 65, 114, 124}
# Money rows (with kopecks)
RUBLE_ROWS = {
    9, 10, 11, 14, 21, 23, 32, 33, 34, 35, 36, 37, 47, 48, 49, 57, 58,
    67, 98, 99, 100, 102, 103, 104, 106, 107, 108, 110, 112, 115, 116,
    117, 118, 119, 120, 121, 122, 123, 125, 126,
}
# Count rows (integers, no decimals)
COUNT_ROWS = {6, 7, 8, 13, 16, 38, 39, 40, 41, 42, 43, 50, 51, 52, 53, 54, 55,
              59, 62, 63, 66, 69, 70, 92, 93, 94, 96} | set(range(71, 92))


def _resolve_sheet_id(svc, sid: str) -> int:
    meta = svc.spreadsheets().get(
        spreadsheetId=sid,
        fields="sheets(properties(sheetId,title))",
    ).execute()
    for s in meta.get("sheets", []):
        if s["properties"].get("title") == SHEET_TITLE:
            return int(s["properties"]["sheetId"])
    raise RuntimeError(f"Sheet '{SHEET_TITLE}' not found")


def _make_request(sheet_id: int, row: int, start_col: int, end_col: int, pattern: str, type_: str = "NUMBER") -> dict:
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": row - 1,
                "endRowIndex": row,
                "startColumnIndex": start_col,
                "endColumnIndex": end_col,
            },
            "cell": {
                "userEnteredFormat": {
                    "numberFormat": {"type": type_, "pattern": pattern},
                }
            },
            "fields": "userEnteredFormat.numberFormat",
        }
    }


def freeze_formats(spreadsheet_id: str) -> None:
    svc = get_sheets_service()
    sheet_id = _resolve_sheet_id(svc, spreadsheet_id)
    print(f"sheet_id = {sheet_id}")

    requests: list[dict] = []
    # Step 1: default for all data area B..BE × rows 6..126 — "#,##0.##"
    # (B,C,D — summary cols; E..BE — daily/weekly).
    # However default applies the same pattern to count/money/percent — that
    # would be wrong. So we apply per-row patterns instead:
    for row in range(DATA_FIRST_ROW, DATA_LAST_ROW + 1):
        if row in PERCENT_ROWS:
            pattern, type_ = "0.00%", "PERCENT"
        elif row in COUNT_ROWS:
            pattern, type_ = "#,##0", "NUMBER"
        elif row in RUBLE_ROWS:
            pattern, type_ = "#,##0.00", "NUMBER"
        else:
            pattern, type_ = "#,##0.##", "NUMBER"

        # B..BE  = columns 1..56 (zero-based, end exclusive 57)
        requests.append(_make_request(sheet_id, row, 1, LAST_DATA_COL_IDX + 1, pattern, type_))

    # Send in chunks of 200 to avoid request limits.
    CHUNK = 200
    for i in range(0, len(requests), CHUNK):
        chunk = requests[i:i + CHUNK]
        svc.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": chunk},
        ).execute()
        print(f"applied {len(chunk)} format requests (batch {i // CHUNK + 1})")

    print(f"done: {len(requests)} format requests applied to '{SHEET_TITLE}'")


def main() -> None:
    parser = argparse.ArgumentParser(description="Freeze numberFormat on РНП по SKU template.")
    parser.add_argument("--spreadsheet-id", required=True)
    args = parser.parse_args()
    freeze_formats(args.spreadsheet_id)


if __name__ == "__main__":
    main()
