"""Explicit entry point; importing the module starts no bot or network requests."""
import argparse
import asyncio
import logging
import time
from collections import OrderedDict

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation
from aiogram.types import BotCommand, CallbackQuery, ErrorEvent, Message

from web_bot.client import WebBackend
from web_bot.config import Settings
from web_bot.handlers import create_router

logger = logging.getLogger("primeseller_web_bot")


class PrivateUserLimit(BaseMiddleware):
    def __init__(self):
        self.windows = OrderedDict()

    async def __call__(self, handler, event, data):
        message = event.message if isinstance(event, CallbackQuery) else event
        user = event.from_user
        if not isinstance(message, Message) or message.chat.type != ChatType.PRIVATE or not user or user.is_bot or message.chat.id != user.id:
            if isinstance(event, CallbackQuery):
                await event.answer("Откройте личный чат с ботом.")
            return
        now = time.monotonic()
        start, count = self.windows.pop(user.id, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        self.windows[user.id] = (start, count + 1)
        while len(self.windows) > 2000:
            self.windows.popitem(last=False)
        if count >= 30:
            if isinstance(event, CallbackQuery):
                await event.answer("Подождите минуту перед следующим действием.")
            return
        return await handler(event, data)


def create_dispatcher(settings, backend):
    dispatcher = Dispatcher(storage=MemoryStorage(), events_isolation=SimpleEventIsolation())
    gate = PrivateUserLimit()
    dispatcher.message.outer_middleware(gate)
    dispatcher.callback_query.outer_middleware(gate)
    dispatcher.include_router(create_router(settings, backend))

    @dispatcher.error()
    async def unexpected(event: ErrorEvent):
        logger.warning("Web bot operation failed: %s", type(event.exception).__name__)
        update = event.update
        message = update.message or (update.callback_query.message if update.callback_query else None)
        if isinstance(message, Message) and message.chat.type == ChatType.PRIVATE:
            try:
                await message.answer("Не удалось подтвердить действие. Откройте /start или обратитесь в поддержку.")
            except Exception:
                pass
        return True

    return dispatcher


async def run(settings):
    bot = Bot(settings.token.get_secret_value(), default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    backend = WebBackend(settings, bot.id)
    dispatcher = create_dispatcher(settings, backend)
    try:
        identity = await bot.get_me()
        if settings.expected_username and (identity.username or "").lower() != settings.expected_username.lower():
            raise RuntimeError("Bot identity does not match configured username")
        if (await bot.get_webhook_info()).url:
            raise RuntimeError("Webhook already configured; review before switching to polling")
        await bot.set_my_commands([
            BotCommand(command="start", description="Меню клиента сайта"),
            BotCommand(command="help", description="Как заполнить данные на сайте"),
            BotCommand(command="support", description="Поддержка сайта"),
            BotCommand(command="cancel", description="Отмена текущего ввода"),
        ])
        # No deleteWebhook/drop_pending_updates; never hijack another deployment.
        await dispatcher.start_polling(bot, allowed_updates=["message", "callback_query"],
                                       handle_as_tasks=True, tasks_concurrency_limit=8, close_bot_session=False)
    finally:
        await backend.close()
        await dispatcher.storage.close()
        await dispatcher.fsm.events_isolation.close()
        await bot.session.close()


def main():
    parser = argparse.ArgumentParser(description="Separate Prime Seller website client bot")
    parser.add_argument("--env-file", required=True, help="Path to the NEW bot's private env file")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.ERROR)
    logging.getLogger("aiogram").setLevel(logging.CRITICAL)
    try:
        settings = Settings.from_file(args.env_file)
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        pass
    except Exception as error:
        # Some library errors include token-bearing URLs. Do not print repr/traceback.
        logger.error("Startup stopped (%s). Check the dedicated config and bot identity.", type(error).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
