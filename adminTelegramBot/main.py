from __future__ import annotations

import asyncio
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from loguru import logger

from config import settings
from database.engine import create_tables
from handlers import (
    clients_router,
    health_router,
    jobs_router,
    manual_router,
    snooze_router,
    start_router,
)
from middleware import AdminAccessMiddleware, LoggingMiddleware
from services import BackendService, DailySummaryScheduler, EventDispatcher, HealthMonitor


storage = MemoryStorage()
bot = Bot(
    token=settings.bot_token.get_secret_value(),
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher(storage=storage)

dp.include_router(start_router)
dp.include_router(clients_router)
dp.include_router(health_router)
dp.include_router(jobs_router)
dp.include_router(manual_router)
dp.include_router(snooze_router)

dp.update.outer_middleware(LoggingMiddleware())
dp.update.outer_middleware(AdminAccessMiddleware())

backend_service = BackendService()
event_dispatcher = EventDispatcher(bot)
health_monitor = HealthMonitor()
daily_summary = DailySummaryScheduler(bot)


def _configure_logging() -> None:
    logger.remove()
    logger.add(
        sys.stdout,
        level=settings.log_level,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{line}</cyan> | "
        "<level>{message}</level>",
        colorize=True,
    )


async def on_startup() -> None:
    await create_tables()
    await backend_service.start()
    await event_dispatcher.start()
    await health_monitor.start()
    await daily_summary.start()
    logger.info("Admin bot started")


async def on_shutdown() -> None:
    await daily_summary.stop()
    await health_monitor.stop()
    await event_dispatcher.stop()
    await backend_service.stop()
    await bot.session.close()
    logger.info("Admin bot stopped")


def main() -> None:
    if sys.platform.startswith("win"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    _configure_logging()

    async def _polling() -> None:
        await on_startup()
        try:
            await dp.start_polling(
                bot,
                allowed_updates=dp.resolve_used_update_types(),
                backend_service=backend_service,
            )
        finally:
            await on_shutdown()

    asyncio.run(_polling())


if __name__ == "__main__":
    main()
