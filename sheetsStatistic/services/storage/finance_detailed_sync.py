from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from services.storage.finance_db import FinanceDbService
from services.storage.finance_detailed_db import FinanceDetailedDbService
from services.storage.paid_storage_sync import resolve_telegram_id_by_spreadsheet
from services.wildberries.client import WBRetryLaterError
from services.wildberries.finance import FinanceDetailedService, _iter_windows
from services.wildberries.request_budget import interval


@dataclass(frozen=True)
class FinanceDetailedSyncResult:
    rows_written: int
    completed: bool
    last_rrd_id: int
    pages: int
    stopped_reason: str | None = None


async def sync_finance_detailed_period_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
    period: str = "weekly",
    max_retry_wait_seconds: float | None = None,
    start_rrd_id: int = 0,
    replace_existing: bool | None = None,
    return_result: bool = False,
    single_page: bool = False,
    resume: bool = True,
) -> int | FinanceDetailedSyncResult:
    """Persist every page, draining all windows unless a stream owns continuation.

    Full runs resume exact window/type checkpoints. Use resume=False for an
    explicit re-read. Partial pages are upserted, never used to delete a period.
    A deferred full run raises rather than reporting partial data as complete.
    """
    if period not in {"daily", "weekly"}:
        raise ValueError("period must be daily or weekly")
    if start_rrd_id < 0:
        raise ValueError("Finance cursor must be nonnegative")
    windows = _iter_windows(date_from, date_to)
    if (single_page or start_rrd_id) and len(windows) != 1:
        raise ValueError("A finance cursor must belong to one window of at most 31 days")
    if single_page and not return_result:
        raise ValueError("single_page requires return_result to expose continuation")
    if replace_existing:
        raise ValueError("Paginated finance sync is append/upsert only")
    total_rows = total_pages = last_cursor = 0
    log_db = FinanceDbService()
    for window_from, window_to in windows:
        cursor = start_rrd_id
        if resume and not single_page and not cursor:
            cursor, completed = await log_db.detailed_resume_state(
                spreadsheet_id, date_from=window_from, date_to=window_to, period=period,
            )
            if completed:
                last_cursor = cursor
                continue
        while True:
            result = await _sync_finance_page_to_db(
                spreadsheet_id=spreadsheet_id, wb_api_key=wb_api_key,
                date_from=window_from, date_to=window_to, period=period,
                max_retry_wait_seconds=max_retry_wait_seconds, start_rrd_id=cursor,
            )
            total_rows += result.rows_written
            total_pages += result.pages
            last_cursor = result.last_rrd_id
            if single_page:
                return result
            if result.completed:
                break
            if result.stopped_reason == "basic-pagination":
                if last_cursor <= cursor:
                    raise RuntimeError("Finance pagination cursor did not advance")
                cursor = last_cursor
                continue
            # WBClient already recorded the quota deadline; do not busy-retry.
            delay = interval(wb_api_key, "/api/finance/v1/sales-reports/detailed")
            if str(result.stopped_reason or "").startswith("retry-after:"):
                delay = max(delay, float(result.stopped_reason.split(":", 1)[1].rstrip("s")))
            raise WBRetryLaterError(
                method="POST", path="/api/finance/v1/sales-reports/detailed",
                status=0, retry_after_seconds=delay,
                url="https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed",
            )
    result = FinanceDetailedSyncResult(total_rows, True, last_cursor, total_pages)
    return result if return_result else total_rows


async def _sync_finance_page_to_db(
    *, spreadsheet_id: str, wb_api_key: str, date_from: date, date_to: date,
    period: str, max_retry_wait_seconds: float | None, start_rrd_id: int,
) -> FinanceDetailedSyncResult:
    db = FinanceDetailedDbService()
    await db.ensure_tables()
    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    finance_log_db = FinanceDbService()
    min_interval = interval(wb_api_key, "/api/finance/v1/sales-reports/detailed")
    # HTTP-level reservations, not sync-log timestamps, are authoritative.
    log_id = await finance_log_db.log_start(
        spreadsheet_id,
        request_kind=period,
        date_from=date_from,
        date_to=date_to,
        rrd_id_from=start_rrd_id,
        telegram_id=telegram_id,
    )
    service = FinanceDetailedService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
        single_page_mode=True,
    )
    try:
        result = await service.fetch(
            date_from=date_from,
            date_to=date_to,
            period=period,
            start_rrd_id=start_rrd_id,
        )
        rows = result.rows
        saved = 0
        if rows:
            saved = await db.replace_period(
                spreadsheet_id=spreadsheet_id,
                date_from=date_from,
                date_to=date_to,
                rows=rows,
                telegram_id=telegram_id,
                replace_existing=False,
            )
        status = "ok"
        retry_after_seconds = None
        stopped_reason = str(result.stopped_reason or "")
        if not result.completed:
            status = "pagination_stopped"
            if stopped_reason.startswith("retry-after:"):
                status = "retry_after"
                try:
                    retry_after_seconds = max(
                        float(stopped_reason.split(":", 1)[1].rstrip("s")),
                        min_interval,
                    )
                except (TypeError, ValueError):
                    retry_after_seconds = min_interval
        await finance_log_db.log_complete(
            log_id,
            status=status,
            rrd_id_to=int(result.last_rrd_id or 0),
            pages=int(result.pages or 0),
            rows_written=saved,
            retry_after_seconds=retry_after_seconds,
            error_message=stopped_reason[:2000] or None,
        )
        sync_result = FinanceDetailedSyncResult(
            rows_written=saved,
            completed=bool(result.completed),
            last_rrd_id=int(result.last_rrd_id or 0),
            pages=int(result.pages or 0),
            stopped_reason=result.stopped_reason,
        )
        return sync_result
    except Exception as exc:
        await finance_log_db.log_complete(
            log_id,
            status="failed",
            error_message=str(exc)[:2000],
        )
        raise
