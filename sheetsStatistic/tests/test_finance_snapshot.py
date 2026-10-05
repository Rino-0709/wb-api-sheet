from contextlib import asynccontextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql

from services import backfill_coordinator as coordinator
from services.storage import finance_detailed_db as storage


@pytest.mark.asyncio
@pytest.mark.parametrize("reason,completed,rows,done", [
    ("basic-pagination", False, 10, False),
    (None, True, 0, True),
    ("retry-after:3600s", False, 0, False),
])
async def test_finance_continues_same_period_until_exhausted(monkeypatch, reason, completed, rows, done):
    progress = SimpleNamespace(cursor_date=date(2026, 9, 9), cursor_text="123",
        cursor_int=None, checkpoint_json={"finance_date_from": "2026-08-01",
                                        "finance_date_to": "2026-08-07"})
    sync = AsyncMock(return_value=SimpleNamespace(rows_written=rows, completed=completed,
        last_rrd_id=999, stopped_reason=reason))
    mark = AsyncMock()
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=progress))
    monkeypatch.setattr(coordinator, "sync_finance_detailed_period_to_db", sync)
    monkeypatch.setattr(coordinator, "_mark_success", mark)
    await coordinator._process_finance_detailed(1, coordinator.STREAM_FINANCE_DETAILED,
        "sheet", "basic-token", date(2026, 9, 9), date(2026, 9, 10))
    args = sync.await_args.kwargs
    assert (args["date_from"], args["date_to"]) == (date(2026, 8, 1), date(2026, 8, 7))
    assert args["start_rrd_id"] == 123
    assert args["single_page"] is True
    assert args["period"] == "weekly"
    assert args["replace_existing"] is False
    assert mark.await_args.kwargs["done"] is done
    if done:
        assert mark.await_args.kwargs["cursor_text"] is None
        assert mark.await_args.kwargs["checkpoint_extra"]["possibly_incomplete"] is False
    else:
        assert mark.await_args.kwargs["cursor_text"] == "999"


@pytest.mark.asyncio
async def test_legacy_incomplete_done_snapshot_is_recovered_without_deleting(monkeypatch):
    progress = SimpleNamespace(cursor_date=date(2026, 9, 11), cursor_text=None,
        cursor_int=None, checkpoint_json={"status": "done", "possibly_incomplete": True,
            "finance_date_from": "2026-08-01", "finance_date_to": "2026-08-07"})
    assert coordinator._progress_done(progress) is False
    sync = AsyncMock(return_value=SimpleNamespace(rows_written=10, completed=False,
        last_rrd_id=999, stopped_reason="basic-pagination"))
    mark = AsyncMock()
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=progress))
    monkeypatch.setattr(coordinator, "sync_finance_detailed_period_to_db", sync)
    monkeypatch.setattr(coordinator, "_mark_success", mark)
    await coordinator._process_finance_detailed(1, coordinator.STREAM_FINANCE_DETAILED,
        "sheet", "basic-token", date(2026, 9, 9), date(2026, 9, 10))
    args = sync.await_args.kwargs
    assert args["date_from"] == date(2026, 8, 1)
    assert args["start_rrd_id"] == 0
    assert args["replace_existing"] is False
    assert mark.await_args.kwargs["done"] is False
    assert mark.await_args.kwargs["cursor_text"] == "999"
    assert mark.await_args.kwargs["checkpoint_extra"]["possibly_incomplete"] is False


@pytest.mark.asyncio
async def test_zero_cursor_retry_keeps_original_period(monkeypatch):
    progress = SimpleNamespace(cursor_date=date(2026, 8, 1), cursor_text="0",
        cursor_int=None, checkpoint_json={"finance_date_from": "2026-08-01",
                                        "finance_date_to": "2026-08-07"})
    sync = AsyncMock(return_value=SimpleNamespace(rows_written=0, completed=False,
        last_rrd_id=0, stopped_reason="retry-after:60s"))
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=progress))
    monkeypatch.setattr(coordinator, "sync_finance_detailed_period_to_db", sync)
    monkeypatch.setattr(coordinator, "_mark_success", AsyncMock())
    await coordinator._process_finance_detailed(1, coordinator.STREAM_FINANCE_DETAILED,
        "sheet", "basic-token", date(2026, 9, 9), date(2026, 9, 10))
    assert sync.await_args.kwargs["date_from"] == date(2026, 8, 1)


@pytest.mark.asyncio
async def test_snapshot_upserts_changed_fields_without_delete(monkeypatch):
    session = AsyncMock()

    @asynccontextmanager
    async def get_session():
        yield session

    monkeypatch.setattr(storage, "get_session", get_session)
    count = await storage.FinanceDetailedDbService().replace_period(
        spreadsheet_id="sheet", date_from=date(2026, 9, 4), date_to=date(2026, 9, 10),
        rows=[{"rrdId": 123, "rrDate": "2026-09-05", "forPay": "42.5"}],
        replace_existing=False)
    assert count == 1
    session.execute.assert_awaited_once()
    sql = str(session.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT ON CONSTRAINT uq_finance_detailed_daily_sheet_rrd DO UPDATE" in sql
    assert "for_pay = excluded.for_pay" in sql
    assert "DELETE" not in sql
    session.execute.reset_mock()
    await storage.FinanceDetailedDbService().replace_period(
        spreadsheet_id="sheet", date_from=date(2026, 9, 4), date_to=date(2026, 9, 10),
        rows=[], replace_existing=False)
    session.execute.assert_not_awaited()
