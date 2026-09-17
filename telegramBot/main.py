"""
WB Statistic Telegram Bot — entry point.

Supports two launch modes:
  • Polling (default, great for local development)
  • Webhook (production, set WEBHOOK_HOST in .env)

YooKassa payment webhooks are handled by a lightweight aiohttp web server
running in the same process.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import sys
from typing import Any

import aiohttp.web as web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from loguru import logger

from config import settings
from database.engine import create_tables
from handlers.common import router as common_router
from handlers.account import router as account_router
from handlers.daily_digest import router as daily_digest_router
from handlers.key_input import router as key_input_router
from handlers.sheet import router as sheet_router
from handlers.start import router as start_router
from handlers.support import router as support_router
from middleware import LoggingMiddleware, RateLimitMiddleware, SubscriptionMiddleware
from services.backend_service import BackendService
from services.delayed_notifications import run_delayed_notifications_loop
from services.daily_digest import run_daily_digest_loop

if not settings.is_free_mode:
    from handlers.payment import activate_subscription_by_payment_id
    from handlers.payment import router as payment_router
else:
    activate_subscription_by_payment_id = None
    payment_router = None

# ── Bot & Dispatcher ──────────────────────────────────────────────────────────

storage = MemoryStorage()

bot = Bot(
    token=settings.bot_token.get_secret_value(),
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)

dp = Dispatcher(storage=storage)

# ── Register routers ──────────────────────────────────────────────────────────
# Order matters: more specific routers first, catch-all (common) last.
dp.include_router(start_router)
if payment_router is not None:
    dp.include_router(payment_router)
dp.include_router(key_input_router)
dp.include_router(sheet_router)
dp.include_router(account_router)
dp.include_router(daily_digest_router)
dp.include_router(support_router)
dp.include_router(common_router)

# ── Register middleware ───────────────────────────────────────────────────────
# Middleware is applied in the order registered (outermost first).
dp.update.outer_middleware(LoggingMiddleware())
dp.update.outer_middleware(RateLimitMiddleware(max_calls=30, window_seconds=60))
dp.update.outer_middleware(SubscriptionMiddleware())

# ── Shared service instances ──────────────────────────────────────────────────
backend_service = BackendService()
delayed_notifications_task: asyncio.Task | None = None
daily_digest_task: asyncio.Task | None = None


# ── YooKassa webhook handler ──────────────────────────────────────────────────


async def yookassa_webhook(request: web.Request) -> web.Response:
    """
    Handle incoming YooKassa notification.

    YooKassa sends a POST request with a JSON body when a payment event occurs.
    We handle only ``payment.succeeded`` events here.

    Security: YooKassa does not sign webhook payloads (as of 2024).
    Validate by re-fetching the payment from their API inside the handler.
    """
    try:
        data: dict[str, Any] = await request.json()
    except Exception:
        logger.warning("YooKassa webhook: invalid JSON body")
        return web.Response(status=400)

    event_type: str = data.get("event", "")
    logger.info(f"YooKassa webhook received: event={event_type}")

    if event_type == "payment.succeeded":
        if settings.is_free_mode or activate_subscription_by_payment_id is None:
            return web.Response(status=200)
        obj = data.get("object", {})
        payment_id: str = obj.get("id", "")
        method = obj.get("payment_method", {})
        payment_method_id: str | None = method.get("id") if method.get("saved") else None

        if payment_id:
            asyncio.create_task(
                activate_subscription_by_payment_id(
                    yookassa_payment_id=payment_id,
                    payment_method_id=payment_method_id,
                    bot=bot,
                )
            )

    # Always return 200 so YooKassa doesn't retry
    return web.Response(status=200)


# ── Startup / shutdown hooks ──────────────────────────────────────────────────


async def on_startup(app: web.Application) -> None:  # noqa: ARG001
    global delayed_notifications_task
    global daily_digest_task

    logger.info("Starting WB Statistic Bot…")
    await create_tables()
    await backend_service.start()
    delayed_notifications_task = asyncio.create_task(run_delayed_notifications_loop(bot))
    daily_digest_task = asyncio.create_task(run_daily_digest_loop(bot))
    logger.info("Database tables ready. Backend service started.")
    if settings.is_free_mode:
        logger.info("Free RNP bot mode enabled: payments and subscriptions are disabled.")

    if settings.webhook_host:
        webhook_url = (
            f"{settings.webhook_host.rstrip('/')}{settings.webhook_path}"
        )
        await bot.set_webhook(
            url=webhook_url,
            allowed_updates=dp.resolve_used_update_types(),
            drop_pending_updates=True,
        )
        logger.info(f"Webhook set: {webhook_url}")
    else:
        logger.info("Running in polling mode")


async def on_shutdown(app: web.Application) -> None:  # noqa: ARG001
    global delayed_notifications_task
    global daily_digest_task

    logger.info("Shutting down…")
    if daily_digest_task is not None:
        daily_digest_task.cancel()
        with suppress(asyncio.CancelledError):
            await daily_digest_task
        daily_digest_task = None
    if delayed_notifications_task is not None:
        delayed_notifications_task.cancel()
        with suppress(asyncio.CancelledError):
            await delayed_notifications_task
        delayed_notifications_task = None
    await backend_service.stop()
    await bot.session.close()
    logger.info("Bot stopped.")


# ── Main ──────────────────────────────────────────────────────────────────────


def _configure_logging() -> None:
    logger.remove()
    logger.add(
        sys.stdout,
        level=settings.log_level,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
               "<level>{level: <8}</level> | "
               "<cyan>{name}</cyan>:<cyan>{line}</cyan> — "
               "<level>{message}</level>",
        colorize=True,
    )
    logger.add(
        "logs/bot.log",
        level="DEBUG",
        rotation="10 MB",
        retention="30 days",
        compression="zip",
        enqueue=True,          # thread-safe for asyncio
    )


def main() -> None:
    _configure_logging()

    if settings.webhook_host:
        # ── Webhook mode ──────────────────────────────────────────────────────
        app = web.Application()
        app.on_startup.append(on_startup)
        app.on_shutdown.append(on_shutdown)

        # Telegram updates
        SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path=settings.webhook_path)
        setup_application(app, dp, bot=bot)

        # YooKassa payments
        if not settings.is_free_mode:
            app.router.add_post(settings.yookassa_webhook_path, yookassa_webhook)

        logger.info(
            f"Starting webhook server on port {settings.webhook_port}"
        )
        web.run_app(app, host="0.0.0.0", port=settings.webhook_port)
    else:
        # ── Polling mode (development) ────────────────────────────────────────
        async def _polling() -> None:
            await on_startup(None)  # type: ignore[arg-type]
            try:
                await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
            finally:
                await on_shutdown(None)  # type: ignore[arg-type]

        asyncio.run(_polling())


if __name__ == "__main__":
    main()
