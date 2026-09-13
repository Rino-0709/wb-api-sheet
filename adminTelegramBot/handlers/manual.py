from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import select

from database.models import (
    AdminEventLevel,
    AdminEventType,
    ClientAccount,
    ClientPayment,
    ClientPlatform,
    ClientStatus,
    ClientSubscription,
    PaymentState,
    PaymentProvider,
    Subscription,
    SubscriptionState,
    SubscriptionStatus,
    User,
)
from database.session import get_session
from services.backend_service import BackendService
from services.admin_events import create_admin_event
from utils.encryption import encrypt_key

router = Router(name="manual")


def _parts(message: Message) -> list[str]:
    return (message.text or "").split()


def _admin_name(message: Message) -> str:
    user = message.from_user
    if user is None:
        return "admin"
    return user.full_name or user.username or str(user.id)


def positive_id(value: str) -> int:
    number = int(value)
    if not 0 < number <= 2**63 - 1:
        raise ValueError("ID out of range")
    return number


@router.message(Command("grant_free"))
async def cmd_grant_free(message: Message) -> None:
    parts = _parts(message)
    if len(parts) < 2:
        await message.answer("Использование: /grant_free &lt;telegram_id&gt; [days]")
        return
    try:
        telegram_id = positive_id(parts[1])
        days = int(parts[2]) if len(parts) > 2 else 30
        if len(parts) > 3 or not 1 <= days <= 3650:
            raise ValueError()
    except ValueError:
        await message.answer("Укажите положительный Telegram ID и срок от 1 до 3650 дней.")
        return
    now = datetime.now(tz=timezone.utc)

    async with get_session() as session:
        user = (await session.execute(select(User).where(User.telegram_id == telegram_id))).scalar_one_or_none()
        if user is None:
            user = User(id=telegram_id, telegram_id=telegram_id)
            session.add(user)

        session.add(
            Subscription(
                user_id=telegram_id,
                status=SubscriptionStatus.ACTIVE,
                started_at=now,
                expires_at=now + timedelta(days=days),
                yookassa_payment_id=f"manual-free-{telegram_id}-{int(now.timestamp())}",
            )
        )

        client = (
            await session.execute(
                select(ClientAccount).where(
                    ClientAccount.platform == ClientPlatform.TELEGRAM,
                    ClientAccount.platform_user_id == str(telegram_id),
                )
            )
        ).scalar_one_or_none()
        if client is None:
            client = ClientAccount(
                platform=ClientPlatform.TELEGRAM,
                platform_user_id=str(telegram_id),
                legacy_telegram_id=telegram_id,
            )
            session.add(client)
            await session.flush()

        client.is_active = True
        client.status = ClientStatus.ACTIVE
        if client.became_client_at is None:
            client.became_client_at = now

        session.add(
            ClientSubscription(
                client_id=client.id,
                plan_code="admin_free",
                state=SubscriptionState.ACTIVE,
                auto_renew=False,
                started_at=now,
                expires_at=now + timedelta(days=days),
                payment_provider=PaymentProvider.MANUAL,
            )
        )
        session.add(
            ClientPayment(
                client_id=client.id,
                payment_provider=PaymentProvider.MANUAL,
                provider_payment_id=f"manual-free-{telegram_id}-{int(now.timestamp())}",
                amount_rub=0,
                status=PaymentState.SUCCEEDED,
                paid_at=now,
                raw_payload={"source": "admin_bot"},
            )
        )
        await create_admin_event(
            session,
            event_type=AdminEventType.CLIENT_ADDED,
            level=AdminEventLevel.INFO,
            source="admin_bot",
            title="Выдан бесплатный доступ",
            message=f"{_admin_name(message)} выдал free-доступ пользователю {telegram_id} на {days} дн.",
            client_id=client.id,
            platform_user_id=str(telegram_id),
            payload_json={"telegram_id": telegram_id, "days": days},
        )

    await message.answer(f"Готово: пользователю {telegram_id} выдан доступ на {days} дн.")


@router.message(Command("create_sheet"))
async def cmd_create_sheet(message: Message, backend_service: BackendService) -> None:
    parts = _parts(message)
    if len(parts) < 3:
        await message.answer("Использование: /create_sheet &lt;telegram_id&gt; &lt;wb_api_key&gt;")
        return
    try:
        telegram_id = positive_id(parts[1])
        if len(parts) != 3:
            raise ValueError()
    except ValueError:
        await message.answer("Укажите положительный Telegram ID и один WB API-ключ.")
        return
    wb_api_key = parts[2].strip()
    encrypted = encrypt_key(wb_api_key)
    result = await backend_service.create_sheet(
        telegram_id=telegram_id,
        encrypted_wb_key=encrypted,
    )
    if result.success:
        async with get_session() as session:
            client = (
                await session.execute(
                    select(ClientAccount).where(
                        ClientAccount.platform == ClientPlatform.TELEGRAM,
                        ClientAccount.platform_user_id == str(telegram_id),
                    )
                )
            ).scalar_one_or_none()
            await create_admin_event(
                session,
                event_type=AdminEventType.CLIENT_ADDED,
                title="Запрос создания таблицы принят",
                message=(
                    f"{_admin_name(message)} запросил таблицу для {telegram_id}\n"
                    f"{result.sheet_url or ''}"
                ),
                client_id=client.id if client else None,
                platform_user_id=str(telegram_id),
                payload_json={"telegram_id": telegram_id, "sheet_url": result.sheet_url},
            )
        await message.answer(
            f"Запрос принят для {telegram_id}.\n{escape(result.sheet_url or result.message)}"
        )
    else:
        await message.answer(f"Не удалось создать таблицу: {escape(result.message)}")


@router.message(Command("trigger"))
async def cmd_trigger(message: Message, backend_service: BackendService) -> None:
    parts = _parts(message)
    if len(parts) < 2:
        await message.answer("Использование: /trigger &lt;telegram_id&gt; [client_id из /cabinets]")
        return
    try:
        telegram_id = positive_id(parts[1])
        client_id = positive_id(parts[2]) if len(parts) > 2 else None
        if len(parts) > 3:
            raise ValueError()
    except ValueError:
        await message.answer("Telegram ID и client_id должны быть положительными целыми числами.")
        return
    result = await backend_service.trigger_update(telegram_id=telegram_id, client_id=client_id)
    if result.success:
        await message.answer(f"Обновление принято для {telegram_id}")
    else:
        await message.answer(f"Не удалось запустить обновление: {escape(result.message)}")
