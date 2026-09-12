"""
Одноразовый скрипт: фиксирует numberFormat на ВСЕХ строках листа
"РНП по SKU" в шаблонной таблице, чтобы конструктор RnpSkuBuilder мог
писать только значения и не трогать форматирование.

Запускается локально или на сервере для каждой таблицы клиента ОДИН РАЗ.

Форматы берутся из services.sheets.number_formats для всего диапазона
C:lastCol. Столбец B со спарклайнами, заголовки и разделители не меняются.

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
from services.sheets.number_formats import metric_format_requests  # noqa: E402

SHEET_TITLE = "РНП по SKU"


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

    metadata = svc.spreadsheets().get(
        spreadsheetId=spreadsheet_id,
        fields="sheets(properties(sheetId,gridProperties(columnCount)))",
    ).execute()
    last_col = next(s["properties"]["gridProperties"]["columnCount"]
                    for s in metadata["sheets"] if s["properties"]["sheetId"] == sheet_id)
    requests = metric_format_requests(SHEET_TITLE, sheet_id, last_col)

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
