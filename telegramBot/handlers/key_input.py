"""
WB Statistics API key input handler.

The user enters this state after a successful payment.
The handler validates, encrypts, and sends the key to the backend service,
then saves the returned Google Sheet URL.

FSM state: KeyInputStates.waiting_for_key
"""

from __future__ import annotations

from html import escape
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, ReplyKeyboardRemove
from loguru import logger

from config import settings
from keyboards.inline import main_menu_kb, sheet_kb
from keyboards.reply import cancel_kb
from services.backend_service import BackendService
from utils.encryption import encrypt_key
from utils.validators import is_valid_wb_api_key

router = Router(name="key_input")
_backend = BackendService()


class KeyInputStates(StatesGroup):
    waiting_for_name = State()
    waiting_for_key = State()


def wb_key_prompt_text(*, replacing: bool = False) -> str:
    prefix = (
        "Отправьте новый ключ <b>того же кабинета WB</b>. Ключ другого продавца не будет сохранён.\n\n"
        if replacing else "Отправьте API-ключ Wildberries для этого кабинета.\n\n"
    )
    return prefix + (
        "Используйте ключ с доступом только на чтение к категориям, нужным для отчётов: "
        "Статистика, Аналитика, Продвижение, Контент, Вопросы и отзывы, Финансы.\n"
        "Без нужных прав соответствующие данные не загрузятся.\n\n"
        "Для отмены нажмите кнопку ниже."
    )


@router.message(StateFilter(KeyInputStates.waiting_for_name), F.text == "❌ Отмена")
async def cancel_name_input(message: Message, state: FSMContext):
    await cancel_key_input(message, state)


@router.message(StateFilter(KeyInputStates.waiting_for_name), F.text)
async def handle_cabinet_name(message: Message, state: FSMContext):
    name = " ".join(message.text.split())
    if not name or len(name) > 100:
        await message.answer("Введите название от 1 до 100 символов.", reply_markup=cancel_kb())
        return
    await state.update_data(cabinet_name=name, cabinet_id=None)
    await state.set_state(KeyInputStates.waiting_for_key)
    await message.answer(wb_key_prompt_text(), reply_markup=cancel_kb(), parse_mode="HTML")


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

    data = await state.get_data()
    if not data.get("cabinet_name") and not data.get("cabinet_id"):
        await state.set_state(KeyInputStates.waiting_for_name)
        await message.answer("Сначала введите название кабинета.", reply_markup=cancel_kb())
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
            "Проверяем новый ключ выбранного кабинета. Текущая таблица будет сохранена."
            if data.get("cabinet_id") else
            "Ключ получен. Проверяем кабинет и создаём таблицу.\n"
            "Загрузим историю за 90 дней и пришлём ссылку после заполнения таблицы."
        ),
        reply_markup=ReplyKeyboardRemove(),
    )

    # ── 3. Send to backend ────────────────────────────────────────────────────
    result = await _backend.create_sheet(
        user_id=user_id,
        encrypted_wb_key=encrypted,
        platform_username=tg_user.username,
        display_name=display_name,
        cabinet_name=data.get("cabinet_name") or "",
        cabinet_id=data.get("cabinet_id"),
        key_received_at=message.date.isoformat(),
    )

    if not result.success:
        if getattr(result, "error_code", None) in {"WB_IDENTITY_RATE_LIMITED", "WB_IDENTITY_UNAVAILABLE"}:
            retry_text = "Попробуйте позже."
            try:
                retry_at = datetime.fromisoformat(result.retry_at)
                if retry_at.tzinfo is not None:
                    # Round up to a minute so the displayed retry is never too early.
                    retry_at = retry_at.astimezone(timezone(timedelta(hours=3)))
                    if retry_at.second or retry_at.microsecond:
                        retry_at = (retry_at + timedelta(minutes=1)).replace(second=0, microsecond=0)
                    retry_text = "Повторите после " + retry_at.strftime("%d.%m.%Y в %H:%M") + " (МСК)."
            except (TypeError, ValueError, OverflowError):
                pass
            reason = (
                "Проверка кабинета временно отложена из-за ограничения частоты запросов WB."
                if result.error_code == "WB_IDENTITY_RATE_LIMITED"
                else "Сервис WB временно недоступен для проверки кабинета."
            )
            unchanged = "Старый ключ и таблица не изменены." if data.get("cabinet_id") else "Кабинет пока не добавлен."
            await state.clear()
            await message.answer(
                reason + "\n\n" + retry_text + "\n"
                "Это не означает, что ключ неверный. Перевыпускать его из-за этого сообщения не нужно.\n\n"
                + unchanged + " Позже повторите действие и отправьте тот же ключ. Автоматической повторной попытки нет.",
                reply_markup=main_menu_kb(),
            )
            return
        if getattr(result, "error_code", None) == "CABINET_ALREADY_CONNECTED":
            await state.clear()
            await message.answer(
                "Этот кабинет уже подключён к сервису. "
                "Для восстановления доступа или переноса обратитесь в поддержку.",
                reply_markup=main_menu_kb(),
            )
            return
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
            user_error = "Не удалось выполнить запрос. Попробуйте позже или обратитесь в поддержку."
        await message.answer(
            ("<b>Не удалось обновить ключ.</b>\n\n" if data.get("cabinet_id") else "<b>Не удалось создать таблицу.</b>\n\n")
            + f"Причина: {user_error}\n\n"
            "Пожалуйста, обратитесь в поддержку или попробуйте снова позже.",
            reply_markup=main_menu_kb(),
            parse_mode="HTML",
        )
        await state.clear()
        return

    await state.clear()
    name = escape(result.cabinet_name or data.get("cabinet_name") or "")
    if data.get("cabinet_id"):
        text = f"<b>{name}</b>\nКлюч обновлён. Таблица сохранена; срок выдачи ссылки не изменился."
    elif result.existing_sheet:
        text = f"<b>{name}</b>\nЭтот кабинет уже подключён. Повторная таблица не создана, ключ не изменён."
    else:
        text = (
            f"<b>{name}</b>\nКабинет добавлен. Загружаем историю за 90 дней.\n"
            "Ссылку пришлём, когда загрузка завершится и таблица будет заполнена."
        )
    await message.answer(
        text,
        reply_markup=sheet_kb(result.sheet_url, cabinet_id=result.cabinet_id) if result.sheet_url else main_menu_kb(),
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
