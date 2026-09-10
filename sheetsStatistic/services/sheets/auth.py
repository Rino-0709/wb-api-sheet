"""
Google API authentication via Service Account credentials.

The service account key file (JSON) is downloaded once from Google Cloud Console
and never expires. No browser interaction or token refresh is required — works
on headless servers without any extra setup.

Setup (one-time)
----------------
1. Go to https://console.cloud.google.com/ → APIs & Services → Credentials
2. Create → Service Account → give it a name → Done
3. Click the account → Keys → Add Key → JSON → save as the path in
   GOOGLE_SERVICE_ACCOUNT_FILE (default: wb-sheets-bot-496623-4db6f9dbe41e.json)
4. Share every Google Spreadsheet you want the bot to access with the
   service account email (e.g. sheets-bot@wb-sheets-bot-496623.iam.gserviceaccount.com)
   and grant it "Editor" permissions.
5. That's it — no further auth steps needed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials as UserCredentials
from google.auth.credentials import Credentials
from google.oauth2 import service_account
from googleapiclient.discovery import build
from loguru import logger

from config import settings
from services.sheets.google_api_queue import wrap_sheets_service

_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def _get_credentials() -> Credentials:
    token_path = Path(settings.google_token_file)
    if token_path.is_file():
        creds = UserCredentials.from_authorized_user_file(
            str(token_path),
            scopes=_SCOPES,
        )
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as exc:
                # OAuth refresh упал — токен отозван/истёк. Шлём админу алёрт
                # и пробуем fallback на service account, если он настроен.
                _alert_token_failure(
                    "Google OAuth токен отозван или истёк",
                    f"Не удалось обновить refresh-токен из {token_path}.\n"
                    f"Тип ошибки: {type(exc).__name__}\n"
                    f"Сообщение: {exc}\n\n"
                    f"Что делать: пройти OAuth-flow заново "
                    f"(python -m scripts.auth_setup).",
                    dedup_key="google_oauth_refresh",
                )
                # Не блокируем работу — пробуем service account ниже.
                if Path(settings.google_service_account_file).is_file():
                    logger.warning(
                        "OAuth refresh failed; falling back to service account"
                    )
                    return service_account.Credentials.from_service_account_file(
                        settings.google_service_account_file,
                        scopes=_SCOPES,
                    )
                raise
            token_path.write_text(creds.to_json(), encoding="utf-8")
        logger.info(f"Using Google OAuth token auth from {token_path}")
        return creds

    logger.info(
        f"Using Google service-account auth from {settings.google_service_account_file}"
    )
    try:
        return service_account.Credentials.from_service_account_file(
            settings.google_service_account_file,
            scopes=_SCOPES,
        )
    except Exception as exc:
        _alert_token_failure(
            "Google service-account ключ невалиден",
            f"Не удалось загрузить ключ из {settings.google_service_account_file}.\n"
            f"Тип ошибки: {type(exc).__name__}\n"
            f"Сообщение: {exc}\n\n"
            f"Что делать: проверить файл ключа на сервере, при необходимости "
            f"перевыпустить через Google Cloud Console.",
            dedup_key="google_service_account",
        )
        raise


def _alert_token_failure(title: str, message: str, dedup_key: str) -> None:
    """Best-effort алёрт админу. Никогда не падает, не блокирует работу."""
    try:
        import asyncio

        from database.models import AdminEventLevel, AdminEventType
        from services.alerts import raise_admin_alert

        coro = raise_admin_alert(
            event_type=AdminEventType.AUTH_TOKEN_FAILED,
            title=title,
            message=message,
            level=AdminEventLevel.CRITICAL,
            source="sheets.auth",
            dedup_key=dedup_key,
        )
        # _get_credentials() — sync; запускаем алёрт в фоне если loop есть,
        # иначе создаём новый.
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            asyncio.run(coro)
    except Exception as inner:
        logger.error(f"failed to push admin alert about token failure: {inner}")


def get_sheets_service() -> Any:
    """Return an authenticated Google Sheets API v4 service object."""
    service = build("sheets", "v4", credentials=_get_credentials(), cache_discovery=False)
    return wrap_sheets_service(service)


def get_drive_service() -> Any:
    """Return an authenticated Google Drive API v3 service object."""
    return build("drive", "v3", credentials=_get_credentials(), cache_discovery=False)
