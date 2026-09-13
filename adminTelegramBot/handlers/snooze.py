"""Snooze handler — обработка inline-кнопок «🔕 N» под алёртами.

Также предоставляет команды:
  /snoozes  — показать активные snooze
  /unsnooze <event_type>  — снять snooze принудительно
  /summary  — попросить сводку прямо сейчас
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from loguru import logger
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models import AdminAlertSnooze, AdminEventType
from utils.messages import answer_html
from database.session import get_session


router = Router(name="snooze")


def _format_duration(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} мин"
    if minutes % (24 * 60) == 0:
        d = minutes // (24 * 60)
        return f"{d} сут"
    if minutes % 60 == 0:
        return f"{minutes // 60} ч"
    return f"{minutes} мин"


@router.callback_query(F.data.startswith("snooze:"))
async def cb_snooze(callback: CallbackQuery) -> None:
    data = (callback.data or "").split(":", 2)
    if len(data) != 3:
        await callback.answer("Битый callback")
        return
    _, event_type, minutes_str = data
    if event_type not in {value.value for value in AdminEventType}:
        await callback.answer("Неизвестный тип события")
        return
    try:
        minutes = int(minutes_str)
    except ValueError:
        await callback.answer("Битый callback")
        return
    if minutes <= 0 or minutes > 7 * 24 * 60:
        await callback.answer("Минуты вне диапазона")
        return

    until = datetime.now(tz=timezone.utc) + timedelta(minutes=minutes)
    user_id = callback.from_user.id if callback.from_user else None

    async with get_session() as session:
        stmt = (
            pg_insert(AdminAlertSnooze)
            .values(
                event_type=event_type,
                snoozed_until=until,
                snoozed_by=user_id,
            )
            .on_conflict_do_update(
                index_elements=[AdminAlertSnooze.event_type],
                set_={
                    "snoozed_until": until,
                    "snoozed_by": user_id,
                    "updated_at": datetime.now(tz=timezone.utc),
                },
            )
        )
        await session.execute(stmt)
        await session.commit()

    logger.info(
        f"snooze set: event_type={event_type} for {minutes}min by user={user_id}"
    )

    until_msk = until.astimezone(timezone(timedelta(hours=3))).strftime("%H:%M %d.%m")
    await callback.answer(
        f"🔕 «{event_type}» замьючен на {_format_duration(minutes)} (до {until_msk} МСК)",
        show_alert=False,
    )


@router.message(Command("snoozes"))
async def cmd_snoozes(message: Message) -> None:
    """Показать список активных snooze."""
    now = datetime.now(tz=timezone.utc)
    msk = timezone(timedelta(hours=3))
    async with get_session() as session:
        rows = (
            await session.execute(
                select(AdminAlertSnooze)
                .where(AdminAlertSnooze.snoozed_until > now)
                .order_by(AdminAlertSnooze.snoozed_until.asc())
            )
        ).scalars().all()
    if not rows:
        await message.answer("Активных snooze нет.")
        return
    lines = ["🔕 <b>Активные snooze:</b>", ""]
    for row in rows:
        until_str = row.snoozed_until.astimezone(msk).strftime("%H:%M %d.%m")
        lines.append(f"  • <code>{escape(row.event_type)}</code> — до {escape(until_str)} МСК")
    lines.append("")
    lines.append("Снять: <code>/unsnooze &lt;event_type&gt;</code>")
    await answer_html(message, "\n".join(lines))


@router.message(Command("unsnooze"))
async def cmd_unsnooze(message: Message) -> None:
    """Снять snooze для указанного типа: /unsnooze auth_token_failed"""
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: <code>/unsnooze &lt;event_type&gt;</code>", parse_mode="HTML")
        return
    event_type = parts[1].strip()
    async with get_session() as session:
        result = await session.execute(
            delete(AdminAlertSnooze).where(
                AdminAlertSnooze.event_type == event_type
            )
        )
        await session.commit()
    if result.rowcount:
        await message.answer(f"✅ Snooze для <code>{escape(event_type)}</code> снят.", parse_mode="HTML")
    else:
        await message.answer(f"Не было активного snooze для <code>{escape(event_type)}</code>.", parse_mode="HTML")


@router.message(Command("summary"))
async def cmd_summary(message: Message) -> None:
    """Запросить сводку прямо сейчас (без ожидания 09:00)."""
    from services.daily_summary import _build_summary_text

    bot = message.bot
    if bot is None:
        return
    await message.answer("⏳ Собираю сводку...")
    await answer_html(message, await _build_summary_text())
