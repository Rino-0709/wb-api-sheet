"""Sync-jobs dashboard в Telegram-чате админа.

Команды:
    /jobs        — сводка по последнему ночному циклу
    /active      — что сейчас выполняется (RUNNING)
    /last_runs   — 10 последних завершённых job
    /job <id>    — детали одного job (с inline-кнопкой Retry для упавших)

Inline-callback:
    retry:<job_id> — пересобрать клиентский лист через BackendService
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from loguru import logger
from sqlalchemy import desc, func, select
from sqlalchemy.orm import selectinload

from database.models import (
    ClientAccount,
    ClientSyncJob,
    SyncJobStatus,
    SyncJobType,
)
from database.session import get_session
from services import BackendService
from utils.messages import answer_html
from handlers.manual import positive_id


router = Router(name="jobs")
_MSK = timezone(timedelta(hours=3))


def _status_icon(status: SyncJobStatus | str) -> str:
    s = getattr(status, "value", str(status))
    return {
        "queued": "🟡",
        "running": "🔵",
        "rate_limited": "⏱",
        "completed": "🟢",
        "failed": "🔴",
        "canceled": "⚪",
    }.get(s, "❔")


def _format_dt(dt: datetime | None) -> str:
    if dt is None:
        return "—"
    return dt.astimezone(_MSK).strftime("%d.%m %H:%M")


def _format_duration(start: datetime | None, end: datetime | None) -> str:
    if start is None:
        return "—"
    end = end or datetime.now(tz=timezone.utc)
    delta = end - start
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def _client_label(client: ClientAccount | None) -> str:
    if client is None:
        return "client=?"
    name = client.display_name or client.platform_username or client.platform_user_id
    return f"{escape(str(name)[:100])} (client_id={client.id})"


# ──────────────────────────────────────────────────────────────────
# /jobs — сводка по последним ночным
# ──────────────────────────────────────────────────────────────────


@router.message(Command("jobs"))
async def cmd_jobs(message: Message) -> None:
    """Сводка по ночным job за последние 24 часа."""
    since = datetime.now(tz=timezone.utc) - timedelta(hours=24)
    async with get_session() as session:
        result = await session.execute(
            select(ClientSyncJob)
            .options(selectinload(ClientSyncJob.client))
            .where(
                ClientSyncJob.created_at >= since,
                ClientSyncJob.job_type == SyncJobType.NIGHTLY_UPDATE,
            )
            .order_by(desc(ClientSyncJob.created_at))
        )
        jobs = result.scalars().all()

    if not jobs:
        await message.answer(
            "Ночных job за последние 24 часа нет.\n"
            "Они создаются ежедневно по cron'у воркера."
        )
        return

    by_status: dict[str, int] = {}
    failed: list[ClientSyncJob] = []
    running: list[ClientSyncJob] = []
    for job in jobs:
        s = getattr(job.status, "value", str(job.status))
        by_status[s] = by_status.get(s, 0) + 1
        if s == "failed":
            failed.append(job)
        elif s == "running":
            running.append(job)

    lines = [
        f"🌙 <b>Ночные job за 24h</b>",
        f"<code>since {since.astimezone(_MSK).strftime('%d.%m %H:%M')} МСК</code>",
        "",
        f"Всего: <b>{len(jobs)}</b>",
    ]
    for status in ("completed", "running", "queued", "rate_limited", "failed", "canceled"):
        cnt = by_status.get(status, 0)
        if cnt:
            lines.append(f"  {_status_icon(status)} {status}: <b>{cnt}</b>")

    if running:
        lines.append("")
        lines.append("🔵 <b>Сейчас выполняются:</b>")
        for j in running[:10]:
            dur = _format_duration(j.started_at, None)
            lines.append(
                f"  • #{j.id} {_client_label(j.client)} — {dur}"
            )

    if failed:
        lines.append("")
        lines.append("🔴 <b>Упали:</b>")
        for j in failed[:15]:
            err = (j.error_message or "").splitlines()[0][:80] if j.error_message else "?"
            lines.append(
                f"  • #{j.id} {_client_label(j.client)}\n"
                f"    <code>{escape(err)}</code>"
            )
        lines.append("")
        lines.append("Детали: <code>/job &lt;id&gt;</code>")

    await answer_html(message, "\n".join(lines))


# ──────────────────────────────────────────────────────────────────
# /active — текущие RUNNING / QUEUED
# ──────────────────────────────────────────────────────────────────


@router.message(Command("active"))
async def cmd_active(message: Message) -> None:
    async with get_session() as session:
        result = await session.execute(
            select(ClientSyncJob)
            .options(selectinload(ClientSyncJob.client))
            .where(
                ClientSyncJob.status.in_([
                    SyncJobStatus.RUNNING,
                    SyncJobStatus.QUEUED,
                    SyncJobStatus.RATE_LIMITED,
                ])
            )
            .order_by(desc(ClientSyncJob.started_at))
            .limit(50)
        )
        jobs = result.scalars().all()

    if not jobs:
        await message.answer("✅ Сейчас ничего не выполняется и в очереди пусто.")
        return

    lines = [f"🔵 <b>Активные job ({len(jobs)})</b>", ""]
    for j in jobs:
        s = getattr(j.status, "value", str(j.status))
        dur = _format_duration(j.started_at, None) if j.started_at else "—"
        type_label = getattr(j.job_type, "value", str(j.job_type))
        lines.append(
            f"{_status_icon(s)} #{j.id} {_client_label(j.client)} "
            f"({type_label}, {dur})"
        )
    await answer_html(message, "\n".join(lines))


# ──────────────────────────────────────────────────────────────────
# /last_runs — последние 10 завершённых
# ──────────────────────────────────────────────────────────────────


@router.message(Command("last_runs"))
async def cmd_last_runs(message: Message) -> None:
    async with get_session() as session:
        result = await session.execute(
            select(ClientSyncJob)
            .options(selectinload(ClientSyncJob.client))
            .where(
                ClientSyncJob.status.in_([
                    SyncJobStatus.COMPLETED,
                    SyncJobStatus.FAILED,
                    SyncJobStatus.CANCELED,
                ])
            )
            .order_by(desc(ClientSyncJob.finished_at))
            .limit(10)
        )
        jobs = result.scalars().all()

    if not jobs:
        await message.answer("Нет завершённых job в истории.")
        return

    lines = [f"📜 <b>Последние {len(jobs)} завершённых</b>", ""]
    for j in jobs:
        s = getattr(j.status, "value", str(j.status))
        dur = _format_duration(j.started_at, j.finished_at)
        finished = _format_dt(j.finished_at)
        lines.append(
            f"{_status_icon(s)} #{j.id} {_client_label(j.client)} "
            f"— {dur} (закончен {finished})"
        )
    await answer_html(message, "\n".join(lines))


# ──────────────────────────────────────────────────────────────────
# /job <id> — детали + Retry
# ──────────────────────────────────────────────────────────────────


@router.message(Command("job"))
async def cmd_job(message: Message) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: <code>/job &lt;id&gt;</code>", parse_mode="HTML")
        return
    try:
        job_id = positive_id(parts[1].strip())
    except ValueError:
        await message.answer("ID должен быть числом.")
        return

    async with get_session() as session:
        result = await session.execute(
            select(ClientSyncJob)
            .options(selectinload(ClientSyncJob.client))
            .where(ClientSyncJob.id == job_id)
        )
        job = result.scalar_one_or_none()
    if job is None:
        await message.answer(f"Job #{job_id} не найден.")
        return

    s = getattr(job.status, "value", str(job.status))
    job_type = getattr(job.job_type, "value", str(job.job_type))
    dur = _format_duration(job.started_at, job.finished_at)

    lines = [
        f"{_status_icon(s)} <b>Job #{job.id}</b>",
        "",
        f"Клиент: {_client_label(job.client)}",
        f"Тип: <code>{escape(job_type)}</code>",
        f"Статус: <b>{escape(s)}</b>",
        f"Worker: <code>{escape(str(job.worker_id or '—'))}</code>",
        f"Создан: {_format_dt(job.created_at)} МСК",
        f"Старт: {_format_dt(job.started_at)} МСК",
        f"Финиш: {_format_dt(job.finished_at)} МСК",
        f"Длительность: {dur}",
        f"Попыток: {job.attempt_count}",
    ]

    if job.target_date_from or job.target_date_to:
        lines.append(
            f"Период: {job.target_date_from or '—'} → {job.target_date_to or '—'}"
        )
    if job.error_message:
        err = job.error_message[:1000]
        lines.append("")
        lines.append("<b>Ошибка:</b>")
        lines.append(f"<pre>{escape(err)}</pre>")
    if job.summary_json:
        import json as _json
        sm = _json.dumps(job.summary_json, ensure_ascii=False, indent=2)[:1500]
        lines.append("")
        lines.append("<b>Summary:</b>")
        lines.append(f"<pre>{escape(sm)}</pre>")

    keyboard: InlineKeyboardMarkup | None = None
    if s == "failed" and job.client and job.client.legacy_telegram_id:
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(
                    text="Запустить обновление кабинета",
                    callback_data=f"retry:{job.id}",
                )
            ]]
        )

    await answer_html(message,
        "\n".join(lines),
        reply_markup=keyboard,
    )


# ──────────────────────────────────────────────────────────────────
# Retry callback
# ──────────────────────────────────────────────────────────────────


@router.callback_query(F.data.startswith("retry:"))
async def cb_retry(callback: CallbackQuery, backend_service: BackendService) -> None:
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Битый callback")
        return
    try:
        job_id = positive_id(parts[1])
    except ValueError:
        await callback.answer("Битый callback")
        return

    async with get_session() as session:
        result = await session.execute(
            select(ClientSyncJob)
            .options(selectinload(ClientSyncJob.client))
            .where(ClientSyncJob.id == job_id)
        )
        job = result.scalar_one_or_none()

    if job is None:
        await callback.answer("Job не найден")
        return
    if job.status != SyncJobStatus.FAILED:
        await callback.answer("Задача уже не в статусе failed. Обновите /job.")
        return
    if callback.message is None:
        await callback.answer("Откройте /job заново.")
        return
    client = job.client
    if client is None or not client.legacy_telegram_id:
        await callback.answer("У клиента нет telegram_id для retry")
        return

    async with get_session() as session:
        active = (await session.execute(select(func.count()).select_from(ClientSyncJob).where(
            ClientSyncJob.client_id == client.id,
            ClientSyncJob.status.in_([SyncJobStatus.RUNNING, SyncJobStatus.QUEUED, SyncJobStatus.RATE_LIMITED]),
        ))).scalar()
    if active:
        await callback.answer("У кабинета уже есть активная задача. Проверьте /active.")
        return

    await callback.answer("⏳ Отправляю запрос воркеру…")
    res = await backend_service.trigger_update(telegram_id=int(client.legacy_telegram_id), client_id=client.id)
    if res.success:
        msg = f"✅ Retry запрошен для {_client_label(client)}: {escape(res.message)}"
    else:
        msg = f"❌ Retry не удался: {escape(res.message)}"
    await callback.message.answer(msg, parse_mode="HTML")
    if res.success:
        await callback.message.edit_reply_markup(reply_markup=None)
    logger.info(f"retry triggered for job #{job.id} by user={callback.from_user.id}")
