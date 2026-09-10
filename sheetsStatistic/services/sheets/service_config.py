from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from functools import partial
from typing import Any

from loguru import logger

from services.sheets.auth import get_sheets_service

SERVICE_CONFIG_SHEET_TITLE = "__service_config"


class SpreadsheetServiceConfigService:
    """Maintains a hidden per-spreadsheet config sheet for Apps Script."""

    def __init__(self) -> None:
        self._svc = get_sheets_service()

    async def ensure_config(
        self,
        *,
        spreadsheet_id: str,
        api_base_url: str,
        api_key: str,
        telegram_id: int | None = None,
    ) -> None:
        meta = await self._run_sync(
            self._svc.spreadsheets()
            .get(
                spreadsheetId=spreadsheet_id,
                fields="sheets(properties(sheetId,title,hidden))",
            )
            .execute
        )
        sheets = meta.get("sheets", [])
        existing = next(
            (
                sheet["properties"]
                for sheet in sheets
                if sheet.get("properties", {}).get("title") == SERVICE_CONFIG_SHEET_TITLE
            ),
            None,
        )

        requests: list[dict[str, Any]] = []
        if existing is None:
            requests.append(
                {
                    "addSheet": {
                        "properties": {
                            "title": SERVICE_CONFIG_SHEET_TITLE,
                            "hidden": True,
                            "gridProperties": {
                                "rowCount": 16,
                                "columnCount": 2,
                                "frozenRowCount": 1,
                            },
                        }
                    }
                }
            )
        elif not existing.get("hidden", False):
            requests.append(
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": existing["sheetId"],
                            "hidden": True,
                        },
                        "fields": "hidden",
                    }
                }
            )

        if requests:
            await self._run_sync(
                self._svc.spreadsheets()
                .batchUpdate(
                    spreadsheetId=spreadsheet_id,
                    body={"requests": requests},
                )
                .execute
            )

        rows = [
            ["key", "value"],
            ["SHEETS_API_BASE_URL", api_base_url.rstrip("/")],
            ["SHEETS_API_KEY", api_key],
            ["TELEGRAM_ID", "" if telegram_id is None else str(telegram_id)],
            ["UPDATED_AT_UTC", datetime.now(timezone.utc).isoformat()],
        ]
        await self._run_sync(
            self._svc.spreadsheets()
            .values()
            .update(
                spreadsheetId=spreadsheet_id,
                range=f"'{SERVICE_CONFIG_SHEET_TITLE}'!A1:B{len(rows)}",
                valueInputOption="RAW",
                body={"values": rows},
            )
            .execute
        )
        logger.info(f"Service config updated for spreadsheet {spreadsheet_id}")

    @staticmethod
    async def _run_sync(func) -> Any:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, func)
