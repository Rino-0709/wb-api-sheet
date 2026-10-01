import re
import secrets
import time
from datetime import datetime, timezone
from html import escape

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message, Update

from web_bot import ui
from web_bot.client import BackendError, WebBackend
from web_bot.config import Settings


class Input(StatesGroup):
    name = State()
    key = State()
    confirmation = State()


def looks_like_secret(text):
    return (len(text) > 100 and text.count(".") == 2) or bool(re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", text))


async def delete_secret(message: Message):
    try:
        await message.delete()
    except Exception:
        # Telegram may deny deletion. Never include its exception or the key in logs.
        await message.answer("Не удалось удалить сообщение. Удалите сообщение с ключом вручную.")


def create_router(settings: Settings, backend: WebBackend) -> Router:
    router = Router(name="web_product")

    async def context(user_id, update_id, capability):
        value = await backend.call("context", user_id, update_id)
        if capability not in value.capabilities:
            raise BackendError("FEATURE_NOT_READY")
        return value

    async def confirm(message, state, kind, **details):
        nonce = secrets.token_hex(8)
        await state.set_state(Input.confirmation)
        await state.set_data({"kind": kind, "nonce": nonce, "deadline": time.monotonic() + 300, **details})
        await message.answer(details["prompt"], reply_markup=ui.keyboard(
            [ui.button("Подтвердить", "yes:" + nonce), ui.button("Отменить", "no:" + nonce)]))

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext, event_update: Update):
        await state.clear()
        argument = (message.text or "").split(maxsplit=1)
        if len(argument) == 2 and argument[1].startswith("login_"):
            token = argument[1][6:]
            if not re.fullmatch(r"[A-Za-z0-9_-]{32,58}", token):
                await message.answer("Некорректная ссылка входа. Начните вход на сайте заново.", reply_markup=ui.back())
                return
            try:
                await context(message.from_user.id, event_update.update_id, "login")
                preview = await backend.call("login_preview", message.from_user.id, event_update.update_id, challenge_token=token)
                if preview.expires_at <= datetime.now(timezone.utc):
                    raise BackendError("CHALLENGE_EXPIRED")
                await confirm(message, state, "login", challenge_token=token, expires_at=preview.expires_at.isoformat(),
                    prompt="<b>Подтверждение входа на сайт</b>\nКод: <b>" + escape(preview.comparison_code) +
                           "</b>\nСверьте его с кодом в своём браузере. Если вы не начинали вход, нажмите «Отменить». "
                           "Никому не пересылайте ссылку входа.")
            except BackendError as error:
                await message.answer(str(error), reply_markup=ui.back())
            return
        await message.answer(ui.WELCOME, reply_markup=ui.menu(settings))

    @router.message(Command("cancel"))
    async def cancel(message: Message, state: FSMContext):
        await state.clear()
        await message.answer("Ввод отменён. Незавершённое подтверждение входа истечёт на сервере.", reply_markup=ui.menu(settings))

    @router.message(Command("help"))
    async def help_message(message: Message):
        await message.answer(ui.GUIDE, reply_markup=ui.back())

    async def show_support(message):
        rows = []
        if settings.support_username:
            rows.append([InlineKeyboardButton(text="Написать в поддержку", url="https://t.me/" + settings.support_username)])
        rows.append([ui.button("Главное меню", "home")])
        await message.answer("<b>Поддержка сайта Prime Seller</b>\nОпишите проблему и раздел сайта. Не присылайте ключи WB, пароль или токен доступа.", reply_markup=ui.keyboard(*rows))

    @router.message(Command("support"))
    async def support_message(message: Message):
        await show_support(message)

    async def cabinet_context(call, update_id, cabinet_id, capability):
        value = await context(call.from_user.id, update_id, capability)
        cabinet = next((c for c in value.cabinets if c.id == cabinet_id), None)
        if cabinet is None:
            raise BackendError("NOT_FOUND")
        return value, cabinet

    async def finish_confirmation(call, state, update_id, decision, nonce):
        data = await state.get_data()
        if await state.get_state() != Input.confirmation.state or data.get("nonce") != nonce or data.get("deadline", 0) < time.monotonic():
            raise BackendError("INVALID_STATE")
        kind = data["kind"]
        if kind == "login":
            if datetime.fromisoformat(data["expires_at"]) <= datetime.now(timezone.utc):
                await state.clear()
                raise BackendError("CHALLENGE_EXPIRED")
            await backend.call("login_decision", call.from_user.id, update_id, challenge_token=data["challenge_token"], decision="approve" if decision else "deny")
            text = "Вход подтверждён. Вернитесь в свой браузер и завершите вход." if decision else "Вход отклонён."
        elif not decision:
            text = "Действие отменено."
        elif kind == "disconnect":
            await cabinet_context(call, update_id, data["cabinet_id"], "disconnect")
            await backend.call("disconnect", call.from_user.id, update_id, cabinet_id=data["cabinet_id"])
            text = "Кабинет отключён от сайта. Общие данные и доступ к таблицам не удалялись."
        elif kind == "profile_delete":
            await context(call.from_user.id, update_id, "profile_delete")
            await backend.call("profile_delete", call.from_user.id, update_id)
            text = "Профиль сайта удалён, веб-сессии отозваны. Табличный продукт не затронут."
        else:
            raise BackendError("INVALID_STATE")
        await state.clear()
        await call.message.answer(text, reply_markup=ui.menu(settings))

    @router.callback_query(F.data.startswith("web:"))
    async def callback(call: CallbackQuery, state: FSMContext, event_update: Update):
        await call.answer()
        parts = (call.data or "")[4:].split(":")
        action = parts[0]
        args = parts[1:]
        user_id, update_id = call.from_user.id, event_update.update_id
        try:
            if action in {"yes", "no"} and len(args) == 1:
                await finish_confirmation(call, state, update_id, action == "yes", args[0])
                return
            # Navigation cancels pending inputs so stale buttons cannot approve them later.
            await state.clear()
            if action == "home" and not args:
                await call.message.answer(ui.WELCOME, reply_markup=ui.menu(settings))
            elif action == "guide" and not args:
                await call.message.answer(ui.GUIDE, reply_markup=ui.back())
            elif action == "support" and not args:
                await show_support(call.message)
            elif action == "login_help" and not args:
                await call.message.answer("Начните вход на сайте, откройте предложенную им ссылку на бота и сверьте код. "
                    "Сам по себе /start не даёт доступа к аналитике. Полноценный вход ещё требует подключения backend.", reply_markup=ui.back())
            elif action == "connect" and not args:
                await context(user_id, update_id, "connect")
                await state.set_state(Input.name)
                await call.message.answer("Введите название магазина (1–100 символов). Сейчас нужен только текст названия, не ключ WB. Отмена: /cancel.")
            elif action == "cabinets" and not args:
                value = await context(user_id, update_id, "cabinets")
                rows = [[ui.button(c.name, "cab:" + c.id)] for c in value.cabinets]
                rows.append([ui.button("Главное меню", "home")])
                await call.message.answer("Выберите кабинет сайта:" if value.cabinets else "Кабинетов сайта пока нет.", reply_markup=ui.keyboard(*rows))
            elif action == "cab" and len(args) == 1:
                value, cabinet = await cabinet_context(call, update_id, args[0], "cabinets")
                rows = []
                if "key" in value.capabilities:
                    rows.append([ui.button("Заменить ключ WB", "key:" + cabinet.id)])
                if "digest" in value.capabilities:
                    rows.append([ui.button("Отключить сводку" if cabinet.digest_enabled else "Включить сводку",
                                           "digest:" + cabinet.id + (":0" if cabinet.digest_enabled else ":1"))])
                if "disconnect" in value.capabilities:
                    rows.append([ui.button("Отключить от сайта", "disconnect:" + cabinet.id)])
                rows.append([ui.button("Мои кабинеты", "cabinets")])
                await call.message.answer("<b>" + escape(cabinet.name) + "</b>\nСтатус: " + escape(cabinet.status), reply_markup=ui.keyboard(*rows))
            elif action == "key" and len(args) == 1:
                _, cabinet = await cabinet_context(call, update_id, args[0], "key")
                await state.set_state(Input.key)
                await state.set_data({"cabinet_id": cabinet.id})
                await call.message.answer(ui.KEY_PROMPT)
            elif action == "digest" and len(args) == 2 and args[1] in {"0", "1"}:
                await cabinet_context(call, update_id, args[0], "digest")
                await backend.call("digest", user_id, update_id, cabinet_id=args[0], enabled=args[1] == "1")
                await call.message.answer("Настройка сводки сайта сохранена. Настройка в боте таблиц не менялась.", reply_markup=ui.back())
            elif action == "disconnect" and len(args) == 1:
                _, cabinet = await cabinet_context(call, update_id, args[0], "disconnect")
                await confirm(call.message, state, "disconnect", cabinet_id=cabinet.id,
                    prompt="Отключить <b>" + escape(cabinet.name) + "</b> только от сайта? Общие данные и таблицы останутся. "
                           "Само отключение кабинета не означает возврат оплаты.")
            elif action == "profile_delete" and not args:
                await context(user_id, update_id, "profile_delete")
                await confirm(call.message, state, "profile_delete", prompt="Удалить профиль сайта и отозвать все его веб-сессии? "
                    "Доступ к Google-таблицам и общие данные WB не удаляются. Это не запрос возврата оплаты.")
            elif action == "subscription" and not args:
                value = await context(user_id, update_id, "subscription")
                rows = []
                if "checkout" in value.capabilities:
                    rows = [[ui.button(f"{o.title}: {o.amount} RUB / {o.days} дн.", "buy:" + o.id)] for o in value.offers]
                rows.append([ui.button("Главное меню", "home")])
                until = value.valid_until.isoformat() if value.valid_until else "не указан"
                await call.message.answer("<b>Подписка сайта</b>\nСтатус: " + escape(value.subscription_status) +
                    "\nСрок: " + escape(until) + "\nНе изменяет подписку и доступ к таблицам.", reply_markup=ui.keyboard(*rows))
            elif action == "buy" and len(args) == 1:
                value = await context(user_id, update_id, "checkout")
                if args[0] not in {o.id for o in value.offers}:
                    raise BackendError("NOT_FOUND")
                if not settings.checkout_hosts.strip():
                    raise BackendError("FEATURE_NOT_READY")
                payment = await backend.call("checkout", user_id, update_id, offer_id=args[0])
                await call.message.answer("Ссылка на оплату подписки сайта. Доступ включается только после проверки платежа сервером.",
                    reply_markup=ui.keyboard([InlineKeyboardButton(text="Перейти к оплате", url=payment.confirmation_url)],
                        [ui.button("Проверить оплату", "payment:" + payment.payment_id)], [ui.button("Главное меню", "home")]))
            elif action == "payment" and len(args) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", args[0]):
                await context(user_id, update_id, "subscription")
                payment = await backend.call("payment", user_id, update_id, payment_id=args[0])
                messages = {"pending": "Оплата пока не подтверждена.", "active": "Сервер подтвердил оплату и доступ к сайту.",
                            "cancelled": "Платёж отменён.", "refunded": "По платежу оформлен возврат."}
                await call.message.answer(messages[payment.status], reply_markup=ui.back())
            else:
                raise BackendError("INVALID_STATE")
        except BackendError as error:
            await call.message.answer(str(error), reply_markup=ui.back())

    @router.message(Input.name)
    async def name_input(message: Message, state: FSMContext, event_update: Update):
        name = (message.text or "").strip()
        if looks_like_secret(name):
            await delete_secret(message)
            await message.answer("Сейчас нужно название магазина, не ключ WB.")
            return
        if not 1 <= len(name) <= 100 or name.startswith("/") or "\n" in name:
            await message.answer("Введите название длиной 1–100 символов одной строкой. Отмена: /cancel.")
            return
        try:
            await context(message.from_user.id, event_update.update_id, "connect")
            await state.set_data({"name": name})
            await state.set_state(Input.key)
            await message.answer(ui.KEY_PROMPT)
        except BackendError as error:
            await state.clear()
            await message.answer(str(error), reply_markup=ui.back())

    @router.message(Input.key)
    async def key_input(message: Message, state: FSMContext, event_update: Update):
        key = (message.text or "").strip()
        if not key or key.startswith("/"):
            await message.answer("Нужен текст ключа или /cancel для отмены. Файлы не принимаются.")
            return
        await delete_secret(message)
        if re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", key):
            await message.answer("Это похоже на токен Telegram-бота, а не ключ WB. Не отправляем его на сервер. Если токен отправлен случайно, отзовите его через BotFather.")
            return
        if not 32 <= len(key) <= 8192 or any(c.isspace() for c in key):
            await message.answer("Не удалось распознать ключ. Проверьте его и отправьте заново без пробелов.")
            return
        data = await state.get_data()
        operation = "key" if "cabinet_id" in data else "connect"
        try:
            value = await context(message.from_user.id, event_update.update_id, operation)
            if operation == "key" and data["cabinet_id"] not in {c.id for c in value.cabinets}:
                raise BackendError("NOT_FOUND")
            await backend.call(operation, message.from_user.id, event_update.update_id,
                               **({"cabinet_id": data["cabinet_id"]} if operation == "key" else {"name": data["name"]}), wb_api_key=key)
            await state.clear()
            await message.answer("Ключ принят сервером. Состояние загрузки смотрите в кабинете сайта. Google-таблица не создавалась.", reply_markup=ui.menu(settings))
        except BackendError as error:
            await message.answer(str(error), reply_markup=ui.back())

    @router.message()
    async def unknown_message(message: Message):
        text = message.text or ""
        if looks_like_secret(text):
            await delete_secret(message)
            await message.answer("Не присылайте секреты вне шага подключения кабинета. Если отправлен не тот ключ, отзовите его у выдавшего сервиса.", reply_markup=ui.back())
            return
        await message.answer("Откройте меню через /start. В этом боте обслуживаются только клиенты сайта.", reply_markup=ui.menu(settings))

    @router.callback_query()
    async def stale_button(call: CallbackQuery):
        await call.answer("Кнопка устарела. Откройте /start.")

    return router
