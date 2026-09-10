"""
WB Statistics API key input handler.

The user enters this state after a successful payment.
The handler validates, encrypts, and sends the key to the backend service,
then saves the returned Google Sheet URL.

FSM state: KeyInputStates.waiting_for_key
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, ReplyKeyboardRemove
from loguru import logger

from config import settings
from database.models import User
from database.session import get_session
from keyboards.inline import main_menu_kb, sheet_kb
from keyboards.reply import cancel_kb
from services.backend_service import BackendService
from services.delayed_notifications import schedule_sheet_ready_notification
from utils.encryption import encrypt_key
from utils.validators import is_valid_wb_api_key

router = Router(name="key_input")
_backend = BackendService()


class KeyInputStates(StatesGroup):
    waiting_for_key = State()


def wb_key_prompt_text(*, replacing: bool = False) -> str:
    if replacing:
        return (
            "🔑 <b>Отправьте новый Statistics API-ключ Wildberries</b>\n\n"
            "Мы заменим старый ключ, таблицу не удалим, а обновления продолжатся с новыми данными.\n\n"
            "⚠️ Используйте ключ <b>только со статистикой</b> (read-only).\n\n"
            "Для отмены нажмите кнопку ниже."
        )
    return (
        "Теперь отправьте ваш <b>Statistics API-ключ Wildberries</b>.\n\n"
        "⚠️ <b>Важно:</b> используйте ключ <b>только со статистикой</b> "
        "(read-only). Это защищает ваш магазин от несанкционированного доступа.\n\n"
        "Для отмены нажмите кнопку ниже."
        if settings.is_free_mode else
        "✅ <b>Оплата подтверждена!</b>\n\n"
        "Теперь отправьте ваш <b>Statistics API-ключ Wildberries</b>.\n\n"
        "⚠️ <b>Важно:</b> используйте ключ <b>только со статистикой</b> "
        "(read-only). Это защищает ваш магазин от несанкционированного доступа.\n\n"
        "Для отмены нажмите кнопку ниже."
    )


# ── Entry point: trigger from payment handler ─────────────────────────────────
# The payment handlers send a message asking for the key; the user's reply
# lands here via the FSM state filter below.


@router.message(StateFilter(KeyInputStates.waiting_for_key), F.text == "❌ Отмена")
async def cancel_key_input(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "Ввод отменён. Вы можете отправить ключ позже через меню.",
        reply_markup=ReplyKeyboardRemove(),
    )
    await message.answer("Главное меню:", reply_markup=main_menu_kb())


@router.message(StateFilter(KeyInputStates.waiting_for_key), F.text)
async def handle_wb_key(
    message: Message,
    state: FSMContext,
    has_active_subscription: bool,
) -> None:
    """Receive, validate, encrypt and forward the WB API key."""
    if not settings.is_free_mode and not has_active_subscription:
        await message.answer(
            "⚠️ У вас нет активной подписки. Пожалуйста, оплатите подписку сначала.",
            reply_markup=main_menu_kb(),
        )
        await state.clear()
        return

    raw_key: str = message.text.strip()  # type: ignore[union-attr]
    user_id: int = message.from_user.id  # type: ignore[union-attr]
    tg_user = message.from_user
    display_name = " ".join(
        part for part in [tg_user.first_name, tg_user.last_name] if part
    ).strip() or tg_user.username or str(user_id)

    # ── 1. Validate format ────────────────────────────────────────────────────
    if not is_valid_wb_api_key(raw_key):
        await message.answer(
            "❌ <b>Неверный формат ключа.</b>\n\n"
            "Ключ Statistics API Wildberries выглядит как JWT-токен:\n"
            "<code>eyJhbGci...xxx.yyy.zzz</code>\n\n"
            "Убедитесь, что вы скопировали ключ целиком и попробуйте снова.\n"
            "Или нажмите «❌ Отмена» для отмены.",
            reply_markup=cancel_kb(),
            parse_mode="HTML",
        )
        return

    # ── 2. Encrypt the key ────────────────────────────────────────────────────
    try:
        encrypted = encrypt_key(raw_key)
    except Exception as exc:
        logger.error(f"Encryption failed for user_id={user_id}: {exc}")
        await message.answer(
            "❌ Внутренняя ошибка при шифровании ключа. Попробуйте позже.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    # Delete the message containing the key so it's not visible in history
    try:
        await message.delete()
    except Exception:
        pass  # Ignore if we don't have delete permission

    await message.answer(
        (
            "⏳ Ключ получен! Создаём вашу аналитическую таблицу…\n"
            "(Ссылку пришлём после загрузки воронки продаж за 30 дней)"
        ),
        reply_markup=ReplyKeyboardRemove(),
    )

    # ── 3. Send to backend ────────────────────────────────────────────────────
    result = await _backend.create_sheet(
        user_id=user_id,
        encrypted_wb_key=encrypted,
        platform_username=tg_user.username,
        display_name=display_name,
    )

    if not result.success:
        logger.error(
            f"Backend failed to create sheet for user_id={user_id}: {result.error}"
        )
        raw_error = result.error or "неизвестная ошибка"
        lower_error = raw_error.lower()
        if "storage quota" in lower_error or "quota has been exceeded" in lower_error:
            user_error = (
                "На стороне Google Drive закончилась квота для создания новых таблиц. "
                "Мы уже знаем об этой проблеме. Попробуйте позже или напишите в поддержку."
            )
        else:
            user_error = escape(raw_error)
        await message.answer(
            "❌ <b>Не удалось создать таблицу.</b>\n\n"
            f"Причина: {user_error}\n\n"
            "Пожалуйста, обратитесь в поддержку или попробуйте снова позже.",
            reply_markup=main_menu_kb(),
            parse_mode="HTML",
        )
        await state.clear()
        return

    # ── 4. Persist encrypted key + sheet URL ──────────────────────────────────
    async with get_session() as session:
        user: User | None = await session.get(User, user_id)
        if user:
            user.wb_api_key_encrypted = encrypted
            if result.sheet_url:
                user.sheet_url = result.sheet_url

    logger.info(f"Sheet provisioning started for user_id={user_id}")

    await state.clear()
    if settings.is_free_mode and result.existing_sheet and result.sheet_url:
        await message.answer(
            (
                "✅ <b>Ключ обновлён</b>\n\n"
                "Мы сохранили вашу текущую таблицу и запустили обновление с новым ключом.\n"
                "Если догрузка была остановлена, она продолжится автоматически."
            ),
            reply_markup=sheet_kb(result.sheet_url or ""),
            parse_mode="HTML",
        )
        return

    if settings.is_free_mode:
        await schedule_sheet_ready_notification(
            user_id=user_id,
            sheet_url=result.sheet_url or "",
            due_at=datetime.now(timezone.utc) + timedelta(hours=8),
        )

    await message.answer(
        (
            "⏳ <b>Таблица создаётся</b>\n\n"
            "Ссылку пришлём автоматически через 8 часов с момента отправки ключа.\n\n"
            "После этого таблица будет догружаться автоматически и пересобираться примерно раз в час."
            if settings.is_free_mode else
            "🎉 <b>Ваша аналитическая таблица готова!</b>\n\n"
            "Данные обновляются каждый день автоматически.\n"
            "Уже сегодня вы увидите AI-рекомендации по вашему магазину. 📊"
        ),
        reply_markup=main_menu_kb() if settings.is_free_mode else sheet_kb(result.sheet_url or ""),
        parse_mode="HTML",
    )


# ── Helper: set FSM state from outside (called after payment activation) ──────

async def request_wb_key(user_id: int, bot, state_storage) -> None:
    """
    Prompt the user to send their WB API key.
    Called programmatically after a payment webhook confirms success.
    """
    from aiogram.fsm.storage.base import StorageKey

    key = StorageKey(bot_id=bot.id, chat_id=user_id, user_id=user_id)
    await state_storage.set_state(key, KeyInputStates.waiting_for_key)

    await bot.send_message(
        chat_id=user_id,
        text=wb_key_prompt_text(),
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
