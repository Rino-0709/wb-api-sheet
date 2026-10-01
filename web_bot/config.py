from pathlib import Path
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def https_url(value: str) -> str:
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment:
        raise ValueError("An HTTPS URL without credentials or fragment is required")
    return value.rstrip("/")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WEB_BOT_", extra="forbid", hide_input_in_errors=True)
    token: SecretStr
    expected_username: str = ""
    site_url: str = "https://cabinet.primeseller.invalid"
    support_username: str = "rino0709"
    backend_enabled: bool = False
    backend_url: str = ""
    backend_token: SecretStr = SecretStr("")
    checkout_hosts: str = ""

    @field_validator("token")
    @classmethod
    def validate_token(cls, value):
        from aiogram.utils.token import validate_token
        validate_token(value.get_secret_value())
        return value

    @field_validator("site_url")
    @classmethod
    def validate_site(cls, value):
        return https_url(value)

    @field_validator("support_username", "expected_username")
    @classmethod
    def validate_username(cls, value):
        import re
        if value and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", value):
            raise ValueError("Telegram username must be provided without @")
        return value

    @model_validator(mode="after")
    def validate_backend(self):
        if self.backend_enabled:
            url = urlsplit(self.backend_url)
            local = url.hostname in {"127.0.0.1", "localhost", "::1"}
            if url.scheme != "https" and not (url.scheme == "http" and local):
                raise ValueError("Backend requires HTTPS or a loopback tunnel")
            if not url.hostname or url.username or url.password or url.query or url.fragment or url.path.rstrip("/") != "/api/internal/web/v1":
                raise ValueError("Use the private /api/internal/web/v1 base URL")
            if len(self.backend_token.get_secret_value()) < 32:
                raise ValueError("A separate service token is required")
            if self.backend_token == self.token:
                raise ValueError("Bot token and service token must differ")
        return self

    def validate_checkout_url(self, value: str) -> str:
        https_url(value)
        host = urlsplit(value).hostname
        allowed = {part.strip().lower() for part in self.checkout_hosts.split(",") if part.strip()}
        if host not in allowed or urlsplit(value).port not in {None, 443}:
            raise ValueError("Checkout host is not allowed")
        return value

    @classmethod
    def from_file(cls, path: str):
        source = Path(path).resolve(strict=True)
        return cls(_env_file=source, _env_file_encoding="utf-8")
