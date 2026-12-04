"""Isolated local presentation bot. No production config, DB or worker imports."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import (
    TelegramAPIError, TelegramBadRequest, TelegramConflictError,
    TelegramNetworkError, TelegramRetryAfter,
)
from aiogram.types import (
    CallbackQuery, InaccessibleMessage, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)


EXPECTED_USERNAME = "PrimeSeller_wb_bot"
SITE_URL = "http://127.0.0.1:5173"
STORES = (("showcase", "Brandmart"), ("showcase_linen", "Киндермаг"),
          ("showcase_travel", "УютСтор"))
log = logging.getLogger("presentation_bot")


class PresentationStartupError(RuntimeError):
    """Only controlled, non-secret startup diagnostics may be printed."""


def keyboard(*items: tuple[str, str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=action)] for text, action in items
    ])


def screen(action: str) -> tuple[str, InlineKeyboardMarkup]:
    back = ("Главное меню", "back_to_main")
    if action == "back_to_main":
        return (
            "<b>Prime Seller</b>\n\n"
            "Аналитика магазина Wildberries: продажи, прибыль, реклама, остатки и планы.\n\n"
            "Выберите действие:",
            keyboard(("Мои кабинеты", "my_sheet"), ("Как это работает", "how_it_works"),
                     ("Поддержка", "support")),
        )
    if action == "my_sheet":
        return "<b>Мои кабинеты</b>\n\nВыберите магазин:", keyboard(
            *((name, f"cabinet:{store_id}") for store_id, name in STORES), back,
        )
    if action.startswith("cabinet:"):
        store_id = action.partition(":")[2]
        name = dict(STORES).get(store_id)
        if name:
            markup = keyboard(("К списку кабинетов", "my_sheet"), back)
            markup.inline_keyboard.insert(0, [InlineKeyboardButton(
                text="Открыть веб-аналитику",
                url=f"{SITE_URL}/demo/overview?store={store_id}",
            )])
            return (
                f"<b>{name}</b>\n\n"
                "Период данных: 01.09.2026 - 30.11.2026.\n"
                "Доступны обзор, РНП, реклама, склад, планирование, финансы и ИИ-аналитика.\n\n"
                "Ссылка открывается на компьютере, где запущен сайт.", markup,
            )
    if action == "how_it_works":
        return (
            "<b>Как это работает</b>\n\n"
            "1. Выберите магазин в разделе «Мои кабинеты».\n"
            "2. Откройте аналитику и выберите период.\n"
            "3. Посмотрите продажи, расходы и прибыль.\n"
            "4. Заполните себестоимость и планы в соответствующих разделах сайта.\n\n"
            "Новые подключения WB и создание Google Таблиц в локальном запуске отключены. "
            "API-ключи сюда отправлять не нужно.", keyboard(back),
        )
    if action == "support":
        markup = keyboard(back)
        markup.inline_keyboard.insert(0, [InlineKeyboardButton(
            text="Написать в поддержку", url="https://t.me/rino0709",
        )])
        return "<b>Поддержка Prime Seller</b>\n\nНажмите кнопку, чтобы задать вопрос.", markup
    return (
        "Это действие сейчас недоступно. Оплата, подключение WB и удаление данных "
        "в локальном запуске отключены. Выберите кабинет в главном меню.", keyboard(back),
    )


async def handle_message(message: Message) -> None:
    if message.chat.type != "private":
        return
    words = (message.text or "").split(maxsplit=1)
    command = words[0].split("@", 1)[0] if words else ""
    actions = {"/start": "back_to_main", "/help": "how_it_works",
               "/support": "support", "/my_sheet": "my_sheet", "/menu": "back_to_main"}
    if command in actions:
        text, markup = screen(actions[command])
    else:
        text = "Выберите действие кнопками меню. API-ключи и платёжные данные сюда отправлять не нужно."
        _, markup = screen("back_to_main")
    await message.answer(text, reply_markup=markup)


async def handle_callback(call: CallbackQuery) -> None:
    await call.answer()
    if (not call.message or isinstance(call.message, InaccessibleMessage)
            or call.message.chat.type != "private"):
        return
    text, markup = screen(call.data or "")
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as error:
        if "message is not modified" not in error.message:
            raise


async def verify_identity(bot: Bot) -> str:
    identity = await bot.get_me()
    if (identity.username or "").lower() != EXPECTED_USERNAME.lower():
        raise PresentationStartupError("Unexpected Telegram identity; startup refused")
    if (await bot.get_webhook_info()).url:
        raise PresentationStartupError("Active webhook; startup refused without changing it")
    return identity.username


async def poll(bot: Bot, dispatcher: Dispatcher, heartbeat) -> None:
    offset = None
    while True:
        try:
            updates = await bot.get_updates(
                offset=offset, timeout=20, request_timeout=30,
                allowed_updates=["message", "callback_query"],
            )
        except TelegramConflictError:
            raise PresentationStartupError("Another poller detected; local bot stopped") from None
        except TelegramRetryAfter as error:
            await asyncio.sleep(error.retry_after + 1)
            continue
        except TelegramNetworkError:
            log.warning("Telegram connection unavailable; retry in 5 seconds")
            await asyncio.sleep(5)
            continue
        heartbeat()
        for update in updates:
            try:
                await dispatcher.feed_update(bot, update)
            except TelegramAPIError as error:
                # API exceptions may contain credentials or user input; log only the type.
                log.warning("Telegram response failed: %s", type(error).__name__)
            offset = update.update_id + 1


@contextmanager
def instance_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "instance.lock").open("a+b") as handle:
        if handle.seek(0, 2) == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise PresentationStartupError("Local bot already running") from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


async def run(token: str, directory: Path, check_only: bool) -> None:
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    dispatcher = Dispatcher()
    dispatcher.message.register(handle_message)
    dispatcher.callback_query.register(handle_callback)
    username = EXPECTED_USERNAME

    def health(status: str) -> None:
        temporary = directory / "status.tmp"
        temporary.write_text(json.dumps({
            "pid": os.getpid(), "username": username, "status": status,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }), encoding="utf-8")
        temporary.replace(directory / "status.json")

    try:
        if not check_only:
            health("checking")
        username = await verify_identity(bot)
        if check_only:
            print(f"Verified @{username}; webhook absent", flush=True)
            return

        health("starting")
        log.info("Starting local presentation polling for @%s", username)
        await poll(bot, dispatcher, lambda: health("ready"))
    finally:
        if not check_only:
            health("stopped")
        await dispatcher.storage.close()
        await bot.session.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--runtime-dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        token = args.token_file.read_text(encoding="utf-8-sig").strip()
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
            raise ValueError("Invalid token file")
        with instance_lock(args.runtime_dir):
            asyncio.run(run(token, args.runtime_dir, args.check))
    except KeyboardInterrupt:
        pass
    except Exception as error:
        # Never print token-bearing Telegram URLs or arbitrary exception messages.
        message = str(error) if isinstance(error, PresentationStartupError) else type(error).__name__
        log.error("Presentation bot stopped: %s", message)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
