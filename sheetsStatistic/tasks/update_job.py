"""
Per-user DB-first update job.

The job keeps legacy tables (`user_sheets`, `update_log`) working while also
mirroring runtime state into the new `client_*` and `worker_*` tables.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import date, timedelta
from typing import Any, Optional

from loguru import logger
from sqlalchemy import select

from config import settings
from services import nightly_window
from database.models import (
    ClientStatus,
    ClientSpreadsheet,
    ClientSyncJob,
    ClientSyncProgress,
    FunnelDaily,
    SecretType,
    SupplierOrderRaw,
    SupplierSaleRaw,
    SyncJobStatus,
    SyncJobType,
    UpdateLog,
    UpdateStatus,
    UserSheet,
    WarehouseSnapshot,
)
from database.session import get_session
from services.backfill_coordinator import (
    prepare_client_background_streams,
)
from services.client_tasks import track_client_task, is_client_paused
from services.runtime_state import ClientRuntimeService
from services.sheets.master_builder import MasterSheetBuilder
from services.sheets.google_api_queue import (
    diff_google_api_usage,
    get_spreadsheet_google_api_usage_snapshot,
)
from services.sheets.writer import SheetWriter
from services.storage.ad_campaigns_sync import sync_ad_campaigns_period_to_db
from services.storage.funnel_db import FunnelDbService
from services.storage.funnel_sync import sync_funnel_period_to_db
from services.storage.order_events_sync import sync_order_events_period_to_db
from services.storage.sale_events_sync import sync_sale_events_period_to_db
from services.storage.warehouses_sync import sync_warehouse_snapshot_to_db
from services.cabinet_notifier import send_cabinet_message
from services.wildberries.client import WBRetryLaterError
from services.wildberries.orders import OrdersService
from services.wildberries.sales import SalesService
from services.wildberries.schemas import FunnelRow
from utils.date_utils import fmt_date, msk_yesterday, utc_now
from utils.encryption import decrypt_key


_INITIAL_VISIBLE_FUNNEL_DAYS = 7
_RUNNING_SYNC_JOB_MAX_AGE_HOURS = 12


def _nightly_target_date() -> date:
    return msk_yesterday()


def _nightly_background_period(target_date: date) -> tuple[date, date]:
    return target_date - timedelta(days=29), target_date


async def run_nightly_data_collection_for_user(cabinet_id: int) -> None:
    try:
        with nightly_window.scope():
            await run_data_collection_for_user(cabinet_id)
    except nightly_window.NightlyWindowClosed:
        logger.info("Nightly collection outside window: cabinet {}", cabinet_id)


async def run_nightly_update_for_user(cabinet_id: int) -> None:
    try:
        with nightly_window.scope():
            await run_update_for_user(cabinet_id)
    except nightly_window.NightlyWindowClosed:
        logger.info("Nightly rebuild outside window: cabinet {}", cabinet_id)


async def run_data_collection_for_user(cabinet_id: int) -> None:
    """Start/continue the WB data collection phase for one active client."""
    if is_client_paused(cabinet_id):
        return
    from services.backfill_coordinator import _CLIENT_TICK_LOCKS
    async with track_client_task(cabinet_id):
        async with _CLIENT_TICK_LOCKS.setdefault(cabinet_id, asyncio.Lock()):
            nightly_window.check()
            await _run_data_collection_for_user(cabinet_id)


async def _run_data_collection_for_user(cabinet_id: int) -> None:
    logger.info(f"=== Starting nightly data collection for cabinet_id={cabinet_id} ===")
    runtime = ClientRuntimeService()

    async with get_session() as session:
        user_sheet = (
            await session.execute(
                select(UserSheet).where(UserSheet.id == cabinet_id)
            )
        ).scalar_one_or_none()

        if (
            user_sheet is None
            or not user_sheet.is_active
            or not user_sheet.spreadsheet_id
            or not user_sheet.wb_api_key_encrypted
        ):
            logger.info(
                f"Nightly data collection skipped for cabinet_id={cabinet_id}: no active sheet/key"
            )
            return

        client = await runtime.ensure_cabinet_client(
            session,
            cabinet_id=cabinet_id,
            is_active=True,
        )
        if client.status == ClientStatus.BACKFILLING:
            logger.info("Nightly collection deferred: initial load owns cabinet {}", cabinet_id)
            return
        await runtime.upsert_client_secret(
            session,
            client_id=client.id,
            secret_type=SecretType.WB_API_KEY,
            encrypted_value=user_sheet.wb_api_key_encrypted or "",
        )
        await runtime.upsert_client_spreadsheet(
            session,
            client_id=client.id,
            spreadsheet_id=user_sheet.spreadsheet_id,
            spreadsheet_url=user_sheet.spreadsheet_url,
            starter_spreadsheet_id=settings.client_starter_spreadsheet_id,
            status="collecting",
            apps_script_configured=None,
        )
        client_id = client.id

    target_date = _nightly_target_date()
    date_from, date_to = _nightly_background_period(target_date)
    await prepare_client_background_streams(
        client_id=client_id,
        date_from=date_from,
        date_to=date_to,
    )
    # The minute dispatcher continues queued streams after this lock is released.
    logger.info(f"=== Nightly data collection queued for cabinet_id={cabinet_id} ===")


async def run_data_collection_for_test_client() -> None:
    if not settings.enable_test_client_nightly_update:
        logger.info("Test client data collection skipped: ENABLE_TEST_CLIENT_NIGHTLY_UPDATE is false")
        return
    logger.info("Test client data collection is not client-runtime backed; skipping background streams")


async def run_update_for_user(cabinet_id: int) -> None:
    """Entry point for one user update. Never lets scheduler crash."""
    if is_client_paused(cabinet_id):
        return
    from services.backfill_coordinator import _CLIENT_SHEET_LOCKS
    async with track_client_task(cabinet_id):
        async with get_session() as session:
            client = await ClientRuntimeService().get_client_by_cabinet(session, cabinet_id)
            if client is None or client.status == ClientStatus.BACKFILLING:
                logger.info("Nightly rebuild deferred: cabinet {} is still backfilling", cabinet_id)
                return
            client_id = client.id
        async with _CLIENT_SHEET_LOCKS.setdefault(client_id, asyncio.Lock()):
            nightly_window.check()
            await _run_update_for_user(cabinet_id)


async def _run_update_for_user(cabinet_id: int) -> None:
    logger.info(f"=== Starting update for cabinet_id={cabinet_id} ===")

    log_id: Optional[int] = None

    try:
        async with get_session() as session:
            user_sheet = (
                await session.execute(
                    select(UserSheet).where(UserSheet.id == cabinet_id)
                )
            ).scalar_one_or_none()

            if user_sheet is None:
                logger.warning(f"UserSheet not found for cabinet_id={cabinet_id}")
                return

            if not user_sheet.is_active:
                logger.info(f"User {cabinet_id} is inactive - skipping update")
                return

            if not user_sheet.spreadsheet_id:
                logger.warning(f"User {cabinet_id} has no spreadsheet_id - skipping")
                return

            if not user_sheet.wb_api_key_encrypted:
                logger.warning(f"User {cabinet_id} has no WB API key - skipping")
                return

            log = UpdateLog(
                user_sheet_id=user_sheet.id,
                status=UpdateStatus.RUNNING,
                started_at=utc_now(),
            )
            session.add(log)
            await session.flush()
            log_id = log.id

        await _do_update(cabinet_id, log_id)

    except nightly_window.NightlyWindowClosed:
        if log_id:
            await _mark_log_skipped(log_id)
        logger.info("Nightly rebuild paused: cabinet {}", cabinet_id)
    except Exception as exc:
        logger.exception(f"Unexpected error in update job for cabinet_id={cabinet_id}: {exc}")
        if log_id:
            await _mark_log_failed(log_id, str(exc))
        await send_cabinet_message(
            cabinet_id=cabinet_id,
            text=(
                "⚠️ <b>Ошибка обновления данных</b>\n\n"
                "Произошла ошибка при обновлении вашей таблицы.\n"
                "Мы уже знаем об этом. Следующее обновление будет завтра.\n\n"
                "Если ошибка повторяется — напишите в /support."
            ),
        )


async def run_update_for_test_client() -> None:
    """Nightly refresh for the service test spreadsheet configured in .env."""
    if not settings.enable_test_client_nightly_update:
        logger.info("Test client nightly update skipped: ENABLE_TEST_CLIENT_NIGHTLY_UPDATE is false")
        return

    spreadsheet_id = (settings.wb_test_spreadsheet_id or "").strip()
    wb_api_key = (settings.wb_test_api_key or "").strip()
    if not spreadsheet_id or not wb_api_key:
        logger.info("Test client nightly update skipped: wb_test_spreadsheet_id or wb_test_api_key is empty")
        return

    target_date = _nightly_target_date()
    logger.info(
        f"=== Starting test client nightly update for spreadsheet_id={spreadsheet_id} "
        f"target_date={fmt_date(target_date)} ==="
    )
    google_api_before = get_spreadsheet_google_api_usage_snapshot(spreadsheet_id)

    try:
        builder = MasterSheetBuilder()
        await builder.daily_update(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            target_date=target_date,
            skip_external_sync=True,
        )
    except Exception as exc:
        logger.exception(f"Test client nightly update failed: {exc}")
        raise

    google_api_after = get_spreadsheet_google_api_usage_snapshot(spreadsheet_id)
    google_api_usage = diff_google_api_usage(google_api_before, google_api_after)
    logger.info(
        "Test client nightly Google Sheets usage: "
        f"read={google_api_usage['read']}, "
        f"write={google_api_usage['write']}, "
        f"total={google_api_usage['total']}"
    )

    logger.info(
        f"=== Test client nightly update complete for spreadsheet_id={spreadsheet_id} "
        f"target_date={fmt_date(target_date)} ==="
    )


async def _resolve_pending_target_dates(
    *,
    client_id: int,
    fallback_target_date: date,
) -> list[date]:
    async with get_session() as session:
        progress = (
            await session.execute(
                select(ClientSyncProgress).where(
                    ClientSyncProgress.client_id == client_id,
                    ClientSyncProgress.stream_key == "last_successful_update",
                )
            )
        ).scalar_one_or_none()

    last_successful_date = progress.cursor_date if progress else None
    if last_successful_date is None:
        return [fallback_target_date]

    if last_successful_date >= fallback_target_date:
        return [fallback_target_date]

    pending: list[date] = []
    current = last_successful_date + timedelta(days=1)
    while current <= fallback_target_date:
        pending.append(current)
        current += timedelta(days=1)
    return pending or [fallback_target_date]


async def _do_update(cabinet_id: int, log_id: int) -> None:
    """Core update logic that updates both legacy and new runtime tables."""
    runtime = ClientRuntimeService()

    async with get_session() as session:
        user_sheet = (
            await session.execute(
                select(UserSheet).where(UserSheet.id == cabinet_id)
            )
        ).scalar_one()
        client = await runtime.ensure_cabinet_client(
            session,
            cabinet_id=cabinet_id,
            is_active=bool(user_sheet.is_active),
        )
        await runtime.upsert_client_secret(
            session,
            client_id=client.id,
            secret_type=SecretType.WB_API_KEY,
            encrypted_value=user_sheet.wb_api_key_encrypted or "",
        )
        existing_client_sheet = (
            await session.execute(
                select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client.id)
            )
        ).scalar_one_or_none()
        if existing_client_sheet and existing_client_sheet.status == "key_update_required":
            logger.info(
                f"Skipping update for cabinet_id={cabinet_id}: waiting for a fresh WB API key"
            )
            await _mark_log_skipped(log_id)
            return
        existing_client = await runtime.get_client_by_cabinet(session, cabinet_id)
        if existing_client and await _has_running_primary_sync_job(existing_client.id):
            logger.info(
                f"Skipping update for cabinet_id={cabinet_id}: another primary sync job is already running"
            )
            await _mark_log_skipped(log_id)
            return
        runtime_status = "running"
        if existing_client_sheet and existing_client_sheet.status in {"provisioning", "backfilling"}:
            runtime_status = existing_client_sheet.status
        await runtime.upsert_client_spreadsheet(
            session,
            client_id=client.id,
            spreadsheet_id=user_sheet.spreadsheet_id,
            spreadsheet_url=user_sheet.spreadsheet_url,
            starter_spreadsheet_id=settings.client_starter_spreadsheet_id,
            status=runtime_status,
            apps_script_configured=bool(
                existing_client_sheet and existing_client_sheet.apps_script_configured
            ),
        )

    spreadsheet_id = user_sheet.spreadsheet_id
    encrypted_key = user_sheet.wb_api_key_encrypted

    try:
        wb_api_key = decrypt_key(encrypted_key)
    except ValueError as exc:
        await _mark_log_failed(log_id, f"Decryption failed: {exc}")
        raise

    builder = MasterSheetBuilder()
    writer = SheetWriter(spreadsheet_id)
    is_first_fill = await _needs_initial_fill(client.id, spreadsheet_id)
    is_background_backfill = False
    async with get_session() as session:
        existing_client = await runtime.get_client_by_cabinet(session, cabinet_id)
        is_background_backfill = bool(
            existing_client
            and existing_client.status == ClientStatus.BACKFILLING
            and not is_first_fill
        )
        if is_background_backfill:
            logger.info(
                f"Running nightly update for cabinet_id={cabinet_id} "
                "while historical backfill continues"
            )
    fallback_target_date = _nightly_target_date()
    job_type = SyncJobType.INITIAL_BACKFILL if is_first_fill else SyncJobType.NIGHTLY_UPDATE

    async with get_session() as session:
        client = await runtime.ensure_cabinet_client(
            session,
            cabinet_id=cabinet_id,
            is_active=True,
        )
        pending_target_dates = (
            [fallback_target_date]
            if is_first_fill
            else await _resolve_pending_target_dates(
                client_id=client.id,
                fallback_target_date=fallback_target_date,
            )
        )
        target_date = pending_target_dates[-1]
        client.status = (
            ClientStatus.BACKFILLING
            if is_first_fill or is_background_backfill
            else ClientStatus.ACTIVE
        )
        sync_job = await runtime.create_sync_job(
            session,
            client_id=client.id,
            worker_id=client.worker_id,
            job_type=job_type,
            status=SyncJobStatus.RUNNING,
            target_date_from=pending_target_dates[0],
            target_date_to=target_date,
        )
        sync_job_id = sync_job.id

    try:
        google_api_before = get_spreadsheet_google_api_usage_snapshot(spreadsheet_id)
        if is_first_fill:
            logger.info(f"Running progressive initial fill for cabinet_id={cabinet_id}")
            target_date = await _run_initial_fill_progressive(
                cabinet_id=cabinet_id,
                spreadsheet_id=spreadsheet_id,
                wb_api_key=wb_api_key,
                builder=builder,
            )
        else:
            if len(pending_target_dates) > 1:
                logger.info(
                    "Catch-up nightly update for cabinet_id={} over {} days: {} -> {}",
                    cabinet_id,
                    len(pending_target_dates),
                    fmt_date(pending_target_dates[0]),
                    fmt_date(pending_target_dates[-1]),
                )
            for target_date in pending_target_dates:
                if not settings.reduced_service_mode:
                    await _ensure_target_funnel_data(
                        spreadsheet_id=spreadsheet_id,
                        wb_api_key=wb_api_key,
                        target_date=target_date,
                    )
                try:
                    await builder.daily_update(
                        spreadsheet_id=spreadsheet_id,
                        wb_api_key=wb_api_key,
                        target_date=target_date,
                        skip_external_sync=True,
                    )
                finally:
                    # Builders may wrap API exceptions; keep deadline pauses distinct.
                    nightly_window.check()
        nightly_window.check()
        google_api_after = get_spreadsheet_google_api_usage_snapshot(spreadsheet_id)
    except nightly_window.NightlyWindowClosed:
        async with get_session() as session:
            job = await session.get(ClientSyncJob, sync_job_id)
            if job:
                job.status = SyncJobStatus.PARTIAL
                job.finished_at = utc_now()
                job.error_message = "Night window ended; rebuild will resume next night"
        from services.backfill_coordinator import _get_progress, _set_progress, STREAM_REBUILD_STATE
        progress = await _get_progress(client.id, STREAM_REBUILD_STATE)
        checkpoint = dict(progress.checkpoint_json or {}) if progress else {}
        checkpoint["dirty"] = True
        await _set_progress(client_id=client.id, stream_key=STREAM_REBUILD_STATE,
                            cursor_date=None, checkpoint_json=checkpoint)
        raise
    except PermissionError as exc:
        await _mark_log_failed(log_id, str(exc))
        await _mark_key_update_required(runtime, cabinet_id, sync_job_id, str(exc), is_first_fill)
        await send_cabinet_message(
            cabinet_id=cabinet_id,
            text=(
                "🔑 <b>Проблема с API-ключом Wildberries</b>\n\n"
                "Ваш ключ не прошёл проверку. Возможные причины:\n"
                "• Ключ истёк или был отозван\n"
                "• У ключа недостаточно прав\n\n"
                "Пожалуйста, обновите ключ: отправьте боту новый API-ключ Wildberries.\n\n"
                "Текущая таблица не удалена, но автоматические обновления временно остановлены."
            ),
        )
        raise
    except Exception as exc:
        await _mark_log_failed(log_id, f"Daily update failed: {exc}")
        await _mark_sync_failed(runtime, cabinet_id, sync_job_id, str(exc), is_first_fill)
        raise

    summary = await _compute_summary_from_db(spreadsheet_id, target_date)
    google_api_usage = diff_google_api_usage(google_api_before, google_api_after)
    summary["google_sheets_api"] = google_api_usage

    async with get_session() as session:
        log: UpdateLog = await session.get(UpdateLog, log_id)
        log.status = UpdateStatus.SUCCESS
        log.total_orders_rub = summary["total_orders_rub"]
        log.total_sales_rub = summary["total_sales_rub"]
        log.top_product_name = summary["top_product_name"]
        log.top_product_orders = summary["top_product_orders"]
        log.finished_at = utc_now()

        client = await runtime.ensure_cabinet_client(
            session,
            cabinet_id=cabinet_id,
            is_active=True,
        )
        client.status = (
            ClientStatus.BACKFILLING
            if is_first_fill or is_background_backfill
            else ClientStatus.ACTIVE
        )
        await runtime.upsert_client_spreadsheet(
            session,
            client_id=client.id,
            spreadsheet_id=user_sheet.spreadsheet_id,
            spreadsheet_url=user_sheet.spreadsheet_url,
            starter_spreadsheet_id=settings.client_starter_spreadsheet_id,
            status=(
                "backfilling"
                if is_first_fill or is_background_backfill
                else "ready"
            ),
            apps_script_configured=bool(
                existing_client_sheet and existing_client_sheet.apps_script_configured
            ),
        )
        await runtime.upsert_progress(
            session,
            client_id=client.id,
            stream_key="last_successful_update",
            cursor_date=target_date,
            checkpoint_json={"spreadsheet_id": spreadsheet_id},
        )
        sync_job = await session.get(ClientSyncJob, sync_job_id)
        if sync_job:
            sync_job.status = SyncJobStatus.COMPLETED
            sync_job.finished_at = utc_now()
            sync_job.summary_json = summary

    await writer.write_log_entry(
        status="success",
        rows_updated=summary["rows_updated"],
    )
    logger.info(
        f"Nightly Google Sheets usage for cabinet_id={cabinet_id}: "
        f"read={google_api_usage['read']}, "
        f"write={google_api_usage['write']}, "
        f"total={google_api_usage['total']}"
    )

    if is_first_fill and not settings.reduced_service_mode:
        sheet_url = user_sheet.spreadsheet_url or f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}"
        message = (
            "✅ <b>Первая версия таблицы готова</b>\n\n"
            "Мы загрузили первую неделю воронки продаж и собрали стартовую версию аналитики.\n"
            "Остальные данные за месяц будут догружаться автоматически, а таблица будет пересобираться примерно раз в час.\n\n"
            f"<a href=\"{sheet_url}\">📈 Открыть аналитику</a>"
        )
        await send_cabinet_message(cabinet_id=cabinet_id, text=message)
    else:
        logger.info(
            f"Nightly success notification suppressed for cabinet_id={cabinet_id}"
        )
    logger.info(f"=== Update complete for cabinet_id={cabinet_id} ===")


async def _has_any_cached_client_data(spreadsheet_id: str) -> bool:
    async with get_session() as session:
        for model in (SupplierSaleRaw, SupplierOrderRaw, WarehouseSnapshot, FunnelDaily):
            row = (
                await session.execute(
                    select(model.id).where(model.spreadsheet_id == spreadsheet_id).limit(1)
                )
            ).first()
            if row:
                return True
    return False


async def _has_running_primary_sync_job(client_id: int) -> bool:
    threshold = utc_now() - timedelta(hours=_RUNNING_SYNC_JOB_MAX_AGE_HOURS)
    async with get_session() as session:
        row = (
            await session.execute(
                select(ClientSyncJob.id).where(
                    ClientSyncJob.client_id == client_id,
                    ClientSyncJob.status == SyncJobStatus.RUNNING,
                    ClientSyncJob.job_type.in_(
                        (SyncJobType.INITIAL_BACKFILL, SyncJobType.NIGHTLY_UPDATE)
                    ),
                    ClientSyncJob.started_at.is_not(None),
                    ClientSyncJob.started_at >= threshold,
                ).limit(1)
            )
        ).first()
    return row is not None


async def _needs_initial_fill(client_id: int, spreadsheet_id: str) -> bool:
    from services.initial_load import latest_initial_job

    async with get_session() as session:
        initial = await latest_initial_job(session, client_id)
        if initial and initial.status == SyncJobStatus.COMPLETED:
            # A genuinely empty shop can still have a completed initial load.
            return False
    return not await _has_any_cached_client_data(spreadsheet_id)


async def _run_initial_fill_progressive(
    *,
    cabinet_id: int,
    spreadsheet_id: str,
    wb_api_key: str,
    builder: MasterSheetBuilder,
) -> date:
    date_from, target_date = await builder._read_date_config(spreadsheet_id)
    logger.info(
        "initial_fill_progressive: bootstrap raw caches from "
        f"{fmt_date(date_from)} to {fmt_date(target_date)} for cabinet_id={cabinet_id}"
    )

    bootstrap_rows = await _sync_aggregated_statistics_into_funnel_cache(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        date_from=date_from,
        date_to=target_date,
    )
    if bootstrap_rows > 0:
        logger.info(
            f"initial_fill_progressive: wrote {bootstrap_rows} aggregated rows to funnel cache, "
            "building first visible version of the table"
        )
        if not settings.reduced_service_mode:
            await builder.build(
                wb_api_key=wb_api_key,
                spreadsheet_id=spreadsheet_id,
            )
    else:
        logger.warning(
            "initial_fill_progressive: aggregated statistics bootstrap returned no rows, "
            "continuing with best-effort live syncs"
        )

    if settings.reduced_service_mode:
        logger.info("initial_fill_progressive: raw sales bootstrap skipped in reduced mode")
        logger.info("initial_fill_progressive: raw orders bootstrap deferred to reduced backfill worker")
    else:
        try:
            await sync_sale_events_period_to_db(
                spreadsheet_id=spreadsheet_id,
                wb_api_key=wb_api_key,
                date_from=date_from,
                date_to=target_date,
                max_retry_wait_seconds=0,
            )
            logger.info("initial_fill_progressive: raw sale events cached")
        except WBRetryLaterError as exc:
            logger.warning(f"initial_fill_progressive: raw sales rate-limited, skipping for now: {exc}")
        except Exception as exc:
            logger.warning(f"initial_fill_progressive: raw sales skipped: {exc}")

    if not settings.reduced_service_mode:
        try:
            await sync_order_events_period_to_db(
                spreadsheet_id=spreadsheet_id,
                wb_api_key=wb_api_key,
                date_from=date_from,
                date_to=target_date,
                max_retry_wait_seconds=0,
            )
            logger.info("initial_fill_progressive: raw order events cached")
        except WBRetryLaterError as exc:
            logger.warning(f"initial_fill_progressive: raw orders rate-limited, skipping for now: {exc}")
        except Exception as exc:
            logger.warning(f"initial_fill_progressive: raw orders skipped: {exc}")

    recent_funnel_from = max(
        date_from,
        target_date - timedelta(days=_INITIAL_VISIBLE_FUNNEL_DAYS - 1),
    )
    enrich_failures: list[str] = []

    try:
        await sync_funnel_period_to_db(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            date_from=recent_funnel_from,
            date_to=target_date,
            max_retry_wait_seconds=0,
            allow_partial_on_rate_limit=True,
        )
        logger.info(
            "initial_fill_progressive: funnel cache enriched for "
            f"{fmt_date(recent_funnel_from)} -> {fmt_date(target_date)}"
        )
    except WBRetryLaterError as exc:
        enrich_failures.append(f"funnel rate-limited: {exc}")
        logger.warning(f"initial_fill_progressive: {enrich_failures[-1]}")
    except Exception as exc:
        enrich_failures.append(f"funnel skipped: {exc}")
        logger.warning(f"initial_fill_progressive: {enrich_failures[-1]}")

    if settings.reduced_service_mode:
        logger.info("initial_fill_progressive: ad bootstrap deferred to reduced backfill worker")
    else:
        try:
            await sync_ad_campaigns_period_to_db(
                spreadsheet_id=spreadsheet_id,
                wb_api_key=wb_api_key,
                date_from=target_date,
                date_to=target_date,
                max_retry_wait_seconds=0,
            )
            logger.info(f"initial_fill_progressive: ad cache enriched for {fmt_date(target_date)}")
        except WBRetryLaterError as exc:
            enrich_failures.append(f"ads rate-limited: {exc}")
            logger.warning(f"initial_fill_progressive: {enrich_failures[-1]}")
        except Exception as exc:
            enrich_failures.append(f"ads skipped: {exc}")
            logger.warning(f"initial_fill_progressive: {enrich_failures[-1]}")

    if settings.reduced_service_mode:
        logger.info("initial_fill_progressive: warehouse bootstrap deferred to reduced backfill worker")
    else:
        try:
            await sync_warehouse_snapshot_to_db(
                spreadsheet_id=spreadsheet_id,
                wb_api_key=wb_api_key,
                report_date=target_date,
                max_retry_wait_seconds=0,
            )
            logger.info(f"initial_fill_progressive: warehouse cache enriched for {fmt_date(target_date)}")
        except WBRetryLaterError as exc:
            enrich_failures.append(f"warehouse rate-limited: {exc}")
            logger.warning(f"initial_fill_progressive: {enrich_failures[-1]}")
        except Exception as exc:
            enrich_failures.append(f"warehouse skipped: {exc}")
            logger.warning(f"initial_fill_progressive: {enrich_failures[-1]}")

    if enrich_failures:
        logger.warning(
            "initial_fill_progressive: continuing with partial caches after enrich issues: "
            + "; ".join(enrich_failures)
        )

    if settings.reduced_service_mode:
        await builder.build(
            wb_api_key=wb_api_key,
            spreadsheet_id=spreadsheet_id,
        )
    else:
        await builder.build(
            wb_api_key=wb_api_key,
            spreadsheet_id=spreadsheet_id,
        )
    logger.success(f"initial_fill_progressive: partial-first build complete for cabinet_id={cabinet_id}")
    return target_date


async def _sync_aggregated_statistics_into_funnel_cache(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> int:
    logger.info(
        "initial_fill_progressive: bootstrap funnel cache from aggregated statistics "
        f"{fmt_date(date_from)} -> {fmt_date(date_to)}"
    )
    sales_task = asyncio.create_task(
        SalesService(wb_api_key, max_retry_wait_seconds=0).fetch(date_from, date_to)
    )
    orders_task = asyncio.create_task(
        OrdersService(wb_api_key, max_retry_wait_seconds=0).fetch(date_from, date_to)
    )

    sales_rows: list[Any] = []
    order_rows: list[Any] = []
    failures: list[str] = []

    try:
        sales_rows = await sales_task
    except WBRetryLaterError as exc:
        failures.append(f"aggregated sales rate-limited: {exc}")
        logger.warning(f"initial_fill_progressive: {failures[-1]}")
    except Exception as exc:
        failures.append(f"aggregated sales failed: {exc}")
        logger.warning(f"initial_fill_progressive: {failures[-1]}")

    try:
        order_rows = await orders_task
    except WBRetryLaterError as exc:
        failures.append(f"aggregated orders rate-limited: {exc}")
        logger.warning(f"initial_fill_progressive: {failures[-1]}")
    except Exception as exc:
        failures.append(f"aggregated orders failed: {exc}")
        logger.warning(f"initial_fill_progressive: {failures[-1]}")

    merged: dict[tuple[str, int], FunnelRow] = {}

    for row in order_rows:
        key = (row.date, int(row.nm_id or 0))
        if key[1] <= 0:
            continue
        merged[key] = FunnelRow(
            nm_id=key[1],
            vendor_code=str(row.seller_code or ""),
            brand=str(row.brand or ""),
            subject=str(row.subject or ""),
            date=row.date,
            order_count=int(row.quantity or 0),
            order_sum=float(row.orders_sum or 0.0),
            cancel_count=int(row.cancels_count or 0),
            spp_discount=float(row.spp or 0.0),
            spp_price=float(row.price or 0.0),
        )

    for row in sales_rows:
        key = (row.date, int(row.nm_id or 0))
        if key[1] <= 0:
            continue
        current = merged.get(
            key,
            FunnelRow(
                nm_id=key[1],
                vendor_code=str(row.seller_code or ""),
                brand=str(row.brand or ""),
                subject=str(row.subject or ""),
                date=row.date,
            ),
        )
        current.vendor_code = current.vendor_code or str(row.seller_code or "")
        current.brand = current.brand or str(row.brand or "")
        current.subject = current.subject or str(row.subject or "")
        current.buyout_count = int(row.quantity or 0)
        current.buyout_sum = float(row.sales_sum or 0.0)
        current.spp_discount = current.spp_discount or float(row.spp or 0.0)
        current.spp_price = current.spp_price or float(row.price or 0.0)
        if current.order_count > 0:
            current.buyout_pct = round(current.buyout_count / current.order_count * 100, 2)
        merged[key] = current

    rows = list(merged.values())
    if not rows:
        if failures:
            logger.warning(
                "initial_fill_progressive: aggregated bootstrap produced no rows: "
                + "; ".join(failures)
            )
        return 0

    await FunnelDbService().upsert_rows(spreadsheet_id=spreadsheet_id, rows=rows)
    logger.success(
        "initial_fill_progressive: aggregated statistics bootstrapped funnel cache with "
        f"{len(rows)} rows"
    )
    return len(rows)


async def _mark_sync_failed(
    runtime: ClientRuntimeService,
    cabinet_id: int,
    sync_job_id: int,
    error: str,
    is_first_fill: bool,
) -> None:
    async with get_session() as session:
        sync_job = await session.get(ClientSyncJob, sync_job_id)
        if sync_job:
            sync_job.status = SyncJobStatus.FAILED
            sync_job.error_message = error[:2000]
            sync_job.finished_at = utc_now()
        client = await runtime.get_client_by_cabinet(session, cabinet_id)
        if client and is_first_fill:
            client.status = ClientStatus.FAILED


async def _mark_key_update_required(
    runtime: ClientRuntimeService,
    cabinet_id: int,
    sync_job_id: int,
    error: str,
    is_first_fill: bool,
) -> None:
    async with get_session() as session:
        sync_job = await session.get(ClientSyncJob, sync_job_id)
        if sync_job:
            sync_job.status = SyncJobStatus.FAILED
            sync_job.error_message = error[:2000]
            sync_job.finished_at = utc_now()

        client = await runtime.get_client_by_cabinet(session, cabinet_id)
        if client:
            client.status = ClientStatus.FAILED if is_first_fill else ClientStatus.ACTIVE
            client_sheet = (
                await session.execute(
                    select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client.id)
                )
            ).scalar_one_or_none()
            if client_sheet is not None:
                client_sheet.status = "key_update_required"


async def _compute_summary_from_db(spreadsheet_id: str, target_date: date) -> dict:
    """Compute Telegram summary directly from cached PostgreSQL funnel rows."""
    rows = await FunnelDbService().get_rows(spreadsheet_id, target_date, target_date)

    total_orders_rub = int(round(sum(float(row.order_sum or 0) for row in rows)))
    total_sales_rub = int(round(sum(float(row.buyout_sum or 0) for row in rows)))

    orders_by_vendor_code: Counter[str] = Counter()
    for row in rows:
        vendor_code = str(row.vendor_code or "").strip()
        if not vendor_code:
            vendor_code = str(row.nm_id)
        orders_by_vendor_code[vendor_code] += int(row.order_count or 0)

    top_product_name = "—"
    top_product_orders = 0
    if orders_by_vendor_code:
        top_product_name, top_product_orders = orders_by_vendor_code.most_common(1)[0]

    return {
        "total_orders_rub": total_orders_rub,
        "total_sales_rub": total_sales_rub,
        "top_product_name": top_product_name,
        "top_product_orders": top_product_orders,
        "rows_updated": len(rows),
    }


async def _ensure_target_funnel_data(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    target_date: date,
) -> None:
    """Do not rebuild or notify from a missing nightly funnel day."""
    existing_rows = await FunnelDbService().get_rows(
        spreadsheet_id,
        target_date,
        target_date,
    )
    async with get_session() as session:
        raw_order_exists = (
            await session.execute(
                select(SupplierOrderRaw.id).where(
                    SupplierOrderRaw.spreadsheet_id == spreadsheet_id,
                    SupplierOrderRaw.report_date == target_date,
                ).limit(1)
            )
        ).first()

    existing_order_count = sum(int(row.order_count or 0) for row in existing_rows)
    if existing_rows and (existing_order_count > 0 or not raw_order_exists):
        return

    logger.warning(
        "Nightly funnel cache is missing order data for spreadsheet_id={} target_date={}; "
        "fetching the target day before rebuild",
        spreadsheet_id,
        fmt_date(target_date),
    )
    await sync_funnel_period_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        date_from=target_date,
        date_to=target_date,
        max_retry_wait_seconds=0,
        fetch_spp=False,
    )

    refreshed_rows = await FunnelDbService().get_rows(
        spreadsheet_id,
        target_date,
        target_date,
    )
    refreshed_order_count = sum(int(row.order_count or 0) for row in refreshed_rows)
    if refreshed_rows and (refreshed_order_count > 0 or not raw_order_exists):
        return

    if raw_order_exists:
        raise RuntimeError(
            "Nightly funnel order data is missing for "
            f"{fmt_date(target_date)} although raw orders exist"
        )


async def _mark_log_failed(log_id: int, error: str) -> None:
    try:
        async with get_session() as session:
            log: Optional[UpdateLog] = await session.get(UpdateLog, log_id)
            if log:
                log.status = UpdateStatus.FAILED
                log.error_message = error[:2000]
                log.finished_at = utc_now()
    except Exception as exc:
        logger.error(f"Could not mark log {log_id} as failed: {exc}")


async def _mark_log_skipped(log_id: int) -> None:
    try:
        async with get_session() as session:
            log: UpdateLog = await session.get(UpdateLog, log_id)
            if not log:
                return
            log.status = UpdateStatus.SUCCESS
            log.finished_at = utc_now()
    except Exception as exc:
        logger.error(f"Could not mark log {log_id} as skipped: {exc}")
