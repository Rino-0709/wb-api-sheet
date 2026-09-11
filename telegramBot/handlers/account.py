"""Free-service account deletion flow."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from loguru import logger
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from database.models import ClientAccount, DelayedNotification, User
from keyboards.inline import (
    back_to_main_kb,
    delete_account_confirmation_kb,
    restart_after_delete_kb,
)
from services.backend_service import BackendService
from utils import safe_edit_callback_text

router = Router(name="account")
_backend = BackendService()

DELETE_WARNING_TEXT = (
    "⚠️ <b>Удалить аккаунт и все данные?</b>\n\n"
    "Будут безвозвратно удалены:\n"
    "• API-ключи Wildberries и подключения ко всем кабинетам\n"
    "• все загруженные отчёты и ручные данные\n"
    "• все Google Таблицы ваших кабинетов, созданные сервисом\n"
    "• профиль в бесплатном боте\n\n"
    "Ночные обновления остановятся. Восстановить эти данные после удаления "
    "будет нельзя.\n\n"
    "<b>Сначала скачайте таблицы, если хотите сохранить копию.</b>"
)


class AccountDeletionStates(StatesGroup):
    confirming = State()


async def _show_delete_confirmation(
    target: Message,
    state: FSMContext,
) -> None:
    if not settings.is_free_mode:
        await target.answer(
            "Удаление через эту кнопку доступно только в бесплатном сервисе.",
            reply_markup=back_to_main_kb(),
        )
        return
    await state.set_state(AccountDeletionStates.confirming)
    await target.answer(
        DELETE_WARNING_TEXT,
        reply_markup=delete_account_confirmation_kb(),
        parse_mode="HTML",
    )


@router.message(Command("delete_account"))
async def cmd_delete_account(message: Message, state: FSMContext) -> None:
    await _show_delete_confirmation(message, state)


@router.callback_query(F.data == "delete_account")
async def cb_delete_account(call: CallbackQuery, state: FSMContext) -> None:
    if not settings.is_free_mode:
        await call.answer("Недоступно", show_alert=True)
        return
    await call.answer()
    await state.set_state(AccountDeletionStates.confirming)
    await safe_edit_callback_text(
        call,
        DELETE_WARNING_TEXT,
        reply_markup=delete_account_confirmation_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "confirm_delete_account")
async def cb_confirm_delete_account(
    call: CallbackQuery,
    state: FSMContext,
    db_user: User,
    db_client: ClientAccount,
    db_session: AsyncSession,
) -> None:
    if not settings.is_free_mode:
        await call.answer("Недоступно", show_alert=True)
        return
    if call.from_user is None:
        await call.answer("Не удалось определить пользователя", show_alert=True)
        return
    if await state.get_state() != AccountDeletionStates.confirming.state:
        await call.answer(
            "Сначала откройте экран подтверждения удаления.",
            show_alert=True,
        )
        return

    await call.answer("Удаляем аккаунт и данные…")
    result = await _backend.delete_account(call.from_user.id)
    if not result.success:
        logger.error(
            f"Account deletion failed for user_id={call.from_user.id}: {result.error}"
        )
        await safe_edit_callback_text(
            call,
            (
                "❌ <b>Не удалось завершить удаление.</b>\n\n"
                "Доступ к обновлениям уже мог быть остановлен. Попробуйте ещё раз "
                "через несколько минут или напишите в поддержку."
            ),
            reply_markup=delete_account_confirmation_kb(),
            parse_mode="HTML",
        )
        return

    await state.clear()
    await db_session.execute(
        delete(DelayedNotification).where(
            DelayedNotification.user_id == call.from_user.id
        )
    )
    await db_session.delete(db_client)
    await db_session.delete(db_user)
    await db_session.commit()
    await safe_edit_callback_text(
        call,
        (
            "✅ <b>Аккаунт и данные удалены.</b>\n\n"
            "Подключение к Wildberries отключено, ночные обновления остановлены, "
            "данные сервиса и все Google Таблицы кабинетов удалены.\n\n"
            "Если захотите вернуться, можно начать заново с новым API-ключом."
        ),
        reply_markup=restart_after_delete_kb(),
        parse_mode="HTML",
    )
