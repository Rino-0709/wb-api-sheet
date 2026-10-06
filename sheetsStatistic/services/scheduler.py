"""
APScheduler wrapper for per-user update jobs.

Active users are ordered deterministically and scheduled in batches. The first
batch starts at the configured base time; later batches start at a fixed
interval even if earlier updates are still running.
"""

from __future__ import annotations

from apscheduler.events import EVENT_JOB_ERROR, JobExecutionEvent
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger
from sqlalchemy import select

from config import settings
from services.nightly_window import START_MINUTE, END_MINUTE, run_job
from database.models import AdminEventLevel, AdminEventType, ClientAccount, UserSheet, WorkerNode
from database.session import get_session
from services.alerts import raise_admin_alert
from services.backfill_coordinator import run_backfill_tick
from tasks.finance_nightly import run_weekly_finance_for_test_client, run_weekly_finance_for_user
from tasks.update_job import (
    run_data_collection_for_test_client,
    run_nightly_data_collection_for_user,
    run_update_for_test_client,
    run_nightly_update_for_user,
)
from tasks.wb_tariffs_nightly import run_wb_tariffs_nightly

scheduler = AsyncIOScheduler(timezone=settings.scheduler_timezone)


def _scheduler_timezone() -> str:
    return str(settings.scheduler_timezone or "Europe/Moscow")


def _nightly_window_minutes() -> int:
    value = int(getattr(settings, "scheduler_nightly_window_minutes", 240) or 240)
    return max(60, min(value, 24 * 60))


def _offset_trigger(*, base_hour: int, offset_minutes: int) -> CronTrigger:
    total_minutes = (base_hour * 60 + offset_minutes) % (24 * 60)
    hour = total_minutes // 60
    minute = total_minutes % 60
    return CronTrigger(hour=hour, minute=minute, timezone=_scheduler_timezone())


def _on_job_error(event: JobExecutionEvent) -> None:
    """APScheduler job failed → push admin alert."""
    import asyncio

    job_id = event.job_id or "unknown"
    exc = event.exception
    title = f"Ночная задача упала: {job_id}"
    message = (
        f"Job '{job_id}' завершился ошибкой.\n"
        f"Тип: {type(exc).__name__}\n"
        f"Сообщение: {exc}\n\n"
        f"Traceback:\n{event.traceback or '(нет)'}"
    )
    coro = raise_admin_alert(
        event_type=AdminEventType.SYNC_JOB_FAILED,
        title=title,
        message=message[:2000],  # обрезаем чтобы не уехать за лимит
        level=AdminEventLevel.ERROR,
        source=f"scheduler.{job_id}",
        dedup_key=f"job_{job_id}",
    )
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(coro)
    except RuntimeError:
        asyncio.run(coro)


def _batch_size() -> int:
    return max(1, int(getattr(settings, "scheduler_batch_size", 10) or 10))


def _batch_interval_minutes() -> int:
    return max(
        1,
        int(getattr(settings, "scheduler_batch_interval_minutes", 10) or 10),
    )


def _base_minute() -> int:
    return int(getattr(settings, "scheduler_base_minute", 30) or 0) % 60


def _batch_offset_minutes(batch_index: int) -> int:
    slot = max(0, int(batch_index)) // _batch_size()
    start = int(settings.scheduler_base_hour or 0) * 60 + _base_minute()
    # Reuse night slots rather than spilling later cabinets into the daytime.
    latest = END_MINUTE - 10 - _data_collection_window_minutes()
    if _scheduler_timezone() != "Europe/Moscow" or not START_MINUTE <= start <= latest:
        raise ValueError("Nightly schedule must fit 00:30-06:00 Europe/Moscow")
    slots = (latest - start) // _batch_interval_minutes() + 1
    slot %= slots
    return _base_minute() + slot * _batch_interval_minutes()


def _data_collection_window_minutes() -> int:
    return max(0, int(getattr(settings, "nightly_data_collection_window_minutes", 240) or 240))


def _make_trigger(batch_index: int, *, extra_offset_minutes: int = 0) -> CronTrigger:
    base_hour = int(settings.scheduler_base_hour or 0) % 24
    return _offset_trigger(
        base_hour=base_hour,
        offset_minutes=_batch_offset_minutes(batch_index) + extra_offset_minutes,
    )


def _make_test_client_trigger() -> CronTrigger:
    base_hour = int(settings.scheduler_base_hour or 0) % 24
    return _offset_trigger(base_hour=base_hour, offset_minutes=30)


def _make_weekly_finance_trigger(cabinet_id: int) -> CronTrigger:
    evening_base_hour = 18
    offset_minutes = cabinet_id % 240
    total_minutes = (evening_base_hour * 60 + offset_minutes) % (24 * 60)
    hour = total_minutes // 60
    minute = total_minutes % 60
    return CronTrigger(day_of_week="wed", hour=hour, minute=minute, timezone=_scheduler_timezone())


def _make_test_client_weekly_finance_trigger() -> CronTrigger:
    total_minutes = 18 * 60 + 20
    hour = total_minutes // 60
    minute = total_minutes % 60
    return CronTrigger(day_of_week="wed", hour=hour, minute=minute, timezone=_scheduler_timezone())


async def _get_user_batch_index(cabinet_id: int) -> int | None:
    async with get_session() as session:
        worker = (
            await session.execute(
                select(WorkerNode).where(WorkerNode.code == settings.worker_code)
            )
        ).scalar_one_or_none()

        stmt = (
            select(UserSheet)
            .where(
                UserSheet.is_active == True,
                UserSheet.spreadsheet_id.is_not(None),
                UserSheet.wb_api_key_encrypted.is_not(None),
            )
            .order_by(UserSheet.created_at, UserSheet.id)
        )
        if worker is not None:
            stmt = (
                stmt.join(
                    ClientAccount,
                    ClientAccount.id == UserSheet.client_id,
                )
                .where(
                    ClientAccount.is_active == True,
                    ClientAccount.worker_id == worker.id,
                )
            )
        users = list((await session.execute(stmt)).scalars().all())
        target_index = None
        for batch_index, user in enumerate(users):
            user.update_offset_minutes = _batch_offset_minutes(batch_index)
            if user.id == cabinet_id:
                target_index = batch_index

    return target_index


async def add_user_job(cabinet_id: int, batch_index: int | None = None) -> None:
    """Add or replace one user's daily update job."""
    if not settings.enable_scheduler:
        logger.info(
            f"Nightly scheduler disabled: skipping daily update job for cabinet_id={cabinet_id}"
        )
        return
    if batch_index is None:
        batch_index = await _get_user_batch_index(cabinet_id)
    if batch_index is None:
        logger.warning(
            f"Cannot schedule cabinet_id={cabinet_id}: active worker assignment not found"
        )
        return

    data_job_id = f"data_collect_{cabinet_id}"
    update_job_id = f"update_{cabinet_id}"
    data_trigger = _make_trigger(batch_index)
    rebuild_trigger = _make_trigger(
        batch_index,
        extra_offset_minutes=_data_collection_window_minutes(),
    )

    scheduler.add_job(
        func=run_nightly_data_collection_for_user,
        trigger=data_trigger,
        args=[cabinet_id],
        id=data_job_id,
        replace_existing=True,
        misfire_grace_time=3600,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        func=run_nightly_update_for_user,
        trigger=rebuild_trigger,
        args=[cabinet_id],
        id=update_job_id,
        replace_existing=True,
        misfire_grace_time=6 * 3600,
        max_instances=1,
        coalesce=True,
    )
    offset = _batch_offset_minutes(batch_index)
    base_hour = int(settings.scheduler_base_hour or 0) % 24
    data_total_minutes = (base_hour * 60 + offset) % (24 * 60)
    rebuild_total_minutes = (
        base_hour * 60 + offset + _data_collection_window_minutes()
    ) % (24 * 60)
    logger.info(
        f"Scheduled nightly data collection for cabinet_id={cabinet_id} "
        f"at {data_total_minutes // 60:02d}:{data_total_minutes % 60:02d} {_scheduler_timezone()} "
        f"and rebuild at {rebuild_total_minutes // 60:02d}:{rebuild_total_minutes % 60:02d} {_scheduler_timezone()} "
        f"(batch={batch_index // _batch_size() + 1})"
    )


def add_test_client_job() -> bool:
    """Schedule a dedicated nightly refresh for the service test spreadsheet."""
    enabled = bool(getattr(settings, "enable_test_client_nightly_update", True))
    if not enabled:
        logger.info("Test client nightly update is disabled: ENABLE_TEST_CLIENT_NIGHTLY_UPDATE is false")
        return False

    spreadsheet_id = (settings.wb_test_spreadsheet_id or "").strip()
    wb_api_key = (settings.wb_test_api_key or "").strip()
    if not spreadsheet_id or not wb_api_key:
        logger.info("Test client nightly update is disabled: wb_test_spreadsheet_id or wb_test_api_key is empty")
        return False

    base_hour = int(settings.scheduler_base_hour or 0) % 24
    data_trigger = _make_test_client_trigger()
    rebuild_trigger = _offset_trigger(
        base_hour=base_hour,
        offset_minutes=30 + _data_collection_window_minutes(),
    )
    scheduler.add_job(
        func=run_job,
        args=[run_data_collection_for_test_client],
        trigger=data_trigger,
        id="data_collect_test_client",
        replace_existing=True,
        misfire_grace_time=3600,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        func=run_job,
        args=[run_update_for_test_client],
        trigger=rebuild_trigger,
        id="update_test_client",
        replace_existing=True,
        misfire_grace_time=6 * 3600,
        max_instances=1,
        coalesce=True,
    )
    data_minutes = (base_hour * 60 + 30) % (24 * 60)
    rebuild_minutes = (
        base_hour * 60 + 30 + _data_collection_window_minutes()
    ) % (24 * 60)
    logger.info(
        "Scheduled dedicated nightly data collection for test spreadsheet "
        f"{spreadsheet_id} at {data_minutes // 60:02d}:{data_minutes % 60:02d} {_scheduler_timezone()} "
        f"and rebuild at {rebuild_minutes // 60:02d}:{rebuild_minutes % 60:02d} {_scheduler_timezone()}"
    )
    return True


def add_user_weekly_finance_job(cabinet_id: int) -> None:
    logger.info(
        f"Weekly finance schedule skipped for cabinet_id={cabinet_id}: "
        "finance detailed is handled by background nightly streams"
    )
    return
    job_id = f"weekly_finance_{cabinet_id}"
    trigger = _make_weekly_finance_trigger(cabinet_id)
    scheduler.add_job(
        func=run_weekly_finance_for_user,
        trigger=trigger,
        args=[cabinet_id],
        id=job_id,
        replace_existing=True,
        misfire_grace_time=6 * 3600,
        max_instances=1,
        coalesce=True,
    )
    total_minutes = (18 * 60) + (cabinet_id % 240)
    logger.info(
        f"Scheduled weekly finance for cabinet_id={cabinet_id} "
        f"at {total_minutes // 60:02d}:{total_minutes % 60:02d} {_scheduler_timezone()} every Wednesday"
    )


def add_test_client_weekly_finance_job() -> bool:
    logger.info(
        "Dedicated test weekly finance skipped: finance detailed is handled by background nightly streams"
    )
    return False
    if settings.reduced_service_mode:
        return False
    enabled = bool(getattr(settings, "enable_test_client_nightly_update", True))
    if not enabled:
        return False

    spreadsheet_id = (settings.wb_test_spreadsheet_id or "").strip()
    wb_api_key = (settings.wb_test_api_key or "").strip()
    if not spreadsheet_id or not wb_api_key:
        return False

    trigger = _make_test_client_weekly_finance_trigger()
    scheduler.add_job(
        func=run_weekly_finance_for_test_client,
        trigger=trigger,
        id="weekly_finance_test_client",
        replace_existing=True,
        misfire_grace_time=6 * 3600,
        max_instances=1,
        coalesce=True,
    )
    total_minutes = 18 * 60 + 20
    logger.info(
        "Scheduled dedicated weekly finance for test spreadsheet "
        f"{spreadsheet_id} at {total_minutes // 60:02d}:{total_minutes % 60:02d} {_scheduler_timezone()} every Wednesday"
    )
    return True


def add_backfill_tick_job() -> None:
    seconds = 10 if settings.wb_service_limits_enabled else 60
    scheduler.add_job(
        func=run_backfill_tick,
        trigger=IntervalTrigger(seconds=seconds, timezone=_scheduler_timezone()),
        id="backfill_tick",
        replace_existing=True,
        misfire_grace_time=60,
        max_instances=1,
        coalesce=True,
    )
    logger.info("Scheduled background backfill tick every {} seconds", seconds)


def add_wb_tariffs_nightly_job() -> None:
    """Schedule the WB tariff catalogue refresh.

    Runs near the end of the main nightly client window. The job hits four common-api
    endpoints once with the service test key, caches them to PostgreSQL,
    then repaints every active spreadsheet's 'Тарифы и комиссии WB' tab.
    """
    if settings.reduced_service_mode:
        if scheduler.get_job("wb_tariffs_nightly"):
            scheduler.remove_job("wb_tariffs_nightly")
        logger.info("Reduced mode: skipping nightly WB tariffs refresh")
        return
    base_hour = int(settings.scheduler_base_hour or 0) % 24
    offset_minutes = max(_nightly_window_minutes() - 15, 0)
    trigger = _offset_trigger(base_hour=base_hour, offset_minutes=offset_minutes)
    scheduler.add_job(
        func=run_job,
        args=[run_wb_tariffs_nightly],
        trigger=trigger,
        id="wb_tariffs_nightly",
        replace_existing=True,
        misfire_grace_time=6 * 3600,
        max_instances=1,
        coalesce=True,
    )
    total_minutes = (base_hour * 60 + offset_minutes) % (24 * 60)
    logger.info(
        f"Scheduled nightly WB tariffs refresh at "
        f"{total_minutes // 60:02d}:{total_minutes % 60:02d} {_scheduler_timezone()}"
    )


def remove_user_job(cabinet_id: int) -> None:
    """Remove one user's scheduled update job."""
    job_id = f"update_{cabinet_id}"
    data_job_id = f"data_collect_{cabinet_id}"
    weekly_job_id = f"weekly_finance_{cabinet_id}"
    if scheduler.get_job(data_job_id):
        scheduler.remove_job(data_job_id)
        logger.info(f"Removed scheduled data collection job for cabinet_id={cabinet_id}")
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)
        logger.info(f"Removed scheduled rebuild job for cabinet_id={cabinet_id}")
    if scheduler.get_job(weekly_job_id):
        scheduler.remove_job(weekly_job_id)
        logger.info(f"Removed weekly finance job for cabinet_id={cabinet_id}")


async def load_all_user_jobs() -> None:
    """Load jobs for the current worker on startup."""
    logger.info("Loading scheduled jobs for all active users...")
    count = 0

    async with get_session() as session:
        worker = (
            await session.execute(
                select(WorkerNode).where(WorkerNode.code == settings.worker_code)
            )
        ).scalar_one_or_none()

        if worker is None:
            users = (
                await session.execute(
                    select(UserSheet)
                    .where(
                        UserSheet.is_active == True,
                        UserSheet.spreadsheet_id.is_not(None),
                        UserSheet.wb_api_key_encrypted.is_not(None),
                    )
                    .order_by(UserSheet.created_at, UserSheet.id)
                )
            ).scalars().all()
        else:
            users = (
                await session.execute(
                    select(UserSheet)
                    .join(
                        ClientAccount,
                        ClientAccount.id == UserSheet.client_id,
                    )
                    .where(
                        UserSheet.is_active == True,
                        UserSheet.spreadsheet_id.is_not(None),
                        UserSheet.wb_api_key_encrypted.is_not(None),
                        ClientAccount.is_active == True,
                        ClientAccount.worker_id == worker.id,
                    )
                    .order_by(UserSheet.created_at, UserSheet.id)
                )
            ).scalars().all()

        for batch_index, user in enumerate(users):
            user.update_offset_minutes = _batch_offset_minutes(batch_index)

    for batch_index, user in enumerate(users):
        await add_user_job(user.id, batch_index=batch_index)
        add_user_weekly_finance_job(user.id)
        count += 1

    test_job_added = add_test_client_job()
    test_weekly_added = add_test_client_weekly_finance_job()
    add_backfill_tick_job()
    add_wb_tariffs_nightly_job()
    logger.info(f"Scheduled {count} user update jobs for worker={settings.worker_code}")
    if test_job_added:
        logger.info("Dedicated test client nightly update is active")
    if test_weekly_added:
        logger.info("Dedicated test client weekly finance update is active")


def start_scheduler() -> None:
    if not scheduler.running:
        scheduler.add_listener(_on_job_error, EVENT_JOB_ERROR)
        scheduler.start()
        logger.info("APScheduler started")


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("APScheduler stopped")
