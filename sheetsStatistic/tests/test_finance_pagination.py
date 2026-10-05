from contextlib import asynccontextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql

from services.storage import finance_db, finance_detailed_sync as sync
from services.wildberries.client import WBRetryLaterError
from services.wildberries.finance import FinanceFetchResult


@pytest.fixture
def harness(monkeypatch):
    db = AsyncMock()
    db.replace_period.side_effect = lambda **kwargs: len(kwargs["rows"])
    log = AsyncMock()
    log.detailed_resume_state.return_value = (0, False)
    log.log_start.return_value = 1
    service = AsyncMock()
    monkeypatch.setattr(sync, "FinanceDetailedDbService", lambda: db)
    monkeypatch.setattr(sync, "FinanceDbService", lambda: log)
    monkeypatch.setattr(sync, "FinanceDetailedService", lambda *args, **kwargs: service)
    monkeypatch.setattr(sync, "resolve_telegram_id_by_spreadsheet", AsyncMock(return_value=42))
    monkeypatch.setattr(sync, "interval", lambda *args: 60)
    return SimpleNamespace(db=db, log=log, service=service)


def page(cursor):
    return FinanceFetchResult(rows=[{"rrdId": cursor}], pages=1,
        last_rrd_id=cursor, completed=False, stopped_reason="basic-pagination")


async def run_sync(**kwargs):
    return await sync.sync_finance_detailed_period_to_db(
        spreadsheet_id="sheet", wb_api_key="test", date_from=date(2026, 7, 1),
        date_to=kwargs.pop("date_to", date(2026, 7, 7)), **kwargs)


@pytest.mark.asyncio
async def test_all_pages_are_committed_before_next_request_and_empty_confirms_end(harness):
    results = [page(10), page(20), FinanceFetchResult(pages=1, last_rrd_id=20)]

    async def fetch(**kwargs):
        index = 3 - len(results)
        assert harness.db.replace_period.await_count == index
        assert kwargs["start_rrd_id"] == [0, 10, 20][index]
        assert harness.log.log_complete.await_count == index
        return results.pop(0)

    harness.service.fetch.side_effect = fetch
    result = await run_sync(return_result=True)
    assert (result.rows_written, result.pages, result.completed) == (2, 3, True)
    assert [c.kwargs["status"] for c in harness.log.log_complete.await_args_list] == [
        "pagination_stopped", "pagination_stopped", "ok"]
    assert [c.kwargs["rrd_id_from"] for c in harness.log.log_start.await_args_list] == [0, 10, 20]
    assert all(c.kwargs["replace_existing"] is False for c in harness.db.replace_period.await_args_list)


@pytest.mark.asyncio
async def test_retry_leaves_page_durable_and_resumes_exact_period(harness):
    harness.service.fetch.side_effect = [page(10), FinanceFetchResult(
        pages=0, last_rrd_id=10, completed=False, stopped_reason="retry-after:120s")]
    with pytest.raises(WBRetryLaterError) as error:
        await run_sync()
    assert error.value.retry_after_seconds == 120
    harness.db.replace_period.assert_awaited_once()
    assert harness.log.log_complete.await_args.kwargs["pages"] == 0
    assert harness.log.log_complete.await_args.kwargs["rrd_id_to"] == 10
    harness.log.detailed_resume_state.return_value = (10, False)
    harness.service.fetch.side_effect = [page(20), FinanceFetchResult(pages=1, last_rrd_id=20)]
    assert await run_sync() == 1
    assert harness.service.fetch.await_args_list[2].kwargs["start_rrd_id"] == 10
    harness.log.detailed_resume_state.assert_awaited_with("sheet", date_from=date(2026, 7, 1),
        date_to=date(2026, 7, 7), period="weekly")


@pytest.mark.asyncio
async def test_failure_does_not_erase_saved_pages_or_mark_success(harness):
    harness.service.fetch.side_effect = [page(10), RuntimeError("unavailable")]
    with pytest.raises(RuntimeError, match="unavailable"):
        await run_sync()
    harness.db.replace_period.assert_awaited_once()
    assert harness.log.log_complete.await_args.kwargs["status"] == "failed"


@pytest.mark.asyncio
async def test_90_days_use_three_windows_and_reset_cursor(harness):
    harness.service.fetch.side_effect = [
        page(100), FinanceFetchResult(pages=1, last_rrd_id=100),
        page(200), FinanceFetchResult(pages=1, last_rrd_id=200),
        page(300), FinanceFetchResult(pages=1, last_rrd_id=300),
    ]
    result = await run_sync(date_to=date(2026, 9, 28), period="daily", return_result=True)
    calls = harness.service.fetch.await_args_list
    assert [c.kwargs["start_rrd_id"] for c in calls] == [0, 100, 0, 200, 0, 300]
    assert [(c.kwargs["date_from"], c.kwargs["date_to"]) for c in calls[::2]] == [
        (date(2026, 7, 1), date(2026, 7, 31)),
        (date(2026, 8, 1), date(2026, 8, 31)),
        (date(2026, 9, 1), date(2026, 9, 28)),
    ]
    assert (result.completed, result.rows_written, result.pages) == (True, 3, 6)


@pytest.mark.asyncio
async def test_restart_skips_completed_windows_and_resumes_second_window(harness):
    harness.log.detailed_resume_state.side_effect = [(100, True), (200, False), (0, False)]
    harness.service.fetch.side_effect = [FinanceFetchResult(pages=1, last_rrd_id=200),
                                       FinanceFetchResult(pages=1)]
    await run_sync(date_to=date(2026, 9, 28))
    calls = harness.service.fetch.await_args_list
    assert len(calls) == 2
    assert calls[0].kwargs["date_from"] == date(2026, 8, 1)
    assert calls[0].kwargs["start_rrd_id"] == 200


@pytest.mark.asyncio
async def test_explicit_reread_ignores_completed_log(harness):
    harness.service.fetch.return_value = FinanceFetchResult(pages=1)
    await run_sync(resume=False)
    harness.log.detailed_resume_state.assert_not_awaited()
    assert harness.service.fetch.await_args.kwargs["start_rrd_id"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs", [
    {"single_page": True}, {"replace_existing": True},
    {"date_to": date(2026, 9, 28), "start_rrd_id": 100},
    {"date_to": date(2026, 9, 28), "single_page": True, "return_result": True},
])
async def test_unsafe_options_fail_before_wb_or_db(harness, kwargs):
    with pytest.raises(ValueError):
        await run_sync(**kwargs)
    harness.service.fetch.assert_not_awaited()
    harness.db.replace_period.assert_not_awaited()


@pytest.mark.asyncio
async def test_resume_query_is_scoped_to_sheet_dates_kind_and_persisted_pages(monkeypatch):
    session = AsyncMock()
    session.execute.return_value = SimpleNamespace(first=lambda: (123, "pagination_stopped"))

    @asynccontextmanager
    async def get_session():
        yield session

    monkeypatch.setattr(finance_db, "get_session", get_session)
    result = await finance_db.FinanceDbService().detailed_resume_state("sheet",
        date_from=date(2026, 7, 1), date_to=date(2026, 7, 7), period="weekly")
    assert result == (123, False)
    statement = session.execute.await_args.args[0].compile(dialect=postgresql.dialect())
    sql = str(statement)
    assert "spreadsheet_id =" in sql and "date_from =" in sql and "date_to =" in sql
    assert "request_kind =" in sql and "status IN" in sql
    assert "started_at DESC" in sql and "id DESC" in sql
    assert ["ok", "pagination_stopped", "retry_after"] in statement.params.values()
