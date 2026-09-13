from __future__ import annotations

from datetime import datetime, timezone

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy import select

from database.models import AdminContact, AdminContactPlatform
from database.session import get_session
from config import settings

router = Router(name="start")


HELP_TEXT = (
    "<b>Admin bot команды</b>\n\n"
    "<u>Клиенты:</u>\n"
    "<code>/clients</code> — Telegram-аккаунты и количество кабинетов\n"
    "<code>/cabinets</code> — кабинеты WB, владельцы и таблицы\n"
    "<code>/find_user &lt;username&gt;</code> — найти telegram_id\n"
    "<code>/export_clients</code> — CSV Telegram-аккаунтов\n"
    "<code>/grant_free &lt;telegram_id&gt; [days]</code> — выдать подписку\n"
    "<code>/create_sheet &lt;telegram_id&gt; &lt;wb_api_key&gt;</code> — создать таблицу\n"
    "<code>/trigger &lt;telegram_id&gt; [client_id]</code> — обновить кабинет (ID в /cabinets)\n\n"
    "<u>Sync-jobs (ночные обновления):</u>\n"
    "<code>/jobs</code> — сводка ночных job за сутки\n"
    "<code>/active</code> — что выполняется прямо сейчас\n"
    "<code>/last_runs</code> — 10 последних завершённых\n"
    "<code>/job &lt;id&gt;</code> — детали; для упавших можно запустить новое обновление кабинета\n\n"
    "<u>Алёрты и здоровье:</u>\n"
    "<code>/health</code> — статусы worker и сервисов\n"
    "<code>/grafana</code> — открыть мониторинг\n"
    "<code>/events</code> — последние админ-события\n"
    "<code>/summary</code> — сводка за сутки сейчас\n"
    "<code>/snoozes</code> — список замьюченных типов алёртов\n"
    "<code>/unsnooze &lt;event_type&gt;</code> — снять snooze\n"
)


async def _upsert_admin_contact(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    async with get_session() as session:
        contact = (
            await session.execute(
                select(AdminContact).where(
                    AdminContact.platform == AdminContactPlatform.TELEGRAM,
                    AdminContact.platform_user_id == str(user.id),
                )
            )
        ).scalar_one_or_none()
        if contact is None:
            contact = AdminContact(
                platform=AdminContactPlatform.TELEGRAM,
                platform_user_id=str(user.id),
            )
            session.add(contact)
        contact.platform_username = user.username
        contact.display_name = user.full_name
        contact.chat_id = str(user.id)
        contact.is_active = True
        contact.last_seen_at = datetime.now(tz=timezone.utc)


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await _upsert_admin_contact(message)
    await message.answer(
        "Админ-бот подключён.\n\n" + HELP_TEXT,
        parse_mode="HTML",
        reply_markup=monitoring_keyboard(),
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await _upsert_admin_contact(message)
    await message.answer(HELP_TEXT, parse_mode="HTML", reply_markup=monitoring_keyboard())


def monitoring_keyboard() -> InlineKeyboardMarkup | None:
    if not settings.grafana_url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Открыть Grafana", url=settings.grafana_url),
    ]])


@router.message(Command("grafana"))
async def cmd_grafana(message: Message) -> None:
    keyboard = monitoring_keyboard()
    await message.answer(
        "Мониторинг серверов и ботов. Для входа нужен отдельный аккаунт Grafana."
        if keyboard else "Ссылка на Grafana пока не настроена.",
        reply_markup=keyboard,
    )
