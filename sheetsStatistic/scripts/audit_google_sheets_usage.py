"""Measure Google Sheets API requests made by each active sheet rebuild.

This intentionally rebuilds the configured test spreadsheet. It uses the same
queued Google API service as production, so each reported read/write is one
quota-counted HTTP request, including batch requests.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from config import settings
from scripts.build_plan_fact_sheet import DEFAULT_TEMPLATE_JSON as PLAN_FACT_TEMPLATE
from scripts.build_plan_fact_sheet import main as build_plan_fact
from scripts.build_planning_sheet import main as build_planning
from services.sheets.google_api_queue import (
    diff_google_api_usage,
    get_spreadsheet_google_api_usage_snapshot,
)
from services.sheets.master_builder import MasterSheetBuilder
from utils.date_utils import msk_yesterday


async def _measure(
    spreadsheet_id: str,
    label: str,
    action: Callable[[], Awaitable[Any]],
) -> tuple[str, dict[str, int]]:
    before = get_spreadsheet_google_api_usage_snapshot(spreadsheet_id)
    await action()
    after = get_spreadsheet_google_api_usage_snapshot(spreadsheet_id)
    return label, diff_google_api_usage(before, after)


async def _run(spreadsheet_id: str) -> dict[str, dict[str, int]]:
    builder = MasterSheetBuilder()
    builder._set_keys(settings.wb_test_api_key)
    builder._current_spreadsheet_id = spreadsheet_id

    async def read_shared_state() -> tuple[dict[str, int], Any, str]:
        info = await builder._run_sync(
            builder._svc.spreadsheets()
            .get(spreadsheetId=spreadsheet_id, fields="sheets.properties")
            .execute
        )
        sheet_ids = {
            sheet["properties"]["title"]: sheet["properties"]["sheetId"]
            for sheet in info.get("sheets", [])
        }
        if "РНП по SKU" in sheet_ids:
            date_from, _, rnp_sku_vendor_code = await builder._read_date_config_and_rnp_sku_vendor(spreadsheet_id)
        else:
            date_from, _ = await builder._read_date_config(spreadsheet_id)
            rnp_sku_vendor_code = ""
        return sheet_ids, date_from, rnp_sku_vendor_code

    shared_before = get_spreadsheet_google_api_usage_snapshot(spreadsheet_id)
    sheet_ids, date_from, rnp_sku_vendor_code = await read_shared_state()
    shared_after = get_spreadsheet_google_api_usage_snapshot(spreadsheet_id)

    target_date = msk_yesterday()
    results: dict[str, dict[str, int]] = {
        "_Общие данные пересборки": diff_google_api_usage(shared_before, shared_after)
    }

    actions: list[tuple[str, Callable[[], Awaitable[Any]]]] = []
    if "Мои товары" in sheet_ids:
        actions.append(
            (
                "Мои товары",
                lambda: builder._create_articles_sheet(
                    spreadsheet_id,
                    sheet_ids["Мои товары"],
                ),
            )
        )
    if "РНП по кабинету" in sheet_ids:
        actions.append(
            (
                "РНП по кабинету",
                lambda: builder._append_rnp_store_day(
                    spreadsheet_id,
                    sheet_ids["РНП по кабинету"],
                    date_from,
                    target_date,
                ),
            )
        )
    if "РНП по SKU" in sheet_ids:
        actions.append(
            (
                "РНП по SKU",
                lambda: builder._rebuild_rnp_sku(
                    spreadsheet_id,
                    date_from=date_from,
                    date_to=target_date,
                    vendor_code=rnp_sku_vendor_code,
                ),
            )
        )
    if "РНП по склейке" in sheet_ids:
        actions.append(
            (
                "РНП по склейке",
                lambda: builder._create_rnp_cluster_sheet(
                    spreadsheet_id,
                    sheet_ids["РНП по склейке"],
                    date_from,
                    target_date,
                    fast_values_only=True,
                    skip_formatting=True,
                ),
            )
        )
    if "Планирование" in sheet_ids:
        actions.append(
            (
                "Планирование",
                lambda: build_planning(
                    spreadsheet_id=spreadsheet_id,
                    structural_refresh=True,
                ),
            )
        )
    if "План/Факт" in sheet_ids:
        actions.append(
            (
                "План/Факт",
                lambda: build_plan_fact(
                    spreadsheet_id=spreadsheet_id,
                    template_json=PLAN_FACT_TEMPLATE,
                    structural_refresh=True,
                ),
            )
        )

    for label, action in actions:
        measured_label, usage = await _measure(spreadsheet_id, label, action)
        results[measured_label] = usage

    for title in (
        "Внешняя реклама и самовыкупы",
        "Дата",
        "__service_config",
        "_Технический",
    ):
        if title in sheet_ids:
            results[title] = {"read": 0, "write": 0, "total": 0}

    results["_Итого активные листы"] = {
        key: sum(
            usage[key]
            for label, usage in results.items()
            if not label.startswith("_Итого")
        )
        for key in ("read", "write", "total")
    }
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--spreadsheet-id",
        default=settings.wb_test_spreadsheet_id,
        help="Spreadsheet to rebuild; defaults to WB_TEST_SPREADSHEET_ID.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Required because this audit performs real sheet rebuilds.",
    )
    args = parser.parse_args()
    if not args.apply:
        raise SystemExit("Pass --apply to confirm rebuilding the test spreadsheet.")
    if not args.spreadsheet_id:
        raise SystemExit("Spreadsheet id is not configured.")

    print(json.dumps(asyncio.run(_run(args.spreadsheet_id)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
