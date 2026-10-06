from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services import backfill_coordinator as coordinator


def test_initial_period_remains_thirty_days(monkeypatch):
    monkeypatch.setattr(coordinator, "msk_yesterday", lambda: date(2026, 9, 10))
    assert coordinator._target_period() == (date(2026, 8, 12), date(2026, 9, 10))


@pytest.mark.asyncio
async def test_nightly_only_funnel_is_fourteen_days(monkeypatch):
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=None))
    save = AsyncMock()
    monkeypatch.setattr(coordinator, "_set_progress", save)
    await coordinator.prepare_client_background_streams(client_id=1,
        date_from=date(2026, 8, 12), date_to=date(2026, 9, 10))
    for call in save.await_args_list:
        args = call.kwargs
        state = args["checkpoint_json"]
        assert state["target_date_to"] == "2026-09-10"
        assert state["target_date_from"] == (
            "2026-08-28" if args["stream_key"] == coordinator.STREAM_FUNNEL else
            "2026-06-13" if args["stream_key"] == coordinator.STREAM_ORDERS_RAW else "2026-08-12")


@pytest.mark.asyncio
@pytest.mark.parametrize("done", [False, True])
async def test_same_end_initial_range_not_requeued(monkeypatch, done):
    progress = SimpleNamespace(checkpoint_json={"target_date_from": "2026-08-12",
        "target_date_to": "2026-09-10", "status": "done" if done else "queued"})
    monkeypatch.setattr(coordinator, "_stream_specs", lambda: [
        coordinator._StreamSpec(coordinator.STREAM_FUNNEL, 1800, coordinator._process_funnel)])
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=progress))
    save = AsyncMock()
    monkeypatch.setattr(coordinator, "_set_progress", save)
    await coordinator.prepare_client_background_streams(client_id=1,
        date_from=date(2026, 8, 12), date_to=date(2026, 9, 10))
    save.assert_not_awaited()


@pytest.mark.asyncio
async def test_unfinished_range_keeps_cursor_and_queues_fourteen_days(monkeypatch):
    progress = SimpleNamespace(cursor_date=date(2026, 9, 5), cursor_int=1000, cursor_text=None,
        checkpoint_json={"target_date_from": "2026-08-12", "target_date_to": "2026-09-10",
                         "status": "queued", "next_allowed_at": 9999999999, "request_scope": "old"})
    monkeypatch.setattr(coordinator, "_stream_specs", lambda: [
        coordinator._StreamSpec(coordinator.STREAM_FUNNEL, 1800, coordinator._process_funnel)])
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=progress))
    save = AsyncMock()
    monkeypatch.setattr(coordinator, "_set_progress", save)
    await coordinator.prepare_client_background_streams(client_id=1,
        date_from=date(2026, 8, 13), date_to=date(2026, 9, 11))
    args = save.await_args.kwargs
    assert args["cursor_date"] == progress.cursor_date
    assert args["cursor_int"] == 1000
    state = args["checkpoint_json"]
    assert state["next_allowed_at"] == 9999999999
    assert state["request_scope"] == "old"
    assert state["target_date_from"] == "2026-08-12"
    assert state["pending_target_date_from"] == "2026-08-29"
    assert state["pending_target_date_to"] == "2026-09-11"
