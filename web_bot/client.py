"""Private service contract only. No public pilot keys, DB, Sheets or WB calls."""
import httpx
from pydantic import ValidationError

from web_bot.config import Settings
from web_bot.models import Accepted, Cabinet, Checkout, Context, LoginPreview, Payment

OPERATIONS = {
    "context": ("bot/context", Context),
    "connect": ("bot/cabinet-connections", Cabinet),
    "key": ("bot/cabinet-keys", Accepted),
    "checkout": ("bot/checkouts", Checkout),
    "payment": ("bot/payment-status", Payment),
    "digest": ("bot/digest-settings", Accepted),
    "disconnect": ("bot/cabinet-disconnections", Accepted),
    "profile_delete": ("bot/profile-deletions", Accepted),
    "login_preview": ("login-previews", LoginPreview),
    "login_decision": ("login-approvals", Accepted),
}

MESSAGES = {
    "FEATURE_NOT_READY": "Эта функция сайта ещё не подключена. Бот таблиц продолжает работать отдельно.",
    "CABINET_ALREADY_CONNECTED": "Кабинет уже подключён. Откройте список кабинетов; повторная выгрузка не нужна.",
    "SELLER_MISMATCH": "Ключ принадлежит другому кабинету WB. Нужен ключ выбранного магазина.",
    "INVALID_WB_KEY": "WB не принял ключ. Проверьте срок и права доступа только на чтение.",
    "WB_IDENTITY_RATE_LIMITED": "WB временно ограничил проверку ключа. Подождите и попробуйте позже; повторно отправлять ключ сейчас не нужно.",
    "RATE_LIMITED": "Слишком много запросов. Подождите немного перед повтором.",
    "NOT_FOUND": "Кабинет или операция недоступны. Откройте меню заново.",
    "FORBIDDEN": "Для этого действия нет доступа к сайту.",
    "CHALLENGE_EXPIRED": "Запрос на вход истёк. Начните вход заново на сайте.",
    "INVALID_STATE": "Эта операция уже завершена или устарела. Откройте её заново.",
    "UNAVAILABLE": "Не удалось подтвердить действие. Ничего не считаем сохранённым. Проверьте состояние позже или обратитесь в поддержку.",
}


class BackendError(Exception):
    def __init__(self, code="UNAVAILABLE"):
        self.code = code if code in MESSAGES else "UNAVAILABLE"
        super().__init__(MESSAGES[self.code])


class WebBackend:
    def __init__(self, settings: Settings, bot_id: int, transport=None):
        self.settings = settings
        self.bot_id = bot_id
        self.http = httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False, transport=transport)

    async def close(self):
        await self.http.aclose()

    async def call(self, operation: str, user_id: int, update_id: int, **fields):
        if not self.settings.backend_enabled:
            raise BackendError("FEATURE_NOT_READY")
        if operation not in OPERATIONS or user_id <= 0 or update_id < 0:
            raise ValueError("Invalid internal operation")
        path, model = OPERATIONS[operation]
        if {"product", "telegram_user_id", "update_id", "bot_id"} & fields.keys():
            raise ValueError("Cannot replace trusted actor fields")
        body = {**fields, "product": "web", "telegram_user_id": user_id, "update_id": update_id, "bot_id": self.bot_id}
        try:
            async with self.http.stream("POST", self.settings.backend_url.rstrip("/") + "/" + path,
                headers={"Authorization": "Bearer " + self.settings.backend_token.get_secret_value(),
                         "Idempotency-Key": f"web-bot:{self.bot_id}:{update_id}:{operation}"}, json=body) as response:
                chunks, size = [], 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 131072:
                        raise BackendError()
                    chunks.append(chunk)
                import json
                payload = json.loads(b"".join(chunks))
                if not isinstance(payload, dict):
                    raise BackendError()
                if not 200 <= response.status_code < 300:
                    error = payload.get("error", {})
                    raise BackendError(error.get("code") if isinstance(error, dict) else "UNAVAILABLE")
                result = model.model_validate(payload["data"])
                if isinstance(result, Checkout):
                    self.settings.validate_checkout_url(result.confirmation_url)
                return result
        except (httpx.HTTPError, ValidationError, ValueError, KeyError, TypeError):
            # Do not include remote text, URLs, request bodies or credentials in exceptions/logs.
            raise BackendError() from None
