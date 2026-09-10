from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.sheets.auth import get_sheets_service


DEFAULT_KEEP_TITLES = (
    "Дата",
    "РНП по кабинету",
    "РНП по SKU",
    "РНП по склейке",
    "Мои товары",
    "Планирование",
    "План/Факт",
    "Внешняя реклама и самовыкупы",
    "__service_config",
    "_Технический",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Delete non-essential tabs from a reduced RNP spreadsheet."
    )
    parser.add_argument("--spreadsheet-id", required=True)
    parser.add_argument(
        "--keep-sheet",
        action="append",
        default=[],
        help="Additional sheet title to keep. Can be passed multiple times.",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="Only print current sheets and the keep/delete plan.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    service = get_sheets_service()
    keep_titles = set(DEFAULT_KEEP_TITLES)
    keep_titles.update(title.strip() for title in args.keep_sheet if title and title.strip())

    meta = service.spreadsheets().get(
        spreadsheetId=args.spreadsheet_id,
        fields="properties.title,sheets(properties(sheetId,title,index,hidden))",
    ).execute()

    spreadsheet_title = meta.get("properties", {}).get("title", args.spreadsheet_id)
    sheets = meta.get("sheets", [])

    delete_requests = []
    kept = []
    to_delete = []
    for sheet in sheets:
        props = sheet.get("properties", {})
        title = str(props.get("title", "")).strip()
        sheet_id = props.get("sheetId")
        if title in keep_titles:
            kept.append((props.get("index"), title, sheet_id))
            continue
        to_delete.append((props.get("index"), title, sheet_id))
        delete_requests.append({"deleteSheet": {"sheetId": sheet_id}})

    print(f"Spreadsheet: {spreadsheet_title}")
    print("Keep:")
    for index, title, sheet_id in kept:
        print(f"  {index}: {title} ({sheet_id})")

    print("Delete:")
    for index, title, sheet_id in to_delete:
        print(f"  {index}: {title} ({sheet_id})")

    if args.list_only:
        return

    if not delete_requests:
        print("Nothing to delete.")
        return

    if len(delete_requests) >= len(sheets):
        raise RuntimeError("Refusing to delete every sheet in the spreadsheet.")

    service.spreadsheets().batchUpdate(
        spreadsheetId=args.spreadsheet_id,
        body={"requests": delete_requests},
    ).execute()

    print(f"Deleted {len(delete_requests)} sheet(s).")


if __name__ == "__main__":
    main()
