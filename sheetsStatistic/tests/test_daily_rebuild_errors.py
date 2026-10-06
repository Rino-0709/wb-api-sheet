from datetime import date
from unittest.mock import AsyncMock, Mock

import pytest

from services.sheets import master_builder as master
from scripts import build_planning_sheet as planning


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_sheet", [None, "planning", "plan_fact"])
async def test_daily_rebuild_requires_both_planning_sheets(monkeypatch, failed_sheet):
    builder = object.__new__(master.MasterSheetBuilder)
    builder._svc = Mock()
    builder._set_keys = Mock()
    builder._run_sync = AsyncMock(return_value={"sheets": [
        {"properties": {"title": title, "sheetId": index}}
        for index, title in enumerate(["Планирование", "План/Факт"], 1)
    ]})
    for name in ("_delete_deprecated_client_sheets", "_delete_non_template_client_sheets",
                 "_hide_sheet_if_present"):
        setattr(builder, name, AsyncMock())
    builder._read_date_config = AsyncMock(return_value=(date(2026, 9, 1), date(2026, 9, 10)))
    monkeypatch.setattr(master.WarehousesDbService, "get_unique_warehouse_names",
                        AsyncMock(return_value=[]))
    planning_call, fact_call = AsyncMock(), AsyncMock()
    monkeypatch.setattr(planning, "main", planning_call)
    monkeypatch.setattr(master, "build_plan_fact_sheet_main", fact_call)
    failure = RuntimeError("Google write failed")
    if failed_sheet:
        (planning_call if failed_sheet == "planning" else fact_call).side_effect = failure
        with pytest.raises(master.SheetRebuildUnavailableError) as caught:
            await builder.daily_update("test-sheet", "test-key", target_date=date(2026, 9, 10),
                                       skip_external_sync=True)
        assert caught.value.__cause__ is failure
    else:
        await builder.daily_update("test-sheet", "test-key", target_date=date(2026, 9, 10),
                                   skip_external_sync=True)
        planning_call.assert_awaited_once_with(spreadsheet_id="test-sheet", structural_refresh=True)
        fact_call.assert_awaited_once()
        assert fact_call.call_args.kwargs["structural_refresh"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "planning", "plan_fact", "cluster", "missing_sheet"])
async def test_initial_build_requires_all_tabs_and_uses_fixed_period(monkeypatch, failure):
    builder = object.__new__(master.MasterSheetBuilder)
    builder._svc = Mock()
    builder._set_keys = Mock()
    titles = ["Дата", "Мои товары", "РНП по кабинету", "РНП по SKU",
              "РНП по склейке", "Планирование", "План/Факт"]
    if failure == "missing_sheet":
        titles.remove("План/Факт")
    builder._run_sync = AsyncMock(return_value={"sheets": [
        {"properties": {"title": title, "sheetId": index}}
        for index, title in enumerate(titles, 1)
    ]})
    for name in ("_delete_deprecated_client_sheets", "_delete_non_template_client_sheets",
                 "_hide_sheet_if_present", "_create_articles_sheet", "_rebuild_rnp_sku",
                 "_create_rnp_store_sheet", "_create_rnp_cluster_sheet"):
        setattr(builder, name, AsyncMock())
    builder._range_is_effectively_empty = AsyncMock(return_value=True)
    builder._read_date_config = AsyncMock(side_effect=AssertionError("Fixed initial period must not read selectors"))
    monkeypatch.setattr(master.WarehousesDbService, "get_unique_warehouse_names", AsyncMock(return_value=[]))
    monkeypatch.setattr(master, "apply_prototype_tab_layout", AsyncMock())
    planning_call, fact_call = AsyncMock(), AsyncMock()
    monkeypatch.setattr(planning, "main", planning_call)
    monkeypatch.setattr(master, "build_plan_fact_sheet_main", fact_call)
    if failure in {"planning", "plan_fact", "cluster"}:
        {"planning": planning_call, "plan_fact": fact_call,
         "cluster": builder._create_rnp_cluster_sheet}[failure].side_effect = RuntimeError("Google failed")
    start, end = date(2026, 7, 8), date(2026, 10, 5)
    kwargs = dict(wb_api_key="dummy", spreadsheet_id="test-sheet", date_from_override=start,
                  date_to_override=end, complete_initial=True)
    if failure:
        with pytest.raises(Exception, match="Google failed|missing sheets"):
            await builder.build(**kwargs)
    else:
        assert await builder.build(**kwargs) == "test-sheet"
        planning_call.assert_awaited_once_with(spreadsheet_id="test-sheet", structural_refresh=True)
        fact_call.assert_awaited_once()
        assert builder._create_rnp_store_sheet.await_args.args[2:] == (start, end)
        assert builder._create_rnp_cluster_sheet.await_args.args[2:] == (start, end)
        builder._create_articles_sheet.assert_awaited_once()
    builder._read_date_config.assert_not_awaited()
