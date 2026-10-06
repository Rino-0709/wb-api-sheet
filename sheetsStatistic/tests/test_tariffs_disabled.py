from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config import settings
from services import scheduler as scheduler_service
from tasks import wb_tariffs_nightly as task


@pytest.mark.parametrize("existing_job", [None, object()])
def test_reduced_mode_removes_old_tariff_job_and_never_schedules_new_one(monkeypatch, existing_job):
    monkeypatch.setattr(settings, "reduced_service_mode", True)
    scheduler = Mock()
    scheduler.get_job.return_value = existing_job
    monkeypatch.setattr(scheduler_service, "scheduler", scheduler)

    scheduler_service.add_wb_tariffs_nightly_job()

    scheduler.add_job.assert_not_called()
    if existing_job is None:
        scheduler.remove_job.assert_not_called()
    else:
        scheduler.remove_job.assert_called_once_with("wb_tariffs_nightly")


def test_full_mode_keeps_tariff_scheduler_available(monkeypatch):
    monkeypatch.setattr(settings, "reduced_service_mode", False)
    scheduler = Mock()
    monkeypatch.setattr(scheduler_service, "scheduler", scheduler)

    scheduler_service.add_wb_tariffs_nightly_job()

    scheduler.add_job.assert_called_once()
    args = scheduler.add_job.call_args.kwargs
    assert args["id"] == "wb_tariffs_nightly"
    assert args["args"] == [task.run_wb_tariffs_nightly]
    scheduler.remove_job.assert_not_called()


@pytest.mark.asyncio
async def test_reduced_tariff_task_has_no_api_db_or_sheet_side_effects(monkeypatch):
    monkeypatch.setattr(settings, "reduced_service_mode", True)
    monkeypatch.setattr(settings, "wb_test_api_key", "test-key")
    sync = AsyncMock(side_effect=AssertionError("No paid tariff requests"))
    db = Mock(side_effect=AssertionError("Existing tariff data must remain untouched"))
    build = AsyncMock(side_effect=AssertionError("No Sheets writes"))
    unit = AsyncMock(side_effect=AssertionError("No UNIT changes"))
    monkeypatch.setattr(task, "sync_wb_tariffs", sync)
    monkeypatch.setattr(task, "get_session", db)
    monkeypatch.setattr(task, "build_wb_tariffs_sheet", build)
    monkeypatch.setattr(task, "apply_unit_dropdowns", unit)

    await task.run_wb_tariffs_nightly()

    sync.assert_not_awaited()
    db.assert_not_called()
    build.assert_not_awaited()
    unit.assert_not_awaited()


@pytest.mark.asyncio
async def test_full_mode_task_still_fetches_tariffs(monkeypatch):
    monkeypatch.setattr(settings, "reduced_service_mode", False)
    monkeypatch.setattr(settings, "wb_test_api_key", "test-key")
    monkeypatch.setattr(settings, "wb_test_spreadsheet_id", "")
    sync = AsyncMock(return_value={"box": 1, "pallet": 1, "commission": 1, "return": 1})
    monkeypatch.setattr(task, "sync_wb_tariffs", sync)
    session = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [])))

    @asynccontextmanager
    async def get_session():
        yield session

    monkeypatch.setattr(task, "get_session", get_session)

    await task.run_wb_tariffs_nightly()

    sync.assert_awaited_once_with("test-key", on_date=task.msk_today())
