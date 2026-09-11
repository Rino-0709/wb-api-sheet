"""
Application configuration via pydantic-settings.
All sensitive values are loaded from environment variables / .env file.
"""

import ssl
from pathlib import Path
from typing import Literal, Optional

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # ── Telegram ──────────────────────────────────────────────────────────────
    bot_token: SecretStr
    bot_mode: Literal["paid", "free_rnp"] = "free_rnp"
    support_username: str = "your_support"          # e.g. "wb_support_bot"
    webhook_host: Optional[str] = None              # e.g. "https://yourdomain.com"
    webhook_path: str = "/webhook/telegram"
    webhook_port: int = 8080

    # ── PostgreSQL ────────────────────────────────────────────────────────────
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "wbstatistic"
    db_user: str = "postgres"
    db_password: SecretStr = SecretStr("postgres")
    db_ssl_mode: Literal["disable", "require", "verify-ca"] = "disable"
    db_ssl_ca_file: str = ""

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.db_user}:"
            f"{self.db_password.get_secret_value()}@"
            f"{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def database_ssl(self) -> ssl.SSLContext | bool:
        if self.db_ssl_mode == "disable":
            return False
        if self.db_ssl_mode == "require":
            return ssl._create_unverified_context()

        ca_file = Path(self.db_ssl_ca_file)
        if not self.db_ssl_ca_file or not ca_file.is_file():
            raise ValueError("DB_SSL_CA_FILE must point to a readable CA certificate")
        context = ssl.create_default_context(cafile=str(ca_file))
        context.check_hostname = False
        return context

    # ── YooKassa ──────────────────────────────────────────────────────────────
    yookassa_shop_id: Optional[str] = None
    yookassa_secret_key: Optional[SecretStr] = None
    yookassa_webhook_path: str = "/webhook/yookassa"
    # Return URL after payment in browser (optional)
    yookassa_return_url: str = "https://t.me/your_bot"

    # ── Fernet encryption ─────────────────────────────────────────────────────
    fernet_key: SecretStr                           # generate with: Fernet.generate_key()

    # ── Backend (sheetsStatistic) service ─────────────────────────────────────
    backend_url: str = "http://localhost:8000"
    backend_api_key: SecretStr = SecretStr("secret")

    # ── Subscription ─────────────────────────────────────────────────────────
    subscription_price_rub: int = 2000              # price in RUB
    subscription_days: int = 30

    # ── Misc ──────────────────────────────────────────────────────────────────
    debug: bool = False
    log_level: str = "INFO"

    @property
    def is_free_mode(self) -> bool:
        return self.bot_mode == "free_rnp"


settings = Settings()  # type: ignore[call-arg]
