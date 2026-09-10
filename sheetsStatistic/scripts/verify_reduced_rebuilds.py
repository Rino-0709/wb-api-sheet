from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.endpoints.sheets import (
    _load_sheet_ids,
    refresh_date_dependent_sheets_for_spreadsheet,
    refresh_plan_fact_sheet_for_spreadsheet,
    refresh_planning_sheet_for_spreadsheet,
    refresh_rnp_cluster_sheet_for_spreadsheet,
    refresh_rnp_sku_sheet_for_spreadsheet,
    refresh_rnp_store_sheet_for_spreadsheet,
)
from services.sheets.master_builder import MasterSheetBuilder


REQUIRED_SHEETS = (
    "Дата",
    "Мои товары",
    "РНП по кабинету",
    "РНП по SKU",
    "РНП по склейке",
    "Внешняя реклама и самовыкупы",
    "Планирование",
    "План/Факт",
    "__service_config",
    "_Технический",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify reduced-sheet rebuild flows for a spreadsheet."
    )
    parser.add_argument("--spreadsheet-id", required=True)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    spreadsheet_id = args.spreadsheet_id
    builder = MasterSheetBuilder()
    sheet_ids = await _load_sheet_ids(builder, spreadsheet_id)

    print("Sheets:")
    for title in sorted(sheet_ids):
        print(f"  {title}")

    missing = [title for title in REQUIRED_SHEETS if title not in sheet_ids]
    if missing:
        raise RuntimeError(f"Missing required sheets: {', '.join(missing)}")

    print("Step: rebuild 'Мои товары'")
    await builder._create_articles_sheet(spreadsheet_id, sheet_ids["Мои товары"])

    print("Step: rebuild 'РНП по кабинету'")
    await refresh_rnp_store_sheet_for_spreadsheet(
        spreadsheet_id,
        force_full=True,
        builder=builder,
        sheet_ids=sheet_ids,
    )

    print("Step: rebuild 'РНП по SKU'")
    await refresh_rnp_sku_sheet_for_spreadsheet(
        spreadsheet_id,
        force_full=True,
        builder=builder,
        sheet_ids=sheet_ids,
    )

    print("Step: rebuild 'РНП по склейке'")
    await refresh_rnp_cluster_sheet_for_spreadsheet(
        spreadsheet_id,
        force_full=True,
        builder=builder,
        sheet_ids=sheet_ids,
    )

    print("Step: rebuild 'Планирование'")
    await refresh_planning_sheet_for_spreadsheet(spreadsheet_id)

    print("Step: rebuild 'План/Факт'")
    await refresh_plan_fact_sheet_for_spreadsheet(spreadsheet_id)

    print("Step: rebuild date-dependent sequence")
    await refresh_date_dependent_sheets_for_spreadsheet(spreadsheet_id)

    print("Verification complete.")


if __name__ == "__main__":
    asyncio.run(main())
