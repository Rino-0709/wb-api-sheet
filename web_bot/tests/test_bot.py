import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.methods import SendMessage
from aiogram.types import Message, Update

from web_bot.client import BackendError, WebBackend
from web_bot.config import Settings
from web_bot.main import create_dispatcher

TOKEN = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
USER_ID = 777
CAPABILITIES = ["cabinets", "connect", "key", "subscription", "checkout", "digest", "disconnect", "profile_delete", "login"]
CABINET = {"id": "cab_test", "name": "Brand <unsafe>", "status": "active", "digest_enabled": False}


def settings(enabled=False, **kwargs):
    values = {"token": TOKEN, "backend_enabled": enabled}
    if enabled:
        values.update(backend_url="http://127.0.0.1:8012/api/internal/web/v1", backend_token="service-" + "x" * 40,
                      checkout_hosts="checkout.example.test")
    return Settings(**{**values, **kwargs})


class TelegramSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def close(self):
        pass

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, SendMessage):
            return Message(message_id=1000 + len(self.calls), date=datetime.now(timezone.utc),
                           chat={"id": int(method.chat_id), "type": "private"}, text=method.text,
                           reply_markup=method.reply_markup)
        return True

    async def stream_content(self, *args, **kwargs):
        yield b""

    @property
    def messages(self):
        return [call for call in self.calls if isinstance(call, SendMessage)]


class Server:
    def __init__(self):
        self.calls = []
        self.capabilities = CAPABILITIES.copy()
        self.error = None
        self.payment_url = "https://checkout.example.test/pay/one"
        self.expiry = datetime.now(timezone.utc) + timedelta(minutes=4)

    def __call__(self, request):
        body = json.loads(request.content)
        self.calls.append((request.url.path, body, dict(request.headers)))
        if self.error:
            return httpx.Response(503, json={"error": {"code": self.error, "message": "SECRET-MUST-NOT-BE-ECHOED"}})
        name = request.url.path.rsplit("/", 1)[1]
        results = {
            "context": {"product": "web", "capabilities": self.capabilities, "cabinets": [CABINET],
                        "subscription_status": "trial", "valid_until": None,
                        "offers": [{"id": "test_offer", "title": "Test", "amount": "123.00", "currency": "RUB", "days": 30}]},
            "cabinet-connections": CABINET,
            "checkouts": {"payment_id": "payment_1", "confirmation_url": self.payment_url},
            "payment-status": {"status": "pending"},
            "login-previews": {"comparison_code": "TEST-123", "expires_at": self.expiry.isoformat(), "status": "pending"},
        }
        return httpx.Response(200, json={"data": results.get(name, {"accepted": True})})


class Harness:
    def __init__(self, enabled=False, **overrides):
        self.config = settings(enabled, **overrides)
        self.session = TelegramSession()
        self.bot = Bot(TOKEN, session=self.session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        self.server = Server()
        self.backend = WebBackend(self.config, self.bot.id, httpx.MockTransport(self.server))
        self.dispatcher = create_dispatcher(self.config, self.backend)
        self.update_id = 100

    async def update(self, text=None, callback=None, chat_type="private"):
        self.update_id += 1
        chat_id = USER_ID if chat_type == "private" else -100123
        user = {"id": USER_ID, "is_bot": False, "first_name": "<tester>"}
        message = {"message_id": self.update_id, "date": datetime.now(timezone.utc),
                   "chat": {"id": chat_id, "type": chat_type}, "from": user, "text": text or "menu"}
        data = {"update_id": self.update_id}
        if callback:
            data["callback_query"] = {"id": str(self.update_id), "from": user, "chat_instance": "test", "message": message, "data": callback}
        else:
            data["message"] = message
        await self.dispatcher.feed_update(self.bot, Update.model_validate(data))

    def state(self):
        return self.dispatcher.fsm.get_context(bot=self.bot, chat_id=USER_ID, user_id=USER_ID)

    @property
    def last(self):
        return self.session.messages[-1]

    def paths(self):
        return [path.rsplit("/", 1)[1] for path, _, _ in self.server.calls]

    async def close(self):
        await self.backend.close()
        await self.dispatcher.storage.close()
        await self.dispatcher.fsm.events_isolation.close()
        await self.bot.session.close()


@pytest_asyncio.fixture
async def harness():
    instances = []
    def create(enabled=False, **overrides):
        value = Harness(enabled, **overrides)
        instances.append(value)
        return value
    yield create
    for instance in instances:
        await instance.close()


@pytest.mark.asyncio
async def test_menu_placeholder_and_guides_without_backend(harness):
    h = harness()
    await h.update("/start")
    assert "личный кабинет" in h.last.text
    assert h.last.reply_markup.inline_keyboard[0][0].url == "https://cabinet.primeseller.invalid"
    await h.update("/help")
    assert "столбцы" in h.last.text and "не включён" in h.last.text
    await h.update("/support")
    assert "Поддержка сайта" in h.last.text
    assert not h.server.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["connect", "cabinets", "subscription", "profile_delete", "key:cab_test", "buy:test_offer"])
async def test_unwired_features_never_collect_keys_or_charge(harness, action):
    h = harness()
    await h.update(callback="web:" + action)
    assert "ещё не подключена" in h.last.text
    assert await h.state().get_state() is None
    assert not h.server.calls


@pytest.mark.asyncio
async def test_group_updates_never_reach_backend(harness):
    h = harness(True)
    await h.update("/start", chat_type="supergroup")
    await h.update(callback="web:connect", chat_type="supergroup")
    assert not h.server.calls
    assert not h.session.messages


@pytest.mark.asyncio
async def test_connect_key_not_stored_echoed_or_sent_to_sheets(harness):
    h = harness(True)
    await h.update(callback="web:connect")
    await h.update("New web store")
    secret = "test-wb-secret-" + "s" * 100
    await h.update(secret)
    assert "Ключ принят сервером" in h.last.text
    assert any(type(call).__name__ == "DeleteMessage" for call in h.session.calls)
    assert await h.state().get_data() == {}
    assert secret not in " ".join(call.text for call in h.session.messages)
    path, body, headers = h.server.calls[-1]
    assert path == "/api/internal/web/v1/bot/cabinet-connections"
    assert body["product"] == "web" and body["telegram_user_id"] == USER_ID
    assert body["wb_api_key"] == secret
    assert headers["idempotency-key"].endswith(":connect")
    assert all("sheets" not in path for path, _, _ in h.server.calls)


@pytest.mark.asyncio
async def test_cabinet_scope_and_html_escaping(harness):
    h = harness(True)
    await h.update(callback="web:cab:cab_test")
    assert "&lt;unsafe&gt;" in h.last.text
    await h.update(callback="web:key:cab_foreign")
    assert "недоступны" in h.last.text
    assert await h.state().get_state() is None
    assert "cabinet-keys" not in h.paths()


@pytest.mark.asyncio
async def test_capability_removed_before_key_submission(harness):
    h = harness(True)
    await h.update(callback="web:key:cab_test")
    h.server.capabilities.remove("key")
    await h.update("test-wb-" + "x" * 100)
    assert "ещё не подключена" in h.last.text
    assert "cabinet-keys" not in h.paths()
    assert "wb_api_key" not in str(await h.state().get_data())


@pytest.mark.asyncio
async def test_telegram_token_is_not_forwarded_as_wb_key_or_saved_as_name(harness):
    h = harness(True)
    await h.update(callback="web:connect")
    await h.update(TOKEN)
    assert TOKEN not in str(await h.state().get_data())
    await h.update("Some shop")
    await h.update(TOKEN)
    assert "похоже на токен Telegram" in h.last.text
    assert "cabinet-connections" not in h.paths()


@pytest.mark.asyncio
async def test_cancel_erases_pending_input(harness):
    h = harness(True)
    await h.update(callback="web:connect")
    await h.update("Some shop")
    await h.update("/cancel")
    assert await h.state().get_state() is None
    assert await h.state().get_data() == {}


@pytest.mark.asyncio
async def test_local_rate_limit_stops_api_calls(harness):
    h = harness(True)
    for _ in range(31):
        await h.update(callback="web:cabinets")
    assert h.paths().count("context") == 30


@pytest.mark.asyncio
async def test_login_requires_code_confirmation_and_rejects_replay(harness):
    h = harness(True)
    token = "c" * 43
    await h.update("/start login_" + token)
    assert "TEST-123" in h.last.text
    assert "login-approvals" not in h.paths()
    callback = h.last.reply_markup.inline_keyboard[0][0].callback_data
    assert token not in callback
    await h.update(callback=callback)
    assert h.paths().count("login-approvals") == 1
    assert h.server.calls[-1][1]["decision"] == "approve"
    await h.update(callback=callback)
    assert h.paths().count("login-approvals") == 1
    assert "устарела" in h.last.text


@pytest.mark.asyncio
async def test_expired_login_and_explicit_denial(harness):
    h = harness(True)
    h.server.expiry = datetime.now(timezone.utc) - timedelta(seconds=1)
    await h.update("/start login_" + "t" * 43)
    assert "истёк" in h.last.text
    assert await h.state().get_state() is None
    h.server.expiry = datetime.now(timezone.utc) + timedelta(minutes=2)
    await h.update("/start login_" + "t" * 43)
    await h.update(callback=h.last.reply_markup.inline_keyboard[0][1].callback_data)
    assert h.server.calls[-1][1]["decision"] == "deny"


@pytest.mark.asyncio
async def test_profile_deletion_requires_fresh_confirmation(harness):
    h = harness(True)
    await h.update(callback="web:yes:old-nonce")
    assert "profile-deletions" not in h.paths()
    await h.update(callback="web:profile_delete")
    callback = h.last.reply_markup.inline_keyboard[0][0].callback_data
    await h.update(callback=callback)
    assert h.server.calls[-1][0].endswith("/bot/profile-deletions")
    assert h.server.calls[-1][1]["product"] == "web"
    assert "Табличный продукт не затронут" in h.last.text


@pytest.mark.asyncio
async def test_navigation_invalidates_destructive_confirmation(harness):
    h = harness(True)
    await h.update(callback="web:disconnect:cab_test")
    callback = h.last.reply_markup.inline_keyboard[0][0].callback_data
    await h.update(callback="web:home")
    await h.update(callback=callback)
    assert "cabinet-disconnections" not in h.paths()


@pytest.mark.asyncio
async def test_payment_host_allowlist_and_pending_not_activated(harness):
    h = harness(True)
    h.server.payment_url = "https://evil.example/steal"
    await h.update(callback="web:buy:test_offer")
    assert "evil.example" not in h.last.text
    assert "Не удалось подтвердить" in h.last.text
    h.server.payment_url = "https://checkout.example.test/pay/one"
    await h.update(callback="web:buy:test_offer")
    assert h.last.reply_markup.inline_keyboard[0][0].url == h.server.payment_url
    await h.update(callback="web:payment:payment_1")
    assert "пока не подтверждена" in h.last.text


@pytest.mark.asyncio
async def test_empty_checkout_allowlist_prevents_invoice_creation(harness):
    h = harness(True, checkout_hosts="")
    await h.update(callback="web:buy:test_offer")
    assert "checkouts" not in h.paths()


@pytest.mark.asyncio
async def test_remote_errors_do_not_echo_secrets(harness):
    h = harness(True)
    h.server.error = "WB_IDENTITY_RATE_LIMITED"
    await h.update(callback="web:connect")
    assert "временно ограничил" in h.last.text
    assert "SECRET" not in h.last.text


@pytest.mark.asyncio
async def test_digest_is_explicit_boolean_and_web_scoped(harness):
    h = harness(True)
    await h.update(callback="web:digest:cab_test:0")
    assert h.server.calls[-1][1]["enabled"] is False
    assert h.server.calls[-1][1]["product"] == "web"


@pytest.mark.parametrize("url", ["https://api.primeseller.ru/api/web/v1", "http://public.example/api/internal/web/v1",
                                 "https://user:password@public.example/api/internal/web/v1"])
def test_config_rejects_public_pilot_and_unsafe_service_urls(url):
    with pytest.raises(ValueError):
        settings(True, backend_url=url)


@pytest.mark.asyncio
async def test_service_identity_and_idempotency_are_not_replaceable():
    server = Server()
    client = WebBackend(settings(True), 123456789, httpx.MockTransport(server))
    try:
        with pytest.raises(ValueError):
            await client.call("context", USER_ID, 1, telegram_user_id=999)
        await client.call("context", USER_ID, 1)
        await client.call("context", USER_ID, 1)
        assert server.calls[0][2]["idempotency-key"] == server.calls[1][2]["idempotency-key"]
        assert server.calls[0][1]["bot_id"] == 123456789
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_private_auth_is_never_forwarded_on_redirect():
    requests = []
    def redirect(request):
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://evil.example/private"})
    client = WebBackend(settings(True), 123456789, httpx.MockTransport(redirect))
    try:
        with pytest.raises(BackendError):
            await client.call("context", USER_ID, 1)
        assert len(requests) == 1
        assert requests[0].url.host == "127.0.0.1"
    finally:
        await client.close()


def test_only_explicit_new_bot_environment_is_loaded(tmp_path):
    path = tmp_path / "new.env"
    path.write_text(f"WEB_BOT_TOKEN={TOKEN}\nWEB_BOT_BACKEND_ENABLED=false\n", encoding="utf-8")
    value = Settings.from_file(str(path))
    assert value.token.get_secret_value() == TOKEN
    assert not value.backend_enabled
    path.write_text(f"BOT_TOKEN={TOKEN}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        Settings.from_file(str(path))
