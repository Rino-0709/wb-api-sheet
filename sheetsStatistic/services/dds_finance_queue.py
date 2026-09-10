from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from loguru import logger
from sqlalchemy import select

from config import settings
from database.models import ClientAccount, ClientSpreadsheet, ClientSyncProgress, UserSheet
from database.session import get_session
from services.runtime_state import ClientRuntimeService
from services.storage.finance_db import FinanceDbService
from services.wildberries.finance import FinanceDetailedService
from services.wildberries.rate_limits import FinanceBasicPolicy, FinanceRateLimitBlocked
from utils.date_utils import msk_yesterday
from utils.encryption import decrypt_key


STREAM_DDS_FINANCE = "dds_finance_sheet"
_INTERVAL_SECONDS = 12 * 60 * 60
_UTC = timezone.utc
_PAGE_LIMIT = 100_000
_MSK = timezone(timedelta(hours=3))
_WEEKLY_REPORT_READY_HOUR_MSK = 7


def _utc_now() -> datetime:
    return datetime.now(_UTC)


def _default_checkpoint() -> dict[str, Any]:
    return {
        "status": "queued",
        "next_allowed_at": 0.0,
        "last_error": "",
        "last_rows_written": 0,
        "interval_seconds": _INTERVAL_SECONDS,
        "request_period": "",
        "request_date_from": "",
        "request_date_to": "",
        "request_rrd_id": 0,
    }


def _is_due(checkpoint_json: dict[str, Any] | None) -> bool:
    if not checkpoint_json:
        return True
    return time.time() >= float(checkpoint_json.get("next_allowed_at") or 0.0)


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _last_completed_week_end(target_date: date) -> date:
    return target_date - timedelta(days=target_date.weekday() + 1)


def _latest_available_week_end(now_msk: datetime) -> date | None:
    """Return the latest week-end date whose WB weekly report should already exist.

    WB weekly reports are formed on Wednesdays by 07:00 Moscow time for the
    previous Monday..Sunday week. Before that moment, the latest guaranteed
    weekly layer is the week before last.
    """
    current_date = now_msk.date()
    this_week_monday = current_date - timedelta(days=current_date.weekday())
    last_sunday = this_week_monday - timedelta(days=1)
    weekly_ready_at = datetime.combine(
        this_week_monday + timedelta(days=2),
        datetime.min.time(),
        tzinfo=_MSK,
    ).replace(hour=_WEEKLY_REPORT_READY_HOUR_MSK)
    if now_msk >= weekly_ready_at:
        return last_sunday

    previous_week_monday = this_week_monday - timedelta(days=7)
    return previous_week_monday - timedelta(days=1)


async def _has_weekly_report_for_period(
    spreadsheet_id: str,
    week_start: date,
    week_end: date,
) -> bool:
    # Weekly overwrite is considered ready only after the full WB request
    # has completed successfully. This avoids treating a partially paginated
    # weekly import as "final" just because some rows already landed in DB.
    return await FinanceDbService().has_completed_request(
        spreadsheet_id,
        date_from=week_start,
        date_to=week_end,
        request_kinds=("weekly", "pagination"),
    )


async def _load_client_state_by_spreadsheet(
    spreadsheet_id: str,
) -> tuple[int, int, str] | None:
    async with get_session() as session:
        user_sheet = (
            await session.execute(
                select(UserSheet).where(
                    UserSheet.spreadsheet_id == spreadsheet_id,
                    UserSheet.is_active == True,
                    UserSheet.wb_api_key_encrypted.is_not(None),
                ).limit(1)
            )
        ).scalar_one_or_none()
        if user_sheet is None or not user_sheet.telegram_id or not user_sheet.wb_api_key_encrypted:
            return await _ensure_service_test_client_state(session, spreadsheet_id)
        client = (
            await session.execute(
                select(ClientAccount).where(
                    ClientAccount.legacy_telegram_id == user_sheet.telegram_id,
                    ClientAccount.is_active == True,
                ).limit(1)
            )
        ).scalar_one_or_none()
        if client is None:
            return await _ensure_service_test_client_state(session, spreadsheet_id)
        return client.id, int(user_sheet.telegram_id), decrypt_key(user_sheet.wb_api_key_encrypted)


async def _ensure_service_test_client_state(
    session,
    spreadsheet_id: str,
) -> tuple[int, int, str] | None:
    test_sid = str(getattr(settings, "wb_test_spreadsheet_id", "") or "").strip()
    test_key = str(getattr(settings, "wb_test_api_key", "") or "").strip()
    if spreadsheet_id != test_sid or not test_key:
        return None

    from database.models import ClientPlatform, ClientSpreadsheet, ClientStatus

    platform_user_id = f"service-test:{spreadsheet_id}"
    client = (
        await session.execute(
            select(ClientAccount).where(
                ClientAccount.platform == ClientPlatform.MANUAL,
                ClientAccount.platform_user_id == platform_user_id,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if client is None:
        client = ClientAccount(
            platform=ClientPlatform.MANUAL,
            platform_user_id=platform_user_id,
            display_name="Service Test Spreadsheet",
            status=ClientStatus.ACTIVE,
            is_active=True,
        )
        session.add(client)
        await session.flush()

    client_sheet = (
        await session.execute(
            select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client.id).limit(1)
        )
    ).scalar_one_or_none()
    if client_sheet is None:
        client_sheet = ClientSpreadsheet(
            client_id=client.id,
            spreadsheet_id=spreadsheet_id,
            spreadsheet_url="",
            starter_spreadsheet_id="",
            status="ready",
            apps_script_configured=True,
        )
        session.add(client_sheet)
        await session.flush()
    else:
        client_sheet.spreadsheet_id = spreadsheet_id
        client_sheet.status = "ready"
        client_sheet.apps_script_configured = True

    return client.id, 0, test_key


async def _load_due_progress_rows() -> list[ClientSyncProgress]:
    async with get_session() as session:
        rows = (
            await session.execute(
                select(ClientSyncProgress)
                .join(ClientAccount, ClientAccount.id == ClientSyncProgress.client_id)
                .where(
                    ClientSyncProgress.stream_key == STREAM_DDS_FINANCE,
                    ClientAccount.is_active == True,
                )
            )
        ).scalars().all()
    return [row for row in rows if str((row.checkpoint_json or {}).get("status") or "") != "done" and _is_due(row.checkpoint_json)]


async def enqueue_nightly_dds_finance_refresh(
    spreadsheet_id: str,
    target_date: date,
) -> bool:
    state = await _load_client_state_by_spreadsheet(spreadsheet_id)
    if state is None:
        logger.info(f"DDS finance queue: skip enqueue, no active client/key for {spreadsheet_id}")
        return False

    client_id, _, _ = state
    runtime = ClientRuntimeService()
    async with get_session() as session:
        progress = (
            await session.execute(
                select(ClientSyncProgress).where(
                    ClientSyncProgress.client_id == client_id,
                    ClientSyncProgress.stream_key == STREAM_DDS_FINANCE,
                )
            )
        ).scalar_one_or_none()
        checkpoint = dict(progress.checkpoint_json or _default_checkpoint()) if progress else _default_checkpoint()
        checkpoint["status"] = "queued"
        checkpoint["last_error"] = ""
        checkpoint["target_date"] = target_date.isoformat()
        checkpoint["last_rows_written"] = int(checkpoint.get("last_rows_written") or 0)
        await runtime.upsert_progress(
            session,
            client_id=client_id,
            stream_key=STREAM_DDS_FINANCE,
            cursor_date=target_date,
            checkpoint_json=checkpoint,
        )
    return True


async def _plan_request(
    spreadsheet_id: str,
    target_date: date,
) -> dict[str, Any] | None:
    finance_db = FinanceDbService()
    now_msk = datetime.now(_MSK)
    latest_weekly_end = _latest_available_week_end(now_msk)
    last_closed_week_end = _last_completed_week_end(target_date)
    weekly_candidate_end = min(last_closed_week_end, latest_weekly_end) if latest_weekly_end else None

    if weekly_candidate_end is not None:
        weekly_candidate_start = weekly_candidate_end - timedelta(days=6)
        has_weekly_fact = await _has_weekly_report_for_period(
            spreadsheet_id,
            weekly_candidate_start,
            weekly_candidate_end,
        )
        if not has_weekly_fact:
            return {
                "period": "weekly",
                "date_from": weekly_candidate_start,
                "date_to": weekly_candidate_end,
                "rrd_id": 0,
            }

    daily_floor = (weekly_candidate_end + timedelta(days=1)) if weekly_candidate_end else target_date
    last_daily_to = await finance_db.last_completed_request_date_to(
        spreadsheet_id,
        request_kinds=("daily",),
        min_date_to=daily_floor,
    )
    daily_from = max(
        daily_floor,
        (last_daily_to + timedelta(days=1)) if last_daily_to is not None else daily_floor,
    )
    if daily_from > target_date:
        return None
    return {
        "period": "daily",
        "date_from": daily_from,
        "date_to": target_date,
        "rrd_id": 0,
    }


async def _fetch_request(
    *,
    spreadsheet_id: str,
    telegram_id: int,
    wb_api_key: str,
    request: dict[str, Any],
) -> tuple[Any, int]:
    db = FinanceDbService()
    await db.ensure_tables()
    policy = FinanceBasicPolicy()
    now = _utc_now()
    recent_calls = await db.recent_call_times(spreadsheet_id, since=now - timedelta(hours=24))
    if recent_calls:
        latest_call = max(recent_calls)
        hidden_wait_until = latest_call + timedelta(seconds=60)
        if now < hidden_wait_until:
            raise FinanceRateLimitBlocked(
                wait_until=hidden_wait_until,
                reason=(
                    f"Hidden safety interval 60s after the last finance call: "
                    f"last call at {latest_call.isoformat()}, retry after {hidden_wait_until.isoformat()}"
                ),
            )
    last_success = await db.last_success_at(spreadsheet_id)
    last_retry_after_seconds, last_retry_after_at = await db.last_retry_after(spreadsheet_id)
    verdict = policy.check(
        now=now,
        last_success_at=last_success,
        recent_call_times=recent_calls,
        last_retry_after_seconds=last_retry_after_seconds,
        last_retry_after_at=last_retry_after_at,
    )
    if not verdict.allowed:
        raise FinanceRateLimitBlocked(
            wait_until=verdict.wait_until or (now + timedelta(seconds=_INTERVAL_SECONDS)),
            reason=verdict.reason,
        )

    request_kind = "pagination" if int(request.get("rrd_id") or 0) > 0 else str(request.get("period") or "initial")
    log_id = await db.log_start(
        spreadsheet_id,
        request_kind=request_kind,
        date_from=request["date_from"],
        date_to=request["date_to"],
        rrd_id_from=int(request.get("rrd_id") or 0),
        telegram_id=telegram_id,
    )

    try:
        service = FinanceDetailedService(
            wb_api_key,
            page_limit=_PAGE_LIMIT,
            max_retry_wait_seconds=0,
            single_page_mode=True,
        )
        result = await service.fetch(
            date_from=request["date_from"],
            date_to=request["date_to"],
            period=str(request["period"]),
            start_rrd_id=int(request.get("rrd_id") or 0),
        )
    except FinanceRateLimitBlocked as exc:
        await db.log_complete(
            log_id,
            status="rate_limited",
            error_message=exc.reason,
        )
        raise
    except Exception as exc:
        await db.log_complete(
            log_id,
            status="failed",
            error_message=str(exc)[:2000],
        )
        raise

    rows = [item for item in result.rows if isinstance(item, dict)]
    last_rrd_id = int(result.last_rrd_id or 0)
    completed = bool(result.completed)
    rows_written = 0
    if rows:
        rows_written = await db.replace_period(
            spreadsheet_id=spreadsheet_id,
            date_from=request["date_from"],
            date_to=request["date_to"],
            rows=rows,
            telegram_id=telegram_id,
            replace_existing=int(request.get("rrd_id") or 0) <= 0,
        )

    log_status = "ok"
    retry_after_seconds = None
    error_message = None
    if not completed:
        log_status = "pagination_stopped"
        stopped_reason = str(result.stopped_reason or "")
        if stopped_reason.startswith("retry-after:"):
            log_status = "retry_after"
            try:
                retry_after_seconds = float(stopped_reason.split(":", 1)[1].rstrip("s"))
            except (TypeError, ValueError):
                retry_after_seconds = None
            error_message = stopped_reason[:2000]
    await db.log_complete(
        log_id,
        status=log_status,
        rrd_id_to=last_rrd_id,
        pages=max(int(result.pages or 0), 1),
        rows_written=rows_written,
        retry_after_seconds=retry_after_seconds,
        error_message=error_message,
    )
    response_payload = {
        "rows": rows,
        "completed": completed,
        "last_rrd_id": last_rrd_id,
        "stopped_reason": result.stopped_reason,
    }
    return response_payload, rows_written


async def _set_progress_state(
    *,
    client_id: int,
    target_date: date,
    checkpoint: dict[str, Any],
) -> None:
    runtime = ClientRuntimeService()
    async with get_session() as session:
        await runtime.upsert_progress(
            session,
            client_id=client_id,
            stream_key=STREAM_DDS_FINANCE,
            cursor_date=target_date,
            checkpoint_json=checkpoint,
        )


async def _refresh_dds_from_db(spreadsheet_id: str, target_date: date) -> None:
    from scripts.build_dds_sheet import nightly_refresh

    await nightly_refresh(
        spreadsheet_id,
        target_date=target_date,
        enqueue_api=False,
    )


async def _refresh_finance_dependent_sheets(
    spreadsheet_id: str,
    target_date: date,
    wb_api_key: str,
) -> None:
    await _refresh_dds_from_db(spreadsheet_id, target_date)

    from services.sheets.master_builder import MasterBuilder

    builder = MasterBuilder()
    for sheet_name in ("ОПиУ - P&L", "ABC Анализ", "РНП по SKU"):
        try:
            await builder.refresh_sheet(
                spreadsheet_id,
                sheet_name,
                wb_api_key=wb_api_key,
            )
        except Exception as exc:
            logger.warning(
                f"DDS finance queue: dependent sheet refresh skipped for "
                f"{sheet_name} in {spreadsheet_id}: {exc}"
            )


async def _process_progress_row(progress: ClientSyncProgress) -> None:
    async with get_session() as session:
        client = await session.get(ClientAccount, progress.client_id)
        if client is None or client.legacy_telegram_id is None or not client.is_active:
            if client is None or not client.is_active:
                return
            client_sheet = (
                await session.execute(
                    select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client.id).limit(1)
                )
            ).scalar_one_or_none()
            test_sid = str(getattr(settings, "wb_test_spreadsheet_id", "") or "").strip()
            test_key = str(getattr(settings, "wb_test_api_key", "") or "").strip()
            if (
                client_sheet is None
                or not client_sheet.spreadsheet_id
                or client_sheet.spreadsheet_id != test_sid
                or not test_key
            ):
                return
            spreadsheet_id = client_sheet.spreadsheet_id
            telegram_id = 0
            wb_api_key = test_key
        else:
            user_sheet = (
                await session.execute(
                    select(UserSheet).where(
                        UserSheet.telegram_id == client.legacy_telegram_id,
                        UserSheet.is_active == True,
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if user_sheet is None or not user_sheet.spreadsheet_id or not user_sheet.wb_api_key_encrypted:
                return
            spreadsheet_id = user_sheet.spreadsheet_id
            telegram_id = int(client.legacy_telegram_id)
            wb_api_key = decrypt_key(user_sheet.wb_api_key_encrypted)

    target_date = progress.cursor_date or msk_yesterday()
    checkpoint = dict(progress.checkpoint_json or _default_checkpoint())
    request_period = str(checkpoint.get("request_period") or "").strip()
    request_from = _parse_date(checkpoint.get("request_date_from"))
    request_to = _parse_date(checkpoint.get("request_date_to"))
    request_rrd_id = int(checkpoint.get("request_rrd_id") or 0)

    request: dict[str, Any] | None
    if request_period and request_from and request_to:
        request = {
            "period": request_period,
            "date_from": request_from,
            "date_to": request_to,
            "rrd_id": request_rrd_id,
        }
    else:
        request = await _plan_request(spreadsheet_id, target_date)

    if request is None:
        done_checkpoint = _default_checkpoint()
        done_checkpoint["status"] = "done"
        done_checkpoint["target_date"] = target_date.isoformat()
        await _set_progress_state(
            client_id=progress.client_id,
            target_date=target_date,
            checkpoint=done_checkpoint,
        )
        await _refresh_dds_from_db(spreadsheet_id, target_date)
        return

    checkpoint["request_period"] = request["period"]
    checkpoint["request_date_from"] = request["date_from"].isoformat()
    checkpoint["request_date_to"] = request["date_to"].isoformat()
    checkpoint["request_rrd_id"] = int(request.get("rrd_id") or 0)
    checkpoint["target_date"] = target_date.isoformat()

    try:
        result, rows_written = await _fetch_request(
            spreadsheet_id=spreadsheet_id,
            telegram_id=telegram_id,
            wb_api_key=wb_api_key,
            request=request,
        )
    except FinanceRateLimitBlocked as exc:
        checkpoint["status"] = "queued"
        checkpoint["last_error"] = exc.reason[:1000]
        checkpoint["next_allowed_at"] = exc.wait_until.timestamp()
        await _set_progress_state(
            client_id=progress.client_id,
            target_date=target_date,
            checkpoint=checkpoint,
        )
        return
    except Exception as exc:
        checkpoint["status"] = "queued"
        checkpoint["last_error"] = str(exc)[:1000]
        checkpoint["next_allowed_at"] = time.time() + _INTERVAL_SECONDS
        await _set_progress_state(
            client_id=progress.client_id,
            target_date=target_date,
            checkpoint=checkpoint,
        )
        logger.exception(
            "DDS finance queue failed "
            f"spreadsheet_id={spreadsheet_id} target_date={target_date}"
        )
        return

    checkpoint["last_rows_written"] = rows_written
    await _refresh_finance_dependent_sheets(spreadsheet_id, target_date, wb_api_key)

    if not bool(result.get("completed")):
        checkpoint["status"] = "queued"
        checkpoint["last_error"] = str(result.get("stopped_reason") or "")[:1000]
        checkpoint["request_rrd_id"] = int(result.get("last_rrd_id") or 0)
        retry_after_seconds = _INTERVAL_SECONDS
        stopped_reason = str(result.get("stopped_reason") or "")
        if stopped_reason.startswith("retry-after:"):
            try:
                retry_after_seconds = max(
                    float(stopped_reason.split(":", 1)[1].rstrip("s")),
                    _INTERVAL_SECONDS,
                )
            except (TypeError, ValueError):
                retry_after_seconds = _INTERVAL_SECONDS
        checkpoint["next_allowed_at"] = time.time() + retry_after_seconds
        await _set_progress_state(
            client_id=progress.client_id,
            target_date=target_date,
            checkpoint=checkpoint,
        )
        return

    done_checkpoint = _default_checkpoint()
    done_checkpoint["status"] = "done"
    done_checkpoint["target_date"] = target_date.isoformat()
    done_checkpoint["last_rows_written"] = rows_written
    await _set_progress_state(
        client_id=progress.client_id,
        target_date=target_date,
        checkpoint=done_checkpoint,
    )


async def run_dds_finance_queue_tick() -> None:
    due_rows = await _load_due_progress_rows()
    if not due_rows:
        return
    logger.info(f"DDS finance queue tick: processing {len(due_rows)} due item(s)")
    for row in due_rows:
        await _process_progress_row(row)
