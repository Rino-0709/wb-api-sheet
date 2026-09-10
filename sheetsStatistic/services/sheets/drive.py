"""
Google Drive operations:
  - Copy master template to create a new user spreadsheet
  - Share the spreadsheet (view-only) with the service account / user
  - Return shareable URL
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from utils.date_utils import msk_today

from loguru import logger

from config import settings
from services.sheets.auth import get_drive_service, get_sheets_service
from services.sheets.client_template import CLIENT_TEMPLATE_SHEET_NAMES


EXTERNAL_HELPER_TARGETS_FORMULA = (
    '=SORT(UNIQUE({'
    'IFERROR(FILTER(\'Мои товары\'!$E$4:$E;\'Мои товары\'!$E$4:$E<>"";\'Мои товары\'!$P$4:$P=TRUE);"");'
    'IFERROR(FILTER(\'Мои товары\'!$F$4:$F;\'Мои товары\'!$F$4:$F<>"";\'Мои товары\'!$P$4:$P=TRUE);"");'
    'IFERROR(FILTER(\'Мои товары\'!$G$4:$G;\'Мои товары\'!$G$4:$G<>"";\'Мои товары\'!$P$4:$P=TRUE);"");'
    'IFERROR(FILTER(\'Мои товары\'!$M$4:$M;\'Мои товары\'!$M$4:$M<>"";\'Мои товары\'!$P$4:$P=TRUE);"")'
    '}))'
)
EXTERNAL_HELPER_VENDOR_CODES_FORMULA = (
    '=IFERROR(SORT(UNIQUE(FILTER(\'Мои товары\'!$M$4:$M;'
    '\'Мои товары\'!$M$4:$M<>"";\'Мои товары\'!$P$4:$P=TRUE)));"")'
)


class DriveService:
    """Async wrapper for Google Drive API file operations."""

    def __init__(self) -> None:
        self._drive = get_drive_service()
        self._sheets = get_sheets_service()

    # ── Public API ────────────────────────────────────────────────────────────

    async def copy_template(
        self,
        template_spreadsheet_id: str,
        new_title: str,
    ) -> str:
        """
        Copy master template → new spreadsheet.
        Returns the new spreadsheet_id.
        """
        logger.info(f"Copying template {template_spreadsheet_id!r} → {new_title!r}")
        body = {"name": new_title}
        result = await self._run_sync(
            self._drive.files().copy(fileId=template_spreadsheet_id, body=body).execute
        )
        spreadsheet_id: str = result["id"]
        folder_id = settings.drive_folder_id.strip()
        if folder_id:
            await self._run_sync(
                self._drive.files()
                .update(
                    fileId=spreadsheet_id,
                    addParents=folder_id,
                    removeParents="root",
                    fields="id, parents",
                )
                .execute
            )
            logger.info(f"Moved copied spreadsheet {spreadsheet_id} into folder {folder_id}")
        logger.info(f"New spreadsheet created: {spreadsheet_id}")
        return spreadsheet_id

    async def prepare_client_copy(
        self,
        spreadsheet_id: str,
        *,
        analytics_start_date: date | None = None,
    ) -> None:
        """
        Normalize a freshly copied client spreadsheet:
        - rename legacy tabs
        - remove deprecated tabs
        - clear stale client data copied from the starter workbook
        - reset date selectors for the first fill
        """
        meta = await self._run_sync(
            self._sheets.spreadsheets()
            .get(
                spreadsheetId=spreadsheet_id,
                fields="sheets(properties(sheetId,title))",
            )
            .execute
        )
        sheet_ids = {
            sheet["properties"]["title"]: sheet["properties"]["sheetId"]
            for sheet in meta.get("sheets", [])
        }

        requests: list[dict[str, Any]] = []
        legacy_pnl_id = sheet_ids.get("ОПиУ")
        if legacy_pnl_id is not None and "ОПиУ - P&L" not in sheet_ids:
            requests.append(
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": legacy_pnl_id,
                            "title": "ОПиУ - P&L",
                        },
                        "fields": "title",
                    }
                }
            )
            sheet_ids["ОПиУ - P&L"] = legacy_pnl_id
            sheet_ids.pop("ОПиУ", None)

        deprecated_funnel_id = sheet_ids.get("Воронка продаж")
        if deprecated_funnel_id is not None:
            requests.append({"deleteSheet": {"sheetId": deprecated_funnel_id}})
            sheet_ids.pop("Воронка продаж", None)

        for title, sheet_id in list(sheet_ids.items()):
            if title in CLIENT_TEMPLATE_SHEET_NAMES:
                continue
            requests.append({"deleteSheet": {"sheetId": sheet_id}})
            sheet_ids.pop(title, None)

        if requests:
            await self._run_sync(
                self._sheets.spreadsheets()
                .batchUpdate(
                    spreadsheetId=spreadsheet_id,
                    body={"requests": requests},
                )
                .execute
            )

        # Only clear client-specific payload while preserving template-owned
        # headers, merged areas, static row labels and helper blocks.
        clear_ranges = [
            "'РНП по кабинету'!C4:ZZ105",
            "'РНП по кабинету'!A58:A77",
            "'РНП по SKU'!B1:B1",
            "'РНП по SKU'!B4:B4",
            "'РНП по SKU'!B6:B6",
            "'РНП по SKU'!E4:ZZ126",
            "'РНП по SKU'!A71:A91",
            "'РНП по склейке'!A1:A2",
            "'РНП по склейке'!E4:ZZ1000",
            "'Внешняя реклама и самовыкупы'!A5:M1000",
            "'Мои товары'!A4:AZ5000",
            "'Планирование'!B7:AT1000",
            "'Планирование'!AV:BB1000",
            "'Планирование'!BF7:BF1000",
            "'План/Факт'!A6:ZZ1000",
            "'Операции'!B2:AA5000",
            "'ДДС'!A1:R200",
            "'ОПиУ - P&L'!A1:AH200",
            "'Тарифы и комиссии WB'!A1:ZZ1000",
            "'AI Менеджер'!A1:ZZ1000",
            "'UNIT-экономика'!A1:ZZ1000",
            "'Юнит-экономика'!A1:ZZ1000",
            "'Рекламные расходы'!A1:ZZ1000",
            "'Динамика ДРР'!A1:ZZ1000",
            "'Динамика СПП'!A1:ZZ1000",
            "'Складской учет'!A1:ZZ3000",
            "'Тепловая карта'!A1:ZZ2000",
            "'План поставок'!A1:ZZ1000",
            "'ABC Анализ'!A1:ZZ1000",
            "'Логи'!A2:E1000",
        ]
        existing_clear_ranges = [
            rng for rng in clear_ranges
            if rng.split("!")[0].strip("'") in sheet_ids
        ]
        if existing_clear_ranges:
            await self._run_sync(
                self._sheets.spreadsheets()
                .values()
                .batchClear(
                    spreadsheetId=spreadsheet_id,
                    body={"ranges": existing_clear_ranges},
                )
                .execute
            )

        base_date = analytics_start_date or (msk_today() - timedelta(days=30))
        selected_month_name = _month_name_ru_capitalized(base_date.month)
        selected_year = str(base_date.year)
        if "Дата" in sheet_ids:
            await self._run_sync(
                self._sheets.spreadsheets()
                .values()
                .update(
                    spreadsheetId=spreadsheet_id,
                    range="'Дата'!B2:C3",
                    valueInputOption="USER_ENTERED",
                    body={
                        "values": [
                            [base_date.isoformat(), ""],
                            [selected_month_name, selected_year],
                        ]
                    },
                )
                .execute
            )
            await self._run_sync(
                self._sheets.spreadsheets()
                .values()
                .update(
                    spreadsheetId=spreadsheet_id,
                    range="'Дата'!A4:C5",
                    valueInputOption="USER_ENTERED",
                    body={
                        "values": [
                            ["@PrimeSeller_wb_bot — Главный бот", "", ""],
                            ["@primeselleer — Поддержка", "", ""],
                        ]
                    },
                )
                .execute
            )

        if "Планирование" in sheet_ids:
            await self._run_sync(
                self._sheets.spreadsheets()
                .values()
                .update(
                    spreadsheetId=spreadsheet_id,
                    range="'Планирование'!AO2:AP2",
                    valueInputOption="USER_ENTERED",
                    body={"values": [[selected_year, selected_month_name]]},
                )
                .execute
            )

        if "План/Факт" in sheet_ids:
            await self._run_sync(
                self._sheets.spreadsheets()
                .values()
                .update(
                    spreadsheetId=spreadsheet_id,
                    range="'План/Факт'!B2:C2",
                    valueInputOption="USER_ENTERED",
                    body={"values": [[selected_year, selected_month_name]]},
                )
                .execute
            )

        my_products_sheet_id = sheet_ids.get("Мои товары")
        external_sheet_id = sheet_ids.get("Внешняя реклама и самовыкупы")
        tech_sheet_id = sheet_ids.get("_Технический")
        if tech_sheet_id is not None:
            await self._run_sync(
                self._sheets.spreadsheets()
                .values()
                .update(
                    spreadsheetId=spreadsheet_id,
                    range="'_Технический'!P1:Q1",
                    valueInputOption="USER_ENTERED",
                    body={
                        "values": [[
                            EXTERNAL_HELPER_TARGETS_FORMULA,
                            EXTERNAL_HELPER_VENDOR_CODES_FORMULA,
                        ]]
                    },
                )
                .execute
            )

        if my_products_sheet_id is not None:
            await self._run_sync(
                self._sheets.spreadsheets()
                .batchUpdate(
                    spreadsheetId=spreadsheet_id,
                    body={
                        "requests": [
                            {
                                "setDataValidation": {
                                    "range": {
                                        "sheetId": my_products_sheet_id,
                                        "startRowIndex": 3,     # row 4
                                        "endRowIndex": 5000,
                                        "startColumnIndex": 15, # P
                                        "endColumnIndex": 16,
                                    },
                                    "rule": {
                                        "condition": {"type": "BOOLEAN"},
                                        "strict": True,
                                        "showCustomUi": True,
                                    },
                                }
                            }
                        ]
                    },
                )
                .execute
            )

        if external_sheet_id is not None:
            external_requests: list[dict[str, Any]] = [
                {
                    "setDataValidation": {
                        "range": {
                            "sheetId": external_sheet_id,
                            "startRowIndex": 4,   # row 5
                            "endRowIndex": 1000,
                            "startColumnIndex": 4,  # E
                            "endColumnIndex": 6,    # F exclusive
                        },
                        "rule": {
                            "condition": {"type": "BOOLEAN"},
                            "strict": True,
                            "showCustomUi": True,
                        },
                    }
                },
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": external_sheet_id,
                            "gridProperties": {"columnCount": 13},
                        },
                        "fields": "gridProperties.columnCount",
                    }
                },
            ]
            if tech_sheet_id is not None:
                external_requests.extend([
                    {
                        "setDataValidation": {
                            "range": {
                                "sheetId": external_sheet_id,
                                "startRowIndex": 4,
                                "endRowIndex": 1000,
                                "startColumnIndex": 7,  # H
                                "endColumnIndex": 8,
                            },
                            "rule": {
                                "condition": {
                                    "type": "ONE_OF_RANGE",
                                    "values": [{"userEnteredValue": "='_Технический'!$P$1:$P$1000"}],
                                },
                                "showCustomUi": True,
                            },
                        }
                    },
                    {
                        "setDataValidation": {
                            "range": {
                                "sheetId": external_sheet_id,
                                "startRowIndex": 4,
                                "endRowIndex": 1000,
                                "startColumnIndex": 11,  # L
                                "endColumnIndex": 12,
                            },
                            "rule": {
                                "condition": {
                                    "type": "ONE_OF_RANGE",
                                    "values": [{"userEnteredValue": "='_Технический'!$Q$1:$Q$1000"}],
                                },
                                "showCustomUi": True,
                            },
                        }
                    },
                ])
            await self._run_sync(
                self._sheets.spreadsheets()
                .batchUpdate(
                    spreadsheetId=spreadsheet_id,
                    body={"requests": external_requests},
                )
                .execute
            )

        if tech_sheet_id is not None:
            await self._run_sync(
                self._sheets.spreadsheets()
                .batchUpdate(
                    spreadsheetId=spreadsheet_id,
                    body={
                        "requests": [
                            {
                                "updateSheetProperties": {
                                    "properties": {
                                        "sheetId": tech_sheet_id,
                                        "hidden": True,
                                    },
                                    "fields": "hidden",
                                }
                            }
                        ]
                    },
                )
                .execute
            )
        logger.info(f"Prepared copied template for client spreadsheet {spreadsheet_id}")

    async def make_public_view(self, spreadsheet_id: str) -> str:
        """
        Grant anyone-with-link edit access.
        Returns the shareable URL.
        """
        permission = {"type": "anyone", "role": "writer"}
        permissions = await self._run_sync(
            self._drive.permissions()
            .list(
                fileId=spreadsheet_id,
                fields="permissions(id,type,role)",
                supportsAllDrives=True,
            )
            .execute
        )
        anyone_permission = next(
            (
                item
                for item in permissions.get("permissions", [])
                if item.get("type") == "anyone"
            ),
            None,
        )
        if anyone_permission:
            if anyone_permission.get("role") != "writer":
                await self._run_sync(
                    self._drive.permissions()
                    .update(
                        fileId=spreadsheet_id,
                        permissionId=anyone_permission["id"],
                        body={"role": "writer"},
                        supportsAllDrives=True,
                        fields="id,role,type",
                    )
                    .execute
                )
        else:
            await self._run_sync(
                self._drive.permissions()
                .create(
                    fileId=spreadsheet_id,
                    body=permission,
                    fields="id,role,type",
                    supportsAllDrives=True,
                )
                .execute
            )
        url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
        logger.info(f"Spreadsheet {spreadsheet_id} is now public (edit): {url}")
        return url

    async def share_with_email(
        self,
        spreadsheet_id: str,
        email: str,
        role: str = "reader",
    ) -> None:
        """Share with a specific email address."""
        permission = {"type": "user", "role": role, "emailAddress": email}
        await self._run_sync(
            self._drive.permissions()
            .create(
                fileId=spreadsheet_id,
                body=permission,
                sendNotificationEmail=False,
                fields="id",
                supportsAllDrives=True,
            )
            .execute
        )
        logger.info(f"Spreadsheet {spreadsheet_id} shared with {email} as {role}")

    async def delete_file(self, spreadsheet_id: str) -> None:
        """Permanently delete a spreadsheet (used in cleanup)."""
        await self._run_sync(
            self._drive.files().delete(fileId=spreadsheet_id).execute
        )
        logger.info(f"Deleted spreadsheet {spreadsheet_id}")

    # ── Helper ────────────────────────────────────────────────────────────────

    @staticmethod
    async def _run_sync(func) -> Any:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, func)


def _month_name_ru_capitalized(month_number: int) -> str:
    months = (
        "",
        "Январь",
        "Февраль",
        "Март",
        "Апрель",
        "Май",
        "Июнь",
        "Июль",
        "Август",
        "Сентябрь",
        "Октябрь",
        "Ноябрь",
        "Декабрь",
    )
    if 1 <= month_number < len(months):
        return months[month_number]
    raise ValueError(f"unsupported month number: {month_number}")
