from __future__ import annotations

import asyncio
import aiohttp
import time
from dataclasses import dataclass, replace
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo
from uuid import uuid4
from services.wildberries.request_budget import replay_scope, clear_pages, interval
from services import nightly_window

from loguru import logger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from config import settings
from database.models import (
    ClientAccount,
    ClientSyncJob,
    ClientSpreadsheet,
    ClientStatus,
    ClientSyncProgress,
    SyncJobStatus,
    SyncJobType,
    UserSheet,
    CabinetNotification,
)
from database.session import get_session
from services.runtime_state import ClientRuntimeService
from services.initial_load import latest_initial_job
from services.sheets.master_builder import MasterSheetBuilder
from services.storage.ad_campaigns_sync import sync_ad_campaigns_period_to_db
from services.storage.feedbacks_sync import (
    sync_feedbacks_chunk_to_db,
    sync_feedbacks_status_to_db,
)
from services.storage.finance_detailed_sync import sync_finance_detailed_period_to_db
from services.storage.funnel_db import FunnelDbService
from services.storage.funnel_sync import sync_funnel_period_to_db
from services.storage.order_events_sync import (
    sync_order_events_day_to_db,
    sync_order_events_page_to_db,
)
from services.storage.paid_storage_db import PaidStorageDbService
from services.storage.paid_storage_sync import resolve_telegram_id_by_spreadsheet
from services.storage.sale_events_sync import sync_sale_events_period_to_db
from services.storage.warehouses_sync import save_warehouse_snapshot_rows
from services.cabinet_notifier import send_cabinet_message
from services.wildberries.client import WBRetryLaterError
from services.wildberries.rate_limits import FinanceRateLimitBlocked
from services.wildberries.paid_storage import PaidStorageService
from services.wildberries.token_tier import WB_TOKEN_BASIC
from services.wildberries.access import effective_token_tier
from services.wildberries.warehouse_remains import WarehouseRemainsService
from utils.date_utils import msk_yesterday
from utils.encryption import decrypt_key


_UTC = timezone.utc

STREAM_ORDERS_RAW = "backfill_orders_raw"
STREAM_SALES_RAW = "backfill_sales_raw"
STREAM_FUNNEL = "backfill_funnel"
STREAM_ADS = "backfill_ads"
STREAM_WAREHOUSE = "backfill_warehouse"
STREAM_FINANCE_DETAILED = "backfill_finance_detailed"
STREAM_PAID_STORAGE = "backfill_paid_storage"
STREAM_FEEDBACKS = "backfill_feedbacks"
STREAM_REBUILD_STATE = "backfill_rebuild_state"
_RUNNING_SYNC_JOB_MAX_AGE_HOURS = 12
_CLIENT_TICK_LOCKS: dict[int, asyncio.Lock] = {}
_CLIENT_RUNNERS: dict[int, asyncio.Task] = {}
_CLIENT_REBUILD_RUNNERS: dict[int, asyncio.Task] = {}
_CLIENT_SHEET_LOCKS: dict[int, asyncio.Lock] = {}
_ORDERS_BACKFILL_DIRECTION = "newest_first"
_ORDERS_SPP_MODE = "paged_spp_v1"
_FUNNEL_BACKFILL_DIRECTION = "newest_first"

@dataclass(frozen=True)
class _StreamSpec:
    key: str
    interval_seconds: int
    processor: Callable[[int, str, str, date, date], Awaitable[bool]]


def _utc_now() -> datetime:
    return datetime.now(_UTC)


def _target_period() -> tuple[date, date]:
    date_to = msk_yesterday()
    date_from = date_to - timedelta(days=29)
    return date_from, date_to


async def _initial_period(client_id: int) -> tuple[date, date] | None:
    async with get_session() as session:
        job = await latest_initial_job(session, client_id)
        if (job and job.status != SyncJobStatus.COMPLETED
                and job.target_date_from and job.target_date_to):
            return job.target_date_from, job.target_date_to
    return None


def _checkpoint_status(checkpoint_json: dict[str, Any] | None) -> str:
    return str((checkpoint_json or {}).get("status") or "")


def _nightly_stop_before_next_seconds() -> int:
    minutes = int(getattr(settings, "nightly_background_stop_before_next_minutes", 240) or 240)
    return max(0, minutes * 60)


def _seconds_until_next_nightly(update_offset_minutes: int) -> float:
    tz = ZoneInfo(str(settings.scheduler_timezone or "Europe/Moscow"))
    now = datetime.now(tz)
    base_hour = int(settings.scheduler_base_hour or 0) % 24
    total_minutes = (base_hour * 60 + int(update_offset_minutes or 0)) % (24 * 60)
    candidate = now.replace(
        hour=total_minutes // 60,
        minute=total_minutes % 60,
        second=0,
        microsecond=0,
    )
    if candidate <= now:
        candidate += timedelta(days=1)
    return (candidate - now).total_seconds()


def _latest_completed_week_range(date_from: date, date_to: date) -> tuple[date, date]:
    week_end = date_to
    week_start = week_end - timedelta(days=6)
    return week_start, week_end


def _default_checkpoint(interval_seconds: int) -> dict[str, Any]:
    return {
        "status": SyncJobStatus.QUEUED.value,
        "next_allowed_at": 0.0,
        "last_error": "",
        "last_rows_written": 0,
        "interval_seconds": interval_seconds,
    }


def _is_due(checkpoint_json: dict[str, Any] | None) -> bool:
    if not checkpoint_json:
        return True
    next_allowed_at = float(checkpoint_json.get("next_allowed_at") or 0.0)
    return time.time() >= next_allowed_at


def _required_streams() -> tuple[str, ...]:
    if settings.reduced_service_mode:
        return (
            STREAM_ORDERS_RAW,
            STREAM_FUNNEL,
            STREAM_ADS,
            STREAM_WAREHOUSE,
            STREAM_FINANCE_DETAILED,
            *((STREAM_FEEDBACKS,) if settings.enable_feedbacks_sync else ()),
        )
    return (
        STREAM_ORDERS_RAW,
        STREAM_SALES_RAW,
        STREAM_FUNNEL,
        STREAM_ADS,
        STREAM_WAREHOUSE,
        STREAM_FINANCE_DETAILED,
        STREAM_PAID_STORAGE,
        *((STREAM_FEEDBACKS,) if settings.enable_feedbacks_sync else ()),
    )


async def run_backfill_tick() -> None:
    clients = await _load_backfilling_clients()
    if not clients:
        return

    logger.info(f"backfill_tick: processing {len(clients)} backfilling client(s)")
    # Dispatch without holding the global scheduler job until the slowest seller finishes.
    for cabinet_id in clients:
        task = _CLIENT_RUNNERS.get(cabinet_id)
        if task is None or task.done():
            task = asyncio.create_task(run_client_backfill_tick(cabinet_id))
            _CLIENT_RUNNERS[cabinet_id] = task
            task.add_done_callback(_log_runner_result)


def _log_runner_result(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception():
        logger.error("Backfill runner failed: {}", task.exception())


async def run_client_backfill_tick(cabinet_id: int) -> None:
    from services.client_tasks import track_client_task

    from services.client_tasks import is_client_paused
    if is_client_paused(cabinet_id):
        return
    async with track_client_task(cabinet_id):
        await _run_tracked_client_backfill_tick(cabinet_id)


async def _run_tracked_client_backfill_tick(cabinet_id: int) -> None:
    lock = _CLIENT_TICK_LOCKS.setdefault(cabinet_id, asyncio.Lock())
    if lock.locked():
        logger.info(
            f"backfill_tick: skipping duplicate concurrent tick for cabinet_id={cabinet_id}"
        )
        return

    async with lock:
        await _run_client_backfill_tick_locked(cabinet_id)


async def _run_client_backfill_tick_locked(cabinet_id: int) -> None:
    state = await _load_client_state(cabinet_id)
    if state is None:
        return

    client_id, spreadsheet_id, wb_api_key = state
    is_backfilling = await _client_is_backfilling(client_id)
    if not is_backfilling and not nightly_window.is_open():
        return
    if await _has_running_primary_sync_job(client_id):
        logger.info(
            f"backfill_tick: skipping cabinet_id={cabinet_id} because a primary sync job is running"
        )
        return
    initial_period = await _initial_period(client_id) if is_backfilling else None
    date_from, date_to = initial_period or _target_period()
    if is_backfilling and initial_period is None:
        await _queue_initial_funnel_catchup(client_id, date_from, date_to)
    specs = tuple(_stream_spec_for(spec.key, wb_api_key) for spec in _stream_specs())

    due_specs: list[_StreamSpec] = []
    for spec in specs:
        progress = await _get_progress(client_id, spec.key)
        if progress is None:
            checkpoint = _default_checkpoint(spec.interval_seconds)
            checkpoint.update(target_date_from=date_from.isoformat(),
                              target_date_to=date_to.isoformat(),
                              initial_history=initial_period is not None)
            if spec.key == STREAM_ORDERS_RAW:
                checkpoint["direction"] = _ORDERS_BACKFILL_DIRECTION
            elif spec.key == STREAM_FUNNEL:
                checkpoint["direction"] = _FUNNEL_BACKFILL_DIRECTION
            await _set_progress(
                client_id=client_id,
                stream_key=spec.key,
                cursor_date=(
                    date_to
                    if spec.key in {STREAM_ORDERS_RAW, STREAM_FUNNEL}
                    else date_from
                    if spec.key in {
                        STREAM_SALES_RAW,
                        STREAM_FUNNEL,
                        STREAM_FINANCE_DETAILED,
                        STREAM_PAID_STORAGE,
                    }
                    else None
                ),
                cursor_int=0 if spec.key == STREAM_FEEDBACKS else None,
                checkpoint_json=checkpoint,
            )
            due_specs.append(spec)
            continue
        if (is_backfilling and settings.reduced_service_mode and spec.key == STREAM_ORDERS_RAW
                and _progress_done(progress)
                and (progress.checkpoint_json or {}).get("orders_mode") != _ORDERS_SPP_MODE):
            checkpoint = _default_checkpoint(spec.interval_seconds)
            checkpoint.update(target_date_from=date_from.isoformat(), target_date_to=date_to.isoformat(),
                              initial_history=initial_period is not None, request_scope=uuid4().hex)
            await _set_progress(client_id=client_id, stream_key=spec.key,
                                cursor_date=date_from, cursor_text=None, checkpoint_json=checkpoint)
            due_specs.append(spec)
            continue
        if not (progress.checkpoint_json or {}).get("request_scope"):
            await _set_progress(client_id=client_id, stream_key=spec.key,
                                cursor_date=progress.cursor_date, cursor_int=progress.cursor_int,
                                cursor_text=progress.cursor_text,
                                checkpoint_json=dict(progress.checkpoint_json or {}))
        if _progress_done(progress):
            continue
        if _is_due(progress.checkpoint_json):
            due_specs.append(spec)

    if not due_specs:
        if is_backfilling:
            await _finish_client_if_complete(client_id, spreadsheet_id, wb_api_key)
            if not await _client_is_backfilling(client_id):
                start, end = _target_period()
                await prepare_client_background_streams(client_id=client_id, date_from=start, date_to=end)
            else:
                _schedule_rebuild(cabinet_id, client_id, spreadsheet_id, wb_api_key)
        else:
            _schedule_rebuild(cabinet_id, client_id, spreadsheet_id, wb_api_key)
        return

    logger.info(
        f"backfill_tick: cabinet_id={cabinet_id} due streams="
        + ", ".join(spec.key for spec in due_specs)
    )

    async def run_stream(spec):
        progress = await _get_progress(client_id, spec.key)
        checkpoint = dict(progress.checkpoint_json or {})
        start = date.fromisoformat(checkpoint["target_date_from"])
        end = date.fromisoformat(checkpoint["target_date_to"])
        scope = checkpoint["request_scope"]
        try:
            with nightly_window.scope(enabled=not is_backfilling), replay_scope(scope):
                result = await spec.processor(client_id, spec.key, spreadsheet_id, wb_api_key, start, end)
            updated = await _get_progress(client_id, spec.key)
            if updated and _progress_done(updated):
                await clear_pages(scope)
                state = dict(updated.checkpoint_json or {})
                if ((not is_backfilling or (initial_period is None and spec.key == STREAM_FUNNEL)) and state.get("pending_target_date_to")
                        and state["pending_target_date_to"] != state.get("target_date_to")):
                    pending_from = date.fromisoformat(state["pending_target_date_from"])
                    pending_to = date.fromisoformat(state["pending_target_date_to"])
                    replacement = _default_checkpoint(spec.interval_seconds)
                    replacement.update(target_date_from=pending_from.isoformat(),
                        target_date_to=pending_to.isoformat(), request_scope=uuid4().hex,
                        initial_history=False,
                        pending_target_date_from=None, pending_target_date_to=None)
                    if spec.key == STREAM_FUNNEL:
                        replacement["direction"] = _FUNNEL_BACKFILL_DIRECTION
                    if spec.key == STREAM_ORDERS_RAW:
                        replacement["direction"] = _ORDERS_BACKFILL_DIRECTION
                        if settings.reduced_service_mode:
                            replacement["target_date_from"] = _orders_refresh_start(state, pending_to).isoformat()
                    await _set_progress(client_id=client_id, stream_key=spec.key,
                        cursor_date=_initial_cursor_for_stream(spec.key, pending_from, pending_to),
                        cursor_int=0 if spec.key == STREAM_FEEDBACKS else None,
                        checkpoint_json=replacement)
            return result
        except nightly_window.NightlyWindowClosed:
            # Do not overwrite a cursor which a processor has already persisted.
            return False
        except PermissionError as exc:
            await _mark_key_update_required(client_id, cabinet_id, str(exc))
        except Exception as exc:
            # Preserve the cursor and phase on failure; sibling streams must still run.
            logger.error("Stream {} failed for cabinet {}: {}", spec.key, cabinet_id, exc)
            checkpoint["last_error"] = str(exc)[:1000]
            if (spec.key == STREAM_WAREHOUSE and isinstance(exc, aiohttp.ClientResponseError)
                    and exc.status == 404):
                await clear_pages(scope)
                checkpoint.update(phase="create", task_id="", request_scope=uuid4().hex)
            checkpoint["next_allowed_at"] = time.time() + (
                exc.retry_after_seconds if isinstance(exc, WBRetryLaterError) else 60
            )
            await _set_progress(client_id=client_id, stream_key=spec.key,
                                cursor_date=progress.cursor_date, cursor_int=progress.cursor_int,
                                cursor_text=progress.cursor_text, checkpoint_json=checkpoint)
        return False

    results = await asyncio.gather(*(run_stream(spec) for spec in due_specs))
    if any(results):
        rebuild = await _get_progress(client_id, STREAM_REBUILD_STATE)
        checkpoint = dict(rebuild.checkpoint_json or {}) if rebuild else {}
        checkpoint["dirty"] = True
        checkpoint["generation"] = time.time_ns()
        await _set_progress(client_id=client_id, stream_key=STREAM_REBUILD_STATE,
                            cursor_date=None, checkpoint_json=checkpoint)
    if not is_backfilling:
        _schedule_rebuild(cabinet_id, client_id, spreadsheet_id, wb_api_key)
    if is_backfilling:
        await _finish_client_if_complete(client_id, spreadsheet_id, wb_api_key)
        if not await _client_is_backfilling(client_id):
            # If the initial period crossed midnight, queue the newer period only
            # after ALL initial cursors have completed.
            start, end = _target_period()
            await prepare_client_background_streams(client_id=client_id, date_from=start, date_to=end)
        else:
            _schedule_rebuild(cabinet_id, client_id, spreadsheet_id, wb_api_key)


async def _load_backfilling_clients() -> list[int]:
    async with get_session() as session:
        result = await session.execute(
            select(
                UserSheet.id,
                ClientAccount.status,
                ClientSyncProgress.checkpoint_json,
            )
            .select_from(ClientAccount)
            .join(ClientSpreadsheet, ClientSpreadsheet.client_id == ClientAccount.id)
            .join(UserSheet, UserSheet.client_id == ClientAccount.id)
            .outerjoin(ClientSyncProgress, ClientSyncProgress.client_id == ClientAccount.id)
            .where(
                ClientAccount.is_active == True,
                ClientAccount.status.in_((ClientStatus.BACKFILLING, ClientStatus.ACTIVE)),
                UserSheet.is_active == True,
                ClientSpreadsheet.spreadsheet_id.is_not(None),
                (
                    (ClientAccount.status == ClientStatus.BACKFILLING)
                    | (ClientSyncProgress.stream_key.in_((*_required_streams(), STREAM_REBUILD_STATE)))
                ),
            )
        )
        clients: set[int] = set()
        for cabinet_id, status, checkpoint_json in result.all():
            if cabinet_id is None:
                continue
            if status == ClientStatus.BACKFILLING:
                clients.add(int(cabinet_id))
                continue
            if (checkpoint_json or {}).get("dirty") or (checkpoint_json or {}).get("possibly_incomplete") or (
                _checkpoint_status(checkpoint_json) not in {"", "done"}
                and "dirty" not in (checkpoint_json or {})
            ):
                clients.add(int(cabinet_id))
        return sorted(clients)


async def _client_is_backfilling(client_id: int) -> bool:
    async with get_session() as session:
        status = (
            await session.execute(
                select(ClientAccount.status).where(ClientAccount.id == client_id)
            )
        ).scalar_one_or_none()
    return status == ClientStatus.BACKFILLING


async def _is_in_nightly_cutoff(cabinet_id: int) -> bool:
    stop_seconds = _nightly_stop_before_next_seconds()
    if stop_seconds <= 0:
        return False
    async with get_session() as session:
        offset = (
            await session.execute(
                select(UserSheet.update_offset_minutes).where(UserSheet.id == cabinet_id)
            )
        ).scalar_one_or_none()
    seconds_left = _seconds_until_next_nightly(int(offset or 0))
    if seconds_left > stop_seconds:
        return False
    logger.info(
        f"backfill_tick: pausing cabinet_id={cabinet_id}; "
        f"next nightly update is in {seconds_left / 60:.1f} min"
    )
    return True


def _initial_cursor_for_stream(
    stream_key: str,
    date_from: date,
    date_to: date,
) -> date | None:
    if stream_key in {STREAM_ORDERS_RAW, STREAM_FUNNEL}:
        return date_to
    if stream_key in {
        STREAM_SALES_RAW,
        STREAM_FINANCE_DETAILED,
        STREAM_PAID_STORAGE,
    }:
        return date_from
    return None


def _orders_refresh_start(checkpoint: dict, date_to: date) -> date:
    # Upgrade legacy one-day caches once; then fetch changes with a two-day overlap.
    floor = date_to - timedelta(days=89)
    if checkpoint.get("orders_mode") == _ORDERS_SPP_MODE and checkpoint.get("target_date_to"):
        return max(floor, min(date_to, date.fromisoformat(checkpoint["target_date_to"])) - timedelta(days=1))
    return floor


async def prepare_client_background_streams(
    *,
    client_id: int,
    date_from: date,
    date_to: date,
    stream_keys: set[str] | None = None,
) -> None:
    """Queue nightly background WB streams for the requested DB period."""
    for spec in _stream_specs():
        if stream_keys is not None and spec.key not in stream_keys:
            continue
        stream_from = date_to - timedelta(days=13) if spec.key == STREAM_FUNNEL else date_from
        progress = await _get_progress(client_id, spec.key)
        checkpoint = dict(progress.checkpoint_json or {}) if progress else {}
        if settings.reduced_service_mode and spec.key == STREAM_ORDERS_RAW:
            stream_from = _orders_refresh_start(checkpoint, date_to)
        if spec.key == STREAM_FUNNEL and checkpoint.get("target_date_to"):
            # Keep every missing day even after an outage longer than the rolling window.
            stream_from = min(stream_from, date.fromisoformat(checkpoint["target_date_to"]) + timedelta(days=1))
        same_target = (
            (checkpoint.get("target_date_from") == stream_from.isoformat()
             or (spec.key == STREAM_FUNNEL
                 and bool(checkpoint.get("target_date_from"))
                 and checkpoint["target_date_from"] <= stream_from.isoformat()))
            and checkpoint.get("target_date_to") == date_to.isoformat()
        )
        if (settings.reduced_service_mode and spec.key == STREAM_ORDERS_RAW
                and checkpoint.get("orders_mode") == _ORDERS_SPP_MODE
                and checkpoint.get("target_date_to") == date_to.isoformat()):
            same_target = True
        if (settings.reduced_service_mode and spec.key == STREAM_ORDERS_RAW
                and checkpoint.get("orders_mode") != _ORDERS_SPP_MODE):
            same_target = False
        if same_target:
            continue
        if progress and not _progress_done(progress):
            checkpoint["pending_target_date_from"] = stream_from.isoformat()
            checkpoint["pending_target_date_to"] = date_to.isoformat()
            await _set_progress(client_id=client_id, stream_key=spec.key,
                cursor_date=progress.cursor_date, cursor_int=progress.cursor_int,
                cursor_text=progress.cursor_text, checkpoint_json=checkpoint)
            continue
        if checkpoint.get("request_scope"):
            await clear_pages(checkpoint["request_scope"])

        next_checkpoint = _default_checkpoint(spec.interval_seconds)
        next_checkpoint["request_scope"] = uuid4().hex
        next_checkpoint["pending_target_date_from"] = None
        next_checkpoint["pending_target_date_to"] = None
        next_checkpoint["next_allowed_at"] = float(checkpoint.get("next_allowed_at") or 0)
        next_checkpoint["target_date_from"] = stream_from.isoformat()
        next_checkpoint["target_date_to"] = date_to.isoformat()
        next_checkpoint["initial_history"] = False
        if spec.key == STREAM_ORDERS_RAW:
            next_checkpoint["direction"] = _ORDERS_BACKFILL_DIRECTION
        elif spec.key == STREAM_FUNNEL:
            next_checkpoint["direction"] = _FUNNEL_BACKFILL_DIRECTION
        await _set_progress(
            client_id=client_id,
            stream_key=spec.key,
            cursor_date=_initial_cursor_for_stream(spec.key, stream_from, date_to),
            cursor_int=0 if spec.key == STREAM_FEEDBACKS else None,
            checkpoint_json=next_checkpoint,
        )


async def _queue_initial_funnel_catchup(client_id: int, start: date, end: date) -> None:
    progress = await _get_progress(client_id, STREAM_FUNNEL)
    checkpoint = dict(progress.checkpoint_json or {}) if progress else {}
    if checkpoint.get("target_date_to") and checkpoint["target_date_to"] < end.isoformat():
        await prepare_client_background_streams(client_id=client_id, date_from=start,
                                               date_to=end, stream_keys={STREAM_FUNNEL})


async def _load_client_state(cabinet_id: int) -> tuple[int, str, str] | None:
    async with get_session() as session:
        client = (
            await session.execute(
                select(ClientAccount).join(UserSheet, UserSheet.client_id == ClientAccount.id).where(UserSheet.id == cabinet_id)
            )
        ).scalar_one_or_none()
        user_sheet = (
            await session.execute(
                select(UserSheet).where(UserSheet.id == cabinet_id)
            )
        ).scalar_one_or_none()
        if client is None or user_sheet is None or not user_sheet.is_active or not client.is_active or not user_sheet.spreadsheet_id or not user_sheet.wb_api_key_encrypted:
            return None
        return client.id, user_sheet.spreadsheet_id, decrypt_key(user_sheet.wb_api_key_encrypted)


async def _has_running_primary_sync_job(client_id: int) -> bool:
    threshold = _utc_now() - timedelta(hours=_RUNNING_SYNC_JOB_MAX_AGE_HOURS)
    async with get_session() as session:
        row = (
            await session.execute(
                select(ClientSyncJob.id).where(
                    ClientSyncJob.client_id == client_id,
                    ClientSyncJob.status == SyncJobStatus.RUNNING,
                    # The backfill coordinator *is* the initial backfill engine.
                    # Do not let its own long-running INITIAL_BACKFILL marker
                    # deadlock future ticks; only external primary updates should block.
                    ClientSyncJob.job_type == SyncJobType.NIGHTLY_UPDATE,
                    ClientSyncJob.started_at.is_not(None),
                    ClientSyncJob.started_at >= threshold,
                ).limit(1)
            )
        ).first()
    return row is not None


async def _get_progress(client_id: int, stream_key: str) -> ClientSyncProgress | None:
    async with get_session() as session:
        return (
            await session.execute(
                select(ClientSyncProgress).where(
                    ClientSyncProgress.client_id == client_id,
                    ClientSyncProgress.stream_key == stream_key,
                )
            )
        ).scalar_one_or_none()


async def _set_progress(
    *,
    client_id: int,
    stream_key: str,
    cursor_date: date | None,
    checkpoint_json: dict[str, Any],
    cursor_int: int | None = None,
    cursor_text: str | None = None,
) -> None:
    runtime = ClientRuntimeService()
    async with get_session() as session:
        previous = await session.scalar(select(ClientSyncProgress).where(
            ClientSyncProgress.client_id == client_id,
            ClientSyncProgress.stream_key == stream_key).with_for_update())
        old = dict(previous.checkpoint_json or {}) if previous else {}
        start, end = _target_period()
        metadata = {
            "initial_history": old.get("initial_history", False),
            "target_date_from": old.get("target_date_from", start.isoformat()),
            "target_date_to": old.get("target_date_to", end.isoformat()),
            "request_scope": old.get("request_scope", uuid4().hex),
            "pending_target_date_from": old.get("pending_target_date_from"),
            "pending_target_date_to": old.get("pending_target_date_to"),
        }
        checkpoint_json = {**metadata, **checkpoint_json}
        if (stream_key == STREAM_REBUILD_STATE and checkpoint_json.get("dirty") is False
                and old.get("generation") != checkpoint_json.get("generation")):
            checkpoint_json["dirty"] = True
            checkpoint_json["generation"] = old.get("generation")
        await runtime.upsert_progress(session, client_id=client_id, stream_key=stream_key,
            cursor_date=cursor_date, cursor_int=cursor_int, cursor_text=cursor_text,
            checkpoint_json=checkpoint_json)



def _progress_done(progress: ClientSyncProgress) -> bool:
    checkpoint = progress.checkpoint_json or {}
    return str(checkpoint.get("status") or "") == "done" and not checkpoint.get("possibly_incomplete")


async def _mark_done(client_id: int, stream_key: str, *, last_rows_written: int = 0) -> None:
    progress = await _get_progress(client_id, stream_key)
    checkpoint = dict(progress.checkpoint_json or {})
    checkpoint["status"] = "done"
    checkpoint["last_error"] = ""
    checkpoint["last_rows_written"] = last_rows_written
    checkpoint["next_allowed_at"] = 0.0
    await _set_progress(
        client_id=client_id,
        stream_key=stream_key,
        cursor_date=progress.cursor_date if progress else None,
        cursor_int=progress.cursor_int if progress else None,
        cursor_text=progress.cursor_text if progress else None,
        checkpoint_json=checkpoint,
    )


async def _mark_retry(
    client_id: int,
    stream_key: str,
    *,
    cursor_date: date | None,
    retry_after_seconds: float,
    interval_seconds: int,
    error_text: str,
    cursor_text: str | None = None,
    checkpoint_extra: dict[str, Any] | None = None,
) -> None:
    checkpoint = _default_checkpoint(interval_seconds)
    checkpoint["status"] = SyncJobStatus.RATE_LIMITED.value
    checkpoint["last_error"] = error_text[:1000]
    checkpoint["next_allowed_at"] = time.time() + max(retry_after_seconds, 1)
    if checkpoint_extra:
        checkpoint.update(checkpoint_extra)
    await _set_progress(
        client_id=client_id,
        stream_key=stream_key,
        cursor_date=cursor_date,
        cursor_text=cursor_text,
        checkpoint_json=checkpoint,
    )


async def _mark_success(
    client_id: int,
    stream_key: str,
    *,
    cursor_date: date | None,
    interval_seconds: int,
    rows_written: int,
    done: bool,
    cursor_text: str | None = None,
    stopped_reason: str | None = None,
    checkpoint_extra: dict[str, Any] | None = None,
) -> None:
    checkpoint = _default_checkpoint(interval_seconds)
    checkpoint["status"] = "done" if done else SyncJobStatus.QUEUED.value
    checkpoint["last_rows_written"] = rows_written
    checkpoint["last_error"] = str(stopped_reason or "")[:1000]
    checkpoint["next_allowed_at"] = 0.0 if done else time.time() + interval_seconds
    if checkpoint_extra:
        checkpoint.update(checkpoint_extra)
    await _set_progress(
        client_id=client_id,
        stream_key=stream_key,
        cursor_date=cursor_date,
        cursor_text=cursor_text,
        checkpoint_json=checkpoint,
    )


def _stream_specs() -> tuple[_StreamSpec, ...]:
    if settings.reduced_service_mode:
        return (
            # Full paginated orders history also supplies prices/SPP for both RNPs.
            _StreamSpec(STREAM_ORDERS_RAW, 3 * 60 * 60, _process_orders_raw),
            _StreamSpec(STREAM_FUNNEL, 30 * 60, _process_funnel),
            _StreamSpec(STREAM_ADS, 60 * 60, _process_ads),
            _StreamSpec(STREAM_WAREHOUSE, 15 * 60, _process_warehouse),
            _StreamSpec(STREAM_FINANCE_DETAILED, 12 * 60 * 60, _process_finance_detailed),
            *((_StreamSpec(STREAM_FEEDBACKS, 24 * 60, _process_feedbacks),)
              if settings.enable_feedbacks_sync else ()),
        )
    return (
        _StreamSpec(STREAM_ORDERS_RAW, 3 * 60 * 60, _process_orders_raw),
        _StreamSpec(STREAM_SALES_RAW, 2 * 60 * 60, _process_sales_raw),
        _StreamSpec(STREAM_FUNNEL, 30 * 60, _process_funnel),
        _StreamSpec(STREAM_ADS, 60 * 60, _process_ads),
        _StreamSpec(STREAM_WAREHOUSE, 15 * 60, _process_warehouse),
        _StreamSpec(STREAM_FINANCE_DETAILED, 12 * 60 * 60, _process_finance_detailed),
        _StreamSpec(STREAM_PAID_STORAGE, 60 * 60, _process_paid_storage),
        *((_StreamSpec(STREAM_FEEDBACKS, 24 * 60, _process_feedbacks),)
          if settings.enable_feedbacks_sync else ()),
    )


def _stream_spec_for(stream_key: str, api_key: str) -> _StreamSpec:
    spec = next(spec for spec in _stream_specs() if spec.key == stream_key)
    if not settings.wb_service_limits_enabled:
        return spec
    paths = {
        STREAM_ORDERS_RAW: "/api/v1/supplier/orders",
        STREAM_SALES_RAW: "/api/v1/supplier/sales",
        STREAM_FUNNEL: "/api/analytics/v3/sales-funnel/products",
        STREAM_ADS: "/adv/v3/fullstats",
        STREAM_WAREHOUSE: "/api/v1/warehouse_remains",
        STREAM_FINANCE_DETAILED: "/api/finance/v1/sales-reports/detailed",
        STREAM_PAID_STORAGE: "/api/v1/paid_storage",
        STREAM_FEEDBACKS: "/api/v1/feedbacks",
    }
    # The DB request budget still gates every page and respects old deadlines.
    return replace(spec, interval_seconds=math.ceil(interval(api_key, paths[stream_key])))


async def _process_orders_raw(
    client_id: int,
    stream_key: str,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> bool:
    spec = _stream_spec_for(stream_key, wb_api_key)
    progress = await _get_progress(client_id, stream_key)
    checkpoint = dict(
        progress.checkpoint_json or _default_checkpoint(spec.interval_seconds)
    ) if progress else _default_checkpoint(spec.interval_seconds)

    if settings.reduced_service_mode:
        cursor = (progress.cursor_text if progress and checkpoint.get("orders_mode") == _ORDERS_SPP_MODE else None)
        cursor = cursor or f"{date_from.isoformat()}T00:00:00"
        extra = {"orders_mode": _ORDERS_SPP_MODE}
        if checkpoint.get("spp_repair"):
            extra["spp_repair"] = True
        try:
            page = await sync_order_events_page_to_db(
                spreadsheet_id=spreadsheet_id, wb_api_key=wb_api_key,
                date_from=date_from, date_to=date_to, cursor=cursor,
                max_retry_wait_seconds=0, retain_all_changes=True,
            )
        except WBRetryLaterError as exc:
            await _mark_retry(client_id, stream_key, cursor_date=date_from,
                cursor_text=cursor, retry_after_seconds=exc.retry_after_seconds,
                interval_seconds=spec.interval_seconds, error_text=str(exc), checkpoint_extra=extra)
            return False
        done = page["response_rows"] == 0
        enriched = 0
        if done:
            enriched = await FunnelDbService().refresh_spp_from_orders(spreadsheet_id)
        await _mark_success(client_id, stream_key, cursor_date=date_from,
            cursor_text=page["next_cursor"] or cursor, interval_seconds=spec.interval_seconds,
            rows_written=page["rows_written"], done=done, checkpoint_extra=extra)
        return page["rows_written"] > 0 or enriched > 0

    # Migrate unfinished checkpoints created by the old oldest-first flow.
    if checkpoint.get("direction") != _ORDERS_BACKFILL_DIRECTION:
        current_day = date_to
        checkpoint = _default_checkpoint(spec.interval_seconds)
        checkpoint["direction"] = _ORDERS_BACKFILL_DIRECTION
        await _set_progress(
            client_id=client_id,
            stream_key=stream_key,
            cursor_date=current_day,
            cursor_text=None,
            checkpoint_json=checkpoint,
        )
        progress = await _get_progress(client_id, stream_key)
    else:
        current_day = progress.cursor_date if progress and progress.cursor_date else date_to

    if current_day < date_from:
        await _mark_done(client_id, stream_key)
        return False
    try:
        rows = await sync_order_events_day_to_db(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            day=current_day,
            max_retry_wait_seconds=0,
        )
    except WBRetryLaterError as exc:
        await _mark_retry(
            client_id,
            stream_key,
            cursor_date=current_day,
            retry_after_seconds=exc.retry_after_seconds,
            interval_seconds=spec.interval_seconds,
            error_text=str(exc),
            checkpoint_extra={"direction": _ORDERS_BACKFILL_DIRECTION},
        )
        return False

    next_day = current_day - timedelta(days=1)
    await _mark_success(
        client_id,
        stream_key,
        cursor_date=next_day,
        interval_seconds=spec.interval_seconds,
        rows_written=rows,
        done=next_day < date_from,
        checkpoint_extra={"direction": _ORDERS_BACKFILL_DIRECTION},
    )
    return rows > 0


async def _process_sales_raw(
    client_id: int,
    stream_key: str,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> bool:
    spec = _stream_spec_for(stream_key, wb_api_key)
    progress = await _get_progress(client_id, stream_key)
    current_day = progress.cursor_date if progress and progress.cursor_date else date_from
    if current_day > date_to:
        await _mark_done(client_id, stream_key)
        return False
    try:
        rows = await sync_sale_events_period_to_db(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            date_from=current_day,
            date_to=current_day,
            max_retry_wait_seconds=0,
        )
    except WBRetryLaterError as exc:
        await _mark_retry(
            client_id,
            stream_key,
            cursor_date=current_day,
            retry_after_seconds=exc.retry_after_seconds,
            interval_seconds=spec.interval_seconds,
            error_text=str(exc),
        )
        return False

    next_day = current_day + timedelta(days=1)
    await _mark_success(
        client_id,
        stream_key,
        cursor_date=next_day,
        interval_seconds=spec.interval_seconds,
        rows_written=rows,
        done=next_day > date_to,
    )
    return rows > 0


async def _process_funnel(
    client_id: int,
    stream_key: str,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> bool:
    spec = _stream_spec_for(stream_key, wb_api_key)
    progress = await _get_progress(client_id, stream_key)
    checkpoint = dict(
        progress.checkpoint_json or _default_checkpoint(spec.interval_seconds)
    ) if progress else _default_checkpoint(spec.interval_seconds)

    if checkpoint.get("direction") != _FUNNEL_BACKFILL_DIRECTION:
        current_day = date_to
        checkpoint = _default_checkpoint(spec.interval_seconds)
        checkpoint["direction"] = _FUNNEL_BACKFILL_DIRECTION
        await _set_progress(
            client_id=client_id,
            stream_key=stream_key,
            cursor_date=current_day,
            checkpoint_json=checkpoint,
        )
    else:
        current_day = progress.cursor_date if progress and progress.cursor_date else date_to

    if current_day < date_from:
        await _mark_done(client_id, stream_key)
        return False

    period_start = max(date_from, current_day - timedelta(days=1))
    period_end = current_day

    try:
        sync_result = await sync_funnel_period_to_db(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            date_from=period_start,
            date_to=period_end,
            max_retry_wait_seconds=0,
            allow_partial_on_rate_limit=True,
            fetch_spp=False,  # Orders stream persists SPP source; DB enrichment is automatic.
            return_result=True,
        )
    except WBRetryLaterError as exc:
        await _mark_retry(
            client_id,
            stream_key,
            cursor_date=current_day,
            retry_after_seconds=exc.retry_after_seconds,
            interval_seconds=spec.interval_seconds,
            error_text=str(exc),
            checkpoint_extra={"direction": _FUNNEL_BACKFILL_DIRECTION},
        )
        return False

    rows = int(sync_result.rows_written)
    next_day = (
        period_start - timedelta(days=1)
        if sync_result.completed
        else current_day
    )
    await _mark_success(
        client_id,
        stream_key,
        cursor_date=next_day,
        interval_seconds=spec.interval_seconds,
        rows_written=rows,
        done=bool(sync_result.completed and next_day < date_from),
        checkpoint_extra={"direction": _FUNNEL_BACKFILL_DIRECTION},
    )
    return rows > 0


async def _process_ads(
    client_id: int,
    stream_key: str,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> bool:
    spec = _stream_spec_for(stream_key, wb_api_key)
    progress = await _get_progress(client_id, stream_key)
    window_start = progress.cursor_date if progress and progress.cursor_date else date_from
    if window_start > date_to:
        await _mark_done(client_id, stream_key)
        return False
    window_end = min(window_start + timedelta(days=30), date_to)
    try:
        await sync_ad_campaigns_period_to_db(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            date_from=window_start,
            date_to=window_end,
            max_retry_wait_seconds=0,
        )
    except WBRetryLaterError as exc:
        await _mark_retry(
            client_id,
            stream_key,
            cursor_date=window_start,
            retry_after_seconds=exc.retry_after_seconds,
            interval_seconds=spec.interval_seconds,
            error_text=str(exc),
        )
        return bool(getattr(exc, "rows", []))

    next_day = window_end + timedelta(days=1)
    await _mark_success(client_id, stream_key, cursor_date=next_day,
                        interval_seconds=spec.interval_seconds, rows_written=0,
                        done=next_day > date_to)
    return True


async def _process_warehouse(
    client_id: int,
    stream_key: str,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> bool:
    spec = _stream_spec_for(stream_key, wb_api_key)
    progress = await _get_progress(client_id, stream_key)
    checkpoint = (
        dict(progress.checkpoint_json or _default_checkpoint(spec.interval_seconds))
        if progress
        else _default_checkpoint(spec.interval_seconds)
    )
    phase = str(checkpoint.get("phase") or "create")
    task_id = str(checkpoint.get("task_id") or "").strip()
    service = WarehouseRemainsService(wb_api_key, max_retry_wait_seconds=0)
    poll_gap = interval(wb_api_key, "/api/v1/warehouse_remains/tasks/{task_id}/status")

    try:
        if phase == "create" or not task_id:
            task_id = await service.create_task(
                locale="ru",
                group_by_nm=True,
                group_by_brand=True,
                group_by_subject=True,
                group_by_sa=True,
                group_by_barcode=True,
                group_by_size=True,
            )
            next_checkpoint = _default_checkpoint(spec.interval_seconds)
            next_checkpoint["phase"] = "status"
            next_checkpoint["task_id"] = task_id
            next_checkpoint["next_allowed_at"] = time.time() + 1
            await _set_progress(
                client_id=client_id,
                stream_key=stream_key,
                cursor_date=None,
                checkpoint_json=next_checkpoint,
            )
            return False

        if phase == "status":
            status = await service.get_task_status(task_id)
            if status in {"purged", "canceled"}:
                next_checkpoint = _default_checkpoint(spec.interval_seconds)
                next_checkpoint["phase"] = "create"
                await clear_pages(checkpoint["request_scope"])
                next_checkpoint["request_scope"] = uuid4().hex
                await _set_progress(client_id=client_id, stream_key=stream_key,
                                    cursor_date=None, checkpoint_json=next_checkpoint)
                return False
            next_checkpoint = _default_checkpoint(spec.interval_seconds)
            next_checkpoint["phase"] = "download" if status == "done" else "status"
            next_checkpoint["task_id"] = task_id
            next_checkpoint["next_allowed_at"] = time.time() + (1 if status == "done" else poll_gap)
            await _set_progress(
                client_id=client_id,
                stream_key=stream_key,
                cursor_date=None,
                checkpoint_json=next_checkpoint,
            )
            return False

        rows = await service.download_task(task_id)
        saved = await save_warehouse_snapshot_rows(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            report_date=date_to,
            rows=rows,
        )
    except WBRetryLaterError as exc:
        retry_checkpoint = _default_checkpoint(spec.interval_seconds)
        retry_checkpoint["status"] = SyncJobStatus.RATE_LIMITED.value
        retry_checkpoint["phase"] = phase
        retry_checkpoint["task_id"] = task_id
        retry_checkpoint["last_error"] = str(exc)[:1000]
        retry_checkpoint["next_allowed_at"] = time.time() + max(
            exc.retry_after_seconds,
            poll_gap if phase == "status" else spec.interval_seconds,
        )
        await _set_progress(
            client_id=client_id,
            stream_key=stream_key,
            cursor_date=None,
            checkpoint_json=retry_checkpoint,
        )
        return False

    done_checkpoint = _default_checkpoint(spec.interval_seconds)
    done_checkpoint["status"] = "done"
    done_checkpoint["phase"] = "done"
    done_checkpoint["task_id"] = task_id
    done_checkpoint["last_rows_written"] = saved
    done_checkpoint["next_allowed_at"] = 0.0
    await _set_progress(
        client_id=client_id,
        stream_key=stream_key,
        cursor_date=None,
        checkpoint_json=done_checkpoint,
    )
    return saved > 0


async def _process_finance_detailed(
    client_id: int,
    stream_key: str,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> bool:
    spec = _StreamSpec(stream_key, int(interval(wb_api_key, "/api/finance/v1/sales-reports/detailed")), _process_finance_detailed)
    progress = await _get_progress(client_id, stream_key)
    current_day = progress.cursor_date if progress and progress.cursor_date else date_from
    start_rrd_id = int(progress.cursor_text or progress.cursor_int or 0) if progress else 0
    checkpoint = dict(progress.checkpoint_json or {}) if progress else {}
    if checkpoint.get("possibly_incomplete"):
        # Old one-page snapshots discarded their cursor. Re-read the same
        # period using idempotent upserts, without clearing rows or quotas.
        start_rrd_id = 0
    if current_day > date_to and not checkpoint.get("possibly_incomplete"):
        await _mark_done(client_id, stream_key)
        return False

    if checkpoint.get("finance_date_from") and checkpoint.get("finance_date_to"):
        try:
            week_start = date.fromisoformat(str(checkpoint["finance_date_from"]))
            week_end = date.fromisoformat(str(checkpoint["finance_date_to"]))
        except (KeyError, TypeError, ValueError):
            raise ValueError("Invalid finance continuation period")
    else:
        if start_rrd_id > 0:
            raise ValueError("Finance cursor has no associated period")
        if checkpoint.get("initial_history"):
            week_start = current_day
            week_end = min(current_day + timedelta(days=30), date_to)
        else:
            week_start, week_end = _latest_completed_week_range(date_from, date_to)
    finance_checkpoint = {
        "finance_date_from": week_start.isoformat(),
        "finance_date_to": week_end.isoformat(),
        "single_page_snapshot": False,
        "possibly_incomplete": False,
    }
    try:
        sync_result = await sync_finance_detailed_period_to_db(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            date_from=week_start,
            date_to=week_end,
            period="weekly",
            max_retry_wait_seconds=0,
            start_rrd_id=start_rrd_id,
            replace_existing=False,
            return_result=True,
            single_page=True,
        )
    except FinanceRateLimitBlocked as exc:
        retry_after_seconds = max((exc.wait_until - _utc_now()).total_seconds(), spec.interval_seconds)
        await _mark_retry(
            client_id,
            stream_key,
            cursor_date=week_start,
            retry_after_seconds=retry_after_seconds,
            interval_seconds=spec.interval_seconds,
            error_text=str(exc),
            cursor_text=str(start_rrd_id) if start_rrd_id > 0 else None,
            checkpoint_extra=finance_checkpoint,
        )
        return False
    except WBRetryLaterError as exc:
        await _mark_retry(
            client_id,
            stream_key,
            cursor_date=week_start,
            retry_after_seconds=exc.retry_after_seconds,
            interval_seconds=spec.interval_seconds,
            error_text=str(exc),
            cursor_text=str(start_rrd_id) if start_rrd_id > 0 else None,
            checkpoint_extra=finance_checkpoint,
        )
        return False

    rows = sync_result.rows_written
    if not sync_result.completed:
        delay = spec.interval_seconds
        reason = str(sync_result.stopped_reason or "")
        if reason.startswith("retry-after:"):
            try:
                delay = max(1, int(float(reason.split(":", 1)[1].rstrip("s"))) + 1)
            except ValueError:
                pass
        await _mark_success(
            client_id,
            stream_key,
            cursor_date=week_start,
            cursor_text=str(sync_result.last_rrd_id),
            interval_seconds=delay,
            rows_written=rows,
            done=False,
            stopped_reason=sync_result.stopped_reason,
            checkpoint_extra=finance_checkpoint,
        )
        return rows > 0

    next_day = (week_end if checkpoint.get("initial_history") else date_to) + timedelta(days=1)
    # A cursor belongs to one exact window. The next window always starts at 0.
    finance_checkpoint.update(finance_date_from=None, finance_date_to=None)
    await _mark_success(
        client_id,
        stream_key,
        cursor_date=next_day,
        interval_seconds=spec.interval_seconds,
        rows_written=rows,
        done=next_day > date_to,
        cursor_text=None,
        checkpoint_extra=finance_checkpoint,
    )
    return rows > 0


async def _process_feedbacks(
    client_id: int,
    stream_key: str,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> bool:
    del date_from, date_to
    spec = _stream_spec_for(stream_key, wb_api_key)
    progress = await _get_progress(client_id, stream_key)
    offset = progress.cursor_int if progress and progress.cursor_int is not None else 0
    articles = await FunnelDbService().get_unique_articles(spreadsheet_id)
    total_nm_ids = len([article for article in articles if article.get("nmId")])
    if total_nm_ids <= 0:
        checkpoint = _default_checkpoint(spec.interval_seconds)
        checkpoint["status"] = SyncJobStatus.QUEUED.value
        checkpoint["next_allowed_at"] = time.time() + spec.interval_seconds
        checkpoint["last_error"] = ""
        await _set_progress(
            client_id=client_id,
            stream_key=stream_key,
            cursor_date=None,
            cursor_int=0,
            checkpoint_json=checkpoint,
        )
        return False

    is_basic = effective_token_tier(wb_api_key) == WB_TOKEN_BASIC
    checkpoint = dict(
        progress.checkpoint_json or _default_checkpoint(spec.interval_seconds)
    ) if progress else _default_checkpoint(spec.interval_seconds)
    is_answered = bool(checkpoint.get("is_answered", False))
    try:
        if is_basic:
            result = await sync_feedbacks_status_to_db(
                spreadsheet_id=spreadsheet_id,
                wb_api_key=wb_api_key,
                offset=offset,
                is_answered=is_answered,
                latest_per_nm=10,
                max_retry_wait_seconds=0,
            )
        else:
            result = await sync_feedbacks_chunk_to_db(
                spreadsheet_id=spreadsheet_id,
                wb_api_key=wb_api_key,
                offset=offset,
                limit=10,
                latest_per_nm=10,
                max_retry_wait_seconds=0,
            )
    except WBRetryLaterError as exc:
        checkpoint["status"] = SyncJobStatus.RATE_LIMITED.value
        checkpoint["last_error"] = str(exc)[:1000]
        checkpoint["next_allowed_at"] = time.time() + max(exc.retry_after_seconds, 1)
        await _set_progress(
            client_id=client_id,
            stream_key=stream_key,
            cursor_date=None,
            cursor_int=offset,
            checkpoint_json=checkpoint,
        )
        return False

    processed_nm_ids = int(result.get("processed_nm_ids") or 0)
    rows_written = int(result.get("rows") or 0)
    if is_basic and not is_answered:
        next_offset = offset
        next_is_answered = True
    else:
        next_offset = offset + processed_nm_ids
        next_is_answered = False
    done = next_offset >= int(result.get("total_nm_ids") or total_nm_ids)
    checkpoint = _default_checkpoint(spec.interval_seconds)
    checkpoint["status"] = "done" if done else SyncJobStatus.QUEUED.value
    checkpoint["last_rows_written"] = rows_written
    checkpoint["is_answered"] = next_is_answered
    safe_interval = 12 * 60 + 5 if is_basic else spec.interval_seconds
    checkpoint["next_allowed_at"] = 0.0 if done else time.time() + safe_interval
    await _set_progress(
        client_id=client_id,
        stream_key=stream_key,
        cursor_date=None,
        cursor_int=0 if done else next_offset,
        checkpoint_json=checkpoint,
    )
    return rows_written > 0


async def _process_paid_storage(
    client_id: int,
    stream_key: str,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> bool:
    spec = _stream_spec_for(stream_key, wb_api_key)
    progress = await _get_progress(client_id, stream_key)
    current_day = progress.cursor_date if progress and progress.cursor_date else date_from
    if current_day > date_to:
        await _mark_done(client_id, stream_key)
        return False

    checkpoint = dict(progress.checkpoint_json or _default_checkpoint(spec.interval_seconds)) if progress else _default_checkpoint(spec.interval_seconds)
    phase = str(checkpoint.get("phase") or "create")
    chunk_end_text = str(checkpoint.get("chunk_end") or "").strip()
    chunk_end = date.fromisoformat(chunk_end_text) if chunk_end_text else min(current_day + timedelta(days=7), date_to)
    task_id = str(checkpoint.get("task_id") or "").strip()
    service = PaidStorageService(wb_api_key, max_retry_wait_seconds=0)
    poll_gap = interval(wb_api_key, "/api/v1/paid_storage/tasks/{task_id}/status")

    try:
        if phase == "create":
            chunk_end = min(current_day + timedelta(days=7), date_to)
            task_id = await service.create_task(date_from=current_day, date_to=chunk_end)
            next_checkpoint = _default_checkpoint(spec.interval_seconds)
            next_checkpoint["phase"] = "status"
            next_checkpoint["task_id"] = task_id
            next_checkpoint["chunk_end"] = chunk_end.isoformat()
            next_checkpoint["next_allowed_at"] = time.time() + poll_gap
            await _set_progress(
                client_id=client_id,
                stream_key=stream_key,
                cursor_date=current_day,
                checkpoint_json=next_checkpoint,
            )
            return False

        if phase == "status":
            status = await service.get_task_status(task_id)
            next_checkpoint = _default_checkpoint(spec.interval_seconds)
            next_checkpoint["task_id"] = task_id
            next_checkpoint["chunk_end"] = chunk_end.isoformat()
            if status == "done":
                next_checkpoint["phase"] = "download"
            else:
                next_checkpoint["phase"] = "status"
            next_checkpoint["next_allowed_at"] = time.time() + poll_gap
            await _set_progress(
                client_id=client_id,
                stream_key=stream_key,
                cursor_date=current_day,
                checkpoint_json=next_checkpoint,
            )
            return False

        rows = await service.download_task(task_id)
        telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
        saved = await PaidStorageDbService().replace_period(
            spreadsheet_id=spreadsheet_id,
            date_from=current_day,
            date_to=chunk_end,
            rows=rows,
            telegram_id=telegram_id,
        )
    except WBRetryLaterError as exc:
        retry_checkpoint = _default_checkpoint(spec.interval_seconds)
        retry_checkpoint["status"] = SyncJobStatus.RATE_LIMITED.value
        retry_checkpoint["phase"] = phase
        retry_checkpoint["task_id"] = task_id
        retry_checkpoint["chunk_end"] = chunk_end.isoformat()
        retry_checkpoint["last_error"] = str(exc)[:1000]
        retry_checkpoint["next_allowed_at"] = time.time() + max(exc.retry_after_seconds, poll_gap)
        await _set_progress(
            client_id=client_id,
            stream_key=stream_key,
            cursor_date=current_day,
            checkpoint_json=retry_checkpoint,
        )
        return False

    next_day = chunk_end + timedelta(days=1)
    next_checkpoint = _default_checkpoint(spec.interval_seconds)
    next_checkpoint["status"] = "done" if next_day > date_to else SyncJobStatus.QUEUED.value
    next_checkpoint["phase"] = "create"
    next_checkpoint["task_id"] = ""
    next_checkpoint["chunk_end"] = ""
    next_checkpoint["last_rows_written"] = saved
    next_checkpoint["next_allowed_at"] = 0.0 if next_day > date_to else time.time() + spec.interval_seconds
    await _set_progress(
        client_id=client_id,
        stream_key=stream_key,
        cursor_date=next_day,
        checkpoint_json=next_checkpoint,
    )
    return saved > 0


def _schedule_rebuild(cabinet_id, client_id, spreadsheet_id, wb_api_key):
    from services.client_tasks import track_client_task, is_client_paused
    current = _CLIENT_REBUILD_RUNNERS.get(client_id)
    if is_client_paused(cabinet_id) or (current and not current.done()):
        return

    async def run():
        async with track_client_task(cabinet_id):
            initial = await _client_is_backfilling(client_id)
            try:
                with nightly_window.scope(enabled=not initial):
                    await _maybe_rebuild_after_backfill(client_id=client_id,
                        spreadsheet_id=spreadsheet_id, wb_api_key=wb_api_key)
            except nightly_window.NightlyWindowClosed:
                return

    task = asyncio.create_task(run())
    _CLIENT_REBUILD_RUNNERS[client_id] = task
    task.add_done_callback(_log_runner_result)


async def _maybe_rebuild_after_backfill(*, client_id, spreadsheet_id, wb_api_key, force=False):
    async with _CLIENT_SHEET_LOCKS.setdefault(client_id, asyncio.Lock()):
        return await _rebuild_after_backfill_locked(client_id=client_id,
            spreadsheet_id=spreadsheet_id, wb_api_key=wb_api_key, force=force)


async def _rebuild_after_backfill_locked(
    *,
    client_id: int,
    spreadsheet_id: str,
    wb_api_key: str,
    force: bool = False,
) -> bool:
    interval_seconds = 60 * 60
    progress = await _get_progress(client_id, STREAM_REBUILD_STATE)
    checkpoint = dict(progress.checkpoint_json or _default_checkpoint(interval_seconds)) if progress else _default_checkpoint(interval_seconds)
    initial_period = await _initial_period(client_id)
    if initial_period and not force:
        return False  # Do not spend Sheets quota rendering an unpublished partial workbook.
    if checkpoint.get("last_error") and not _is_due(checkpoint):
        return False
    if not force and (not checkpoint.get("dirty") or not _is_due(checkpoint)):
        return False

    builder = MasterSheetBuilder()
    try:
        nightly_window.check()
        kwargs = {}
        if initial_period:
            kwargs.update(date_from_override=initial_period[0], date_to_override=initial_period[1],
                          complete_initial=True)
        await builder.build(wb_api_key=wb_api_key, spreadsheet_id=spreadsheet_id, **kwargs)
        nightly_window.check()
    except Exception as exc:
        checkpoint["dirty"] = True
        checkpoint["next_allowed_at"] = time.time() + 60
        checkpoint["last_error"] = str(exc)[:1000]
        await _set_progress(client_id=client_id, stream_key=STREAM_REBUILD_STATE,
                            cursor_date=None, checkpoint_json=checkpoint)
        logger.error("Workbook rebuild deferred for client {}: {}", client_id, exc)
        return False
    await _mark_client_backfilling_visible(client_id)

    next_checkpoint = _default_checkpoint(interval_seconds)
    next_checkpoint["status"] = SyncJobStatus.QUEUED.value
    next_checkpoint["last_error"] = ""
    latest = await _get_progress(client_id, STREAM_REBUILD_STATE)
    latest_state = dict(latest.checkpoint_json or {}) if latest else {}
    next_checkpoint["dirty"] = latest_state.get("generation") != checkpoint.get("generation")
    next_checkpoint["generation"] = latest_state.get("generation")
    next_checkpoint["next_allowed_at"] = time.time() + interval_seconds
    await _set_progress(
        client_id=client_id,
        stream_key=STREAM_REBUILD_STATE,
        cursor_date=None,
        checkpoint_json=next_checkpoint,
    )
    persisted = await _get_progress(client_id, STREAM_REBUILD_STATE)
    return not (persisted.checkpoint_json or {}).get("dirty", True)


async def _mark_client_backfilling_visible(client_id: int) -> None:
    async with get_session() as session:
        client = await session.get(ClientAccount, client_id)
        if client is not None and client.status == ClientStatus.NEW:
            client.status = ClientStatus.BACKFILLING

        client_sheet = (
            await session.execute(
                select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client_id)
            )
        ).scalar_one_or_none()
        if client_sheet is not None and client_sheet.status == "provisioning":
            client_sheet.status = "backfilling"

        initial_job = (
            await session.execute(
                select(ClientSyncJob)
                .where(
                    ClientSyncJob.client_id == client_id,
                    ClientSyncJob.job_type == SyncJobType.INITIAL_BACKFILL,
                    ClientSyncJob.status == SyncJobStatus.QUEUED,
                )
                .order_by(ClientSyncJob.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if initial_job is not None:
            initial_job.status = SyncJobStatus.RUNNING
            initial_job.started_at = initial_job.started_at or _utc_now()
            initial_job.error_message = None


async def _finish_client_if_complete(client_id: int, spreadsheet_id: str, wb_api_key: str) -> None:
    async with get_session() as session:
        client = await session.get(ClientAccount, client_id)
        if client is None or client.status != ClientStatus.BACKFILLING or not client.is_active:
            return
        initial_job = await latest_initial_job(session, client_id)
        progress_rows = (
            await session.execute(
                select(ClientSyncProgress).where(
                    ClientSyncProgress.client_id == client_id,
                    ClientSyncProgress.stream_key.in_(_required_streams()),
                )
            )
        ).scalars().all()
        done_keys = {
            row.stream_key
            for row in progress_rows
            if _progress_done(row)
            and (not initial_job or initial_job.status == SyncJobStatus.COMPLETED or not initial_job.target_date_from or (
                (row.checkpoint_json or {}).get("target_date_from") == initial_job.target_date_from.isoformat()
                and (row.checkpoint_json or {}).get("target_date_to") == initial_job.target_date_to.isoformat()
            ))
        }
        if set(_required_streams()) - done_keys:
            return

        rebuilt = await _maybe_rebuild_after_backfill(
            client_id=client_id,
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            force=True,
        )
        if not rebuilt:
            return

        client = await session.get(ClientAccount, client_id)
        if client is not None:
            client.status = ClientStatus.ACTIVE
        client_sheet = (
            await session.execute(
                select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client_id)
            )
        ).scalar_one_or_none()
        if client_sheet is not None:
            client_sheet.status = "ready"

        if initial_job is not None and initial_job.status != SyncJobStatus.COMPLETED:
            initial_job.status = SyncJobStatus.COMPLETED
            initial_job.started_at = initial_job.started_at or _utc_now()
            initial_job.finished_at = _utc_now()
            initial_job.error_message = None

        cabinet = await session.scalar(select(UserSheet).where(UserSheet.client_id == client_id))
        if cabinet and cabinet.spreadsheet_id == spreadsheet_id and cabinet.is_active:
            ready_at = _utc_now()
            cabinet.link_available_at = ready_at
            # Readiness and the durable outbox are committed together. Retries
            # cannot create a second notification for the same cabinet.
            await session.execute(insert(CabinetNotification).values(
                cabinet_id=cabinet.id, user_id=cabinet.telegram_id,
                cabinet_name=cabinet.cabinet_name,
                sheet_url=cabinet.spreadsheet_url, due_at=ready_at,
            ).on_conflict_do_update(
                index_elements=["cabinet_id"],
                set_={"due_at": ready_at, "sheet_url": cabinet.spreadsheet_url},
                where=CabinetNotification.sent_at.is_(None),
            ))

        logger.success(f"backfill_tick: client_id={client_id} completed all streams for {spreadsheet_id}")


async def _mark_key_update_required(client_id: int, cabinet_id: int, error: str) -> None:
    async with get_session() as session:
        client = await session.get(ClientAccount, client_id)
        if client is not None:
            client.status = ClientStatus.FAILED
        client_sheet = (
            await session.execute(
                select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client_id)
            )
        ).scalar_one_or_none()
        if client_sheet is not None:
            client_sheet.status = "key_update_required"

        initial_job = (
            await session.execute(
                select(ClientSyncJob)
                .where(
                    ClientSyncJob.client_id == client_id,
                    ClientSyncJob.job_type == SyncJobType.INITIAL_BACKFILL,
                    ClientSyncJob.status.in_((SyncJobStatus.QUEUED, SyncJobStatus.RUNNING)),
                )
                .order_by(ClientSyncJob.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if initial_job is not None:
            initial_job.status = SyncJobStatus.FAILED
            initial_job.started_at = initial_job.started_at or _utc_now()
            initial_job.finished_at = _utc_now()
            initial_job.error_message = error[:4000]

    await send_cabinet_message(
        cabinet_id=cabinet_id,
        text=(
            "🔑 <b>Проблема с API-ключом Wildberries</b>\n\n"
            "Во время догрузки данных ключ перестал проходить проверку.\n"
            "Пожалуйста, отправьте боту новый API-ключ Wildberries.\n\n"
            "Текущая таблица не удалена, но автоматическая догрузка временно остановлена."
        ),
    )
