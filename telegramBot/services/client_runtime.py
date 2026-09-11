from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    ClientAccount,
    ClientPayment,
    ClientPlatform,
    ClientSpreadsheet,
    ClientStatus,
    ClientSubscription,
    PaymentProvider,
    PaymentState,
    SubscriptionState,
)


async def ensure_telegram_client(
    session: AsyncSession,
    *,
    telegram_id: int,
    username: str | None = None,
    display_name: str | None = None,
) -> ClientAccount:
    stmt = select(ClientAccount).where(ClientAccount.platform == ClientPlatform.TELEGRAM, ClientAccount.platform_user_id == str(telegram_id))
    client = (await session.execute(stmt)).scalar_one_or_none()

    if client is None:
        stmt = select(ClientAccount).where(
            ClientAccount.platform == ClientPlatform.TELEGRAM,
            ClientAccount.platform_user_id == str(telegram_id),
        )
        client = (await session.execute(stmt)).scalar_one_or_none()

    if client is None:
        client = ClientAccount(
            platform=ClientPlatform.TELEGRAM,
            platform_user_id=str(telegram_id),
            legacy_telegram_id=telegram_id,
            status=ClientStatus.NEW,
            is_active=True,
        )
        session.add(client)
        await session.flush()

    client.platform_username = username or client.platform_username
    client.display_name = display_name or client.display_name
    return client


async def upsert_client_payment(
    session: AsyncSession,
    *,
    client_id: int,
    provider_payment_id: str,
    amount_rub: int,
    status: PaymentState,
    provider_payment_method_id: str | None = None,
    raw_payload: dict | None = None,
) -> ClientPayment:
    stmt = select(ClientPayment).where(
        ClientPayment.payment_provider == PaymentProvider.YOOKASSA,
        ClientPayment.provider_payment_id == provider_payment_id,
    )
    payment = (await session.execute(stmt)).scalar_one_or_none()
    paid_at = datetime.now(timezone.utc) if status == PaymentState.SUCCEEDED else None

    if payment is None:
        payment = ClientPayment(
            client_id=client_id,
            payment_provider=PaymentProvider.YOOKASSA,
            provider_payment_id=provider_payment_id,
            provider_payment_method_id=provider_payment_method_id,
            amount_rub=amount_rub,
            status=status,
            paid_at=paid_at,
            raw_payload=raw_payload,
        )
        session.add(payment)
        await session.flush()
        return payment

    payment.amount_rub = amount_rub
    payment.status = status
    payment.provider_payment_method_id = provider_payment_method_id
    payment.paid_at = paid_at
    payment.raw_payload = raw_payload
    return payment


async def upsert_client_subscription(
    session: AsyncSession,
    *,
    client_id: int,
    started_at: datetime,
    expires_at: datetime,
    provider_payment_id: str | None,
    provider_payment_method_id: str | None,
) -> ClientSubscription:
    stmt = (
        select(ClientSubscription)
        .where(ClientSubscription.client_id == client_id)
        .order_by(ClientSubscription.created_at.desc())
        .limit(1)
    )
    subscription = (await session.execute(stmt)).scalar_one_or_none()

    if subscription is None:
        subscription = ClientSubscription(
            client_id=client_id,
            plan_code="base",
            state=SubscriptionState.ACTIVE,
            auto_renew=True,
            started_at=started_at,
            expires_at=expires_at,
            payment_provider=PaymentProvider.YOOKASSA,
            provider_subscription_id=provider_payment_id,
            provider_payment_method_id=provider_payment_method_id,
        )
        session.add(subscription)
        await session.flush()
        return subscription

    subscription.state = SubscriptionState.ACTIVE
    subscription.started_at = started_at
    subscription.expires_at = expires_at
    subscription.payment_provider = PaymentProvider.YOOKASSA
    subscription.provider_subscription_id = provider_payment_id
    subscription.provider_payment_method_id = provider_payment_method_id
    subscription.auto_renew = True
    return subscription


async def mark_client_sheet_paused(
    session: AsyncSession,
    *,
    client_id: int,
) -> None:
    stmt = select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client_id)
    sheet = (await session.execute(stmt)).scalar_one_or_none()
    if sheet is not None:
        sheet.status = "paused"
