from datetime import date
from types import SimpleNamespace

import pytest

from services.backfill_coordinator import (
    STREAM_FUNNEL,
    STREAM_ORDERS_RAW,
    _FUNNEL_BACKFILL_DIRECTION,
    _ORDERS_BACKFILL_DIRECTION,
    _StreamSpec,
    _initial_cursor_for_stream,
    _process_funnel,
    _process_orders_raw,
)
from database.models import ClientSyncProgress
from services.storage.feedbacks_sync import _merge_latest_rows
from services.wildberries import order_events as order_events_module
from services.wildberries.order_events import OrderEventsService


def test_orders_backfill_starts_from_newest_day() -> None:
    date_from = date(2026, 5, 14)
    date_to = date(2026, 6, 12)

    assert _initial_cursor_for_stream(STREAM_ORDERS_RAW, date_from, date_to) == date_to
    assert _initial_cursor_for_stream(STREAM_FUNNEL, date_from, date_to) == date_to


@pytest.mark.asyncio
async def test_reduced_orders_history_does_not_finish_after_first_page(monkeypatch) -> None:
    import services.backfill_coordinator as coordinator

    progress = ClientSyncProgress(
        client_id=1,
        stream_key=STREAM_ORDERS_RAW,
        cursor_date=date(2026, 6, 12),
        checkpoint_json={"direction": _ORDERS_BACKFILL_DIRECTION},
    )
    saved: dict = {}

    async def fake_get_progress(client_id: int, stream_key: str):
        return progress

    async def fake_sync(**kwargs):
        assert kwargs["cursor"] == "2026-05-14T00:00:00"
        assert kwargs["retain_all_changes"] is True
        return {"rows_written": 17, "response_rows": 17, "next_cursor": "2026-06-12T10:00:00"}

    async def fake_mark_success(client_id: int, stream_key: str, **kwargs):
        saved.update(kwargs)

    monkeypatch.setattr(coordinator, "_get_progress", fake_get_progress)
    monkeypatch.setattr(coordinator, "sync_order_events_page_to_db", fake_sync)
    monkeypatch.setattr(coordinator, "_mark_success", fake_mark_success)
    monkeypatch.setattr(
        coordinator,
        "_stream_specs",
        lambda: (_StreamSpec(STREAM_ORDERS_RAW, 10800, _process_orders_raw),),
    )

    changed = await _process_orders_raw(
        client_id=1,
        stream_key=STREAM_ORDERS_RAW,
        spreadsheet_id="sheet",
        wb_api_key="token",
        date_from=date(2026, 5, 14),
        date_to=date(2026, 6, 12),
    )

    assert changed is True
    assert saved["cursor_date"] == date(2026, 5, 14)
    assert saved["cursor_text"] == "2026-06-12T10:00:00"
    assert saved["done"] is False
    assert saved["checkpoint_extra"]["orders_mode"] == coordinator._ORDERS_SPP_MODE


@pytest.mark.asyncio
async def test_funnel_backfill_fetches_two_neighboring_days(monkeypatch) -> None:
    import services.backfill_coordinator as coordinator

    progress = ClientSyncProgress(
        client_id=1,
        stream_key=STREAM_FUNNEL,
        cursor_date=date(2026, 6, 12),
        checkpoint_json={"direction": _FUNNEL_BACKFILL_DIRECTION},
    )
    saved: dict = {}

    async def fake_get_progress(client_id: int, stream_key: str):
        return progress

    async def fake_sync(**kwargs):
        assert kwargs["date_from"] == date(2026, 6, 11)
        assert kwargs["date_to"] == date(2026, 6, 12)
        return SimpleNamespace(rows_written=23, completed=True)

    async def fake_mark_success(client_id: int, stream_key: str, **kwargs):
        saved.update(kwargs)

    monkeypatch.setattr(coordinator, "_get_progress", fake_get_progress)
    monkeypatch.setattr(coordinator, "sync_funnel_period_to_db", fake_sync)
    monkeypatch.setattr(coordinator, "_mark_success", fake_mark_success)
    monkeypatch.setattr(
        coordinator,
        "_stream_specs",
        lambda: (_StreamSpec(STREAM_FUNNEL, 1800, _process_funnel),),
    )

    changed = await _process_funnel(
        client_id=1,
        stream_key=STREAM_FUNNEL,
        spreadsheet_id="sheet",
        wb_api_key="token",
        date_from=date(2026, 5, 14),
        date_to=date(2026, 6, 12),
    )

    assert changed is True
    assert saved["cursor_date"] == date(2026, 6, 10)
    assert saved["done"] is False
    assert saved["checkpoint_extra"]["direction"] == _FUNNEL_BACKFILL_DIRECTION


@pytest.mark.asyncio
async def test_funnel_backfill_uses_one_day_at_start_boundary(monkeypatch) -> None:
    import services.backfill_coordinator as coordinator

    progress = ClientSyncProgress(
        client_id=1,
        stream_key=STREAM_FUNNEL,
        cursor_date=date(2026, 5, 14),
        checkpoint_json={"direction": _FUNNEL_BACKFILL_DIRECTION},
    )
    saved: dict = {}

    async def fake_get_progress(client_id: int, stream_key: str):
        return progress

    async def fake_sync(**kwargs):
        assert kwargs["date_from"] == date(2026, 5, 14)
        assert kwargs["date_to"] == date(2026, 5, 14)
        return SimpleNamespace(rows_written=7, completed=True)

    async def fake_mark_success(client_id: int, stream_key: str, **kwargs):
        saved.update(kwargs)

    monkeypatch.setattr(coordinator, "_get_progress", fake_get_progress)
    monkeypatch.setattr(coordinator, "sync_funnel_period_to_db", fake_sync)
    monkeypatch.setattr(coordinator, "_mark_success", fake_mark_success)
    monkeypatch.setattr(
        coordinator,
        "_stream_specs",
        lambda: (_StreamSpec(STREAM_FUNNEL, 1800, _process_funnel),),
    )

    changed = await _process_funnel(
        client_id=1,
        stream_key=STREAM_FUNNEL,
        spreadsheet_id="sheet",
        wb_api_key="token",
        date_from=date(2026, 5, 14),
        date_to=date(2026, 6, 12),
    )

    assert changed is True
    assert saved["cursor_date"] == date(2026, 5, 13)
    assert saved["done"] is True


@pytest.mark.asyncio
async def test_funnel_partial_pair_keeps_cursor_until_complete(monkeypatch) -> None:
    import services.backfill_coordinator as coordinator

    progress = ClientSyncProgress(
        client_id=1,
        stream_key=STREAM_FUNNEL,
        cursor_date=date(2026, 6, 12),
        checkpoint_json={"direction": _FUNNEL_BACKFILL_DIRECTION},
    )
    saved: dict = {}

    async def fake_get_progress(client_id: int, stream_key: str):
        return progress

    async def fake_sync(**kwargs):
        assert kwargs["date_from"] == date(2026, 6, 11)
        assert kwargs["date_to"] == date(2026, 6, 12)
        return SimpleNamespace(rows_written=11, completed=False)

    async def fake_mark_success(client_id: int, stream_key: str, **kwargs):
        saved.update(kwargs)

    monkeypatch.setattr(coordinator, "_get_progress", fake_get_progress)
    monkeypatch.setattr(coordinator, "sync_funnel_period_to_db", fake_sync)
    monkeypatch.setattr(coordinator, "_mark_success", fake_mark_success)
    monkeypatch.setattr(
        coordinator,
        "_stream_specs",
        lambda: (_StreamSpec(STREAM_FUNNEL, 1800, _process_funnel),),
    )

    changed = await _process_funnel(
        client_id=1,
        stream_key=STREAM_FUNNEL,
        spreadsheet_id="sheet",
        wb_api_key="token",
        date_from=date(2026, 5, 14),
        date_to=date(2026, 6, 12),
    )

    assert changed is True
    assert saved["cursor_date"] == date(2026, 6, 12)
    assert saved["done"] is False


def test_merge_feedback_status_pages_keeps_latest_ten() -> None:
    existing = [
        {
            "feedbackId": f"old-{idx}",
            "createdDate": f"2026-06-{idx:02d}T10:00:00Z",
            "reviewRank": idx,
        }
        for idx in range(1, 7)
    ]
    incoming = [
        {
            "feedbackId": f"new-{idx}",
            "createdDate": f"2026-06-{idx:02d}T12:00:00Z",
            "reviewRank": idx,
        }
        for idx in range(5, 12)
    ]

    merged = _merge_latest_rows(existing, incoming, limit=10)

    assert len(merged) == 10
    assert [row["reviewRank"] for row in merged] == list(range(1, 11))
    assert merged[0]["feedbackId"] == "new-11"
    assert merged[-1]["feedbackId"] == "old-4"


def test_merge_feedback_status_pages_prefers_fresh_status() -> None:
    existing = [{
        "feedbackId": "same",
        "createdDate": "2026-06-11T10:00:00Z",
        "isAnswered": "нет",
    }]
    incoming = [{
        "feedbackId": "same",
        "createdDate": "2026-06-11T10:00:00Z",
        "isAnswered": "да",
    }]

    merged = _merge_latest_rows(existing, incoming, limit=10)

    assert len(merged) == 1
    assert merged[0]["isAnswered"] == "да"


@pytest.mark.asyncio
async def test_basic_orders_page_performs_only_one_request(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []
    response = [
        {
            "date": "2026-06-01T10:00:00",
            "lastChangeDate": "2026-06-02T11:00:00",
            "srid": "inside",
        },
        {
            "date": "2026-06-12T10:00:00",
            "lastChangeDate": "2026-06-12T11:00:00",
            "srid": "outside",
        },
    ]

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args) -> None:
            return None

        async def get(self, path: str, params: dict):
            calls.append((path, params))
            return response

    monkeypatch.setattr(order_events_module, "WBClient", FakeClient)

    rows, next_cursor, response_rows = await OrderEventsService(
        "token",
        max_retry_wait_seconds=0,
    ).fetch_range_page(
        cursor="2026-06-01T00:00:00",
        date_from=date(2026, 6, 1),
        date_to=date(2026, 6, 7),
    )

    assert len(calls) == 1
    assert calls[0][1] == {"dateFrom": "2026-06-01T00:00:00", "flag": 0}
    assert [row.srid for row in rows] == ["inside"]
    assert next_cursor == "2026-06-12T11:00:00"
    assert response_rows == 2
