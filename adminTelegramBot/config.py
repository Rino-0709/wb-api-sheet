from __future__ import annotations

import json
import ssl
from pathlib import Path
from typing import Literal, Optional

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    bot_token: SecretStr
    admin_telegram_usernames: str = "rino0709"
    admin_telegram_ids: str = ""

    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "wbstatistic"
    db_user: str = "postgres"
    db_password: SecretStr = SecretStr("postgres")
    db_ssl_mode: Literal["disable", "require", "verify-ca"] = "disable"
    db_ssl_ca_file: str = ""

    backend_url: str = "http://localhost:8000"
    backend_api_key: SecretStr = SecretStr("secret")
    fernet_key: SecretStr

    event_poll_interval_seconds: int = 5
    health_check_interval_seconds: int = 30
    health_check_urls: str = ""
    grafana_url: str = ""

    debug: bool = False
    log_level: str = "INFO"

    @field_validator("debug", mode="before")
    @classmethod
    def normalize_debug(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower() == "release":
            return False
        return value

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

    @property
    def admin_usernames(self) -> set[str]:
        return {
            item.strip().lstrip("@").lower()
            for item in self.admin_telegram_usernames.split(",")
            if item.strip()
        }

    @property
    def admin_ids(self) -> set[int]:
        result: set[int] = set()
        for item in self.admin_telegram_ids.split(","):
            item = item.strip()
            if item:
                try:
                    result.add(int(item))
                except ValueError:
                    continue
        return result

    @property
    def monitor_targets(self) -> dict[str, str]:
        raw = self.health_check_urls.strip()
        if not raw:
            return {}
        if raw.startswith("{"):
            data = json.loads(raw)
            return {str(k): str(v) for k, v in data.items()}
        result: dict[str, str] = {}
        for part in raw.split(","):
            if "=" not in part:
                continue
            name, url = part.split("=", 1)
            name = name.strip()
            url = url.strip()
            if name and url:
                result[name] = url
        return result


settings = Settings()  # type: ignore[call-arg]
