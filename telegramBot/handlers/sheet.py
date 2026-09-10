"""
/my_sheet command and «Моя таблица» callback handler.

Shows the user their Google Sheet link if they have an active subscription.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import settings
from database.models import Subscription, User
from handlers.key_input import KeyInputStates, wb_key_prompt_text
from keyboards.inline import back_to_main_kb, renew_kb, sheet_kb
from keyboards.reply import cancel_kb
from services.backend_service import BackendService

router = Router(name="sheet")
_backend = BackendService()


# ── /my_sheet command ─────────────────────────────────────────────────────────


@router.message(Command("my_sheet"))
async def cmd_my_sheet(
    message: Message,
    state: FSMContext,
    db_user: User,
    has_active_subscription: bool,
    subscription: Subscription | None,
) -> None:
    await _reply_with_sheet(
        message,
        state,
        db_user,
        has_active_subscription,
        subscription,
    )


@router.message(Command("change_key"))
async def cmd_change_key(message: Message, state: FSMContext) -> None:
    await _prompt_key_replacement(message, state)


# ── «Моя таблица» callback ────────────────────────────────────────────────────


@router.callback_query(F.data == "my_sheet")
async def cb_my_sheet(
    call: CallbackQuery,
    state: FSMContext,
    db_user: User,
    has_active_subscription: bool,
    subscription: Subscription | None,
) -> None:
    await call.answer()
    await _reply_with_sheet(
        call.message,  # type: ignore[arg-type]
        state,
        db_user,
        has_active_subscription,
        subscription,
        edit=True,
    )


@router.callback_query(F.data == "change_wb_key")
async def cb_change_wb_key(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await _prompt_key_replacement(call.message, state)  # type: ignore[arg-type]


# ── Shared logic ──────────────────────────────────────────────────────────────


async def _reply_with_sheet(
    target: Message,
    state: FSMContext,
    db_user: User,
    has_active_subscription: bool,
    subscription: Subscription | None,
    *,
    edit: bool = False,
) -> None:
    """Send (or edit) the appropriate message depending on subscription state."""
    send = target.edit_text if edit else target.answer  # type: ignore[attr-defined]
    answer = target.answer
    status = await _backend.get_sheet_status(db_user.telegram_id)

    if not settings.is_free_mode and not has_active_subscription:
        expires_info = ""
        if subscription is not None:
            # Subscription exists but is expired
            expires_info = (
                f"\n\nВаша подписка истекла. Продлите её, чтобы снова "
                f"получить доступ к таблице."
            )

        await send(
            "⚠️ <b>Активная подписка не найдена.</b>" + expires_info,
            reply_markup=renew_kb(),
            parse_mode="HTML",
        )
        return

    if status.success and status.needs_key_refresh:
        await state.set_state(KeyInputStates.waiting_for_key)
        await answer(
            (
                "🔑 <b>Нужно обновить API-ключ Wildberries</b>\n\n"
                "Старый ключ больше не подходит: он мог истечь, быть отозван или потерять нужные права.\n"
                "Текущая таблица сохранена, но обновления временно остановлены.\n\n"
                + wb_key_prompt_text(replacing=True)
            ),
            reply_markup=cancel_kb(),
            parse_mode="HTML",
        )
        return

    if settings.is_free_mode and status.success and status.spreadsheet_id and not status.share_ready:
        await send(
            (
                "⏳ <b>Таблица ещё догружается</b>\n\n"
                "Ссылку пришлём автоматически через 8 часов с момента отправки ключа."
            ),
            reply_markup=back_to_main_kb(),
            parse_mode="HTML",
        )
        return

    if not db_user.sheet_url:
        if status.success and status.share_ready and status.sheet_url:
            db_user.sheet_url = status.sheet_url
            await send(
                (
                    "📊 <b>Ваша аналитическая таблица</b>\n\n"
                    "Нажмите кнопку ниже, чтобы открыть таблицу.\n\n"
                    "После первого открытия один раз нажмите:\n"
                    "«Prime seller» → «Включить таблицу».\n"
                    "Подробная инструкция доступна по кнопке ниже."
                ),
                reply_markup=sheet_kb(status.sheet_url),
                parse_mode="HTML",
            )
            return
        if status.success and status.spreadsheet_id and not status.share_ready:
            await send(
                (
                    "⏳ <b>Таблица ещё догружается</b>\n\n"
                    "Ссылку пришлём автоматически через 8 часов с момента отправки ключа."
                ),
                reply_markup=back_to_main_kb(),
                parse_mode="HTML",
            )
            return
        await state.set_state(KeyInputStates.waiting_for_key)
        prompt_text = (
            "📊 Таблица ещё не создана.\n\n"
            "Пожалуйста, отправьте ваш <b>Statistics API-ключ Wildberries</b>, "
            "чтобы мы создали вашу таблицу."
            if settings.is_free_mode else
            "📊 Подписка активна, но таблица ещё не создана.\n\n"
            "Пожалуйста, отправьте ваш <b>Statistics API-ключ Wildberries</b>, "
            "чтобы мы создали вашу таблицу."
        )
        if edit:
            await answer(
                prompt_text,
                reply_markup=cancel_kb(),
                parse_mode="HTML",
            )
            return

        await send(
            (
                prompt_text
            ),
            reply_markup=cancel_kb(),
            parse_mode="HTML",
        )
        return

    if status.success and status.sheet_url:
        db_user.sheet_url = status.sheet_url

    if settings.is_free_mode:
        await send(
            (
                "📊 <b>Ваша аналитическая таблица</b>\n\n"
                "Нажмите кнопку ниже, чтобы открыть таблицу.\n\n"
                "После первого открытия один раз нажмите:\n"
                "«Prime seller» → «Включить таблицу».\n"
                "Подробная инструкция доступна по кнопке ниже."
            ),
            reply_markup=sheet_kb(db_user.sheet_url),
            parse_mode="HTML",
        )
        return

    assert subscription is not None
    expires_str = (
        subscription.expires_at.strftime("%d.%m.%Y")
        if subscription.expires_at
        else "—"
    )

    await send(
        (
            f"📊 <b>Ваша аналитическая таблица</b>\n\n"
            f"✅ Подписка активна до: <b>{expires_str}</b>\n\n"
            f"Нажмите кнопку ниже, чтобы открыть таблицу:"
        ),
        reply_markup=sheet_kb(db_user.sheet_url),
        parse_mode="HTML",
    )


async def _prompt_key_replacement(target: Message, state: FSMContext) -> None:
    await state.set_state(KeyInputStates.waiting_for_key)
    await target.answer(
        wb_key_prompt_text(replacing=True),
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
