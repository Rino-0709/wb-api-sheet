"""
Daily summary — раз в сутки шлёт админам сводку за последние 24 часа.

Содержимое сводки:
  - Статус ОК / N алёртов было.
  - Разбивка по уровням (critical/error/warning/info).
  - Топ-5 типов событий с количеством.
  - Список активных snooze (что замьючено и до какого времени).

Не идёт через `admin_event` чтобы не образовался цикл (summary не алёрт).
Шлётся напрямую через aiogram Bot.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta, timezone
from html import escape

from aiogram import Bot
from loguru import logger
from sqlalchemy import func, select

from database.models import AdminAlertSnooze, AdminContact, AdminContactPlatform, AdminEvent
from database.session import get_session
from utils.messages import split_html


# По умолчанию шлём в 09:00 МСК.
_MSK = timezone(timedelta(hours=3))
DEFAULT_SUMMARY_HOUR_MSK = 9


def _level_value(level) -> str:
    return getattr(level, "value", str(level))


def _event_type_value(event_type) -> str:
    return getattr(event_type, "value", str(event_type))


async def _build_summary_text() -> str:
    """Собирает текст сводки за последние 24 часа."""
    now = datetime.now(tz=timezone.utc)
    since = now - timedelta(hours=24)

    async with get_session() as session:
        # 1. Все события за 24 часа.
        events = (
            await session.execute(
                select(AdminEvent).where(AdminEvent.created_at >= since)
            )
        ).scalars().all()

        # 2. Активные snooze.
        active_snoozes = (
            await session.execute(
                select(AdminAlertSnooze).where(
                    AdminAlertSnooze.snoozed_until > now
                )
            )
        ).scalars().all()

        # 3. Ночные sync-job за окно.
        from sqlalchemy.orm import selectinload as _selectinload

        from database.models import ClientSyncJob, SyncJobType

        nightly_jobs = (
            await session.execute(
                select(ClientSyncJob)
                .options(_selectinload(ClientSyncJob.client))
                .where(
                    ClientSyncJob.created_at >= since,
                    ClientSyncJob.job_type == SyncJobType.NIGHTLY_UPDATE,
                )
            )
        ).scalars().all()

    # Считаем статистику.
    n_total = len(events)
    by_level: dict[str, int] = {}
    by_type: dict[str, int] = {}
    n_snoozed = 0
    for ev in events:
        lvl = _level_value(ev.level)
        et = _event_type_value(ev.event_type)
        by_level[lvl] = by_level.get(lvl, 0) + 1
        by_type[et] = by_type.get(et, 0) + 1
        if ev.delivery_error == "snoozed":
            n_snoozed += 1

    period_label = (
        f"{since.astimezone(_MSK).strftime('%d.%m %H:%M')} — "
        f"{now.astimezone(_MSK).strftime('%d.%m %H:%M')} МСК"
    )

    # Если совсем тихо: ноль событий И ноль ночных job.
    if n_total == 0 and not nightly_jobs and not active_snoozes:
        return (
            "✅ <b>Сутки прошли без алёртов</b>\n"
            f"<code>{escape(period_label)}</code>"
        )

    # Если событий нет, но ночные были — основной блок про ночные пишем ниже,
    # тут просто стартуем без раздела «алёрты».
    if n_total == 0:
        lines = [
            f"📊 <b>Сводка за сутки</b>",
            f"<code>{escape(period_label)}</code>",
            "",
            "✅ Алёртов не было",
        ]
    else:
        lines = [
            f"📊 <b>Сводка за сутки</b>",
            f"<code>{escape(period_label)}</code>",
            "",
            f"Всего событий: <b>{n_total}</b>" + (
                f" (из них {n_snoozed} замьючено)" if n_snoozed else ""
            ),
        ]

    # Уровни в порядке тяжести.
    level_icon = {"critical": "🚨", "error": "❌", "warning": "⚠️", "info": "ℹ️"}
    level_lines: list[str] = []
    for level in ("critical", "error", "warning", "info"):
        cnt = by_level.get(level, 0)
        if cnt:
            level_lines.append(f"  {level_icon[level]} {level}: <b>{cnt}</b>")
    if level_lines:
        lines.append("")
        lines.append("<b>По уровням:</b>")
        lines.extend(level_lines)

    # Топ-5 типов событий.
    if by_type:
        top = sorted(by_type.items(), key=lambda kv: kv[1], reverse=True)[:5]
        lines.append("")
        lines.append("<b>Топ типов:</b>")
        for et, cnt in top:
            lines.append(f"  • <code>{escape(et)}</code>: <b>{cnt}</b>")

    # Активные snooze.
    if active_snoozes:
        lines.append("")
        lines.append("🔕 <b>Замьючено сейчас:</b>")
        for sn in active_snoozes:
            until_msk = sn.snoozed_until.astimezone(_MSK).strftime("%H:%M %d.%m")
            lines.append(
                f"  • <code>{escape(sn.event_type)}</code> до {escape(until_msk)} МСК"
            )

    # Ночные job за сутки.
    if nightly_jobs:
        by_status: dict[str, int] = {}
        failed_jobs = []
        for j in nightly_jobs:
            s = getattr(j.status, "value", str(j.status))
            by_status[s] = by_status.get(s, 0) + 1
            if s == "failed":
                failed_jobs.append(j)
        lines.append("")
        lines.append("🌙 <b>Ночные обновления:</b>")
        lines.append(f"  Всего: <b>{len(nightly_jobs)}</b>")
        order = ("completed", "running", "queued", "failed", "rate_limited", "canceled")
        for st in order:
            cnt = by_status.get(st, 0)
            if cnt:
                lines.append(f"  • {st}: <b>{cnt}</b>")
        if failed_jobs:
            lines.append("")
            lines.append("🔴 <b>Не прошли:</b>")
            for j in failed_jobs[:10]:
                client = j.client
                name = (
                    client.display_name
                    or client.platform_username
                    or client.platform_user_id
                ) if client else "?"
                err = (j.error_message or "").splitlines()[0][:100] if j.error_message else "?"
                lines.append(
                    f"  • #{j.id} <b>{escape(str(name))}</b> — {escape(err)}"
                )
            lines.append("")
            lines.append("Детали: <code>/job &lt;id&gt;</code>")

    return "\n".join(lines)


async def send_daily_summary(bot: Bot) -> None:
    """Шлёт сводку всем активным админам."""
    try:
        text = await _build_summary_text()
    except Exception as exc:
        logger.exception(f"daily_summary build failed: {exc}")
        return

    async with get_session() as session:
        contacts = (
            await session.execute(
                select(AdminContact).where(
                    AdminContact.platform == AdminContactPlatform.TELEGRAM,
                    AdminContact.is_active == True,
                    AdminContact.chat_id.is_not(None),
                )
            )
        ).scalars().all()

    if not contacts:
        logger.info("daily_summary: no active admin contacts")
        return

    for contact in contacts:
        try:
            for chunk in split_html(text):
                await bot.send_message(
                    chat_id=int(contact.chat_id),
                    text=chunk,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
        except Exception as exc:
            logger.warning(
                f"daily_summary send failed to {contact.chat_id}: {exc}"
            )


async def _build_nightly_report_text() -> str:
    """Сводка только по ночным job за последние 6 часов.

    Запускается утром (~05:00 МСК) когда цикл уже точно завершён.
    """
    now = datetime.now(tz=timezone.utc)
    since = now - timedelta(hours=6)

    from sqlalchemy.orm import selectinload as _selectinload

    from database.models import ClientSyncJob, SyncJobType

    async with get_session() as session:
        jobs = (
            await session.execute(
                select(ClientSyncJob)
                .options(_selectinload(ClientSyncJob.client))
                .where(
                    ClientSyncJob.created_at >= since,
                    ClientSyncJob.job_type == SyncJobType.NIGHTLY_UPDATE,
                )
            )
        ).scalars().all()

    if not jobs:
        return (
            "🌙 <b>Ночной отчёт</b>\n\n"
            "За последние 6 часов ни одной ночной job не было создано.\n"
            "Возможно, scheduler не запустил цикл."
        )

    by_status: dict[str, int] = {}
    failed_jobs = []
    still_running = []
    for j in jobs:
        s = getattr(j.status, "value", str(j.status))
        by_status[s] = by_status.get(s, 0) + 1
        if s == "failed":
            failed_jobs.append(j)
        elif s in ("running", "queued", "rate_limited"):
            still_running.append(j)

    completed = by_status.get("completed", 0)
    total = len(jobs)
    pct_ok = round(completed / total * 100, 1) if total else 0

    icon = "🟢" if not failed_jobs and not still_running else "🟡" if not failed_jobs else "🔴"

    lines = [
        f"{icon} <b>Ночной отчёт</b>",
        f"<code>{since.astimezone(_MSK).strftime('%d.%m %H:%M')} — "
        f"{now.astimezone(_MSK).strftime('%H:%M')} МСК</code>",
        "",
        f"Всего задач: <b>{total}</b>",
        f"  🟢 успех: <b>{completed}</b> ({pct_ok}%)",
    ]
    for st in ("failed", "running", "queued", "rate_limited", "canceled"):
        cnt = by_status.get(st, 0)
        if cnt:
            lines.append(f"  • {st}: <b>{cnt}</b>")

    if still_running:
        lines.append("")
        lines.append("⏳ <b>Ещё не завершились:</b>")
        for j in still_running[:10]:
            client = j.client
            name = (
                client.display_name
                or client.platform_username
                or client.platform_user_id
            ) if client else "?"
            lines.append(f"  • #{j.id} <b>{escape(str(name))}</b>")

    if failed_jobs:
        lines.append("")
        lines.append("🔴 <b>Не прошли:</b>")
        for j in failed_jobs[:15]:
            client = j.client
            name = (
                client.display_name
                or client.platform_username
                or client.platform_user_id
            ) if client else "?"
            err = (j.error_message or "").splitlines()[0][:100] if j.error_message else "?"
            lines.append(
                f"  • #{j.id} <b>{escape(str(name))}</b>\n"
                f"    <code>{escape(err)}</code>"
            )
        lines.append("")
        lines.append("Команды: <code>/job &lt;id&gt;</code> · <code>/jobs</code>")

    return "\n".join(lines)


async def send_nightly_report(bot: Bot) -> None:
    """Утренний отчёт по ночному циклу (отдельно от daily_summary)."""
    try:
        text = await _build_nightly_report_text()
    except Exception as exc:
        logger.exception(f"nightly_report build failed: {exc}")
        return

    async with get_session() as session:
        contacts = (
            await session.execute(
                select(AdminContact).where(
                    AdminContact.platform == AdminContactPlatform.TELEGRAM,
                    AdminContact.is_active == True,
                    AdminContact.chat_id.is_not(None),
                )
            )
        ).scalars().all()

    for contact in contacts:
        try:
            for chunk in split_html(text):
                await bot.send_message(
                    chat_id=int(contact.chat_id),
                    text=chunk,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
        except Exception as exc:
            logger.warning(
                f"nightly_report send failed to {contact.chat_id}: {exc}"
            )


class DailySummaryScheduler:
    """Простой scheduler: спит до следующих 09:00 МСК и шлёт сводку.

    Не используем APScheduler чтобы не дублировать инфраструктуру.

    Параллельно крутит nightly_report — ~05:00 МСК (после окончания
    ночного цикла), фокусируется на sync-job.
    """

    def __init__(
        self,
        bot: Bot,
        hour_msk: int = DEFAULT_SUMMARY_HOUR_MSK,
        nightly_hour_msk: int = 5,
    ) -> None:
        self._bot = bot
        self._hour_msk = hour_msk
        self._nightly_hour_msk = nightly_hour_msk
        self._task: asyncio.Task | None = None
        self._nightly_task: asyncio.Task | None = None
        self._stopped = asyncio.Event()

    async def start(self) -> None:
        self._stopped.clear()
        self._task = asyncio.create_task(
            self._run_at(self._hour_msk, send_daily_summary, "daily_summary"),
            name="admin-daily-summary",
        )
        self._nightly_task = asyncio.create_task(
            self._run_at(self._nightly_hour_msk, send_nightly_report, "nightly_report"),
            name="admin-nightly-report",
        )

    async def stop(self) -> None:
        self._stopped.set()
        for task in (self._task, self._nightly_task):
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    async def _run_at(self, hour_msk: int, fn, name: str) -> None:
        while not self._stopped.is_set():
            try:
                wait_seconds = self._seconds_until_next_run(hour_msk)
                logger.info(
                    f"{name}: next run in {wait_seconds:.0f}s "
                    f"(target {hour_msk:02d}:00 МСК)"
                )
                await asyncio.wait_for(
                    self._stopped.wait(),
                    timeout=wait_seconds,
                )
                return
            except asyncio.TimeoutError:
                await fn(self._bot)
            except Exception as exc:
                logger.exception(f"{name} loop error: {exc}")
                await asyncio.sleep(60)

    @staticmethod
    def _seconds_until_next_run(hour_msk: int) -> float:
        now_msk = datetime.now(tz=_MSK)
        target = now_msk.replace(
            hour=hour_msk, minute=0, second=0, microsecond=0
        )
        if target <= now_msk:
            target = target + timedelta(days=1)
        return max((target - now_msk).total_seconds(), 1.0)
