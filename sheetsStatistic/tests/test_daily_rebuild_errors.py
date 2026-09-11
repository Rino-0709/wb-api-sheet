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
