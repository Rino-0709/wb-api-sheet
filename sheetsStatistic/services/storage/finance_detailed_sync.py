from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from services.storage.finance_db import FinanceDbService
from services.storage.finance_detailed_db import FinanceDetailedDbService
from services.storage.paid_storage_sync import resolve_telegram_id_by_spreadsheet
from services.wildberries.finance import FinanceDetailedService
from services.wildberries.rate_limits import FinanceBasicPolicy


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
) -> int | FinanceDetailedSyncResult:
    db = FinanceDetailedDbService()
    await db.ensure_tables()
    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    finance_log_db = FinanceDbService()
    policy = FinanceBasicPolicy()
    # HTTP-level reservations, not sync-log timestamps, are authoritative.
    log_id = await finance_log_db.log_start(
        spreadsheet_id,
        request_kind=period,
        date_from=date_from,
        date_to=date_to,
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
        should_replace = start_rrd_id <= 0 if replace_existing is None else replace_existing
        saved = 0
        if rows or (should_replace and result.completed):
            saved = await db.replace_period(
                spreadsheet_id=spreadsheet_id,
                date_from=date_from,
                date_to=date_to,
                rows=rows,
                telegram_id=telegram_id,
                replace_existing=should_replace,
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
                        policy.min_interval.total_seconds(),
                    )
                except (TypeError, ValueError):
                    retry_after_seconds = policy.min_interval.total_seconds()
        await finance_log_db.log_complete(
            log_id,
            status=status,
            rrd_id_to=int(result.last_rrd_id or 0),
            pages=max(int(result.pages or 0), 1),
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
        return sync_result if return_result else saved
    except Exception as exc:
        await finance_log_db.log_complete(
            log_id,
            status="failed",
            error_message=str(exc)[:2000],
        )
        raise
