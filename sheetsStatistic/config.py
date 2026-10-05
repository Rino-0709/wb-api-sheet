"""
sheetsStatistic — configuration via pydantic-settings.
All sensitive values are loaded from .env / environment.
"""

from __future__ import annotations

import ssl
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── PostgreSQL (shared with telegramBot) ───────────────────────────────────
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "wbstatistic"
    db_user: str = "wbstatistic_app"
    db_password: SecretStr = SecretStr("change-me")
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
        # The current PostgreSQL certificate is pinned but has only DNS:localhost.
        context.check_hostname = False
        return context

    # ── Fernet (must match telegramBot) ───────────────────────────────────────
    fernet_key: SecretStr

    # ── Google Sheets / Drive (Service Account) ──────────────────────────────
    # Optional OAuth2 desktop-client credentials for a real Google user.
    # When token file exists, sheets/drive auth can use the personal account
    # quota instead of service-account-owned storage.
    google_credentials_file: str = "google_oauth_client.json"
    google_token_file: str = "google_token.json"
    # Download from: Google Cloud Console → APIs & Services → Credentials
    # Create → Service Account → Keys → Add Key → JSON → save as below
    google_service_account_file: str = "wb-sheets-bot-496623-4db6f9dbe41e.json"
    # Spreadsheet ID of the pre-built master template
    # Set this after running:  python -m scripts.create_master_template
    master_template_spreadsheet_id: str = ""
    # Optional spreadsheet ID of a manually prepared starter table that already
    # has a bound Apps Script attached. When set, new client files are copied
    # from this spreadsheet instead of the bare master template.
    client_starter_spreadsheet_id: str = ""
    # Google Drive folder ID where all spreadsheets are created.
    # Open the folder in drive.google.com — the ID is the last part of the URL:
    # https://drive.google.com/drive/folders/<FOLDER_ID>
    drive_folder_id: str = ""
    google_sheets_read_requests_per_minute: int = 55
    google_sheets_write_requests_per_minute: int = 55
    google_sheets_queue_max_concurrency: int = 1

    # ── Telegram Bot (for sending notifications) ───────────────────────────────
    bot_token: SecretStr
    # Telegram Bot API base URL (can override for local testing)
    telegram_api_url: str = "https://api.telegram.org"

    # ── API auth (shared secret used by telegramBot → sheetsStatistic) ────────
    api_key: SecretStr = SecretStr("secret")
    client_bot_api_key: SecretStr = SecretStr("")
    admin_bot_api_key: SecretStr = SecretStr("")
    # Temporary compatibility window after rotating the formerly shared Apps
    # Script key. It is accepted only by spreadsheet-scoped endpoints.
    legacy_sheet_api_key: SecretStr = SecretStr("")
    legacy_sheet_api_key_expires_at: int = 0
    # Public backend URL that copied spreadsheets should call from Apps Script.
    # Example: https://api.example.com
    sheets_api_base_url: str = ""
    worker_code: str = "worker-ru-1"
    worker_label: str = "Primary RU Worker"
    worker_region: str = "ru"
    worker_api_base_url: str = ""
    worker_internal_base_url: str = ""
    # 0 means unlimited. Google API throughput is controlled separately by
    # the shared Sheets request queue, not by an artificial client count cap.
    worker_max_clients: int = 0

    # ── GigaChat AI ────────────────────────────────────────────────────────────
    # Authorization key from GigaChat personal cabinet (base64 clientId:secret)
    # Get it at: https://developers.sber.ru/portal/products/gigachat
    gigachat_auth_key: str = ""
    # GigaChat model to use (Lite is free tier)
    gigachat_model: str = "GigaChat"

    # ── Wildberries test key (used only by scripts/test_fill_data.py) ────────
    wb_test_api_key: str = ""
    wb_test_spreadsheet_id: str = ""
    enable_test_client_nightly_update: bool = False

    # ── Wildberries API base URLs ─────────────────────────────────────────────
    wb_statistics_base_url: str = "https://statistics-api.wildberries.ru"
    wb_analytics_base_url: str = "https://seller-analytics-api.wildberries.ru"
    wb_advert_base_url: str = "https://advert-api.wildberries.ru"
    wb_feedbacks_base_url: str = "https://feedbacks-api.wildberries.ru"
    enable_feedbacks_sync: bool = False
    wb_common_base_url: str = "https://common-api.wildberries.ru"
    # Explicit rollout switch; never infer higher quotas from an env file alone.
    wb_service_token: SecretStr = SecretStr("")
    wb_service_limits_enabled: bool = False
    wb_user_agent: str = "PrimeSeller/1.0"
    # How many days of history to fetch on first sync
    wb_history_days: int = 90

    # ── Scheduler ─────────────────────────────────────────────────────────────
    enable_scheduler: bool = True
    scheduler_timezone: str = "Europe/Moscow"
    # Nightly clients run in ordered batches: N clients per slot, then the next
    # batch starts after the configured interval without waiting for prior work.
    scheduler_base_hour: int = 0
    scheduler_base_minute: int = 30
    scheduler_batch_size: int = 10
    scheduler_batch_interval_minutes: int = 10
    scheduler_nightly_window_minutes: int = 360
    # First collect WB data in the background, then rebuild sheets from DB.
    nightly_data_collection_window_minutes: int = 240
    nightly_background_stop_before_next_minutes: int = 240
    reduced_service_mode: bool = True
    reduced_selector_polling_enabled: bool = True
    reduced_selector_poll_interval_seconds: int = 15

    # ── Misc ──────────────────────────────────────────────────────────────────
    debug: bool = False
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000


settings = Settings()  # type: ignore[call-arg]
