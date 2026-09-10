"""
Payment flow handlers.

Flow
----
subscribe callback
    → show subscription info + pay button
pay_now callback
    → create YooKassa payment → send confirmation URL to user
check_payment callback
    → poll YooKassa for current status → if succeeded activate subscription
cancel_payment callback
    → inform user and go back to main menu

Webhook (POST /webhook/yookassa)
    → called by YooKassa when payment.succeeded fires
    → activate subscription, notify user
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from loguru import logger
from sqlalchemy import select

from config import settings
from database.models import (
    AdminEventType,
    ClientStatus,
    Payment,
    PaymentState,
    PaymentStatus,
    Subscription,
    SubscriptionStatus,
    User,
)
from database.session import get_session
from keyboards.inline import main_menu_kb, payment_kb, renew_kb, subscribe_kb
from services.client_runtime import (
    ensure_telegram_client,
    mark_client_sheet_paused,
    upsert_client_payment,
    upsert_client_subscription,
)
from services.admin_events import create_admin_event
from services.yookassa_service import YooKassaService
from utils import safe_edit_callback_text

router = Router(name="payment")
_yookassa = YooKassaService()

SUBSCRIBE_INFO_TEXT = (
    "💳 <b>Подписка WB Statistic</b>\n\n"
    "📦 Тариф: <b>Базовый</b>\n"
    "💰 Стоимость: <b>2 000 ₽ / 30 дней</b>\n\n"
    "✅ Что входит:\n"
    "• Автоматическая выгрузка данных из Wildberries\n"
    "• Персональная Google Таблица\n"
    "• AI-рекомендации для роста продаж\n"
    "• Ежедневное обновление статистики\n\n"
    "🔄 Подписка продлевается автоматически каждые 30 дней.\n"
    "Вы можете отменить её в любое время через поддержку.\n\n"
    "Нажмите кнопку ниже, чтобы перейти к оплате:"
)


# ── Subscribe info ────────────────────────────────────────────────────────────


@router.callback_query(F.data == "subscribe")
async def cb_subscribe(call: CallbackQuery, has_active_subscription: bool) -> None:
    if has_active_subscription:
        await call.answer("У вас уже есть активная подписка! ✅", show_alert=True)
        return
    await safe_edit_callback_text(
        call,
        SUBSCRIBE_INFO_TEXT,
        reply_markup=subscribe_kb(),
        parse_mode="HTML",
    )


# ── Create payment ────────────────────────────────────────────────────────────


@router.callback_query(F.data == "pay_now")
async def cb_pay_now(call: CallbackQuery) -> None:
    """Create a YooKassa payment and send the confirmation link."""
    user_id: int = call.from_user.id  # type: ignore[union-attr]

    await call.answer("Создаём ссылку на оплату…")
    await safe_edit_callback_text(
        call,
        "⏳ Создаём счёт на оплату, подождите секунду…",
        parse_mode="HTML",
    )

    try:
        created = await _yookassa.create_payment(
            user_id=user_id,
            amount_rub=settings.subscription_price_rub,
        )
    except Exception as exc:
        logger.error(f"Failed to create YooKassa payment for user_id={user_id}: {exc}")
        await safe_edit_callback_text(
            call,
            "❌ Не удалось создать счёт. Попробуйте позже или обратитесь в поддержку.",
            reply_markup=main_menu_kb(),
        )
        return

    # Persist payment record in DB
    async with get_session() as session:
        display_name = " ".join(
            part for part in [call.from_user.first_name, call.from_user.last_name] if part  # type: ignore[union-attr]
        ).strip() or call.from_user.username or str(user_id)  # type: ignore[union-attr]
        client = await ensure_telegram_client(
            session,
            telegram_id=user_id,
            username=call.from_user.username,  # type: ignore[union-attr]
            display_name=display_name,
        )
        payment = Payment(
            user_id=user_id,
            yookassa_payment_id=created.payment_id,
            amount_rub=settings.subscription_price_rub,
            status=PaymentStatus.PENDING,
            confirmation_url=created.confirmation_url,
        )
        session.add(payment)
        await upsert_client_payment(
            session,
            client_id=client.id,
            provider_payment_id=created.payment_id,
            amount_rub=settings.subscription_price_rub,
            status=PaymentState.PENDING,
        )

    await safe_edit_callback_text(
        call,
        (
            "💳 <b>Счёт создан!</b>\n\n"
            f"Сумма: <b>{settings.subscription_price_rub} ₽</b>\n\n"
            "Нажмите кнопку ниже, чтобы оплатить. "
            "После оплаты нажмите «Проверить оплату»."
        ),
        reply_markup=payment_kb(created.confirmation_url),
        parse_mode="HTML",
    )


# ── Check payment status ──────────────────────────────────────────────────────


@router.callback_query(F.data == "check_payment")
async def cb_check_payment(call: CallbackQuery) -> None:
    """Poll YooKassa and activate the subscription if payment succeeded."""
    user_id: int = call.from_user.id  # type: ignore[union-attr]
    await call.answer("Проверяем статус оплаты…")

    async with get_session() as session:
        # Find the most recent pending payment for this user
        stmt = (
            select(Payment)
            .where(
                Payment.user_id == user_id,
                Payment.status == PaymentStatus.PENDING,
            )
            .order_by(Payment.created_at.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        db_payment: Payment | None = result.scalar_one_or_none()

        if db_payment is None:
            await call.answer("Активный счёт не найден.", show_alert=True)
            return

        try:
            info = await _yookassa.get_payment(db_payment.yookassa_payment_id)
        except Exception as exc:
            logger.error(
                f"Failed to fetch payment {db_payment.yookassa_payment_id}: {exc}"
            )
            await call.answer("Ошибка при проверке. Попробуйте позже.", show_alert=True)
            return

        if info.status == "succeeded":
            await _activate_subscription(
                session=session,
                user_id=user_id,
                db_payment=db_payment,
                payment_method_id=info.payment_method_id,
                username=call.from_user.username,  # type: ignore[union-attr]
                display_name=call.from_user.full_name,  # type: ignore[union-attr]
            )
            await safe_edit_callback_text(
                call,
                (
                    "✅ <b>Оплата прошла успешно!</b>\n\n"
                    "Теперь отправьте ваш <b>Statistics API-ключ Wildberries</b>.\n\n"
                    "⚠️ <b>Важно:</b> используйте ключ <b>только со статистикой</b> "
                    "(read-only). Это гарантирует безопасность вашего магазина."
                ),
                parse_mode="HTML",
            )
        elif info.status == "canceled":
            db_payment.status = PaymentStatus.CANCELED
            client = await ensure_telegram_client(
                session,
                telegram_id=user_id,
                username=call.from_user.username,  # type: ignore[union-attr]
                display_name=call.from_user.full_name,  # type: ignore[union-attr]
            )
            await upsert_client_payment(
                session,
                client_id=client.id,
                provider_payment_id=db_payment.yookassa_payment_id,
                amount_rub=db_payment.amount_rub,
                status=PaymentState.CANCELED,
                provider_payment_method_id=db_payment.yookassa_payment_method_id,
            )
            await safe_edit_callback_text(
                call,
                "❌ Платёж был отменён. Нажмите «Подписаться», чтобы попробовать снова.",
                reply_markup=main_menu_kb(),
            )
        else:
            await call.answer(
                "Оплата ещё не поступила. Попробуйте через минуту.",
                show_alert=True,
            )


# ── Cancel payment ────────────────────────────────────────────────────────────


@router.callback_query(F.data == "cancel_payment")
async def cb_cancel_payment(call: CallbackQuery) -> None:
    user_id: int = call.from_user.id  # type: ignore[union-attr]

    async with get_session() as session:
        stmt = (
            select(Payment)
            .where(Payment.user_id == user_id, Payment.status == PaymentStatus.PENDING)
            .order_by(Payment.created_at.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        db_payment: Payment | None = result.scalar_one_or_none()
        if db_payment:
            db_payment.status = PaymentStatus.CANCELED
            client = await ensure_telegram_client(
                session,
                telegram_id=user_id,
                username=call.from_user.username,  # type: ignore[union-attr]
                display_name=call.from_user.full_name,  # type: ignore[union-attr]
            )
            await upsert_client_payment(
                session,
                client_id=client.id,
                provider_payment_id=db_payment.yookassa_payment_id,
                amount_rub=db_payment.amount_rub,
                status=PaymentState.CANCELED,
                provider_payment_method_id=db_payment.yookassa_payment_method_id,
            )

    await safe_edit_callback_text(
        call,
        "Платёж отменён. Вы можете подписаться в любое время.",
        reply_markup=main_menu_kb(),
    )


# ── Internal helper ───────────────────────────────────────────────────────────


async def _activate_subscription(
    session: Any,
    user_id: int,
    db_payment: Payment,
    payment_method_id: str | None,
    *,
    username: str | None = None,
    display_name: str | None = None,
) -> None:
    """Mark the payment as succeeded and create an active subscription."""
    now = datetime.now(tz=timezone.utc)

    db_payment.status = PaymentStatus.SUCCEEDED
    db_payment.yookassa_payment_method_id = payment_method_id

    client = await ensure_telegram_client(
        session,
        telegram_id=user_id,
        username=username,
        display_name=display_name,
    )
    client.is_active = True
    client.status = ClientStatus.NEW
    if client.became_client_at is None:
        client.became_client_at = now

    subscription = Subscription(
        user_id=user_id,
        status=SubscriptionStatus.ACTIVE,
        started_at=now,
        expires_at=now + timedelta(days=settings.subscription_days),
        yookassa_payment_id=db_payment.yookassa_payment_id,
        yookassa_payment_method_id=payment_method_id,
    )
    session.add(subscription)
    await upsert_client_subscription(
        session,
        client_id=client.id,
        started_at=now,
        expires_at=now + timedelta(days=settings.subscription_days),
        provider_payment_id=db_payment.yookassa_payment_id,
        provider_payment_method_id=payment_method_id,
    )
    await upsert_client_payment(
        session,
        client_id=client.id,
        provider_payment_id=db_payment.yookassa_payment_id,
        amount_rub=db_payment.amount_rub,
        status=PaymentState.SUCCEEDED,
        provider_payment_method_id=payment_method_id,
    )
    profile_url = f"https://t.me/{username}" if username else f"tg://user?id={user_id}"
    await create_admin_event(
        session,
        event_type=AdminEventType.PAYMENT_SUCCEEDED,
        title="Клиент оплатил подписку",
        message=(
            f"Оплата {db_payment.amount_rub} ₽ от "
            f"<a href=\"{profile_url}\">{display_name or username or user_id}</a>"
        ),
        client_id=client.id,
        platform_user_id=str(user_id),
        payload_json={
            "telegram_id": user_id,
            "username": username,
            "amount_rub": db_payment.amount_rub,
            "payment_id": db_payment.yookassa_payment_id,
            "payment_method_id": payment_method_id,
        },
    )
    logger.info(
        f"Subscription activated for user_id={user_id} "
        f"expires_at={subscription.expires_at}"
    )


# ── Public helper (used by webhook handler in main.py) ────────────────────────


async def activate_subscription_by_payment_id(
    yookassa_payment_id: str,
    payment_method_id: str | None,
    bot: Any,
) -> None:
    """
    Called from the YooKassa webhook endpoint when payment.succeeded fires.

    Activates the subscription and sends a Telegram message to the user.
    """
    async with get_session() as session:
        stmt = select(Payment).where(Payment.yookassa_payment_id == yookassa_payment_id)
        result = await session.execute(stmt)
        db_payment: Payment | None = result.scalar_one_or_none()

        if db_payment is None:
            logger.warning(
                f"Webhook: payment {yookassa_payment_id} not found in DB — ignoring"
            )
            return

        if db_payment.status == PaymentStatus.SUCCEEDED:
            logger.info(
                f"Webhook: payment {yookassa_payment_id} already processed — skipping"
            )
            return

        user_id = db_payment.user_id
        await _activate_subscription(
            session=session,
            user_id=user_id,
            db_payment=db_payment,
            payment_method_id=payment_method_id,
        )

    # Send Telegram notification
    try:
        await bot.send_message(
            chat_id=user_id,
            text=(
                "✅ <b>Оплата прошла успешно!</b>\n\n"
                "Теперь отправьте ваш <b>Statistics API-ключ Wildberries</b>.\n\n"
                "⚠️ <b>Важно:</b> используйте ключ <b>только со статистикой</b> "
                "(read-only). Это гарантирует безопасность вашего магазина."
            ),
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.error(f"Failed to notify user_id={user_id} about payment: {exc}")
