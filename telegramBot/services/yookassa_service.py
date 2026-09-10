"""
YooKassa payment service.

Wraps the official ``yookassa`` SDK with async-friendly helpers.
The SDK is synchronous — calls are run in a thread-pool executor so they
don't block the asyncio event loop.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from functools import partial
from typing import Optional

from loguru import logger
from yookassa import Configuration, Payment
from yookassa.domain.response import PaymentResponse

from config import settings

# Configure the SDK once at import time
Configuration.account_id = settings.yookassa_shop_id
Configuration.secret_key = settings.yookassa_secret_key.get_secret_value()


@dataclass
class CreatedPayment:
    payment_id: str
    confirmation_url: str


@dataclass
class PaymentInfo:
    payment_id: str
    status: str                          # pending | waiting_for_capture | succeeded | canceled
    payment_method_id: Optional[str]
    amount_rub: int


class YooKassaService:
    """Async wrapper around the YooKassa Python SDK."""

    # ── Public async API ──────────────────────────────────────────────────────

    async def create_payment(
        self,
        user_id: int,
        amount_rub: int,
        description: str = "Подписка WB Statistic на 30 дней",
    ) -> CreatedPayment:
        """
        Create a new payment with ``save_payment_method=True`` so we can
        charge the user automatically on renewal.

        Returns the YooKassa payment ID and the confirmation redirect URL
        to send to the user.
        """
        idempotency_key = str(uuid.uuid4())
        payload = {
            "amount": {
                "value": f"{amount_rub}.00",
                "currency": "RUB",
            },
            "confirmation": {
                "type": "redirect",
                "return_url": settings.yookassa_return_url,
            },
            "capture": True,
            "save_payment_method": True,
            "description": description,
            "metadata": {
                "user_id": str(user_id),
            },
        }

        logger.info(f"Creating YooKassa payment for user_id={user_id} amount={amount_rub} RUB")

        response: PaymentResponse = await self._run_sync(
            Payment.create, payload, idempotency_key
        )

        confirmation_url: str = response.confirmation.confirmation_url
        logger.info(
            f"Payment created: id={response.id} url={confirmation_url} for user_id={user_id}"
        )
        return CreatedPayment(payment_id=response.id, confirmation_url=confirmation_url)

    async def create_recurrent_payment(
        self,
        user_id: int,
        payment_method_id: str,
        amount_rub: int,
        description: str = "Автопродление подписки WB Statistic",
    ) -> PaymentInfo:
        """
        Charge the saved payment method without user interaction.

        Used for automatic subscription renewals.
        """
        idempotency_key = str(uuid.uuid4())
        payload = {
            "amount": {
                "value": f"{amount_rub}.00",
                "currency": "RUB",
            },
            "capture": True,
            "payment_method_id": payment_method_id,
            "description": description,
            "metadata": {
                "user_id": str(user_id),
                "recurrent": "true",
            },
        }

        logger.info(
            f"Creating recurrent payment for user_id={user_id} "
            f"method_id={payment_method_id} amount={amount_rub} RUB"
        )

        response: PaymentResponse = await self._run_sync(
            Payment.create, payload, idempotency_key
        )

        return self._parse_payment(response)

    async def get_payment(self, payment_id: str) -> PaymentInfo:
        """Fetch current payment status from YooKassa."""
        response: PaymentResponse = await self._run_sync(Payment.find_one, payment_id)
        return self._parse_payment(response)

    # ── Private helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _parse_payment(response: PaymentResponse) -> PaymentInfo:
        method_id: Optional[str] = None
        if response.payment_method and response.payment_method.saved:
            method_id = response.payment_method.id

        amount_rub = int(float(response.amount.value))
        return PaymentInfo(
            payment_id=response.id,
            status=response.status,
            payment_method_id=method_id,
            amount_rub=amount_rub,
        )

    @staticmethod
    async def _run_sync(func, *args):
        """Run a blocking SDK call in the default thread-pool executor."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, partial(func, *args))
