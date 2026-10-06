import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from services import nightly_window as night
from services import backfill_coordinator as coordinator
from services.sheets.google_api_queue import _GoogleSheetsRateLimiter, _QueuedExecutableProxy
from services.sheets.writer import SheetWriter
from services.wildberries.client import WBClient
from services.wildberries import request_budget
from tasks import update_job


def set_time(monkeypatch, hour, minute=0):
    now = datetime(2026, 9, 11, hour, minute, tzinfo=ZoneInfo("Europe/Moscow"))
    monkeypatch.setattr(night, "now_msk", lambda: now)


@pytest.mark.parametrize("hour,minute,allowed", [(0, 29, False), (0, 30, True),
    (5, 59, True), (6, 0, False), (12, 0, False), (23, 59, False)])
def test_exact_night_boundaries(monkeypatch, hour, minute, allowed):
    set_time(monkeypatch, hour, minute)
    assert night.is_open() is allowed


@pytest.mark.asyncio
async def test_daytime_scheduled_jobs_skip_without_touching_manual_entrypoints(monkeypatch):
    set_time(monkeypatch, 12)
    update, collect = AsyncMock(), AsyncMock()
    monkeypatch.setattr(update_job, "run_update_for_user", update)
    monkeypatch.setattr(update_job, "run_data_collection_for_user", collect)
    await update_job.run_nightly_update_for_user(1)
    await update_job.run_nightly_data_collection_for_user(1)
    update.assert_not_awaited()
    collect.assert_not_awaited()
    with night.scope(enabled=False):
        night.check()


@pytest.mark.asyncio
async def test_wb_deadline_before_reservation_and_after_wait(monkeypatch):
    set_time(monkeypatch, 5, 59)
    client = WBClient("dummy", "https://advert-api.wildberries.ru")
    client._session = Mock()
    monkeypatch.setattr(request_budget, "read_page", AsyncMock(return_value=None))
    reserve = AsyncMock(return_value=0)
    monkeypatch.setattr(request_budget, "reserve", reserve)
    with night.scope():
        set_time(monkeypatch, 6)
        with pytest.raises(night.NightlyWindowClosed):
            await client.get("/adv/v3/fullstats")
    reserve.assert_not_awaited()
    client._session.request.assert_not_called()
    set_time(monkeypatch, 5, 59)

    async def wait_outside_window(*args):
        set_time(monkeypatch, 6)
        return 0

    reserve.side_effect = wait_outside_window
    with night.scope():
        with pytest.raises(night.NightlyWindowClosed):
            await client.get("/adv/v3/fullstats")
    client._session.request.assert_not_called()


@pytest.mark.asyncio
async def test_google_proxy_keeps_deadline_in_executor_without_context(monkeypatch):
    set_time(monkeypatch, 5, 59)
    obj = Mock()
    with night.scope():
        proxy = _QueuedExecutableProxy(obj, "spreadsheets.values.update")
    set_time(monkeypatch, 6)
    with pytest.raises(night.NightlyWindowClosed):
        await asyncio.get_running_loop().run_in_executor(None, proxy.execute)
    obj.execute.assert_not_called()


@pytest.mark.asyncio
async def test_thread_helper_propagates_scope_and_manual_work_is_exempt(monkeypatch):
    set_time(monkeypatch, 5, 59)
    with night.scope():
        captured = await SheetWriter._run_sync(night.deadline)
        assert captured == night.deadline()
    set_time(monkeypatch, 12)
    func = Mock(return_value="manual")
    assert _GoogleSheetsRateLimiter().execute("write", "manual", func) == "manual"


@pytest.mark.asyncio
async def test_active_streams_do_not_run_during_day(monkeypatch):
    set_time(monkeypatch, 12)
    monkeypatch.setattr(coordinator, "_load_client_state", AsyncMock(return_value=(1, "sheet", "key")))
    monkeypatch.setattr(coordinator, "_client_is_backfilling", AsyncMock(return_value=False))
    progress = AsyncMock()
    monkeypatch.setattr(coordinator, "_get_progress", progress)
    await coordinator._run_client_backfill_tick_locked(1)
    progress.assert_not_awaited()


def test_all_batches_fit_night_window(monkeypatch):
    from services import scheduler
    monkeypatch.setattr(scheduler.settings, "scheduler_base_hour", 0)
    monkeypatch.setattr(scheduler.settings, "scheduler_base_minute", 30)
    monkeypatch.setattr(scheduler.settings, "scheduler_timezone", "Europe/Moscow")
    monkeypatch.setattr(scheduler.settings, "scheduler_batch_size", 10)
    monkeypatch.setattr(scheduler.settings, "scheduler_batch_interval_minutes", 10)
    monkeypatch.setattr(scheduler.settings, "nightly_data_collection_window_minutes", 240)
    for index in range(2000):
        offset = scheduler._batch_offset_minutes(index)
        assert 30 <= offset <= 110
        assert offset + 240 < 360


def test_google_wait_rechecks_deadline(monkeypatch):
    set_time(monkeypatch, 5, 59)
    limiter = _GoogleSheetsRateLimiter()
    limiter._inflight = 1
    monkeypatch.setattr(limiter._condition, "wait", lambda **kwargs: set_time(monkeypatch, 6))
    func = Mock()
    with night.scope():
        with pytest.raises(night.NightlyWindowClosed):
            limiter.execute("write", "queued", func)
    func.assert_not_called()


@pytest.mark.asyncio
async def test_expired_rebuild_stays_dirty_for_next_night(monkeypatch):
    monkeypatch.setattr(coordinator, "_initial_period", AsyncMock(return_value=None))
    from types import SimpleNamespace
    set_time(monkeypatch, 5, 59)
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=SimpleNamespace(
        checkpoint_json={"dirty": True, "generation": 1, "next_allowed_at": 0})))
    save = AsyncMock()
    monkeypatch.setattr(coordinator, "_set_progress", save)

    async def build(**kwargs):
        set_time(monkeypatch, 6)

    monkeypatch.setattr(coordinator, "MasterSheetBuilder", lambda: SimpleNamespace(build=build))
    with night.scope():
        result = await coordinator._maybe_rebuild_after_backfill(
            client_id=123, spreadsheet_id="sheet", wb_api_key="dummy")
    assert result is False
    assert save.await_args.kwargs["checkpoint_json"]["dirty"] is True


@pytest.mark.asyncio
async def test_initial_collection_bypasses_daytime_guard(monkeypatch):
    set_time(monkeypatch, 12)
    monkeypatch.setattr(coordinator, "_load_client_state", AsyncMock(return_value=(1, "sheet", "key")))
    monkeypatch.setattr(coordinator, "_client_is_backfilling", AsyncMock(return_value=True))
    primary_check = AsyncMock(return_value=True)
    monkeypatch.setattr(coordinator, "_has_running_primary_sync_job", primary_check)
    await coordinator._run_client_backfill_tick_locked(1)
    primary_check.assert_awaited_once_with(1)
